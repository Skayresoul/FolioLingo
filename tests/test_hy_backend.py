import json
from unittest.mock import MagicMock, Mock

import pytest

from manga_translator import backend
from manga_translator.translate import Translator

ensure_ready = backend.LocalChat.ensure_ready


@pytest.fixture(autouse=True)
def local_backend(monkeypatch):
    monkeypatch.delenv("MANGA_BASE_URL", raising=False)
    monkeypatch.delenv("MANGA_MODEL", raising=False)
    monkeypatch.delenv("FOLIOLINGO_CPU_ONLY", raising=False)
    monkeypatch.setattr(backend, "WINDOWS", True)
    for name in ("_local", "_port", "_token"):
        monkeypatch.setattr(backend, name, None)
    monkeypatch.setattr(backend, "_using_cuda", False)
    monkeypatch.setattr(backend, "_cuda_failed", False)
    monkeypatch.setattr(backend, "_next_request", 0)
    monkeypatch.setattr(backend, "time", Mock(monotonic=Mock(return_value=0)))
    monkeypatch.setattr(backend.LocalChat, "ensure_ready", lambda self: None)
    monkeypatch.setattr(backend.requests, "Session", Mock)


@pytest.mark.parametrize("windows,missing_cuda_file,cpu_only,gpu", [
    (True, None, None, True),
    (True, "llama-server.exe", None, False),
    (True, "ggml-cuda.dll", None, False),
    (True, None, "1", False),
    (True, None, "", False),
    (False, None, None, False),
])
def test_server_launch(monkeypatch, windows, missing_cuda_file, cpu_only, gpu):
    monkeypatch.setattr(backend, "WINDOWS", windows)
    monkeypatch.setenv("LLAMA_ARG_N_GPU_LAYERS", "1")
    if cpu_only is not None:
        monkeypatch.setenv("FOLIOLINGO_CPU_ONLY", cpu_only)
    monkeypatch.setattr(backend.Path, "is_file",
                        lambda p: p.parent.name != "llama-cuda" or p.name != missing_cuda_file)
    monkeypatch.setattr(backend.socket, "socket", MagicMock())
    monkeypatch.setattr(backend.subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x4000, raising=False)
    launch = Mock()
    monkeypatch.setattr(backend.subprocess, "Popen", launch)
    backend._start_local()
    args, kwargs = launch.call_args.args[0], launch.call_args.kwargs
    folder = backend.ROOT / "bin" / ("llama-cuda" if gpu else "llama")
    assert kwargs["cwd"] == folder
    assert args[0] == str(folder / ("llama-server.exe" if windows else "llama-server"))
    assert kwargs["env"]["LLAMA_API_KEY"] == backend._token and backend._token not in args
    assert "LLAMA_ARG_N_GPU_LAYERS" not in kwargs["env"]
    assert "--offline" in args and "--no-webui" in args
    model = "Hy-MT3-7B-Q4_K_M.gguf" if windows else "translation.gguf"
    options = {"-m": str(backend.ROOT / "models" / model), "--host": "127.0.0.1",
               "-np": "1", "-c": "4096" if windows else "8192"}
    if windows:
        assert kwargs["creationflags"] & 0x4000
        options.update({"-ngl": "auto" if gpu else "0", "--cache-ram": "256", "-t": "3", "-tb": "3", "--prio": "-1",
                        "--poll": "0", "--poll-batch": "0", "-fa": "on", "-b": "256",
                        "-ub": "128", "--reasoning": "off", "--chat-template-kwargs": '{"enable_thinking":false}'})
    else:
        assert "-ngl" not in args and "--prio" not in args
    for option, value in options.items():
        assert args[args.index(option) + 1] == value


def reply(text):
    response = Mock(status_code=200)
    response.json.return_value = {"choices": [{"message": {"content": text}}]}
    return response


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr(backend.LocalChat, "ensure_ready", ensure_ready)
    monkeypatch.setattr(backend.Path, "is_file", lambda p: True)
    monkeypatch.setattr(backend.subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x4000, raising=False)
    sockets = MagicMock()
    sockets.return_value.__enter__.return_value.getsockname.side_effect = [
        ("127.0.0.1", 51001), ("127.0.0.1", 51002)]
    monkeypatch.setattr(backend.socket, "socket", sockets)
    gpu, cpu = Mock(), Mock()
    gpu.poll.return_value = cpu.poll.return_value = None
    launch = Mock(side_effect=[gpu, cpu])
    monkeypatch.setattr(backend.subprocess, "Popen", launch)
    chat = backend.LocalChat()
    chat.session.headers = {}
    chat.session.get.return_value.status_code = 200
    chat.session.get.return_value.json.return_value = {"data": [{"id": "foliolingo"}]}
    return chat, launch, gpu, cpu


