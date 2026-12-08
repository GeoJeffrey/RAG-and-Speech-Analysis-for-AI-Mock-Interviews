# Shared by the shell scripts: the repo's virtual environment Python, created on first use.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_PY="$ROOT/.venv/bin/python"

find_base_python() {
  for name in python3.12 python3.13 python3.14 python3 python; do
    if command -v "$name" >/dev/null 2>&1 &&
       "$name" -c 'import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] <= (3, 14) else 1)' 2>/dev/null; then
      command -v "$name"; return 0
    fi
  done
  return 1
}

venv_python() {
  if [ -x "$VENV_PY" ]; then echo "$VENV_PY"; return 0; fi
  if [ "${1:-}" != "--create" ]; then
    echo "No Python environment yet: run scripts/setup.sh first." >&2; exit 1
  fi
  base="$(find_base_python)" || {
    echo "Python 3.12, 3.13 or 3.14 was not found." >&2
    echo "  fix: macOS: brew install python@3.12   Ubuntu/Debian: sudo apt install python3.12 python3.12-venv" >&2
    exit 1
  }
  echo "Creating .venv with $base" >&2
  "$base" -m venv "$ROOT/.venv" >&2 || {
    echo "Could not create .venv. On Ubuntu/Debian: sudo apt install python3.12-venv" >&2; exit 1
  }
  "$VENV_PY" -m pip install --disable-pip-version-check -q --upgrade pip >&2
  echo "$VENV_PY"
}
