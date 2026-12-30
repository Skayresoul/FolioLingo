import argparse
import hashlib
import http.client
import json
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".runtime" / "downloads"
TARGET = ROOT / "bin" / "llama"
WINDOWS = os.name == "nt"
MODELS = json.loads((ROOT / "packaging" / "models.json").read_text("utf-8"))
SPEC = MODELS["windows" if WINDOWS else "portable"]
MODEL = ROOT / "models" / SPEC["file"]
WEIGHTS = (SPEC["url"], SPEC["bytes"], SPEC["sha256"])
BUILDS = {
    ("Windows", "x86_64"): ("b13751", "win-cpu-x64.zip", 27796475, "504738c571cbdaed69e8ac227e0dc8f4b618741fb63989da823f6d7faffac9d5"),
    ("Linux", "x86_64"): ("b13751", "ubuntu-x64.tar.gz", 24850186, "f740b64cefd0de80e83fb9075fad7be447b48fa2e68417ea1158219d8cb97f2c"),
    ("Linux", "arm64"): ("b13751", "ubuntu-arm64.tar.gz", 20280283, "3faec8796c792c4bdc9f84259646ea86b5f396c030b83ddc1d9cd51bb0308586"),
    ("Darwin", "arm64"): ("b13751", "macos-arm64.tar.gz", 17926809, "2a02258c145384f428207ac4b315861250a4b798a005188d2a7f48309a881b41"),
    ("Darwin", "x86_64"): ("b9000", "macos-x64.tar.gz", 8625330, "82b81368266b6290509c221484df073624c5325239d6f375d60589fa760519bc"),
}
RUNTIME = (
    "https://files.pythonhosted.org/packages/98/33/be9ef68901200813fc174a06758b4ae48ca4eb58fa783280dd879d5fd048/msvc_runtime-14.51.36231-cp312-cp312-win_amd64.whl",
    2052033, "89f70d1a37bb64164cdb09d02dd82d6b1400e1310be2995b4ed5a9f23efe2222",
)
SERVER = "llama-server.exe" if os.name == "nt" else "llama-server"
BLOCK = 1024 * 1024

def progress(stage, value):
    print(f"FOLIO {stage} {value}", flush=True)

class SecureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise ValueError("Insecure download redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("Unexpected redirect from the local LLM")

def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def valid(file, spec):
    return file.is_file() and file.stat().st_size == spec[1] and digest(file) == spec[2]

def backup(path):
    other = path.with_name(f"{path.name}.previous-{uuid.uuid4().hex[:10]}")
    path.rename(other)
    return other

def download(path, spec, stage):
    url, size, checksum = spec
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    if partial.is_symlink() or path.is_symlink():
        raise RuntimeError(f"Unexpected link at {path.name}")
    if valid(path, spec):
        progress(stage, 100)
        return
    opener = urllib.request.build_opener(SecureRedirect())
    for attempt in range(4):
        offset = partial.stat().st_size if partial.exists() else 0
        if offset >= size and not valid(partial, spec):
            partial.unlink()
            offset = 0
        if shutil.disk_usage(path.parent).free < size - offset + 128 * BLOCK:
            raise RuntimeError(f"Not enough space for {path.name}. Free at least {(size-offset)//BLOCK+129} MiB.")
        try:
            if offset < size:
                headers = {"User-Agent": "FolioLingo/1.1", "Accept-Encoding": "identity"}
                if offset:
                    headers["Range"] = f"bytes={offset}-"
                req = urllib.request.Request(url, headers=headers)
                with opener.open(req, timeout=90) as response:
                    if response.status == 200:
                        offset = 0
                    elif response.status != 206 or response.headers.get("Content-Range") != f"bytes {offset}-{size-1}/{size}":
                        raise OSError("Unexpected range response")
                    last = -1
                    with partial.open("ab" if offset else "wb") as out:
                        while chunk := response.read(BLOCK):
                            offset += len(chunk)
                            if offset > size:
                                raise OSError("Download exceeded its expected size")
                            out.write(chunk)
                            pct = min(99, 100 * offset // size)
                            if pct != last:
                                progress(stage, pct)
                                last = pct
                    if offset != size:
                        raise OSError(f"Incomplete file ({offset} of {size})")
            if digest(partial) != checksum:
                partial.unlink()
                raise OSError("SHA-256 mismatch")
            old = backup(path) if path.exists() else None
            try:
                partial.replace(path)
            except OSError:
                if old and not path.exists():
                    old.rename(path)
                raise
            progress(stage, 100)
            return
        except (OSError, http.client.HTTPException) as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 416 and partial.is_file():
                partial.unlink()
            if attempt == 3:
                raise RuntimeError(f"Could not download {path.name}. {exc}") from exc
            time.sleep(2 ** attempt)

def select_build():
    os_name = platform.system()
    cpu = platform.machine().lower()
    if os_name == "Windows" or cpu == "amd64":
        cpu = "x86_64"
    if cpu == "aarch64":
        cpu = "arm64"
    if (os_name, cpu) not in BUILDS:
        raise RuntimeError(f"Unsupported engine platform {os_name} {cpu}")
    tag, arch, size, checksum = BUILDS[os_name, cpu]
    name = f"llama-{tag}-bin-{arch}"
    return name, (f"https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{name}", size, checksum)

def needed(name):
    return (name in ("llama-server", "llama-server.exe") or name.startswith(("LICENSE", "NOTICE"))
            or name.endswith((".dll", ".dylib", ".so")) or ".so." in name)

def extract(archive, folder):
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            for entry in z.infolist():
                name = PurePosixPath(entry.filename).name
                if not entry.is_dir() and needed(name) and "\\" not in name and ":" not in name:
                    with z.open(entry) as inp, (folder / name).open("xb") as out:
                        shutil.copyfileobj(inp, out)
    else:
        links = []
        with tarfile.open(archive, "r:gz") as tar:
            for entry in tar:
                name = PurePosixPath(entry.name).name
                if not needed(name) or "\\" in name or ":" in name:
                    continue
                if entry.issym():
                    if PurePosixPath(entry.linkname).name != entry.linkname or not needed(entry.linkname):
                        raise ValueError("Unexpected library link")
                    links.append((name, entry.linkname))
                elif entry.isfile():
                    with tar.extractfile(entry) as inp, (folder / name).open("xb") as out:
                        shutil.copyfileobj(inp, out)
                    (folder / name).chmod(0o755 if not name.startswith("LICENSE") else 0o644)
        for name, target in links:
            (folder / name).symlink_to(target)
        if any(not (folder / name).is_file() for name, _ in links):
            raise RuntimeError("Missing library inside engine archive")

def runtime():
    if os.name != "nt":
        return []
    names = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")
    system = Path(os.environ["SystemRoot"]) / "System32"
    if all((system / f).is_file() for f in names):
        return []
    local = Path(sys.executable).parent
    if not all((local / f).is_file() for f in names):
        if sys.version_info[:2] != (3, 12) or sys.prefix == sys.base_prefix:
            raise RuntimeError("Use the private Python environment for setup.")
        file = CACHE / RUNTIME[0].rsplit("/", 1)[-1]
        download(file, RUNTIME, "deps")
        subprocess.run([sys.executable, "-I", "-m", "pip", "--disable-pip-version-check",
                        "install", "--no-index", "--no-deps", "--force-reinstall", str(file)], check=True)
    return [local / name for name in names]

def installed(spec):
    try:
        data = json.loads((TARGET / "folio-engine.json").read_text("utf-8"))
        files = data["files"]
        return (data["sha256"] == spec[2] and SERVER in files and
                all(Path(file).name == file and digest(TARGET / file) == expected for file, expected in files.items()))
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return False

def install_server():
    archive, spec = select_build()
    dlls = runtime()
    if installed(spec):
        progress("llama", 100)
        return
    if TARGET.is_symlink():
        raise RuntimeError("Unexpected link in bin")
    file = CACHE / archive
    download(file, spec, "llama")
    TARGET.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=TARGET.parent) as temp:
        folder = Path(temp) / "llama"
        folder.mkdir()
        extract(file, folder)
        for dll in dlls:
            shutil.copyfile(dll, folder / dll.name)
        if not (folder / SERVER).is_file():
            raise RuntimeError("Translation server not in archive")
        data = {"sha256": spec[2], "files": {p.name: digest(p) for p in folder.iterdir()}}
        (folder / "folio-engine.json").write_text(json.dumps(data), "utf-8")
        old = backup(TARGET) if TARGET.exists() else None
        try:
            folder.rename(TARGET)
        except OSError:
            if old and not TARGET.exists():
                old.rename(TARGET)
            raise

def probe_request():
    if not WINDOWS:
        return {"model":"foliolingo", "temperature":0, "max_tokens":24,
                "messages":[{"role":"user","content":"Translate into English. Output only the translation of 你好"}]}
    prompt = (
        "### Task\nTranslate the visible values of this JSON conversation into English. "
        "Read the dialogue as a scene. Preserve the meaning of jokes and use natural, concise spoken language.\n"
        "### Rules\nKeep the exact JSON structure, field names, and number of entries. "
        'Do not add any explanations.\n### Source Data\n{"1":"你好"}'
    )
    schema = {"type": "object", "properties": {"1": {"type": "string", "minLength": 1}},
              "required": ["1"], "additionalProperties": False}
    return {"model": "foliolingo", "temperature": 0.7, "top_k": 20, "top_p": 0.6,
            "repeat_penalty": 1.05, "seed": 42, "max_tokens": 256,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "translation", "strict": True, "schema": schema}}}

