from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pymupdf as pdf
import pytest

from manga_translator import desktop_worker, detect
from manga_translator.bubbles import export_bubbles
from manga_translator.layout import read_layout

def _worker(request):

    source = BytesIO(json.dumps(request, ensure_ascii=False).encode("utf-8") + b"\n")
    output = BytesIO()
    desktop_worker.serve(source, output)
    *events, result = [json.loads(line) for line in output.getvalue().splitlines()]
    assert all(e["type"] == "progress" for e in events)
    return [(e["index"], e["total"]) for e in events], result

def _pixels(page):
    pixmap = page.get_pixmap(colorspace=pdf.csRGB, alpha=False)
    return np.frombuffer(pixmap.samples, np.uint8).reshape(pixmap.height, pixmap.width, 3)

def _center(page, text):
    matches = page.search_for(text)
    assert len(matches) == 1, (text, page.get_text())
    box = matches[0] * page.rotation_matrix
    return (box.tl + box.br) / 2

def _captions(path, rotation=0):
    with pdf.open() as doc:
        page = doc.new_page(width=510, height=225)
        page.draw_rect((25, 25, 475, 192), color=(0.7, 0.3, 0.1), width=3)
        for x, text in [(68, "West"), (222, "Center"), (382, "East")]:
            page.insert_text((x, 85), text, fontsize=15)
        page.draw_line((30, 157), (447, 184), color=(0.03, 0.35, 0.8), width=4)
        page.set_cropbox(pdf.Rect(13, 19, 487, 201))
        page.set_rotation(rotation)
        doc.set_metadata({"title": "Synthetic-001"})
        doc.save(path)

def test_desktop_lettering_changes_without_rereading_or_translating(tmp_path):
    source = tmp_path / "source.pdf"
    _captions(source)
    _, layout = read_layout(source, ocr_language="off")
    options = dict(op="bubbles", original=str(source), layout=layout,
                   items=[dict(number=1, text="Да!\nДа!\nДа!")])
    sizes = []
    for font, scale in [("comic", .85), ("comic", 1.3), ("bold", 1), ("classic", 1)]:
        target = tmp_path / f"{font}-{scale}.pdf"
        _, reply = _worker(dict(options, path=str(target), font=font, scale=scale))
        assert reply["type"] == "result", reply
        with pdf.open(target) as doc:
            runs = doc[0].get_texttrace()
            assert len(runs) == 3
            assert doc[0].get_text().split() == ["Да!"] * 3
            sizes.append(runs[0]["size"])
            if (Path("C:/Windows/Fonts") / "comicz.ttf").exists():
                name = runs[0]["font"]
                assert ("Comic" in name) == (font != "classic")
                if font == "bold":
                    assert "Bold" in name
    assert sizes[1] / sizes[0] == pytest.approx(1.3 / .85, rel=.001)

@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_cropped_rotated_pdf_preserves_geometry_and_assigns_each_caption(tmp_path, rotation):
    source, target = tmp_path / "uncut.pdf", tmp_path / "result.pdf"
    _captions(source, rotation)
    old = source.read_bytes()
    rows, layout = read_layout(source, direction="ltr", ocr_language="off")
    mapping = {"West": "Запад", "East": "Восток", "Center": "Центр"}
    source_lines = rows[0][1].splitlines()
    assert sorted(source_lines) == sorted(mapping)
    export_bubbles(source, target, layout, [(1, "\n".join(mapping[s] for s in source_lines))])
    assert source.read_bytes() == old
    with pdf.open(source) as before, pdf.open(target) as after:
        p, q = before[0], after[0]
        assert q.rotation == rotation
        assert (q.cropbox, q.mediabox, q.rect) == (p.cropbox, p.mediabox, p.rect)
        untouched = np.ones(_pixels(p).shape[:2], dtype=bool)
        y, x = np.ogrid[:untouched.shape[0], :untouched.shape[1]]
        for original, translated in mapping.items():
            assert not q.search_for(original)
            center = _center(p, original)
            assert abs(center - _center(q, translated)) < 5
            untouched &= (abs(x - center.x) > 55) | (abs(y - center.y) > 55)
        np.testing.assert_array_equal(_pixels(p)[untouched], _pixels(q)[untouched])

@pytest.mark.parametrize(("direction", "order"), [
    ("ltr", "West\nCenter\nEast"), ("rtl", "East\nCenter\nWest"),
])
@pytest.mark.parametrize("line", [0, 1, 2])
def test_blank_crlf_rows_keep_original_without_shifting_assignments(tmp_path, direction, order, line):
    source, target = tmp_path / "captions.pdf", tmp_path / "output.pdf"
    _captions(source)
    rows, layout = read_layout(source, direction=direction, ocr_language="off")
    assert rows == [(1, order)]
    texts = ["", "", ""]
    texts[line] = "Дом"
    export_bubbles(source, target, layout, [(1, "\r\n".join(texts))])
    with pdf.open(source) as before, pdf.open(target) as after:
        for i, caption in enumerate(order.splitlines()):
            expected = texts[i] or caption
            assert abs(_center(before[0], caption) - _center(after[0], expected)) < 3
            if i == line:
                assert not after[0].search_for(caption)

