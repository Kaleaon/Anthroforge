"""Regression tests for telegram-miniapp/bot.py and offline studio startup."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zlib

import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
BOT_PATH = APP_ROOT / "telegram-miniapp" / "bot.py"


def _load_bot_module(name: str = "af_telegram_bot_test"):
    spec = importlib.util.spec_from_file_location(name, BOT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_character(cid: str = "chr_testbot0000000000000001", name: str = "Fennec", species: str = "fennec"):
    from core.character import Character

    return Character.from_dict(
        {
            "format": "anthroforge.character",
            "version": 1,
            "id": cid,
            "name": name,
            "base": {"body": "af_body_neutral_v1", "head": "af_head_neutral_v2"},
            "sliders": {"body.build.muscle": 0.4},
            "species_preset": {"preset": species, "label": f"{species} preset"},
            "parts": [],
            "fur": {},
            "materials": {},
            "identity": {"species": species},
        }
    )


def test_bot_imports_lazily_without_token_file_and_derives_app_root(monkeypatch, tmp_path):
    missing_token = tmp_path / "does-not-exist.json"
    monkeypatch.setenv("ANTHROFORGE_TOKEN_FILE", str(missing_token))
    monkeypatch.delenv("ANTHROFORGE_BOT_TOKEN", raising=False)
    monkeypatch.delenv("ANTHROFORGE_APP_ROOT", raising=False)

    bot = _load_bot_module("af_bot_lazy_import")
    assert Path(bot.APP_ROOT).resolve() == APP_ROOT.resolve()
    assert bot._TOKEN is None
    with pytest.raises(FileNotFoundError):
        bot.api_base()


@pytest.mark.parametrize(
    "bad_id",
    [
        "../escape",
        "../../etc/passwd",
        "sub/dir",
        r"sub\dir",
        r"C:\evil",
        "/abs/path",
        ".",
        "..",
        ".hidden",
        "bad\x00id",
        "bad id with spaces",
        "<script>",
    ],
)
def test_bot_rejects_path_traversal_and_unsafe_ids(monkeypatch, tmp_path, bad_id):
    from core import sharecode

    bot = _load_bot_module("af_bot_path_traversal")
    received = tmp_path / "received"
    monkeypatch.setattr(bot, "RECEIVED", str(received))
    sent = []
    monkeypatch.setattr(bot, "send", lambda chat_id, text, reply_markup=None, parse_mode="HTML": sent.append((chat_id, text, parse_mode)))

    ch = _make_character(cid=bad_id, name="Unsafe")
    code = sharecode.encode(ch)
    bot.summarise(code, chat_id=12345)

    assert len(sent) == 1
    assert "invalid ID" in sent[0][1]
    assert not list(tmp_path.rglob("*.afchar.json"))


def test_bot_rejects_symlink_escape_in_received(monkeypatch, tmp_path):
    from core import sharecode

    bot = _load_bot_module("af_bot_symlink_escape")
    received = tmp_path / "received"
    received.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("original", encoding="utf-8")
    link = received / "chr_symlink_target.afchar.json"
    os.symlink(outside, link)

    monkeypatch.setattr(bot, "RECEIVED", str(received))
    sent = []
    monkeypatch.setattr(bot, "send", lambda chat_id, text, reply_markup=None, parse_mode="HTML": sent.append((chat_id, text)))

    ch = _make_character(cid="chr_symlink_target", name="Symlink")
    bot.summarise(sharecode.encode(ch), chat_id=99)

    assert len(sent) == 1
    assert "invalid ID" in sent[0][1]
    assert outside.read_text(encoding="utf-8") == "original"


def test_bot_send_uses_html_parse_mode_and_escapes_dynamic_values(monkeypatch, tmp_path):
    from core import sharecode

    bot = _load_bot_module("af_bot_html_escape")
    received = tmp_path / "received"
    monkeypatch.setattr(bot, "RECEIVED", str(received))

    api_calls = []

    def fake_api(method, params=None, timeout=45):
        api_calls.append((method, dict(params or {})))
        return {"ok": True}

    monkeypatch.setattr(bot, "api", fake_api)

    # Check WELCOME uses HTML tags and parse_mode="HTML"
    bot.handle_start(chat_id=42)
    assert api_calls[-1][0] == "sendMessage"
    assert api_calls[-1][1]["parse_mode"] == "HTML"
    assert "<b>AnthroForge</b>" in api_calls[-1][1]["text"]
    assert "*AnthroForge*" not in api_calls[-1][1]["text"]

    # Check summarise escapes HTML-sensitive characters and updates reopen copy
    ch = _make_character(
        cid="chr_safe_id_123",
        name="Rex <Alpha> & [Beta]_Wolf",
        species="wolf_<arctic>&co",
    )
    bot.summarise(sharecode.encode(ch), chat_id=42)
    assert api_calls[-1][0] == "sendMessage"
    params = api_calls[-1][1]
    assert params["parse_mode"] == "HTML"
    reply = params["text"]
    assert "✅ <b>Character saved!</b>" in reply
    assert "Name: Rex &lt;Alpha&gt; &amp; [Beta]_Wolf" in reply
    assert "ID: <code>chr_safe_id_123</code>" in reply
    assert "Species preset: wolf_&lt;arctic&gt;&amp;co" in reply
    assert "Import AF1- / Preset" in reply
    assert "send the AF1- code any time to re-open it" not in reply
    assert (received / "chr_safe_id_123.afchar.json").is_file()


def test_bot_maps_sharecode_errors_to_friendly_copy(monkeypatch):
    from core import sharecode

    bot = _load_bot_module("af_bot_friendly_errors")
    sent = []
    monkeypatch.setattr(bot, "send", lambda chat_id, text, reply_markup=None, parse_mode="HTML": sent.append(text))

    valid_code = sharecode.encode(_make_character())
    mid = len(valid_code) // 2
    corrupted = valid_code[:mid] + ("A" if valid_code[mid] != "A" else "B") + valid_code[mid + 1 :]

    # Valid frame with non-JSON payload (passes CRC + zlib, fails JSON parse)
    bad_json_comp = zlib.compress(b"{not-json", level=9)
    import base64
    import struct

    bad_json_frame = bad_json_comp + struct.pack(">I", zlib.crc32(bad_json_comp) & 0xFFFFFFFF)
    bad_json_code = "AF1-" + base64.urlsafe_b64encode(bad_json_frame).decode("ascii").rstrip("=")

    cases = [
        ("NOTACODE", "start with AF1-"),
        ("AF2-xxxx", "unsupported version"),
        ("AF1-", "empty"),
        ("AF1-!!!not_base64!!!", "invalid characters"),
        (corrupted, "corrupted"),
        (bad_json_code, "damaged"),
    ]
    for code, expected_substr in cases:
        sent.clear()
        bot.summarise(code, chat_id=7)
        assert len(sent) == 1
        assert expected_substr.lower() in sent[0].lower(), f"unexpected reply for {code!r}: {sent[0]!r}"
        assert "0x" not in sent[0]
        assert "zlib" not in sent[0].lower()
        assert "base64" not in sent[0].lower()


def test_offline_ui_node_smoke():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = APP_ROOT / "tests" / "test_offline_ui.mjs"
    proc = subprocess.run(
        [node, str(script)],
        cwd=str(APP_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"test_offline_ui.mjs failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
