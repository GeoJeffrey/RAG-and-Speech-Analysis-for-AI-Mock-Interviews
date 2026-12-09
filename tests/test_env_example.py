"""Every environment variable the app reads is documented in .env.example.

Scans the app's code (API, core, worker, scripts, model config, web app) for the variables
it reads, the settings class for its fields, and config/models.yaml for key and override
names, and fails on any name missing from .env.example.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")

PY_DIRS = ["apps/api/app", "apps/api/seed_demo.py", "apps/api/reindex_embeddings.py", "core", "workers",
           "scripts", "finetune/publish_hf.py", "finetune/pull_hf.py"]
READ = re.compile(r"""(?:getenv|environ\.get|environ\[|env\.get)\(?\s*["']([A-Z][A-Z0-9_]+)["']""")
SHELL = re.compile(r"\$\{([A-Z][A-Z0-9_]+)")
WEB = re.compile(r"process\.env\.([A-Z][A-Z0-9_]+)")

# Set by the operating system, a host or the test tools, not by the user.
NOT_CONFIG = {"PATH", "SYSTEMROOT", "PYTHONPATH", "PYTHONIOENCODING", "CI", "HOME", "USERPROFILE",
              "TEST_REDIS_URL"}


def settings_fields() -> dict[str, str]:
    """Settings fields and their defaults, read from the source (importing it would load .env)."""
    source = (ROOT / "apps" / "api" / "app" / "settings.py").read_text(encoding="utf-8")
    body = source.split("class Settings(BaseSettings):", 1)[1]
    return dict(re.findall(r"^    ([a-z_]+): [^=\n]+= *([^#\n]+?)\s*(?:#.*)?$", body, flags=re.M))


def documented() -> set[str]:
    return set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", EXAMPLE, flags=re.M))


def python_files():
    for entry in PY_DIRS:
        path = ROOT / entry
        if path.is_file():
            yield path
        elif path.is_dir():
            yield from path.rglob("*.py")


def read_by_code() -> set[str]:
    names: set[str] = set()
    for path in python_files():
        names |= set(READ.findall(path.read_text(encoding="utf-8")))
    for path in [ROOT / "apps/api/start.sh", ROOT / "config/models.yaml"]:
        names |= set(SHELL.findall(path.read_text(encoding="utf-8")))
    web = ROOT / "apps" / "web"
    for folder in ("app", "components", "lib"):
        for path in (web / folder).rglob("*.ts*"):
            names |= set(WEB.findall(path.read_text(encoding="utf-8")))
    names |= {field.upper() for field in settings_fields()}
    models = yaml.safe_load((ROOT / "config" / "models.yaml").read_text(encoding="utf-8"))
    for provider in models["providers"].values():
        names |= {k for k in [provider.get("api_key_env"), *(provider.get("backup_key_envs") or [])] if k}
    for role in models["roles"]:
        names |= {f"LLM_{role.upper()}_MODEL", f"LLM_{role.upper()}_SAMPLES"}
    return names - NOT_CONFIG


def test_every_variable_the_code_reads_is_in_env_example():
    missing = sorted(read_by_code() - documented())
    assert not missing, f"add these to .env.example (with a comment): {missing}"


def test_scan_finds_known_variables():
    # Guards the scan itself: if these vanish, the patterns above stopped matching.
    found = read_by_code()
    for name in ("JWT_SECRET", "WHISPER_MODEL", "GROQ_API_KEY", "LLM_JUDGE_MODEL", "OLLAMA_BASE_URL",
                 "CODING_SANDBOX", "NEXT_PUBLIC_API_URL", "DEMO_RESET_ON_START", "API_PORT"):
        assert name in found, name


def test_env_example_has_no_real_values():
    for line in EXAMPLE.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]+)=(.*)$", line)
        if m and m.group(1).endswith(("_KEY", "_TOKEN", "_SECRET", "PASSWORD")):
            assert m.group(2) == "" or m.group(2).startswith("replace-with"), m.group(1)
    assert not re.search(r"gsk_[A-Za-z0-9]{20}|sk-[A-Za-z0-9]{20}|AIza[0-9A-Za-z_-]{30}|hf_[A-Za-z0-9]{30}", EXAMPLE)


def test_feature_flags_are_off_by_default():
    fields = settings_fields()
    # coding_round is the exception: the coding question is part of the interview now, CODING_ROUND=0 is its kill switch.
    assert fields["coding_round"] == "True"
    for flag in ("voice_emotion", "rate_limit_redis", "metrics_enabled", "study_mode"):
        assert fields[flag] == "False", flag
    assert "JWT_SECRET" in documented() and len(fields) > 20
