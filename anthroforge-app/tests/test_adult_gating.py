"""Regression tests for adult anatomy gating across public bot copy and studio UIs."""

import ast
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = APP_ROOT.parent


def _extract_string_constants(path: Path) -> dict[str, str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    found[target.id] = node.value.value
    return found


def test_public_bot_copy_omits_explicit_anatomy_terms():
    bot_consts = _extract_string_constants(APP_ROOT / "telegram-miniapp" / "bot.py")
    create_consts = _extract_string_constants(APP_ROOT / "telegram-miniapp" / "create_bot.py")

    for name, text in (
        ("bot.WELCOME", bot_consts["WELCOME"]),
        ("create_bot.ABOUT_SHORT", create_consts["ABOUT_SHORT"]),
        ("create_bot.ABOUT_LONG", create_consts["ABOUT_LONG"]),
    ):
        lowered = text.lower()
        assert "sos" not in lowered, f"{name} must not advertise SoS sliders"
        assert "genital" not in lowered, f"{name} must not advertise genital sliders"
        assert "scrot" not in lowered, f"{name} must not advertise explicit anatomy"


def test_both_studios_gate_adult_controls_and_document_non_age_verification():
    for rel_path, engine_src in (
        (REPO_ROOT / "anthroforge-v2" / "anthroforge_3d_pro_v2.html", "../anthroforge-app/telegram-miniapp/studio-engine.js"),
        (APP_ROOT / "telegram-miniapp" / "index.html", "studio-engine.js"),
    ):
        html = rel_path.read_text(encoding="utf-8")
        assert 'id="chk-adult-content"' in html, f"{rel_path.name} missing adult preference toggle"
        assert "does not verify age" in html.lower(), f"{rel_path.name} missing non-age-verification helper copy"
        assert 'id="sos-controls-panel" class="hidden ' in html, f"{rel_path.name} must hide SoS slider panel by default"
        assert 'id="cat-tab-pelvis" data-cat="pelvis" class="cat-tab hidden ' in html, (
            f"{rel_path.name} must hide Pelvic/SoS category tab by default"
        )
        assert f'<script src="{engine_src}"></script>' in html, f"{rel_path.name} must load shared studio-engine.js"
    studio_engine_js = (APP_ROOT / "telegram-miniapp" / "studio-engine.js").read_text(encoding="utf-8")
    assert "GENITAL_BONE_NAMES" in studio_engine_js
    assert "includeAdultRig" in studio_engine_js
    pipeline_js = (APP_ROOT / "telegram-miniapp" / "avatar_pipeline.js").read_text(encoding="utf-8")
    assert "GENITAL_BONE_NAMES" in pipeline_js
    assert "SFW export contains genital bones" in pipeline_js
