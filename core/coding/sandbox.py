"""Run candidate code against test inputs, outside the API process.

Two backends:

* docker (preferred): a throwaway container per run with no network, 128 MB of
  memory and no swap, half a CPU, a process limit, a read-only filesystem, all
  capabilities dropped and a non-root user. The code gets 5 seconds.
* subprocess (fallback when Docker is not available): a child process with a
  5 s time limit, 128 MB of memory (rlimits on Linux and macOS, a Job Object on
  Windows), an empty environment and a temporary working folder. The network
  is blocked inside the harness only, which is NOT a security boundary: use
  this mode for your own practice, not for untrusted users. The UI says so.

CODING_SANDBOX=auto (default) picks docker when `docker info` works, else
subprocess; set docker or subprocess to force one.

Only test inputs go into the sandbox. Expected outputs stay here and are
compared after the run, so code cannot read the answers.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
HARNESS = {"python": HERE / "harness_py.py", "javascript": HERE / "harness_js.js"}
LANGUAGES = tuple(HARNESS)
TIMEOUT_S = 5.0
MEMORY_MB = 128
DOCKER_START_GRACE_S = 15.0       # container start-up is not counted against the code's 5 s
IMAGES = {"python": os.getenv("CODING_PYTHON_IMAGE", "python:3.12-alpine"),
          "javascript": os.getenv("CODING_NODE_IMAGE", "node:20-alpine")}
MAX_CODE_CHARS = 20_000
MAX_OUTPUT_BYTES = 2_000_000


@dataclass
class CaseResult:
    i: int
    ok: bool
    got: Any = None
    error: str | None = None
    ms: float | None = None
    stdout: str = ""


@dataclass
class RunResult:
    status: str                    # ok | compile_error | timeout | memory_limit | error
    sandbox: str                   # docker | subprocess
    passed: int
    total: int
    cases: list[CaseResult] = field(default_factory=list)
    runtime_ms: int = 0
    message: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# ── backend choice ──────────────────────────────────────────────────────────
@lru_cache
def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        # The sandbox images are Linux images: a daemon in Windows-containers mode cannot run them.
        info = subprocess.run(["docker", "info", "--format", "{{.OSType}}"], capture_output=True, text=True,
                              timeout=10)
        return info.returncode == 0 and info.stdout.strip() == "linux"
    except (OSError, subprocess.SubprocessError):
        return False


def backend() -> str:
    choice = os.getenv("CODING_SANDBOX", "auto").strip().lower()
    if choice in ("docker", "subprocess"):
        return choice
    return "docker" if docker_available() else "subprocess"


# ── comparison ──────────────────────────────────────────────────────────────
def normalise(value: Any) -> Any:
    """JSON round trip: tuples become lists, so Python and JavaScript answers compare alike."""
    return json.loads(json.dumps(value))


def matches(got: Any, expected: Any, compare: str = "exact") -> bool:
    got, expected = normalise(got), normalise(expected)
    if compare == "unordered" and isinstance(got, list) and isinstance(expected, list):
        key = lambda x: json.dumps(x, sort_keys=True)  # noqa: E731
        return sorted(got, key=key) == sorted(expected, key=key)
    if isinstance(got, bool) or isinstance(expected, bool):
        return type(got) is type(expected) and got == expected
    return got == expected


# ── commands ────────────────────────────────────────────────────────────────
def _docker_cmd(language: str, mount: Path, name: str) -> list[str]:
    inner = {"python": ["python", "-I", "/sandbox/harness"],
             "javascript": ["node", f"--max-old-space-size={MEMORY_MB - 32}", "/sandbox/harness"]}[language]
    # --init: tini is PID 1. Without it `timeout` would be PID 1, and the kernel ignores a SIGKILL
    # sent to PID 1 from inside its own container, so an infinite loop would outlive the 5 s.
    return ["docker", "run", "--rm", "-i", "--init", "--name", name,
            "--network", "none", "--memory", f"{MEMORY_MB}m", "--memory-swap", f"{MEMORY_MB}m",
            "--cpus", "0.5", "--pids-limit", "64", "--read-only", "--tmpfs", "/tmp:rw,size=16m,noexec",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534:65534",
            "-v", f"{mount}:/sandbox:ro", IMAGES[language],
            "timeout", "-s", "KILL", str(int(TIMEOUT_S)), *inner]


def _local_cmd(language: str, harness: Path) -> list[str]:
    if language == "python":
        return [sys.executable, "-I", "-S", str(harness)]
    node = shutil.which("node")
    if not node:
        raise RuntimeError("JavaScript needs Node.js on this machine (or Docker).")
    return [node, f"--max-old-space-size={MEMORY_MB - 32}", str(harness)]


def _posix_limits(language: str):     # pragma: no cover - runs in the child
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (int(TIMEOUT_S) + 1, int(TIMEOUT_S) + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))
    if language == "python":         # V8 reserves far more address space than it uses: node uses its heap flag
        limit = MEMORY_MB * 1024 * 1024 + (64 << 20)      # + the interpreter's own mappings
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


class _WindowsJob:
    """A Job Object that caps the child's memory and kills it (and its children) when closed."""

    def __init__(self, memory_bytes: int) -> None:
        import ctypes
        from ctypes import wintypes

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("Basic", Basic), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32.CreateJobObjectW.restype = wintypes.HANDLE
        self.handle = self.k32.CreateJobObjectW(None, None)
        info = Extended()
        # PROCESS_MEMORY | KILL_ON_JOB_CLOSE | ACTIVE_PROCESS
        info.Basic.LimitFlags = 0x100 | 0x2000 | 0x8
        info.Basic.ActiveProcessLimit = 4
        info.ProcessMemoryLimit = memory_bytes
        ok = self.k32.SetInformationJobObject(wintypes.HANDLE(self.handle), 9, ctypes.byref(info),
                                              ctypes.sizeof(info))
        if not ok:
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")

    def assign(self, proc: subprocess.Popen) -> None:
        from ctypes import wintypes

        if not self.k32.AssignProcessToJobObject(wintypes.HANDLE(self.handle), wintypes.HANDLE(proc._handle)):  # type: ignore[attr-defined]
            raise OSError("AssignProcessToJobObject failed")

    def close(self) -> None:
        from ctypes import wintypes

        self.k32.CloseHandle(wintypes.HANDLE(self.handle))


