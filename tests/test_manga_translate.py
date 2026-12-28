import json

import pytest

from manga_translator.translate import Translator, atomic_write, plain_text

class FakeChat:
    model = "fake"

    def __init__(self, reply):
        self.calls = []
        self.reply = reply

    def __call__(self, system, message):
        request = json.loads(message)
        self.calls.append(request)
        answer = self.reply(request)
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)

def test_glossary_context_reordered_ids_and_repeated_source():
    replies = iter([{"lines": {"2": "Мира!", "1": "Мира?"}}, {"lines": {"1": "Да."}}])
    chat = FakeChat(lambda req: next(replies))
    tr = Translator(chat, source="ja", target="ru", glossary="ミラ = Мира", polish=False)
    assert tr.translate([(3, "ミラ\nミラ"), (6, "はい")]) == [(3, "Мира?\nМира!"), (6, "Да.")]
    first, second = chat.calls
    assert first["lines"] == {"1": "ミラ", "2": "ミラ"}
    assert first["glossary"] == "ミラ = Мира" and first["source"] == "ja"
    assert second["target"] == "ru" and first["following"] == "はい"
    assert second["previous"] == [["ミラ", "Мира?"], ["ミラ", "Мира!"]]

@pytest.mark.parametrize("bad", [
    '{"lines":{"1":"A","1":"B"}}',
    '{"lines":{"1":"A","2":"B"}}',
    '{"lines":{"1":""}}',
    '{"lines":{"1":"A"},"uncertain":["5"]}',
    '{"lines":',
])
def test_invalid_reply_retried_without_accepting_duplicates_or_extra_ids(bad):
    replies = iter([bad, {"lines": {"1": "Hola"}}])
    tr = Translator(FakeChat(lambda _: next(replies)), target="es", polish=False)
    assert tr.translate([(1, "Hi")]) == [(1, "Hola")]

def test_partial_responses_split_without_losing_ids_or_context():
    def partial(req):
        key = next(iter(req["lines"]))
        return {"lines": {key: req["lines"][key].upper()}}

    chat = FakeChat(partial)
    tr = Translator(chat, target="en", polish=False)
    assert tr.translate([(7, "first\nsecond\nlast")]) == [(7, "FIRST\nSECOND\nLAST")]
    assert chat.calls[-1]["lines"] == {"3": "last"}
    assert chat.calls[-1]["previous"][-1] == ["second", "SECOND"]

def test_missing_single_line_fails_and_is_not_cached(tmp_path):
    tr = Translator(FakeChat(lambda _: {"lines": {}}), target="en", cache=tmp_path)
    with pytest.raises(RuntimeError, match="12"):
        tr.translate([(12, "Bonjour")])
    assert not list(tmp_path.iterdir())

def test_broken_editor_preserves_draft_and_flags_all_lines():
    def edit(req):
        return {"lines": {"1": "x"} if "draft" in req else {"1": "Да!", "2": "Нет."}}

    tr = Translator(FakeChat(edit), target="ru", polish=True)
    assert tr.translate([(8, "Yes!\nNo.")]) == [(8, "Да!\nНет.")]
    assert len(tr.warnings) == 2

def test_cache_replays_warnings_and_checks_glossary_model_and_corruption(tmp_path):
    chat = FakeChat(lambda _: {"lines": {"1": "Привет!"}, "uncertain": ["1"]})

    def translate(glossary=""):
        tr = Translator(chat, target="ru", glossary=glossary, cache=tmp_path, polish=False)
        assert tr.translate([(1, "Hello")]) == [(1, "Привет!")]
        assert len(tr.warnings) == 1

    translate()
    translate()
    assert len(chat.calls) == 1
    next(tmp_path.glob("*.json")).write_text("{", encoding="utf-8")
    translate()
    translate("Ann = Анна")
    chat.model = "different"
    translate()
    assert len(chat.calls) == 4

def test_format_and_long_batch_boundaries():
    fence = chr(96) * 3
    text = f"\t{fence}code{fence}  \r\n\r\n42\n…\n" + "一二三。" * 900 + "\nShort.\n" * 50
    chat = FakeChat(lambda req: {"lines": req["lines"]})
    result = Translator(chat, target="ja", polish=False).translate([(1, text)])
    assert len(chat.calls) > 2
    assert plain_text(result) == text

def test_atomic_write_keeps_existing_line_endings(tmp_path):
    text = "Первая  \r\n\r\n\tВторая\n"
    file = tmp_path / "translation.txt"
    atomic_write(file, text)
    assert file.read_bytes() == text.encode("utf-8")
