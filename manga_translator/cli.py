from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from urllib.request import url2pathname

from .backend import LocalChat, ROOT
from .translate import Translator, atomic_write, plain_text
from .source import read_source

LANGUAGES = {
    "Русский": "ru", "Английский": "en", "Японский": "ja", "Корейский": "ko",
    "Китайский (упрощённый)": "zh-Hans", "Китайский (традиционный)": "zh-Hant",
    "Украинский": "uk", "Испанский": "es", "Французский": "fr", "Немецкий": "de",
    "Итальянский": "it", "Португальский": "pt", "Арабский": "ar", "Турецкий": "tr",
    "Польский": "pl", "Вьетнамский": "vi", "Индонезийский": "id", "Тайский": "th",
    "Хинди": "hi", "Иврит": "he",
}
PACKS = {"en": "eng", "ru": "rus", "ja": "jpn", "ko": "kor", "zh": "chi_sim",
         "zh-hant": "chi_tra", "zh-tw": "chi_tra", "uk": "ukr", "es": "spa",
         "fr": "fra", "de": "deu", "it": "ita", "pt": "por", "ar": "ara",
         "tr": "tur", "pl": "pol", "vi": "vie", "id": "ind", "th": "tha",
         "hi": "hin", "he": "heb"}
OUTPUT = ROOT / "output/translations"

def source_path(value: str) -> Path:
    raw = value.strip().strip('"')
    if not raw:
        raise ValueError("Укажите файл или папку.")
    if raw.lower().startswith("file:"):
        parts = urlsplit(raw)
        if parts.netloc and parts.netloc != "localhost":
            raise ValueError("Укажите локальный путь к файлу.")
        raw = url2pathname(parts.path)
    return Path(raw).expanduser().resolve()

def ocr_code(source: str, requested: str) -> str:

    if requested.casefold() == "rapid":
        return ""
    if requested and requested != "auto":
        return requested
    code = LANGUAGES.get(source, source).lower().replace("_", "-")
    if code.startswith("zh-"):
        parts = code.split("-")
        if "hant" in parts or ("hans" not in parts and {"tw", "hk", "mo"}.intersection(parts)):
            return "chi_tra"
    return PACKS.get(code, PACKS.get(code.partition("-")[0], ""))

def save_result(pages, output: Path):
    if output.suffix.lower() == ".pdf":
        from .lettering import export_text_pdf
        export_text_pdf(pages, output)
    elif output.suffix.lower() == ".txt":
        atomic_write(output, plain_text(pages))
    else:
        raise ValueError("Формат результата должен быть .txt или .pdf")

def parser():
    p = argparse.ArgumentParser(description="Локальный перевод текста манги. Обрабатывается только текст.")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("input", nargs="?", help="Путь или file:/// к TXT, MD, PDF, CBZ, ZIP, OCR JSON, изображению или папке")
    src.add_argument("--text", help="Одна или несколько реплик")
    p.add_argument("--from", "--source", dest="source", default="auto", help="Язык оригинала, по умолчанию auto")
    p.add_argument("--to", "--target", dest="target", default="ru", help="Язык перевода, название или код")
    p.add_argument("-o", "--output", type=Path, help="Сохранить перевод в TXT или текстовый PDF")
    p.add_argument("--pages", default="", help="Например 1-4,7")
    p.add_argument("--glossary", type=Path, help="Файл UTF-8 с именами и терминами")
    p.add_argument("--direction", choices=("rtl", "ltr"), default="rtl", help="Порядок чтения облачков при OCR")
    p.add_argument("--ocr-language", default="auto", help="Для сканов укажите jpn, rus+eng, rapid либо off для чтения только текстового слоя")
    p.add_argument("--fast", action="store_true", help="Один проход без вычитки")
    p.add_argument("--no-cache", action="store_true", help="Не читать и не сохранять кэш переводов")
    p.add_argument("--no-start", action="store_true", help="Использовать только уже запущенный локальный сервер")
    return p

def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        path = source_path(args.input) if args.input else None
        output = args.output
        if path and not output:
            label = re.sub(r"[^\w-]+", "_", args.target)[:48]
            output = OUTPUT / f"{path.stem}.{label}.txt"
        if output:
            output = output.resolve()
            if output.suffix.lower() not in (".pdf", ".txt"):
                raise ValueError("Формат результата должен быть .txt или .pdf")
            if output == path or (args.glossary and output == args.glossary.resolve()):
                raise ValueError("Нельзя перезаписывать исходный файл или словарь.")
        translator = Translator(
            LocalChat(autostart=not args.no_start), source=args.source, target=args.target,
            glossary=args.glossary.read_text("utf-8-sig") if args.glossary else "",
            polish=not args.fast, cache=None if args.no_cache else OUTPUT / ".cache",
        )
        if path:
            pages = read_source(path, pages=args.pages, direction=args.direction,
                                ocr_language=ocr_code(args.source, args.ocr_language),
                                notice=lambda msg: print(msg, file=sys.stderr),
                                progress=lambda n, i, t: print(f"Чтение {i}/{t} · стр. {n}", file=sys.stderr))
        else:
            pages = [(1, args.text)]
        if not any(s.strip() for _, s in pages):
            raise ValueError("Нет текста для перевода. Для скана укажите язык оригинала или --ocr-language.")
        result = translator.translate(pages, progress=(
            (lambda n, i, t: print(f"Перевод {i}/{t} · стр. {n}", file=sys.stderr)) if path else None))
        if output:
            save_result(result, output)
            print(output)
        else:
            print(plain_text(result))
        for message in translator.warnings:
            print(message, file=sys.stderr)
        return 0
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        print(f"Ошибка перевода. {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
