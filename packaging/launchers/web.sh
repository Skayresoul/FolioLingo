#!/bin/sh
set -eu
root=$(CDPATH= cd -P -- "$(dirname "$0")" && pwd)
/bin/sh "$root/install.sh"
exec "$root/.venv/bin/python" -I -X utf8 "$root/packaging/launch.py" web
