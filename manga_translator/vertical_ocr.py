"""Read vertical typesetting as a column, even when detection split it into glyphs."""

from __future__ import annotations

import re

import numpy as np
from PIL import Image, ImageStat, ImageOps

from . import tesseract as tess

_VERTICAL = (("jpn_vert", "ja"), ("chi_sim_vert", "zh"),
             ("chi_tra_vert", "zh-Hant"), ("kor_vert", "ko"))
_HANGUL = re.compile(r"[\uac00-\ud7a3]")


def _columns(lines):
    columns = []
    for line in sorted(lines, key=lambda item: item["box"][1]):
        x, y, r, b = line["box"]
        w = r - x
        if "quad" in line or w > 1.35 * (b - y) or w < 5:
            continue
        for col in reversed(columns):
            u, _, v, bottom = col[-1]["box"]
            small = min(w, v - u)
            if not -.55 * small <= y - bottom <= .78 * small:
                continue
            if max(w, v - u) > 1.65 * small or abs(x + r - u - v) > .70 * small:
                continue
            col.append(line)
            break
        else:
            columns.append([line])

    for col in columns:
        x, y, r, b = zip(*(line["box"] for line in col))
        box = [min(x), min(y), max(r), max(b)]
        if box[3] - box[1] < 1.9 * (box[2] - box[0]):
            continue
        hints = "".join(line["text"] for line in col)
        if not (tess._KANA.search(hints) or tess._HAN.search(hints) or _HANGUL.search(hints)):
            if any(line["confidence"] > .65 for line in col) or not (
                    len(col) >= 3 or box[3] - box[1] >= 3 * (box[2] - box[0])):
                continue
        yield col, box


def _pieces(col, box, text):
    # Retain the original boxes for erasure and distribute text by vertical extent.
    start = 0
    for i in range(1, len(col)):
        mid = (col[i - 1]["box"][3] + col[i]["box"][1]) / 2
        boundary = round(len(text) * (mid - box[1]) / (box[3] - box[1]))
        end = max(start + 1, min(boundary, len(text) - len(col) + i))
        yield text[start:end]
        start = end
    yield text[start:]


def _choose(col, box, options):
    prior = sum(line["confidence"] for line in col) / len(col)
    hints = "".join(line["text"] for line in col)
    best = None
    for code, reading, score in options:
        text = "".join(reading.split())
        if (score < max(.72, prior) or len(text) < max(2, len(col))
                or tess._STRAY_MARK.search(text) or re.search("[A-Za-z]", text)):
            continue
        if len(text) < .6 * (box[3] - box[1]) / (box[2] - box[0]):
            continue
        if code == "ko":
            if len(_HANGUL.findall(text)) < .7 * len(text):
                continue
        elif code == "ja":
            if not tess._KANA.search(text):
                continue
        elif not tess._HAN.search(text) or tess._KANA.search(hints):
            continue
        if not best or score > best[2]:
            best = (code, text, score)
    return best


def _horizontal_tile(image, box):
    # Secondary check for upright, evenly spaced glyphs that a vertical
    # recognizer has split into multiple tokens or confused with separators.
    tile = image.crop(box).convert("L")
    if ImageStat.Stat(tile).median[0] < 110:
        tile = ImageOps.invert(tile)
    w = tile.width
    ink = np.flatnonzero(np.asarray(tile).min(axis=1) < 170)
    gap = np.flatnonzero(np.diff(ink) >= .18 * w)
    if len(gap) < 2:
        return None
    cuts = [0, *((ink[gap] + ink[gap + 1]) // 2).tolist(), tile.height]
    heights = np.diff(cuts)
    if min(heights) < .65 * w or max(heights) > 1.6 * w:
        return None
    h = int(max(heights))
    row = Image.new("L", (w * len(heights), h), 255)
    for i, (y, b) in enumerate(zip(cuts, cuts[1:])):
        row.paste(tile.crop((0, y, w, b)), (i * w, (h - b + y) // 2))
    return tess._crop(row, (0, 0, *row.size))


def _retry_upright(image, batch, candidates, cmd, packs):
    for pack, code, script in (("kor", "ko", _HANGUL), ("jpn", "ja", tess._KANA)):
        if pack not in packs:
            continue
        pending, tiles = [], []
        for i, ((col, box), options) in enumerate(zip(batch, candidates)):
            if not any(lang == code and len(script.findall(text)) >= 2 for lang, text, _ in options):
                continue
            if _choose(col, box, options):
                continue
            tile = _horizontal_tile(image, box)
            if tile is not None:
                pending.append(i)
                tiles.append(tile)
        if not pending:
            continue
        try:
            tsv = tess._recognize_tiles(cmd, tiles, [pack], "7")
            results = list(tess._parse(tsv, len(tiles)))
        except (OSError, RuntimeError, ValueError):
            continue
        for i, (text, score) in zip(pending, results):
            candidates[i].append((code, text, score))


def refine_vertical(image, lines, packs):
    """Return a new reading only for plausible columns with reliable alternatives."""
    models = [(name, code) for name, code in _VERTICAL if name in packs]
    if not models:
        return lines
    columns = list(_columns(lines))
    if not columns:
        return lines
    cmd = tess._command()
    if not cmd:
        return lines
    updates = {}
    batch_size = tess._BATCH // 2
    for start in range(0, len(columns), batch_size):
        batch = columns[start:start + batch_size]
        tiles = []
        for _, (x, y, r, b) in batch:
            # Very tight detections can cut off the tips of the outer strokes.
            pad = min(4, max(1, round((r - x) * .05)))
            for inset in (0, pad):
                bounds = [max(0, x - inset), y, min(image.width, r + inset), b]
                tiles.append(tess._crop(image, bounds, east=True))
        candidates = [[] for _ in batch]
        pending = list(range(len(batch)))
        for model, code in models:
            if not pending:
                break
            selection = [tile for i in pending for tile in tiles[2 * i:2 * i + 2]]
            try:
                tsv = tess._recognize_tiles(cmd, selection, [model], "5")
                results = list(tess._parse(tsv, len(selection)))
            except (OSError, RuntimeError, ValueError):
                continue
            for i, (text, score) in enumerate(results):
                candidates[pending[i // 2]].append((code, text, score))
            if code == "ja":
                pending = [i for i in pending
                           if not (match := _choose(*batch[i], candidates[i])) or match[2] < .9]
        _retry_upright(image, batch, candidates, cmd, packs)
        for (col, box), options in zip(batch, candidates):
            best = _choose(col, box, options)
            if best is None:
                continue
            code, text, score = best
            certainty = score
            if code in ("zh", "zh-Hant") and any(
                    lang != code and lang.startswith("zh") and conf > score - .05
                    for lang, _, conf in options):
                certainty = min(score, .65)
            for line, part in zip(col, _pieces(col, box, text)):
                updates[line["id"]] = dict(line, text=part, confidence=score, _column=col[0]["id"],
                                           _lang=code, _certainty=certainty)
    return [updates.get(line["id"], line) for line in lines]
