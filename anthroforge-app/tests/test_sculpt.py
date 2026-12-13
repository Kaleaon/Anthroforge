"""Shared sculpt module (AFSculpt) verification across Desktop Studio, Mini App, and Python Core.

Covers:
1. Single-source canonical ``anthroforge-app/telegram-miniapp/sculpt.js``
   (with the duplicate desktop copy removed).
2. Shared Studio wiring in ``anthroforge-v2/anthroforge_3d_pro_v2.html``,
   ``anthroforge-app/telegram-miniapp/index.html``, and
   ``anthroforge-app/telegram-miniapp/studio-engine.js``,
   including removal of duplicate ``BABYLON.Mesh.DOUBLESIDE`` loft shells.
3. Full Babylon.js NullEngine verification via ``tests/test_sculpt_js.mjs``:
   - Single-manifold welded lofts (0.0 mm +X seam separation, 0.0 mm delamination)
   - All 10 brushes (clay_strips, scrape, flatten, crease, pinch, grab, inflate,
     deflate, smooth, mask) + .sculpt_mask float weight protection + undo stack
   - Symmetric drag-delta grab (< 0.005 mm bilateral X-symmetry error, zero
     radial pinch collapse across 10 ticks, midline x = 0 guardrail)
   - Analytic skull & eyeIris orbital floors across all 6 species heads
     (ellipsoid_ratio >= 1.05 and 0 skull floor breaches across 20 deflate/scrape ticks)
   - Full facial coverage (headSnoutLoft, mandibleLoft, rhinarium, beakHook) &
     4-bone LBS bind-space pose compensation during idle animation (0.0 mm drift)
   - Mobile tick budget (< 8.0 ms p95)
4. Sparse ``identity.head_sculpt`` compatibility with ``core/vocabulary.py``,
   ``core/character.py`` validation, and ``core/sharecode.py`` (``<= 4096`` chars).
"""

import json
import subprocess
from pathlib import Path

import pytest

from core.character import Character
from core.sharecode import decode as decode_share_code, encode as encode_share_code
from core.sliders import SliderRegistry
from core.vocabulary import translate_record

TELEGRAM_SEND_DATA_LIMIT = 4096

APP_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = APP_ROOT.parent


