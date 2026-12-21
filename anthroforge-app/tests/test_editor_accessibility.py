"""Run Node regression tests for editor copy hardening and accessibility."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_editor_accessibility_js():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available in PATH")
    script = Path(__file__).resolve().parent / "test_editor_accessibility.mjs"
    result = subprocess.run(
        [node, str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
