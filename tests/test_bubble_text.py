import pymupdf as fitz
import pytest

from manga_translator.bubble_text import draw_text, repair_split_ending

def _contents(text):
    return "".join(text.split())

def _painted_bounds(page):

    bounds = fitz.Rect()
    for kind, box in page.get_bboxlog():
        assert kind == "fill-text"
        bounds |= fitz.Rect(box)
    return bounds + (1, 1, -1, -1)

@pytest.mark.parametrize("text", [
    "Смотри, за рекой уже светает!\nКакой красивый рассвет.",
    "今日は良い天気ですね。公園へ行きませんか。",
    "明天见！一起去图书馆吧。",
    "오늘은 날씨가 아주 좋아요.",
    "Сверхдлинноесловобезпробелов" * 5,
    "2 < 3 & 5 > 4",
])
def test_wrapped_text_is_searchable_centered_and_inside_box(text):
    rect = fitz.Rect(23, 38, 170, 151)
    with fitz.open() as doc:
        page = doc.new_page(width=211, height=187)
        size = draw_text(page, rect, text, max_size=24)
        assert 0 < size <= 24
        with fitz.open(stream=doc.tobytes(garbage=4, deflate=True), filetype="pdf") as saved:
            page = saved[0]
            assert _contents(page.get_text()) == _contents(text)
            bounds = _painted_bounds(page)
            assert rect.contains(bounds)
            center = (bounds.tl + bounds.br) / 2
            assert abs(center.x - (rect.x0 + rect.x1) / 2) < 0.4 * size
            assert abs(center.y - (rect.y0 + rect.y1) / 2) < 0.3 * size
            for run in page.get_texttrace():
                assert run["size"] == pytest.approx(size, abs=0.001)
                assert all(gid > 0 for _, gid, *_ in run["chars"])

@pytest.mark.parametrize("text", ["Солнце!", "صباح الخير!", "नमस्ते दुनिया!"])
def test_dark_box_changes_ink_only_even_on_rotated_page(text):
    with fitz.open() as doc:
        page = doc.new_page(width=400, height=200)
        page.set_rotation(90)
        rect = fitz.Rect(250, 30, 380, 100)
        size = draw_text(page, rect, text, max_size=18, dark=True)
        assert 0 < size <= 18.001
        assert rect.contains(_painted_bounds(page))
        assert not page.get_drawings()
        runs = page.get_texttrace()
        assert runs
        for run in runs:
            assert all(ch == 1 for ch in run["color"])
            assert all(gid > 0 for _, gid, *_ in run["chars"])

def test_font_objects_reused_across_pages_and_multiple_texts():
    with fitz.open() as doc:
        for _ in range(4):
            page = doc.new_page()
            for i, text in enumerate(("Лето", "Дождь", "雨が降っている。")):
                draw_text(page, fitz.Rect(30, 50 + 80*i, 170, 120 + 80*i), text, max_size=18)
        fonts = {xref for page in doc for xref, *_ in page.get_fonts()}
        assert len(fonts) == 2

@pytest.mark.parametrize("text", ["Эй, мам!", "Доброе утро!", "Good morning!"])
def test_tall_narrow_balloon_shrinks_without_breaking_words(text):
    with fitz.open() as doc:
        page = doc.new_page()
        rect = fitz.Rect(15, 30, 63, 210)
        size = draw_text(page, rect, text, max_size=28)
        assert size < 28
        assert page.get_text().splitlines() == text.split()
        assert rect.contains(_painted_bounds(page))

@pytest.mark.parametrize("split", ["- 7 ", "‐3 ", "\u00ad ", "- "])
def test_repaired_participle_is_searchable_as_one_word(split):
    text = repair_split_ending(f"Успокаива{split}ющие звуки леса.", "Calming forest sounds.")
    assert text == "Успокаивающие звуки леса."
    with fitz.open() as doc:
        page = doc.new_page()
        rect = fitz.Rect(35, 50, 155, 315)
        draw_text(page, rect, text, max_size=26, style="comic", outline=True)
        assert "Успокаивающие" in page.get_text()
        assert _contents(page.get_text()) == _contents(text)
        assert all(rect.contains(fitz.Rect(box) + (1, 1, -1, -1)) for _, box in page.get_bboxlog())

