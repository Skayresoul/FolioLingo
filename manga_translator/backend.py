from __future__ import annotations

import atexit
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

import requests

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_URL = "http://127.0.0.1:8080/v1"
WINDOWS = os.name == "nt"
HY_MODEL = "Hy-MT3-7B-Q4_K_M"
_startup = threading.Lock()
_hy_queue = threading.Lock()
_next_request = 0.0
_local = None
_port = None
_token = None
_using_cuda = False
_cuda_failed = False

@contextmanager
def _hy_slot():
    """Share one server across web sessions and wait only before the next request."""
    global _next_request
    with _hy_queue:
        wait = _next_request - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        start = time.monotonic()
        try:
            yield
        finally:
            end = time.monotonic()
            _next_request = end + min(3.0, 1.5 * (end - start))

def _stop_local(*, failed=False):
    global _local, _port, _token, _using_cuda, _cuda_failed
    if _local is not None and _local.poll() is None:
        _local.terminate()
        try:
            _local.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _local.kill()
            _local.wait()
    if failed and _using_cuda:
        _cuda_failed = True
    _local = _port = _token = None
    _using_cuda = False

def _start_local():
    global _local, _port, _token, _using_cuda
    if _local is not None:
        if _local.poll() is None:
            return
        _stop_local(failed=True)
    folder = ROOT / "bin" / "llama"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if WINDOWS:
        cuda = ROOT / "bin" / "llama-cuda"
        _using_cuda = (not _cuda_failed and (cuda / "llama-server.exe").is_file()
                       and (cuda / "ggml-cuda.dll").is_file()
                       and "FOLIOLINGO_CPU_ONLY" not in os.environ)
        if _using_cuda:
            folder = cuda
        exe = folder / "llama-server.exe"
        model = ROOT / "models" / f"{HY_MODEL}.gguf"
        flags |= subprocess.BELOW_NORMAL_PRIORITY_CLASS
        profile = ["-c", "4096", "-np", "1", "-ngl", "auto" if _using_cuda else "0",
                   "--cache-ram", "256",
                   "-t", "3", "-tb", "3", "--prio", "-1", "--poll", "0",
                   "--poll-batch", "0", "-fa", "on", "-b", "256", "-ub", "128",
                   "--reasoning", "off", "--chat-template-kwargs", '{"enable_thinking":false}']
    else:
        exe = folder / "llama-server"
        model = ROOT / "models" / "translation.gguf"
        profile = ["-c", "8192", "-np", "1"]
    if not exe.is_file() or not model.is_file():
        raise RuntimeError("Local LLM files missing. Run FolioLingo setup again.")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        _port = sock.getsockname()[1]
    _token = secrets.token_hex(32)
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("LLAMA_")}
    env["LLAMA_API_KEY"] = _token
    if sys.platform.startswith("linux"):
        env["LD_LIBRARY_PATH"] = str(folder)
    elif sys.platform == "darwin":
        env["DYLD_LIBRARY_PATH"] = str(folder)
    args = [str(exe), "-m", str(model), "--alias", "foliolingo", "--host", "127.0.0.1",
            "--port", str(_port), *profile, "--jinja",
            "--offline", "--no-webui", "--log-disable"]
    _local = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, cwd=folder, env=env,
                              creationflags=flags)

atexit.register(_stop_local)

def _response_format(text):
    try:
        data = json.loads(text)
        ids = list(data["lines"].keys())
    except (ValueError, TypeError, AttributeError, KeyError):
        return {"type": "json_object"}
    return _translation_schema(ids)

def _translation_schema(ids, *, flat=False):
    if not ids:
        return {"type": "json_object"}
    fields = {key: {"type": "string", "minLength": 1} for key in ids}
    lines = {"type": "object", "properties": fields, "required": ids, "additionalProperties": False}
    return {"type": "json_schema", "json_schema": {
        "name": "translation", "strict": True, "schema": lines if flat else {
            "type": "object", "additionalProperties": False,
            "properties": {
                "lines": lines,
                "uncertain": {"type": "array", "items": {"type": "string", "enum": ids}},
            }, "required": ["lines", "uncertain"],
        },
    }}

