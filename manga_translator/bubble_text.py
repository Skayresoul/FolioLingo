from __future__ import annotations

from bisect import bisect_right
from functools import lru_cache
from html import escape
from itertools import accumulate
import math
import os
from pathlib import Path
import re
import unicodedata as ud

import pymupdf as fitz

_OPEN = "([{«‹（［｛〈《「『【〔〖〘〚“‘"
_CLOSE = ")]}»›）］｝〉》」』】〕〗〙〛”’、。，：；！？…％.,!?;:%"
_DASH = "-‐‑‒–—"
_CJK_SUFFIX = "ー々〻ゝゞヽヾ・ぁぃぅぇぉっゃゅょゎゕゖァィゥェォッャュョヮヵヶ"
_KEEP_NEXT = frozenset(
    "в во к ко на с со от из из-за из-под для у о об обо по до за без над под при про "
    "через перед между после возле и а не ни но".split()
)
_KEEP_PREVIOUS = {"бы", "б", "ли", "ль", "же", "ж"}
# Old translations can contain an OCR line number inside a split participle.
_BROKEN_ENDING = re.compile(
    r"(?<!\w)([А-Яа-яЁё]{3,}[аяеуиою])[-‐\u00ad]\s*(?:[0-9]\s+)?"
    r"(?=[юуая]?щ(?:ий|ая|ее|ие|им|ими|их|его|ей|ему|ем|ую)\b)"
)

def repair_split_ending(text: str, source: str) -> str:
    if not source or text == source or any(c.isnumeric() for c in source):
        return text
    return _BROKEN_ENDING.sub(r"\1", text)

def _region(language, chars):
    code = language.casefold().replace("_", "-")
    lang = code.split("-")[0]
    if lang == "zh":
        tags = set(code.split("-"))
        if "hans" in tags:
            return "cn"
        return "tw" if tags & {"hant", "tw", "hk", "mo"} else "cn"
    if lang in ("ja", "ko"):
        return lang
    if any("\u3040" <= c <= "\u30ff" for c in chars):
        return "ja"
    if any("\uac00" <= c <= "\ud7a3" for c in chars):
        return "ko"
    return ""

