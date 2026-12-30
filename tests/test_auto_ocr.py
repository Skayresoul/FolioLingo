import numpy as np
from PIL import Image
import pytest

from manga_translator import auto_ocr, hangul, script_scan, tesseract as tess


def line(text, score=.75, script=("latin", .7), *, i=1):
    return dict(id=i, box=[1, 1, 220, 33], text=text, confidence=score, _script=script)


def test_script_checked_before_transcription(monkeypatch):
    events = []
    class Engine:
        def load_img(self, x):
            return x
        def text_detector(self, img):
            return [np.array([[0, 0], [80, 0], [80, 20], [0, 20]])], 0
        def sorted_boxes(self, boxes):
            return boxes
        def get_crop_img_list(self, pixels, boxes):
            return [pixels]
        def text_recognizer(self, crops):
            events.append("read")
            return [("Tea", .8)], 0
    def classify(img):
        events.append("script")
        return ("cyrillic", .66)
    monkeypatch.setattr(script_scan, "classify", classify)
    result, _ = script_scan.scanner(Engine())(np.ones((20, 80), np.uint8))
    assert events == ["script", "read"]
    assert result[0][-1] == ("cyrillic", .66)


def test_packaged_classifier_loads_and_abstains_on_empty_area():
    coef, bias = script_scan._weights()
    assert bias.shape == (len(script_scan.SCRIPTS),)
    assert np.isfinite(coef).all()
    assert script_scan.classify(np.zeros((32, 300), np.uint8)) == ("", 0.)


@pytest.mark.parametrize("prior,pack", [
    ("cyrillic", "rus"), ("hangul", "kor"), ("arabic", "ara"), ("devanagari", "hin"),
    ("hebrew", "heb"), ("thai", "tha"), ("kana", "jpn")
])
def test_collapsed_line_routed_by_shape_even_if_no_symbols(prior, pack):
    item = line("", 0., (prior, .73))
    assert pack in auto_ocr._routes(item, {pack})


def test_cyrillic_competes_when_pseudo_latin_contains_one_known_word():
    row = line("My 6a6yLLlKa!", .71)
    assert {"rus", "ukr"} <= auto_ocr._routes(row, {"eng", "rus", "ukr"})
    out = auto_ocr._choose(row, [
        ("eng", line("My 6a6yLLlKa!", .75)), ("rus", line("Ну бабушка!", .95))
    ])
    assert out["text"] == "Ну бабушка!"
    assert out["box"] == row["box"] and out["id"] == row["id"]


def test_script_disagreement_needs_more_than_a_small_score_gain():
    row = line("请开门！", .88, ("han", .7))
    assert auto_ocr._choose(row, [("chi_tra", line("請開門！", .92))]) == row
    assert auto_ocr._choose(row, [("kor", line("0 / -", .98))]) == row


def test_two_matching_latin_reads_resist_an_unsupported_script_switch():
    raw = line("THESE", .76, ("cyrillic", .60))
    refined = dict(raw, confidence=.82)
    alternatives = [("ukr", line("ТНЕЗЕ", .90))]
    assert auto_ocr._choose(refined, alternatives, raw) == refined
    assert auto_ocr._choose(refined, alternatives, refined)["text"] == "ТНЕЗЕ"
    # A recognized Cyrillic word remains eligible even after agreement.
    raw = line("CTO", .75, ("cyrillic", .68))
    assert auto_ocr._choose(dict(raw, confidence=.81), [("rus", line("ЧТО", .91))], raw)["text"] == "ЧТО"


def test_failing_or_missing_packs_preserve_reading(monkeypatch):
    rows = [line("Good morning", .9)]
    monkeypatch.setattr(tess, "available_languages", lambda: [])
    assert auto_ocr.refine(None, rows) == rows
    def broken(*args, **kwargs):
        raise RuntimeError("missing model")
    monkeypatch.setattr(tess, "available_languages", lambda: ["eng", "rus", "ukr"])
    monkeypatch.setattr(tess, "recognize_lines", broken)
    monkeypatch.setattr(tess, "refine_capitals", broken)
    assert auto_ocr.refine(None, rows) == rows


def test_selected_vertical_group_not_recognized_again(monkeypatch):
    row = dict(line("本当なの？"), _column=1, _lang="ja", _certainty=.9)
    monkeypatch.setattr(tess, "available_languages", lambda: ["jpn", "kor"])
    monkeypatch.setattr(auto_ocr, "refine_vertical", lambda *a: [row])
    monkeypatch.setattr(tess, "recognize_lines", lambda *a: pytest.fail("duplicate read"))
    assert auto_ocr.refine(None, [row]) == [row]


def test_mixed_and_unknown_pages_have_no_false_dominant_language():
    groups = [{"source": s, "embedded": True} for s in ("Hello my friend", "Привет всем!", "ありがとう")]
    assert auto_ocr.page_hint(groups, [])["code"] == "mixed"
    assert auto_ocr.page_hint([dict(source="...? 24", embedded=True)], []) is None


def test_hangul_does_not_correct_unclear_images():
    assert hangul.refine(Image.new("L", (220, 40), 255), [4, 2, 210, 38], "여기 요") == "여기 요"
    assert hangul.refine(None, None, "기차 17") == "기차 17"


def test_book_session_shares_bounded_engines_but_never_between_books(monkeypatch):
    import sys
    from types import SimpleNamespace
    from pathlib import Path
    live = set()
    class Engine:
        def __init__(self, **kwargs):
            live.add(self)
        def Clear(self):
            pass
        def ClearAdaptiveClassifier(self):
            pass
        def End(self):
            live.remove(self)
    monkeypatch.setitem(sys.modules, "tesserocr", SimpleNamespace(PyTessBaseAPI=Engine))
    monkeypatch.setattr(tess, "_find_command", lambda: tess._Bundled(Path("."), []))
    with tess.reading_book():
        cmd = tess._command()
        with tess._bundled_engine(cmd, ["eng"], "7") as first:
            pass
        with tess._bundled_engine(cmd, ["eng"], "7") as second:
            assert second is first
        for lang in ("kor", "jpn", "chi_tra", "rus", "ukr"):
            with tess._bundled_engine(cmd, [lang], "7"):
                assert len(live) <= 4
        assert first not in live
    assert not live
