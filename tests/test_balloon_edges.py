import cv2
import numpy as np
import pymupdf as pdf
import pytest

from manga_translator.balloon_area import region
from manga_translator.bubbles import _compose
from manga_translator.layout import _groups


def _balloon(offset, stroke):
    y, x = np.indices((425, 490))
    sheet = np.full((425, 490, 3), (162, 145, 115), np.uint8)
    sheet[2*y+x > 650] = (105, 115, 138)
    inner = ((x-244)/91)**2 + ((y-210)/167)**2 < 1
    sheet[inner] = (157, 157, 169)
    sheet[inner & (x + y*2 > 650)] = (220, 201, 190)
    sheet[inner & (y + x > 500)] = (177, 194, 207)
    cv2.ellipse(sheet, (244, 210), (91, 167), 0, 0, 360, (12,)*3, 4, cv2.LINE_AA)
    if stroke:
        for px, a, b in [(315, 25, 116), (177, 291, 380)]:
            cv2.line(sheet, (px, a), (px, b), (255,)*3, stroke, cv2.LINE_AA)
            cv2.line(sheet, (px, a), (px, b), (8,)*3, 4, cv2.LINE_AA)
    pixels = sheet.copy()
    face = cv2.FONT_HERSHEY_DUPLEX
    boxes = []
    rows = ['Hear', 'the', 'music', 'from', 'distant', 'hills', 'after', 'each', 'rain.']
    for i, row in enumerate(rows):
        w, h = cv2.getTextSize(row, face, 1, 2)[0]
        a, b = 244 + offset - w//2, 98 + 31*i
        stencil = np.zeros(pixels.shape[:2], np.uint8)
        cv2.putText(stencil, row, (a, b), face, 1, 255, 2, cv2.LINE_AA)
        pixels[cv2.dilate(stencil, np.ones((7, 7), np.uint8)) > 64] = 255
        cv2.putText(pixels, row, (a, b), face, 1, (0,)*3, 2, cv2.LINE_AA)
        boxes.append([a-3, b-h-2, a+w+3, b+6])
    xs, ys, rs, bs = zip(*boxes)
    group = dict(box=[min(xs), min(ys), max(rs), max(bs)], boxes=boxes,
                 source=" ".join(rows), embedded=False, confidence=.91)
    return pixels, group, sheet


def _scan_rows(mark, first="AMAZ-", last="ING...", score=.5):
    boxes = [[60, 20, 140, 45], [54, 44, 146, 69], [55, 67, 145, 92],
             [147, 66, 175, 87], [70, 91, 130, 116], [57, 115, 143, 140]]
    return [dict(id=i, box=box, text=text, confidence=score if i == 3 else .9)
            for i, (box, text) in enumerate(zip(boxes, ("WHAT", "AN", first, mark, last, "VIEW!")))]


@pytest.mark.parametrize("direction", ["rtl", "ltr"])
@pytest.mark.parametrize("mark, score", [("7", .5), ("td", .4), ("7", .85)])
def test_side_mark_is_outside_both_wrapped_word_and_erase_mask(mark, score, direction):
    lines = _scan_rows(mark, score=score)
    group, = _groups(lines, direction, False)
    assert group["source"] == "WHAT AN AMAZ-ING... VIEW!"
    assert group["box"] == [54, 20, 146, 140]
    assert lines[3]["box"] not in group["boxes"]
    embedded, = _groups(lines, direction, True)
    assert lines[3]["box"] in embedded["boxes"]


@pytest.mark.parametrize("first, last, mark", [
    ("TRAIN", "LEAVES", "7"), ("B-", "IS", "7"), ("FLIGHT-", "LEAVES", "5"),
    ("AMAZ-", "ING", "14"), ("WELL-", "KNOWN", "I"),
])
def test_keep_numbers_codes_and_short_replies(first, last, mark):
    lines = _scan_rows(mark, first, last)
    group, = _groups(lines, "ltr", False)
    assert mark in group["source"]
    assert lines[3]["box"] in group["boxes"]


@pytest.mark.parametrize("offset, stroke", [(0, 16), (10, 28), (16, 34)])
def test_lettering_under_broken_contours(offset, stroke):
    pixels, group, sheet = _balloon(offset, stroke)
    area = region(pixels, group, [])
    assert area.keyline and not area.outline and area.widths is not None
    assert abs((area.rect.x0 + area.rect.x1) / 2 - 244) < 3
    border = np.all(sheet < 74, axis=2) & np.all(pixels < 74, axis=2)
    x, y = area.origin
    h, w = area.mask.shape
    assert not np.any(area.mask[border[y:y+h, x:x+w]])

    row = "В саду поют птицы, а игра- 7 ющие дети им подпевают."
    with pdf.open() as doc:
        count, page, _ = _compose(doc, pixels, dict(number=1, groups=[group]),
                                  [row], lambda _: None, language="ru")
        assert count == 1
        with pdf.open(stream=doc.tobytes(), filetype="pdf") as saved:
            layer = saved[page]
            assert " ".join(layer.get_text().split()) == row.replace("- 7 ", "")
            pix = layer.get_pixmap(alpha=True)
            rgba = np.frombuffer(pix.samples, np.uint8).reshape(*pixels.shape[:2], 4)
            assert not np.any(rgba[:, :, 3][border])
            y, x = np.nonzero((rgba[:, :, 3] >= 200) & (rgba[:, :, :3].max(axis=2) < 64))
            assert len(x) and np.all(((x - 244) / 84)**2 + ((y - 210) / 160)**2 < 1)