_LANGUAGES = {
    "ru": "Russian", "rus": "Russian", "ru-ru": "Russian", "русский": "Russian",
    "en": "English", "ja": "Japanese", "ko": "Korean", "zh": "Chinese",
    "zh-hans": "Simplified Chinese", "zh-hant": "Traditional Chinese",
    "uk": "Ukrainian", "es": "Spanish", "fr": "French", "de": "German",
    "it": "Italian", "pt": "Portuguese", "pt-br": "Brazilian Portuguese",
    "ar": "Arabic", "tr": "Turkish", "pl": "Polish", "vi": "Vietnamese",
    "id": "Indonesian", "th": "Thai", "hi": "Hindi", "he": "Hebrew",
}

def _language(value):
    return _LANGUAGES.get(value.casefold().replace("_", "-"), value)

def _hy_payload(model, text):
    data = json.loads(text)
    lines = data["lines"]
    source = data.get("source", "auto")
    target = _language(data["target"])
    origin = "" if source.casefold() == "auto" else f" from {_language(source)}"
    prompt = (
        f"### Task\nTranslate the visible values of this JSON conversation{origin} into {target}. "
        "Read the dialogue as a scene. Preserve the meaning of jokes and use natural, concise spoken language.\n"
        "### Rules\nKeep the exact JSON structure, field names, and number of entries. Do not add any explanations.\n"
    )
    if target == "Russian":
        prompt += ("Пиши по-русски коротко и естественно, как в живом разговоре. По соседним репликам "
                   "уточняй смысл шуток, род и обращение на ты или вы. Сохраняй отрицания, паузы и запинки. "
                   "Не добавляй деталей.\n")
    reference = {k: data[k] for k in ("glossary", "previous", "following", "context", "draft") if data.get(k)}
    if reference:
        prompt += "Use the reference only for context and terminology. Translate only Source Data.\n"
        if "draft" in reference:
            prompt += "Proofread the draft against the source, correcting errors and keeping fluent translations.\n"
        prompt += "### Reference\n" + json.dumps(reference, ensure_ascii=False, separators=(",", ":")) + "\n"
    prompt += "### Source Data\n" + json.dumps(lines, ensure_ascii=False, separators=(",", ":"))
    chars = sum(len(line) for line in lines.values())
    return {
        "model": model, "temperature": 0.7, "seed": 42, "top_k": 20, "top_p": 0.6,
        "repeat_penalty": 1.05, "max_tokens": min(3072, max(256, 128 + 20 * len(lines) + 3 * chars)),
        "messages": [{"role": "user", "content": prompt}],
        "response_format": _translation_schema(list(lines), flat=True),
    }