@pytest.mark.parametrize("failure", ["spawn", "exit", "exit_after_probe", "timeout"])
def test_cuda_startup_failure_retries_on_cpu_once(engine, failure):
    chat, launch, gpu, cpu = engine
    if failure == "spawn":
        launch.side_effect = [OSError("missing driver"), cpu]
    elif failure == "exit":
        gpu.poll.return_value = 1
    elif failure == "exit_after_probe":
        gpu.poll.side_effect = [None, 1, 1]
    else:
        backend.time.monotonic.side_effect = [0, 181, 181, 182]
    chat.ensure_ready()
    assert [call.kwargs["cwd"].name for call in launch.call_args_list] == ["llama-cuda", "llama"]
    assert backend._local is cpu and not backend._using_cuda and chat.ready
    assert chat.endpoint == "http://127.0.0.1:51002/v1"
    assert chat.session.headers["Authorization"] == "Bearer " + launch.call_args.kwargs["env"]["LLAMA_API_KEY"]
    if failure == "timeout":
        gpu.terminate.assert_called_once()
        gpu.wait.assert_called_once()


def test_cuda_exited_between_requests_uses_cpu(engine):
    chat, launch, gpu, cpu = engine
    chat.ensure_ready()
    gpu.poll.return_value = 1
    chat.ensure_ready()
    assert launch.call_count == 2 and backend._local is cpu
    assert launch.call_args.kwargs["cwd"].name == "llama"
    gpu.terminate.assert_not_called()


def test_cpu_only_failure_is_final(engine, monkeypatch):
    chat, launch, child, _ = engine
    monkeypatch.setenv("FOLIOLINGO_CPU_ONLY", "1")
    chat.session.post.side_effect = backend.requests.Timeout()
    with pytest.raises(RuntimeError, match="локальной модели"):
        chat("", '{"target":"ru","lines":{"1":"Yes"}}')
    assert chat.session.post.call_count == launch.call_count == 1
    assert launch.call_args.kwargs["cwd"].name == "llama"
    assert backend._local is None
    child.wait.assert_called_once()


def test_failed_cpu_startup_reaps_both_children(engine):
    chat, launch, gpu, cpu = engine
    chat.session.get.return_value.status_code = 500
    gpu.wait.side_effect = [backend.subprocess.TimeoutExpired("fake", 10), 1]
    with pytest.raises(RuntimeError, match="HTTP 500"):
        chat.ensure_ready()
    assert launch.call_count == 2 and not chat.ready
    gpu.kill.assert_called_once()
    assert gpu.wait.call_count == 2
    cpu.terminate.assert_called_once()
    cpu.wait.assert_called_once()
    assert backend._local is backend._port is backend._token is None


def test_disconnected_cuda_replays_once_and_refreshes_other_sessions(engine):
    chat, launch, gpu, cpu = engine
    chat.ensure_ready()
    old_token = backend._token
    other = backend.LocalChat()
    other.session.headers = chat.session.headers.copy()
    other.session.get = chat.session.get
    other.ready = True
    chat.session.post.side_effect = [backend.requests.ConnectionError(), reply('{"1":"Да"}')]
    result = chat("", '{"target":"ru","lines":{"1":"Yes"}}')
    assert json.loads(result)["lines"] == {"1": "Да"}
    assert launch.call_count == 2 and backend._local is cpu
    gpu.terminate.assert_called_once()
    gpu.wait.assert_called_once()
    first, second = chat.session.post.call_args_list
    assert ":51001/" in first.args[0] and ":51002/" in second.args[0]
    assert first.kwargs["json"] == second.kwargs["json"]
    assert backend._token != old_token
    other.ensure_ready()
    assert other.session.headers == chat.session.headers
    assert other.endpoint == chat.endpoint and launch.call_count == 2


def test_disconnected_cpu_after_cuda_is_final(engine):
    chat, launch, gpu, cpu = engine
    chat.session.post.side_effect = backend.requests.exceptions.ChunkedEncodingError()
    with pytest.raises(RuntimeError, match="локальной модели"):
        chat("", '{"target":"ru","lines":{"1":"Yes"}}')
    assert chat.session.post.call_count == launch.call_count == 2
    assert not chat.ready and backend._local is None
    gpu.wait.assert_called_once()
    cpu.wait.assert_called_once()


def test_explicit_endpoint_failure_never_stops_a_shared_engine(engine):
    shared, launch, gpu, _ = engine
    shared.ensure_ready()
    other = backend.LocalChat(url="http://localhost:9000/v1")
    other.ready = True
    other.session.post.side_effect = backend.requests.Timeout()
    with pytest.raises(RuntimeError, match="локальной модели"):
        other("", "Hello")
    assert other.session.post.call_count == launch.call_count == 1
    assert backend._local is gpu
    gpu.terminate.assert_not_called()


