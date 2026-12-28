from __future__ import annotations

import atexit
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

def _stop_local():
    if _local is not None and _local.poll() is None:
        _local.terminate()
        try:
            _local.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _local.kill()

def _start_local():

    global _local
    exe = ROOT / "bin/llama/llama-server.exe"
    model = ROOT / "models/translation.gguf"
    if not exe.is_file() or not model.is_file():
        raise RuntimeError("Нет локального сервера. Запустите службу перевода или укажите MANGA_BASE_URL.")
    log = ROOT / "logs/manga-translator.log"
    log.parent.mkdir(exist_ok=True)
    args = [str(exe), "-m", str(model), "--alias", "foliolingo", "--host", "127.0.0.1",
            "--port", "8080", "-c", "12288", "-np", "1", "-ngl", "24",
            "--n-cpu-moe", "99", "-t", "10", "--jinja", "-rea", "off",
            "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "-lm", "mmap", "-lzm", "on"]
    with log.open("ab") as stream:
        _local = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=stream,
                                  stderr=stream, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    atexit.register(_stop_local)

class LocalChat:
    def __init__(self, url=None, model=None, *, autostart=True):
        self.url = (url or os.getenv("MANGA_BASE_URL") or DEFAULT_URL).rstrip("/")
        parts = urlsplit(self.url)
        if (parts.scheme not in ("http", "https") or parts.hostname not in
                ("127.0.0.1", "::1", "localhost") or parts.username or parts.query or parts.fragment):
            raise ValueError("Для перевода нужен адрес локального сервера на localhost или 127.0.0.1.")
        self.model = model or os.getenv("MANGA_MODEL") or "foliolingo"
        self.autostart = autostart and self.url == DEFAULT_URL and self.model == "foliolingo"
        self.session = requests.Session()
        self.session.trust_env = False
        self.ready = False

    def ensure_ready(self):
        if self.ready:
            return
        with _startup:
            deadline = time.monotonic() + 180
            started = False
            while time.monotonic() < deadline:
                try:
                    r = self.session.get(self.url + "/models", timeout=4, allow_redirects=False)
                except requests.Timeout as exc:
                    raise RuntimeError(f"Сервер {self.url} не отвечает.") from exc
                except requests.ConnectionError as exc:
                    if not self.autostart:
                        raise RuntimeError(f"Нет соединения с {self.url}.") from exc
                    if not started and (_local is None or _local.poll() is not None):
                        _start_local()
                        started = True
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
                        self.ready = True
                        return
                    if r.status_code != 503:
                        raise RuntimeError(f"Проверьте адрес модели {self.url} (HTTP {r.status_code}).")
                if started and _local.poll() is not None:
                    raise RuntimeError("Не удалось загрузить модель. См. logs/manga-translator.log.")
                time.sleep(1)
            raise RuntimeError("Модель не успела загрузиться за 3 минуты.")

    def __call__(self, system: str, text: str) -> str:
        if not isinstance(text, str) or not isinstance(system, str):
            raise TypeError("Для перевода принимается только текст.")
        self.ensure_ready()
        payload = {"model": self.model, "temperature": 0.1, "max_tokens": 4096,
                   "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": text}]}
        try:
            for attempt in range(3):
                r = self.session.post(self.url + "/chat/completions", json=payload,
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
