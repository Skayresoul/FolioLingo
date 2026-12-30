from __future__ import annotations

from contextlib import ExitStack
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
import pymupdf as pdf

from .assemble import append_scan
from .balloon_area import Area, region
from .bubble_text import draw_text, repair_split_ending
from .formats import Book
from .layout import check_stamp

def _rows(groups, text, number):

    if not text.strip():
        return [""] * len(groups)
    rows = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(rows) != len(groups):
        raise ValueError(
            f"Стр. {number} — облачков {len(groups)}, строк перевода {len(rows)}. "
            "Оставьте одну строку на реплику. Для пропуска оставьте строку пустой."
        )
    return [row.strip() for row in rows]

def _fill_paths(layer, mask, origin, scale, color, *, overlay):
    paths, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    shape = layer.new_shape()
    for path in paths:
        if len(path) < 3:
            continue
        points = (cv2.approxPolyDP(path, .45, True).reshape(-1, 2) + .5) / scale + origin
        shape.draw_polyline(points.tolist() + [points[0].tolist()])
    if shape.draw_cont:
        shape.finish(color=color, width=.75/scale, fill=color, lineJoin=1,
                     closePath=False, even_odd=True)
        shape.commit(overlay=overlay)

def _rim(layer, area, size):

    scale = 2 if area.rect.get_area() < 500_000 else 1
    pix = layer.get_pixmap(clip=area.rect, matrix=pdf.Matrix(scale, scale), alpha=True)
    alpha = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 4)[:, :, 3]
    radius = max(1, min(32, round(.048 * size * scale)))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2*radius+1,)*2)
    mask = cv2.dilate((alpha >= 100).astype(np.uint8), kernel)
    _fill_paths(layer, mask, [pix.x/scale, pix.y/scale], scale,
                (area.color / 255).tolist(), overlay=False)

def _continue_flat_colors(rgb, missing):

    rows, edges = np.nonzero(np.diff(np.pad(missing, ((0, 0), (1, 1))), axis=1))
    rows, a, b = rows[::2], edges[::2], edges[1::2]
    interior = (a >= 2) & (b+1 < missing.shape[1])
    rows, a, b = rows[interior], a[interior], b[interior]
    colors = np.stack([rgb[rows, a-2], rgb[rows, a-1], rgb[rows, b], rgb[rows, b+1]])
    match = ((np.ptp(colors, axis=0).max(axis=1) <= 5)
             & (missing[rows, a-2] == 0) & (missing[rows, b+1] == 0))
    fills = colors[:, match].mean(axis=0).round().astype(np.uint8)
    for y, start, stop, color in zip(rows[match], a[match], b[match], fills):
        rgb[y, start:stop] = color
        missing[y, start:stop] = 0

def _cover(layer, area: Area, *, overlay=True):

    left, top = area.origin
    mask = area.mask
    ring = cv2.dilate(mask, np.ones((5, 5), np.uint8)) - mask
    samples = area.pixels[ring != 0]
    if (area.keyline or not len(samples)
            or np.mean(np.max(np.abs(samples - area.color), axis=1) > 1) > .02):

        x, y, w, h = cv2.boundingRect(mask)
        radius = max(2, min(10, round(.14 * area.unit)))
        a, b = max(0, x-radius-3), max(0, y-radius-3)
        crop = np.s_[b:y+h+radius+3, a:x+w+radius+3]
        pixels, gaps = area.pixels[crop], mask[crop]
        if area.keyline:
            pixels, gaps = pixels.copy(), gaps.copy()
            if not area.outline and not area.dark and area.widths is not None:
                # Dark contours are poor samples for filling a light balloon.
                # Only the original ink mask is composited onto the page.
                dark = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY) < 110
                gaps[dark] = 1
            _continue_flat_colors(pixels.swapaxes(0, 1), gaps.T)
            _continue_flat_colors(pixels, gaps)
        repaired = cv2.inpaint(pixels, gaps, radius, cv2.INPAINT_NS)
        patch = repaired[y-b:y-b+h, x-a:x-a+w]
        alpha = mask[y:y+h, x:x+w] * 255

        bgr = cv2.cvtColor(patch, cv2.COLOR_RGB2BGR)
        box = pdf.Rect(left+x, top+y, left+x+w, top+y+h)
        xref = layer.insert_image(box, stream=cv2.imencode(".png", bgr)[1].tobytes(),
                                  mask=cv2.imencode(".png", alpha)[1].tobytes(),
                                  keep_proportion=False, overlay=overlay)

        _, smask = layer.parent.xref_get_key(xref, "SMask")
        layer.parent.xref_set_key(int(smask.split()[0]), "ColorSpace", "/DeviceGray")
        return

    wider = cv2.dilate(mask, np.ones((7, 7), np.uint8))
    wider[~np.all(area.pixels == area.color, axis=2)] = 0
    _fill_paths(layer, mask | wider, area.origin, 1, (area.color / 255).tolist(), overlay=overlay)

