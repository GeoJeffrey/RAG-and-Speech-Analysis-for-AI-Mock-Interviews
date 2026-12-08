"""Set up, start, stop and check the app on one machine (Windows, macOS, Linux).

Run through the wrappers, which create the Python environment first:

    scripts/setup.ps1 | setup.sh    [--profile auto|cpu|gpu6|api] [--skip-models] [--skip-web]
    scripts/start.ps1 | start.sh    [--api-port 8000] [--web-port 3000] [--no-web]
    scripts/stop.ps1  | stop.sh
    scripts/doctor.ps1 | doctor.sh

Everything is idempotent: setup can run again after a pull or a profile change. Nothing here
prints an API key.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
API_DIR = ROOT / "apps" / "api"
WEB_DIR = ROOT / "apps" / "web"
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"
RUN_DIR = ROOT / ".run"
PIDS = RUN_DIR / "pids.json"
WINDOWS = os.name == "nt"
PY_MIN, PY_MAX = (3, 12), (3, 14)
NODE_MIN = 20

# Hardware profiles: written into .env between these markers (config/models.yaml is not changed).
BEGIN, END = "# >>> profile (written by scripts/setup; edit with --profile) >>>", "# <<< profile <<<"
PROFILES: dict[str, dict[str, str]] = {
    # No GPU: the smallest tested model for every language job, small Whisper models on the CPU.
    "cpu": {
        "LLM_CHAT_MODEL": "ollama/qwen2.5:1.5b", "LLM_QGEN_MODEL": "ollama/qwen2.5:1.5b",
        "LLM_JUDGE_MODEL": "ollama/qwen2.5:1.5b", "LLM_EMBED_MODEL": "ollama/nomic-embed-text",
        "WHISPER_MODEL": "base.en", "WHISPER_PARTIAL_MODEL": "tiny.en", "WHISPER_DEVICE": "cpu",
    },
    # A 6 GB NVIDIA laptop GPU: the language model measured in docs/LOCAL_MODELS.md. Embeddings use
    # nomic-embed-text, whose 768 dimensions match config/models.yaml and the database column.
    "gpu6": {
        "LLM_CHAT_MODEL": "ollama/qwen2.5:1.5b", "LLM_QGEN_MODEL": "ollama/qwen2.5:1.5b",
        "LLM_JUDGE_MODEL": "ollama/qwen2.5:1.5b", "LLM_EMBED_MODEL": "ollama/nomic-embed-text",
    },
    # No Ollama: Groq for every language job (GROQ_API_KEY in .env); retrieval falls back to
    # keyword search because Groq has no embedding model (as on the hosted demo).
    "api": {
        "LLM_CHAT_MODEL": "groq/openai/gpt-oss-20b", "LLM_QGEN_MODEL": "groq/openai/gpt-oss-20b",
        "LLM_JUDGE_MODEL": "groq/openai/gpt-oss-120b", "LLM_EMBED_MODEL": "",
        "WHISPER_MODEL": "base.en", "WHISPER_DEVICE": "cpu",
    },
}
ROLES = ("chat", "qgen", "judge", "embed")


def script(name: str) -> str:
    return f"scripts\\{name}.ps1" if WINDOWS else f"scripts/{name}.sh"


# ── output ────────────────────────────────────────────────────────────────────

def say(msg: str = "") -> None:
    print(msg, flush=True)


def ok(msg: str) -> None:
    say(f"  [ok]   {msg}")


def warn(msg: str, fix: str = "") -> None:
    say(f"  [warn] {msg}" + (f"\n         fix: {fix}" if fix else ""))


def fail(msg: str, fix: str = "") -> None:
    say(f"  [FAIL] {msg}" + (f"\n         fix: {fix}" if fix else ""))


# ── .env ──────────────────────────────────────────────────────────────────────

def read_env(path: Path = ENV_FILE) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*)$", line)
        if m:
            values[m.group(1)] = m.group(2).split(" #")[0].strip().strip('"').strip("'")
    return values


def set_env_var(text: str, key: str, value: str) -> str:
    """Set KEY=value outside the profile block: replace the first assignment, else append."""
    pattern = re.compile(rf"^{key}=.*$", re.M)
    if pattern.search(text):
        return pattern.sub(f"{key}={value}", text, count=1)
    return text.rstrip("\n") + f"\n{key}={value}\n"


def write_profile(text: str, profile: str) -> str:
    block = [BEGIN, f"# profile: {profile}"] + [f"{k}={v}" for k, v in PROFILES[profile].items()] + [END]
    if BEGIN in text and END in text:
        start, end = text.index(BEGIN), text.index(END) + len(END)
        return text[:start] + "\n".join(block) + text[end:]
    return text.rstrip("\n") + "\n\n" + "\n".join(block) + "\n"


def current_profile() -> str | None:
    if not ENV_FILE.exists():
        return None
    m = re.search(r"^# profile: (\w+)$", ENV_FILE.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else None


def prepare_env(profile: str) -> dict[str, str]:
    created = not ENV_FILE.exists()
    text = ENV_EXAMPLE.read_text(encoding="utf-8") if created else ENV_FILE.read_text(encoding="utf-8")
    jwt = read_env(ENV_EXAMPLE if created else ENV_FILE).get("JWT_SECRET", "")
    if len(jwt) < 32 or jwt.startswith("replace-with"):
        text = set_env_var(text, "JWT_SECRET", secrets.token_urlsafe(48))
        ok("generated a random JWT_SECRET")
    current = read_env(ENV_FILE) if not created else {}
    if not current.get("DEMO_EMAIL"):
        text = set_env_var(text, "DEMO_EMAIL", "demo@example.com")
    if not current.get("DEMO_PASSWORD"):
        text = set_env_var(text, "DEMO_PASSWORD", secrets.token_urlsafe(9))
    text = write_profile(text, profile)
    ENV_FILE.write_text(text, encoding="utf-8")
    ok(f"{'created' if created else 'updated'} .env (profile {profile})")
    return read_env()


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The process environment for the app: .env underneath, real environment variables win."""
    env = {**read_env(), **os.environ}
    env.update(extra or {})
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(API_DIR)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


