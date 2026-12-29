"""Regression tests for Studio v2 precompiled Tailwind CSS, deferred Babylon.js,
and on-demand GLTF loader/serializer plugin loading."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
V2_DIR = REPO_ROOT / "anthroforge-v2"
V2_HTML = V2_DIR / "anthroforge_3d_pro_v2.html"
TAILWIND_BUILD_SCRIPT = V2_DIR / "scripts" / "build_tailwind.mjs"
TAILWIND_VENDOR_JS = V2_DIR / "lib" / "tailwind.js"


def _extract_head(html: str) -> str:
    match = re.search(r"<head\b[^>]*>([\s\S]*?)</head>", html, re.IGNORECASE)
    assert match is not None, "Studio v2 HTML is missing <head>"
    return match.group(1)


def test_studio_v2_uses_precompiled_tailwind_and_no_runtime_cdn() -> None:
    html = V2_HTML.read_text(encoding="utf-8")
    assert '<style id="tailwind-built">' in html
    assert "cdn.tailwindcss.com" not in html
    assert "lib/tailwind.js" not in html
    assert not TAILWIND_VENDOR_JS.exists(), "Unused anthroforge-v2/lib/tailwind.js should be removed"
    assert TAILWIND_BUILD_SCRIPT.exists(), "Repeatable Tailwind build script must exist"

    style_match = re.search(r'<style id="tailwind-built">([\s\S]*?)</style>', html)
    assert style_match is not None
    css = style_match.group(1)
    assert "tailwindcss v3.4.17" in css
    # Spot-check key static, dynamic, and sculpt.js utilities.
    for selector_fragment in (
        ".flex{",
        ".grid-cols-2{",
        ".grid-cols-5{",
        ".rounded-lg{",
        ".border-cyan-500\\/50{",
        ".text-amber-300{",
        ".hover\\:bg-slate-800:hover{",
    ):
        assert selector_fragment in css, f"Compiled Tailwind CSS missing {selector_fragment}"


def test_studio_v2_head_has_zero_parser_blocking_scripts() -> None:
    html = V2_HTML.read_text(encoding="utf-8")
    head = _extract_head(html)
    script_tags = re.findall(r"<script\b[^>]*>", head, re.IGNORECASE)
    assert len(script_tags) == 1, f"Expected only deferred babylon.js in <head>, found: {script_tags}"

    babylon_tag = script_tags[0]
    assert "babylon.js" in babylon_tag
    assert re.search(r"\bdefer\b", babylon_tag), f"babylon.js tag must carry defer: {babylon_tag}"
    assert "babylonjs.loaders.min.js" not in head
    assert "babylonjs.serializers.min.js" not in head


def test_studio_v2_wires_lazy_gltf_plugins_and_valid_js_syntax() -> None:
    html = V2_HTML.read_text(encoding="utf-8")
    engine_path = REPO_ROOT / "anthroforge-app" / "telegram-miniapp" / "studio-engine.js"
    engine_js = engine_path.read_text(encoding="utf-8")

    assert '<script src="../anthroforge-app/telegram-miniapp/studio-engine.js"></script>' in html
    assert "onDemandBabylonPlugins: true" in html
    assert "function ensureBabylonPlugin(" in engine_js
    assert "await ensureBabylonPlugin('loaders')" in engine_js
    assert "await ensureBabylonPlugin('serializers')" in engine_js
    assert "IsPluginForExtensionAvailable('.glb')" in engine_js
    assert "window.__lastExportReport = report;" in engine_js

    node_bin = shutil.which("node")
    if node_bin:
        engine_res = subprocess.run([node_bin, "--check", str(engine_path)], capture_output=True, text=True)
        assert engine_res.returncode == 0, f"studio-engine.js syntax check failed: {engine_res.stderr}"
        start = html.rfind("<script>") + len("<script>")
        end = html.rfind("</script>")
        assert start > len("<script>") and end > start
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as tmp:
            tmp.write(html[start:end])
            tmp.flush()
            res = subprocess.run([node_bin, "--check", tmp.name], capture_output=True, text=True)
            assert res.returncode == 0, f"Studio v2 inline JS syntax check failed: {res.stderr}"
