from __future__ import annotations

from functools import lru_cache
from math import ceil, floor, hypot, isfinite
import re
from statistics import median
from threading import Lock, get_ident
from unicodedata import bidirectional

import numpy as np
from PIL import Image

_LOCK = Lock()
_SIDE = 1792
_CJK = r"[\u3000-\u30ff\u3400-\u9fff！？]"
_CONTRACTION = re.compile(r"(?:n['’]t|['’](?:m|s|t|d|ll|re|ve))\b[!?.,…]*", re.I)
_CLOSING_MARKS = re.compile(r"[,.?!;:…。！？、]+")
_FULLWIDTH = str.maketrans("?!", "？！")


class MissingLanguage(ValueError):
    """The requested OCR language pack is unavailable."""


def recognize_or_keep(image, lines, language, number, notice):
    """RapidOCR already supplied a reading for each detected region."""
    if not lines or language in ("", "rapid"):
        return lines
    try:
        from .tesseract import recognize_lines

        return recognize_lines(image, lines, language)
    except (MissingLanguage, RuntimeError, ImportError, OSError):
        if notice:
            notice(f"Стр. {number} — Tesseract недоступен для выбранного языка. Используется RapidOCR.")
        return lines


def _join_text(words):
    parts = []
    for word in words:
        if not word:
            continue
        if parts and (_CLOSING_MARKS.fullmatch(word)
                      or (_CONTRACTION.match(word) and re.search("[A-Za-z]$", parts[-1]))):
            parts[-1] += word
        else:
            parts.append(word)
    text = " ".join(parts)
    text = re.sub(fr"(?<={_CJK}) ?([?!]+)", lambda m: m[1].translate(_FULLWIDTH), text)
    return re.sub(fr"(?<={_CJK}) (?={_CJK})", "", text)

@lru_cache(maxsize=1)
def _engine():
    from rapidocr_onnxruntime import RapidOCR, utils

    factory = getattr(utils, "SessionOptions", None)
    owner = get_ident()

    def limited_options():
        opts = factory()
        if get_ident() == owner:
            opts.intra_op_num_threads = 4
            opts.inter_op_num_threads = 1
        return opts

    if factory is not None:
        utils.SessionOptions = limited_options
    try:
        from .script_scan import scanner
        return scanner(RapidOCR(
            intra_op_num_threads=4, inter_op_num_threads=1,
            use_angle_cls=False, min_height=0, width_height_ratio=-1,

            det_model_path=None, det_limit_type="max", det_limit_side_len=_SIDE,
            det_box_thresh=0.43, det_unclip_ratio=1.38,

            text_score=0.0,
        ))
    finally:
        if factory is not None:
            utils.SessionOptions = factory

def _tiles(width, height):

    short, long = sorted((width, height))
    span = max(_SIDE, int(short * 1.8))
    if long <= span:
        yield 0, 0, width, height
        return
    steps = ceil((long - span) / (0.83 * span))
    for i in range(steps + 1):
        start = round(i * (long - span) / steps)
        if height > width:
            yield 0, start, width, start + span
        else:
            yield start, 0, start + span, height

def _area(box):
    x, y, r, b = box
    return (r - x) * (b - y)

def _overlap(a, b):
    w = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return w * h / min(_area(a), _area(b))

def _tilted_quad(points):

    if len(points) != 4:
        return None
    p = list(points)
    a, b, _, d = p
    width = hypot(b[0] - a[0], b[1] - a[1])
    height = hypot(d[0] - a[0], d[1] - a[1])
    if height > width:
        p = p[1:] + p[:1]
        width, height = height, width
    if height < 5 or width < 1.5 * height:
        return None
    if p[1][0] < p[0][0]:
        p = p[2:] + p[:2]
    (x, y), (r, s), (u, v), (i, j) = p
    dx, dy = r - x, s - y

    if (abs(dy) < .12 * width or dx < .17 * width
            or dx * (j - y) - dy * (i - x) < .96 * width * height
            or hypot(x + u - r - i, y + v - s - j) > max(2, .15 * height)):
        return None
    return p

