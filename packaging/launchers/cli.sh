#!/bin/sh
set -eu
root=$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd)
if [ ! -x "$root/.venv/bin/python" ]; then
    printf '%s\n' 'Run ./install.sh first.' >&2
    exit 1
fi
exec "$root/.venv/bin/python" -I -X utf8 "$root/packaging/launch.py" cli "$@"
