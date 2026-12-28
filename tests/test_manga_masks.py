import cv2
import numpy as np
import pymupdf as pdf
import pytest

from manga_translator.balloon_area import region
from manga_translator.bubbles import _compose, _continue_flat_colors, _cover

def _render(layer, original):
    pix = layer.get_pixmap(alpha=True)
    rgba = np.frombuffer(pix.samples, np.uint8).reshape(*original.shape[:2], 4)

    return rgba[:, :, :3] + (original * (1 - rgba[:, :, 3:]/255)).round().astype(np.uint8)

def _paper():
    y, x = np.indices((220, 320))
    shade = (x + 2*y) // 22
    return np.stack((255-shade, 253-shade, 247-shade), axis=2).astype(np.uint8)

def _label(bg, rows, outline=False, inverse=False):
    pixels = bg.copy()
    boxes = []
    face = cv2.FONT_HERSHEY_DUPLEX | cv2.FONT_ITALIC
    for n, row in enumerate(rows):
        w, h = cv2.getTextSize(row, face, 1, 2)[0]
        x, y = (320 - w)//2, 95 + n*38
        if outline:
            stencil = np.zeros(pixels.shape[:2], np.uint8)
            cv2.putText(stencil, row, (x, y), face, 1, 255, 2, cv2.LINE_AA)
            pixels[cv2.dilate(stencil, np.ones((7, 7), np.uint8)) > 64] = 255
        cv2.putText(pixels, row, (x, y), face, 1, (0,)*3, 2, cv2.LINE_AA)
        boxes.append([x-3, y-h-3, x+w+3, y+5])
    a, b, c, d = zip(*boxes)
    group = dict(box=[min(a), min(b), max(c), max(d)], boxes=boxes,
                 source=" ".join(rows), embedded=False, confidence=.9)
    return (255 - pixels if inverse else pixels), group

@pytest.mark.parametrize("inverse", [False, True])
def test_shaded_background_repaired_only_at_ink(inverse):
    paper = _paper()
    pixels, group = _label(paper, ["HEY,", "MOM!"], inverse=inverse)
    if inverse:
        paper = 255 - paper
    area = region(pixels, group, [])
    assert not area.outline and area.dark == inverse
    with pdf.open() as doc:
        layer = doc.new_page(width=320, height=220)
        _cover(layer, area)
        restored = _render(layer, pixels)

        marks = np.any(paper != pixels, axis=-1)
        error = np.abs(restored.astype(int) - paper)
        assert error[marks].mean() < 1.1
        assert error.max() < 6
        assert np.array_equal(restored[:, :80], paper[:, :80])
        image, = layer.get_images()
        assert doc.xref_get_key(image[1], "ColorSpace")[1] == "/DeviceGray"

@pytest.mark.parametrize("inverse", [False, True])
def test_old_outline_disappears_on_tinted_paper(inverse):
    paper = _paper()
    pixels, group = _label(paper, ["SOUTH", "BOUND!"], outline=True, inverse=inverse)
    if inverse:
        paper = 255 - paper
    area = region(pixels, group, [])
    assert not area.outline and area.dark == inverse
    with pdf.open() as doc:
        layer = doc.new_page(width=320, height=220)
        _cover(layer, area)
        restored = _render(layer, pixels)
    marks = np.any(paper != pixels, axis=-1)
    error = np.abs(restored.astype(int) - paper)
    assert error[marks].mean() < 1.2
    assert error.max() < 6
    np.testing.assert_array_equal(restored[:, :70], paper[:, :70])

@pytest.mark.parametrize("inverse", [False, True])
def test_outlined_words_over_artwork_are_replaced_once(inverse):
    art = np.empty((220, 320, 3), dtype=np.uint8)
    art[:] = (45, 62, 99)
    art[:, 100:147] = (222, 116, 78)
    art[83:109] = (52, 154, 172)
    art[109:135, 156:] = (165, 54, 132)
    pixels, group = _label(art, ["WAIT, WHAT?", "THE TRAIN!"], outline=True, inverse=inverse)
    if inverse:
        art = 255 - art
    area = region(pixels, group, [])
    assert area.outline and area.dark == inverse
    x, y = area.origin
    h, w = area.mask.shape
    original = np.max(np.abs(pixels.astype(int) - art), axis=-1) > 80
    assert np.all(area.mask[original[y:y+h, x:x+w]])
    with pdf.open() as doc:
        count, page, _ = _compose(doc, pixels, dict(number=1, groups=[group]), ["Уже?"],
                                  lambda msg: pytest.fail(msg))
        assert count == 1
        doc.subset_fonts()
        with pdf.open(stream=doc.tobytes(garbage=3, deflate=True), filetype="pdf") as saved:
            layer = saved[page]
            assert layer.get_text().strip() == "Уже?"
            out = _render(layer, pixels)
            assert np.array_equal(out[:52], art[:52])
            assert np.array_equal(out[:, :25], art[:, :25])
            assert out[80:139, 130:190].min() < 10
            assert out[80:139, 130:190].max() > 245

            side = out[67:140, 53:90]
            assert side.min() > 8 and side.max() < 248

