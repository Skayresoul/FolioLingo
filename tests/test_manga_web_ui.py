from pathlib import Path

import pymupdf as pdf
import pytest

from manga_translator.cli import LANGUAGES
from manga_translator.translate import Translator
from manga_translator.web_languages import STRINGS, UI_LANGUAGES, interface_language

def app_for(mode):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(str(Path(__file__).parents[1] / "manga_translator_ui.py"),
                            default_timeout=20)
    app.session_state["mode"] = mode
    return app.run()

def test_every_web_locale_is_complete_and_independent_of_the_source_language():
    assert len(UI_LANGUAGES) == 11
    assert STRINGS.keys() == UI_LANGUAGES.keys()
    assert interface_language("pt_PT") == "pt-BR"
    assert interface_language("zh-CN") == "zh-Hans"
    assert interface_language("sv-SE") == "en"
    for code, labels in STRINGS.items():
        assert interface_language(code) == code
        assert labels.keys() == STRINGS["en"].keys()
        assert labels.keys() >= set(LANGUAGES.values())
        assert all(value.strip() for value in labels.values())

def test_switch_ui_language_preserves_input_and_translation_direction():
    app = app_for("text")
    app.text_area(key="original_text").input("A short walk.").run()
    app.selectbox(key="source_lang").select("en").run()
    app.selectbox(key="target_lang").select("fr").run()
    for code in UI_LANGUAGES:
        app.selectbox(key="interface").select(code).run()
        assert not app.exception
        assert app.title[0].value == "FolioLingo"
        assert app.text_area(key="original_text").value == "A short walk."
        assert app.selectbox(key="source_lang").value == "en"
        assert app.selectbox(key="target_lang").value == "fr"
        assert app.button(key="translate").label == STRINGS[code]["translate"]

def chapter():
    with pdf.open() as book:
        for caption in ("Hello", "Bye"):
            page = book.new_page(width=300, height=180)
            page.draw_oval((40, 28, 260, 150), color=(0, 0, 0), fill=(1, 1, 1), width=2)
            page.insert_text((130, 98), caption, fontsize=18)
        return book.tobytes()

@pytest.mark.parametrize("mode", ["path", "file"])
def test_edit_and_illustrated_export_reuse_original_without_translating_again(tmp_path, monkeypatch, mode):
    calls = []

    def translate(self, pages, progress):
        calls.append(pages)
        return [(1, "Morning"), (2, "Evening")]

    monkeypatch.setattr(Translator, "translate", translate)
    app = app_for(mode)
    if mode == "file":
        app.get("file_uploader")[0].upload("station.pdf", chapter(), "application/pdf").run()
    else:
        path = tmp_path / "station.pdf"
        path.write_bytes(chapter())
        app.text_input(key="source_path").input(str(path)).run()
    app.button(key="translate").click().run()
    assert not app.exception and not app.error
    app.text_area(key="translation-1-1").input("Welcome!").run()
    app.selectbox(key="interface").select("ko").run()
    app.button(key="compose").click().run()
    assert not app.exception and not app.error
    assert len(app.get("download_button")) == 3
    with pdf.open(stream=app.session_state["illustrated"][1], filetype="pdf") as saved:
        assert [p.get_text().strip() for p in saved] == ["Welcome!", "Evening"]
    app.text_area(key="translation-1-1").input("Two\nlines").run()
    assert app.session_state["illustrated"] is None
    app.button(key="compose").click().run()
    assert app.error and STRINGS["ko"]["missing_rows"] in app.error[0].value
    assert calls == [[(1, "Hello"), (2, "Bye")]]
    if mode == "file":
        app.session_state["workspace"].cleanup()
