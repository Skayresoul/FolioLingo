import io
import json
import sys
import zipfile
from types import SimpleNamespace

import pymupdf as pdf
import pytest
from PIL import Image

from manga_translator import detect
from manga_translator.formats import Book
from manga_translator.source import read_source

@pytest.mark.parametrize("ext", ["md", "TXT"])
def test_form_feeds_bom_whitespace_and_progress(tmp_path, ext):
    path = tmp_path / f"書籍.{ext}"
    text = "   こんにちは！  \r\n# Title\n\n\fДва\f\f  한글 \fFive."
    path.write_bytes(text.encode("utf-8-sig"))
    calls = []
    result = read_source(path, pages="4, 1, 3 - 4", progress=lambda *args: calls.append(args))
    assert result == [(1, "   こんにちは！  \r\n# Title\n\n"), (3, ""), (4, "  한글 ")]
    assert calls == [(1, 1, 3), (3, 2, 3), (4, 3, 3)]
    assert "\f".join(s for _, s in read_source(path)) == text

def test_bad_page_ranges_are_rejected_before_work(tmp_path):
    path = tmp_path / "test.txt"
    path.write_text("ABC\fDEF", encoding="utf-8")
    for spec in ("0", "-1", "1-", "1-3", "2-1", "1,,2", "1,X", "2.5", "1,999999999"):
        with pytest.raises(ValueError):
            read_source(path, pages=spec, progress=lambda *_: pytest.fail("started early"))
    with pytest.raises(ValueError):
        read_source(path, direction="??")

def test_ocr_raw_page_sort_and_bubble_order(tmp_path):
    path = tmp_path / "ocr_raw.json"
    data = {
        "page_0010.png": [],
        "page_009.png": [
            {"text": "Left", "box": [10, 5, 60, 23], "score": .7},
            {"text": "Right", "box": [300, 5, 360, 23], "score": .98},
            {"text": "side", "box": [300, 25, 360, 43], "score": .96},
        ],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    assert read_source(path) == [(1, "Right side\nLeft"), (2, "")]
    assert read_source(path, direction="ltr", pages="1") == [(1, "Left\nRight side")]
    data["page_0010.png"] = [{"box": [1, 2], "text": "X"}]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="page_0010.png"):
        read_source(path)

def test_embedded_pdf_text_never_renders_or_calls_ocr(tmp_path, monkeypatch):
    src = tmp_path / "mixed.pdf"
    with pdf.open() as doc:
        doc.new_page().insert_text((70, 100), "Hello from layer")
        doc.new_page()
        doc.save(src)
    monkeypatch.setattr(Book, "page", lambda *_: pytest.fail("rendered PDF"))
    monkeypatch.setattr(detect, "detect_lines", lambda *_: pytest.fail("ran OCR"))
    assert read_source(src, pages="1", ocr_language="fra") == [(1, "Hello from layer")]

@pytest.mark.parametrize("fmt", ["pdf", "cbz", "png", "directory"])
def test_local_ocr_only_for_scans_and_selected_pages(tmp_path, fmt, monkeypatch):
    source = tmp_path / f"sample.{fmt}"
    buf = io.BytesIO()
    Image.new("RGB", (320, 180), "white").save(buf, "PNG")
    if fmt == "pdf":
        with pdf.open() as doc:
            doc.new_page().insert_text((50, 50), "Layer")
            p = doc.new_page(width=320, height=180)
            p.insert_image(p.rect, stream=buf.getvalue())
            doc.save(source)
    elif fmt == "cbz":
        with zipfile.ZipFile(source, "w") as z:
            z.writestr("test.png", buf.getvalue())
    elif fmt == "directory":
        source.mkdir()
        (source / "test.png").write_bytes(buf.getvalue())
    else:
        source.write_bytes(buf.getvalue())

    def local_detect(image):
        assert image.size == (160, 90)
        return [dict(id=1, text="Hello", confidence=.8, box=[5, 5, 80, 32])]

    def local_recognize(image, lines, language):
        assert language == "fra" and image.size == (160, 90)
        return [dict(lines[0], text="Bonjour")]

    monkeypatch.setattr(detect, "detect_lines", local_detect)
    monkeypatch.setitem(sys.modules, "manga_translator.tesseract",
                        SimpleNamespace(recognize_lines=local_recognize))
    initial = [(1, "Layer")] if fmt == "pdf" else []
    n = len(initial) + 1
    assert read_source(source, max_side=160) == initial + [(n, "Hello")]
    assert read_source(source, max_side=160, ocr_language="fra") == initial + [(n, "Bonjour")]