def _place(page, layer, digital_boxes):

    rotation = page.rotation
    transform = layer.rect.torect(page.rect) * page.derotation_matrix
    page.set_rotation(0)
    try:
        if digital_boxes:
            if any(page.annots(types=[pdf.PDF_ANNOT_REDACT])):
                raise ValueError("В исходном PDF есть неприменённые пометки редактирования.")
            for box in digital_boxes:
                rect = pdf.Rect(box) * transform

                dx, dy = rect.width * .03, rect.height * .26
                page.add_redact_annot(rect+(dx,dy,-dx,-dy), fill=False, cross_out=False)
            page.apply_redactions(images=pdf.PDF_REDACT_IMAGE_NONE,
                                  graphics=pdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pdf.PDF_REDACT_TEXT_REMOVE)
        page.show_pdf_page(page.rect, layer.parent, layer.number,
                           rotate=rotation, keep_proportion=False, overlay=True)
    finally:
        page.set_rotation(rotation)

def _dialogue_size(groups):

    sizes = []
    for group in groups:
        if group.get("quad") or not any(c.isalpha() for c in group["source"]):
            continue
        heights = [b-y for x, y, r, b in group["boxes"] if r-x > 1.4 * (b-y)]
        if heights:
            factor = .78 if group.get("embedded") else 1.16
            sizes.extend(height * factor for height in heights)
    return float(np.median(sizes)) if sizes else None

def _tilted_text(layer, area, quad, text, font, limit, language):

    p, q, _, _ = quad
    dx, dy = q[0]-p[0], q[1]-p[1]
    angle = math.atan2(-dy, dx)
    w, h = math.hypot(dx, dy) + .35 * area.unit, 1.42 * area.unit
    c, s = abs(math.cos(angle)), abs(math.sin(angle))

    ratio = min(1., area.rect.width / (c*w+s*h), area.rect.height / (s*w+c*h))
    w, h = w * ratio, h * ratio
    center = (area.rect.tl + area.rect.br) / 2
    half = pdf.Point(c*w+s*h, s*w+c*h) / 2
    target = pdf.Rect(center-half, center+half)
    with pdf.open() as art:
        page = art.new_page(width=w, height=h)
        size = draw_text(page, page.rect, text, max_size=limit, style=font,
                         dark=area.dark, outline=True, language=language)
        layer.show_pdf_page(target, art, 0, rotate=math.degrees(angle))
    return size

def _review_rect(group, page_rect):
    """Keep the lettering frame separate from the original OCR ink mask."""
    bounds = group.get("text_rect")
    if bounds is None:
        return None
    if (not isinstance(bounds, list) or len(bounds) != 4 or not all(
            type(v) in (int, float) and abs(v) <= 1e7 and math.isfinite(v) for v in bounds)):
        raise ValueError("Некорректная область перевода.")
    rect = pdf.Rect(bounds)
    if (rect.is_empty or not page_rect.contains(rect)
            or not rect.intersects(pdf.Rect(group["box"]))):
        raise ValueError("Область перевода должна пересекать исходную реплику и оставаться на странице.")
    return rect


