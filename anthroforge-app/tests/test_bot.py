"""Unit and local Bot API tests for telegram-miniapp/bot.py."""
from __future__ import annotations

import importlib.util
import json
import os
import signal
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from core import sharecode
from core.character import Character
from core.sliders import SliderRegistry

BOT_PATH = Path(__file__).resolve().parent.parent / "telegram-miniapp" / "bot.py"


def _load_bot_module(name: str = "anthroforge_telegram_bot"):
    spec = importlib.util.spec_from_file_location(name, BOT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_web_app_data_save_reply_echoes_copyable_share_code(tmp_path, monkeypatch):
    bot = _load_bot_module("anthroforge_bot_echo_test")
    sent: list[tuple[int, str]] = []
    monkeypatch.setattr(bot, "RECEIVED", str(tmp_path))
    monkeypatch.setattr(bot, "send", lambda chat_id, text, reply_markup=None: sent.append((chat_id, text)))

    ch = Character(
        name="Bot Echo Dragon",
        sliders={"body.build.muscle": 0.75},
        species_preset={"preset": "dragon", "label": "Solar Dragon"},
        materials={"colors": {"primary": "#cc3311"}},
    )
    code = sharecode.encode(ch)

    bot.handle_update({
        "message": {
            "chat": {"id": 12345},
            "web_app_data": {"data": code},
        }
    })

    saved_file = tmp_path / f"{ch.id}.afchar.json"
    assert saved_file.is_file()
    assert len(sent) == 1
    chat_id, reply = sent[0]
    assert chat_id == 12345
    assert "Character saved!" in reply
    assert f"`{code}`" in reply
    assert len(reply) <= 4096


def _make_sample_character(cid: str = "01JBOTTEST0000000000000001") -> tuple[Character, str]:
    ch = Character(
        name="Bolt",
        id=cid,
        sliders={"body.build.muscle": 0.65, "body.belly.protrusion": 0.2},
        species_preset={"preset": "wolf"},
    )
    return ch, sharecode.encode(ch)


def _msg_update(update_id: int, chat_id: int, text: str) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "chat": {"id": chat_id, "type": "private"},
            "text": text,
        },
    }


def test_offline_import_and_timeouts_and_lazy_token(tmp_path, monkeypatch):
    bot = _load_bot_module("anthroforge_bot_import_test")
    assert bot.TOKEN is None
    assert bot.API is None
    assert bot.MAX_WORKERS == 8
    assert bot.SEND_TIMEOUT == 15
    assert bot.POLL_TIMEOUT == 15
    assert bot.POLL_HTTP_TIMEOUT <= 20

    token_file = tmp_path / "anthroforge.json"
    token_file.write_text(json.dumps({"token": "123456:TESTTOKEN"}), encoding="utf-8")
    monkeypatch.setattr(bot, "TOKEN_FILE", str(token_file))

    assert bot.api_base() == "https://api.telegram.org/bot123456:TESTTOKEN/"
    assert bot.TOKEN == "123456:TESTTOKEN"


def test_concurrent_distinct_chats_and_fifo_per_chat():
    bot = _load_bot_module("anthroforge_bot_sched_test")

    # 1. Distinct chats execute concurrently across workers.
    barrier = threading.Barrier(4, timeout=2.0)
    entered = []
    entered_lock = threading.Lock()

    def concurrent_handler(upd):
        cid = upd["message"]["chat"]["id"]
        with entered_lock:
            entered.append(cid)
        barrier.wait()

    disp = bot.ChatDispatcher(concurrent_handler, max_workers=8)
    for idx in range(4):
        disp.submit(_msg_update(100 + idx, 1000 + idx, "/start"))
    disp.shutdown(wait=True)
    assert sorted(entered) == [1000, 1001, 1002, 1003]

    # 2. Same chat_id executes in strict FIFO order without overlap.
    events = []
    active_same_chat = 0
    overlap_detected = False
    state_lock = threading.Lock()

    def fifo_handler(upd):
        nonlocal active_same_chat, overlap_detected
        uid = upd["update_id"]
        cid = upd["message"]["chat"]["id"]
        if cid == 500:
            with state_lock:
                active_same_chat += 1
                if active_same_chat > 1:
                    overlap_detected = True
                events.append(("start", uid))
            # Earlier updates take longer to expose any out-of-order execution.
            time.sleep(0.025 if uid % 2 == 0 else 0.003)
            with state_lock:
                events.append(("end", uid))
                active_same_chat -= 1

    disp2 = bot.ChatDispatcher(fifo_handler, max_workers=8)
    for uid in range(1, 7):
        disp2.submit(_msg_update(uid, 500, f"/app {uid}"))
        disp2.submit(_msg_update(100 + uid, 600 + uid, "/app"))
    disp2.shutdown(wait=True)

    assert not overlap_detected
    assert events == [
        item
        for uid in range(1, 7)
        for item in (("start", uid), ("end", uid))
    ]


