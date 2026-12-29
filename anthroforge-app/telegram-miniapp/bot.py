#!/usr/bin/env python3
"""AnthroForge bot backend — deliberately minimal.

Long-polls the dedicated AnthroForge bot (@anthroforge_bot):
- /start or /app  -> welcome + REPLY-KEYBOARD Web App button (URL from
                     app_url.txt). The keyboard button is the ONLY launch
                     from which tg.sendData() delivers web_app_data to the
                     bot — inline / menu-button launches get initData but
                     cannot sendData, so there is no inline button anymore
                     (pass 2, save-transport fix).
- web_app_data    -> an AF1- share code from the Mini App: decode it with
                     the anthroforge-app core, validate it against the
                     canonical slider registry, save the character record
                     to received/<id>.afchar.json, reply with a summary.
- a bare AF1-... text message is treated the same as web_app_data.

Token is read from ~/workspace/telegram-user/.private/bots/anthroforge.json
on each start and is never printed or logged. Stdlib only.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import heapq
import html
import json
import os
from pathlib import Path, PureWindowsPath
import re
import signal
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP_ROOT = os.environ.get("ANTHROFORGE_APP_ROOT") or os.path.dirname(HERE)
TOKEN_FILE = os.environ.get("ANTHROFORGE_TOKEN_FILE") or os.path.expanduser(
    "~/workspace/telegram-user/.private/bots/anthroforge.json"
)
RECEIVED = os.environ.get("ANTHROFORGE_RECEIVED_DIR") or os.path.join(HERE, "received")
OFFSET_FILE = os.environ.get("ANTHROFORGE_OFFSET_FILE") or os.path.join(HERE, ".offset")
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import sharecode  # noqa: E402
from core.errors import SchemaError, ShareCodeError  # noqa: E402

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

MAX_WORKERS = 8
SEND_TIMEOUT = 15
POLL_TIMEOUT = 15
POLL_HTTP_TIMEOUT = 18


def load_token():
    env_token = os.environ.get("ANTHROFORGE_BOT_TOKEN")
    if env_token:
        return env_token.strip()
    with open(TOKEN_FILE) as f:
        return json.load(f)["token"]


TOKEN = None
API = None


def api_base():
    global TOKEN, API
    if API:
        return API
    if TOKEN is None:
        TOKEN = load_token()
    API = f"https://api.telegram.org/bot{TOKEN}/"
    return API


def _atomic_write_text(path, text):
    target = os.path.abspath(path)
    parent = os.path.dirname(target)
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(target)}.",
        suffix=".tmp",
        dir=parent,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return target


def app_url():
    try:
        with open(os.path.join(HERE, "app_url.txt")) as f:
            url = f.read().strip()
            if url.startswith("https://"):
                return url
    except OSError:
        pass
    return None


def api(method, params=None, timeout=SEND_TIMEOUT):
    body = urllib.parse.urlencode({
        k: (json.dumps(v) if isinstance(v, (dict, list)) else v)
        for k, v in (params or {}).items()
    }).encode()
    req = urllib.request.Request(api_base() + method, data=body)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def send(chat_id, text, reply_markup=None, parse_mode="HTML"):
    params = {"chat_id": chat_id, "text": text}
    if parse_mode:
        params["parse_mode"] = parse_mode
    if reply_markup:
        params["reply_markup"] = reply_markup
    try:
        api("sendMessage", params, timeout=SEND_TIMEOUT)
    except Exception as exc:  # never let a reply failure kill the loop
        print(f"sendMessage failed: {exc}", flush=True)


WELCOME = (
    "🦊 <b>AnthroForge</b> — the Titan family's avatar creator.\n\n"
    "Build a furry character in the 3D studio: species presets, morph / "
    "BodySlide sliders, modular parts. When you tap <b>Save character</b> "
    "in the app, your character lands here as a portable share code.\n\n"
    "Open it with the keyboard button below — that is the launch that "
    "can save back to me. If you open the studio any other way "
    "(inline link, menu button), use <b>Copy share code</b> in the app and "
    "paste the AF1- code here instead.\n\n"
    "Commands: /app opens the creator."
)


_SLIDER_REGISTRY = None
_REGISTRY_TRIED = False
_REGISTRY_LOCK = threading.Lock()


def slider_registry():
    """Canonical slider registry, loaded once (None if unavailable).

    Validation is skipped — not faked — when the library cannot be
    loaded; the reason is printed to the backend log.
    """
    global _SLIDER_REGISTRY, _REGISTRY_TRIED
    if _REGISTRY_TRIED:
        return _SLIDER_REGISTRY
    with _REGISTRY_LOCK:
        if _REGISTRY_TRIED:
            return _SLIDER_REGISTRY
        try:
            from core.sliders import SliderRegistry
            _SLIDER_REGISTRY = SliderRegistry.from_folder(
                os.path.join(APP_ROOT, "library", "sliders"))
        except Exception as exc:  # pragma: no cover - environment failure
            print(f"slider registry unavailable, saving without validation: {exc}",
                  flush=True)
            _SLIDER_REGISTRY = None
        finally:
            _REGISTRY_TRIED = True
        return _SLIDER_REGISTRY


def handle_start(chat_id):
    url = app_url()
    markup = None
    if url:
        # Reply-keyboard web_app button: the ONLY launch from which
        # tg.sendData() delivers web_app_data to this bot. Inline and
        # menu-button launches cannot saveData back, so the inline
        # button was removed (pass 2) rather than left as a trap.
        markup = {"keyboard": [[
            {"text": "🦊 Open AnthroForge", "web_app": {"url": url}}
        ]], "resize_keyboard": True, "one_time_keyboard": False}
    text = WELCOME
    if not url:
        text += "\n\n(The studio URL is still being wired up — check back in a moment.)"
    send(chat_id, text, markup)


def safe_received_path(character_id, received_dir=None):
    """Validate character_id and return a resolved path strictly inside RECEIVED."""
    if not isinstance(character_id, str) or not character_id or "\x00" in character_id:
        raise ValueError("invalid character id")
    if not _SAFE_ID_RE.match(character_id):
        raise ValueError("character id contains unsupported characters")
    filename = f"{character_id}.afchar.json"
    windows_path = PureWindowsPath(filename)
    portable_path = Path(filename.replace("\\", "/"))
    unsafe = (
        portable_path.is_absolute()
        or windows_path.is_absolute()
        or bool(windows_path.drive)
        or ".." in portable_path.parts
        or ".." in windows_path.parts
        or len(portable_path.parts) != 1
        or len(windows_path.parts) != 1
    )
    if unsafe:
        raise ValueError("character id must be a plain filename")
    received_root = Path(received_dir or RECEIVED).resolve()
    candidate = received_root / filename
    if candidate.is_symlink():
        raise ValueError("character target cannot be a symlink")
    target = candidate.resolve()
    if not target.is_relative_to(received_root) or target.parent != received_root:
        raise ValueError("character save path escapes received directory")
    return target


def friendly_decode_error(exc):
    """Map core.sharecode / schema errors to plain, safe user copy."""
    if isinstance(exc, SchemaError):
        return "That share code doesn't contain a valid AnthroForge character record."
    msg = str(exc).lower()
    if "character size limit" in msg:
        return "That share code is too long to decode."
    if "unsupported share-code version" in msg:
        return "That share code uses an unsupported version. This bot only supports AF1- codes."
    if "must start with" in msg:
        return "That doesn't look like an AnthroForge share code (it should start with AF1-)."
    if "empty payload" in msg:
        return "That share code is empty. Copy the full AF1- code and try again."
    if "not valid base64url" in msg:
        return "That share code looks incomplete or has invalid characters. Copy the full code and try again."
    if "too short to contain a checksum" in msg or "checksum mismatch" in msg:
        return "That share code is corrupted or cut off. Copy the full code again and resend it."
    if "expands beyond" in msg:
        return "That share code is too large to safely unpack."
    if "compressed" in msg or "decompress" in msg:
        return "That share code is damaged and couldn't be unpacked. Copy it again and resend it."
    if "not valid json" in msg:
        return "That share code's character data is damaged."
    return "That share code couldn't be decoded. Make sure you copied the entire AF1- code."


def _esc(value):
    return html.escape(str(value), quote=False)


def summarise(code, chat_id):
    try:
        ch = sharecode.decode(code)
    except (ShareCodeError, SchemaError, Exception) as exc:  # decode raises named errors
        send(chat_id, f"⛔ {_esc(friendly_decode_error(exc))}")
        return
    # Pass 2: semantic validation against the canonical slider
    # registry. A record whose sliders the Core does not know cannot
    # be built, so it is NOT saved — the reply names the problem
    # instead of filing a record that fails later. (The Mini App now
    # sends canonical records, so a well-formed save passes clean.)
    registry = slider_registry()
    report = ch.validate(registry) if registry is not None else None
    if report is not None and not report.ok:
        lines = ["⛔ That character didn't validate, so it wasn't saved:"]
        lines += [f"• {_esc(err)}" for err in report.errors[:10]]
        if len(report.errors) > 10:
            lines.append(f"• …and {len(report.errors) - 10} more")
        send(chat_id, "\n".join(lines))
        return
    os.makedirs(RECEIVED, exist_ok=True)
    try:
        target = safe_received_path(ch.id, RECEIVED)
    except ValueError:
        send(chat_id, "⛔ That character has an invalid ID, so it wasn't saved.")
        return
    payload = json.dumps(ch.to_dict(), indent=2, ensure_ascii=False) + "\n"
    path = _atomic_write_text(str(target), payload)
    sliders = ch.sliders
    headline = []
    for key in ("body.build.muscle", "body.belly.protrusion",
                "body.himbo.legs_glutes", "body.himbo.arms_traps",
                "head.brow.projection"):
        if key in sliders:
            headline.append(f"{key.split('.', 1)[1]} {sliders[key]:g}")
    species = (ch.species_preset or {}).get("preset") or ch.identity.get("species") or "custom"
    lines = [
        "✅ <b>Character saved!</b>",
        f"Name: {_esc(ch.name)}",
        f"ID: <code>{_esc(ch.id)}</code>",
        f"Species preset: {_esc(species)}",
        f"Sliders set: {len(sliders)} · Parts equipped: {len(ch.parts)}",
    ]
    if headline:
        lines.append("Headline: " + _esc(" · ".join(headline)))
    if report is not None and report.warnings:
        lines.append(
            f"Note: {len(report.warnings)} slider value(s) outside their "
            "declared range — clamped when the character is built.")
    lines.append(
        f"Stored as <code>{_esc(os.path.basename(path))}</code> — "
        "to edit it again, open the studio (/app) and paste your AF1- code into "
        "<b>Import AF1- / Preset</b>."
    )
    canonical_code = code.strip()
    escaped_code = _esc(canonical_code)
    code_block = f"Share code:\n<code>{escaped_code}</code>"
    reply = "\n".join(lines)
    if len(reply) + 2 + len(code_block) <= 4096:
        send(chat_id, reply + "\n\n" + code_block)
    else:
        send(chat_id, reply)
        wrapped = f"<code>{escaped_code}</code>"
        send(chat_id, wrapped if len(wrapped) <= 4096 else escaped_code)


def handle_update(upd):
    msg = upd.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id is None:
        return
    wad = msg.get("web_app_data")
    if wad and wad.get("data"):
        summarise(wad["data"].strip(), chat_id)
        return
    text = (msg.get("text") or "").strip()
    if text.startswith("/start") or text.startswith("/app"):
        handle_start(chat_id)
    elif text.startswith("AF1-"):
        summarise(text, chat_id)
    elif text:
        send(chat_id, "Send /app to open the creator, or paste an AF1- share code and I'll save that character.")


class OffsetTracker:
    """Tracks in-flight update_ids and commits `.offset` atomically once contiguous earlier updates finish."""

    def __init__(self, offset_file, initial_offset=0):
        self._offset_file = offset_file
        self._committed = int(initial_offset)
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending = []
        self._pending_set = set()
        self._completed = set()
        self._persisted = self._committed
        self._attempted = self._committed
        self._retry_requested = 0
        self._retry_handled = 0
        self._writer_thread = None
        self._writer_closed = False
        self._writer_alive = False

    @property
    def committed(self):
        with self._lock:
            return self._committed

    def register(self, update_id):
        with self._lock:
            if update_id in self._pending_set or update_id < self._committed:
                return
            heapq.heappush(self._pending, update_id)
            self._pending_set.add(update_id)

    def mark_done(self, update_id):
        with self._lock:
            if update_id not in self._pending_set:
                return self._committed
            self._completed.add(update_id)
            return self._advance_locked()

    def flush(self):
        with self._cond:
            target = self._advance_locked()
            if not self._offset_file or self._persisted >= target or self._writer_closed:
                return target
            self._ensure_writer_locked()
            if self._attempted >= target:
                self._retry_requested += 1
                wait_retry = self._retry_requested
                self._cond.notify_all()
                self._cond.wait_for(
                    lambda: (
                        self._persisted >= target
                        or self._retry_handled >= wait_retry
                        or self._writer_closed
                        or not self._writer_alive
                    )
                )
            else:
                self._cond.notify_all()
                self._cond.wait_for(
                    lambda: (
                        self._attempted >= target
                        or self._writer_closed
                        or not self._writer_alive
                    )
                )
            return self._committed

    def close(self):
        self.flush()
        with self._cond:
            self._writer_closed = True
            self._cond.notify_all()
            thread = self._writer_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join()

    def _ensure_writer_locked(self):
        if self._writer_thread is None and not self._writer_closed and self._offset_file:
            self._writer_alive = True
            self._writer_thread = threading.Thread(
                target=self._writer_loop,
                name="offset-writer",
                daemon=True,
            )
            self._writer_thread.start()

    def _writer_loop(self):
        try:
            while True:
                with self._cond:
                    while (
                        not self._writer_closed
                        and self._committed <= self._attempted
                        and not (
                            self._retry_requested > self._retry_handled
                            and self._persisted < self._committed
                        )
                    ):
                        self._cond.wait()
                    has_work = self._committed > self._attempted or (
                        self._retry_requested > self._retry_handled
                        and self._persisted < self._committed
                    )
                    if not has_work:
                        return
                    target = self._committed
                    retry_gen = self._retry_requested
                try:
                    _atomic_write_text(self._offset_file, str(target))
                except OSError as exc:
                    print(f"offset write failed: {exc}", flush=True)
                    with self._cond:
                        if target > self._attempted:
                            self._attempted = target
                        if retry_gen > self._retry_handled:
                            self._retry_handled = retry_gen
                        self._cond.notify_all()
                else:
                    with self._cond:
                        if target > self._persisted:
                            self._persisted = target
                        if target > self._attempted:
                            self._attempted = target
                        if retry_gen > self._retry_handled:
                            self._retry_handled = retry_gen
                        self._cond.notify_all()
        finally:
            with self._cond:
                self._writer_alive = False
                self._cond.notify_all()

    def _advance_locked(self):
        advanced = False
        while self._pending and self._pending[0] in self._completed:
            uid = heapq.heappop(self._pending)
            self._pending_set.discard(uid)
            self._completed.discard(uid)
            if uid + 1 > self._committed:
                self._committed = uid + 1
                advanced = True
        if advanced and self._offset_file and not self._writer_closed:
            self._ensure_writer_locked()
            self._cond.notify_all()
        return self._committed


def _chat_key(upd):
    msg = upd.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id is not None:
        return chat_id
    return ("__no_chat__", upd.get("update_id"))


class ChatDispatcher:
    """Bounded worker pool that serializes updates per chat_id while running distinct chats concurrently."""

    def __init__(self, handler, offset_tracker=None, max_workers=MAX_WORKERS):
        self._handler = handler
        self._offset_tracker = offset_tracker
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="bot-worker",
        )
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._queues = {}
        self._active = set()
        self._in_flight = 0
        self._closed = False

    def submit(self, upd):
        key = _chat_key(upd)
        with self._lock:
            if self._closed:
                raise RuntimeError("ChatDispatcher is shut down")
            q = self._queues.get(key)
            if q is None:
                q = deque()
                self._queues[key] = q
            q.append(upd)
            self._in_flight += 1
            if key not in self._active:
                self._active.add(key)
                self._executor.submit(self._run_chat, key)

    def _run_chat(self, key):
        while True:
            with self._lock:
                q = self._queues.get(key)
                if not q:
                    self._queues.pop(key, None)
                    self._active.discard(key)
                    if self._in_flight == 0:
                        self._idle.notify_all()
                    return
                upd = q.popleft()
            uid = upd.get("update_id")
            succeeded = False
            try:
                self._handler(upd)
                succeeded = True
            except Exception as exc:
                print(f"update {uid} failed: {exc}", flush=True)
            finally:
                if succeeded and uid is not None and self._offset_tracker is not None:
                    self._offset_tracker.mark_done(uid)
                with self._lock:
                    self._in_flight -= 1
                    has_more = bool(self._queues.get(key))
                    if not has_more:
                        self._queues.pop(key, None)
                        self._active.discard(key)
                        re_submit = False
                    elif not self._closed:
                        re_submit = True
                        self._executor.submit(self._run_chat, key)
                    else:
                        re_submit = False
                    if self._in_flight == 0:
                        self._idle.notify_all()
            if not has_more or re_submit:
                return

    def shutdown(self, wait=True):
        with self._lock:
            self._closed = True
            if wait:
                self._idle.wait_for(lambda: self._in_flight == 0)
        self._executor.shutdown(wait=wait)


def _read_initial_offset(offset_file):
    try:
        with open(offset_file) as f:
            return int(f.read().strip())
    except Exception:
        return 0


def main(stop_event=None, max_workers=MAX_WORKERS, register_signals=True):
    api_base()
    if stop_event is None:
        stop_event = threading.Event()

    prev_handlers = {}
    if register_signals and threading.current_thread() is threading.main_thread():
        def _handle_stop(signum, _frame):
            stop_event.set()

        for sig in (signal.SIGTERM, signal.SIGINT):
            prev_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _handle_stop)

    poll_offset = _read_initial_offset(OFFSET_FILE)
    tracker = OffsetTracker(OFFSET_FILE, initial_offset=poll_offset)
    dispatcher = ChatDispatcher(
        handle_update,
        offset_tracker=tracker,
        max_workers=max_workers,
    )
    print("anthroforge bot backend polling…", flush=True)
    try:
        while not stop_event.is_set():
            try:
                resp = api("getUpdates", {
                    "offset": poll_offset,
                    "timeout": POLL_TIMEOUT,
                    "allowed_updates": ["message"],
                }, timeout=POLL_HTTP_TIMEOUT)
                for upd in resp.get("result", []):
                    if stop_event.is_set():
                        break
                    uid = upd["update_id"]
                    if uid + 1 > poll_offset:
                        poll_offset = uid + 1
                    tracker.register(uid)
                    dispatcher.submit(upd)
            except Exception as exc:
                if stop_event.is_set():
                    break
                print(f"poll error: {exc}", flush=True)
                stop_event.wait(5)
    finally:
        dispatcher.shutdown(wait=True)
        tracker.flush()
        tracker.close()
        for sig, prev in prev_handlers.items():
            signal.signal(sig, prev)


if __name__ == "__main__":
    main()
