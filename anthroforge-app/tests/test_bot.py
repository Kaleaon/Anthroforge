"""Tests for Telegram bot save replies echoing copyable AF1- share codes."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from core import sharecode
from core.character import Character

APP = Path(__file__).resolve().parent.parent
BOT_PATH = APP / "telegram-miniapp" / "bot.py"


def _load_bot_module():
    spec = importlib.util.spec_from_file_location("af_telegram_bot", BOT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_web_app_data_save_reply_echoes_copyable_share_code(tmp_path, monkeypatch):
    bot = _load_bot_module()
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