@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_two_lines_in_a_rotated_caption_keep_reading_order_and_one_slot(tmp_path, rotation):
    source, target = tmp_path / "two-lines.pdf", tmp_path / "translated.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=240, height=170)
        page.insert_text((73, 70), "Good\nmorning!", fontsize=16)
        page.set_rotation(rotation)
        doc.save(source)
    rows, layout = read_layout(source, ocr_language="off")
    assert rows == [(1, "Good morning!")]
    group, = layout["pages"][0]["groups"]
    assert group["embedded"] and len(group["boxes"]) == 2
    export_bubbles(source, target, layout, [(1, "Привет!")])
    with pdf.open(target) as doc:
        assert doc[0].get_text().strip() == "Привет!"

def test_desktop_round_trip_preserves_88_pages_including_blank_first_middle_last(tmp_path, monkeypatch):
    source = tmp_path / "глава 88.pdf"
    target = tmp_path / "перевод.pdf"
    blank = {1, 44, 88}
    with pdf.open() as doc:
        for n in range(1, 89):
            page = doc.new_page(width=152, height=85)
            if n not in blank:
                page.insert_text((42, 48), f"Tile {n:03}", fontsize=14)
        doc.save(source)
    monkeypatch.setattr(detect, "detect_lines", lambda _: pytest.fail("unexpected OCR"))
    progress, reply = _worker(dict(op="read", path=source.as_uri(), with_layout=True, ocr="auto"))
    assert reply["type"] == "result", reply
    assert progress == [(n, 88) for n in range(1, 89)]
    assert [p["number"] for p in reply["layout"]["pages"]] == list(range(1, 89))
    expected = [dict(number=n, text="" if n in blank else f"Tile {n:03}") for n in range(1, 89)]
    assert reply["items"] == expected
    for item in expected:
        item["text"] = item["text"].replace("Tile", "Лист")
    saved, result = _worker(dict(op="bubbles", original=str(source), path=str(target),
                                 layout=reply["layout"], items=expected))
    assert result["type"] == "result", result
    assert progress == saved
    with pdf.open(target) as doc:
        assert len(doc) == 88
        for page, item in zip(doc, expected):
            assert " ".join(page.get_text().split()) == item["text"]
            if item["number"] in blank:
                assert np.all(_pixels(page) == 255)

@pytest.mark.parametrize("bad", ["Лево\nПраво", "Лево\nЦентр\nПраво\n", "Лево\r\n\r\nЦентр\r\nПраво"])
def test_worker_rejects_misplaced_newlines_before_replacing_target(tmp_path, bad):
    source, target = tmp_path / "input.pdf", tmp_path / "existing.pdf"
    _captions(source)
    target.write_bytes(b"previous export")
    _, layout = read_layout(source, ocr_language="off")
    progress, error = _worker(dict(op="bubbles", original=str(source), path=str(target),
                                   layout=layout, items=[dict(number=1, text=bad)]))
    assert not progress
    assert error["type"] == "error" and "Стр. 1" in error["message"]
    assert target.read_bytes() == b"previous export"

def test_changed_input_of_same_length_invalidates_layout(tmp_path):
    source, target = tmp_path / "input.pdf", tmp_path / "output.pdf"
    _captions(source)
    _, layout = read_layout(source, ocr_language="off")
    data = source.read_bytes()
    assert b"Synthetic-001" in data
    source.write_bytes(data.replace(b"Synthetic-001", b"Synthetic-002"))
    with pytest.raises(ValueError, match="изменил"):
        export_bubbles(source, target, layout, [(1, "А\nБ\nВ")])
    assert not target.exists()

def test_refuses_to_replace_input_pdf(tmp_path):
    source = tmp_path / "book.pdf"
    _captions(source)
    old = source.read_bytes()
    _, layout = read_layout(source, ocr_language="off")
    with pytest.raises(ValueError, match="оригинал"):
        export_bubbles(source, source, layout, [(1, "А\nБ\nВ")])
    assert source.read_bytes() == old

@pytest.mark.parametrize("items", [
    [(1, "Привет")], [(2, ""), (1, "Привет")], [(1, "Привет"), (2, "Лишняя строка")],
])
def test_missing_reordered_or_unexpectedly_filled_pages_fail_before_export(tmp_path, items):
    source, target = tmp_path / "two-pages.pdf", tmp_path / "new.pdf"
    with pdf.open() as doc:
        doc.new_page(width=160, height=90).insert_text((37, 40), "Hello")
        doc.new_page(width=160, height=90)
        doc.save(source)
    _, layout = read_layout(source, ocr_language="off")
    with pytest.raises(ValueError):
        export_bubbles(source, target, layout, items)
    assert not target.exists()