# ── tools ─────────────────────────────────────────────────────────────────────

def run(cmd: list[str], cwd: Path = ROOT, env: dict[str, str] | None = None, check: bool = True,
        quiet: bool = False) -> subprocess.CompletedProcess:
    say(f"  $ {' '.join(str(c) for c in cmd)}")
    return subprocess.run([str(c) for c in cmd], cwd=cwd, env=env or child_env(), check=check,
                          stdout=subprocess.DEVNULL if quiet else None)


def which(name: str) -> str | None:
    return shutil.which(name) or (shutil.which(f"{name}.cmd") if WINDOWS else None)


def node_version() -> tuple[int, ...] | None:
    node = which("node")
    if not node:
        return None
    out = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip().lstrip("v")
    return tuple(int(x) for x in out.split(".")[:2] if x.isdigit()) or None


def ollama_url(env: dict[str, str]) -> str:
    base = env.get("OLLAMA_BASE_URL") or "http://localhost:11434/v1"
    return re.sub(r"/v1/?$", "", base.rstrip("/"))


def ollama_tags(env: dict[str, str]) -> set[str] | None:
    try:
        with urllib.request.urlopen(ollama_url(env) + "/api/tags", timeout=3) as r:
            models = json.load(r).get("models", [])
    except (urllib.error.URLError, OSError, ValueError):
        return None
    names = set()
    for m in models:
        names.add(m["name"])
        if m["name"].endswith(":latest"):
            names.add(m["name"][: -len(":latest")])
    return names


def keyword_search_only() -> bool:
    """Profile api has no embedding model: retrieval uses keyword search (BM25) instead."""
    return current_profile() == "api"


def models_needed(env: dict[str, str]) -> dict[str, str]:
    """role -> Ollama tag, for roles whose primary model runs in Ollama (with .env overrides)."""
    from core.llm.config import load_config

    config = load_config(env={**env})
    needed = {}
    for role in ROLES:
        r = config.roles.get(role)
        if role == "embed" and keyword_search_only():
            continue
        if r and r.primary.provider == "ollama":
            needed[role] = r.primary.model
    return needed


