import io
import zipfile

import pymupdf as pdf
import pytest
from PIL import Image

from manga_translator import formats
from manga_translator.formats import Book

def png(color, size=(160, 240)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()

def test_folder_and_individual_image(tmp_path):
    (tmp_path / "страница10.PNG").write_bytes(png("red"))
    Image.new("RGBA", (180, 90), (0, 0, 0, 0)).save(tmp_path / "страница2.png")
    (tmp_path / ".hidden.png").write_bytes(png("blue"))
    other = tmp_path / "rendered"
    other.mkdir()
    (other / "1.png").write_bytes(png("black"))
    with Book(tmp_path, max_side=90) as book:
        assert len(book) == 2
        p = book.page(1)
        assert p.mode == "RGB" and p.size == (90, 45)
        assert p.getpixel((0, 0)) == (255, 255, 255)
        assert book.page(2).getpixel((0, 0)) == (255, 0, 0)
        for invalid in (0, 3, -1, True, 1.5):
            with pytest.raises(IndexError):
                book.page(invalid)
    with pytest.raises(ValueError):
        book.page(1)
    with Book(tmp_path / "страница10.PNG") as book:
        assert len(book) == 1
        assert book.page(1).size == (160, 240)

def test_orientation_and_metadata(tmp_path):
    exif = Image.Exif()
    exif[274] = 6
    src = tmp_path / "page.jpg"
    Image.new("RGB", (80, 140), "white").save(src, exif=exif)
    with Book(src) as book:
        im = book.page(1)
        assert im.size == (140, 80)
        assert not im.info

@pytest.mark.parametrize("ext", [".cbz", ".zip"])
def test_nested_archive_natural_order_and_unsafe_members(tmp_path, ext):
    src = tmp_path / ("пример" + ext)
    with zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("巻10/p1.png", png("red"))
        archive.writestr("巻2/p12.png", png("blue"))
        archive.writestr("巻2/p2.png", png("white"))
        for path in ("../outside.png", "..\\other.png", "D:/x.png",
                     "/etc/example.png", "__MACOSX/image.png", "notes.txt"):
            archive.writestr(path, png("black"))
    with Book(src) as book:
        assert len(book) == 3
        pixels = [book.page(i).getpixel((1, 1)) for i in range(1, 4)]
        assert pixels == [(255, 255, 255), (0, 0, 255), (255, 0, 0)]
    assert list(tmp_path.iterdir()) == [src]

def test_malformed_oversize_and_empty_files(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        Book(tmp_path)
    archive = tmp_path / "test.cbz"
    archive.write_bytes(b"wrong format")
    with pytest.raises(ValueError):
        Book(archive)
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("1.png", b"not an image")
        z.writestr("2.png", png("blue"))
    with Book(archive) as book:
        with pytest.raises(ValueError, match="страница 1"):
            book.page(1)
        monkeypatch.setattr(formats, "_MAX_FILE_BYTES", 32)
        with pytest.raises(ValueError, match="страница 2"):
            book.page(2)
    with pytest.raises(ValueError):
        Book(archive, max_side=0)

def test_pdf_native_resolution_rotation_and_vector_content(tmp_path):
    src = tmp_path / "скан.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=450)
        page.insert_image(page.rect, stream=png("white", (400, 600)))
        page.draw_rect((10, 10, 40, 40), fill=(0, 0, 0))
        page.set_rotation(90)
        doc.new_page(width=160, height=200).insert_text((30, 40), "Hello")
        doc.save(src)
    with Book(src) as book:
        assert len(book) == 2
        scan = book.page(1)
        assert scan.size == (600, 400)
        assert scan.getpixel((565, 35)) == (0, 0, 0)
        assert book.page(2).size == (480, 600)
    with Book(src, max_side=150) as book:
        assert book.page(1).size == (150, 100)
        assert book.page(2).size == (120, 150)
