#!/bin/sh
set -eu
root=$(CDPATH= cd -P -- "$(dirname "$0")" && pwd)
case "${1-}" in
    -h|--help) /bin/sh "$root/install.sh" --deps-only >&2 ;;
    *) /bin/sh "$root/install.sh" >&2 ;;
esac
exec "$root/.venv/bin/python" -I -X utf8 "$root/packaging/launch.py" cli "$@"