def test_offset_tracker_holds_until_contiguous_earlier_updates_finish(tmp_path):
    bot = _load_bot_module("anthroforge_bot_offset_test")
    offset_file = tmp_path / ".offset"
    offset_file.write_text("2001", encoding="utf-8")

    tracker = bot.OffsetTracker(str(offset_file), initial_offset=2001)
    tracker.register(2001)
    tracker.register(2002)

    gate_2001 = threading.Event()
    started_2001 = threading.Event()
    finished_2002 = threading.Event()

    def handler(upd):
        uid = upd["update_id"]
        if uid == 2001:
            started_2001.set()
            assert gate_2001.wait(timeout=2.0)
        elif uid == 2002:
            finished_2002.set()

    disp = bot.ChatDispatcher(handler, offset_tracker=tracker, max_workers=4)
    disp.submit(_msg_update(2001, 10, "/start"))
    disp.submit(_msg_update(2002, 20, "/start"))

    assert started_2001.wait(timeout=2.0)
    assert finished_2002.wait(timeout=2.0)
    # Wait briefly for 2002's mark_done callback to run.
    deadline = time.monotonic() + 2.0
    while 2002 not in tracker._completed and time.monotonic() < deadline:
        time.sleep(0.005)

    # .offset must still hold at 2001 while 2001 is running.
    assert tracker.committed == 2001
    assert offset_file.read_text(encoding="utf-8") == "2001"

    gate_2001.set()
    disp.shutdown(wait=True)
    tracker.flush()

    assert tracker.committed == 2003
    assert offset_file.read_text(encoding="utf-8") == "2003"


def test_interrupted_update_replays_and_saves_once_on_restart(tmp_path, monkeypatch):
    bot = _load_bot_module("anthroforge_bot_replay_test")
    ch, code = _make_sample_character()
    offset_file = tmp_path / ".offset"
    offset_file.write_text("2001", encoding="utf-8")
    received_dir = tmp_path / "received"

    monkeypatch.setattr(bot, "OFFSET_FILE", str(offset_file))
    monkeypatch.setattr(bot, "RECEIVED", str(received_dir))
    monkeypatch.setattr(bot, "API", "http://127.0.0.1:1/botTEST/")

    updates_store = [_msg_update(2001, 42, code)]
    sent_messages = []

    # --- Run 1: simulate interruption during update 2001 before save ---
    stop1 = threading.Event()

    def api_run1(method, params=None, timeout=15):
        if method == "getUpdates":
            req_offset = (params or {}).get("offset", 0)
            batch = [u for u in updates_store if u["update_id"] >= req_offset]
            if not batch:
                stop1.set()
            return {"ok": True, "result": batch}
        if method == "sendMessage":
            sent_messages.append(params)
            return {"ok": True, "result": {}}
        raise AssertionError(f"unexpected method: {method}")

    def crash_handler(upd):
        stop1.set()
        raise RuntimeError("simulated interruption during update 2001")

    monkeypatch.setattr(bot, "api", api_run1)
    monkeypatch.setattr(bot, "handle_update", crash_handler)

    bot.main(stop_event=stop1, max_workers=4, register_signals=False)

    assert offset_file.read_text(encoding="utf-8") == "2001"
    assert not received_dir.exists() or list(received_dir.glob("*.afchar.json")) == []

    # --- Run 2: restart loop, replay 2001, save character once ---
    bot2 = _load_bot_module("anthroforge_bot_replay_test_2")
    monkeypatch.setattr(bot2, "OFFSET_FILE", str(offset_file))
    monkeypatch.setattr(bot2, "RECEIVED", str(received_dir))
    monkeypatch.setattr(bot2, "API", "http://127.0.0.1:1/botTEST/")

    stop2 = threading.Event()
    poll_offsets = []

    def api_run2(method, params=None, timeout=15):
        if method == "getUpdates":
            req_offset = (params or {}).get("offset", 0)
            poll_offsets.append(req_offset)
            batch = [u for u in updates_store if u["update_id"] >= req_offset]
            if not batch:
                stop2.set()
            return {"ok": True, "result": batch}
        if method == "sendMessage":
            sent_messages.append(params)
            return {"ok": True, "result": {}}
        raise AssertionError(f"unexpected method: {method}")

    monkeypatch.setattr(bot2, "api", api_run2)
    bot2.main(stop_event=stop2, max_workers=4, register_signals=False)

    assert poll_offsets[0] == 2001
    assert offset_file.read_text(encoding="utf-8") == "2002"
    saved_files = list(received_dir.glob("*.afchar.json"))
    assert len(saved_files) == 1
    assert saved_files[0].name == f"{ch.id}.afchar.json"
    loaded = Character.load(saved_files[0])
    assert loaded.id == ch.id
    assert loaded.name == "Bolt"
    assert len(sent_messages) == 1
    assert "Character saved!" in sent_messages[0]["text"]