@lru_cache(maxsize=12)
def _font(asian: bool, display: bool = False, style: str = "classic", region: str = "") -> fitz.Font:
    win = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    if asian:

        choices = {
            "ja": ("YuGothM.ttc", "msgothic.ttc"),
            "cn": ("msyh.ttc", "simsun.ttc"),
            "tw": ("msjh.ttc",),
            "ko": ("malgun.ttf",),
        }
        for name in choices.get(region, ()):
            if (win / name).is_file():
                return fitz.Font(fontfile=str(win / name))
        return fitz.Font("cjk")
    comic = ()
    if style in ("comic", "bold"):
        heavy = display or style == "bold"
        comic = (win / ("comicz.ttf" if heavy else "comici.ttf"),
                 win / ("comicbd.ttf" if heavy else "comic.ttf"))
    for file in (*comic, win / ("arialbi.ttf" if display else "seguisb.ttf"), win / "arialbd.ttf",
                 Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")):
        if file.is_file():
            return fitz.Font(fontfile=str(file))
    return fitz.Font("hebo")

def _wide(c: str) -> bool:
    return ud.east_asian_width(c) in ("W", "F")

def _simple(c: str) -> bool:

    if ud.category(c)[0] in "MC" or ud.bidirectional(c) in ("R", "AL", "AN"):
        return False
    return not c.isalpha() or ud.name(c, "").startswith(
        ("LATIN ", "CYRILLIC ", "GREEK ", "CJK ", "HIRAGANA ", "KATAKANA ", "HANGUL SYLLABLE "))

def _breakable(left, right, position):

    return (left not in _OPEN and right not in _CLOSE + _DASH + _CJK_SUFFIX
            and not (position == 1 and left in _DASH))

def _paragraph(row: str, font: fitz.Font, extra_space=0.0):
    advances = font.char_lengths(row, fontsize=1)
    widths = list(accumulate((v + extra_space if c == " " else v
                              for c, v in zip(row, advances)), initial=0.0))

    breaks = [0]
    for i, (left, right) in enumerate(zip(row, row[1:]), 1):
        if left == " " or not _breakable(left, row[i+1] if right == " " else right, i):
            continue
        compound = (left in "-‐–" and i >= 4 and row[i-4:i-1].isalpha()
                    and len(row[i:i+2]) == 2 and row[i:i+2].isalpha())
        if right == " " or compound or _wide(left) or _wide(right):
            breaks.append(i)

    emergency = set()
    for a, b in zip(breaks, [*breaks[1:], len(row)]):
        word = row[a:b].lstrip()
        if len(word) > 32 or "://" in word or word.startswith("www."):
            emergency.add(a)
    return row, widths, breaks, emergency

def _wrap(paragraphs, width: float, split: bool):
    if width <= 0:
        return None
    lines = []
    for row, widths, breaks, emergency in paragraphs:
        start = 0
        while start < len(row):
            end = bisect_right(widths, widths[start] + width) - 1
            if end < len(row):
                boundary = breaks[bisect_right(breaks, end) - 1]
                if boundary > start:
                    end = boundary
                elif not split or boundary not in emergency or end <= start:
                    return None
            lines.append((row[start:end], widths[end] - widths[start]))
            start = end + (row[end:end+1] == " ")
    return lines

def _fit(rows: list[str], rect: fitz.Rect, font: fitz.Font, limit: float, extra_space=0.0):
    paragraphs = [_paragraph(row, font, extra_space) for row in rows]
    height = font.ascender - font.descender
    leading = 1.16

    width = rect.width * 0.99
    limit = min(limit, rect.height / height)

    def fit(split):
        lo, hi, best = 0.0, limit, []
        size = hi
        for _ in range(18):
            lines = _wrap(paragraphs, width / size - 0.20, split)
            if lines and (height + leading * (len(lines) - 1)) * size <= rect.height:
                lo, best = size, lines
                if size == limit:
                    break
            else:
                hi = size
            size = (lo + hi) / 2
        return lo, best

    size, lines = fit(False)
    split = False
    if size < limit / 1.3 and any(p[3] for p in paragraphs):
        larger, broken = fit(True)
        if larger > size * 1.3:
            size, lines, split = larger, broken, True
    if not lines:
        raise ValueError("Не удалось разместить перевод в указанной области.")

    if len(lines) > len(rows):
        lo = sum(w for _, w in lines) / len(lines)
        hi = width / size - 0.20
        for _ in range(10):
            mid = (lo + hi) / 2
            balanced = _wrap(paragraphs, mid, split)
            if balanced and len(balanced) <= len(lines):
                hi, lines = mid, balanced
            else:
                lo = mid
    return size, lines, leading

def _edge_index(height, leading, size, count, index):
    offset = abs(index - (count - 1) / 2) * leading
    return math.ceil((height / 2 + offset) * size) - 1

def _balloon_fit(row, font, widths, limit, fallback, extra_space=0.0, *, rect=None):

    words = []
    start = 0
    for i, char in enumerate(row):
        if char == " " and _breakable(row[i-1], row[i+1], i):
            words.append(row[start:i])
            start = i + 1
    words.append(row[start:])
    n = len(words)
    if n > 32 or any(map(_wide, row)):
        return fallback
    space = font.text_length(" ", fontsize=1) + extra_space
    ends = list(accumulate((font.text_length(w, fontsize=1) + w.count(" ") * extra_space + space for w in words),
                           initial=0.0))
    height = font.ascender - font.descender
    leading = fallback[2]
    # Only penalize actual word boundaries, including next to dialogue punctuation.
    weak = [False] + [
        left.split()[-1].lstrip(_OPEN).casefold() in _KEEP_NEXT
        or right.split()[0].rstrip(_CLOSE).casefold() in _KEEP_PREVIOUS
        or (left.isdecimal() and "а" <= right[0] <= "я")
        for left, right in zip(words, words[1:])
    ] + [False]
    short = [len(word) <= 2 and all("а" <= c <= "я" for c in word.casefold()) for word in words]

    def wrap(size):
        best = None
        for count in range(1, min(n, 16) + 1):
            if best and count > best[0] + 1:
                break
            if widths is None:
                if (height + leading * (count - 1)) * size > rect.height:
                    break
                room = [rect.width * .99 / size - .20] * count
            else:
                indices = [_edge_index(height, leading, size, count, i) for i in range(count)]
                if indices[0] >= len(widths) or not widths[indices[0]]:
                    break
                room = [float(widths[i]) * .99 / size - .20 for i in indices]
            total = ends[n] - count * space
            if sum(room) < total:
                continue

            paths = {0: (0, 0.0, [])}
            for i, available in enumerate(room):
                next_paths = {}
                for start, (orphans, cost, lines) in paths.items():
                    for end in range(start+1, n - (count-i-1) + 1):
                        used = ends[end] - ends[start] - space
                        if used > available:
                            break
                        score = cost + (used - total/count)**2
                        if end < n and used >= 1.5 and words[end-1].endswith(("!", "?", "…")):
                            score -= 8
                        isolated = end == start + 1 and short[start]
                        rank = (orphans + (weak[end] or isolated), score)
                        if end not in next_paths or rank < next_paths[end][:2]:
                            line = " ".join(words[start:end])
                            next_paths[end] = (*rank, [*lines, (line, used)])
                paths = next_paths
                if not paths:
                    break
            if n in paths:
                orphans, _, lines = paths[n]
                if not orphans or (best and orphans < best[1]):
                    return orphans, lines
                # A spare line can keep a preposition with its noun at the same font size.
                if best:
                    break
                best = count, orphans, lines
        return best[1:] if best else None

    size, best = fallback[0], None
    if widths is not None:
        hi = limit
        trial = hi
        for _ in range(10):
            candidate = wrap(trial)
            if candidate:
                size, best = trial, candidate
            else:
                hi = trial
            if hi - size < .05:
                break
            trial = (size + hi) / 2
    if best is None:
        best = wrap(size)

    # A small size adjustment can keep a compound or short phrase together.
    if (best and best[0] and len(best[1]) >= 3) or (
            not best and any(line.endswith(("-", "‐", "–")) for line, _ in fallback[1])):
        lower = .94 if best else .88
        if best and len(best[1]) >= 5 and any(
                line.casefold() in _KEEP_NEXT for line, _ in best[1][:-1]):
            lower = .90
        lo, hi = size * lower, size
        candidate = wrap(lo)
        if candidate and (not best or candidate[0] < best[0]):
            size, best = lo, candidate
            for _ in range(5):
                trial = (size + hi) / 2
                candidate = wrap(trial)
                if candidate and candidate[0] <= best[0]:
                    size, best = trial, candidate
                else:
                    hi = trial
    return (size, best[1], leading) if best else fallback

@lru_cache(maxsize=512)
def _overhang(font, char):
    # glyph_bbox() can return the global font box for embedded TrueType fonts.
    matrix = fitz.mupdf.FzMatrix()
    code = ord(char)
    path = fitz.mupdf.fz_outline_glyph(font.this, font.has_glyph(code), matrix)
    if not path:
        return 0., 0.
    box = fitz.mupdf.fz_bound_path(path, fitz.mupdf.FzStrokeState(None), matrix)
    return max(0., -box.x0), max(0., box.x1 - font.glyph_advance(code))

def _outline(page, xref, size, dark):

    doc = page.parent

    stream = doc.xref_stream(xref)
    stroke = f"2 Tr\n{0 if dark else 1} G\n1 j\n1 M\n{size * 0.035:.5f} w\n".encode()
    stream, count = re.subn(rb"(?m)^(?=/\S+ [\d.]+ Tf$)", stroke, stream)
    if count:
        doc.update_stream(xref, stream)

def _shaped(page, rect, rows, limit, dark, outline):

    markup = []
    for row in rows:
        first = next((ud.bidirectional(c) for c in row
                      if ud.bidirectional(c) in ("L", "R", "AL")), "L")
        direction = "ltr" if first == "L" else "rtl"
        markup.append(f'<div dir="{direction}">{escape(row)}</div>')
    color = "white" if dark else "black"
    css = ("body { margin:0; font-size:20pt; font-family:sans-serif; line-height:1.45;"
           f" text-align:center; color:{color}; }}")
    story = fitz.Story("".join(markup), user_css=css)
    scale = min(limit, rect.height, rect.width) / 20
    frame = fitz.Rect(0, 0, rect.width / scale, rect.height / scale)
    fitted = story.fit_scale(frame, scale_min=1, flags=fitz.mupdf.FZ_PLACE_STORY_FLAG_NO_OVERFLOW)
    if not fitted.big_enough:
        raise ValueError("Не удалось разместить перевод в указанной области.")

    frame = fitted.rect + (20, 20, 20, 20)
    media = frame + (-20, -20, 20, 20)
    with story.write_with_links(lambda *_: (media, frame, None)) as doc:
        source = doc[0]
        if outline:
            for xref in source.get_contents():
                _outline(source, xref, 20, dark)
        spans = source.get_texttrace()
        if len(doc) != 1 or not spans or any(
                gid == 0 for span in spans for _, gid, *_ in span["chars"]):
            raise ValueError("Не удалось отобразить все символы перевода.")
        ink = fitz.Rect()
        for kind, bounds in source.get_bboxlog():
            if kind in ("fill-text", "stroke-text"):
                ink |= fitz.Rect(bounds)
        if ink.is_empty or not source.rect.contains(ink):
            raise ValueError("Текст выходит за границы области.")
        scale = min(scale / fitted.parameter, rect.width / ink.width, rect.height / ink.height)
        center = (rect.tl + rect.br) / 2
        radius = (ink.br - ink.tl) / 2
        target = fitz.Rect(center - radius * scale, center + radius * scale)
        page.show_pdf_page(target, doc, clip=ink, overlay=True)
        return scale * spans[0]["size"]

def draw_text(page: fitz.Page, rect: fitz.Rect, text: str, *, max_size: float,
              dark: bool = False, outline: bool = False, style: str = "classic",
              widths=None, footprint: fitz.Rect | None = None, language: str = "") -> float:

    rect = fitz.Rect(rect)
    if not math.isfinite(max_size) or max_size <= 0:
        raise ValueError("Размер шрифта должен быть положительным.")
    if (not all(map(math.isfinite, rect)) or rect.is_empty or rect.is_infinite
            or not (page.rect * page.derotation_matrix).contains(rect)):
        raise ValueError("Укажите непустую область внутри страницы.")
    rows = [" ".join(row.split()) for row in ud.normalize("NFC", text).splitlines() if row.strip()]
    if not rows or any(ud.category(c) in ("Cc", "Cs") for row in rows for c in row):
        raise ValueError("Для надписи нужен непустой текст без управляющих символов.")

    chars = set("".join(rows))
    asian = any(map(_wide, chars))
    font = _font(True, region=_region(language, chars)) if asian else _font(False, outline, style)
    if (asian or style != "classic") and not all(font.has_glyph(ord(c)) for c in chars):
        font = _font(asian, outline)
    if not all(_simple(c) and font.has_glyph(ord(c)) for c in chars):
        return _shaped(page, rect, rows, max_size, dark, outline)

    extra = .12 if (outline or style == "bold") and not asian and " " in chars else 0.0
    fitted = _fit(rows, rect, font, max_size, extra)
    if widths is not None and len(rows) == 1 and not outline:
        fitted = _balloon_fit(rows[0], font, widths, max_size, fitted, extra)
    elif len(rows) == 1 and len(fitted[1]) > 1 and any("А" <= c <= "я" for c in chars):
        fitted = _balloon_fit(rows[0], font, None, max_size, fitted, extra, rect=rect)
    size, lines, leading = fitted
    margins = [(.10, .10)] * len(lines)
    if font.flags["italic"]:
        stroke = .06 if outline else .005
        for i, (line, width) in enumerate(lines):
            left = _overhang(font, line[0])[0] + stroke
            right = _overhang(font, line[-1])[1] + stroke
            if max(left, right) > .10:
                margins[i] = left, right
                available = rect.width * .99
                if widths is not None and not outline:
                    index = _edge_index(font.ascender - font.descender, leading, fitted[0], len(lines), i)
                    if index < len(widths) and widths[index]:
                        available = float(widths[index]) * .99
                size = min(size, available / (width + left + right))
    center = (rect.tl + rect.br) / 2
    y = center.y + (font.ascender + font.descender - leading * (len(lines)-1)) * size / 2

    writer = fitz.TextWriter(page.rect)
    for (line, width), (left, right) in zip(lines, margins):
        if footprint is not None:
            radius = (width + max(.20, left + right)) * size / 2
            footprint.include_rect(fitz.Rect(center.x-radius, y-font.ascender*size,
                                             center.x+radius, y-font.descender*size))
        x = center.x - (width + right - left) * size / 2
        if extra and " " in line:
            for word in re.findall(r"\S+ ?", line):
                writer.append((x, y), word, font=font, fontsize=size)
                x += (font.text_length(word, fontsize=1) + extra) * size
        else:
            writer.append((x, y), line, font=font, fontsize=size)
        y += leading * size
    writer.write_text(page, color=(1, 1, 1) if dark else (0, 0, 0))
    if outline:
        _outline(page, page.get_contents()[-1], size, dark)
    return float(size)
