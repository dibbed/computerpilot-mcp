#!/usr/bin/env sh
set -u

PROJECT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$PROJECT_ROOT" || exit 1

VENV_PYTHON="$PROJECT_ROOT/.venv/bin/python"
if [ ! -x "$VENV_PYTHON" ]; then
    printf '%s\n' '[1/5] Creating Python virtual environment...'
    PYTHON_BIN=${PYTHON_BIN:-}
    if [ -z "$PYTHON_BIN" ]; then
        if command -v python3.12 >/dev/null 2>&1; then
            PYTHON_BIN=$(command -v python3.12)
        elif command -v python3.11 >/dev/null 2>&1; then
            PYTHON_BIN=$(command -v python3.11)
        elif command -v python3 >/dev/null 2>&1; then
            PYTHON_BIN=$(command -v python3)
        elif command -v python >/dev/null 2>&1; then
            PYTHON_BIN=$(command -v python)
        else
            printf '%s\n' 'ERROR: Python 3.11 or newer is required but was not found.' >&2
            exit 10
        fi
    fi
    "$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 12)' || {
        printf '%s\n' 'ERROR: Python 3.11 or newer is required. Set PYTHON_BIN to a supported interpreter.' >&2
        exit 12
    }
    "$PYTHON_BIN" -m venv "$PROJECT_ROOT/.venv" || exit 11
else
    printf '%s\n' '[1/5] Virtual environment found.'
fi

"$VENV_PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 12)' || {
    printf '%s\n' 'ERROR: Recreate the virtual environment with Python 3.11 or newer. Preserve runtime state.' >&2
    exit 12
}

if [ "${MCP_START_VALIDATE_ONLY:-0}" = "1" ]; then
    "$VENV_PYTHON" -m scripts.bootstrap
    exit $?
fi

# All runtime children inherit a single capacity policy; explicit overrides win.
export MCP_MAX_RUNNING_JOBS="${MCP_MAX_RUNNING_JOBS:-8}"
export MCP_MAX_RUNNING_ANALYZERS="${MCP_MAX_RUNNING_ANALYZERS:-4}"

failures=0
manual_start=
[ "${MCP_AUTOMATIC_START:-0}" = "1" ] || manual_start=--manual-start
while :; do
    "$VENV_PYTHON" -m scripts.bootstrap --start ${manual_start:+$manual_start}
    code=$?
    manual_start=
    case "$code" in
        12|13|18|130|143) exit "$code" ;;
    esac

    failures=$((failures + 1))
    retry=5
    [ "$failures" -ge 2 ] && retry=10
    [ "$failures" -ge 3 ] && retry=30
    [ "$failures" -ge 4 ] && retry=60

    printf '\nMCP exited with code %s. Restarting in %s seconds...\n' "$code" "$retry"
    printf '%s\n' 'Press Ctrl+C to stop.'
    sleep "$retry" || exit 130
done
