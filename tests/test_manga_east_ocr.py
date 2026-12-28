import pytest
from PIL import Image

from manga_translator import detect, tesseract
from manga_translator.cli import ocr_code

@pytest.mark.parametrize("tag, expected", [
    ("ja", "jpn"), ("zh", "chi_sim"), ("zh-Hans-HK", "chi_sim"),
    ("zh-Hant-HK", "chi_tra"), ("zh_TW", "chi_tra"), ("zh-HK", "chi_tra"),
])
def test_chinese_script_precedes_region(tag, expected):
    assert ocr_code(tag, "auto") == expected
    assert ocr_code(tag, "jpn+chi_sim") == "jpn+chi_sim"

def test_fragment_order_in_vertical_columns():
    lines = [
        dict(id=1, box=[76, 20, 114, 98], text="请问", confidence=.8),
        dict(id=2, box=[29, 20, 69, 220], text="车站在哪里", confidence=.8),
        dict(id=3, box=[34, 222, 68, 252], text="?", confidence=.8),
    ]
    assert detect.group_lines(lines, "rtl")[0]["source"] == "请问车站在哪里？"
    assert detect.group_lines(lines, "ltr")[0]["source"] == "车站在哪里？请问"

@pytest.mark.parametrize("pack", ["chi_sim", "chi_tra", "jpn"])
def test_explicit_cjk_uses_vertical_pack_when_present(monkeypatch, pack):
    calls = []

    def run(args, data=b""):
        if args[-1] == "--list-langs":
            return f"{pack}\n{pack}_vert\n"
        calls.append((args[args.index("-l") + 1], args[args.index("--psm") + 1]))
        return "1\t1\n5\t1\t1\t1\t1\t1\t0\t0\t200\t50\t91.25\t駅"

    monkeypatch.setattr(tesseract, "_command", lambda: ["tess"])
    monkeypatch.setattr(tesseract, "_run", run)
    lines = [dict(id=1, box=[10, 20, 160, 52], text="駅", confidence=.8),
             dict(id=2, box=[30, 80, 70, 215], text="駅", confidence=.8)]
    tesseract.recognize_lines(Image.new("RGB", (250, 250), "white"), lines, pack)
    assert calls == [(pack, "7"), (pack + "_vert", "5")]

def test_auto_rechecks_weak_and_truncated_lines_only(monkeypatch):
    page = [
        dict(id=1, box=[30, 50, 350, 90], text="下？", confidence=.45),
        dict(id=2, box=[30, 110, 70, 350], text="寸世人", confidence=.65),
        dict(id=3, box=[90, 110, 130, 350], text="车站在哪里？", confidence=.79),
        dict(id=4, box=[150, 110, 190, 200], text="精周", confidence=.49),
    ]

    def recognize(_, lines, language):
        assert language == "jpn+chi_tra"
        assert [l["id"] for l in lines] == [1, 2, 4]
        return [dict(l, text=s, confidence=.91)
                for l, s in zip(lines, ("駅はどこですか？", "すみません", "請問"))]

    monkeypatch.setattr(tesseract, "recognize_lines", recognize)
    monkeypatch.setattr(tesseract, "available_languages", lambda: ["jpn", "chi_tra"])
    result = tesseract.refine_cjk(None, page)
    assert [item["text"] for item in result] == ["駅はどこですか？", "すみません", "车站在哪里？", "請問"]
    monkeypatch.setattr(tesseract, "available_languages", lambda: [])
    assert tesseract.refine_cjk(None, page) == page
