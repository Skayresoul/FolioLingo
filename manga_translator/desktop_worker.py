from __future__ import annotations

import json
import os
import sys
import traceback

from .cli import ocr_code, save_result, source_path
from .source import read_source

def _field(request, name, default):
    value = request.get(name, default)
    if type(value) is not type(default):
        raise ValueError(f"Неверный формат поля «{name}».")
    return value

def _items(request):
    pages = {}
    for item in _field(request, "items", []):
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            raise ValueError("Для каждой страницы нужен текст.")
        number = item.get("number")
        if type(number) is not int or number < 1 or number in pages:
            raise ValueError("Номера страниц должны быть положительными и не повторяться.")
        pages[number] = item["text"]
    if not any(text.strip() for text in pages.values()):
        raise ValueError("Сначала введите текст или откройте файл.")
    return list(pages.items())

def handle(request, emit):
    if not isinstance(request, dict):
        raise ValueError("Ожидался объект запроса.")

    def progress(message, index, total):
        emit({"type": "progress", "message": message, "index": index, "total": total})

    notes = []
    layout = None
    op = request.get("op")
    source = _field(request, "source", "auto")
    if op == "read":
        path = source_path(_field(request, "path", ""))
        options = dict(
            direction=_field(request, "direction", "rtl"),
            ocr_language=ocr_code(source, _field(request, "ocr", "auto")),
            progress=lambda n, i, t: progress(f"Чтение · стр. {n}", i, t),
            notice=notes.append,
        )
        if _field(request, "with_layout", False) and (
                path.is_dir() or path.suffix.lower() not in (".txt", ".md", ".json")):
            from .layout import read_layout

            pages, layout = read_layout(path, **options)
        else:
            pages = read_source(path, pages=_field(request, "pages", ""), **options)
        if not any(text.strip() for _, text in pages):
            raise ValueError("Текст не найден. Для сканов укажите язык оригинала и откройте файл ещё раз.")
    elif op == "merge":
        from .assemble import merge_images

        inputs = _field(request, "paths", [])
        if not inputs or not all(isinstance(p, str) for p in inputs):
            raise ValueError("Выберите изображения для сборки PDF.")
        merge_images([source_path(p) for p in inputs], source_path(_field(request, "path", "")),
                     progress=lambda i, t: progress(f"Сборка · стр. {i}", i, t))
        pages = []
    elif op == "bubbles":
        from .bubbles import export_bubbles

        export_bubbles(
            source_path(_field(request, "original", "")),
            source_path(_field(request, "path", "")),
            _field(request, "layout", {}), _items(request),
            font=_field(request, "font", "comic"), scale=request.get("scale", 1.0),
            language=_field(request, "target", ""),
            progress=lambda i, t: progress(f"Вёрстка · стр. {i}", i, t),
            notice=notes.append,
        )
        pages = []
    elif op == "save":
        save_result(_items(request), source_path(_field(request, "path", "")))
        pages = []
    else:
        raise ValueError("Неизвестная операция.")
    reply = {"type": "result", "items": [{"number": n, "text": s} for n, s in pages], "notes": notes}
    if layout is not None:
        reply["layout"] = layout
    return reply

def serve(reader, writer):
    def emit(item):
        line = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
        writer.write(line.encode("utf-8", errors="backslashreplace") + b"\n")
        writer.flush()

    for line in reader:
        try:
            request = json.loads(line.decode("utf-8-sig"))
            reply = handle(request, emit)
        except (json.JSONDecodeError, UnicodeError):
            reply = {"type": "error", "message": "Проверьте формат JSON и кодировку UTF-8."}
        except (OSError, ValueError, RuntimeError, ImportError) as exc:
            reply = {"type": "error", "message": str(exc)}
        except Exception:
            traceback.print_exc(file=sys.stderr)
            reply = {"type": "error", "message": "Не удалось выполнить операцию. Попробуйте ещё раз."}
        emit(reply)

if __name__ == "__main__":

    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as pipe:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        try:
            serve(sys.stdin.buffer, pipe)
        except BrokenPipeError:
            pass