def _scan():

    with pdf.open() as template:
        page = template.new_page(width=540, height=210)
        page.draw_rect(page.rect, color=None, fill=(0.13, 0.46, 0.52))
        page.draw_line((10, 182), (489, 205), color=(0.95, 0.6, 0.3), width=5)
        boxes = []
        for i, (cx, text, paper, ink) in enumerate([
            (137, "MORNING", (0.98, 0.93, 0.77), (0, 0, 0)),
            (403, "EVENING", (0.12, 0.09, 0.15), (1, 1, 1)),
        ], 1):
            page.draw_oval((cx-115, 26, cx+115, 166), color=(0.21, 0.13, 0.06),
                           width=4, fill=paper)
            width = pdf.get_text_length(text, fontsize=24)
            page.insert_text((cx-width/2, 104), text, fontsize=24, color=ink)
            box = list(page.search_for(text)[0].irect)
            boxes.append(dict(id=i, box=box, text=text, confidence=0.99))
        return page.get_pixmap().tobytes("png"), _pixels(page), boxes

@pytest.mark.parametrize("extension", ["pdf", "cbz"])
def test_scans_retain_both_background_colors_and_all_art_outside_text(tmp_path, monkeypatch, extension):
    source, target = tmp_path / f"scan.{extension}", tmp_path / "translated.pdf"
    image, original, boxes = _scan()
    if extension == "cbz":
        with ZipFile(source, "w") as archive:
            archive.writestr("chapter/01.png", image)
    else:
        with pdf.open() as doc:
            page = doc.new_page(width=540, height=210)
            page.insert_image(page.rect, stream=image)
            doc.save(source)

    def read(image):
        np.testing.assert_array_equal(np.asarray(image), original)
        return boxes

    monkeypatch.setattr(detect, "detect_lines", read)
    rows, layout = read_layout(source, direction="rtl", ocr_language="rapid")
    assert rows == [(1, "EVENING\nMORNING")]
    assert all(not g["embedded"] for g in layout["pages"][0]["groups"])
    export_bubbles(source, target, layout, [(1, "Нет\nДа")])
    with pdf.open(target) as doc:
        page = doc[0]
        pixels = _pixels(page)
        assert pixels.shape == original.shape
        assert [(im["width"], im["height"]) for im in page.get_image_info()] == [(540, 210)]
        art = np.ones(original.shape[:2], dtype=bool)
        for cx, translation, dark in [(137, "Да", False), (403, "Нет", True)]:
            assert abs(_center(page, translation) - pdf.Point(cx, 95)) < 7
            art[49:141, cx-84:cx+84] = False

            paper = original[57, cx]
            for dx in (-42, 42):
                strip = np.s_[82:108, cx+dx-4:cx+dx+4]
                assert np.any(original[strip] != paper)
                assert np.abs(pixels[strip].astype(int) - paper).max() <= 2
            lettering = pixels[69:121, cx-35:cx+35]
            assert (lettering.max() > 245 if dark else lettering.min() < 10)
        np.testing.assert_array_equal(pixels[art], original[art])

def test_mixed_scan_prefers_searchable_text_over_overlapping_ocr(tmp_path, monkeypatch):
    source, target = tmp_path / "hybrid.pdf", tmp_path / "result.pdf"
    image, _, boxes = _scan()
    with pdf.open() as doc:
        page = doc.new_page(width=540, height=210)
        page.insert_image(page.rect, stream=image)

        page.insert_text((boxes[0]["box"][0], 104), "MORNING", fontsize=24, render_mode=3)
        doc.save(source)
    boxes[0]["text"] = "M0RNING"
    monkeypatch.setattr(detect, "detect_lines", lambda _: boxes)
    rows, layout = read_layout(source, direction="ltr", ocr_language="rapid")
    assert rows == [(1, "MORNING\nEVENING")]
    assert [g["embedded"] for g in layout["pages"][0]["groups"]] == [True, False]
    export_bubbles(source, target, layout, [(1, "Утро\nВечер")])
    with pdf.open(target) as doc:
        page = doc[0]
        assert sorted(page.get_text().split()) == ["Вечер", "Утро"]
        assert _center(page, "Утро").x < _center(page, "Вечер").x


def test_proofread_box_must_stay_on_page_and_overlap_the_original():
    from manga_translator.bubbles import _review_rect

    page = pdf.Rect(0, 0, 300, 400)
    group = {"box": [40, 50, 120, 150]}
    assert _review_rect(group, page) is None
    assert _review_rect(dict(group, text_rect=[30, 30, 140, 155]), page) == pdf.Rect(30, 30, 140, 155)
    for rect in [[0, -1, 120, 100], [50, 50, 50, 50], [130, 160, 200, 180],
                 [1, 2, 3], [0, 0, float('nan'), 100], [True, 0, 100, 100]]:
        with pytest.raises(ValueError):
            _review_rect(dict(group, text_rect=rect), page)
