#!/usr/bin/env bash
set -euo pipefail

project_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
install_python=false
check_only=false
for option in "$@"; do
  case "$option" in
    --install-python) install_python=true ;;
    --check-python) check_only=true ;;
    --help)
      echo "Usage: bash scripts/setup-voice.sh [--install-python] [--check-python]"
      echo "--install-python installs Homebrew python@3.11 only if no supported Python is found."
      echo "--check-python reports the interpreter without creating a venv or installing packages."
      exit 0 ;;
    *) echo "Unknown option: $option" >&2; exit 2 ;;
  esac
done

supported_python() {
  command -v "$1" >/dev/null 2>&1 &&
    "$1" -c 'import sys; raise SystemExit(not ((3, 10) <= sys.version_info[:2] < (3, 16)))' >/dev/null 2>&1
}

voice_python=""
versions=(3.11 3.12 3.13 3.14 3.15 3.10)
find_python() {
  local prefix version candidate
  # Homebrew versioned formulas may not be linked onto PATH.
  for prefix in "${HOMEBREW_PREFIX:-}" /opt/homebrew /usr/local; do
    [[ -n "$prefix" ]] || continue
    for version in "${versions[@]}"; do
      candidate="$prefix/opt/python@$version/bin/python$version"
      if supported_python "$candidate"; then voice_python="$candidate"; return 0; fi
    done
  done
  for version in "${versions[@]}"; do
    for candidate in "python$version" "/Library/Frameworks/Python.framework/Versions/$version/bin/python$version"; do
      if supported_python "$candidate"; then voice_python="$candidate"; return 0; fi
    done
  done
  if supported_python python3; then voice_python=python3; return 0; fi
  return 1
}

if [[ -n "${VOICE_PYTHON:-}" ]]; then
  if ! supported_python "$VOICE_PYTHON"; then
    echo "VOICE_PYTHON must name a working Python 3.10–3.15 executable." >&2
    exit 2
  fi
  voice_python="$VOICE_PYTHON"
elif ! find_python; then
  if "$install_python"; then
    voice_brew=""
    for candidate in brew /opt/homebrew/bin/brew /usr/local/bin/brew; do
      if command -v "$candidate" >/dev/null 2>&1; then voice_brew="$candidate"; break; fi
    done
    if [[ -z "$voice_brew" ]]; then
      echo "Homebrew was not found. Install Python 3.11 from python.org, then rerun setup." >&2
      exit 2
    fi
    "$voice_brew" install python@3.11
    if ! find_python; then
      echo "Python installation finished but no supported interpreter was found. Set VOICE_PYTHON to its full path." >&2
      exit 2
    fi
  else
    echo "No supported Python found; .venv-voice was not created." >&2
    echo "Install Python with Homebrew and finish setup: bash scripts/setup-voice.sh --install-python" >&2
    exit 2
  fi
fi

echo "Using Python: $voice_python"
"$voice_python" --version
if "$check_only"; then exit 0; fi

if [[ -e "$project_root/.venv-voice" ]]; then
  if ! supported_python "$project_root/.venv-voice/bin/python"; then
    echo "Existing .venv-voice is incomplete or unsupported. Move it aside before rerunning setup." >&2
    exit 2
  fi
else
  "$voice_python" -m venv "$project_root/.venv-voice"
fi

"$project_root/.venv-voice/bin/python" -m pip install -r "$project_root/requirements-voice.txt"
echo "Voice environment created. Next: .venv-voice/bin/python -m emi_agent.voice download-files"
