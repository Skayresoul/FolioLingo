"""Validate local RapidOCR and provision optional Tesseract without a system install."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import redirect_stdout
from importlib import invalidate_caches, metadata
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from manga_translator.ocr_packs import PACKS, REVISION, verified

DATA = ROOT / "models" / "tessdata"
VERSION = "2.13.0"
# Binary wheels only, https://pypi.org/pypi/tesserocr/2.13.0/json
HASHES = (
    "5797688461510cf3546ffa08cfc61eebf8370f6b9b1c2b2aa8d57f58a0a1bf55",  # cp311-cp311-macosx_15_0_arm64
    "39e1fe61489c9e35a6704f3c0d85b2fb0a416221d2f642b091e654c1874d73fa",  # cp311-cp311-macosx_15_0_x86_64
    "57c636f13e98d582b99d29e47ebc467cca7793ce0147dbf2515c91acd99ad3ea",  # cp311-cp311-manylinux_2_27_aarch64
    "f56150f5a9eded87a942a13eea358a4339690e968959c40e67b5c40c5a487323",  # cp311-cp311-manylinux_2_27_x86_64
    "cb7137aef3afe40f233d334b9908da6355d98e0a8c24b5cf5669b43f93807ccb",  # cp311-cp311-musllinux_1_2_x86_64
    "cdc10143bb3b7189fea969033ac248c87129b88201f19f33f67b12c167a1cfed",  # cp311-cp311-win_amd64
    "9a172c4ec8d2eca0236bac569c8355a11b7210e34b3bc41c0d9874b9b3b19b8f",  # cp312-cp312-macosx_15_0_arm64
    "26c4a95bc2d269fa3db4ebdea0c985e7d153cefd7715f0e749924f0d51d14bb6",  # cp312-cp312-macosx_15_0_x86_64
    "b62bb5394e20cd94973c22d263750d03a14d5ed154989d76c095b710433c0683",  # cp312-cp312-manylinux_2_27_aarch64
    "a3e260356d153c080b1af169ea5858a3abfe71c86765b0aea32251295183dceb",  # cp312-cp312-manylinux_2_27_x86_64
    "c694c0be5be0f7f68a10b4499eefd66b49b8424a405606eaa636c8a14282a93d",  # cp312-cp312-musllinux_1_2_x86_64
    "2659f0ebd5b203e976a738140e1f9ccb25bb22cb672aa6a6efb809ae348551fd",  # cp312-cp312-win_amd64
    "99ab3cca8197b15a5bea31bd1bcabf60577f7ec5252c20b0a7eb7ffbcd72a1c3",  # cp313-cp313-macosx_15_0_arm64
    "6366443c03acff0d7b63eb4ff6408f2e5c302b1884db769fb8a9f04bed9c3777",  # cp313-cp313-macosx_15_0_x86_64
    "62932dd61c0822611fc983580f074eeb8f962be07b166f1abfd01f7c9b4349c9",  # cp313-cp313-manylinux_2_27_aarch64
    "2c9dbfe7332bf2e9dc20256f776ad8235a5a20f3de69396fe9f0981e6c6a8d14",  # cp313-cp313-manylinux_2_27_x86_64
    "8745d5c4401b82627188a2e00fe83980b1a0a67eb34e1dfddf8bf1f532c314b2",  # cp313-cp313-musllinux_1_2_x86_64
    "980236d904b58f10b4251a015d0262968e1cb51aeb00e47c608e666c32ab4027",  # cp313-cp313-win_amd64
    "093cb92ad8afa5f4475a278d9ac06b38dccb457c86e94aad5aced251c5dc79bb",  # cp314-cp314-macosx_15_0_arm64
    "d5f1c8d0ff747b2f7aec280d1218e87174efb786fd3e924d9ea2e0c4afa1ee9b",  # cp314-cp314-macosx_15_0_x86_64
    "c904bd8ba155d78d62316bda7839f59017773fb17b3378acec95bbb2d51a2e3d",  # cp314-cp314-manylinux_2_27_aarch64
    "cf93b4f914985a7d1b559a9036795f3c98a4a46b2b454b83c1ffdadfe2463080",  # cp314-cp314-manylinux_2_27_x86_64
    "1dd9fef53f7cdc1af9d86a50ed89e464bc507cf447e2ab5a13f11f094398ae7e",  # cp314-cp314-musllinux_1_2_x86_64
    "385820149f88e1a423a0109b6ccd5b0025400f2a3ec30e4de5bdf5a5b06d2442",  # cp314-cp314-win_amd64
)


def progress(percent):
    print(f"FOLIO ocr {percent}", flush=True)


def rapid():
    from manga_translator.detect import _engine

    _engine()


def installed():
    try:
        if metadata.version("tesserocr") != VERSION:
            return False
        from tesserocr import PyTessBaseAPI

        return callable(PyTessBaseAPI)
    except (metadata.PackageNotFoundError, ImportError, OSError):
        return False


def install(wheelhouse):
    if sys.prefix == sys.base_prefix:
        raise RuntimeError("A virtual environment is required.")
    source = (["--no-index", "--find-links", str(wheelhouse)] if wheelhouse
              else ["--index-url", "https://pypi.org/simple"])
    with TemporaryDirectory() as folder:
        requirements = Path(folder) / "ocr.txt"
        requirements.write_text(f"tesserocr=={VERSION}" +
                                "".join(f" --hash=sha256:{x}" for x in HASHES) + "\n",
                                encoding="ascii")
        subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-m", "pip", "--isolated",
             "--require-virtualenv", "--disable-pip-version-check", "--no-input",
             "--cache-dir", str(ROOT / ".runtime" / "pip-cache"), "install", "--no-deps",
             "--force-reinstall", "--only-binary=:all:", "--require-hashes",
             "--timeout", "15", "--retries", "1", *source, "-r", str(requirements)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True, timeout=150,
        )
    invalidate_caches()


def fetch(code, wheelhouse):
    filename = code + ".traineddata"
    size, _ = PACKS[code]
    with TemporaryDirectory(dir=DATA) as folder:
        pending = Path(folder) / filename
        if wheelhouse:
            local = wheelhouse / "tessdata" / filename
            if not local.is_file():
                local = wheelhouse / filename
            with local.open("rb") as stream:
                pending.write_bytes(stream.read(size + 1))
        else:
            import requests

            url = f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{REVISION}/{filename}"
            with requests.get(url, stream=True, timeout=(6, 25), allow_redirects=False) as response:
                response.raise_for_status()
                if response.status_code != 200:
                    raise ValueError("Unexpected response")
                with pending.open("wb") as stream:
                    for chunk in response.iter_content(128 * 1024):
                        if stream.tell() + len(chunk) > size:
                            raise ValueError("Oversized OCR data")
                        stream.write(chunk)
        if not verified(pending, code):
            raise ValueError("Invalid OCR data")
        pending.replace(DATA / filename)


def configure(check, wheelhouse):
    if not installed():
        if not check:
            install(wheelhouse)
        if not installed():
            raise RuntimeError("Tesseract unavailable")
    progress(20)
    missing = [code for code in PACKS if not verified(DATA / (code + ".traineddata"), code)]
    if missing and not check:
        DATA.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = {pool.submit(fetch, code, wheelhouse): code for code in missing}
            failed = []
            for index, job in enumerate(as_completed(jobs), 1):
                if job.exception() is not None:
                    failed.append(jobs[job])
                progress(20 + 79 * index // len(jobs))
            missing = failed
    if missing:
        print("Warning: RapidOCR will handle missing Tesseract languages:",
              ", ".join(sorted(missing)), file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify without downloading or installing.")
    parser.add_argument("--wheelhouse", type=Path, help="Read wheels and tessdata from this local folder only.")
    args = parser.parse_args(argv)
    progress(0)
    try:
        with redirect_stdout(sys.stderr):
            rapid()
    except Exception as exc:
        print(f"RapidOCR initialization failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    progress(10)
    try:
        configure(args.check, args.wheelhouse)
    except Exception as exc:
        print(f"Warning: optional Tesseract unavailable ({type(exc).__name__}). "
              "RapidOCR remains enabled.", file=sys.stderr)
    progress(100)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

