"""Pytest wrapper for AFHistory snapshot ring, autosave, and per-tier SubD JS tests."""

import subprocess
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = APP_ROOT.parent


def test_history_and_subd_tiers_js():
    proc = subprocess.run(
        ["node", str(APP_ROOT / "tests" / "test_history_js.mjs")],
        cwd=str(APP_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"test_history_js.mjs failed (exit {proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_both_studios_wire_history_module_and_controls():
    v2_html = (REPO_ROOT / "anthroforge-v2" / "anthroforge_3d_pro_v2.html").read_text(encoding="utf-8")
    mini_html = (APP_ROOT / "telegram-miniapp" / "index.html").read_text(encoding="utf-8")

    assert '<script src="../anthroforge-app/telegram-miniapp/history.js"></script>' in v2_html
    assert '<script src="history.js"></script>' in mini_html

    studio_engine_js = (APP_ROOT / "telegram-miniapp" / "studio-engine.js").read_text(encoding="utf-8")
    assert "onStrokeCommit:" in studio_engine_js, "studio-engine.js missing sculpt stroke commit wiring"

    for name, html in [("desktop", v2_html), ("miniapp", mini_html)]:
        assert 'id="btn-undo"' in html, f"{name} missing Undo button"
        assert 'id="btn-redo"' in html, f"{name} missing Redo button"
        assert 'id="btn-clear-draft"' in html, f"{name} missing Reset Draft button"
        assert "AFHistory.createHistoryManager(" in html, f"{name} missing AFHistory wiring"

    # Mini App flushes localStorage draft right before tg.sendData(code).
    send_idx = mini_html.index("tg.sendData(code)")
    flush_idx = mini_html.rindex("flushAutosave()", 0, send_idx)
    assert send_idx - flush_idx < 400, "flushAutosave() must run immediately before tg.sendData(code)"
