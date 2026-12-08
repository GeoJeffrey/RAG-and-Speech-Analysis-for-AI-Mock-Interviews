"""Runs inside the sandbox (a throwaway container or a limited subprocess),
never in the API process.

Reads {"code", "function", "tests": [args, ...], "token"} as JSON on stdin and
prints one line per test as it finishes: <token> {"i", "ok", "got" | "error", "ms", "stdout"}.
Expected outputs never enter the sandbox: the API compares them itself.
"""
import io
import json
import sys
import time
import traceback
from contextlib import redirect_stdout


def _block_network() -> None:
    import socket

    def blocked(*_a, **_k):
        raise OSError("network access is disabled in the sandbox")

    socket.socket = blocked
    socket.create_connection = blocked
    socket.getaddrinfo = blocked


def main() -> None:
    spec = json.loads(sys.stdin.read())
    out, token = sys.stdout, spec["token"]
    _block_network()

    def emit(record: dict) -> None:
        out.write(token + " " + json.dumps(record) + "\n")
        out.flush()

    ns: dict = {"__name__": "solution"}
    try:
        with redirect_stdout(io.StringIO()):
            exec(compile(spec["code"], "solution.py", "exec"), ns)
        fn = ns[spec["function"]]
    except KeyError:
        emit({"fatal": f"define a function named {spec['function']}"})
        return
    except BaseException:
        emit({"fatal": traceback.format_exc(limit=0).strip()[-800:]})
        return
    for i, args in enumerate(spec["tests"]):
        buf = io.StringIO()
        started = time.perf_counter()
        try:
            with redirect_stdout(buf):
                got = fn(*args)
            json.dumps(got)
            rec = {"i": i, "got": got}
        except MemoryError:
            rec = {"i": i, "error": "MemoryError: out of memory"}
        except BaseException as exc:
            rec = {"i": i, "error": f"{type(exc).__name__}: {exc}"[:500]}
        rec["ms"] = round((time.perf_counter() - started) * 1000, 2)
        rec["stdout"] = buf.getvalue()[:1000]
        emit(rec)


if __name__ == "__main__":
    main()
