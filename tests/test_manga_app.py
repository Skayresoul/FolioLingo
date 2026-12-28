import json
from pathlib import Path

import pytest

from manga_translator import cli, backend
from manga_translator.source import read_source

def test_backend_only_sends_local_strings(monkeypatch):
    for invalid in ("https://example.org/api", "http://localhost.example.org", "http://a@localhost"):
        with pytest.raises(ValueError):
            backend.LocalChat(invalid)
    client = backend.LocalChat(autostart=False)
    client.ready = True
    posted = []

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"choices": [{"message": {"content": "ok"}}]}

    def post(url, **kwargs):
        posted.append((url, kwargs))
        return Response()

    monkeypatch.setattr(client.session, "post", post)
    with pytest.raises(TypeError):
        client("translate", [{"type": "image_url"}])
    assert client("translate", "Hello!") == "ok"
    [(url, kw)] = posted
    assert url.endswith("/chat/completions") and kw["allow_redirects"] is False
    assert kw["json"]["messages"] == [{"role": "system", "content": "translate"},
                                      {"role": "user", "content": "Hello!"}]

def test_no_ocr_never_rasterizes(tmp_path, monkeypatch):
    from manga_translator.formats import Book
    from PIL import Image
    src = tmp_path / "scan.png"
    Image.new("RGB", (320, 320)).save(src)
    monkeypatch.setattr(Book, "page", lambda *a: pytest.fail("Unexpected OCR"))
    assert read_source(src, ocr_language="off") == [(1, "")]

def test_unrelated_local_service_never_receives_dialogue(monkeypatch):
    from types import SimpleNamespace
    client = backend.LocalChat(autostart=False)
    monkeypatch.setattr(client.session, "get", lambda *a, **kw: SimpleNamespace(
        status_code=200, json=lambda: ["not a model list"]))
    monkeypatch.setattr(client.session, "post", lambda *a, **kw: pytest.fail("unexpected request"))
    with pytest.raises(RuntimeError, match="список моделей"):
        client("translate", "Hello!")

def response(self, system, message):
    obj = json.loads(message)
    assert obj["target"] == "ru"
    return json.dumps({"lines": {k: "Привет!" for k in obj["lines"]}})

def test_cli_text_file_uri_and_overwrite(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(backend.LocalChat, "__call__", response)
    args = ["--to", "ru", "--no-cache"]
    assert cli.main(["--text", "Hello!", *args]) == 0
    assert capsys.readouterr().out.strip() == "Привет!"
    original = tmp_path / "Манга 1.txt"
    original.write_text("Hello!", encoding="utf-8")
    assert cli.main([original.as_uri(), "-o", str(original), *args]) == 1
    assert original.read_text("utf-8") == "Hello!"
    output = tmp_path / "translation.txt"
    assert cli.main([original.as_uri(), "-o", str(output), *args]) == 0
    assert output.read_text("utf-8") == "Привет!"

def test_app_translation_and_edit(monkeypatch, tmp_path):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(backend.LocalChat, "__call__", response)
    monkeypatch.setattr(cli, "OUTPUT", tmp_path)
    app = AppTest.from_file(str(Path(__file__).parents[1] / "manga_translator_ui.py"), default_timeout=20).run()
    assert not app.exception and app.button[0].disabled
    app.text_area(key="original_text").input("Hello!").run()
    app.button[0].click().run()
    assert not app.exception and not app.error
    assert app.session_state["result"] == {1: "Привет!"}
    app.text_area(key="translation-1-1").input("Здравствуй!").run()
    assert app.session_state["result"] == {1: "Здравствуй!"}
    assert len(app.get("download_button")) == 2
