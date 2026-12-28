import argparse
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".venv"
PY = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*args):
    subprocess.run([str(a) for a in args], cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser(description="Create the private FolioLingo Python environment.")
    parser.add_argument("--wheelhouse", type=Path, help="Install from local wheels, without PyPI.")
    parser.add_argument("--check", action="store_true", help="Test an existing install without changes.")
    args = parser.parse_args()
    if sys.version_info < (3, 11) or sys.maxsize < 2**32:
        raise SystemExit("FolioLingo needs a 64-bit Python 3.11 or later with venv and pip.")
    if not (ROOT / "manga_translator" / "cli.py").is_file():
        raise SystemExit("Extract the complete FolioLingo release before running the installer.")
    if not args.check:
        if ENV.is_symlink() or (ENV.exists() and not (ENV / "pyvenv.cfg").is_file()):
            raise SystemExit("The .venv path is already in use. Choose a fresh installation folder.")
        if not PY.is_file():
            print("Creating a private Python environment in", ENV, flush=True)
            run(sys.executable, "-I", "-m", "venv", ENV)
        sources = []
        if args.wheelhouse is not None:
            sources = ["--no-index", "--find-links", args.wheelhouse.resolve(strict=True)]
        run(PY, "-I", "-m", "pip", "--require-virtualenv", "--disable-pip-version-check",
            "--no-input", "install", *sources, "-r", ROOT / "requirements-manga.txt")
    run(PY, "-I", "-m", "pip", "--disable-pip-version-check", "check")
    run(PY, "-I", "-X", "utf8", "-c",
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import requests, streamlit, pymupdf, PIL, numpy, cv2, onnxruntime, rapidocr_onnxruntime; "
        "from manga_translator import cli, bubbles, desktop_worker", ROOT)
    print("FolioLingo is ready. Configure your own local translation server and OCR languages.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"Python setup failed. Check the errors above, then rerun setup. {e}", file=sys.stderr)
        sys.exit(1)
