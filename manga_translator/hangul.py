"""Conservative Hangul spacing and shape checks for segmented horizontal lines."""
from functools import lru_cache
from pathlib import Path
import os
import re

import cv2
import numpy as np
from PIL import ImageFont

_TEXT = re.compile(r"([가-힣 ]+)([.!?。！？…]?)")


@lru_cache(maxsize=1)
def _face():
    for path in (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/malgun.ttf",
                 Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
                 Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")):
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), 46)
            except OSError:
                continue
    return None


def _shape(pixels):
    x, y, w, h = cv2.boundingRect((pixels > 96).astype(np.uint8))
    if min(w, h) < 3:
        return np.zeros(576, np.float32)
    small = cv2.resize(pixels[y:y+h, x:x+w], (24, 24), interpolation=cv2.INTER_AREA)
    flat = cv2.GaussianBlur(small, (3, 3), .6).astype(np.float32).ravel()
    return flat / max(1., np.linalg.norm(flat))


@lru_cache(maxsize=2048)
def _reference(char):
    mask = _face().getmask(char, mode="L")
    return _shape(np.asarray(mask, np.uint8).reshape(mask.size[::-1]))


def _alternatives(char):
    # Vary one jamo at a time. The bundled recognizer covers a subset of Hangul.
    offset = ord(char) - 0xac00
    for step, count in ((588, 19), (28, 21), (1, 28)):
        position = (offset // step) % count
        for i in range(count):
            if i != position:
                yield chr(ord(char) + (i - position) * step)


def _match(tile, char):
    if _face() is None or min(tile.shape) < 18:
        return char
    observed = _shape(tile)
    initial = float(observed @ _reference(char))
    if initial > .973 or initial < .54:
        return char
    best, second = sorted(((float(observed @ _reference(c)), c)
                           for c in _alternatives(char)), reverse=True)[:2]
    if best[0] >= .925 and best[0] > max(initial + .042, second[0] + .018):
        return best[1]
    return char


def refine(image, box, text):
    match = _TEXT.fullmatch(text.strip())
    if not match:
        return text
    chars = match[1].replace(" ", "")
    if not 2 <= len(chars) <= 48:
        return text
    x, y, r, b = box
    pad = min(6, max(1, (b-y) // 8))
    gray = np.asarray(image.crop((max(0, x-pad), max(0, y-pad),
                                 min(image.width, r+pad), min(image.height, b+pad))).convert("L"))
    if np.median(gray) > 127:
        gray = 255 - gray
    threshold, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    _, _, _, h = cv2.boundingRect(mask)
    if h < 14 or threshold < 28:
        return text
    spans = np.flatnonzero(np.diff(np.r_[0, mask.any(axis=0), 0])).reshape(-1, 2)
    if match[2] and len(spans) and spans[-1, 1]-spans[-1, 0] < .48*h:
        spans = spans[:-1]
    if not len(spans):
        return text
    breaks = np.flatnonzero(spans[1:, 0] - spans[:-1, 1] > .42*h) + 1
    words, pos = [], 0
    for group in np.split(spans, breaks):
        x, end = group[0, 0], group[-1, 1]
        n = max(1, round((end - x + .14*h) / (1.05*h)))
        if n > len(chars)-pos:
            return text
        gaps = (group[1:, 0] + group[:-1, 1]) // 2
        cuts = [x]
        for i in range(1, n):
            target = x + (end-x) * i / n
            if not len(gaps) or min(abs(gaps-target)) > .21*h:
                return text
            cuts.append(gaps[np.argmin(abs(gaps-target))])
        cuts.append(end)
        words.append("".join(_match(gray[:, a:b], c)
                             for a, b, c in zip(cuts, cuts[1:], chars[pos:pos+n])))
        pos += n
    return " ".join(words) + match[2] if pos == len(chars) else text
