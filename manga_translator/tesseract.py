from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from importlib.util import find_spec
import io
import os
from pathlib import Path
import re
import shutil
import subprocess

import numpy as np
from PIL import Image, ImageOps, ImageStat

from .detect import MissingLanguage, _join_text, _vertical
from . import ocr_packs

_PROJECT_DATA = Path(__file__).resolve().parents[1] / "models" / "tessdata"
_BATCH = 24
_EAST = {"jpn", "chi_sim", "chi_tra"}
_KANA = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
_HAN = re.compile(r"[\u3400-\u9fff]")

@dataclass(frozen=True)
class _Bundled:
    path: Path
    languages: list[str]


def _command() -> list[str] | _Bundled:
    explicit = os.environ.get("TESSERACT_CMD")
    prefix = os.environ.get("TESSDATA_PREFIX")
    if not explicit and not prefix and find_spec("tesserocr") is not None:
        available = ocr_packs.available(_PROJECT_DATA)
        if available:
            return _Bundled(_PROJECT_DATA, available)
    exe = shutil.which(explicit or "tesseract")
    if explicit and not exe:
        raise RuntimeError("Исполняемый файл TESSERACT_CMD не найден.")
    if not exe and os.name == "nt":
        for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if base := os.environ.get(var):
                program = Path(base, "Tesseract-OCR", "tesseract.exe")
                if program.is_file():
                    exe = str(program)
                    break
    if not exe:
        return []
    cmd = [exe]
    if not prefix and any(_PROJECT_DATA.glob("*.traineddata")):
        cmd.extend(["--tessdata-dir", str(_PROJECT_DATA)])
    return cmd