def detect_lines(image: Image.Image) -> list[dict]:

    if min(image.size) < 8:
        return []
    candidates = []
    for tile in _tiles(*image.size):
        crop = image.crop(tile)
        if "A" in crop.getbands() or "transparency" in crop.info:
            rgba = crop.convert("RGBA")
            crop = Image.new("RGB", rgba.size, "white")
            crop.paste(rgba, mask=rgba.getchannel("A"))
        else:
            crop = crop.convert("RGB")

        w, h = crop.size
        scale = min(_SIDE / max(w, h), 2, max(1, 960 / max(w, h)))
        if scale != 1:
            crop = crop.resize((round(w * scale), round(h * scale)), Image.Resampling.LANCZOS)

        if min(crop.size) < 32:
            continue
        with _LOCK:
            result, _ = _engine()(np.asarray(crop))
        x, y, r, b = tile
        for points, hint, score, *scripts in result or ():
            if len(points) < 3 or not all(isfinite(v) for pt in points for v in pt):
                continue
            xx, yy = zip(*points)
            box = [
                max(x, x + floor(min(xx) * w / crop.width)),
                max(y, y + floor(min(yy) * h / crop.height)),
                min(r, x + ceil((max(xx) + 1) * w / crop.width)),
                min(b, y + ceil((max(yy) + 1) * h / crop.height)),
            ]
            bw, bh = box[2] - box[0], box[3] - box[1]
            if min(bw, bh) < 4 or max(bw, bh) < 8 or not isfinite(float(score)):
                continue

            cut = any(abs(v - t) < 3 and t != edge for v, t, edge in zip(
                box, tile, (0, 0, *image.size)
            ))
            item = dict(box=box, text=hint.strip(), confidence=round(float(score), 4))
            if scripts and scripts[0][0]:
                item["_script"] = scripts[0]

            quad = _tilted_quad([[x + float(i) * w / crop.width, y + float(j) * h / crop.height]
                                 for i, j in points])
            if quad and all(x <= i < r and y <= j < b for i, j in quad):
                item["quad"] = quad
            candidates.append((cut, item))

    kept = []
    for _, item in sorted(candidates, key=lambda v: (v[0], -v[1]["confidence"], v[1]["box"])):
        if not any(_overlap(item["box"], prev["box"]) > 0.82 for prev in kept):
            kept.append(item)
    kept.sort(key=lambda v: (v["box"][1], v["box"][0]))
    return [dict(id=i, **line) for i, line in enumerate(kept, 1)]

def _vertical(box, text=""):
    if box[3] - box[1] <= 1.4 * (box[2] - box[0]):
        return False
    text = text.strip()
    return text not in ("I", "i", "l", "1", "!", "?") and not _CONTRACTION.fullmatch(text)

def _neighbors(first, second):

    a, b = first["box"], second["box"]
    if "_column" in first and "_column" in second:
        if first["_column"] == second["_column"]:
            return True
        if min(a[2], b[2]) > max(a[0], b[0]):
            return False
    vertical = ("_column" in first or "_column" in second
                or _vertical(a, first["text"]) or _vertical(b, second["text"]))
    if vertical:

        if any(r - x > 1.4 * (s - y) for x, y, r, s in (a, b)):
            return False
        a, b = (a[1], a[0], a[3], a[2]), (b[1], b[0], b[3], b[2])
    x, y, r, s = a
    u, v, m, n = b
    small, large = sorted((s - y, n - v))
    if large > 2 * small:
        return False
    along = min(r, m) - max(x, u)
    across = min(s, n) - max(y, v)
    if across > 0.55 * small:
        gap = .7 if min(r - x, m - u) < small else .5
        return along >= -gap * small
    offset = abs(x + r - u - m)
    aligned = (offset <= max(1.4 * small, 0.55 * max(r - x, m - u))
               or min(abs(x - u), abs(r - m)) < 0.4 * small)

    centered = (not vertical and offset <= small and large <= 1.3 * small
                and max(r - x, m - u) >= 2.5 * small)
    gap = 1.05 if centered else .7
    return aligned and along >= 0.45 * min(r - x, m - u) and across >= -gap * small

def _rows(items, rtl):

    row = []
    for item in sorted(items, key=lambda a: a["box"][1]):
        _, y, _, bottom = item["box"]
        if row and y >= limit:
            yield from sorted(row, key=lambda a: a["box"][0], reverse=rtl)
            row = []
        if not row:
            limit = y + 0.5 * (bottom - y)
        row.append(item)
    yield from sorted(row, key=lambda a: a["box"][0], reverse=rtl)

def _center_x(item):
    x, _, r, _ = item["box"]
    return (x + r) / 2

def _columns(items, rtl):
    column = []
    for item in sorted(items, key=_center_x, reverse=rtl):
        if column and abs(_center_x(item) - anchor) > tolerance:
            yield from sorted(column, key=lambda a: a["box"][1])
            column = []
        if not column:
            anchor = _center_x(item)
            tolerance = (item["box"][2] - item["box"][0]) * .55
        column.append(item)
    yield from sorted(column, key=lambda a: a["box"][1])