def test_colored_window_row_has_no_lettering():
    pixels = np.zeros((190, 420, 3), dtype=np.uint8)
    pixels[:] = (20, 44, 66)
    pixels[57:64] = (220, 104, 76)
    pixels[117:130] = (218, 110, 72)
    for x in range(23, 394, 40):
        pixels[69:113, x:x+28] = (255, 211, 120)
    box = [18, 54, 415, 128]
    assert region(pixels, dict(box=box, boxes=[box]), []) is None

def test_translucent_balloon_has_plain_type_even_across_a_dark_seam():
    paper = np.full((220, 320, 3), 155, np.uint8)
    paper[:, 160:] = (248, 237, 227)
    cv2.line(paper, (135, 0), (190, 220), (63,)*3, 2)
    cv2.ellipse(paper, (160, 105), (108, 92), 0, 0, 360, (12,)*3, 4)
    pixels, group = _label(paper, ["HMM..."], outline=True)
    area = region(pixels, group, [])
    assert area.keyline and not area.outline
    assert area.rect.width >= 3 * area.unit and area.rect.height >= 2 * area.unit
    with pdf.open() as doc:
        _, number, _ = _compose(doc, pixels, dict(number=1, groups=[group]),
                                ["Хм…"], lambda msg: pytest.fail(msg))
        page = doc[number]
        assert [span["type"] for span in page.get_texttrace()] == [0]
        out = _render(page, pixels)
        np.testing.assert_array_equal(out[:, :45], pixels[:, :45])

@pytest.mark.parametrize("angle", [32, -58])
def test_slanted_sound_effect_keeps_baseline_and_single_searchable_caption(angle):
    from manga_translator.layout import _groups

    paper = np.full((220, 320, 3), (48, 83, 145), np.uint8)
    pixels, label = _label(paper, ["THUMP"], outline=True)
    transform = cv2.getRotationMatrix2D((160, 110), angle, 1)
    pixels = cv2.warpAffine(pixels, transform, (320, 220), borderMode=cv2.BORDER_REPLICATE)
    x, y, r, b = label["box"]
    quad = np.array([[x, y, 1], [r, y, 1], [r, b, 1], [x, b, 1]]) @ transform.T
    box = np.r_[np.floor(quad.min(axis=0)), np.ceil(quad.max(axis=0))].astype(int).tolist()
    line = dict(id=1, box=box, text="THUMP", confidence=.95, quad=quad.tolist())
    groups = _groups([line], "ltr", False)
    area = region(pixels, groups[0], [])
    assert area.outline
    assert area.unit == pytest.approx(b-y, abs=.01)
    with pdf.open() as doc:
        _, number, _ = _compose(doc, pixels, dict(number=1, groups=groups),
                                ["Бух!"], lambda msg: pytest.fail(msg))
        page = doc[number]
        assert page.get_text().strip() == "Бух!"
        dx, dy = page.get_texttrace()[0]["dir"]
        assert np.degrees(np.arctan2(-dy, dx)) == pytest.approx(angle, abs=.1)
        assert all(area.rect.contains(pdf.Rect(bounds))
                   for kind, bounds in page.get_bboxlog() if kind == "fill-text")

def test_continue_only_lines_with_matching_endpoints():
    pixels = np.full((4, 20, 3), 50, np.uint8)
    pixels[1, :, :] = (186, 100, 47)
    pixels[2, 15:] = (200, 0, 150)
    expected = pixels.copy()
    gaps = np.zeros((4, 20), np.uint8)
    gaps[:3, 4:15] = 1
    gaps[3, :5] = 1
    pixels[gaps != 0] = 0
    _continue_flat_colors(pixels, gaps)
    np.testing.assert_array_equal(pixels[:2], expected[:2])
    assert not gaps[:2].any()
    assert gaps[2, 4:15].all()
    assert gaps[3, :5].all()
