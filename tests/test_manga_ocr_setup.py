import hashlib
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from manga_translator import cli, detect, ocr_packs, tesseract
from manga_translator.layout import read_layout
from manga_translator.source import read_source


@pytest.fixture
def setup(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[1] / "packaging" / "ocr_setup.py"
    spec = importlib.util.spec_from_file_location("ocr_setup", script)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "DATA", tmp_path / "data")
    monkeypatch.setattr(module, "rapid", lambda: None)
    monkeypatch.setattr(module, "installed", lambda: True)
    monkeypatch.setattr(module, "install", lambda *args: pytest.fail("Unexpected pip invocation"))
    fake = {"eng": (4, hashlib.sha256(b"good").hexdigest())}
    monkeypatch.setattr(ocr_packs, "PACKS", fake)
    monkeypatch.setattr(module, "PACKS", fake)
    return module


def test_manifest_covers_supported_languages():
    required = set(cli.PACKS.values()) | {"kor_vert", "jpn_vert", "chi_sim_vert", "chi_tra_vert"}
    assert required <= ocr_packs.PACKS.keys()
    assert all(size > 0 and len(bytes.fromhex(digest)) == 32
               for size, digest in ocr_packs.PACKS.values())


def test_rapid_is_required(setup, capsys):
    def fail():
        raise ImportError

    setup.rapid = fail
    assert setup.main([]) == 1
    out, err = capsys.readouterr()
    assert "RapidOCR" in err and "100" not in out


def test_offline_check_never_installs_or_downloads(setup, capsys):
    setup.fetch = lambda *args: pytest.fail("Unexpected download")
    for present in (False, True):
        setup.installed = lambda: present
        assert setup.main(["--check"]) == 0
        out, err = capsys.readouterr()
        assert "RapidOCR" in err
        assert out.strip().endswith("FOLIO ocr 100")
        assert not setup.DATA.exists()


def test_optional_install_failure_keeps_rapid(setup, capsys):
    def fail(folder):
        raise OSError

    setup.installed = lambda: False
    setup.install = fail
    assert setup.main([]) == 0
    assert "RapidOCR" in capsys.readouterr().err
    assert not setup.DATA.exists()


def test_offline_repair_is_atomic_and_repeat_setup_skips_network(setup, tmp_path, capsys):
    source = tmp_path / "tessdata"
    source.mkdir()
    setup.DATA.mkdir()
    target = setup.DATA / "eng.traineddata"
    target.write_bytes(b"old!")
    pack = source / target.name
    pack.write_bytes(b"bad!")
    assert setup.main(["--wheelhouse", str(tmp_path)]) == 0
    assert "eng" in capsys.readouterr().err
    assert target.read_bytes() == b"old!"
    assert not ocr_packs.available(setup.DATA)
    assert list(setup.DATA.iterdir()) == [target]
    pack.write_bytes(b"good")
    assert setup.main(["--wheelhouse", str(tmp_path)]) == 0
    assert ocr_packs.available(setup.DATA) == ["eng"]
    setup.fetch = lambda *args: pytest.fail("Unexpected download")
    assert setup.main([]) == 0
    assert not capsys.readouterr().err
    target.write_bytes(b"junk")
    assert not ocr_packs.available(setup.DATA)


@pytest.mark.parametrize("command", [[], tesseract._Bundled(Path("none"), ["eng"])])
def test_missing_ocr_keeps_detected_text_in_both_readers(command, tmp_path, monkeypatch):
    source = tmp_path / "scan.png"
    Image.new("RGB", (320, 120), "white").save(source)
    line = dict(id=1, box=[30, 20, 200, 65], text="WEST ROAD", confidence=.98)
    monkeypatch.setattr(detect, "detect_lines", lambda _: [line])
    monkeypatch.setattr(tesseract, "_command", lambda: command)
    notes = []
    expected = [(1, "WEST ROAD")]
    assert read_source(source, ocr_language="jpn", notice=notes.append) == expected
    assert read_layout(source, ocr_language="jpn", notice=notes.append)[0] == expected
    assert len(notes) == 2 and all("RapidOCR" in note for note in notes)


def test_bundled_tesseract_uses_correct_tile_order(tmp_path, monkeypatch):
    class API:
        def __init__(self, *, path, lang, psm):
            assert (path, lang, psm) == (str(tmp_path), "fra", 7)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def GetLoadedLanguages(self):
            return ["fra"]

        def SetImage(self, tile):
            assert isinstance(tile, Image.Image)

        def SetSourceResolution(self, resolution):
            assert resolution == 300

        def GetTSVText(self, i):
            text = ["Bonjour", "Merci"][i]
            return f"1\t{i + 1}\n5\t{i + 1}\t1\t1\t1\t1\t0\t0\t200\t50\t91.25\t{text}"

    monkeypatch.setitem(sys.modules, "tesserocr", SimpleNamespace(PyTessBaseAPI=API))
    cmd = tesseract._Bundled(tmp_path, ["fra"])
    monkeypatch.setattr(tesseract, "_command", lambda: cmd)
    lines = [dict(id=i, box=[30, y, 220, y + 35], text="", confidence=0)
             for i, y in enumerate([15, 65])]
    image = Image.new("RGB", (280, 140), "white")
    result = tesseract.recognize_lines(image, lines, "fra")
    assert [line["text"] for line in result] == ["Bonjour", "Merci"]
    assert all(line["confidence"] == .9125 for line in result)


@pytest.mark.parametrize("code", ["rus", "ukr"])
def test_cyrillic_accents_above_detection_survive_ocr(code, tmp_path, monkeypatch):
    image = Image.new("RGB", (200, 90), "white")
    image.paste("black", (55, 15, 67, 19))
    box = [30, 20, 175, 66]
    cmd = tesseract._Bundled(tmp_path, [code])
    monkeypatch.setattr(tesseract, "_command", lambda: cmd)

    def inspect(_, tiles, languages, psm):
        assert tiles[0].getextrema() == (0, 255)
        return "1\t1"

    monkeypatch.setattr(tesseract, "_recognize_tiles", inspect)
    line = dict(id=1, box=box, text="", confidence=0)
    result = tesseract.recognize_lines(image, [line], code)
    assert result[0]["box"] == [30, 20, 175, 66]
