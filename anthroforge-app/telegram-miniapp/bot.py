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
import html
import json
import os
from pathlib import Path, PureWindowsPath
import re
import sys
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

_TOKEN = None
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def load_token():
    env_token = os.environ.get("ANTHROFORGE_BOT_TOKEN")
    if env_token:
        return env_token.strip()
    with open(TOKEN_FILE) as f:
        return json.load(f)["token"]


def api_base():
    global _TOKEN
    if _TOKEN is None:
        _TOKEN = load_token()
    return f"https://api.telegram.org/bot{_TOKEN}/"


def app_url():
    try:
        with open(os.path.join(HERE, "app_url.txt")) as f:
            url = f.read().strip()
            if url.startswith("https://"):
                return url
    except OSError:
        pass
    return None


def api(method, params=None, timeout=45):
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
        api("sendMessage", params, timeout=30)
    except Exception as exc:  # never let a reply failure kill the loop
        print(f"sendMessage failed: {exc}", flush=True)


WELCOME = (
    "🦊 <b>AnthroForge</b> — the Titan family's avatar creator.\n\n"
    "Build a furry character in the 3D studio: species presets, morph / "
    "BodySlide / SoS sliders, modular parts. When you tap <b>Save character</b> "
    "in the app, your character lands here as a portable share code.\n\n"
    "Open it with the keyboard button below — that is the launch that "
    "can save back to me. If you open the studio any other way "
    "(inline link, menu button), use <b>Copy share code</b> in the app and "
    "paste the AF1- code here instead.\n\n"
    "Commands: /app opens the creator."
)


_SLIDER_REGISTRY = None
_REGISTRY_TRIED = False


def slider_registry():
    """Canonical slider registry, loaded once (None if unavailable).

    Validation is skipped — not faked — when the library cannot be
    loaded; the reason is printed to the backend log.
    """
    global _SLIDER_REGISTRY, _REGISTRY_TRIED
    if _REGISTRY_TRIED:
        return _SLIDER_REGISTRY
    _REGISTRY_TRIED = True
    try:
        from core.sliders import SliderRegistry
        _SLIDER_REGISTRY = SliderRegistry.from_folder(
            os.path.join(APP_ROOT, "library", "sliders"))
    except Exception as exc:  # pragma: no cover - environment failure
        print(f"slider registry unavailable, saving without validation: {exc}",
              flush=True)
        _SLIDER_REGISTRY = None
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
    path = ch.save(str(target))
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
    send(chat_id, "\n".join(lines))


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


def main():
    offset = 0
    try:
        offset = int(open(OFFSET_FILE).read().strip())
    except Exception:
        offset = 0
    print("anthroforge bot backend polling…", flush=True)
    while True:
        try:
            resp = api("getUpdates", {
                "offset": offset, "timeout": 30,
                "allowed_updates": ["message"],
            }, timeout=45)
            for upd in resp.get("result", []):
                offset = upd["update_id"] + 1
                try:
                    with open(OFFSET_FILE, "w") as f:
                        f.write(str(offset))
                except OSError:
                    pass
                handle_update(upd)
        except Exception as exc:
            print(f"poll error: {exc}", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
