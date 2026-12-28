#!/bin/sh
set -eu
umask 077
root=$(CDPATH= cd -P -- "$(dirname "$0")" && pwd)
base="$root/.runtime"
runtime="$base/cpython-3.12.16-20261215"
case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)
        platform=x86_64-unknown-linux-gnu
        digest=bcf13b51a5db1de95ae4e72498c0d46f14dd79a7fee55b58cb7f4166687b9093 ;;
    Linux-aarch64|Linux-arm64)
        platform=aarch64-unknown-linux-gnu
        digest=71bdb4f0109369e12e46517eaf12b0b665164afa7742845e7bca9344ae66e7ae ;;
    Darwin-x86_64)
        platform=x86_64-apple-darwin
        digest=b97d29d167d50b9e266b853edfcf8a2ff7923fb063cdf72c7e8f62e4ea9fc2f6 ;;
    Darwin-arm64)
        platform=aarch64-apple-darwin
        digest=8f49cf65aeaf5f9e412ba809c8fd298bdd062e51995dcbe68fc566d70495ead4 ;;
    *)
        echo "FolioLingo requires Linux (glibc) or macOS on x86_64 or ARM64." >&2
        exit 1 ;;
esac
if [ -L "$base" ] || [ -L "$runtime" ]; then
    echo "The private runtime directory cannot be a link." >&2
    exit 1
fi
if [ ! -s "$runtime/bin/python3.12" ] || [ ! -x "$runtime/bin/python3.12" ] || [ "$(cat "$runtime/.sha256" 2>/dev/null || :)" != "$digest" ]; then
    for option in "$@"; do
        if [ "$option" = --check ]; then
            echo "Private Python is missing. Run install.sh to complete setup." >&2
            exit 1
        fi
    done
    echo "FOLIO python 0"
    mkdir -p "$base"
    stage=$(mktemp -d "$base/extract-XXXXXXXX")
    url="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-$platform-install_only.tar.gz"
    archive="$stage/python.tar.gz"
    if command -v curl >/dev/null 2>&1; then
        curl -q --proto '=https' --proto-redir '=https' -fLsS --retry 3 --connect-timeout 30 --max-time 900 --output "$archive" "$url"
    elif command -v wget >/dev/null 2>&1; then
        wget --https-only --tries=3 --timeout=90 -O "$archive" "$url"
    else
        echo "Install curl or wget to download the private Python runtime." >&2
        exit 1
    fi
    if command -v sha256sum >/dev/null 2>&1; then
        actual=$(sha256sum < "$archive")
    else
        actual=$(shasum -a 256 < "$archive")
    fi
    if [ "${actual%% *}" != "$digest" ]; then
        rm -f "$archive"
        rmdir "$stage"
        echo "Python failed SHA-256 verification. Retry setup." >&2
        exit 1
    fi
    echo "FOLIO python 96"
    tar -xzf "$archive" -C "$stage"
    rm -f "$archive"
    if [ ! -x "$stage/python/bin/python3.12" ]; then
        echo "The Python archive contains no interpreter." >&2
        exit 1
    fi
    printf '%s\n' "$digest" > "$stage/python/.sha256"
    if [ -e "$runtime" ]; then
        mv "$runtime" "$stage/previous"
    fi
    mv "$stage/python" "$runtime"
    if [ ! -e "$stage/previous" ]; then rmdir "$stage"; fi
    echo "FOLIO python 100"
fi
exec "$runtime/bin/python3.12" -I -X utf8 -u "$root/packaging/bootstrap.py" "$@"
