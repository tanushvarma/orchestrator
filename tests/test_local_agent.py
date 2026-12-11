import asyncio
import http.server
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, fname):
    loader = SourceFileLoader(name, str(BIN / fname))
    spec = importlib.util.spec_from_file_location(name, str(BIN / fname), loader=loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


ask_local = _load("ask_local_mod", "ask-local")
hud = _load("orch_hud_local_mod", "orch-hud")


def _server(status=200, plan=None, sse=None, finish=None, sse_delay=0.0):
    """Fake llama-server. plan: list of statuses consumed per POST (then `status`);
    sse: list of chunk dicts served as an event stream when the request asks for stream."""
    plan = list(plan or [])
    posts = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200 if self.path == "/health" else 404)
            self.end_headers()

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            posts.append(req)
            code = plan.pop(0) if plan else status
            if code == 500:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b'{"error": {"message": "Compute error."}}')
                return
            if req.get("stream") and sse is not None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    for c in sse:
                        self.wfile.write(f"data: {json.dumps(c)}\n\n".encode())
                        self.wfile.flush()
                        time.sleep(sse_delay)
                    self.wfile.write(b"data: [DONE]\n\n")
                except (BrokenPipeError, ConnectionResetError):
                    pass  # client cancelled mid-stream
                return
            body = json.dumps({"choices": [{"message": {"content": "pong"}, "finish_reason": finish}],
                               "usage": {"prompt_tokens": 11, "completion_tokens": 3}}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.posts = posts
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCAL_LLM_MODEL", raising=False)
    servers = []

    def start(status=200, **kw):
        srv = _server(status, **kw)
        servers.append(srv)
        local.srv = srv
        state = tmp_path / "local"
        for k, v in {"URL": f"http://127.0.0.1:{srv.server_port}", "STATE": state,
                     "RUNS": state / "runs", "LAST_USED": state / "last_used",
                     "PIDFILE": state / "server.pid", "LOCKFILE": state / "server.lock",
                     "LOG": state / "server.log", "MODELFILE": state / "server.model"}.items():
            monkeypatch.setattr(ask_local, k, v)
        monkeypatch.setenv("ASK_LOCAL_CALLER", "testagent")
        monkeypatch.setattr(hud, "LOCAL_RUNS_DIR", state / "runs")
        return state / "runs"

    local = start
    yield start
    for s in servers:
        s.shutdown()


def _records(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_ask_roundtrip_and_hud(local):
    runs = local()
    assert ask_local.ask("ping") == "pong"
    (f,) = list(runs.glob("*.jsonl"))
    start, end = _records(f)
    assert start["event"] == "start" and start["caller"] == "testagent"
    assert end["event"] == "end" and end["status"] == "ok"
    assert (end["prompt_tokens"], end["completion_tokens"]) == (11, 3)
    (e,) = hud.discover_local_agents()
    assert e.squad == "local" and e.status == "done" and e.tokens == 14
    assert "testagent" in e.subtitle
    assert hud._agent_card_type(e) == "local"


def test_dead_pid_without_end_is_error(local):
    runs = local()
    runs.mkdir(parents=True)
    rec = {"ts": 1.0, "event": "start", "run_id": "r1", "pid": 999999, "model": "m",
           "cwd": "/tmp/x", "caller": "c", "prompt": "hi"}
    (runs / "r1.jsonl").write_text(json.dumps(rec) + "\n")
    (e,) = hud.discover_local_agents()
    assert e.status == "error"


def test_server_500_fails_with_code_4(local):
    runs = local(status=500)
    with pytest.raises(ask_local.Fail) as ei:
        ask_local.ask("ping")
    assert ei.value.code == 4
    (f,) = list(runs.glob("*.jsonl"))
    assert _records(f)[-1]["status"] == "error"
    (e,) = hud.discover_local_agents()
    assert e.status == "error"


@pytest.fixture
def registry(tmp_path, monkeypatch):
    for n in "ab":
        (tmp_path / f"{n}.gguf").write_text("x")
    reg = tmp_path / "models.json"
    reg.write_text(json.dumps({"default": "a", "models": {
        "a": {"path": str(tmp_path / "a.gguf"), "args": "-c 1 --foo bar"},
        "b": {"path": "~/b.gguf"}}}))
    monkeypatch.setenv("LOCAL_LLM_REGISTRY", str(reg))
    monkeypatch.setenv("HOME", str(tmp_path))
    return reg


def test_registry_default_select_unknown_expanduser(registry, monkeypatch):
    name, path, args = ask_local.resolve_model()
    assert (name, args) == ("a", ["-c", "1", "--foo", "bar"])
    assert ask_local.resolve_model("b") == ("b", str(Path(os.path.expanduser("~/b.gguf"))), [])
    assert "~" not in ask_local.resolve_model("b")[1]
    monkeypatch.setenv("LOCAL_LLM_MODEL", "b")
    assert ask_local.resolve_model()[0] == "b"
    with pytest.raises(ask_local.Fail) as ei:
        ask_local.resolve_model("nope")
    assert ei.value.code == 2 and "known: a, b" in str(ei.value)


def test_ask_uses_selected_model_name(local, registry):
    runs = local()
    ask_local.MODELFILE.parent.mkdir(parents=True, exist_ok=True)
    ask_local.MODELFILE.write_text("b")
    assert ask_local.ask("ping", "b") == "pong"
    assert local.srv.posts[0]["model"] == "b"
    assert _records(next(runs.glob("*.jsonl")))[0]["model"] == "b"


def test_model_switch_when_idle_stops_and_starts(local, registry, monkeypatch):
    local()
    ask_local.STATE.mkdir(parents=True, exist_ok=True)
    ask_local.MODELFILE.write_text("a")
    calls = []
    monkeypatch.setattr(ask_local, "stop_server", lambda: calls.append("stop") or True)
    monkeypatch.setattr(ask_local, "start_server", lambda n, p, a: calls.append(("start", n)))
    ask_local.ensure_server("b")
    assert calls == ["stop", ("start", "b")]


def test_compute_error_restarts_once_then_succeeds(local, registry, monkeypatch):
    runs = local(plan=[500])
    calls = []
    monkeypatch.setattr(ask_local, "stop_server", lambda: calls.append("stop") or True)
    assert ask_local.ask("ping") == "pong"
    assert calls == ["stop"]
    (f,) = list(runs.glob("*.jsonl"))
    start, end = _records(f)
    assert end["status"] == "ok"


def test_compute_error_twice_fails_code_4(local, registry, monkeypatch):
    runs = local(plan=[500, 500])
    monkeypatch.setattr(ask_local, "stop_server", lambda: True)
    with pytest.raises(ask_local.Fail) as ei:
        ask_local.ask("ping")
    assert ei.value.code == 4
    (f,) = list(runs.glob("*.jsonl"))
    recs = _records(f)
    assert len(recs) == 2 and recs[-1]["status"] == "error"


def _reg(tmp_path, monkeypatch, **spec):
    (tmp_path / "a.gguf").write_text("x")
    reg = tmp_path / "models.json"
    reg.write_text(json.dumps({"default": "a", "models": {"a": {"path": str(tmp_path / "a.gguf"), **spec}}}))
    monkeypatch.setenv("LOCAL_LLM_REGISTRY", str(reg))
    monkeypatch.delenv("LOCAL_LLM_MAX_TOKENS", raising=False)


def test_defaults_sent_explicitly(local, tmp_path, monkeypatch):
    local()
    _reg(tmp_path, monkeypatch)
    ask_local.ask("ping")
    body = local.srv.posts[0]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["max_tokens"] == 1024


def test_registry_thinking_and_max_tokens_sent(local, tmp_path, monkeypatch):
    local()
    _reg(tmp_path, monkeypatch, thinking=True, max_tokens=77)
    ask_local.ask("ping")
    body = local.srv.posts[0]
    assert body["chat_template_kwargs"] == {"enable_thinking": True} and body["max_tokens"] == 77


def test_think_flag_overrides_registry(local, tmp_path, monkeypatch):
    local()
    _reg(tmp_path, monkeypatch, thinking=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    assert ask_local.main(["--think", "-m", "a", "ping"]) == 0
    assert ask_local.main(["-m", "a", "--think", "ping"]) == 0
    assert ask_local.main(["-m", "a", "ping"]) == 0
    flags = [p["chat_template_kwargs"]["enable_thinking"] for p in local.srv.posts]
    assert flags == [True, True, False]


def test_env_max_tokens_overrides_registry(local, tmp_path, monkeypatch):
    local()
    _reg(tmp_path, monkeypatch, max_tokens=77)
    monkeypatch.setenv("LOCAL_LLM_MAX_TOKENS", "5")
    ask_local.ask("ping")
    assert local.srv.posts[0]["max_tokens"] == 5


def test_length_finish_prints_truncation_note(local, tmp_path, monkeypatch, capsys):
    runs = local(finish="length")
    _reg(tmp_path, monkeypatch, max_tokens=9)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    assert ask_local.main(["ping"]) == 0
    cap = capsys.readouterr()
    assert "ask-local: reply truncated at 9 tokens (LOCAL_LLM_MAX_TOKENS to raise)" in cap.err
    assert cap.out.strip() == "pong"
    (f,) = list(runs.glob("*.jsonl"))
    assert _records(f)[-1]["status"] == "ok"


# ---- wait-for-in-flight model switch --------------------------------------------------

@pytest.fixture
def switchable(local, registry, monkeypatch):
    """Server 'a' loaded, stop/start stubbed, fast wait polling, a foreign in-flight run."""
    runs = local()
    runs.mkdir(parents=True)
    ask_local.MODELFILE.write_text("a")
    monkeypatch.setattr(ask_local, "WAIT_POLL_S", 0.02)
    calls = []
    monkeypatch.setattr(ask_local, "stop_server", lambda: calls.append("stop") or True)
    monkeypatch.setattr(ask_local, "start_server", lambda n, p, a: calls.append(("start", n)))
    other = subprocess.Popen(["sleep", "30"])
    rec = {"ts": 1.0, "event": "start", "run_id": "r", "pid": other.pid, "model": "a"}
    (runs / "r.jsonl").write_text(json.dumps(rec) + "\n")
    yield runs, calls, other
    other.kill()
    other.wait()


def _in_thread(fn, *a, **kw):
    box = {}

    def run():
        try:
            box["ret"] = fn(*a, **kw)
        except BaseException as e:  # noqa: BLE001
            box["err"] = e

    t = threading.Thread(target=run)
    t.start()
    return t, box


def test_model_switch_waits_for_inflight_run(switchable):
    runs, calls, other = switchable
    waits = []
    t, box = _in_thread(ask_local.ensure_server, "b", waits.append)
    time.sleep(0.3)
    assert t.is_alive() and calls == [] and waits == ["a"]  # waiting, nothing killed
    other.kill()
    other.wait()
    t.join(5)
    assert not t.is_alive() and "err" not in box
    assert calls == ["stop", ("start", "b")] and waits == ["a", None]


def test_switch_wait_can_be_cancelled(switchable):
    cancel = threading.Event()
    t, box = _in_thread(ask_local.ensure_server, "b", None, cancel)
    time.sleep(0.2)
    cancel.set()
    t.join(5)
    assert isinstance(box.get("err"), ask_local.Cancelled) and switchable[1] == []


def test_waiting_run_is_not_in_flight(switchable, monkeypatch):
    runs, _, _ = switchable
    me = os.getpid()
    other_run = {"ts": 2.0, "event": "waiting", "run_id": "w", "pid": me, "model": "b"}
    (runs / "w.jsonl").write_text(json.dumps(other_run) + "\n")
    (runs / "r.jsonl").unlink()
    assert not ask_local._busy(exclude_pid=None)  # only a waiting record: not in flight
    (runs / "w.jsonl").write_text(json.dumps({**other_run, "event": "running"}) + "\n")
    assert ask_local._busy(exclude_pid=None)


def test_run_logged_records_waiting_then_running(switchable):
    runs, calls, other = switchable
    seen = []
    t, box = _in_thread(ask_local.run_logged, "hi", "b", [{"role": "user", "content": "hi"}],
                        "chat", on_wait=seen.append)
    for _ in range(100):
        files = [f for f in runs.glob("*.jsonl") if f.name != "r.jsonl"]
        if files and "waiting" in files[0].read_text():
            break
        time.sleep(0.02)
    other.kill()
    other.wait()
    t.join(5)
    assert "err" not in box
    (f,) = [f for f in runs.glob("*.jsonl") if f.name != "r.jsonl"]
    assert [r["event"] for r in _records(f)] == ["start", "waiting", "running", "end"]
    assert seen == ["a", None]


def test_start_loads_default_or_named_model(local, registry, monkeypatch, capsys):
    local()
    calls = []
    monkeypatch.setattr(ask_local, "ensure_server", lambda n=None, w=None, c=None: calls.append(n))
    assert ask_local.main(["--start"]) == 0
    assert ask_local.main(["--start", "b"]) == 0
    assert calls == ["a", "b"]
    assert "ready model=b" in capsys.readouterr().out
    assert ask_local.main(["--start", "nope"]) == 2


def test_start_waits_for_inflight_run(switchable, capsys, monkeypatch):
    runs, calls, other = switchable
    monkeypatch.setattr(ask_local.signal, "signal", lambda *a: None)  # main() runs off-thread here
    t, box = _in_thread(ask_local.main, ["--start", "b"])
    time.sleep(0.3)
    assert t.is_alive() and calls == []
    other.kill()
    other.wait()
    t.join(5)
    assert box["ret"] == 0 and calls == ["stop", ("start", "b")]
    assert "waiting for in-flight runs on a" in capsys.readouterr().err


def test_chat_turn_logs_and_returns_usage(local, registry):
    sse = [{"choices": [{"delta": {"reasoning_content": "hmm"}}]},
           {"choices": [{"delta": {"content": "po"}}]},
           {"choices": [{"delta": {"content": "ng"}}]},
           {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 5},
            "timings": {"predicted_per_second": 12.5}}]
    runs = local(sse=sse)
    history, seen = [], []
    reply, pin, pout, tps, finish = ask_local.chat_turn(
        "a", history, "hi", True, lambda k, c: seen.append((k, c)))
    assert reply == "pong" and (pin, pout, tps) == (7, 5, 12.5)
    assert seen[0] == ("reasoning", "hmm") and seen[-1] == ("content", "ng")
    assert [m["role"] for m in history] == ["user", "assistant"]
    (f,) = list(runs.glob("*.jsonl"))
    start, end = _records(f)
    assert start["caller"] == "chat" and start["model"] == "a" and end["status"] == "ok"


# ---- Textual chat app (pilot, against the fake server) -------------------------------

SSE = [{"choices": [{"delta": {"reasoning_content": "hmm"}}]},
       {"choices": [{"delta": {"content": "po"}}]},
       {"choices": [{"delta": {"content": "ng"}}]},
       {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 5},
        "timings": {"predicted_per_second": 12.5}}]


async def _until(pilot, cond, timeout=8.0):
    for _ in range(int(timeout / 0.05)):
        if cond():
            return
        await pilot.pause(0.05)
    raise AssertionError("condition not reached")


def _app(**kw):
    return ask_local.LocalChatApp(poll_s=0.1, **kw)


def _loaded(name="a"):
    ask_local.STATE.mkdir(parents=True, exist_ok=True)
    ask_local.MODELFILE.write_text(name)


def _run(coro):
    asyncio.run(coro)


def _type(pilot, text):
    return pilot.press(*text)


def test_app_send_streams_markdown_and_logs_run(local, registry):
    runs = local(sse=SSE)
    _loaded()

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _type(pilot, "hi")
            await pilot.press("enter")
            await _until(pilot, lambda: app.history and not app.busy)
            assert app.last_reply == "pong"
            assert [m["role"] for m in app.history] == ["user", "assistant"]
            assert len(app.query(ask_local.Markdown)) == 1
            assert not app.query(ask_local.Collapsible)  # thinking off: no thinking section
            assert local.srv.posts[0]["stream"] is True
            assert local.srv.posts[0]["chat_template_kwargs"] == {"enable_thinking": False}

    _run(go())
    (f,) = list(runs.glob("*.jsonl"))
    start, end = _records(f)
    assert start["caller"] == "chat" and start["prompt"] == "hi" and end["reply"] == "pong"
    assert (end["prompt_tokens"], end["completion_tokens"]) == (7, 5)
    (e,) = hud.discover_local_agents()
    assert e.extra["caller"] == "chat" and e.status == "done"


def test_app_reset_clears_history(local, registry):
    local(sse=SSE)
    _loaded()

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _type(pilot, "hi")
            await pilot.press("enter")
            await _until(pilot, lambda: app.history and not app.busy)
            await _type(pilot, "/reset")
            await pilot.press("enter")
            await _until(pilot, lambda: not app.history)
            assert "history cleared" in app.notices[-1]

    _run(go())


def test_app_header_shows_context_usage(local, registry, monkeypatch):
    local(sse=SSE)
    _loaded()
    monkeypatch.setattr(ask_local, "server_ctx", lambda: 100)

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _until(pilot, lambda: "ctx 0/100 0%" in app.header_plain)
            await _type(pilot, "hi")
            await pilot.press("enter")
            await _until(pilot, lambda: app.history and not app.busy)
            assert "ctx 12/100 12%" in app.header_plain
            await _type(pilot, "/reset")
            await pilot.press("enter")
            await _until(pilot, lambda: "ctx 0/100 0%" in app.header_plain)

    _run(go())


def test_app_ctrl_t_toggles_thinking_and_shows_collapsible(local, registry):
    local(sse=SSE)
    _loaded()

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            assert "thinking off" in app.header_plain
            await pilot.press("ctrl+t")
            assert app.think and "thinking on" in app.header_plain
            await _type(pilot, "hi")
            await pilot.press("enter")
            await _until(pilot, lambda: app.history and not app.busy)
            assert local.srv.posts[0]["chat_template_kwargs"] == {"enable_thinking": True}
            (box,) = app.query(ask_local.Collapsible)
            assert app.last_thinking == "hmm" and box.collapsed  # collapsed once the reply began
            await pilot.press("ctrl+t")
            assert "thinking off" in app.header_plain

    _run(go())


def test_app_model_picker_switches_and_clears_history(local, registry):
    local(sse=SSE)
    _loaded()

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _type(pilot, "hi")
            await pilot.press("enter")
            await _until(pilot, lambda: app.history and not app.busy)
            await pilot.press("ctrl+o")
            await _until(pilot, lambda: isinstance(app.screen, ask_local.ModelScreen))
            await pilot.press("down", "enter")
            await _until(pilot, lambda: app.model == "b")
            assert app.history == [] and "next b" in app.header_plain
            await _type(pilot, "/model a")  # command form, no modal
            await pilot.press("enter")
            await _until(pilot, lambda: app.model == "a")

    _run(go())


def test_app_header_follows_external_model_change(local, registry):
    local(sse=SSE)
    _loaded("a")

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _type(pilot, "hi")
            await pilot.press("enter")
            await _until(pilot, lambda: app.history and not app.busy)
            # the header shows the polled server state, which lags app.busy by up to one poll
            await _until(pilot, lambda: "model a" in app.header_plain and "server ready" in app.header_plain)
            _loaded("b")  # the orchestrator swapped the model
            await _until(pilot, lambda: app.model == "b")
            await _until(pilot, lambda: "model b" in app.header_plain)
            assert app.history == [] and "switched outside this chat" in app.notices[-1]
            await _type(pilot, "again")
            await pilot.press("enter")
            await _until(pilot, lambda: app.history and not app.busy)
            assert local.srv.posts[-1]["model"] == "b"

    _run(go())


def test_app_header_shows_server_state(local, registry):
    local()

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _until(pilot, lambda: "server ready" in app.header_plain)

    _run(go())


def test_app_ctrl_c_cancels_inflight_reply(local, registry):
    runs = local(sse=SSE * 3, sse_delay=0.3)
    _loaded()

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _type(pilot, "hi")
            await pilot.press("enter")
            await _until(pilot, lambda: "po" in app.last_reply)
            await pilot.press("ctrl+c")
            await _until(pilot, lambda: not app.busy)
            assert app.is_running and app.history == []  # still up, exchange discarded
            assert "[cancelled]" in app.notices[-1]

    _run(go())
    (f,) = list(runs.glob("*.jsonl"))
    assert _records(f)[-1]["status"] == "cancelled"


def test_app_waits_for_inflight_run_before_switching(switchable):
    runs, calls, other = switchable
    local = switchable  # noqa: F841

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _type(pilot, "/model b")
            await pilot.press("enter")
            await _until(pilot, lambda: app.model == "b")
            await _type(pilot, "hi")
            await pilot.press("enter")
            await _until(pilot, lambda: app.waiting)
            assert "waiting for run" in app.header_plain and calls == []
            other.kill()
            other.wait()
            await _until(pilot, lambda: not app.busy, timeout=15)
            assert calls == ["stop", ("start", "b")]

    _run(go())


# ---- local handoff ---------------------------------------------------------
def _hd():
    return ask_local.STATE / "handoff"


def test_to_chat_writes_inbox_from_stdin_and_file(local, tmp_path, monkeypatch, capsys):
    local()
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO("brief one\nline 2\n"))
    assert ask_local.main(["--to-chat"]) == 0
    assert (_hd() / "inbox.md").read_text() == "brief one\nline 2\n"
    assert "no local chat running" in capsys.readouterr().err
    f = tmp_path / "b.md"
    f.write_text("from file")
    assert ask_local.main(["--to-chat", str(f)]) == 0
    assert (_hd() / "inbox.md").read_text() == "from file"
    assert not list(_hd().glob(".*tmp"))


