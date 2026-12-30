import importlib.util
import json
import os
from pathlib import Path
import sys
from unittest.mock import Mock, call

import pytest


ROOT = Path(__file__).resolve().parents[1]


def load(name, root=ROOT):
    spec = importlib.util.spec_from_file_location("folio_" + name, root / "packaging" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_packaged_model_settings_match_desktop_and_python(tmp_path):
    build = load("build")
    build.payload(tmp_path, "Windows" if os.name == "nt" else "Linux")
    setup = load("bootstrap", tmp_path)
    engine = load("engine", tmp_path)
    win, portable = setup.MODELS["windows"], setup.MODELS["portable"]
    current = win if os.name == "nt" else portable
    assert setup.MODEL == engine.MODEL == tmp_path / "models" / current["file"]
    assert engine.WEIGHTS == (current["url"], current["bytes"], current["sha256"])
    assert setup.READY.name == current["marker"]
    assert win["bytes"] == 5_145_531_232 and win["file"] == "Hy-MT3-7B-Q4_K_M.gguf"
    assert win["url"].endswith("/" + win["file"])
    assert win["marker"] != portable["marker"]
    desktop = (ROOT / "desktop/src/ui/setup.rs").read_text("utf-8")
    assert f'.venv/{win["marker"]}' in desktop
    assert f'("models/{win["file"]}", {win["bytes"]:_})' in desktop
    assert portable["file"] == "translation.gguf" and portable["bytes"] == 2_497_281_120
    assert portable["marker"] == ".foliolingo-ready-1.1.0"
    assert "Qwen3-4B-Instruct-2507-Q4_K_M.gguf" in portable["url"]


def test_upgrade_reuses_python_and_requires_successful_new_model_check(tmp_path, monkeypatch):
    load("build").payload(tmp_path, "Windows")
    setup = load("bootstrap", tmp_path)
    win = setup.MODELS["windows"]
    setup.WEIGHTS = dict(win, bytes=4)
    setup.MODEL = tmp_path / "models" / win["file"]
    setup.READY = setup.ENV / win["marker"]
    setup.MODEL.parent.mkdir()
    old_model = setup.MODEL.with_name("translation.gguf")
    old_model.write_bytes(b"Qwen")
    setup.ENV.mkdir()
    (setup.ENV / ".foliolingo-ready-1.1.0").write_text(str(setup.ROOT), "utf-8")
    setup.mark(setup.DEPS, setup.signature())
    setup.LLAMA.mkdir(parents=True)
    setup.ENGINE.write_bytes(b"CPU")
    (setup.LLAMA / "folio-engine.json").write_text(json.dumps({"files": {setup.ENGINE.name: "ok"}}))
    monkeypatch.setattr(sys, "argv", ["bootstrap.py"])
    setup.valid_env = setup.packages_present = lambda: True
    setup.run = lambda *args: pytest.fail("Unexpected runtime or package installation")
    setup.verify_imports = Mock()
    setup.component = Mock(side_effect=RuntimeError("Test translation failed"))
    assert not setup.installed()
    setup.MODEL.write_bytes(b"GGUF")
    assert not setup.installed()
    with pytest.raises(RuntimeError, match="Test translation failed"):
        setup.main()
    assert not setup.READY.exists()
    setup.component = Mock()
    setup.main()
    assert setup.installed()
    setup.main()
    assert setup.component.call_args_list == [call("engine.py"), call("ocr_setup.py")]
    assert old_model.read_bytes() == b"Qwen"
    setup.MODEL.write_bytes(b"cut")
    assert not setup.installed()


def test_windows_requires_translated_json_and_portable_keeps_plain_text():
    engine = load("engine")
    engine.WINDOWS = True
    payload = engine.probe_request()
    assert payload["response_format"]["json_schema"]["schema"]["required"] == ["1"]
    assert engine.probe_translation('{"1":"Hello!"}') == "Hello!"
    for bad in ('{}', '{"1":"你好"}', '{"1":" "}', '{"1":null}', '{"1":"Hi","2":"Oops"}'):
        with pytest.raises(RuntimeError):
            engine.probe_translation(bad)
    engine.WINDOWS = False
    assert "response_format" not in engine.probe_request()
    assert engine.probe_translation("Hello!") == "Hello!"
