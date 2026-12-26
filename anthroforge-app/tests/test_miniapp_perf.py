"""Regression tests for Telegram Mini App zero parser-blocking <head> scripts,
deferred Babylon.js core, end-of-body startup scripts, and lazy-loaded GLTF/STL modules."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
MINIAPP_DIR = APP_ROOT / "telegram-miniapp"
MINIAPP_HTML = MINIAPP_DIR / "index.html"


def _extract_head(html: str) -> str:
    match = re.search(r"<head\b[^>]*>([\s\S]*?)</head>", html, re.IGNORECASE)
    assert match is not None, "Mini App HTML is missing <head>"
    return match.group(1)


def test_miniapp_head_has_zero_parser_blocking_scripts() -> None:
    html = MINIAPP_HTML.read_text(encoding="utf-8")
    head = _extract_head(html)
    script_tags = re.findall(r"<script\b[^>]*>", head, re.IGNORECASE)
    assert len(script_tags) == 2, (
        f"Expected only deferred telegram-web-app.js and lib/babylon.js in <head>, found: {script_tags}"
    )

    for tag in script_tags:
        assert re.search(r"\b(?:defer|async)\b", tag, re.IGNORECASE), (
            f"<head> script tag must not be parser-blocking: {tag}"
        )

    assert any("telegram-web-app.js" in tag and re.search(r"\bdefer\b", tag) for tag in script_tags)
    assert any("lib/babylon.js" in tag and re.search(r"\bdefer\b", tag) for tag in script_tags)

    for forbidden_in_head in (
        "babylonjs.loaders.min.js",
        "babylonjs.serializers.min.js",
        "print_stl.js",
        "sculpt.js",
        "shellfur.js",
        "pbr_studio.js",
        "avatar_pipeline.js",
        "library_bundle.js",
        "couplings.js",
        "studio-loader.js",
    ):
        assert forbidden_in_head not in head, f"{forbidden_in_head} must not be loaded in <head>"


def test_miniapp_wires_lazy_plugins_stl_export_and_valid_js_syntax() -> None:
    html = MINIAPP_HTML.read_text(encoding="utf-8")
    engine_path = MINIAPP_DIR / "studio-engine.js"
    engine_js = engine_path.read_text(encoding="utf-8")

    assert '<script src="studio-engine.js"></script>' in html
    assert "onDemandBabylonPlugins: true" in html
    assert "localOnlyBabylonPlugins: true" in html
    assert "'lib/babylonjs.loaders.min.js'" in html
    assert "'lib/babylonjs.serializers.min.js'" in html
    assert "'print_stl.js'" in html
    assert "ensureLoaders:" in html
    assert "studio.ensureBabylonPlugin('loaders')" in html

    assert "function ensureBabylonPlugin(" in engine_js
    assert "await ensureBabylonPlugin('loaders')" in engine_js
    assert "ensureBabylonPlugin('serializers')" in engine_js
    assert "ensureBabylonPlugin('print_stl')" in engine_js
    assert "if (stlBtn && typeof AFPrintSTL !== 'undefined')" not in engine_js

    # Verify the 7 moved startup scripts remain in <body> before studio-engine.js.
    body_match = re.search(r"<body\b[^>]*>([\s\S]*?)</body>", html, re.IGNORECASE)
    assert body_match is not None
    body = body_match.group(1)
    for body_script in (
        'src="sculpt.js"',
        'src="shellfur.js"',
        'src="pbr_studio.js"',
        'src="avatar_pipeline.js"',
        'src="packs/library_bundle.js"',
        'src="couplings.js"',
        'src="studio-loader.js"',
        'src="studio-engine.js"',
    ):
        assert body_script in body, f"Expected {body_script} in <body>"

    node_bin = shutil.which("node")
    if node_bin:
        engine_res = subprocess.run([node_bin, "--check", str(engine_path)], capture_output=True, text=True)
        assert engine_res.returncode == 0, f"studio-engine.js syntax check failed: {engine_res.stderr}"
        inline_blocks = re.findall(r"<script>([\s\S]*?)</script>", html)
        assert len(inline_blocks) >= 2, "Expected Mini App inline <script> blocks"
        for idx, block in enumerate(inline_blocks):
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as tmp:
                tmp.write(block)
                tmp.flush()
                res = subprocess.run([node_bin, "--check", tmp.name], capture_output=True, text=True)
                assert res.returncode == 0, (
                    f"Mini App inline JS block #{idx} syntax check failed: {res.stderr}"
                )