def test_to_chat_empty_is_exit_2(local, monkeypatch, capsys):
    local()
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO("  \n"))
    assert ask_local.main(["--to-chat"]) == 2
    assert not (_hd() / "inbox.md").exists()


def test_to_chat_quiet_when_chat_running(local, registry, capsys):
    local(sse=SSE)
    _loaded()

    async def go():
        app = _app()
        async with app.run_test():
            assert ask_local._chat_running()
            assert ask_local.to_chat("hi") == 0
            assert "no local chat" not in capsys.readouterr().err

    _run(go())
    assert not ask_local._chat_running()


def test_chat_previews_inbox_without_sending(local, registry):
    local(sse=SSE)
    _loaded()
    _hd().mkdir(parents=True)
    (_hd() / "inbox.md").write_text("# Brief\nwhy is x?\n")

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _until(pilot, lambda: app.handoff_pending)
            inp = app.query_one("#prompt")
            assert inp.value == "" and inp.placeholder == "[handoff brief: Enter to send]"
            await _until(pilot, lambda: len(app.query(".handoff")) == 1)
            assert app.query(".handoff").first().query(ask_local.Markdown)
            assert "Enter to send, type to replace" in app.notices[-1]
            assert not (_hd() / "inbox.md").exists()
            await pilot.pause(0.3)
            assert local.srv.posts == [] and not app.busy
            # a brief arriving while the chat is open is picked up by the poll
            (_hd() / "inbox.md").write_text("second")
            await _until(pilot, lambda: len(app.query(".handoff")) == 2)

    _run(go())


