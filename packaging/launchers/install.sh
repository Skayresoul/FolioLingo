#!/bin/sh
set -eu
root=$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd)
python_bin=$(command -v python3 || true)
if [ -z "$python_bin" ]; then
    printf '%s\n' 'Please install 64-bit Python 3.11+ with venv and pip.' >&2
    exit 1
fi
exec "$python_bin" -I -X utf8 "$root/packaging/bootstrap.py" "$@"
