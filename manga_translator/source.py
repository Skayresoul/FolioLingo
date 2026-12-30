from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from pathlib import Path

def _select(spec: str, count: int) -> list[int]:
    if not spec.strip():
        return list(range(1, count + 1))
    selected = set()
    for part in spec.split(","):
        match = re.fullmatch(r"\s*([0-9]{1,9})(?:\s*[-–]\s*([0-9]{1,9}))?\s*", part)
        if not match:
            raise ValueError("Укажите номера и диапазоны страниц, например 1,3-5")
        start, end = int(match[1]), int(match[2] or match[1])
        if not 1 <= start <= end <= count:
            raise ValueError(f"Неверный диапазон {part.strip()}. В источнике {count} стр.")
        selected.update(range(start, end + 1))
    return sorted(selected)

def _group(lines: list[dict], direction: str) -> str:
    from .detect import group_lines

    return "\n".join(g["source"].strip() for g in group_lines(lines, direction)
                     if g["source"].strip())

def _ocr_json(name: str, items, direction: str) -> str:

    if not isinstance(items, list):
        raise ValueError(f"Ожидался список строк OCR для {name}")
    lines = []
    for i, row in enumerate(items, 1):
        try:
            text = row["text"]
            x, y, r, b = row["box"]
            score = float(row.get("score", row.get("confidence", 1)))
            if (not isinstance(text, str) or not math.isfinite(score)
                    or not all(math.isfinite(v) for v in (x, y, r, b))
                    or x >= r or y >= b):
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Неверный формат строки OCR {i} в {name}") from exc
        if text.strip():
            lines.append(dict(id=i, box=[x, y, r, b], text=text.strip(), confidence=score))
    return _group(lines, direction)

def _extract(book, number: int, direction: str, ocr_language: str, notice) -> str:
    embedded = book.text(number)
    if any(c.isprintable() and not c.isspace() and c != "\ufffd" for c in embedded):
        return embedded
    if ocr_language == "off":
        return ""

    from .detect import detect_lines, recognize_or_keep

    with book.page(number) as image:
        lines = detect_lines(image)
        if ocr_language in ("", "auto"):
            from .auto_ocr import refine
            lines = refine(image, lines)
        else:
            lines = recognize_or_keep(image, lines, ocr_language, number, notice)
    if notice:
        low = sum(not line["text"].strip() or line["confidence"] < 0.60 for line in lines)
        if low:
            notice(f"Стр. {number} — неуверенное распознавание или пропуск строк ({low} из {len(lines)}).")
    return _group(lines, direction)

def read_source(
    path: Path | str, *, pages: str = "", direction: str = "rtl",
    ocr_language: str = "", max_side: int = 2400,
    progress: Callable[[int, int, int], None] | None = None,
    notice: Callable[[str], None] | None = None,
) -> list[tuple[int, str]]:

    path = Path(path)
    if direction not in ("rtl", "ltr"):
        raise ValueError("Направление чтения должно быть rtl или ltr")

    def collect(count: int, get: Callable[[int], str]) -> list[tuple[int, str]]:
        selected = _select(pages, count)
        result = []
        for index, number in enumerate(selected, 1):
            if progress is not None:
                progress(number, index, len(selected))
            result.append((number, get(number)))
        return result

    suffix = path.suffix.lower()
    if path.is_file() and suffix in (".txt", ".md", ".json"):

        raw = path.read_bytes().decode("utf-8-sig")
        if suffix != ".json":
            parts = raw.split("\f")
            return collect(len(parts), lambda n: parts[n - 1])

        from .formats import natural_key

        data = json.loads(raw)
        if not isinstance(data, dict) or not data:
            raise ValueError("Ожидается словарь страниц в формате ocr_raw.json")
        names = sorted(data, key=natural_key)
        return collect(len(names), lambda n: _ocr_json(names[n - 1], data[names[n - 1]], direction))

    from .formats import Book

    from .tesseract import reading_book
    with Book(path, max_side=max_side) as book, reading_book():
        return collect(len(book), lambda n: _extract(book, n, direction, ocr_language.strip(), notice))