# ── running ─────────────────────────────────────────────────────────────────
def _parse(stdout: bytes, token: str) -> tuple[dict[int, dict], str | None]:
    records: dict[int, dict] = {}
    fatal = None
    for line in stdout.decode("utf-8", "replace").splitlines():
        if not line.startswith(token + " "):
            continue
        try:
            rec = json.loads(line[len(token) + 1:])
        except json.JSONDecodeError:
            continue
        if "fatal" in rec:
            fatal = str(rec["fatal"])
        elif isinstance(rec.get("i"), int):
            records[rec["i"]] = rec
    return records, fatal


def run(language: str, code: str, function: str, tests: list[dict[str, Any]], *, compare: str = "exact",
        mode: str | None = None) -> RunResult:
    """Run `function` from `code` on each test's args; tests are {"args": [...], "expected": ...}.
    Blocking: call it from a worker thread (asyncio.to_thread)."""
    if language not in HARNESS:
        raise ValueError(f"language must be one of {LANGUAGES}")
    if len(code) > MAX_CODE_CHARS:
        return RunResult("error", mode or backend(), 0, len(tests), message="The code is too long.")
    mode = mode or backend()
    token = secrets.token_hex(8)
    spec = json.dumps({"code": code, "function": function, "tests": [t["args"] for t in tests], "token": token})
    started = time.perf_counter()
    timed_out, returncode, stderr = False, 0, b""
    with tempfile.TemporaryDirectory(prefix="coding-") as tmp:
        work = Path(tmp)
        harness = work / "harness"
        shutil.copyfile(HARNESS[language], harness)
        job = None
        if mode == "docker":
            # The container user (nobody) must be able to read the mounted harness.
            os.chmod(work, 0o755)
            os.chmod(harness, 0o644)
            name = f"coding-{uuid.uuid4().hex[:12]}"
            cmd, limit, kwargs = _docker_cmd(language, work, name), TIMEOUT_S + DOCKER_START_GRACE_S, {}
        else:
            name = ""
            cmd, limit = _local_cmd(language, harness), TIMEOUT_S
            env = {"PATH": os.environ.get("PATH", ""), "PYTHONIOENCODING": "utf-8"}
            if os.name == "nt":
                env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", r"C:\Windows")
                kwargs = {"env": env, "cwd": tmp, "creationflags": subprocess.CREATE_NO_WINDOW}
                job = _WindowsJob(MEMORY_MB * 1024 * 1024 * (1 if language == "python" else 2))
            else:
                kwargs = {"env": env, "cwd": tmp, "start_new_session": True,
                          "preexec_fn": lambda: _posix_limits(language)}
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
        try:
            if job is not None:
                job.assign(proc)        # before the code runs: the harness waits for stdin first
            try:
                out, stderr = proc.communicate(spec.encode(), timeout=limit)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill(proc, name)
                out, stderr = proc.communicate()
            returncode = proc.returncode
        finally:
            if job is not None:
                job.close()
    runtime_ms = int((time.perf_counter() - started) * 1000)
    out = out[:MAX_OUTPUT_BYTES]
    records, fatal = _parse(out, token)
    if mode == "docker" and returncode in (124, 137) and not timed_out:
        # busybox timeout kills with SIGKILL (137); so does the OOM killer. The clock tells them apart.
        timed_out = runtime_ms >= TIMEOUT_S * 1000 * 0.9 and not _oom_hint(stderr)
    return _result(mode, tests, records, fatal, compare, timed_out, returncode, stderr, runtime_ms)


