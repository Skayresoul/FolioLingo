from __future__ import annotations

import io
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf as pdf
from PIL import Image

from . import formats
from .formats import Book

_BATCH_BYTES = 96 * 1024 * 1024
_JPEG_ROTATION = {1: 0, 3: 180, 6: 270, 8: 90}

def _png_payload(data: bytes, width: int, height: int):
    if len(data) < width * height * 0.02:
        return None
    chunks = []
    pos = 8
    source = memoryview(data)
    while pos + 12 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], "big")
        end = pos + 8 + length
        if end + 4 > len(data):
            return None
        kind = data[pos + 4:pos + 8]
        if kind in (b"eXIf", b"tRNS", b"acTL"):
            return None
        if kind == b"IDAT":
            if zlib.crc32(source[pos + 4:end]) != int.from_bytes(data[end:end + 4], "big"):
                raise ValueError("Ошибка контрольной суммы PNG")
            chunks.append(source[pos + 8:end])
        elif kind == b"IEND":
            break
        pos = end + 4
    else:
        return None
    decoder = zlib.decompressobj()
    stride = width * 3 + 1
    expected = stride * height
    total = 0
    try:
        for block in chunks:
            while block:
                decoded = decoder.decompress(block, 1024 * 1024)
                if any(b > 4 for b in decoded[-total % stride::stride]):
                    raise ValueError("Некорректный фильтр PNG")
                total += len(decoded)
                if total > expected or decoder.unused_data:
                    raise ValueError("Лишние данные PNG")
                block = decoder.unconsumed_tail
    except zlib.error as exc:
        raise ValueError("Повреждённые данные PNG") from exc
    if not decoder.eof or total != expected:
        raise ValueError("Неполный файл PNG")
    return b"".join(chunks)

def _compressed_scan(book: Book, number: int):
    item = book._item(number)
    archived = isinstance(item, zipfile.ZipInfo)
    name = item.filename if archived else item.name
    if Path(name).suffix.lower() not in (".jpg", ".jpeg", ".jpe", ".jfif", ".png"):
        return None
    limit = formats._MAX_FILE_BYTES
    if archived and item.flag_bits & 1:
        raise ValueError("Файл в архиве зашифрован")
    if (item.file_size if archived else item.stat().st_size) > limit:
        raise ValueError("Слишком большой файл изображения")
    with (book._zip.open(item) if archived else item.open("rb")) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Слишком большой файл изображения")
    with Image.open(io.BytesIO(data), formats=formats._DECODERS) as image:
        formats._size_check(*image.size)
        if image.format == "PNG" and image.mode == "RGB" and data[24:29] == bytes((8, 2, 0, 0, 0)):
            if "transparency" in image.info or getattr(image, "is_animated", False):
                return None
            payload = _png_payload(data, *image.size)
            if payload:
                return image.size, payload, None
            return None
        if image.format != "JPEG" or image.mode not in ("RGB", "L"):
            return None
        orientation = image.getexif().get(274, 1)
        if orientation not in _JPEG_ROTATION:
            return None
        rotate = _JPEG_ROTATION[orientation]
        size = image.size[::-1] if rotate in (90, 270) else image.size

        image.draft(image.mode, (1, 1))
        image.load()
        return size, data, rotate

def _deflate_rgb(image: Image.Image) -> bytes:

    compressor = zlib.compressobj()
    out = io.BytesIO()
    rows = max(1, (1024 * 1024) // (3 * image.width))
    for y in range(0, image.height, rows):
        with image.crop((0, y, image.width, min(image.height, y + rows))) as strip:
            out.write(compressor.compress(strip.tobytes()))
    out.write(compressor.flush())
    return out.getvalue()

def append_scan(doc: pdf.Document, book: Book, number: int) -> pdf.Page:

    if book.pdf is not None:
        raise ValueError("Для сборки нужны изображения, а не страницы PDF.")
    try:
        scan = _compressed_scan(book, number)
    except (OSError, ValueError, RuntimeError, Image.DecompressionBombError,
            zipfile.BadZipFile) as exc:
        raise ValueError(f"{book.path.name}, страница {number}. {exc}") from exc
    if scan is not None:
        (width, height), data, rotate = scan
        if rotate is not None:
            page = doc.new_page(width=width, height=height)
            page.insert_image(page.rect, stream=data, rotate=rotate)
            return page
    else:
        with book.full_image(number) as image:
            width, height = image.size
            data = _deflate_rgb(image)

    xref = doc.get_new_xref()
    doc.update_object(xref, f"<</Type/XObject/Subtype/Image/Width {width}/Height {height}"
                            "/ColorSpace/DeviceRGB/BitsPerComponent 8>>")
    doc.update_stream(xref, data, compress=False)
    doc.xref_set_key(xref, "Filter", "/FlateDecode")
    if scan is not None:
        doc.xref_set_key(xref, "DecodeParms",
                         f"<</Predictor 15/Columns {width}/Colors 3/BitsPerComponent 8>>")
    page = doc.new_page(width=width, height=height)
    page.insert_image(page.rect, xref=xref)
    return page

def _write(paths: list[Path], staged: Path, progress) -> None:
    written = 0
    while written < len(paths):

        first = written == 0
        budget = _BATCH_BYTES
        with (pdf.open() if first else pdf.open(staged)) as doc:
            while written < len(paths) and budget > 0:
                if progress:
                    progress(written + 1, len(paths))
                with Book(paths[written]) as book:
                    page = append_scan(doc, book, 1)
                xref = page.get_images()[0][0]
                budget -= int(doc.xref_get_key(xref, "Length")[1])
                written += 1
            if first:
                doc.save(staged, deflate=True)
            else:
                doc.saveIncr()

def merge_images(
    paths: list[Path], output: Path, progress: Callable[[int, int], None] | None = None,
) -> None:

    if not paths:
        raise ValueError("Выберите изображения для сборки PDF.")
    if len(paths) > formats._MAX_PAGES:
        raise ValueError(f"Слишком много страниц, максимум {formats._MAX_PAGES}")
    target = Path(output).resolve()
    inputs = [Path(path).resolve() for path in paths]
    for source in inputs:
        if source == target or (target.exists() and source.exists() and source.samefile(target)):
            raise ValueError("Нельзя заменить исходное изображение.")
        if not source.is_file() or source.suffix.lower() not in formats.IMAGE_EXTENSIONS:
            raise ValueError(f"Нужен файл изображения. Проверьте путь {source}.")
    if target.suffix.lower() != ".pdf" or target.is_dir():
        raise ValueError("Выберите имя выходного файла с расширением .pdf.")

    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as temp:
        staged = Path(temp) / "images.pdf"
        _write(inputs, staged, progress)
        with pdf.open(staged) as result:
            if result.is_repaired or len(result) != len(inputs):
                raise ValueError("Не удалось проверить собранный PDF.")
        staged.replace(target)