def warm_up(env: dict[str, str], tag: str, embed: bool) -> bool:
    path, body = (("/api/embed", {"model": tag, "input": "warm up"}) if embed else
                  ("/api/generate", {"model": tag, "prompt": "Say OK.", "stream": False, "options": {"num_predict": 2}}))
    request = urllib.request.Request(ollama_url(env) + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=300) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def gpu() -> str | None:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None
    out = subprocess.run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader"], capture_output=True,
                         text=True)
    return out.stdout.strip().splitlines()[0] if out.returncode == 0 and out.stdout.strip() else None


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def http_ok(url: str, timeout: float = 3) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status < 500
    except (urllib.error.URLError, OSError):
        return False


# ── setup ─────────────────────────────────────────────────────────────────────

def check_prereqs(profile: str, skip_models: bool, skip_web: bool) -> bool:
    say("Prerequisites")
    good = True
    v = sys.version_info[:2]
    if PY_MIN <= v <= PY_MAX:
        ok(f"Python {platform.python_version()}")
    else:
        fail(f"Python {platform.python_version()} (need 3.12 to 3.14)",
             "install Python 3.12 (python.org, `winget install Python.Python.3.12`, `brew install python@3.12`)")
        good = False
    nv = node_version()
    if skip_web:
        warn("web app skipped (--skip-web)")
    elif nv and nv[0] >= NODE_MIN:
        ok(f"Node {'.'.join(map(str, nv))}")
    else:
        fail(f"Node {NODE_MIN}+ not found" if not nv else f"Node {'.'.join(map(str, nv))} is too old (need {NODE_MIN}+)",
             "install Node 20 LTS from nodejs.org, or `nvm install` (reads .nvmrc)")
        good = False
    if profile == "api":
        ok("Ollama not needed (profile api)")
    elif which("ollama"):
        ok("Ollama installed")
    elif skip_models:
        warn("Ollama not found (models skipped)", "install from https://ollama.com/download")
    else:
        fail("Ollama not found", "install from https://ollama.com/download, or use --profile api (Groq key)")
        good = False
    g = gpu()
    if g:
        ok(f"NVIDIA GPU: {g}")
    elif profile == "gpu6":
        warn("profile gpu6 but no NVIDIA GPU found (models will run on the CPU, slowly)", "use --profile cpu")
    else:
        ok("no NVIDIA GPU (not needed for this profile)")
    if which("docker"):
        ok("Docker installed (optional: the coding round's sandbox, docker compose)")
    else:
        ok("Docker not found (optional)")
    return good


def web_build(api_url: str) -> None:
    marker = WEB_DIR / ".next" / "api-url.txt"
    if marker.exists() and marker.read_text(encoding="utf-8").strip() == api_url and (WEB_DIR / ".next" / "BUILD_ID").exists():
        ok(f"web app already built for {api_url}")
        return
    run([which("npm"), "run", "build"], cwd=WEB_DIR, env=child_env({"NEXT_PUBLIC_API_URL": api_url}))
    marker.write_text(api_url, encoding="utf-8")