def test_concurrent_summarise_same_character_id_atomic_and_single_registry_init(
    tmp_path, monkeypatch
):
    bot = _load_bot_module("anthroforge_bot_atomic_test")
    ch, code = _make_sample_character("01JCONCURRENT0000000000001")
    received_dir = tmp_path / "received"

    monkeypatch.setattr(bot, "RECEIVED", str(received_dir))
    monkeypatch.setattr(bot, "send", lambda chat_id, text, reply_markup=None: None)

    init_calls = 0
    init_lock = threading.Lock()
    orig_from_folder = SliderRegistry.from_folder

    def counting_from_folder(folder):
        nonlocal init_calls
        time.sleep(0.02)
        with init_lock:
            init_calls += 1
        return orig_from_folder(folder)

    monkeypatch.setattr(SliderRegistry, "from_folder", staticmethod(counting_from_folder))

    n_threads = 12
    barrier = threading.Barrier(n_threads, timeout=5.0)
    errors = []

    def worker(idx):
        try:
            barrier.wait()
            bot.summarise(code, chat_id=5000 + idx)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert errors == []
    assert init_calls == 1
    target = received_dir / f"{ch.id}.afchar.json"
    assert target.exists()
    # No leftover temporary files.
    assert list(received_dir.glob("*.tmp")) == []
    loaded = Character.load(target)
    assert loaded.id == ch.id
    assert loaded.sliders == ch.sliders


def test_sigterm_stops_polling_drains_workers_and_flushes_offset(tmp_path, monkeypatch):
    bot = _load_bot_module("anthroforge_bot_sigterm_test")
    offset_file = tmp_path / ".offset"
    offset_file.write_text("3001", encoding="utf-8")

    monkeypatch.setattr(bot, "OFFSET_FILE", str(offset_file))
    monkeypatch.setattr(bot, "API", "http://127.0.0.1:1/botTEST/")

    delivered = False
    worker_finished = threading.Event()

    def fake_api(method, params=None, timeout=15):
        nonlocal delivered
        if method == "getUpdates":
            if not delivered:
                delivered = True
                return {"ok": True, "result": [_msg_update(3001, 77, "/start")]}
            time.sleep(0.02)
            return {"ok": True, "result": []}
        if method == "sendMessage":
            # Trigger SIGTERM while worker is in flight.
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(0.05)
            worker_finished.set()
            return {"ok": True, "result": {}}
        raise AssertionError(f"unexpected method: {method}")

    monkeypatch.setattr(bot, "api", fake_api)
    prev_sigterm = signal.getsignal(signal.SIGTERM)

    bot.main(max_workers=4, register_signals=True)

    assert worker_finished.is_set()
    assert offset_file.read_text(encoding="utf-8") == "3002"
    assert signal.getsignal(signal.SIGTERM) is prev_sigterm


