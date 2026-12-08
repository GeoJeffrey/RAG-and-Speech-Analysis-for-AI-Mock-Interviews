"""The Render Blueprint (render.yaml) against the final app: Groq for every chat role, the demo
account seeded on start, no secret values in the file, optional features left off."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))


def service(name):
    return next(s for s in BLUEPRINT["services"] if s["name"] == name)


def env(name):
    return {e["key"]: e for e in service(name)["envVars"]}


def test_api_uses_groq_for_every_model_role_it_can():
    from core.llm.config import load_config

    values = {k: v["value"] for k, v in env("interview-api").items() if "value" in v}
    config = load_config(env={**values, "GROQ_API_KEY": "set-on-render"})
    for role in ("chat", "qgen", "judge"):
        provider, _ = config.available_candidates(role)[0]
        assert provider.name == "groq", role
    # No embedding model on Groq: retrieval falls back to keyword search (docs/DEPLOY.md).
    assert all(p.name != "groq" for p, _ in config.available_candidates("embed"))


def test_secrets_are_asked_for_never_written():
    api = env("interview-api")
    for key in ("GROQ_API_KEY", "DEMO_PASSWORD", "CORS_ORIGINS", "GOOGLE_CLIENT_ID"):
        assert api[key].get("sync") is False and "value" not in api[key]
    assert api["JWT_SECRET"].get("generateValue") is True
    assert env("interview-web")["NEXT_PUBLIC_API_URL"].get("sync") is False


def test_demo_account_is_seeded_on_every_start():
    api = env("interview-api")
    assert service("interview-api")["dockerCommand"] == "sh start.sh"
    assert api["DEMO_EMAIL"]["value"] and api["DEMO_RESET_ON_START"]["value"] == "1"
    start = (ROOT / "apps" / "api" / "start.sh").read_text(encoding="utf-8")
    assert start.index("alembic upgrade head") < start.index("seed_demo.py") < start.index("uvicorn")


def test_optional_features_stay_off_on_the_public_demo():
    # The coding sandbox has no Docker on Render, and the local-process fallback is not a
    # security boundary; the rest are not needed for a demo. Unset means off.
    api = env("interview-api")
    for key in ("CODING_ROUND", "VOICE_EMOTION", "METRICS_ENABLED"):
        assert api.get(key, {}).get("value", "0") in ("0", "false")
