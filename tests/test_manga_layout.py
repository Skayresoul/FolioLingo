import io
import json
import os
import zipfile

import numpy as np
import pymupdf as pdf
import pytest
from PIL import Image

from manga_translator import detect, tesseract
from manga_translator.formats import Book
from manga_translator.layout import check_stamp, read_layout

def png(size):
    stream = io.BytesIO()
    Image.new("RGB", size, "white").save(stream, "PNG")
    return stream.getvalue()

@pytest.mark.parametrize("kind", ["folder", "cbz", "png"])
def test_layout_retains_ocr_boxes_rows_and_empty_pages(tmp_path, monkeypatch, kind):
    source = tmp_path / f"книга.{kind}"
    first, last = png((700, 450)), png((200, 300))
    if kind == "folder":
        source.mkdir()
        (source / "10.png").write_bytes(last)
        (source / "2.png").write_bytes(first)
    elif kind == "cbz":
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("pages/10.png", last)
            archive.writestr("pages/2.png", first)
    else:
        source.write_bytes(first)

    def local_detect(image):
        if image.size == (200, 300):
            return []
        assert image.size == (700, 450)
        return [
            dict(id=2, box=[10, 10, 70, 30], text="Left", confidence=0.8),
            dict(id=5, box=[350, 10, 470, 30], text="On\nthe", confidence=0.9),
            dict(id=6, box=[350, 32, 470, 52], text="right", confidence=0.5),
            dict(id=8, box=[10, 32, 70, 52], text="  ", confidence=0.0),
        ]

    monkeypatch.setattr(detect, "detect_lines", local_detect)
    notes, calls = [], []
    pages, layout = read_layout(source, progress=lambda *a: calls.append(a), notice=notes.append)
    assert pages == [(1, "On the right\nLeft")] + ([(2, "")] if kind != "png" else [])
    assert calls == [(n, n, len(pages)) for n, _ in pages]
    assert len(notes) == 1 and "2 из 4" in notes[0]
    assert len(layout["pages"]) == len(pages)
    assert layout["pages"][0] == {
        "number": 1, "size": [700, 450],
        "language": {"code": "en", "confidence": .78},
        "groups": [
            dict(box=[350, 10, 470, 52], boxes=[[350, 10, 470, 30], [350, 32, 470, 52]],
                 embedded=False, source="On the right", confidence=0.7),
            dict(box=[10, 10, 70, 30], boxes=[[10, 10, 70, 30]],
                 embedded=False, source="Left", confidence=0.8),
        ],
    }
    if kind != "png":
        assert layout["pages"][1] == {"number": 2, "size": [200, 300], "groups": []}
    check_stamp(source, json.loads(json.dumps(layout)))
    assert read_layout(source, direction="ltr")[0][0] == (1, "Left\nOn the right")

@pytest.mark.parametrize("direction", ["ltr", "rtl"])
def test_side_by_side_ocr_captions_preserve_all_boxes(tmp_path, monkeypatch, direction):
    source = tmp_path / "captions.png"
    source.write_bytes(png((320, 180)))
    left = [[41, 18, 123, 42], [18, 40, 148, 66], [25, 64, 141, 88], [50, 87, 112, 112]]
    right = [[182, 12, 232, 35], [157, 35, 255, 59], [171, 58, 245, 82]]
    lines = [
        dict(box=box, text=word, confidence=score)
        for boxes, words, score in [(left, "Where is the station?", .8), (right, "Across the street.", .9)]
        for box, word in zip(boxes, words.split())
    ]
    lines.sort(key=lambda line: line["box"][1])
    monkeypatch.setattr(detect, "detect_lines", lambda _: [dict(line, id=i) for i, line in enumerate(lines)])
    pages, layout = read_layout(source, direction=direction, ocr_language="rapid")
    expected = [
        dict(box=[18, 18, 148, 112], boxes=left, embedded=False, source="Where is the station?", confidence=.8),
        dict(box=[157, 12, 255, 82], boxes=right, embedded=False, source="Across the street.", confidence=.9),
    ]
    if direction == "rtl":
        expected.reverse()
    assert pages == [(1, "\n".join(g["source"] for g in expected))]
    assert layout["pages"][0]["groups"] == expected

@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_cropped_rotated_pdf_matches_actual_text_pixels(tmp_path, monkeypatch, rotation):
    source = tmp_path / "crop.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=500, height=700)
        page.insert_text((10, 30), "Outside")
        page.insert_text((180, 210), "Hello\nWorld")
        page.set_cropbox(pdf.Rect(100, 100, 400, 500))
        page.set_rotation(rotation)
        doc.new_page()
        doc.save(source)
    monkeypatch.setattr(detect, "detect_lines", lambda _: pytest.fail("unnecessary OCR"))
    pages, layout = read_layout(source)
    assert pages == [(1, "Hello World"), (2, "")]
    first = layout["pages"][0]
    group, = first["groups"]
    assert group["embedded"] and group["confidence"] == 1
    assert len(group["boxes"]) == 2
    x, y, r, b = group["box"]
    with Book(source) as book, book.page(1) as image:
        assert first["size"] == list(image.size)
        ys, xs = np.where(np.asarray(image)[:, :, 0] < 100)
        assert 0 <= xs.min() - x < 20 and 0 <= ys.min() - y < 20
        assert 0 < r - xs.max() < 20 and 0 < b - ys.max() < 20
        with pytest.raises(ValueError, match="PDF"):
            book.full_image(1)