def _run(args: list[str], data: bytes = b"") -> str:
    try:
        result = subprocess.run(
            args, input=data, capture_output=True, timeout=60,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Tesseract не ответил за 60 секунд.") from exc
    except OSError as exc:
        raise RuntimeError(f"Не удалось запустить Tesseract: {exc}") from exc
    error = result.stderr.decode("utf-8", "replace").strip()

    if result.returncode or "Failed loading language" in error:
        raise RuntimeError(f"Ошибка Tesseract ({result.returncode}): {error[:400]}")
    return result.stdout.decode("utf-8", "replace")

def _packs(cmd: list[str] | _Bundled) -> list[str]:
    if isinstance(cmd, _Bundled):
        return sorted(cmd.languages)
    if not cmd:
        return []
    output = _run([*cmd, "--list-langs"])
    packs = {s for s in output.splitlines()
             if s not in ("osd", "equ") and re.fullmatch(r"[\w-]+(?:/[\w-]+)?", s)}
    if "--tessdata-dir" in cmd and not os.environ.get("TESSERACT_CMD"):
        packs = packs.difference(ocr_packs.PACKS) | set(ocr_packs.available(_PROJECT_DATA))
    return sorted(packs)


def _recognize_tiles(cmd, tiles, languages, psm):
    if isinstance(cmd, _Bundled):
        try:
            from tesserocr import PyTessBaseAPI

            # The Python wheels contain the Tesseract library. No executable,
            # global TESSDATA_PREFIX or temporary image files are needed.
            with PyTessBaseAPI(path=str(cmd.path), lang="+".join(languages), psm=int(psm)) as api:
                if not set(languages).issubset(api.GetLoadedLanguages()):
                    raise RuntimeError("Не все языки OCR загружены.")
                rows = []
                for i, tile in enumerate(tiles):
                    api.SetImage(tile)
                    api.SetSourceResolution(300)
                    rows.append(api.GetTSVText(i))
                return "\n".join(rows)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            raise RuntimeError("Не удалось запустить встроенный Tesseract.") from exc

    args = [*cmd, "stdin", "stdout", "-l", "+".join(languages),
            "--psm", psm, "--dpi", "300", "-c", "tessedit_create_tsv=1"]
    buf = io.BytesIO()
    tiles[0].save(buf, "TIFF", save_all=True, append_images=tiles[1:])
    return _run(args, buf.getvalue())

def available_languages() -> list[str]:

    return _packs(_command())

def _lettering(tile: Image.Image) -> Image.Image | None:

    import cv2

    pixels = np.asarray(tile, dtype=np.float32)
    lo, hi = np.percentile(pixels, [3, 97])
    if hi - lo < 150:
        return None
    tone = (pixels - float(lo)) / float(hi - lo)

    def contrast(values):

        ink = values <= .08
        ring = cv2.dilate(ink.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & ~ink
        surround = (values[ring] > .77).mean() if ring.any() else 0
        edge = np.r_[ink[0], ink[-1], ink[:, 0], ink[:, -1]].mean()
        return surround - .7 * max(0, ink.mean() - .33) - .35 * edge

    if contrast(1 - tone) > contrast(tone):
        tone = 1 - tone
    clean = np.clip((tone - .08) * float(hi - lo) * 8.5 + 127.5, 0, 255)

    shear = .22
    upright = cv2.warpAffine(clean, np.array([[1, shear, 0], [0, 1, 0]], dtype=np.float32),
                             (tile.width + int(shear * tile.height), tile.height), borderValue=255)
    if ((255 - upright).sum(axis=0) ** 2).sum() > 1.03 * ((255 - clean).sum(axis=0) ** 2).sum():
        clean = upright
    return Image.fromarray(clean.astype(np.uint8))

def _latin_hint(text):

    return text.isascii() or all(c.isascii() or c in "…—–‘’“”«»" for c in text)

def _straighten(tile, quad, x, y):

    import cv2

    corners = np.asarray(quad, np.float32) - np.array([x, y], np.float32)
    w, h = (np.linalg.norm(corners[i] - corners[0]) for i in (1, 3))
    scale = min(1, 2304 / w, 240 / h)
    width, height = max(1, round(w * scale)), max(1, round(h * scale))
    rect = np.array([[0, 0], [width, 0], [width, height], [0, height]], np.float32)
    transform = cv2.getPerspectiveTransform(corners, rect)
    return Image.fromarray(cv2.warpPerspective(np.asarray(tile), transform, (width, height),
                                               borderMode=cv2.BORDER_REPLICATE))

def _crop(image, box, *, english=False, quad=None, east=False, cyrillic=False):
    x, y, r, b = box
    if not (0 <= x < r <= image.width and 0 <= y < b <= image.height):
        raise ValueError(f"Область OCR за пределами страницы: {box}")
    if cyrillic and r - x >= b - y:
        # Detection often misses the isolated marks above Й, Ё and Ї.
        box = (x, max(0, y - min(12, max(2, round(.13 * (b - y))))), r, b)
    elif east:

        pad = min(4, max(1, round(.05 * min(r - x, b - y))))
        box = (max(0, x - pad), max(0, y - pad), min(image.width, r + pad), min(image.height, b + pad))
    tile = image.crop(box).convert("L")
    if quad is not None:
        tile = _straighten(tile, quad, x, y)
    elif english:

        tile.thumbnail((2304, 240), Image.Resampling.LANCZOS)
    cleaned = _lettering(tile) if english else None
    if cleaned is not None:
        tile = cleaned

    scale = min(3, 2304 / max(tile.size), (80 if cleaned is not None else 60) / min(tile.size))
    tile = tile.resize(tuple(max(1, round(p * scale)) for p in tile.size),
                       Image.Resampling.LANCZOS)
    if cleaned is None and ImageStat.Stat(tile).median[0] < 110:
        tile = ImageOps.invert(tile)
    return ImageOps.expand(tile if cleaned is not None else ImageOps.autocontrast(tile),
                           border=12, fill=255)

def _ellipsis(tile):

    import cv2

    marks = cv2.connectedComponentsWithStats((np.asarray(tile) < 128).astype(np.uint8))[2][1:]
    marks = sorted((x, y, w, h, area) for x, y, w, h, area in marks if area >= 6)
    if len(marks) != 3 or any(area < .6 * w * h for _, _, w, h, area in marks):
        return False
    x, y, width, height, _ = zip(*marks)
    gaps = [x[1] - x[0], x[2] - x[1]]
    return (max(height) < .45 * tile.height and max(*width, *height) <= 1.8 * min(*width, *height)
            and max(y) - min(y) <= .45 * max(height)
            and min(gaps) > max(width) and max(gaps) <= 1.6 * min(gaps))

def _conflicting_repeats(first, second):

    def pattern(value):
        chars = re.sub("[^A-Z0-9]", "", value.upper()).translate(str.maketrans("0158", "OISB"))
        if len(chars) >= 4 and max(Counter(chars).values()) >= .6 * len(chars):
            return set(chars)
        return set()

    a, b = pattern(first), pattern(second)
    return bool(a and b and a.isdisjoint(b))

def _english_reading(line, tile, text, score, capitals, refine):
    hint, confidence = line["text"], line.get("confidence", 0)
    if len(text) <= 4 and _ellipsis(tile):
        return "...", .9
    if max(confidence, score) < .30 and _conflicting_repeats(hint, text):
        return "", 0

    letters = re.findall("[A-Za-z]", hint)
    if (confidence >= .55 and 2 <= len(letters) <= 10 and " " not in hint and _latin_hint(hint)
            and 2 * len(re.findall("[A-Za-z]", text)) < len(letters)):
        return hint, confidence
    if refine and (score < .70 or (score + .08 < confidence
                                  and text.replace(" ", "").upper() != hint.replace(" ", "").upper())):
        return hint, confidence
    if confidence >= .60 and hint.isascii() and any(c.isalpha() for c in hint):

        rest = re.sub(r"^[|1\[]\s*", "", text)
        if (len(rest) > 1 and (rest != text or hint.startswith("I "))
                and ("I" + rest).replace(" ", "").upper() == hint.replace(" ", "").upper()):
            text = "I " + rest
        if not text or score < .55:
            return hint, confidence
        if " " in hint and " " not in text and hint.replace(" ", "").upper() == text.upper():
            text = hint
    if capitals and len(text) <= 5 and text.lower() == hint.lower():
        text = text.upper()
    return text, score

def _parse(tsv: str, count: int):

    words = [[] for _ in range(count)]
    pages = set()
    for row in tsv.splitlines():
        fields = row.split("\t", 11)
        if fields[0] not in ("1", "5"):
            continue
        try:
            i = int(fields[1]) - 1
            if not 0 <= i < count:
                raise ValueError
            if fields[0] == "1":
                pages.add(i)
            elif text := fields[11].strip():
                words[i].append((text, float(fields[10]) / 100))
        except (ValueError, IndexError) as exc:
            raise RuntimeError("Некорректный ответ Tesseract (TSV).") from exc
    if len(pages) != count:
        raise RuntimeError("Tesseract вернул неполный набор строк.")
    for items in words:
        text = _join_text(word for word, _ in items)
        weight = sum(len(word) for word, _ in items)
        score = sum(len(word) * value for word, value in items) / max(1, weight)
        yield text, round(max(0.0, min(1.0, score)), 4)

def recognize_lines(image: Image.Image, lines: list[dict], language: str, *,
                    refine: bool = False) -> list[dict]:

    cmd = _command()
    if not cmd:
        raise RuntimeError("Tesseract не найден. Задайте путь в TESSERACT_CMD.")
    packs = _packs(cmd)
    names = [s.strip() for s in language.split("+")]
    if not all(names) or any(s not in packs for s in names):
        raise MissingLanguage(f"Нет языка OCR «{language}». Доступны: {', '.join(packs) or 'нет'}.")

    output = [dict(line) for line in lines]
    east = set(names) <= _EAST
    cyrillic = bool({"rus", "ukr"}.intersection(names))
    letters = "".join(c for line in lines for c in line["text"] if c.isalpha())
    capitals = len(letters) >= 8 and sum(c.isupper() for c in letters) >= .75 * len(letters)
    orientations = {False: [], True: []}
    for line in output:
        quad = line.get("quad") if names == ["eng"] and _latin_hint(line["text"]) else None
        vertical = quad is None and _vertical(line["box"], line["text"])
        orientations[vertical].append((line, quad))
    for vertical, selected in orientations.items():
        chosen = [f"{s}_vert" if vertical and f"{s}_vert" in packs else s for s in names]
        if vertical and east and chosen == names:

            selected = [(line, q) for line, q in selected if not line["text"].strip()]
        psm = "5" if vertical else "7"
        for start in range(0, len(selected), _BATCH):
            batch = selected[start:start + _BATCH]
            english = names == ["eng"] and not vertical
            tiles = [_crop(image, line["box"], english=english, quad=quad, east=east,
                           cyrillic=cyrillic)
                     for line, quad in batch]
            tsv = _recognize_tiles(cmd, tiles, chosen, psm)
            for (line, _), tile, (text, score) in zip(batch, tiles, _parse(tsv, len(batch))):
                if english:
                    text, score = _english_reading(line, tile, text, score, capitals, refine)
                elif east:
                    hint = line["text"]
                    if hint in ("?", "!", "？", "！") or (
                            (_HAN.search(hint) or _KANA.search(hint))
                            and (not text or score + .08 < line.get("confidence", 0))):
                        continue
                line.update(text=text, confidence=score)
    return output

def refine_cjk(image: Image.Image, lines: list[dict]) -> list[dict]:

    candidates = []
    for line in lines:
        hint = line["text"]
        x, y, r, b = line["box"]
        span = max(r - x, b - y) / min(r - x, b - y)
        if _KANA.search(hint) or (_HAN.search(hint) and (
                line["confidence"] < .55 or span > 1.45 * len(hint))):
            candidates.append(line)
    if not candidates:
        return lines
    try:
        installed = available_languages()
        languages = [s for s in ("jpn", "chi_sim", "chi_tra") if s in installed]
        if not languages:
            return lines
        readings = recognize_lines(image, candidates, "+".join(languages))
    except (ValueError, RuntimeError):
        return lines
    by_id = {}
    for prior, line in zip(candidates, readings):

        kana = _KANA.search(line["text"])
        threshold = .70 if kana else .82
        if ((kana or _HAN.search(line["text"])) and line["confidence"] >= threshold
                and line["confidence"] >= prior["confidence"]):
            by_id[line["id"]] = line
    return [by_id.get(line["id"], line) for line in lines]

def refine_capitals(image: Image.Image, lines: list[dict]) -> list[dict]:

    selected = [line for line in lines if _latin_hint(line["text"])
                and ("quad" in line or not _vertical(line["box"], line["text"]))]
    letters = "".join(c for line in selected for c in line["text"] if c.isalpha())
    if len(letters) < 3 or sum(c.isupper() for c in letters) < .65 * len(letters):

        selected = [line for line in selected if "quad" in line and re.search("[a-zA-Z]", line["text"])]
        if not selected:
            return lines
    try:
        readings = recognize_lines(image, selected, "eng", refine=True)
    except (ValueError, RuntimeError):

        return lines
    by_id = {line["id"]: line for line in readings}
    return [by_id.get(line["id"], line) for line in lines]
