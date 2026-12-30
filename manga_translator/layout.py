from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from pathlib import Path

import pymupdf as pdf

from . import detect
from .formats import Book, _image_name

def _stamp(path: Path) -> str:

    path = path.resolve(strict=True)
    digest = hashlib.sha256()
    digest.update(str(path).encode("utf-8", "surrogatepass"))
    inputs = [path]
    if path.is_dir():
        inputs = sorted(p for p in path.iterdir() if _image_name(p.name)
                        and not p.is_symlink() and p.is_file())
    for item in inputs:
        digest.update(b"\0" + item.name.encode("utf-8", "surrogatepass") + b"\0")
        digest.update(item.stat().st_size.to_bytes(8, "big"))
        with item.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
    return digest.hexdigest()

def check_stamp(path: Path | str, layout: dict) -> None:

    try:
        if layout.get("stamp") == _stamp(Path(path)):
            return
    except OSError as exc:
        raise ValueError("Не удалось проверить исходный файл или папку.") from exc
    raise ValueError("Исходный файл или папка изменились. Откройте их заново.")

def _row(text: str) -> str:
    return " ".join(text.split())

def _groups(lines: list[dict], direction: str, embedded: bool, angle: int = 0) -> list[dict]:
    boxes = {line["id"]: line["box"] for line in lines}
    slopes = {line["id"]: line["quad"] for line in lines if "quad" in line}
    if angle:

        upright = pdf.Matrix(-angle)
        lines = [dict(line, box=list(pdf.Rect(line["box"]) * upright)) for line in lines]
    groups = detect.group_lines(lines, direction, scanned=not embedded)
    for group in groups:
        ids = group.pop("ids")
        group["boxes"] = [boxes[i] for i in ids]
        if len(ids) == 1 and ids[0] in slopes and not embedded:
            group["quad"] = slopes[ids[0]]
        if angle:
            xs, ys, rs, bs = zip(*group["boxes"])
            group["box"] = [min(xs), min(ys), max(rs), max(bs)]
        group["embedded"] = embedded
    return groups

def _embedded(page: pdf.Page, size: tuple[int, int], direction: str) -> list[dict]:

    visible = page.rect
    rotation = page.rotation_matrix
    sx, sy = size[0] / visible.width, size[1] / visible.height
    data = page.get_text("dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)
    by_angle = {}
    for block in data["blocks"]:
        for line in block.get("lines", ()):
            text = _row("".join(span["text"] for span in line["spans"]))
            if not any(c.isprintable() and c not in " \ufffd" for c in text):
                continue
            rect = (pdf.Rect(line["bbox"]) * rotation) & visible
            if rect.is_empty:
                continue
            box = [max(0, math.floor(rect.x0 * sx)), max(0, math.floor(rect.y0 * sy)),
                   min(size[0], math.ceil(rect.x1 * sx)), min(size[1], math.ceil(rect.y1 * sy))]
            angle = page.rotation
            if not line["wmode"]:
                dx, dy = line["dir"]
                angle += round(math.degrees(math.atan2(dy, dx)) / 90) * 90
            lines = by_angle.setdefault(angle % 360, [])
            lines.append(dict(id=len(lines) + 1, box=box, text=text, confidence=1.0))
    return [g for angle, lines in by_angle.items() for g in _groups(lines, direction, True, angle)]

def _needs_ocr(page: pdf.Page | None, digital: list[dict]) -> bool:
    if page is None:
        return True
    if not digital:
        return bool(page.get_contents())

    visible = page.rect * page.derotation_matrix
    area = sum((pdf.Rect(item["bbox"]) & visible).get_area() for item in page.get_image_info())
    return area >= 0.15 * visible.get_area()

def _stray_dots(line, lines):

    if line["text"].strip() not in (".", "..", "·", "··"):
        return False
    x, y, r, b = line["box"]
    for other in lines:
        if not any(c.isalnum() for c in other["text"]):
            continue
        u, v, m, n = other["box"]
        height = min(n - v, m - u)
        if (max(u - r, x - m, v - b, y - n) < 1.5 * height
                and (b - y < .65 * height or line["confidence"] < .60)):
            return True
    return False

def _extract(book: Book, number: int, direction: str, language: str, notice) -> dict:
    page = book.pdf[number - 1] if book.pdf is not None else None
    with book.page(number) as image:
        size = image.size
        digital = _embedded(page, size, direction) if page is not None else []
        scanned = []
        weak_boxes = set()
        if language != "off" and _needs_ocr(page, digital):
            scanned = detect.detect_lines(image)
            if digital:

                boxes = [box for group in digital for box in group["boxes"]]
                scanned = [line for line in scanned if not any(
                    detect._overlap(line["box"], box) > 0.6 for box in boxes
                )]
            weak_boxes = {tuple(line["box"]) for line in scanned
                          if not line["text"].strip() or line["confidence"] < .25}
            if scanned and language not in ("", "rapid"):
                scanned = detect.recognize_or_keep(image, scanned, language, number, notice)
            elif scanned and not language:
                from .auto_ocr import refine

                scanned = refine(image, scanned)

        rows = [dict(line, text=text) for line in scanned
                if (text := _row(line["text"])) and not _stray_dots(line, scanned)]
        groups = _groups(rows, direction, False)

        def uncertain(group):
            return group["confidence"] < .60 or (group["confidence"] < .85 and all(
                tuple(box) in weak_boxes for box in group["boxes"]))

        if any(uncertain(g) for g in groups):
            import numpy as np
            from .balloon_area import region

            pixels = np.asarray(image)
            groups = [g for g in groups if not uncertain(g) or region(pixels, g, []) is not None]

    if notice:
        low = sum(not line["text"].strip() or line["confidence"] < 0.60 for line in scanned)
        if low:
            notice(f"Стр. {number} — неуверенное распознавание или пропуск строк ({low} из {len(scanned)}).")
    groups = digital + groups
    if digital:
        groups = list(detect._rows(groups, direction == "rtl"))
    result = dict(number=number, size=list(size), groups=groups)
    if not language and groups:
        from .auto_ocr import page_hint
        if hint := page_hint(groups, scanned):
            result["language"] = hint
    return result

def read_layout(
    path: Path | str, *, direction: str = "rtl", ocr_language: str = "",
    progress: Callable[[int, int, int], None] | None = None,
    notice: Callable[[str], None] | None = None,
) -> tuple[list[tuple[int, str]], dict]:

    if direction not in ("rtl", "ltr"):
        raise ValueError("Направление чтения должно быть rtl или ltr")
    language = ocr_language.strip()
    if language == "auto":
        language = ""
    path = Path(path)
    pages = []
    from .tesseract import reading_book
    with Book(path) as book, reading_book():
        layout = {"stamp": _stamp(path), "pages": []}
        for number in range(1, len(book) + 1):
            if progress:
                progress(number, number, len(book))
            page = _extract(book, number, direction, language, notice)
            pages.append((number, "\n".join(group["source"] for group in page["groups"])))
            layout["pages"].append(page)
    check_stamp(path, layout)
    return pages, layout