def _compose(layers, rgb, data, rows, note, *, font="comic", scale=1.0, language=""):
    number, groups = data["number"], data["groups"]
    layer = layers.new_page(width=rgb.shape[1], height=rgb.shape[0])
    occupied = [g["box"] for g in groups]
    typical = _dialogue_size(groups)
    digital, placed = [], 0
    for idx,(group, text) in enumerate(zip(groups,rows)):
        if not text or text == group["source"].strip():
            continue
        text = repair_split_ending(text, group["source"])
        other = occupied[:idx] + occupied[idx+1:]
        area = region(rgb, group, other)
        label = f"Стр. {number}, реплика {idx+1}"
        if area is None:
            note(f"{label} — не удалось отделить буквы от рисунка. Сохранён оригинал.")
            continue
        frame = _review_rect(group, layer.rect)
        if frame is not None:
            area.rect, area.widths, area.outline = frame, None, False
        rect, unit = area.rect, area.unit
        try:

            target = (.78 if group.get("embedded") else 1.16) * unit
            if typical:
                target = min(target, typical * 1.10) if area.outline else typical
            footprint = pdf.Rect()
            if area.outline and group.get("quad"):
                size = _tilted_text(layer, area, group["quad"], text, font, target * scale, language)
            else:
                size = draw_text(layer, rect, text, max_size=target * scale, style=font,
                                 dark=area.dark, outline=area.outline, widths=area.widths,
                                 footprint=footprint, language=language)
        except ValueError as exc:
            raise ValueError(f"{label}. {exc}") from exc
        if area.outline:
            _rim(layer, area, size)
        _cover(layer, area, overlay=False)
        if size < .62*target*scale:
            note(f"{label} — мелкий шрифт. Можно сократить перевод.")
        if group.get("embedded"):
            digital.extend(group["boxes"])
        if footprint.is_empty or area.outline:
            footprint = rect
        occupied[idx] = list(footprint | pdf.Rect(group["box"]))
        placed += 1
    return placed, layer.number, digital

def export_bubbles(original, output, layout, pages, *, progress=None, notice=None,
                   font="comic", scale=1.0, language=""):

    if font not in ("comic", "bold", "classic"):
        raise ValueError("Неизвестный шрифт PDF.")
    if type(scale) not in (int, float) or not .75 <= scale <= 1.5:
        raise ValueError("Неверный масштаб текста PDF.")
    source, target = Path(original).resolve(), Path(output).resolve()
    if target.suffix.lower() != ".pdf":
        raise ValueError("Для вёрстки нужен выходной файл PDF.")
    if source == target or (target.exists() and source.samefile(target)):
        raise ValueError("Нельзя заменить оригинал. Выберите другое имя файла.")
    check_stamp(source,layout)
    note = notice or (lambda _: None)
    with ExitStack() as stack:
        book = stack.enter_context(Book(source))
        doc = book.pdf if book.pdf is not None else stack.enter_context(pdf.open())
        layers = stack.enter_context(pdf.open())
        plan = layout.get("pages",[])
        if len(book) != len(plan) or len(plan) != len(pages):
            raise ValueError("Число страниц изменилось. Откройте исходный файл заново.")
        prepared = []
        for n, (data,(number,text)) in enumerate(zip(plan,pages),1):
            if number != n or data["number"] != n:
                raise ValueError("Нарушен порядок страниц. Откройте исходный файл заново.")
            prepared.append(_rows(data["groups"],text,n))
        attempted = placed = 0
        overlays = []
        for n,(data, rows) in enumerate(zip(plan,prepared),1):
            if progress:
                progress(n,len(book))
            if book.pdf is None:
                append_scan(doc,book,n)
            changes = sum(bool(t) and t!=g["source"].strip() for t,g in zip(rows,data["groups"]))
            if not changes:
                continue
            attempted += changes
            with book.page(n) as image:
                if list(image.size) != data["size"]:
                    raise ValueError(f"Размер страницы {n} изменился. Откройте исходный файл заново.")
                count, layer, boxes = _compose(layers, np.asarray(image), data, rows, note,
                                               font=font, scale=scale, language=language)
                if count:
                    overlays.append((n-1, layer, boxes))
                    placed += count
        if attempted and not placed:
            raise ValueError("Ни одну реплику не удалось разместить без перекрытия рисунка. "
                             "Сохраните текст перевода отдельно.")
        if not attempted:
            note("Текст совпадает с оригиналом или оставлен пустым. Страницы сохранены без изменений.")

        if overlays:
            layers.subset_fonts()
            for number, layer, boxes in overlays:
                _place(doc[number], layers[layer], boxes)
        check_stamp(source,layout)
        target.parent.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as temp:
            staged = Path(temp)/"translated.pdf"
            doc.save(staged, garbage=3, deflate=True)
            with pdf.open(staged) as final:
                if len(final) != len(book):
                    raise ValueError("В готовом PDF неверное число страниц.")
            staged.replace(target)