def test_hy_flat_request_preserves_ids_and_wraps_reply():
    chat = backend.LocalChat()
    assert chat.cache_id == "Hy-MT3-7B-Q4_K_M"
    lines = {"1": "It's on me this time.", "2": "You said that last time.",
             "3": "Yeah. And you paid.", "4": "…You're unbelievable."}
    translated = {"1": "Плачу я.", "2": "Ты и в прошлый раз так говорил.", "3": "А заплатил ты.", "4": "Ну ты даёшь…"}
    chat.session.post.return_value = reply(json.dumps(translated))
    result = chat("nested JSON rules", json.dumps({"target": "ru", "lines": lines}))
    assert json.loads(result) == {"lines": translated, "uncertain": []}
    payload = chat.session.post.call_args.kwargs["json"]
    assert payload["max_tokens"] == 463
    assert (payload["seed"], payload["temperature"], payload["top_k"], payload["top_p"],
            payload["repeat_penalty"]) == (42, 0.7, 20, 0.6, 1.05)
    [message] = payload["messages"]
    assert message["role"] == "user" and "into Russian" in message["content"]
    assert json.loads(message["content"].split("### Source Data\n")[1]) == lines
    schema = payload["response_format"]["json_schema"]["schema"]
    assert schema["required"] == list(lines) == list(schema["properties"])
    assert schema["additionalProperties"] is False


def test_hy_polish_and_context():
    chat = backend.LocalChat()
    chat.session.post.side_effect = [reply('{"1":"Mira"}'), reply('{"1":"Mira!"}'),
                                     reply('{"1":"Sim"}'), reply('{"1":"Sim!"}')]
    translator = Translator(chat, source="ja", target="pt-BR", glossary="ミラ = Mira")
    assert translator.translate([(1, "ミラ"), (2, "はい")]) == [(1, "Mira!"), (2, "Sim!")]
    prompts = [call.kwargs["json"]["messages"][0]["content"] for call in chat.session.post.call_args_list]
    assert all("from Japanese into Brazilian Portuguese" in prompt for prompt in prompts)
    assert all("ミラ = Mira" in prompt for prompt in prompts)
    assert '"following":"はい"' in prompts[0] and '"previous":[["ミラ","Mira!"]]' in prompts[2]
    assert '"draft"' not in prompts[0] and '"draft":{"1":"Mira"}' in prompts[1]
    assert "Proofread" in prompts[1]


def test_hy_limits_retries_and_recovers_in_smaller_batches():
    chat = backend.LocalChat()
    chat.session.post.side_effect = [Mock(status_code=400, text="exceeds the available context size"),
                                     reply('{"1":"X","1":"Y","2":"Z"}'), reply('{"1":"Да"}'), reply('{"2":"Нет"}')]
    translator = Translator(chat, target="ru", polish=False)
    assert translator.translate([(1, "Yes\nNo")]) == [(1, "Да\nНет")]
    assert chat.session.post.call_count == 4


def test_pause_between_requests_is_shared_and_capped():
    clients = [backend.LocalChat(), backend.LocalChat()]
    payload = json.dumps({"target": "zh-Hant", "lines": {"8": "Hello"}})
    backend.time.monotonic.side_effect = [0, 0, 1, 1, 2.5, 7, 7, 10, 11]

    def post(*args, **kwargs):
        assert backend._hy_queue.locked()
        assert "Traditional Chinese" in kwargs["json"]["messages"][0]["content"]
        return reply('{"8":"你好"}')

    clients[0].session.post.side_effect = post
    clients[1].session.post.side_effect = post
    for client in [*clients, clients[0]]:
        client("", payload)
    assert [call.args[0] for call in backend.time.sleep.call_args_list] == [1.5, 3]


@pytest.mark.parametrize("options", [{"autostart": False}, {"url": "http://localhost:9000/v1"},
                                     {"model": "custom"}, {}])
def test_legacy_contract_for_explicit_endpoints_and_non_windows(monkeypatch, options):
    if not options:
        monkeypatch.setattr(backend, "WINDOWS", False)
    chat = backend.LocalChat(**options)
    assert chat.cache_id == (chat.model if options else "Qwen3-4B-Instruct-2507-Q4_K_M")
    answer = '{"lines":{"8":"Oui"},"uncertain":["8"]}'
    chat.session.post.return_value = reply(answer)
    request = '{"lines":{"8":"Yes"},"target":"fr"}'
    assert chat("system", request) == answer
    payload = chat.session.post.call_args.kwargs["json"]
    assert payload["messages"] == [{"role": "system", "content": "system"}, {"role": "user", "content": request}]
    assert payload["response_format"] == ({"type": "json_object"} if options else backend._response_format(request))
    backend.time.monotonic.assert_not_called()