def probe_translation(text):
    if WINDOWS:
        result = json.loads(text)
        if not isinstance(result, dict) or set(result) != {"1"}:
            raise RuntimeError("Unexpected translation format from Hy-MT3")
        text = result["1"]
    if not isinstance(text, str) or not text.strip() or (WINDOWS and text.strip() == "你好"):
        raise RuntimeError("Missing translation from the local LLM")
    return text.strip()

def check_service():
    progress("verify", 5)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    args = [str(TARGET / SERVER), "-m", str(MODEL), "--alias", "foliolingo", "--host",
            "127.0.0.1", "--port", str(port), "-c", "4096" if WINDOWS else "8192", "-np", "1", "--jinja",
            "--offline", "--no-webui", "--log-disable"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if WINDOWS:
        # Always verify the CPU fallback, even if an optional CUDA build is present.
        flags |= subprocess.BELOW_NORMAL_PRIORITY_CLASS
        args.extend(["-ngl", "0", "-t", "3", "-tb", "3", "--prio", "-1", "--poll", "0",
                     "--poll-batch", "0", "-fa", "on", "-b", "256", "-ub", "128",
                     "--reasoning", "off", "--chat-template-kwargs", '{"enable_thinking":false}'])
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    key = secrets.token_hex(32)
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("LLAMA_")}
    env["LLAMA_API_KEY"] = key
    auth = {"Authorization":"Bearer " + key}
    if sys.platform.startswith("linux"):
        env["LD_LIBRARY_PATH"] = str(TARGET)
    elif sys.platform == "darwin":
        env["DYLD_LIBRARY_PATH"] = str(TARGET)
    with subprocess.Popen(args, cwd=TARGET, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, env=env, creationflags=flags) as proc:
        try:
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f"llama-server exited with code {proc.returncode}. Check available memory and runtime libraries.")
                try:
                    with opener.open(urllib.request.Request(base + "/v1/models", headers=auth), timeout=2) as r:
                        if any(item["id"] == "foliolingo" for item in json.load(r)["data"]):
                            break
                except (OSError, http.client.HTTPException):
                    pass
                time.sleep(0.35)
            else:
                raise RuntimeError("The local engine timed out.")
            progress("verify", 65)
            req = urllib.request.Request(base + "/v1/chat/completions", json.dumps(probe_request()).encode(),
                                         {**auth, "Content-Type":"application/json"})
            with opener.open(req, timeout=90) as reply:
                text = probe_translation(json.load(reply)["choices"][0]["message"]["content"])
                print("Local LLM test:", text[:70], flush=True)
            progress("verify", 100)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=7)
                except subprocess.TimeoutExpired:
                    proc.kill()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        if not installed(select_build()[1]) or not valid(MODEL, WEIGHTS):
            raise RuntimeError("Missing or damaged engine. Run setup again.")
    else:
        install_server()
        download(MODEL, WEIGHTS, "model")
    check_service()

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, IndexError, subprocess.SubprocessError) as error:
        sys.exit(f"Local LLM setup failed. {error}")