def setup(args: argparse.Namespace) -> int:
    profile = args.profile
    if profile == "auto":
        profile = current_profile() or ("gpu6" if gpu() else "cpu")
    say(f"Setting up the AI Mock Interview app (profile: {profile})\n")
    if not check_prereqs(profile, args.skip_models, args.skip_web):
        say("\nFix the items marked FAIL and run setup again.")
        return 1

    say("\nBackend packages")
    run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r",
         API_DIR / "requirements.txt"])
    ok("installed apps/api/requirements.txt")

    say("\nConfiguration")
    env = prepare_env(profile)
    if profile == "api" and not env.get("GROQ_API_KEY"):
        warn("GROQ_API_KEY is empty: interviews need it with profile api",
             "create a free key at https://console.groq.com/keys and put it in .env")

    if not args.skip_web:
        say("\nWeb app")
        lock = WEB_DIR / "package-lock.json"
        installed = WEB_DIR / "node_modules" / ".package-lock.json"
        if installed.exists() and installed.stat().st_mtime >= lock.stat().st_mtime:
            ok("node_modules up to date")
        else:
            run([which("npm"), "ci", "--no-audit", "--no-fund"], cwd=WEB_DIR)
        if (WEB_DIR / "public" / "mediapipe").exists():
            ok("MediaPipe models present (eye contact and posture)")
        elif run([which("npm"), "run", "fetch-models"], cwd=WEB_DIR, check=False).returncode != 0:
            warn("could not download the MediaPipe models: camera feedback will be off",
                 "allow cdn.jsdelivr.net and storage.googleapis.com, then `npm run fetch-models` in apps/web")
        web_build(api_url(args.api_port))

    say("\nModels")
    needed = models_needed(child_env())
    if not needed:
        ok("no Ollama models needed for this profile")
    elif args.skip_models:
        warn(f"skipped pulling {', '.join(sorted(set(needed.values())))} (--skip-models)")
    else:
        tags = ollama_tags(env)
        if tags is None:
            warn("Ollama is installed but not running; starting `ollama serve`")
            start_detached("ollama", [which("ollama"), "serve"], ROOT, child_env())
            for _ in range(20):
                time.sleep(1)
                if (tags := ollama_tags(env)) is not None:
                    break
        if tags is None:
            fail("Ollama is not reachable at " + ollama_url(env), "start the Ollama app, then run setup again")
            return 1
        for tag in sorted(set(needed.values())):
            if tag in tags:
                ok(f"{tag} already pulled")
            else:
                run([which("ollama"), "pull", tag])
        # Load each model once: the first load after a download can take over a minute, longer
        # than the app's per-call timeout, so it happens here rather than in the first interview.
        for tag, embed in sorted({(tag, role == "embed") for role, tag in needed.items()}):
            if warm_up(env, tag, embed=embed):
                ok(f"{tag} loads")
            else:
                warn(f"{tag} did not answer a test request", "run scripts/doctor; check `ollama ps` and the Ollama log")

    say("\nDatabase")
    run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=API_DIR)
    ok("migrations applied")
    run([sys.executable, "seed_demo.py"], cwd=API_DIR)

    say("\nDone. Next:")
    say(f"  {script('start')}     start the app")
    say(f"  {script('doctor')}    check everything")
    say(f"  Demo account: {env.get('DEMO_EMAIL')} (password: DEMO_PASSWORD in .env)")
    return 0


# ── start / stop ──────────────────────────────────────────────────────────────

