import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DESKTOP = ROOT / "desktop"
TARGET = "x86_64-pc-windows-msvc"
VERSION = "1.1.6"
NAME = f"FolioLingo-{VERSION}"
MODULES = (
    "__init__", "assemble", "backend", "balloon_area", "bubble_text", "bubbles",
    "cli", "desktop_worker", "detect", "formats", "layout", "lettering",
    "ocr_packs", "source", "tesseract", "translate", "web_languages",
    "auto_ocr", "hangul", "language_hint", "script_scan", "vertical_ocr",
)


def copy(source, dest):
    if source.is_symlink() or not source.resolve().is_relative_to(ROOT):
        raise ValueError(f"Refusing a link or an external path: {source.name}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)


def payload(dest, platform):
    for f in ("README.md", "NOTICE.md", "requirements-manga.txt", "manga_translator_ui.py"):
        copy(ROOT / f, dest / f)
    copy(ROOT / "assets/mark.svg", dest / "assets/mark.svg")
    if (ROOT / "assets/demo.png").exists():
        copy(ROOT / "assets/demo.png", dest / "assets/demo.png")
    copy(DESKTOP / "Cargo.lock", dest / "desktop/Cargo.lock")
    readme = dest / "README.md"
    docs = readme.read_text("utf-8").replace("(packaging/INSTALL.md)", "(INSTALL.md)")
    build_url = f"https://github.com/Skayresoul/FolioLingo/tree/v{VERSION}/packaging"
    readme.write_text(docs.replace("(packaging/build.py)", f"({build_url})"), encoding="utf-8")
    for f in ("LICENSE", "LICENSE.md", "LICENSE.txt"):
        if (ROOT / f).is_file():
            copy(ROOT / f, dest / f)
    for f in ("bootstrap.py", "launch.py", "engine.py", "models.json", "ocr_setup.py"):
        copy(HERE / f, dest / "packaging" / f)
    if platform == "Windows":
        copy(HERE / "setup.ps1", dest / "packaging/setup.ps1")
    copy(HERE / "INSTALL.md", dest / "INSTALL.md")
    weights = Path("manga_translator/script_weights.npz")
    copy(ROOT / weights, dest / weights)
    for module in MODULES:
        f = Path("manga_translator") / f"{module}.py"
        copy(ROOT / f, dest / f)
    scripts = ["Setup-Python.cmd", "CLI.cmd", "Web.cmd"] if platform == "Windows" else [
        "install.sh", "cli.sh", "web.sh"
    ]
    if platform == "macOS":
        scripts += ["Install.command", "Web.command"]
    for f in scripts:
        source = HERE / "launchers" / f
        (dest / f).write_text(source.read_text("utf-8"), encoding="utf-8",
                              newline="\r\n" if f.endswith(".cmd") else "\n")


def portable(work, platform):
    staging = work / platform
    payload(staging, platform)
    files = sorted(p for p in staging.rglob("*") if p.is_file())
    mac = platform == "macOS"
    output = work / (NAME + ("-macOS.zip" if mac else "-Linux.tar.gz"))
    archive = (zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) if mac
               else tarfile.open(output, "w:gz"))
    with archive:
        for p in files:
            name = NAME + "/" + p.relative_to(staging).as_posix()
            mode = 0o755 if p.suffix in (".command", ".sh") else 0o644
            if mac:
                item = zipfile.ZipInfo(name)
                item.create_system = 3
                item.external_attr = (0o100000 | mode) << 16
                archive.writestr(item, p.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
            else:
                item = tarfile.TarInfo(name)
                item.size, item.mode = p.stat().st_size, mode
                with p.open("rb") as stream:
                    archive.addfile(item, stream)
    return output


def iscc():
    if path := os.environ.get("ISCC") or shutil.which("ISCC.exe"):
        return Path(path).resolve(strict=True)
    for key in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"):
        if value := os.environ.get(key):
            base = Path(value) / "Programs" if key == "LOCALAPPDATA" else Path(value)
            path = base / "Inno Setup 6" / "ISCC.exe"
            if path.is_file():
                return path
    raise SystemExit("Install Inno Setup 6 or set ISCC to the path of ISCC.exe.")


def windows_notices(staging, compiler):
    notices = staging / "notices"
    notices.mkdir()
    shutil.copyfile(compiler.with_name("license.txt"), notices / "inno-setup.txt")
    metadata = subprocess.check_output(
        ["cargo", "metadata", "--locked", "--format-version", "1", "--filter-platform", TARGET],
        cwd=DESKTOP,
    )
    with (notices / "rust-crates.txt").open("w", encoding="utf-8") as out:
        for pkg in json.loads(metadata)["packages"]:
            if not pkg["source"]:
                continue
            directory = Path(pkg["manifest_path"]).parent
            licenses = [p for p in sorted(directory.iterdir()) if p.is_file() and
                        p.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE"))]
            if not licenses:
                raise ValueError(f"Missing license text for {pkg['name']}")
            print(f"\n{'='*60}\n{pkg['name']} {pkg['version']}  {pkg['license'] or ''}", file=out)
            for text in licenses:
                print(f"\n{text.name}\n{text.read_text('utf-8')}", file=out)
    sysroot = subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip()
    rust = Path(sysroot) / "share/doc/rust"
    if not (rust / "COPYRIGHT-library.html").is_file():
        raise SystemExit("Install the rust-docs component for the Rust standard library notices.")
    shutil.copyfile(rust / "COPYRIGHT-library.html", notices / "COPYRIGHT-library.html")
    (notices / "licenses").mkdir()
    for path in (rust / "licenses").glob("*.txt"):
        shutil.copyfile(path, notices / "licenses" / path.name)


def windows(work, extract_test):
    if os.name != "nt":
        raise SystemExit("Build the native installer on Windows x64 with the MSVC Rust toolchain.")
    compiler = iscc()
    staging = work / "Windows"
    payload(staging, "Windows")
    package = tomllib.loads((DESKTOP / "Cargo.toml").read_text("utf-8"))["package"]
    if package["version"] != VERSION:
        raise ValueError("Update VERSION in packaging/build.py to match desktop/Cargo.toml.")
    target = Path(os.environ.get("CARGO_TARGET_DIR", work / "target")).resolve()
    flags = ["--remap-path-prefix=" + str(path) + "=" + label for path, label in [
        (ROOT, "/source"), (target, "/build"),
        (Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")), "/cargo"),
        (Path(os.environ.get("RUSTUP_HOME", Path.home() / ".rustup")), "/rustup"),
    ]]
    flags.append("-Ctarget-feature=+crt-static")
    env = dict(os.environ, CARGO_ENCODED_RUSTFLAGS="\x1f".join(flags),
               CARGO_PROFILE_RELEASE_DEBUG="0", CARGO_PROFILE_RELEASE_STRIP="true")
    subprocess.run(["cargo", "build", "--locked", "--release", "--target", TARGET,
                    "--target-dir", target], check=True, cwd=DESKTOP, env=env)
    binary = target / TARGET / "release" / (package["name"] + ".exe")
    contents = binary.read_bytes().lower().replace(b"/", b"\\")
    for path in (ROOT, Path.home(), work, target):
        if any(str(path).lower().encode(codec) in contents for codec in ("utf-8", "utf-16le")):
            raise ValueError("Absolute local path in binary. Verify compiler remapping and source.")
    shutil.copyfile(binary, staging / "FolioLingo.exe")
    windows_notices(staging, compiler)
    script = work / "windows.iss"
    script.write_text((HERE / "windows.iss").read_text("utf-8"), encoding="utf-8-sig")
    name = NAME + "-Windows-x64-Setup"
    flags = []
    if extract_test:
        flags = ["/DExtractTest=1"]
        name = "TEST-" + name
    subprocess.run([compiler, "/Q", "/O" + str(work), "/F" + name, "/DVersion=" + VERSION,
                    "/DIcon=" + str(DESKTOP / "translator.ico"), "/DPayload=" + str(staging),
                    *flags, script], check=True)
    return work / (name + ".exe")


def main():
    parser = argparse.ArgumentParser(description="Build FolioLingo installers from a clean checkout.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--all", action="store_true", help="Build all three packages on Windows.")
    mode.add_argument("--portable", action="store_true", help="Build Linux and macOS archives.")
    mode.add_argument("--windows", action="store_true", help="Build only the native installer.")
    mode.add_argument("--extract-test", action="store_true", help="Build an unregistered test installer.")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="foliolingo-") as tmp:
        work = Path(tmp).resolve()
        artifacts = []
        if args.portable or args.all:
            for name in ("macOS", "Linux"):
                artifacts.append(portable(work, name))
        if args.windows or args.all or args.extract_test:
            artifacts.append(windows(work, args.extract_test))
        hashes = []
        for file in artifacts:
            shutil.copyfile(file, out / file.name)
            hashes.append(f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n")
            print(out / file.name)
        (out / "SHA256SUMS.txt").write_text("".join(hashes), encoding="ascii", newline="\n")


if __name__ == "__main__":
    main()
