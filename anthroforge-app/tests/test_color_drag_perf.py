"""Run Node + Babylon.js NullEngine regression tests for coalesced color drags."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_color_drag_perf_js() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available in PATH")
    res = subprocess.run(
        [node, str(Path(__file__).resolve().parent / "test_color_drag_perf_js.mjs")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
