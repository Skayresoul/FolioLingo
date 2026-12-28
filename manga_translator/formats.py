from __future__ import annotations

import io
import math
import re
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath

import pymupdf as pdf
from PIL import Image, ImageOps

IMAGE_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".jpe", ".jfif", ".webp", ".bmp", ".tif", ".tiff"
})
_DECODERS = ("PNG", "JPEG", "WEBP", "BMP", "TIFF")
_ARCHIVES = (".zip", ".cbz")
_MAX_PAGES = 10_000
_MAX_FILE_BYTES = 128 * 1024 * 1024
_MAX_PIXELS = 64_000_000

def natural_key(name: str) -> tuple:
    normalized = unicodedata.normalize("NFC", name).casefold()

    parts = re.split(r"([0-9]+)", normalized)
    parts[1::2] = [(len(n.lstrip("0")), n.lstrip("0")) for n in parts[1::2]]
    return tuple(parts), name

def _image_name(name: str) -> bool:
    path = PurePosixPath(name.replace("\\", "/"))
    return (path.suffix.lower() in IMAGE_EXTENSIONS and not path.is_absolute()
            and not any(p.startswith(".") or p == "__MACOSX" or ":" in p
                        for p in path.parts))

def _size_check(width: int, height: int) -> None:
    if min(width, height) <= 0 or width * height > _MAX_PIXELS:
        raise ValueError(f"Недопустимый размер изображения {width}×{height}")

def _read_image(source, max_side: int | None) -> Image.Image:
    if isinstance(source, Path) and source.stat().st_size > _MAX_FILE_BYTES:
        raise ValueError(f"Слишком большой файл изображения {source.name}")
    with Image.open(source, formats=_DECODERS) as frame:
        _size_check(*frame.size)
        if max_side is not None:
            frame.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        image = ImageOps.exif_transpose(frame)
        if "A" in image.getbands() or "transparency" in image.info:
            rgba = image.convert("RGBA")
            image = Image.new("RGB", rgba.size, "white")
            image.paste(rgba, mask=rgba.getchannel("A"))
        elif image.mode != "RGB":
            image = image.convert("RGB")
        image.info.clear()
        return image

def _rasterize(page: pdf.Page, max_side: int) -> Image.Image:
    visible = page.rect * page.derotation_matrix
    limit = max_side / max(visible.width, visible.height)
    scale = min(3.0, limit)
    for item in page.get_image_info():
        w, h = item["width"], item["height"]
        _size_check(w, h)
        covered = (pdf.Rect(item["bbox"]) & visible).get_area()
        if covered >= 0.9 * visible.get_area():

            a, b, c, d, _, _ = item["transform"]
            u, v = math.hypot(a, b), math.hypot(c, d)
            if min(u, v) > 0:
                scale = min(limit, max(w / u, h / v))
                break
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csRGB, alpha=False)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if max(image.size) > max_side:
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return image

class Book:

    def __init__(self, path: Path | str, max_side: int = 2400):
        if type(max_side) is not int or not 1 <= max_side <= 8000:
            raise ValueError("max_side должен быть целым числом от 1 до 8000")
        self.path = path = Path(path)
        self.max_side = max_side
        self._pdf = None
        self._zip = None
        self._closed = False
        try:
            if path.is_dir():
                self._items = sorted(
                    (p for p in path.iterdir() if _image_name(p.name)
                     and not p.is_symlink() and p.is_file()),
                    key=lambda p: natural_key(p.name),
                )
            elif not path.is_file():
                raise FileNotFoundError(f"Нет файла или папки {path}")
            elif path.suffix.lower() == ".pdf":
                self._pdf = pdf.open(path)
                if not self._pdf.is_pdf or self._pdf.needs_pass:
                    raise ValueError("Нужен PDF без пароля")
                self._items = range(len(self._pdf))
            elif path.suffix.lower() in _ARCHIVES:
                self._zip = zipfile.ZipFile(path)
                self._items = sorted(
                    (z for z in self._zip.infolist()
                     if not z.is_dir() and _image_name(z.filename)),
                    key=lambda z: natural_key(z.filename.replace("\\", "/")),
                )
            elif path.suffix.lower() in IMAGE_EXTENSIONS:
                self._items = [path]
            else:
                raise ValueError(f"Неизвестный формат файла {path.name}")
            if not self._items:
                raise ValueError(f"В {path.name} нет страниц")
            if len(self) > _MAX_PAGES:
                raise ValueError(f"Слишком много страниц, максимум {_MAX_PAGES}")
        except (zipfile.BadZipFile, pdf.FileDataError) as exc:
            self.close()
            raise ValueError(f"Не удалось открыть {path.name}. {exc}") from exc
        except BaseException:
            self.close()
            raise

    def __len__(self) -> int:
        return len(self._items)

    def __enter__(self) -> Book:
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            if self._pdf is not None:
                self._pdf.close()
            if self._zip is not None:
                self._zip.close()

    def _item(self, number: int):
        if self._closed:
            raise ValueError("Книга уже закрыта")
        if type(number) is not int or not 1 <= number <= len(self):
            raise IndexError(f"Номер страницы должен быть от 1 до {len(self)}")
        return self._items[number - 1]

    @property
    def pdf(self) -> pdf.Document | None:

        if self._closed:
            raise ValueError("Книга уже закрыта")
        return self._pdf

    def text(self, number: int) -> str:

        item = self._item(number)
        if self._pdf is None:
            return ""
        return self._pdf[item].get_text("text").rstrip("\n")

    def page(self, number: int) -> Image.Image:
        return self._page(number, self.max_side)

    def full_image(self, number: int) -> Image.Image:

        return self._page(number, None)

    def _page(self, number: int, max_side: int | None) -> Image.Image:
        item = self._item(number)
        try:
            if self._pdf is not None:
                if max_side is None:
                    raise ValueError("Для PDF используйте исходную страницу документа")
                return _rasterize(self._pdf[item], max_side)
            if self._zip is not None:
                if item.flag_bits & 1 or item.file_size > _MAX_FILE_BYTES:
                    raise ValueError("Файл в архиве зашифрован или слишком велик")

                with self._zip.open(item) as member:
                    data = member.read(_MAX_FILE_BYTES + 1)
                if len(data) > _MAX_FILE_BYTES:
                    raise ValueError("Превышен лимит размера файла в архиве")
                return _read_image(io.BytesIO(data), max_side)
            return _read_image(item, max_side)
        except (OSError, ValueError, RuntimeError, Image.DecompressionBombError,
                zipfile.BadZipFile, pdf.FileDataError) as exc:
            raise ValueError(f"{self.path.name}, страница {number}. {exc}") from exc
