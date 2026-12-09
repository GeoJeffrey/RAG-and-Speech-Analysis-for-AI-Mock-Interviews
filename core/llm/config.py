"""Model routing config: roles -> models, local first, API keys optional."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "models.yaml"
ROLES = ("chat", "judge", "embed")

_ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def _expand_env(value: str, env: Mapping[str, str]) -> str:
    """Expand ${VAR} and ${VAR:-default} inside a config string."""

    def repl(match: re.Match[str]) -> str:
        name, default = match.group(1), match.group(2)
        return env.get(name) or (default or "")

    return _ENV_PATTERN.sub(repl, value)


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    api_key_env: str | None = None
    json_mode: bool = True
    # Further keys, in order, for callers that fail over when a key's DAILY limit is reached
    # (finetune/teacher.py). The app itself always uses api_key_env.
    backup_key_envs: tuple[str, ...] = ()

    def api_key(self, env: Mapping[str, str]) -> str | None:
        if not self.api_key_env:
            return None
        return env.get(self.api_key_env) or None

    def api_keys(self, env: Mapping[str, str]) -> list[str]:
        """The primary key, then each backup key that is set (no duplicates)."""
        out: list[str] = []
        # Configured backups, then the <NAME>_2, <NAME>_3 ... convention, so a backup key in
        # .env works whichever models config is in use.
        numbered = [f"{self.api_key_env}_{i}" for i in range(2, 10)] if self.api_key_env else []
        for name in (self.api_key_env, *self.backup_key_envs, *numbered):
            key = env.get(name) if name else None
            if key and key not in out:
                out.append(key)
        return out

    def is_available(self, env: Mapping[str, str]) -> bool:
        """Local providers are always available; API providers need a key."""
        return self.api_key_env is None or bool(self.api_key(env))


@dataclass(frozen=True)
class ModelRef:
    provider: str
    model: str

    @classmethod
    def parse(cls, spec: str) -> "ModelRef":
        if "/" not in spec:
            raise ValueError(f"Model spec must look like 'provider/model', got {spec!r}")
        provider, model = spec.split("/", 1)
        return cls(provider=provider.strip(), model=model.strip())

    def __str__(self) -> str:
        return f"{self.provider}/{self.model}"


@dataclass(frozen=True)
class RoleConfig:
    name: str
    primary: ModelRef
    fallbacks: tuple[ModelRef, ...] = ()
    temperature: float = 0.3
    max_tokens: int = 600
    timeout_s: float = 60.0
    samples: int = 1
    dimensions: int | None = None
    reasoning_effort: str | None = None   # "none" turns thinking off for reasoning models (e.g. qwen3 on Ollama)

    @property
    def candidates(self) -> tuple[ModelRef, ...]:
        return (self.primary, *self.fallbacks)


@dataclass(frozen=True)
class Price:
    input_per_m: float       # USD per million prompt tokens
    output_per_m: float      # USD per million completion tokens


@dataclass
class ModelConfig:
    providers: dict[str, Provider]
    roles: dict[str, RoleConfig]
    env: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    pricing: dict[str, Price] = field(default_factory=dict)
    usd_to_inr: float = 85.0

    def cost_usd(self, model: str, prompt_tokens: int | None, completion_tokens: int | None) -> float | None:
        """Cost of one call: 0 for local models, None when an API model has no price."""
        provider = self.providers.get(model.split("/", 1)[0])
        if provider is not None and provider.api_key_env is None:
            return 0.0
        price = self.pricing.get(model)
        if price is None:
            return None
        return ((prompt_tokens or 0) * price.input_per_m + (completion_tokens or 0) * price.output_per_m) / 1_000_000

    def role(self, name: str) -> RoleConfig:
        if name not in self.roles:
            raise KeyError(f"Unknown model role {name!r}; expected one of {sorted(self.roles)}")
        return self.roles[name]

    def available_candidates(self, role: str) -> list[tuple[Provider, ModelRef]]:
        """Models for a role, in order, skipping providers without a key."""
        out: list[tuple[Provider, ModelRef]] = []
        for ref in self.role(role).candidates:
            provider = self.providers.get(ref.provider)
            if provider is None:
                raise KeyError(f"Role {role!r} uses unknown provider {ref.provider!r}")
            if provider.is_available(self.env):
                out.append((provider, ref))
        return out

    def describe(self) -> dict[str, Any]:
        """What each role will actually use right now (for the settings page)."""
        result: dict[str, Any] = {}
        for name in self.roles:
            usable = self.available_candidates(name)
            result[name] = {
                "active": str(usable[0][1]) if usable else None,
                "candidates": [str(ref) for _, ref in usable],
                "mode": ("local" if usable and usable[0][0].api_key_env is None else "api")
                if usable
                else "unavailable",
            }
        return result


def load_config(
    path: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> ModelConfig:
    env = dict(os.environ if env is None else env)
    path = Path(path or env.get("MODELS_CONFIG") or DEFAULT_CONFIG_PATH)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    providers: dict[str, Provider] = {}
    for name, spec in (raw.get("providers") or {}).items():
        providers[name] = Provider(
            name=name,
            base_url=_expand_env(str(spec["base_url"]), env).rstrip("/"),
            api_key_env=spec.get("api_key_env"),
            json_mode=bool(spec.get("json_mode", True)),
            backup_key_envs=tuple(spec.get("backup_key_envs") or ()),
        )

    roles: dict[str, RoleConfig] = {}
    for name, spec in (raw.get("roles") or {}).items():
        override = env.get(f"LLM_{name.upper()}_MODEL")
        primary = ModelRef.parse(override or spec["primary"])
        fallbacks = tuple(ModelRef.parse(s) for s in (spec.get("fallbacks") or []))
        if override:
            # An explicit override wins; keep the configured primary as a fallback.
            configured = ModelRef.parse(spec["primary"])
            if configured != primary:
                fallbacks = (configured, *fallbacks)
        roles[name] = RoleConfig(
            name=name,
            primary=primary,
            fallbacks=fallbacks,
            temperature=float(spec.get("temperature", 0.3)),
            max_tokens=int(spec.get("max_tokens", 600)),
            timeout_s=float(spec.get("timeout_s", 60)),
            samples=int(env.get(f"LLM_{name.upper()}_SAMPLES") or spec.get("samples", 1)),
            dimensions=spec.get("dimensions"),
            reasoning_effort=spec.get("reasoning_effort"),
        )

    missing = [r for r in ROLES if r not in roles]
    if missing:
        raise ValueError(f"models config is missing roles: {missing}")
    pricing = {name: Price(float(p.get("input_per_m", 0)), float(p.get("output_per_m", 0)))
               for name, p in (raw.get("pricing") or {}).items()}
    usd_to_inr = float(_expand_env(str(raw.get("usd_to_inr", 85.0)), env) or 85.0)
    return ModelConfig(providers=providers, roles=roles, env=env, pricing=pricing, usd_to_inr=usd_to_inr)