@pytest.mark.parametrize("angle", [90, 180, 270])
def test_rotated_text_keeps_line_order_inside_caption(tmp_path, angle):
    source = tmp_path / "sideways.pdf"
    with pdf.open() as doc:
        doc.new_page().insert_text((200, 200), "First\nSecond", rotate=angle)
        doc.save(source)
    for direction in ("ltr", "rtl"):
        assert read_layout(source, direction=direction)[0] == [(1, "First Second")]

def test_complete_chapter_retains_all_88_pages_and_numbering(tmp_path):
    source = tmp_path / "chapter.pdf"
    expected = [(n, "" if n in (1, 6, 55, 87) else f"Page {n}") for n in range(1, 89)]
    with pdf.open() as doc:
        for _, text in expected:
            page = doc.new_page(width=100, height=120)
            if text:
                page.insert_text((15, 30), text)
        doc.save(source)
    calls = []
    pages, layout = read_layout(source, progress=lambda *args: calls.append(args))
    assert pages == expected
    assert [p["number"] for p in layout["pages"]] == list(range(1, 89))
    assert calls == [(n, n, 88) for n in range(1, 89)]

def test_scan_with_digital_footer_uses_both_sources_once(tmp_path, monkeypatch):
    source = tmp_path / "scan.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        page.insert_image(page.rect, stream=png((400, 600)))
        page.insert_text((180, 570), "Footer", fontsize=10)
        doc.save(source)

    def local_detect(image):
        assert image.size == (400, 600)
        return [
            dict(id=1, box=[180, 560, 210, 572], text="F00ter", confidence=0.7),
            dict(id=2, box=[50, 35, 140, 60], text="Text", confidence=0.9),
        ]

    def local_recognize(image, lines, language):
        assert len(lines) == 1 and lines[0]["id"] == 2 and language == "fra"
        return [dict(lines[0], text="Bonjour")]

    monkeypatch.setattr(detect, "detect_lines", local_detect)
    monkeypatch.setattr(tesseract, "recognize_lines", local_recognize)
    pages, layout = read_layout(source, ocr_language="fra")
    assert pages == [(1, "Bonjour\nFooter")]
    assert [g["embedded"] for g in layout["pages"][0]["groups"]] == [False, True]
    assert read_layout(source, ocr_language="off")[0] == [(1, "Footer")]

@pytest.mark.parametrize("archive", [False, True])
def test_full_image_keeps_native_resolution_and_orientation(tmp_path, archive):
    source = tmp_path / "strip.jpg"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (9001, 200), "white").save(source, exif=exif)
    if archive:
        with zipfile.ZipFile(tmp_path / "strip.cbz", "w") as z:
            z.write(source, arcname=source.name)
        source = tmp_path / "strip.cbz"
    with Book(source) as book, book.full_image(1) as frame:
        assert frame.size == (200, 9001)
        assert book.page(1).height == 2400
    assert read_layout(source, ocr_language="off")[1]["pages"][0]["size"][1] == 2400

def test_stamp_rejects_replaced_file_and_changed_folder(tmp_path):
    source = tmp_path / "1.bmp"
    Image.new("RGB", (64, 32), "white").save(source)
    stamp = source.stat()
    _, single = read_layout(source, ocr_language="off")
    _, folder = read_layout(tmp_path, ocr_language="off")
    (tmp_path / "notes.txt").write_text("notes", encoding="utf-8")
    check_stamp(tmp_path, folder)
    Image.new("RGB", (64, 32), "blue").save(source)
    os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    with pytest.raises(ValueError, match="изменились"):
        check_stamp(source, single)
    with pytest.raises(ValueError, match="изменились"):
        check_stamp(tmp_path, folder)
    _, folder = read_layout(tmp_path, ocr_language="off")
    source.rename(tmp_path / "2.bmp")
    with pytest.raises(ValueError):
        check_stamp(tmp_path, folder)
    with pytest.raises(ValueError):
        check_stamp(source, single)

def test_specks_near_lettering_do_not_create_rows_or_erase_ellipses(tmp_path, monkeypatch):
    source = tmp_path / "row.png"
    source.write_bytes(png((320, 150)))
    lines = [
        dict(id=1, text="HEY!", confidence=.9, box=[20, 40, 90, 62]),
        dict(id=2, text="..", confidence=.8, box=[91, 60, 97, 65]),
        dict(id=3, text="...", confidence=.9, box=[110, 50, 124, 56]),
        dict(id=4, text="…", confidence=.9, box=[220, 50, 250, 62]),
    ]
    monkeypatch.setattr(detect, "detect_lines", lambda _: lines)
    pages, layout = read_layout(source, direction="ltr", ocr_language="rapid")
    assert pages == [(1, "HEY!\n...\n…")]
    assert layout["pages"][0]["groups"][0]["boxes"] == [lines[0]["box"]]

def test_uncorroborated_short_word_on_blank_background_is_rejected(tmp_path, monkeypatch):
    source = tmp_path / "empty.png"
    source.write_bytes(png((320, 150)))
    candidate = dict(id=1, text="", confidence=0, box=[90, 44, 180, 85])
    monkeypatch.setattr(detect, "detect_lines", lambda _: [candidate])
    monkeypatch.setattr(tesseract, "recognize_lines",
                        lambda *_: [dict(candidate, text="AY", confidence=.73)])
    assert read_layout(source, ocr_language="eng")[0] == [(1, "")]
