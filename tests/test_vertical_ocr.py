import pytest
from PIL import Image, ImageDraw

from manga_translator import detect, tesseract, vertical_ocr


def _line(i, box, text="", confidence=.2):
    return dict(id=i, box=box, text=text, confidence=confidence)


def _models(monkeypatch, answers):
    calls = []
    monkeypatch.setattr(tesseract, "_command", lambda: ["tesseract"])

    def recognize(cmd, tiles, languages, mode):
        language, = languages
        calls.append((language, mode, len(tiles)))
        page = []
        for i in range(len(tiles)):
            text, score = answers[language][i]
            page.extend([f"1\t{i+1}", f"5\t{i+1}\t1\t1\t1\t1\t0\t0\t50\t50\t{score}\t{text}"])
        return "\n".join(page)

    monkeypatch.setattr(tesseract, "_recognize_tiles", recognize)
    return calls


def test_fragments_form_one_reading_without_altering_the_boxes(monkeypatch):
    image = Image.new("RGB", (150, 230), "white")
    original = [_line(1, [45, 8, 86, 49], "空"),
                _line(2, [49, 73, 83, 111]),
                _line(3, [45, 117, 85, 206], "中")]
    calls = _models(monkeypatch, {"jpn_vert": [("空の", 60), ("空を飛ぶ", 94)]})
    result = vertical_ocr.refine_vertical(image, original, {"jpn_vert", "chi_sim_vert"})
    assert calls == [("jpn_vert", "5", 2)]
    assert [line["box"] for line in result] == [line["box"] for line in original]
    assert all(line["_lang"] == "ja" and line["_certainty"] == .94 for line in result)
    assert original[1]["text"] == ""
    group, = detect.group_lines(result)
    assert group["source"] == "空を飛ぶ"
    assert group["ids"] == [1, 2, 3]


def test_multiple_columns_keep_order_and_do_not_cross_a_wide_gap(monkeypatch):
    image = Image.new("RGB", (330, 210), "white")
    lines = [_line(1, [12, 15, 47, 146], "本"), _line(2, [194, 15, 230, 146], "天"),
             _line(3, [242, 15, 277, 146], "昨")]
    calls = _models(monkeypatch, {
        "jpn_vert": [("本です", 97)] * 2 + [("天", 55)] * 2 + [("昨", 60)] * 2,
        "chi_tra_vert": [("天氣好", 91)] * 2 + [("昨天的", 96)] * 2,
    })
    result = vertical_ocr.refine_vertical(image, lines, {"jpn_vert", "chi_tra_vert"})
    assert calls == [("jpn_vert", "5", 6), ("chi_tra_vert", "5", 4)]
    assert [line["_lang"] for line in result] == ["ja", "zh-Hant", "zh-Hant"]
    assert [group["source"] for group in detect.group_lines(result)] == ["昨天的天氣好", "本です"]


def test_script_tie_lowers_confidence(monkeypatch):
    image = Image.new("RGB", (140, 200), "white")
    _models(monkeypatch, {"chi_sim_vert": [("在哪儿", 92)] * 2,
                          "chi_tra_vert": [("在哪兒", 94)] * 2})
    result, = vertical_ocr.refine_vertical(image, [_line(7, [20, 10, 60, 135], "在")],
                                          {"chi_sim_vert", "chi_tra_vert"})
    assert result["_lang"] == "zh-Hant"
    assert result["_certainty"] < result["confidence"]


def test_upright_glyphs_rechecked_as_row_on_spurious_separators(monkeypatch):
    image = Image.new("L", (90, 200), "white")
    draw = ImageDraw.Draw(image)
    for y in range(15, 170, 44):
        draw.rectangle((32, y, 55, y + 26), fill=0)
    calls = _models(monkeypatch, {"kor_vert": [("반 갑 | 습", 86)] * 2, "kor": [("반 가 워 요", 95)]})
    result, = vertical_ocr.refine_vertical(image, [_line(1, [24, 10, 62, 184])], {"kor_vert", "kor"})
    assert calls == [("kor_vert", "5", 2), ("kor", "7", 1)]
    assert result["text"] == "반가워요"
    assert result["_lang"] == "ko"


@pytest.mark.parametrize("answers", [[("下", 96)] * 2, [("新闻", 55)] * 2, [("新聞", 88)] * 2])
def test_weak_short_or_worse_reading_preserves_source(monkeypatch, answers):
    image = Image.new("RGB", (180, 230), "white")
    lines = [_line(1, [45, 15, 89, 117], "新闻", .91)]
    _models(monkeypatch, {"chi_sim_vert": answers})
    assert vertical_ocr.refine_vertical(image, lines, {"chi_sim_vert"}) == lines


def test_no_vertical_model_or_no_vertical_text_skips_recognition(monkeypatch):
    def fail():
        pytest.fail("No specialist model should be started")
    monkeypatch.setattr(tesseract, "_command", fail)
    lines = [_line(1, [12, 4, 149, 65], "待って！"), _line(2, [100, 120, 114, 179], "!", .9)]
    assert vertical_ocr.refine_vertical(None, lines, {"jpn_vert"}) == lines
    lines = [_line(2, [100, 20, 144, 179], "待って！")]
    assert vertical_ocr.refine_vertical(None, lines, {"jpn"}) == lines
