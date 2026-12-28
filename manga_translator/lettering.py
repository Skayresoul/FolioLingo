from __future__ import annotations

from html import escape
from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unicodedata

import pymupdf as fitz

_PAPER = fitz.paper_rect("a5")
_BODY = fitz.Rect(38, 52, _PAPER.width - 38, _PAPER.height - 36)
_STYLE = """
body { margin: 0; font-family: sans-serif; font-size: 13pt; color: #18212c; }
div { margin: 0; line-height: 1.44; }
"""

def _word(match: re.Match) -> str:

    word = match.group()
    probe = fitz.Story(f"<div>{escape(word)}</div>", user_css=_STYLE)
    result, _ = probe.place((0, 0, _BODY.width, 100000),
                            flags=fitz.mupdf.FZ_PLACE_STORY_FLAG_NO_OVERFLOW)
    if result != 2:
        return word
    parts = []
    start = 0
    for i, char in enumerate(word):
        if i-start >= 14 and unicodedata.category(char)[0] not in ("M", "C") and word[i-1] != "\u200d":
            parts.append(word[start:i])
            start = i
    return "\u200b".join([*parts, word[start:]])

def _markup(text: str) -> str:
    result = []
    for line in text.splitlines():

        strong = next((unicodedata.bidirectional(c) for c in line
                       if unicodedata.bidirectional(c) in ("L", "R", "AL")), "L")
        direction = "rtl" if strong != "L" else "ltr"
        value = escape(re.sub(r"\S{20,}", _word, line)) if line.strip() else "<br>"
        result.append(f'<div dir="{direction}">{value}</div>')
    return "".join(result) or "<div><br></div>"

def export_text_pdf(pages: list[tuple[int, str]], output: Path | str) -> None:

    if not pages:
        raise ValueError("Для PDF нужна хотя бы одна страница")
    target = Path(output)
    page_numbers: list[int] = []
    bookmarks = []
    stream = BytesIO()
    with fitz.DocumentWriter(stream) as writer:
        for source, text in pages:
            if type(source) is not int or source < 1 or not isinstance(text, str):
                raise ValueError("Ожидаются номер страницы от 1 и текст перевода")
            bookmarks.append([1, str(source), len(page_numbers)+1])

            story = fitz.Story(_markup(text), user_css=_STYLE)
            while True:
                more, extent = story.place(_BODY, flags=fitz.mupdf.FZ_PLACE_STORY_FLAG_NO_OVERFLOW)
                if more == 2 or (more and extent[3] <= _BODY.y0):
                    raise ValueError(f"Не удалось перенести текст на странице {source}")
                story.draw(writer.begin_page(_PAPER))
                writer.end_page()
                page_numbers.append(source)
                if not more:
                    break

    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as temp:
        staged = Path(temp) / "translated.pdf"
        with fitz.open(stream=stream.getvalue(), filetype="pdf") as doc:
            for page, source in zip(doc, page_numbers):
                if any(glyph == 0 for run in page.get_texttrace()
                       for _, glyph, *_ in run["chars"]):
                    raise ValueError(f"Нет шрифта для одного из символов на странице {source}")
                page.insert_text((_BODY.x0, 31), str(source), fontname="hebo", fontsize=10,
                                 color=(0.08, 0.36, 0.36), overlay=False)
            doc.set_toc(bookmarks)
            doc.subset_fonts()
            doc.save(staged, garbage=4, deflate=True)
        staged.replace(target)
