from __future__ import annotations

import atexit
import json
import secrets
import socket
import sys
import os
from pathlib import Path
import subprocess
import threading
import time
from urllib.parse import urlsplit

import requests

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_URL = "http://127.0.0.1:8080/v1"
_startup = threading.Lock()
_local = None
_port = None
_token = None

def _stop_local():
    if _local is not None and _local.poll() is None:
        _local.terminate()
        try:
            _local.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _local.kill()

def _start_local():
    global _local, _port, _token
    if _local is not None and _local.poll() is None:
        return
    folder = ROOT / "bin" / "llama"
    exe = folder / ("llama-server.exe" if os.name == "nt" else "llama-server")
    model = ROOT / "models" / "translation.gguf"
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
            "--port", str(_port), "-c", "8192", "-np", "1", "--jinja",
            "--offline", "--no-webui", "--log-disable"]
    _local = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, cwd=folder, env=env,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

atexit.register(_stop_local)

def _response_format(text):
    try:
        data = json.loads(text)
        ids = list(data["lines"].keys())
    except (ValueError, TypeError, AttributeError, KeyError):
        return {"type": "json_object"}
    if not ids:
        return {"type": "json_object"}
    fields = {key: {"type": "string", "minLength": 1} for key in ids}
    return {"type": "json_schema", "json_schema": {
        "name": "translation", "strict": True, "schema": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "lines": {"type": "object", "properties": fields, "required": ids, "additionalProperties": False},
                "uncertain": {"type": "array", "items": {"type": "string", "enum": ids}},
            }, "required": ["lines", "uncertain"],
        },
    }}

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
        self.cache_id = "Qwen3-4B-Instruct-2507-Q4_K_M" if self.autostart else self.model
        self.session = requests.Session()
        self.session.trust_env = False
        self.ready = False

    def ensure_ready(self):
        if self.ready and (not self.autostart or (_local and _local.poll() is None and
                               self.session.headers.get("Authorization") == "Bearer " + _token)):
            return
        with _startup:
            if self.autostart:
                _start_local()
                self.endpoint = f"http://127.0.0.1:{_port}/v1"
                self.session.headers["Authorization"] = "Bearer " + _token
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
                        self.ready = True
                        return
                    if r.status_code != 503:
                        raise RuntimeError(f"Проверьте адрес модели {self.url} (HTTP {r.status_code}).")
                time.sleep(0.35)
            raise RuntimeError("Модель не успела загрузиться за 3 минуты.")

    def __call__(self, system: str, text: str) -> str:
        if not isinstance(text, str) or not isinstance(system, str):
            raise TypeError("Для перевода принимается только текст.")
        self.ensure_ready()
        payload = {"model": self.model, "temperature": 0.1, "max_tokens": 4096,
                   "response_format": _response_format(text) if self.autostart else {"type": "json_object"},
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": text}]}
        try:
            for attempt in range(3):
                r = self.session.post(self.endpoint + "/chat/completions", json=payload,
                                      timeout=(5, 420), allow_redirects=False)
                if r.status_code not in (429, 502, 503, 504):
                    break
                time.sleep(1 + attempt)
            if r.status_code != 200:
                raise RuntimeError(f"Сервер перевода ответил HTTP {r.status_code}. Проверьте модель и контекст.")
            choice = r.json()["choices"][0]
            if choice.get("finish_reason") == "length":
                return ""
            result = choice["message"]["content"]
            if not isinstance(result, str):
                raise ValueError("Ожидался текст")
            return result
        except (requests.RequestException, KeyError, ValueError, IndexError, TypeError) as exc:
            raise RuntimeError("Не удалось получить текст от локальной модели.") from exc