def test_local_bot_api_hol_isolation_and_batch_concurrency(tmp_path, monkeypatch):
    bot = _load_bot_module("anthroforge_bot_bench_test")
    offset_file = tmp_path / ".offset"
    received_dir = tmp_path / "received"

    # Build a local HTTP server mimicking Telegram Bot API.
    state_lock = threading.Lock()
    pending_updates: list[dict] = []
    send_delays: dict[int, float] = {}
    send_times: dict[int, float] = {}
    batch_dispatched_at = [0.0]
    active_sends = [0]
    max_concurrent_sends = [0]
    expected_chats = set()
    all_done = threading.Event()
    stop_event = threading.Event()

    class MockTelegramHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            form = urllib.parse.parse_qs(raw)
            method = self.path.rsplit("/", 1)[-1]

            if method == "getUpdates":
                req_offset = int(form.get("offset", ["0"])[0])
                with state_lock:
                    batch = [u for u in pending_updates if u["update_id"] >= req_offset]
                    if batch and batch_dispatched_at[0] == 0.0:
                        batch_dispatched_at[0] = time.monotonic()
                if not batch:
                    time.sleep(0.01)
                body = json.dumps({"ok": True, "result": batch}).encode("utf-8")
            elif method == "sendMessage":
                chat_id = int(form["chat_id"][0])
                with state_lock:
                    delay = send_delays.get(chat_id, 0.0)
                    active_sends[0] += 1
                    if active_sends[0] > max_concurrent_sends[0]:
                        max_concurrent_sends[0] = active_sends[0]
                try:
                    if delay > 0:
                        time.sleep(delay)
                finally:
                    now = time.monotonic()
                    with state_lock:
                        active_sends[0] -= 1
                        send_times[chat_id] = now
                        if expected_chats and expected_chats.issubset(send_times.keys()):
                            all_done.set()
                body = json.dumps({"ok": True, "result": {"message_id": 1}}).encode("utf-8")
            else:
                body = json.dumps({"ok": False}).encode("utf-8")

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class _MockTelegramServer(ThreadingHTTPServer):
        request_queue_size = 64

    server = _MockTelegramServer(("127.0.0.1", 0), MockTelegramHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        monkeypatch.setattr(bot, "OFFSET_FILE", str(offset_file))
        monkeypatch.setattr(bot, "RECEIVED", str(received_dir))
        monkeypatch.setattr(bot, "API", f"http://127.0.0.1:{port}/botTEST/")

        # --- Phase 1: 1,500 ms stall on chat 1 must not delay chats 2..6 ---
        with state_lock:
            pending_updates[:] = [
                _msg_update(4001, 1, "/start"),
                _msg_update(4002, 2, "/start"),
                _msg_update(4003, 3, "/start"),
                _msg_update(4004, 4, "/start"),
                _msg_update(4005, 5, "/start"),
                _msg_update(4006, 6, "/start"),
            ]
            send_delays.clear()
            send_delays[1] = 1.5
            send_times.clear()
            batch_dispatched_at[0] = 0.0
            expected_chats.clear()
            expected_chats.update({1, 2, 3, 4, 5, 6})
            all_done.clear()

        bot_thread = threading.Thread(
            target=bot.main,
            kwargs={"stop_event": stop_event, "max_workers": 8, "register_signals": False},
            daemon=True,
        )
        bot_thread.start()

        assert all_done.wait(timeout=5.0), "Phase 1 updates did not complete in time"
        t0 = batch_dispatched_at[0]
        independent_latencies_ms = [
            (send_times[cid] - t0) * 1000.0 for cid in (2, 3, 4, 5, 6)
        ]
        assert max(independent_latencies_ms) < 100.0, (
            f"Independent chats delayed by chat 1 stall: {independent_latencies_ms}"
        )

        # --- Phase 2: 25-update multi-chat batch across 8 workers ---
        with state_lock:
            send_delays.clear()
            send_times.clear()
            batch_dispatched_at[0] = 0.0
            max_concurrent_sends[0] = active_sends[0]
            expected_chats.clear()
            all_done.clear()
            batch2 = []
            for idx in range(25):
                cid = 100 + idx
                send_delays[cid] = 0.05
                expected_chats.add(cid)
                batch2.append(_msg_update(5001 + idx, cid, "/app"))
            pending_updates.extend(batch2)

        assert all_done.wait(timeout=5.0), "Phase 2 25-update batch did not complete in time"
        # Verify genuine concurrent worker overlap (serial execution would peak at 1)
        # while remaining bounded by max_workers=8, without relying on a brittle
        # wall-clock cutoff that flakes under 2-vCPU CI + fsync load.
        with state_lock:
            peak_concurrency = max_concurrent_sends[0]
        assert 4 <= peak_concurrency <= 8, (
            f"Expected 4..8 concurrent workers in 25-update batch, observed peak={peak_concurrency}"
        )

        stop_event.set()
        bot_thread.join(timeout=5.0)
        assert not bot_thread.is_alive()
        assert offset_file.read_text(encoding="utf-8") == "5026"
    finally:
        stop_event.set()
        server.shutdown()
        server.server_close()
