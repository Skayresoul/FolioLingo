import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PRIVATE = ROOT / ".runtime"
ENV = ROOT / ".venv"
PY = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
SITE = ENV / ("Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages")
REQUIREMENTS = ROOT / "requirements-manga.txt"
MODELS = json.loads((HERE / "models.json").read_text("utf-8"))
WEIGHTS = MODELS["windows" if os.name == "nt" else "portable"]
READY = ENV / WEIGHTS["marker"]
DEPS = ENV / ".foliolingo-deps-1.1.0"
RAPID = SITE / "rapidocr_onnxruntime" / "models"
LLAMA = ROOT / "bin" / "llama"
ENGINE = LLAMA / ("llama-server.exe" if os.name == "nt" else "llama-server")
MODEL = ROOT / "models" / WEIGHTS["file"]


def run(*args):
    subprocess.run([str(a) for a in args], cwd=ROOT, check=True)


def read(path):
    try:
        return path.read_text("utf-8")
    except (OSError, UnicodeError):
        return ""


def mark(path, text):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def sized(path, size=None):
    try:
        n = path.stat().st_size
        return path.is_file() and (n == size if size is not None else n > 0)
    except OSError:
        return False


def packages_present():
    required = ("requests", "streamlit", "pymupdf", "PIL", "numpy", "cv2", "onnxruntime",
                "rapidocr_onnxruntime")
    if not all(sized(SITE / name / "__init__.py") for name in required):
        return False
    return (sized(RAPID / "ch_PP-OCRv3_det_infer.onnx", 2432880)
            and sized(RAPID / "ch_PP-OCRv3_rec_infer.onnx", 10690752)
            and sized(RAPID / "ch_ppocr_mobile_v2.0_cls_infer.onnx", 585532))


def engine_present():
    try:
        files = json.loads(read(LLAMA / "folio-engine.json"))["files"]
    except (KeyError, TypeError, ValueError):
        return False
    return (isinstance(files, dict) and ENGINE.name in files
            and sized(MODEL, WEIGHTS["bytes"])
            and all(Path(name).name == name and sized(LLAMA / name) for name in files))


def signature():
    return str(ROOT) + "\n" + hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()


def valid_env():
    for row in read(ENV / "pyvenv.cfg").splitlines():
        if row.startswith("home = "):
            return sized(PY) and Path(row[7:]).resolve() == Path(sys.executable).resolve().parent
    return False


def installed():
    return (read(READY) == str(ROOT) and valid_env() and read(DEPS) == signature()
            and packages_present() and engine_present())


@contextmanager
def setup_lock():
    PRIVATE.mkdir(exist_ok=True)
    with (PRIVATE / "setup.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SystemExit("Another FolioLingo setup is already running.") from exc
        yield


def prepare_env():
    if valid_env():
        return
    if ENV.exists():
        if not ((ENV / "pyvenv.cfg").is_file() or (ENV / ".foliolingo-managed").is_file()):
            raise SystemExit("The .venv path is in use. Choose a fresh installation folder.")
        recovery = PRIVATE / ("previous-env-" + uuid.uuid4().hex)
        if ENV.resolve() != ENV or recovery.parent.resolve() != PRIVATE:
            raise SystemExit("Cannot move a linked environment.")
        ENV.rename(recovery)
        print(f"Previous environment retained in {recovery}", flush=True)
    ENV.mkdir()
    (ENV / ".foliolingo-managed").touch()
    run(sys.executable, "-I", "-X", "utf8", "-m", "venv", ENV)


def pip(*args):
    run(PY, "-I", "-X", "utf8", "-m", "pip", "--isolated", "--require-virtualenv",
        "--disable-pip-version-check", "--no-input", "--cache-dir", PRIVATE / "pip-cache", *args)


def install_dependencies(wheelhouse, repair):
    print("FOLIO deps 0", flush=True)
    prepare_env()
    known = read(DEPS)
    damaged = bool(known) and not packages_present()
    if repair or damaged or known != signature():
        DEPS.unlink(missing_ok=True)
        if not sized(SITE / "pip" / "__init__.py"):
            run(PY, "-I", "-m", "ensurepip")
        options = ["--no-index", "--find-links", wheelhouse] if wheelhouse else []
        if damaged or repair:
            options.append("--force-reinstall")
        pip("install", "--only-binary=:all:", "--progress-bar", "off", *options, "-r", REQUIREMENTS)
        pip("check")
        if not packages_present():
            raise SystemExit("Incomplete Python dependencies. Run setup again with --repair.")
        mark(DEPS, signature())
    print("FOLIO deps 100", flush=True)


def verify_imports():
    run(PY, "-I", "-X", "utf8", "-c",
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import requests, streamlit, pymupdf, PIL, numpy, cv2, onnxruntime, rapidocr_onnxruntime; "
        "from manga_translator import cli, bubbles, desktop_worker", ROOT)


def component(name, *args):
    run(PY, "-I", "-X", "utf8", "-u", HERE / name, *args)


def main():
    parser = argparse.ArgumentParser(description="Set up the private FolioLingo environment.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Check an existing installation offline.")
    mode.add_argument("--repair", action="store_true", help="Reinstall dependencies and verify files.")
    mode.add_argument("--deps-only", action="store_true", help="Prepare Python packages only.")
    parser.add_argument("--wheelhouse", type=Path, help="Use Python wheels from this local folder.")
    args = parser.parse_args()
    if ENV.is_symlink() or PRIVATE.is_symlink() or ENV.is_junction() or PRIVATE.is_junction():
        raise SystemExit("The installation folders must not be links.")
    if not (ROOT / "manga_translator" / "cli.py").is_file():
        raise SystemExit("Extract the complete FolioLingo distribution before running setup.")
    if args.check:
        if not valid_env() or not packages_present():
            raise SystemExit("The Python environment is incomplete. Run setup to finish installation.")
        pip("check")
        component("engine.py", "--check")
        verify_imports()
        component("ocr_setup.py", "--check")
        print("FolioLingo checks passed.")
        return
    if not args.repair and installed():
        return
    with setup_lock():
        if not args.deps_only:
            READY.unlink(missing_ok=True)
        wheelhouse = args.wheelhouse.resolve(strict=True) if args.wheelhouse else None
        install_dependencies(wheelhouse, args.repair)
        if args.deps_only:
            return
        component("engine.py")
        verify_imports()
        component("ocr_setup.py", *(["--wheelhouse", wheelhouse] if wheelhouse else []))
        if not engine_present():
            raise SystemExit("The translation service was not installed completely. Retry setup.")
        mark(READY, str(ROOT))


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"FolioLingo setup failed. {exc}", file=sys.stderr)
        sys.exit(1)
