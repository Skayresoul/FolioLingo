"""Small, offline script prior for a line image, evaluated before transcription."""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

SCRIPTS = ("latin", "cyrillic", "han", "kana", "hangul", "arabic", "hebrew", "thai", "devanagari")
WEIGHTS = Path(__file__).with_name("script_weights.npz")


def features(image):
    if min(image.shape[:2]) < 5:
        return None
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    if np.ptp(gray) < 28:
        return None
    _, binary = cv2.threshold(gray, 0, 1, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    if np.mean(binary) > .52:
        binary = 1 - binary
    x, y, w, h = cv2.boundingRect(binary)
    if h < 5 or w < h * 1.45:
        return None
    width = min(1200, round(w * 32 / h))
    ink = cv2.resize(binary[y:y+h, x:x+w].astype(np.float32), (width, 32),
                     interpolation=cv2.INTER_AREA)
    mask = (ink > .40).astype(np.uint8)
    _, _, regions, _ = cv2.connectedComponentsWithStats(mask)
    if len(regions) < 2:
        return None
    widths, heights, area = regions[1:, 2:].T
    cols = np.diff(np.pad(mask.astype(np.int16), ((1, 1), (0, 0))), axis=0)
    rows = np.diff(np.pad(mask.astype(np.int16), ((0, 0), (1, 1))), axis=1)
    runs = (cols > 0).sum(axis=0)
    bins = np.array([0, 3, 6, 11, 16, 21, 27, 33, 9999])
    shape = [np.histogram(z, bins)[0] * 32 / width for z in (heights, widths, np.sqrt(area))]
    patches = ink[:, :width // 4 * 4].reshape(8, 4, -1, 4).mean(axis=(1, 3))
    fields = []
    for plane in (ink, (rows > 0).astype(np.float32), np.abs(cols[:32]).astype(np.float32)):
        strips = plane.reshape(8, 4, -1)
        fields.extend((strips.mean(axis=(1, 2)), strips.mean(axis=1).std(axis=1)))
    return np.concatenate([*shape, *fields, patches.std(axis=1),
                           np.bincount(runs.clip(max=8), minlength=9) / width])


@lru_cache(maxsize=1)
def _weights():
    try:
        with np.load(WEIGHTS, allow_pickle=False) as data:
            return data["coef"], data["bias"]
    except (OSError, ValueError, KeyError):
        return None


def classify(image):
    weights = _weights()
    if weights is None:
        return "", 0.
    row = features(image)
    if row is None:
        return "", 0.
    coef, bias = weights
    scores = row @ coef + bias
    top = int(scores.argmax())
    strength = 1 / np.exp((scores - scores[top]) / 2).sum()
    return SCRIPTS[top], round(float(strength), 3)


def scanner(engine):
    """Use RapidOCR's pinned detector and recognizer, with one script probe in between."""
    def scan(pixels):
        image = engine.load_img(pixels)
        boxes, _ = engine.text_detector(image)
        if boxes is None or not len(boxes):
            return [], None
        boxes = engine.sorted_boxes(boxes)
        crops = engine.get_crop_img_list(image, boxes)
        hints = [classify(crop) for crop in crops]
        readings, _ = engine.text_recognizer(crops)
        return [(box.tolist(), text, score, hint)
                for box, (text, score), hint in zip(boxes, readings, hints)], None
    return scan