def _oom_hint(stderr: bytes) -> bool:
    text = stderr.decode("utf-8", "replace").lower()
    return "memory" in text or "heap" in text


def _kill(proc: subprocess.Popen, container: str) -> None:
    if container:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=20)
    if os.name != "nt":
        import signal

        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    proc.kill()


def _result(mode: str, tests: list[dict], records: dict[int, dict], fatal: str | None, compare: str,
            timed_out: bool, returncode: int, stderr: bytes, runtime_ms: int) -> RunResult:
    total = len(tests)
    if fatal:
        return RunResult("compile_error", mode, 0, total, runtime_ms=runtime_ms, message=fatal)
    cases: list[CaseResult] = []
    memory_hit = False
    for i, test in enumerate(tests):
        rec = records.get(i)
        if rec is None:
            reason = "Time limit (5 s) reached before this test ran." if timed_out else "Not run: the program stopped."
            cases.append(CaseResult(i, False, error=reason))
            continue
        if "error" in rec:
            memory_hit = memory_hit or "memory" in str(rec["error"]).lower()
            cases.append(CaseResult(i, False, error=str(rec["error"]), ms=rec.get("ms"), stdout=rec.get("stdout", "")))
            continue
        cases.append(CaseResult(i, matches(rec.get("got"), test["expected"], compare), got=rec.get("got"),
                                ms=rec.get("ms"), stdout=rec.get("stdout", "")))
    passed = sum(c.ok for c in cases)
    err = stderr.decode("utf-8", "replace").strip()
    if timed_out:
        status, message = "timeout", "Time limit reached: the code ran for more than 5 seconds (an infinite loop?)."
    elif memory_hit or (returncode != 0 and len(records) < total and _oom_hint(stderr)) or (
            returncode in (137, -9) and len(records) < total):
        status, message = "memory_limit", f"Memory limit reached ({MEMORY_MB} MB)."
    elif returncode != 0 and len(records) < total:
        status, message = "error", (err.splitlines()[-1] if err else f"The program stopped (exit code {returncode}).")[:500]
    else:
        status, message = "ok", ""
    return RunResult(status, mode, passed, total, cases, runtime_ms, message)
