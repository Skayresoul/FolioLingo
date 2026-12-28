import zipfile

import pymupdf as pdf
import pytest
from PIL import Image

from manga_translator import assemble, formats
from manga_translator.assemble import append_scan, merge_images
from manga_translator.formats import Book

def jpeg(path, orientation=1):

    image = Image.new("RGB", (128, 64), "white")
    image.paste("red", (0, 0, 64, 32))
    image.paste("blue", (64, 0, 128, 32))
    image.paste("green", (0, 32, 64, 64))
    exif = Image.Exif()
    exif[274] = orientation
    image.save(path, exif=exif, dpi=(300, 300))

@pytest.mark.parametrize("orientation", range(1, 9))
def test_jpeg_orientation_and_compressed_stream(tmp_path, orientation):
    source, target = tmp_path / "план.JPG", tmp_path / "result.pdf"
    jpeg(source, orientation)
    merge_images([source], target)
    with pdf.open(target) as doc, Book(source) as book, book.full_image(1) as expected:
        page = doc[0]
        pix = page.get_pixmap()
        assert (pix.width, pix.height) == expected.size
        for x in (10, pix.width - 10):
            for y in (10, pix.height - 10):
                assert pix.pixel(x, y) == pytest.approx(expected.getpixel((x, y)), abs=3)
        if orientation in (1, 3, 6, 8):
            xref = page.get_images()[0][0]
            assert doc.xref_stream_raw(xref) == source.read_bytes()

def test_order_repeats_alpha_and_multiple_batches(tmp_path, monkeypatch):
    first, second = tmp_path / "10.png", tmp_path / "2.png"
    Image.new("RGBA", (17, 31), (255, 0, 0, 128)).save(first)
    Image.new("RGB", (74, 55), "green").save(second)
    target = tmp_path / "новая папка" / "книга.PDF"
    monkeypatch.setattr(assemble, "_BATCH_BYTES", 1)
    calls = []
    merge_images([first, second, first], target, lambda *args: calls.append(args))
    assert calls == [(1, 3), (2, 3), (3, 3)]
    with pdf.open(target) as result:
        assert len(result) == 3 and not result.is_repaired
        assert [tuple(p.rect)[2:] for p in result] == [(17, 31), (74, 55), (17, 31)]
        assert [p.get_pixmap().pixel(0, 0) for p in result] == [
            (255, 127, 127), (0, 128, 0), (255, 127, 127)]

def test_reuse_rgb_png_data_and_reject_corrupt_scan(tmp_path):
    src, dst = tmp_path / "scan.png", tmp_path / "book.pdf"
    with Image.effect_noise((694, 620), 55).convert("RGB") as scan:
        scan.save(src)
        merge_images([src], dst)
        with pdf.open(dst) as doc:
            xref = doc[0].get_images()[0][0]
            assert doc.xref_get_key(xref, "DecodeParms/Predictor")[1] == "15"
            assert doc[0].get_pixmap().samples == scan.tobytes()
    original = dst.read_bytes()
    data = bytearray(src.read_bytes())
    data[data.index(b"IDAT") + 12] ^= 1
    src.write_bytes(data)
    with pytest.raises(ValueError, match="PNG"):
        merge_images([src], dst)
    assert dst.read_bytes() == original

@pytest.mark.parametrize("archive", [True, False])
def test_append_scan_keeps_native_size_and_lossless_pixels(tmp_path, archive):
    folder = tmp_path / "pages"
    folder.mkdir()
    strip, photo = folder / "2.png", folder / "10.jpg"
    Image.new("RGB", (180, 9001), (41, 52, 63)).save(strip)
    jpeg(photo)
    source = folder
    if archive:
        source = tmp_path / "chapter.cbz"
        with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as z:
            for file in (photo, strip):
                z.write(file, arcname="pages/" + file.name)
    with Book(source, max_side=200) as book, pdf.open() as doc:
        page = append_scan(doc, book, 1)
        assert page.rect == pdf.Rect(0, 0, 180, 9001)
        xref = page.get_images()[0][0]
        assert doc.xref_get_key(xref, "Filter")[1] == "/FlateDecode"
        assert len(doc.xref_stream_raw(xref)) < 10000
        assert doc.xref_stream(xref) == bytes((41, 52, 63)) * (180 * 9001)
        page = append_scan(doc, book, 2)
        xref = page.get_images()[0][0]
        assert doc.xref_stream_raw(xref) == photo.read_bytes()

def test_failed_merge_keeps_existing_target_and_cleans_staging(tmp_path, monkeypatch):
    source, broken, target = tmp_path / "a.png", tmp_path / "b.jpg", tmp_path / "result.pdf"
    Image.new("RGB", (32, 40)).save(source)
    broken.write_bytes(b"not a JPEG")
    target.write_bytes(b"keep me")
    before = set(tmp_path.iterdir())
    monkeypatch.setattr(assemble, "_BATCH_BYTES", 1)
    with pytest.raises(ValueError, match="b.jpg"):
        merge_images([source, broken], target)
    assert target.read_bytes() == b"keep me"
    assert set(tmp_path.iterdir()) == before

def test_rejects_missing_wrong_overwrite_and_oversize(tmp_path, monkeypatch):
    source, target = tmp_path / "source.jpg", tmp_path / "out.pdf"
    jpeg(source)
    original = source.read_bytes()
    for inputs, output in (([], target), ([source], source), ([tmp_path], target),
                           ([tmp_path / "missing.png"], target), ([source], tmp_path / "bad.txt")):
        with pytest.raises(ValueError):
            merge_images(inputs, output)
    assert not target.exists()
    target.hardlink_to(source)
    with pytest.raises(ValueError, match="заменить"):
        merge_images([source], target)
    assert source.read_bytes() == target.read_bytes() == original
    target.unlink()
    monkeypatch.setattr(formats, "_MAX_PAGES", 1)
    with pytest.raises(ValueError, match="страниц"):
        merge_images([source, source], target)
    monkeypatch.setattr(formats, "_MAX_PIXELS", 64)
    with pytest.raises(ValueError, match="размер"):
        merge_images([source], target)
    monkeypatch.setattr(formats, "_MAX_FILE_BYTES", 20)
    with pytest.raises(ValueError, match="Слишком большой"):
        merge_images([source], target)
    assert not target.exists()