def test_typing_discards_pending_handoff(local, registry):
    local(sse=SSE)
    _loaded()

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            _hd().mkdir(parents=True, exist_ok=True)
            (_hd() / "inbox.md").write_text("brief")
            await _until(pilot, lambda: app.handoff_pending)
            await _type(pilot, "hello")
            await pilot.press("enter")
            await _until(pilot, lambda: app.history and not app.busy)
            assert app.history[0]["content"] == "hello"
            assert not app.handoff_pending and "handoff discarded" in app.notices
            assert not (_hd() / "thread").exists()
            assert app.query_one("#prompt").placeholder.startswith("message")

    _run(go())


def test_reset_discards_pending_and_empty_enter_is_noop(local, registry):
    local(sse=SSE)
    _loaded()

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert local.srv.posts == [] and not app.history
            _hd().mkdir(parents=True, exist_ok=True)
            (_hd() / "inbox.md").write_text("brief")
            await _until(pilot, lambda: app.handoff_pending)
            await _type(pilot, "/reset")
            await pilot.press("enter")
            await _until(pilot, lambda: not app.handoff_pending)
            assert app.query_one("#prompt").placeholder.startswith("message")
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert local.srv.posts == [] and not (_hd() / "thread").exists()

    _run(go())


def test_send_prefill_clears_history_and_starts_thread(local, registry):
    local(sse=SSE)
    _loaded()

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _type(pilot, "private")
            await pilot.press("enter")
            await _until(pilot, lambda: app.history and not app.busy)
            assert not (_hd() / "thread").exists()
            (_hd()).mkdir(parents=True, exist_ok=True)
            (_hd() / "inbox.md").write_text("line a\nline b")
            await _until(pilot, lambda: app.handoff_pending)
            await pilot.press("enter")
            await _until(pilot, lambda: len(app.history) == 2 and not app.busy)
            assert app.history[0]["content"] == "line a\nline b"  # original, multi-line
            assert (_hd() / "thread").exists() and not app.handoff_pending
            assert (_hd() / "last_reply.md").read_text() == "pong"
            assert ask_local.last_reply() == 0

    _run(go())