class LocalChat:
    def __init__(self, url=None, model=None, *, autostart=True):
        self.url = (url or os.getenv("MANGA_BASE_URL") or DEFAULT_URL).rstrip("/")
        parts = urlsplit(self.url)
        if (parts.scheme not in ("http", "https") or parts.hostname not in
                ("127.0.0.1", "::1", "localhost") or parts.username or parts.query or parts.fragment):
            raise ValueError("Для перевода нужен адрес локального сервера на localhost или 127.0.0.1.")
        self.model = model or os.getenv("MANGA_MODEL") or "foliolingo"
        self.autostart = autostart and not (url or os.getenv("MANGA_BASE_URL")) and self.model == "foliolingo"
        self.endpoint = self.url
        self.hy_mt = self.autostart and WINDOWS
        self.cache_id = self.model
        if self.autostart:
            self.cache_id = HY_MODEL if self.hy_mt else "Qwen3-4B-Instruct-2507-Q4_K_M"
        self.session = requests.Session()
        self.session.trust_env = False
        self.ready = False

    def ensure_ready(self):
        if not self.autostart:
            if not self.ready:
                self._wait_for_model()
            return
        with _startup:
            if (self.ready and _local is not None and _local.poll() is None
                    and self.session.headers.get("Authorization") == "Bearer " + _token):
                return
            self.ready = False
            for attempt in range(2):
                try:
                    _start_local()
                    self.endpoint = f"http://127.0.0.1:{_port}/v1"
                    self.session.headers["Authorization"] = "Bearer " + _token
                    return self._wait_for_model()
                except (RuntimeError, OSError) as exc:
                    retry = _using_cuda and attempt == 0
                    _stop_local(failed=True)
                    if not retry:
                        if isinstance(exc, OSError):
                            raise RuntimeError("Local LLM startup failed. Run FolioLingo setup again.") from exc
                        raise

    def _wait_for_model(self):
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if self.autostart and _local.poll() is not None:
                raise RuntimeError("Local LLM startup failed. Check available memory and run setup again.")
            try:
                r = self.session.get(self.endpoint + "/models", timeout=4, allow_redirects=False)
            except (requests.Timeout, requests.ConnectionError) as exc:
                if not self.autostart:
                    raise RuntimeError(f"Нет соединения с {self.url}.") from exc
            except requests.RequestException as exc:
                raise RuntimeError(f"Не удалось подключиться к {self.url}.") from exc
            else:
                if r.status_code == 200:
                    try:
                        info = r.json()
                    except ValueError as exc:
                        raise RuntimeError(f"Адрес {self.url} не вернул список моделей.") from exc
                    if not isinstance(info, dict) or not isinstance(info.get("data"), list):
                        raise RuntimeError(f"Адрес {self.url} не вернул список моделей.")
                    if not any(isinstance(item, dict) and item.get("id") == self.model for item in info["data"]):
                        raise RuntimeError(f"Local service does not provide {self.model}.")
                    if self.autostart and _local.poll() is not None:
                        raise RuntimeError("Local LLM startup failed. Check available memory and run setup again.")
                    self.ready = True
                    return
                if r.status_code != 503:
                    raise RuntimeError(f"Проверьте адрес модели {self.url} (HTTP {r.status_code}).")
            time.sleep(0.35)
        raise RuntimeError("Модель не успела загрузиться за 3 минуты.")

    def _post(self, payload):
        for attempt in range(2):
            # A different web session may have restarted the engine while this one queued.
            if self.hy_mt:
                self.ensure_ready()
            try:
                return self.session.post(self.endpoint + "/chat/completions", json=payload,
                                         timeout=(5, 420), allow_redirects=False)
            except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError):
                if not self.hy_mt:
                    raise
                with _startup:
                    self.ready = False
                    if not _token or self.session.headers.get("Authorization") != "Bearer " + _token:
                        raise
                    retry = _using_cuda and attempt == 0
                    _stop_local(failed=True)
                    if not retry:
                        raise

    def __call__(self, system: str, text: str) -> str:
        if not isinstance(text, str) or not isinstance(system, str):
            raise TypeError("Для перевода принимается только текст.")
        if self.hy_mt:
            payload = _hy_payload(self.model, text)
        else:
            self.ensure_ready()
            payload = {"model": self.model, "temperature": 0.1, "max_tokens": 4096,
                       "response_format": _response_format(text) if self.autostart else {"type": "json_object"},
                       "messages": [{"role": "system", "content": system},
                                    {"role": "user", "content": text}]}
        try:
            for attempt in range(3):
                with _hy_slot() if self.hy_mt else nullcontext():
                    r = self._post(payload)
                if r.status_code not in (429, 502, 503, 504):
                    break
                if attempt < 2:
                    time.sleep(1 + attempt)
            if r.status_code != 200:
                if self.hy_mt and r.status_code in (400, 422) and "context" in r.text.lower():
                    # Let Translator retry the scene in smaller batches.
                    return ""
                raise RuntimeError(f"Сервер перевода ответил HTTP {r.status_code}. Проверьте модель и контекст.")
            choice = r.json()["choices"][0]
            if choice.get("finish_reason") == "length":
                return ""
            result = choice["message"]["content"]
            if not isinstance(result, str):
                raise ValueError("Ожидался текст")
            # Leave JSON parsing (including duplicate ID detection) to Translator.
            return '{"lines":' + result + ',"uncertain":[]}' if self.hy_mt else result
        except (requests.RequestException, KeyError, ValueError, IndexError, TypeError) as exc:
            raise RuntimeError("Не удалось получить текст от локальной модели.") from exc
