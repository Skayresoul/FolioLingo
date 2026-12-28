from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys

from manga_translator import desktop_worker as worker

def packet(request):
    return json.dumps(request, ensure_ascii=False).encode("utf-8") + b"\n"

def exchange(*requests):
    output = BytesIO()
    worker.serve(BytesIO(b"".join(map(packet, requests))), output)
    return [json.loads(line) for line in output.getvalue().splitlines()]

def test_subprocess_multiple_messages_unicode_eof(tmp_path):
    src = tmp_path / "章 1.txt"
    dst = tmp_path / "перевод.txt"
    src.write_bytes("初めまして！\fСтраница 2\fПривет!\r\nКак дела?".encode("utf-8-sig"))
    data = b"\xef\xbb\xbf" + packet({"op": "read", "path": src.as_uri(), "pages": "1,3"})
    data += b"{\x00}\n\xff\n"
    data += packet({"op": "save", "path": str(dst), "items": [{"number": 1, "text": "你好!\nПривет!"}]})
    process = subprocess.run(
        [sys.executable, "-X", "utf8", "-u", "-m", "manga_translator.desktop_worker"],
        cwd=Path(__file__).resolve().parents[1], input=data, capture_output=True,
        check=True, timeout=20,
    )
    replies = [json.loads(line) for line in process.stdout.decode("utf-8").splitlines()]
    assert [r["type"] for r in replies] == ["progress", "progress", "result", "error", "error", "result"]
    assert [(r["index"], r["total"]) for r in replies[:2]] == [(1, 2), (2, 2)]
    assert replies[2]["items"] == [{"number": 1, "text": "初めまして！"},
                                    {"number": 3, "text": "Привет!\r\nКак дела?"}]
    assert replies[-1] == {"type": "result", "items": [], "notes": []}
    assert dst.read_text(encoding="utf-8") == "你好!\nПривет!"

def test_bad_requests_recover_and_do_not_load_model(tmp_path):
    line = {"number": 1, "text": "Hello"}
    errors = [
        None, {"op": "unknown"}, {"op": "read", "path": 3},
        {"op": "translate", "items": [line]},
        {"op": "save", "items": []},
        {"op": "save", "items": [line, line]},
        {"op": "save", "items": [{"number": True, "text": "Hi"}]},
        {"op": "save", "items": [{"number": 2, "text": "   "}]},
        {"op": "save", "path": str(tmp_path / "unknown.dat"), "items": [line]},
    ]
    out = tmp_path / "out.txt"
    replies = exchange(*errors, {"op": "save", "path": str(out), "items": [line]})
    assert len(replies) == len(errors) + 1
    assert all(r["type"] == "error" and r["message"] for r in replies[:-1])
    assert replies[-1]["type"] == "result" and out.read_text("utf-8") == "Hello"

def test_read_routes_ocr_and_notes(monkeypatch):
    def reader(path, **kw):
        assert kw["ocr_language"] == "jpn" and kw["direction"] == "ltr"
        kw["notice"]("Стр. 2 — проверьте текст.")
        return [(2, "朝です")]

    monkeypatch.setattr(worker, "read_source", reader)
    reply, = exchange({"op": "read", "path": "test.pdf", "source": "ja", "direction": "ltr"})
    assert reply["notes"] and reply["items"] == [{"number": 2, "text": "朝です"}]