@pytest.fixture(scope="module")
def js_sculpt_report():
    proc = subprocess.run(
        ["node", str(APP_ROOT / "tests" / "test_sculpt_js.mjs"), "--json"],
        cwd=str(APP_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"test_sculpt_js.mjs failed (exit {proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_sculpt_js_has_single_canonical_source():
    miniapp_js = (APP_ROOT / "telegram-miniapp" / "sculpt.js").read_bytes()
    duplicate_js = REPO_ROOT / "anthroforge-v2" / "lib" / "sculpt.js"
    assert len(miniapp_js) > 10_000
    assert not duplicate_js.exists(), (
        "duplicate desktop sculpt.js copy must not exist; both studios load telegram-miniapp/sculpt.js"
    )


@pytest.mark.parametrize(
    "html_path,expected_script_tag,expected_engine_tag,expected_record_tag",
    [
        (
            APP_ROOT / "telegram-miniapp" / "index.html",
            '<script src="sculpt.js"></script>',
            '<script src="studio-engine.js"></script>',
            '<script src="record.js"></script>',
        ),
        (
            REPO_ROOT / "anthroforge-v2" / "anthroforge_3d_pro_v2.html",
            '<script src="../anthroforge-app/telegram-miniapp/sculpt.js"></script>',
            '<script src="../anthroforge-app/telegram-miniapp/studio-engine.js"></script>',
            '<script src="../anthroforge-app/telegram-miniapp/record.js"></script>',
        ),
    ],
)
def test_both_studios_wire_shared_sculpt_module_and_drop_doubleside_lofts(
    html_path: Path, expected_script_tag: str, expected_engine_tag: str, expected_record_tag: str
):
    html = html_path.read_text(encoding="utf-8")
    assert expected_script_tag in html
    assert expected_engine_tag in html
    assert expected_record_tag in html
    assert 'id="sculpt-toolbar-root"' in html
    assert "AFStudio.createStudio(" in html
    assert "BABYLON.Mesh.DOUBLESIDE" not in html, (
        f"{html_path.name} must not embed inline Babylon engine DOUBLESIDE geometry"
    )

    engine_js = (APP_ROOT / "telegram-miniapp" / "studio-engine.js").read_text(encoding="utf-8")
    assert "AFSculpt.createStudioController(" in engine_js
    assert "sculptController.bindPointerHandlers()" in engine_js
    assert "sculptController.mountToolbar(" in engine_js
    assert "AFSculpt.createWeldedLoftMesh(" in engine_js
    assert "sculptController.registerPartOnAttach(" in engine_js
    assert "sculptController.finalizeHeadGeometry()" in engine_js
    assert "sculptController.captureBindPoseMatrices()" in engine_js
    record_js = (APP_ROOT / "telegram-miniapp" / "record.js").read_text(encoding="utf-8")
    assert "serializeHeadSculpt(" in record_js
    assert "deserializeHeadSculpt(" in record_js
    # Ensure createOrganicLoftMesh delegates to single-manifold AFSculpt.createWeldedLoftMesh
    # and never builds a DOUBLESIDE Ribbon shell (only thin wing patagium membranes may use DOUBLESIDE)
    loft_start = engine_js.index("function createOrganicLoftMesh(")
    loft_block = engine_js[loft_start : loft_start + 900]
    assert "AFSculpt.createWeldedLoftMesh(" in loft_block
    assert "CreateRibbon" not in loft_block
    assert "DOUBLESIDE" not in loft_block, (
        "studio-engine.js createOrganicLoftMesh still contains DOUBLESIDE double-shell ribbon geometry"
    )
    assert engine_js.count("BABYLON.Mesh.DOUBLESIDE") == 1, (
        "studio-engine.js has unexpected DOUBLESIDE usage outside dragon wing patagium"
    )
    assert "(point.x - before[k])" not in engine_js, (
        "studio-engine.js still contains legacy radial-collapse grab loop"
    )


def test_welded_single_shell_loft_metrics(js_sculpt_report):
    loft = js_sculpt_report["weldedLoft"]
    assert loft["headVertices"] == 360
    assert loft["duplicateSeamVertices"] == 0
    assert loft["longitudinalOpenSeamEdges"] == 0
    assert loft["plusXSeamGapMm"] == 0.0
    assert loft["delaminationMm"] == 0.0
    assert loft["symmetryAfterSmoothInflateMm"] < 0.005


def test_planar_structuring_and_mask_brushes(js_sculpt_report):
    brushes = js_sculpt_report["brushes"]
    assert brushes["exposedBrushes"] == [
        "clay_strips",
        "scrape",
        "flatten",
        "crease",
        "pinch",
        "grab",
        "inflate",
        "deflate",
        "smooth",
        "mask",
    ]
    for tool, delta_mm in brushes["brushDeltasMm"].items():
        assert delta_mm > 0.01, f"{tool} failed to deform mesh"
    assert brushes["maskedVerticesCount"] >= 6
    assert brushes["maxMaskedLeakMm"] == 0.0


def test_symmetric_drag_delta_grab_and_midline_guardrail(js_sculpt_report):
    grab = js_sculpt_report["grabAndSymmetry"]
    assert grab["tenTickSymmetryErrorMm"] < 0.005
    assert grab["minEdgePreservationRatio"] > 0.70
    assert grab["midlineCrossings"] == 0


def test_analytic_skull_and_eye_floors_across_all_species(js_sculpt_report):
    floors = js_sculpt_report["floors"]
    expected_heads = {
        "head_wolf",
        "head_fennec",
        "head_leopard",
        "head_dragon",
        "head_gryphon",
        "head_protogen",
    }
    assert set(floors.keys()) == expected_heads
    for head_id, metrics in floors.items():
        assert metrics["initialMinEyeRatio"] >= 1.05, head_id
        assert metrics["after20DeflateMinEyeRatio"] >= 1.05, head_id
        assert metrics["after20ScrapeMinEyeRatio"] >= 1.05, head_id
        assert metrics["skullFloorViolations"] == 0, head_id


def test_facial_submesh_coverage_and_idle_pose_compensation(js_sculpt_report):
    drift = js_sculpt_report["poseCompensationDriftMm"]
    assert set(drift.keys()) == {
        "headSnoutLoft_clay",
        "mandibleLoft_grab",
        "rhinarium_inflate",
        "beakHook_scrape",
    }
    for submesh_case, drift_mm in drift.items():
        assert drift_mm < 0.005, f"{submesh_case} drifted {drift_mm} mm during idle pose"


def test_mobile_tick_latency_and_python_core_sharecode_roundtrip(js_sculpt_report):
    perf = js_sculpt_report["performanceAndSerialization"]
    assert perf["tickP95Ms"] < 8.0

    # Decode the JS-encoded AF1- share code in Python Core and validate against SliderRegistry
    js_code = perf["shareCode"]
    assert len(js_code) <= TELEGRAM_SEND_DATA_LIMIT

    character = decode_share_code(js_code)
    assert character.to_dict(include_provenance=False) == perf["canonicalRecord"]

    registry = SliderRegistry.from_folder(APP_ROOT / "library" / "sliders")
    report = character.validate(registry)
    assert report.errors == [], report.errors

    # Verify sparse head_sculpt survived Character.to_dict() + Python encode_share_code()
    head_sculpt = character.to_dict(include_provenance=False)["identity"]["head_sculpt"]
    assert set(head_sculpt.keys()) == {"headSnoutLoft", "mandibleLoft", "rhinarium"}
    for entry in head_sculpt.values():
        assert entry["format"] == "sparse_v1"
        assert len(entry["deltas"]) == len(entry["indices"]) * 3

    py_code = encode_share_code(character)
    assert len(py_code) <= TELEGRAM_SEND_DATA_LIMIT
    assert decode_share_code(py_code).to_dict(include_provenance=False) == character.to_dict(include_provenance=False)

    # Canonical sculpted record passes through translate_record unchanged
    retranslated, warnings = translate_record(character.to_dict(include_provenance=False))
    assert retranslated == character.to_dict(include_provenance=False)
    assert warnings == []