def api_url(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def start_detached(name: str, cmd: list[str], cwd: Path, env: dict[str, str]) -> int:
    RUN_DIR.mkdir(exist_ok=True)
    log = open(RUN_DIR / f"{name}.log", "ab")
    kwargs: dict = {"cwd": cwd, "env": env, "stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
    if WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | 0x08000000   # no console window
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen([str(c) for c in cmd], **kwargs).pid


def load_pids() -> dict[str, int]:
    data = json.loads(PIDS.read_text()) if PIDS.exists() else {}
    return {k: v for k, v in data.items() if isinstance(v, int)}


def running_ports() -> dict[str, int]:
    return (json.loads(PIDS.read_text()).get("ports") or {}) if PIDS.exists() else {}


def alive(pid: int) -> bool:
    if WINDOWS:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def wait_for(url: str, seconds: int, pid: int) -> bool:
    for _ in range(seconds):
        if http_ok(url):
            return True
        if not alive(pid):
            return False
        time.sleep(1)
    return False


def start(args: argparse.Namespace) -> int:
    if not ENV_FILE.exists():
        fail(".env not found", "run scripts/setup first")
        return 1
    running = {k: v for k, v in load_pids().items() if alive(v)}
    if running:
        fail(f"already running ({', '.join(running)})", "run scripts/stop first")
        return 1
    env = read_env()
    api_port = args.api_port or int(os.getenv("API_PORT") or env.get("API_PORT") or 8000)
    web_port = args.web_port or int(os.getenv("WEB_PORT") or env.get("WEB_PORT") or 3000)
    for port in (api_port,) + (() if args.no_web else (web_port,)):
        if not port_free(port):
            fail(f"port {port} is in use", "stop what uses it, or pick another with --api-port / --web-port")
            return 1
    web_origins = f"http://localhost:{web_port},http://127.0.0.1:{web_port}"
    cors = ",".join(o for o in [os.getenv("CORS_ORIGINS") or env.get("CORS_ORIGINS", ""), web_origins] if o)
    app_env = child_env({"CORS_ORIGINS": cors})
    pids: dict = {"ports": {"API": api_port, "web": web_port}}

    say("Starting the API")
    pids["api"] = start_detached("api", [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                                         "--port", str(api_port)], API_DIR, app_env)
    PIDS.write_text(json.dumps(pids))
    if not wait_for(api_url(api_port) + "/health", 120, pids["api"]):
        fail("the API did not start", f"see {RUN_DIR / 'api.log'}")
        stop(argparse.Namespace())
        return 1
    ok(f"API on {api_url(api_port)}")

    if app_env.get("REDIS_URL"):
        pids["worker"] = start_detached("worker", [sys.executable, "-m", "arq", "workers.worker.WorkerSettings"],
                                        ROOT, app_env)
        PIDS.write_text(json.dumps(pids))
        ok("worker started (REDIS_URL is set)")
    else:
        ok("no REDIS_URL: background jobs run inside the API, no separate worker needed")

    if not args.no_web:
        say("Starting the web app")
        web_build(api_url(api_port))
        pids["web"] = start_detached("web", [which("npm"), "run", "start", "--", "--port", str(web_port)], WEB_DIR,
                                     child_env())
        PIDS.write_text(json.dumps(pids))
        if not wait_for(f"http://localhost:{web_port}", 120, pids["web"]):
            fail("the web app did not start", f"see {RUN_DIR / 'web.log'}")
            stop(argparse.Namespace())
            return 1
        ok(f"web app on http://localhost:{web_port}")

    say(f"\nOpen http://localhost:{web_port}  (API {api_url(api_port)}, docs {api_url(api_port)}/docs)")
    say(f"Logs in {RUN_DIR}. Stop with {script('stop')}.")
    return 0


def stop(_: argparse.Namespace) -> int:
    pids = load_pids()
    if not pids:
        say("Nothing to stop.")
        return 0
    for name, pid in pids.items():
        if not isinstance(pid, int) or not alive(pid):
            continue
        if WINDOWS:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            try:
                os.killpg(pid, signal.SIGTERM)
            except OSError:
                pass
        ok(f"stopped {name} (pid {pid})")
    PIDS.unlink(missing_ok=True)
    return 0


# ── doctor ────────────────────────────────────────────────────────────────────

def doctor(_: argparse.Namespace) -> int:
    problems = 0
    say("Environment")
    v = sys.version_info[:2]
    if PY_MIN <= v <= PY_MAX:
        ok(f"Python {platform.python_version()} ({sys.executable})")
    else:
        fail(f"Python {platform.python_version()}", "use Python 3.12-3.14 and run setup again")
        problems += 1
    try:
        import fastapi  # noqa: F401
        import faster_whisper  # noqa: F401
        ok("backend packages installed")
    except ImportError as e:
        fail(f"backend packages missing ({e.name})", "run scripts/setup"); problems += 1
    nv = node_version()
    if nv and nv[0] >= NODE_MIN:
        ok(f"Node {'.'.join(map(str, nv))}")
    else:
        fail("Node 20+ not found", "install Node 20 LTS"); problems += 1
    if (WEB_DIR / ".next" / "BUILD_ID").exists():
        ok("web app built")
    else:
        warn("web app not built yet", "scripts/start builds it, or run setup")

    say("\nConfiguration")
    if not ENV_FILE.exists():
        fail(".env missing", "run scripts/setup"); return 1
    env = child_env()
    jwt = env.get("JWT_SECRET", "")
    if len(jwt) >= 32 and not jwt.startswith("replace-with"):
        ok("JWT_SECRET set")
    else:
        fail("JWT_SECRET is missing or a placeholder", "run scripts/setup (it generates one)"); problems += 1
    ok(f"profile: {current_profile() or 'none (config/models.yaml defaults)'}")

    say("\nModels")
    from core.llm.config import load_config
    config = load_config(env=env)
    for role in ROLES:
        r = config.roles.get(role)
        if not r:
            continue
        if role == "embed" and keyword_search_only():
            ok("embed: none, retrieval uses keyword search (profile api)")
            continue
        p = config.providers.get(r.primary.provider)
        if r.primary.provider != "ollama" and p is not None and p.api_key_env and not env.get(p.api_key_env):
            fail(f"{role}: {r.primary.provider}/{r.primary.model} but {p.api_key_env} is empty",
                 f"add {p.api_key_env} to .env"); problems += 1
        else:
            ok(f"{role}: {r.primary.provider}/{r.primary.model}")
    needed = models_needed(env)
    if needed:
        tags = ollama_tags(env)
        if tags is None:
            fail(f"Ollama not reachable at {ollama_url(env)}", "start the Ollama app (or `ollama serve`)"); problems += 1
        else:
            ok(f"Ollama reachable at {ollama_url(env)}")
            for tag in sorted(set(needed.values())):
                if tag in tags:
                    ok(f"model {tag} present")
                else:
                    fail(f"model {tag} not pulled", f"ollama pull {tag}"); problems += 1
    g = gpu()
    ok(f"GPU: {g}" if g else "GPU: none found (CPU only)")

    say("\nDatabase")
    out = subprocess.run([sys.executable, "-m", "alembic", "current"], cwd=API_DIR, env=env, capture_output=True,
                         text=True)
    if out.returncode == 0 and "(head)" in out.stdout:
        ok("database reachable, migrations up to date")
    elif out.returncode == 0:
        fail("migrations not applied", "run scripts/setup (or `alembic upgrade head` in apps/api)"); problems += 1
    else:
        fail("database not reachable: " + (out.stderr.strip().splitlines() or ["?"])[-1][:200],
             "check DATABASE_URL in .env"); problems += 1

    say("\nPorts")
    running = {k: v for k, v in load_pids().items() if alive(v)}
    ports = running_ports() if running else {}
    for name, default in (("API", int(env.get("API_PORT") or 8000)), ("web", int(env.get("WEB_PORT") or 3000))):
        port = ports.get(name, default)
        if running:
            ok(f"{name} port {port}: this app is running there")
        elif port_free(port):
            ok(f"{name} port {port} free")
        else:
            fail(f"{name} port {port} in use by another program",
                 "close it, or start with --api-port / --web-port"); problems += 1

    say("\nMicrophone and camera")
    say("  - Use Chrome or Edge on http://localhost (a secure context, so the browser may ask for both).")
    say("  - Windows: Settings > Privacy & security > Microphone/Camera must allow desktop browsers;")
    say("    check the input device is not muted (Sound settings > Input).")
    say("  - Camera black: close other apps using it (Teams, Zoom, OBS). The interview works without it.")
    say(f"\n{'No problems found.' if not problems else f'{problems} problem(s) found.'}")
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup")
    s.add_argument("--profile", choices=["auto", *PROFILES], default="auto",
                   help="auto: keep the current profile, else gpu6 with an NVIDIA GPU, else cpu")
    s.add_argument("--skip-models", action="store_true", help="do not pull Ollama models")
    s.add_argument("--skip-web", action="store_true", help="do not install or build the web app")
    s.add_argument("--api-port", type=int, default=int(os.getenv("API_PORT") or read_env().get("API_PORT") or 8000))
    st = sub.add_parser("start")
    st.add_argument("--api-port", type=int)
    st.add_argument("--web-port", type=int)
    st.add_argument("--no-web", action="store_true")
    sub.add_parser("stop")
    sub.add_parser("doctor")
    args = ap.parse_args(argv)
    return {"setup": setup, "start": start, "stop": stop, "doctor": doctor}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
