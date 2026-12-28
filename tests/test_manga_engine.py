import hashlib
import importlib.util
import io
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from manga_translator.backend import LocalChat, _response_format


@pytest.fixture
def engine(monkeypatch):
    file = Path(__file__).resolve().parents[1] / "packaging" / "engine.py"
    spec = importlib.util.spec_from_file_location("folio_engine", file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.opener = Mock()
    monkeypatch.setattr(mod.urllib.request, "build_opener", lambda *_: mod.opener)
    monkeypatch.setattr(mod.time, "sleep", lambda _: None)
    return mod


def artifact(data):
    return ("https://example.invalid/model", len(data), hashlib.sha256(data).hexdigest())


def reply(data, offset=None):
    r = io.BytesIO(data)
    r.status, r.headers = 200, {}
    if offset is not None:
        size = len(data) + offset
        r.status = 206
        r.headers["Content-Range"] = f"bytes {offset}-{size-1}/{size}"
    return r


def test_resumes_after_interruption(engine, tmp_path):
    target = tmp_path / "model"
    engine.opener.open.side_effect = [reply(b"abc"), reply(b"def", 3)]
    engine.download(target, artifact(b"abcdef"), "model")
    assert engine.opener.open.call_args.args[0].get_header("Range") == "bytes=3-"
    assert target.read_bytes() == b"abcdef"
    assert not (tmp_path / "model.part").exists()
    engine.download(target, artifact(b"abcdef"), "model")
    assert engine.opener.open.call_count == 2


def test_server_ignores_range_and_old_weights_are_preserved(engine, tmp_path):
    (tmp_path / "model.part").write_bytes(b"123")
    target = tmp_path / "model"
    target.write_bytes(b"custom")
    engine.opener.open.return_value = reply(b"abcdef")
    engine.download(target, artifact(b"abcdef"), "model")
    assert target.read_bytes() == b"abcdef"
    assert next(tmp_path.glob("model.previous-*")).read_bytes() == b"custom"


def test_invalid_download_cannot_replace_existing_model(engine, tmp_path):
    target = tmp_path / "model"
    target.write_bytes(b"old")
    engine.opener.open.side_effect = [reply(b"xyz") for _ in range(4)]
    with pytest.raises(RuntimeError, match="SHA-256"):
        engine.download(target, artifact(b"abc"), "model")
    assert target.read_bytes() == b"old"
    assert not (tmp_path / "model.part").exists()


def test_unsafe_redirects(engine):
    with pytest.raises(ValueError):
        engine.SecureRedirect().redirect_request(None, None, 302, None, {}, "http://example.invalid/")
    with pytest.raises(RuntimeError):
        engine.NoRedirect().redirect_request(None, None, 302, None, {}, "https://example.invalid/")


def test_explicit_service_requires_expected_model():
    chat = LocalChat(url="http://127.0.0.1:8060/v1", model="my-model")
    assert not chat.autostart
    chat.session.get = Mock(return_value=Mock(status_code=200))
    chat.session.get.return_value.json.return_value = {"data": [{"id": "different"}]}
    with pytest.raises(RuntimeError, match="my-model"):
        chat.ensure_ready()
    assert not chat.ready


def test_schema_keeps_all_dialogue_ids():
    payload = json.dumps({"lines": {"1": "hi", "20": "bye"}})
    schema = _response_format(payload)["json_schema"]["schema"]
    assert schema["properties"]["lines"]["required"] == ["1", "20"]
    assert schema["properties"]["uncertain"]["items"]["enum"] == ["1", "20"]