@pytest.mark.parametrize("text,source", [
    ("Успокаива- 7 ющие звуки.", "Track 7"),
    ("Успокаива- 7 ющие звуки.", "Track Ⅶ"),
    ("Чита- ющие", "Чита- ющие"),
    ("Успокаива- 7 ющие звуки.", ""),
    ("Успокаива- 17 ющие звуки.", "Forest sounds"),
    ("Платформа-7 через 3 минуты.", "Platform seven"),
    ("Смотри-ка, 7 щенков!", "Seven puppies!"),
    ("Глава-7 щедра на сюрпризы!", "Chapter seven holds surprises!"),
    ("Мы придём в 7:30, кто-нибудь ещё идёт?", "Are you coming?"),
])
def test_numbered_labels_and_unrelated_hyphens_remain_intact(text, source):
    assert repair_split_ending(text, source) == text

@pytest.mark.parametrize("profile", [True, False])
@pytest.mark.parametrize("text,phrase", [
    ("Рядом с нами кто-нибудь есть?", "кто-нибудь"),
    ("Пойдём со мной на прогулку в парк?", "на прогулку"),
    ("Уже 7 минут ищу тебя!", "7 минут"),
])
def test_a_small_size_change_keeps_a_phrase_together(profile, text, phrase):
    from manga_translator.bubble_text import _font

    maximum = 24
    width = (_font(False).text_length(phrase, fontsize=maximum) + .20 * maximum) * .96 / .99
    with fitz.open() as doc:
        page = doc.new_page()
        rect = fitz.Rect(45, 25, 45 + width, 295)
        size = draw_text(page, rect, text, max_size=maximum,
                         widths=[width] * 135 if profile else None)
        assert maximum * .94 <= size <= maximum
        rendered = page.get_text().replace("‐", "-")
        assert phrase in rendered
        assert " ".join(rendered.split()) == text
        assert rect.contains(_painted_bounds(page))

def test_preposition_does_not_take_a_whole_line_in_a_tall_balloon():
    from manga_translator.bubble_text import _font

    maximum = 24
    width = (_font(False).text_length("для ушей!", fontsize=maximum) + .20 * maximum) * .92 / .99
    with fitz.open() as doc:
        page = doc.new_page()
        rect = fitz.Rect(25, 25, 25 + width, 325)
        size = draw_text(page, rect, "Эти ноты звучат так приятно… Музыка для ушей!",
                         max_size=maximum, widths=[width] * 150)
        assert size >= maximum * .90
        assert "для ушей!" in page.get_text()
        assert rect.contains(_painted_bounds(page))


@pytest.mark.parametrize("outline", [False, True])
def test_italic_ink_at_end_of_line_fits_with_its_outline(outline):
    with fitz.open() as doc:
        page = doc.new_page()
        rect = fitz.Rect(35, 30, 105, 290)
        draw_text(page, rect, "Привет", max_size=35, style="bold", outline=outline)
        assert page.get_text().strip() == "Привет"
        for _, box in page.get_bboxlog():
            assert rect.contains(fitz.Rect(box) + (1, 1, -1, -1))
        page = doc.new_page()
        size = draw_text(page, fitz.Rect(35, 30, 405, 125), "Привет", max_size=35,
                         style="bold", outline=outline, widths=[370] * 47 if not outline else None)
        assert size == 35

def test_url_can_still_wrap_without_splitting_other_words():
    with fitz.open() as doc:
        page = doc.new_page()
        rect = fitz.Rect(15, 30, 63, 260)
        url = "https://example.org/" + "abcdefgh" * 5
        size = draw_text(page, rect, "Доброе утро! " + url, max_size=28)
        lines = page.get_text().splitlines()
        assert size > 7
        assert lines[:2] == ["Доброе", "утро!"]
        assert len(lines) > 3
        assert "".join(lines[2:]) == url
        assert rect.contains(_painted_bounds(page))

def test_stammer_stays_on_one_line_even_in_a_tall_balloon():
    with fitz.open() as doc:
        page = doc.new_page()
        rect = fitz.Rect(40, 35, 106, 260)
        size = draw_text(page, rect, "М-м~?", max_size=32, style="comic")
        assert size < 32
        assert page.get_text().strip().replace("‐", "-") == "М-м~?"
        assert rect.contains(_painted_bounds(page))

def test_balloon_prefers_sentence_break_over_detached_negation():
    with fitz.open() as doc:
        page = doc.new_page()
        rect = fitz.Rect(50, 55, 196, 175)
        draw_text(page, rect, "Упс! Не тот поезд!", max_size=24, style="comic",
                  widths=[204] * 40 + [146] * 20)
        lines = page.get_text().splitlines()
        assert len(lines) == 2
        assert not lines[0].endswith(" Не")
        assert "Не тот" in page.get_text()