def test_normal_chat_reply_writes_nothing(local, registry):
    local(sse=SSE)
    _loaded()

    async def go():
        app = _app()
        async with app.run_test() as pilot:
            await _type(pilot, "hi")
            await pilot.press("enter")
            await _until(pilot, lambda: app.history and not app.busy)

    _run(go())
    assert not (_hd() / "last_reply.md").exists() and not (_hd() / "thread").exists()


def test_reset_and_exit_end_thread(local, registry):
    local(sse=SSE)
    _loaded()

    async def go(end):
        app = _app()
        async with app.run_test() as pilot:
            _hd().mkdir(parents=True, exist_ok=True)
            (_hd() / "inbox.md").write_text("brief")
            await _until(pilot, lambda: app.handoff_pending)
            await pilot.press("enter")
            await _until(pilot, lambda: (_hd() / "last_reply.md").exists() and not app.busy)
            # user messages inside the thread keep it alive
            await _type(pilot, "more")
            await pilot.press("enter")
            await _until(pilot, lambda: len(app.history) == 4 and not app.busy)
            assert (_hd() / "thread").exists()
            if end == "reset":
                await _type(pilot, "/reset")
                await pilot.press("enter")
                await _until(pilot, lambda: not app.history)
                assert not (_hd() / "thread").exists() and not (_hd() / "last_reply.md").exists()
                (_hd() / "inbox.md").write_text("again")  # leave a live thread for exit
                await _until(pilot, lambda: app.handoff_pending)
                await pilot.press("enter")
                await _until(pilot, lambda: (_hd() / "thread").exists() and not app.busy)
            if end == "adopt":
                _loaded("b")
                await _until(pilot, lambda: app.model == "b")
                assert not (_hd() / "thread").exists() and not (_hd() / "last_reply.md").exists()
                (_hd() / "inbox.md").write_text("again")
                await _until(pilot, lambda: app.handoff_pending)
                await pilot.press("enter")
                await _until(pilot, lambda: (_hd() / "thread").exists() and not app.busy)

    for end in ("reset", "adopt", "exit"):
        _run(go(end))
        assert not (_hd() / "thread").exists() and not (_hd() / "last_reply.md").exists()


def test_last_reply_gating(local, capsys):
    local()
    assert ask_local.main(["--last-reply"]) == 4
    assert "no handoff thread" in capsys.readouterr().err
    _hd().mkdir(parents=True)
    (_hd() / "thread").write_text("1")
    assert ask_local.main(["--last-reply"]) == 4
    assert "no reply yet" in capsys.readouterr().err
    (_hd() / "last_reply.md").write_text("answer")
    assert ask_local.main(["--last-reply"]) == 0
    assert capsys.readouterr().out.strip() == "answer"
    (_hd() / "thread").unlink()  # stale reply without a thread is never shown
    assert ask_local.main(["--last-reply"]) == 4
    assert capsys.readouterr().out == ""
