from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
import pymupdf as pdf

@dataclass
class Area:
    rect: pdf.Rect
    unit: float
    origin: tuple[int, int]
    pixels: np.ndarray
    mask: np.ndarray
    color: np.ndarray
    outline: bool = False
    widths: np.ndarray | None = None
    keyline: bool = False

    @property
    def dark(self):
        return float(self.color @ [.299, .587, .114]) < 127.5

def _grow(mask, radius):
    size = 2 * radius + 1
    return cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size)))

def _backdrop(pixels):

    sample = pixels.reshape(-1, 3)
    sample = sample[::max(1, len(sample) // 20000)]
    r, g, b = (sample.astype(np.int32) >> 4).T
    bins = r * 256 + g * 16 + b
    mode = np.bincount(bins).argmax()
    return np.median(sample[bins == mode], axis=0).astype(np.int32)

def _safe_area(free, cx, cy, unit):

    rows, cols = free.shape
    dx, dy = min(cx, cols-cx), min(cy, rows-cy)
    if min(dx, dy) < 2:
        return None
    strip = free[cy-dy:cy+dy, cx-dx:cx+dx]
    spaces = strip[:, :dx][:, ::-1] & strip[:, dx:]
    spaces = spaces[:dy][::-1] & spaces[dy:]
    widths = np.where(spaces.all(axis=1), dx, (~spaces).argmax(axis=1))
    widths = np.minimum.accumulate(widths)
    heights = np.arange(1, dy+1)

    score = widths * heights * np.minimum(1, np.minimum(widths, heights) / unit)
    i = int(score.argmax())
    w, h = int(widths[i]), i+1
    if min(w,h) < max(2, unit * .22):
        return None
    return pdf.Rect(cx-w, cy-h, cx+w, cy+h), 2*widths

def _paper_ink(pixels, ink, protected, unit, color):

    radius = max(1, min(4, round(unit * .048)))
    ink = _grow(ink, radius)

    inverse = color.mean() < 128
    paper = 255-color if inverse else color
    if paper.min() >= 251:
        return _grow(ink, max(1, min(3, round(.06 * unit))))
    near = _grow(ink, max(2, min(22, round(.24 * unit))))
    shell = (near != 0) & (ink == 0) & (protected == 0)
    if shell.any():
        bright = (255-pixels if inverse else pixels).min(axis=2)
        stroke = shell & (bright >= max(244, paper.min() + 5))
        if np.count_nonzero(stroke) > .08 * np.count_nonzero(shell):

            ink |= _grow(stroke.astype(np.uint8), radius + 1)
    return ink

def _paper(pixels, allowed, nearby, bounds, unit, color):
    x, y, r, b = bounds
    h, w = allowed.shape

    distance = max(2, min(32, round(unit * .36)))
    ring = _grow(allowed, distance) - _grow(allowed, max(1, distance//3))
    samples = pixels[(ring != 0) & (nearby == 0)]
    if len(samples):
        tint = _backdrop(samples)
        if np.max(np.abs(tint-color)) <= 45:
            color = tint
    background = cv2.inRange(pixels, (color-33).astype(np.float64), (color+33).astype(np.float64))
    if color.min() >= 210:
        background |= cv2.inRange(pixels, (235,)*3, (255,)*3)
    elif color.max() <= 45:
        background |= cv2.inRange(pixels, (0,)*3, (20,)*3)
    if cv2.countNonZero(background & allowed) < .40 * cv2.countNonZero(allowed):
        return None

    count, labels, stats, _ = cv2.connectedComponentsWithStats(255-background)
    inside = np.bincount(labels[allowed!=0], minlength=count)
    sx, sy, sw, sh, area = stats.T
    selected = ((inside >= .97 * area) & (sx > 0) & (sy > 0)
                & (sx+sw < w) & (sy+sh < h))
    selected[0] = False
    ink = selected[labels].astype(np.uint8)
    if not ink.any():
        return None
    protected = ((background == 0) & ~selected[labels]).astype(np.uint8)
    protected |= nearby

    core = protected[y:b,x:r]
    if cv2.countNonZero(core) > .05 * core.size:
        return None
    ink = _paper_ink(pixels, ink, protected, unit, color)
    ink[protected!=0] = 0
    border = max(1, min(10, round(.15 * unit)))

    faint = cv2.inRange(pixels, (color-52).astype(np.float64), (color+52).astype(np.float64))
    barriers = (protected & (faint == 0)) | nearby
    blocked = cv2.dilate(barriers, np.ones((border*2+1,)*2, np.uint8))
    safe = _safe_area(blocked==0, (x+r)//2, (y+b)//2, unit)
    if safe is None or not ink.any():
        return None
    return (*safe, ink, color)

def _outlined(pixels, allowed, nearby, unit, *, stacked=False):

    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    dark = (gray < 128).astype(np.uint8)

    bright = cv2.inRange(pixels, (200, 200, 200), (255, 255, 255)) // 255
    core = cv2.inRange(pixels, (0, 0, 0), (72, 72, 72))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(dark)
    x, y, w, h, area = stats.T
    inside = np.bincount(labels[allowed != 0], minlength=count)
    edges = dark - cv2.erode(dark, np.ones((3, 3), np.uint8))
    ring = _grow(bright, max(2, min(5, round(unit * .08))))
    total = np.bincount(labels[edges != 0], minlength=count)
    supported = np.bincount(labels[(edges & ring) != 0], minlength=count)
    solid = np.bincount(labels[core != 0], minlength=count)
    selected = ((inside >= .94 * area) & (supported >= .80 * total) & (total > 0)
                & (solid >= .20 * area)
                & (x > 0) & (y > 0) & (x+w < gray.shape[1]) & (y+h < gray.shape[0])
                & (np.minimum(w, h) < 1.65 * unit))
    if stacked:
        selected &= h < 1.85 * unit
    selected[0] = False

    if (not np.any(selected & (np.maximum(w, h) > .32 * unit))
            or area[selected].sum() < .038 * cv2.countNonZero(allowed)):
        return None
    ink = selected[labels].astype(np.uint8)

    radius = max(2, min(26, round(.27 * unit)))
    mask = ink | (_grow(ink, radius) & bright)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    mask = _grow(mask, max(1, min(3, round(.045 * unit))))
    mask[(nearby != 0) | ((core != 0) & (ink == 0))] = 0
    return mask

def _stacked(group):
    boxes = group["boxes"]
    return (len(boxes) >= 3 and not group.get("quad")
            and sum(r-x > 1.4*(b-y) for x, y, r, b in boxes) >= .75 * len(boxes))


def _enclosure(light, bounds, radius, stacked):
    x, y, r, b = bounds
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius*2+1,)*2)
    opened = cv2.morphologyEx(light, cv2.MORPH_OPEN, kernel)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(opened)
    core = labels[y:b, x:r]
    counts = np.bincount(core.ravel())
    label = counts.argmax()
    if not label or counts[label] < .82 * core.size:
        return None
    u, v, width, height, mass = map(int, stats[label])
    fill = mass / (width * height)
    compact = stacked and .58 < fill < .87 and counts[label] >= .9 * core.size
    if (u == 0 or v == 0 or u+width == light.shape[1] or v+height == light.shape[0]
            or mass < (1.02 if compact else 1.22) * core.size or not .42 < fill < .925):
        return None
    free = (labels[v:v+height, u:u+width] == label).astype(np.uint8)
    return u, v, free


def _inside_balloon(rgb, group, reserved, area):

    if area.dark or group.get("embedded"):
        return area
    x, y, r, b = group["box"]
    unit = area.unit
    margin = min(512, round(7 * unit))
    left, top = max(0, x-margin), max(0, y-margin)
    pixels = rgb[top:b+margin, left:r+margin]
    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    light = (gray > 78).astype(np.uint8)

    ax, ay = area.origin[0]-left, area.origin[1]-top
    h, w = area.mask.shape
    light[ay:ay+h, ax:ax+w] |= area.mask
    radius = max(1, min(5, round(unit * .085)))
    bounds = (x-left, y-top, r-left, b-top)
    stacked = _stacked(group)
    found = _enclosure(light, bounds, radius, stacked)
    if found is None and stacked:
        # A white stroke around a sound effect can cut through the balloon edge.
        # Bridge small gaps on the layout mask only, never on the artwork.
        found = _enclosure(light, bounds, min(26, max(3, round(.60 * unit))), stacked)
    if found is None:
        return area
    u, v, free = found
    height, width = free.shape
    if np.median(gray[v:v+height, u:u+width][free != 0]) < 128:
        return area

    span = max(1, min(7, round(.15 * unit)))
    edge = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2*span+1,)*2)
    free = cv2.morphologyEx(free, cv2.MORPH_CLOSE, edge,
                            borderType=cv2.BORDER_CONSTANT, borderValue=0)
    left += u
    top += v
    for box in reserved:
        i, j, k, l = map(round, box)
        cv2.rectangle(free, (i-left, j-top), (k-left-1, l-top-1), 0, -1)
    pad = max(2, round(.25 * unit))
    free = cv2.erode(free, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2*pad+1,)*2),
                     borderType=cv2.BORDER_CONSTANT, borderValue=0) != 0
    cx, cy = (x+r)//2-left, (y+b)//2-top

    score = 0.
    best = None
    centers = [cx + round(unit * offset) for offset in (0, -.45, .45, -.9, .9)]
    if stacked and abs(width // 2 - cx) <= unit:
        centers.append(width // 2)
    for mx in dict.fromkeys(centers):
        safe = _safe_area(free, mx, cy, unit)
        if safe is None:
            continue
        rect, widths = safe
        value = min(rect.width, r-x+2*unit) * min(rect.height, b-y+2*unit)
        value /= 1 + (.05 if stacked else .15) * abs(mx-cx) / unit
        if value > score:
            score, best = value, (rect, widths)
    if best is None:
        return area
    rect, widths = best
    if rect.width < min(.70*(r-x), 1.7*unit) or rect.height < .9*unit:
        return area
    area.rect = rect + (left, top, left, top)
    area.widths = widths
    area.outline = False
    return area

def region(rgb, group, reserved):

    height, width = rgb.shape[:2]
    x, y, r, b = group["box"]
    boxes = group["boxes"]
    if not boxes or any(not (0 <= i < k <= width and 0 <= j < l <= height)
                        for i, j, k, l in [group["box"], *boxes]):
        raise ValueError("Область реплики выходит за страницу. Откройте исходник заново.")
    unit = float(np.median([min(k-i, l-j) for i, j, k, l in boxes]))
    quad = None
    if group.get("quad") and len(boxes) == 1:
        quad = np.asarray(group["quad"], np.float32)
        if (quad.shape != (4, 2) or not np.isfinite(quad).all()
                or np.any(quad < (x,y)) or np.any(quad > (r,b))):
            raise ValueError("Неверные координаты наклонной надписи.")

        unit = max(2., min(unit, float(np.linalg.norm(quad[3]-quad[0]))))
    margin = min(320, int(2 * unit) + 4)
    left, top = max(0, x-margin), max(0, y-margin)
    pixels = rgb[top:b+margin, left:r+margin]
    bounds = (x-left, y-top, r-left, b-top)
    color = _backdrop(rgb[y:b, x:r])
    allowed = np.zeros(pixels.shape[:2], np.uint8)
    nearby = np.zeros_like(allowed)
    pad = max(2, round(unit * .15))
    if quad is not None:
        points = np.rint(quad - (left, top)).astype(np.int32)
        cv2.fillConvexPoly(allowed, points, 1)
        allowed = _grow(allowed, pad)
    else:
        for i, j, k, l in boxes:
            cv2.rectangle(allowed, (i-left-pad, j-top-pad), (k-left+pad-1, l-top+pad-1), 1, -1)
    for block in reserved:
        i, j, k, l = map(round, block)
        cv2.rectangle(nearby, (i-left, j-top), (k-left-1, l-top-1), 1, -1)
    allowed[nearby != 0] = 0
    if not allowed.any():
        return None
    paper = _paper(pixels, allowed, nearby, bounds, unit, color)
    flat = None
    if paper:
        rect, widths, mask, color = paper
        rect += (left, top, left, top)
        flat = Area(rect, unit, (left, top), pixels, mask, color, widths=widths)
        if quad is None:
            return _inside_balloon(rgb, group, reserved, flat)

    free = np.zeros_like(allowed)
    a, c, d, e = bounds
    extra = round(unit * .31)
    cv2.rectangle(free, (a-extra, c-extra), (d+extra-1, e+extra-1), 1, -1)
    free[nearby != 0] = 0
    safe = _safe_area(free != 0, (a+d)//2, (c+e)//2, unit)
    if safe is None or safe[0].get_area() < .55 * (r-x) * (b-y):
        return flat
    rect, _ = safe
    rect += (left, top, left, top)
    for inverse in (False, True):
        mask = _outlined(255-pixels if inverse else pixels, allowed, nearby, unit,
                         stacked=_stacked(group))
        if mask is not None:
            color = np.full(3, 0 if inverse else 255, np.int32)
            area = Area(rect, unit, (left, top), pixels, mask, color, outline=True, keyline=True)
            return _inside_balloon(rgb, group, reserved, area)
    return flat