@pytest.mark.parametrize("profile", [False, True])
@pytest.mark.parametrize("roomy", [True, False])
def test_keep_prepositions_with_words_without_shrinking_or_overflow(profile, roomy):
    from manga_translator.bubble_text import _font

    font = _font(False)
    size = 18
    width = max(font.text_length(s, fontsize=size) for s in ("Пойдём со", "мной в парк?"))
    width = (width + .25 * size) / .99
    height = (font.ascender - font.descender + (2.6 if roomy else 1.4)) * size
    rect = fitz.Rect(20, 30, 20 + width, 30 + height)
    with fitz.open() as doc:
        page = doc.new_page()
        widths = [width] * int(height / 2) if profile else None
        assert draw_text(page, rect, "Пойдём со мной в парк?", max_size=size, widths=widths) == size
        lines = page.get_text().splitlines()
        if roomy:
            assert lines == ["Пойдём", "со мной", "в парк?"]
        else:
            assert len(lines) == 2
            assert " ".join(lines) == "Пойдём со мной в парк?"
        assert rect.contains(_painted_bounds(page))

def test_particle_stays_with_the_previous_word_in_a_rectangular_caption():
    from manga_translator.bubble_text import _font

    size = 18
    width = max(_font(False).text_length(s, fontsize=size) for s in ("Думаю, ты", "бы понял."))
    rect = fitz.Rect(20, 30, 20 + (width + .25 * size) / .99, 150)
    with fitz.open() as doc:
        page = doc.new_page()
        assert draw_text(page, rect, "Думаю, ты бы понял.", max_size=size) == size
        lines = page.get_text().splitlines()
        assert "ты бы" in page.get_text()
        assert " ".join(lines) == "Думаю, ты бы понял."
        assert all(len(line) > 2 for line in lines)
        assert rect.contains(_painted_bounds(page))

def test_wide_middle_of_balloon_can_hold_longer_words():

    rect = fitz.Rect(75, 45, 145, 175)
    widths = [168] * 24 + [70] * 41
    with fitz.open() as doc:
        page = doc.new_page(width=220, height=220)
        small = draw_text(page, rect, "А расписание где?", max_size=23)
        page = doc.new_page(width=220, height=220)
        used = fitz.Rect(rect)
        size = draw_text(page, rect, "А расписание где?", max_size=23,
                         widths=widths, footprint=used)
        assert size > 1.35 * small
        assert page.get_text().splitlines() == ["А", "расписание", "где?"]
        assert used.contains(_painted_bounds(page))

        pix = page.get_pixmap(alpha=True)
        for y in range(pix.height):
            radius = 84 if 86 <= y < 134 else 35 if 45 <= y < 175 else 0
            alpha = pix.samples_mv[y*pix.stride+3:(y+1)*pix.stride:4]
            assert not any(alpha[:110-radius]) and not any(alpha[110+radius:])

@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("text", ["Эй, мам!", "おはよう！"])
def test_outline_uses_one_searchable_run_and_keeps_earlier_content(dark, text):
    with fitz.open() as doc:
        page = doc.new_page()
        draw_text(page, fitz.Rect(10, 10, 160, 55), "Вступление", max_size=18)
        before = page.read_contents()
        rect = fitz.Rect(15, 75, 80, 250)
        draw_text(page, rect, text, max_size=28, dark=dark, outline=True)
        assert page.read_contents().startswith(before)
        doc.subset_fonts()
        with fitz.open(stream=doc.tobytes(garbage=4, deflate=True), filetype="pdf") as saved:
            page = saved[0]
            assert _contents(page.get_text()) == _contents("Вступление" + text)
            assert not page.get_drawings()
            runs = page.get_texttrace()
            assert [s["type"] for s in runs] == [0, 0, 1]
            assert runs[0]["color"] == (0., 0., 0.)
            assert runs[1]["color"] == (float(dark),) * 3
            assert runs[2]["color"] == (float(not dark),) * 3
            assert runs[2]["linewidth"] > 0
            for kind, box in page.get_bboxlog()[1:]:
                assert kind in ("fill-text", "stroke-text")
                assert rect.contains(fitz.Rect(box) + (1, 1, -1, -1))