def _split_captions(block):
    """Separate two stacks of centered lines joined by an occasional small word gap."""
    if len(block) < 6:
        return (block,)
    height = median(a["box"][3] - a["box"][1] for a in block)
    ordered = sorted(block, key=_center_x)
    gaps = [_center_x(b) - _center_x(a) for a, b in zip(ordered, ordered[1:])]
    gap = max(gaps)
    if gap < 2 * height:
        return (block,)
    cut = gaps.index(gap) + 1
    left, right = ordered[:cut], ordered[cut:]
    # OCR may add a little padding, but a line spanning both stacks rules out a cut.
    if max(a["box"][2] for a in left) > min(a["box"][0] for a in right) + .25 * height:
        return (block,)
    for stack in (left, right):
        if len(stack) < 3 or _center_x(stack[-1]) - _center_x(stack[0]) > .5 * height:
            return (block,)
        stack.sort(key=lambda a: a["box"][1])
        for a, b in zip(stack, stack[1:]):
            _, top, _, bottom = a["box"]
            if b["box"][1] < (top + bottom) / 2 or not _neighbors(a, b):
                return (block,)
    # Repeated pairs of adjacent words can form two apparent stacks in one caption.
    touches = sum(_neighbors(a, b) for a in left for b in right)
    if 2 * touches >= min(len(left), len(right)):
        return (block,)
    return left, right

def _ordered_blocks(block, rtl):
    if any("_column" in a or _vertical(a["box"], a["text"]) for a in block):
        yield list(_columns(block, rtl))
        return
    for caption in _split_captions(block):
        script_rtl = any(bidirectional(c) in ("R", "AL") for a in caption for c in a["text"])
        yield list(_rows(caption, script_rtl))

def _without_margin_noise(caption):
    """Exclude an isolated OCR hit beside a word split across two centered rows."""
    if len(caption) < 5 or any("_column" in item for item in caption):
        return caption
    unit = median(t["box"][3] - t["box"][1] for t in caption)
    axis = median(map(_center_x, caption))
    if sum(abs(_center_x(t) - axis) <= .55 * unit for t in caption) < .75 * len(caption):
        return caption
    skip = set()
    for i in range(1, len(caption) - 1):
        start, mark, end = caption[i-1:i+2]
        if (not re.search(r"[A-Za-z]{3,}[-‐‑\u00ad]$", start["text"])
                or not re.fullmatch(r"(?:[0-9]|[a-z]{1,2})", mark["text"])
                or not re.match(r"(?i)(?:ing|ingly|tion|tions|ment|ness|able|ible|ful|less|ly|ed)\b",
                                end["text"])):
            continue
        a, y, r, b = start["box"]
        u, v, m, n = mark["box"]
        _, top, _, _ = end["box"]
        if (abs(_center_x(start) - axis) <= .45 * unit
                and abs(_center_x(end) - axis) <= .45 * unit
                and u >= r - .12 * unit and m-u <= 1.35 * unit
                and _center_x(mark) - axis > 1.5 * unit
                and min(b, n) - max(y, v) >= .55 * unit
                and top >= y + .55 * unit
                and (mark["confidence"] < .75 or start["text"].isupper()
                     and end["text"].isupper() and r-a >= 3 * unit)):
            skip.add(i)
    return [item for i, item in enumerate(caption) if i not in skip]


def _caption_text(caption):
    """Undo line wrapping without guessing which visible hyphens are lexical."""
    parts = []
    previous = None
    column = None
    for line in caption:
        word = line["text"]
        if not word:
            continue
        if column is not None and line.get("_column") == column:
            parts[-1] += word
        elif (previous is not None and len(parts[-1]) >= 2 and parts[-1][-1] in "-‐‑\u00ad"
                and parts[-1][-2].isalpha() and word[0].isalpha()
                and line["box"][1] >= (previous[1] + previous[3]) / 2):
            parts[-1] = parts[-1].removesuffix("\u00ad") + word
        else:
            parts.append(word)
        previous = line["box"]
        column = line.get("_column")
    return _join_text(parts)

def group_lines(lines: list[dict], direction: str = "rtl", *, scanned=True) -> list[dict]:

    if direction not in ("ltr", "rtl"):
        raise ValueError("direction must be 'ltr' or 'rtl'")
    rtl = direction == "rtl"
    remaining = sorted(lines, key=lambda a: a["id"], reverse=True)
    groups = []
    while remaining:
        block = [remaining.pop()]

        for seed in block:
            for i in range(len(remaining) - 1, -1, -1):
                if _neighbors(seed, remaining[i]):
                    block.append(remaining.pop(i))
        for caption in _ordered_blocks(block, rtl):
            if scanned:
                caption = _without_margin_noise(caption)
            xs, ys, rs, bs = zip(*(a["box"] for a in caption))
            groups.append(dict(
                ids=[a["id"] for a in caption],
                box=[min(xs), min(ys), max(rs), max(bs)],
                source=_caption_text(caption),
                confidence=round(sum(a["confidence"] for a in caption) / len(caption), 4),
            ))
    return list(_rows(groups, rtl))