def test_outline_also_applies_to_shaped_scripts():
    with fitz.open() as doc:
        page = doc.new_page()
        rect = fitz.Rect(15, 75, 180, 175)
        draw_text(page, rect, "صباح الخير!", max_size=24, outline=True, dark=True)
        runs = page.get_texttrace()
        assert {s["type"] for s in runs} == {0, 1}
        for span in runs:
            assert span["color"] == (float(span["type"] == 0),) * 3

        assert all(rect.contains(fitz.Rect(box) + (1, 1, -1, -1))
                   for _, box in page.get_bboxlog() if not fitz.Rect(box).is_empty)

@pytest.mark.parametrize("style", ["classic", "comic", "bold"])
@pytest.mark.parametrize("text", ["от меня со мной", "out of the station"])
def test_italic_word_spaces_are_visible_in_the_rendered_ink(style, text):
    with fitz.open() as doc:
        page = doc.new_page(width=380, height=80)
        size = draw_text(page, fitz.Rect(6, 5, 374, 75), text, max_size=26,
                         style=style, outline=True)
        assert page.get_text().split() == text.split()
        pix = page.get_pixmap(matrix=fitz.Matrix(3, 3), colorspace=fitz.csGRAY)
        buf = pix.samples
        blank = [min(buf[x::pix.stride]) > 127 for x in range(pix.width)]
        chars = page.get_texttrace()[0]["chars"]
        spaces = 0
        for char, following in zip(chars, chars[1:]):
            if chr(char[0]).isspace():
                spaces += 1
                start = round(3 * char[2][0])
                end = round(3 * following[2][0])

                assert sum(blank[start:end]) >= .22 * size * 3
        assert spaces == text.count(" ")

@pytest.mark.parametrize("text", ["— Отсюда - туда !", "— From here - to there !"])
@pytest.mark.parametrize("profile", [False, True])
def test_no_isolated_hyphen_or_closing_mark(text, profile):
    with fitz.open() as doc:
        page = doc.new_page()
        draw_text(page, fitz.Rect(20, 30, 103, 300), text, max_size=27,
                  widths=[100] * 135 if profile else None, style="comic")
        rows = page.get_text().splitlines()
        assert len(rows) > 1
        assert all(any(c.isalpha() for c in row) for row in rows)
        assert all(not row.startswith(("-", "‐", "!")) for row in rows)
        assert _contents("".join(rows)).replace("‐", "-") == _contents(text)

@pytest.mark.parametrize("language,text,font_file,windows_face", [
    ("ja", "「今日は、駅へ行こう！」って。", "YuGothM.ttc", "Yu Gothic"),
    ("zh-Hans", "明天一起去「车站」好吗？！", "msyh.ttc", "Microsoft YaHei"),
    ("zh-Hans-HK", "车站在哪里？", "msyh.ttc", "Microsoft YaHei"),
    ("zh-Hant", "明天一起去「車站」好嗎？！", "msjh.ttc", "Microsoft JhengHei"),
])
def test_localized_cjk_font_and_punctuation_after_subsetting(language, text, font_file, windows_face):
    import os
    from pathlib import Path

    with fitz.open() as doc:
        page = doc.new_page()
        draw_text(page, fitz.Rect(20, 10, 85, 270), text, max_size=23, language=language)
        doc.subset_fonts()
        with fitz.open(stream=doc.tobytes(deflate=True), filetype="pdf") as saved:
            page = saved[0]
            rows = page.get_text().splitlines()
            assert len(rows) > 1 and "".join(rows) == text
            assert all(row[0] not in "、。？！っ」" and not row.endswith("「") for row in rows)
            assert all(gid > 0 for span in page.get_texttrace() for _, gid, *_ in span["chars"])
            if (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / font_file).is_file():
                assert windows_face in page.get_fonts()[0][3]

@pytest.mark.parametrize("text, bounds, size", [
    (" ", (10, 10, 50, 50), 12),
    ("text", (10, 10, 10, 50), 12),
    ("text", (-5, 10, 55, 50), 12),
    ("text", (10, 10, 50, 50), 0),
    ("text", (10, 10, 50, 50), float("nan")),
    ("bad\0text", (10, 10, 50, 50), 12),
    ("missing\u0378", (10, 10, 50, 50), 12),
])
def test_invalid_input_never_writes_partial_text(text, bounds, size):
    with fitz.open() as doc:
        page = doc.new_page()
        with pytest.raises(ValueError):
            draw_text(page, fitz.Rect(bounds), text, max_size=size)
        assert not page.get_contents()
