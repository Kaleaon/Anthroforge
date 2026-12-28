"""Regression tests for continuous manifold species body-plan shells."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import generate_plan_shells as gps  # noqa: E402


class PlanShellsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        data = json.loads((ROOT / "species_profiles.v1.json").read_text(encoding="utf-8"))
        cls.profiles = data["profiles"]

    def test_all_supported_plans_build_closed_outward_manifolds(self) -> None:
        built = 0
        for profile in self.profiles:
            for plan in profile["supported_plans"]:
                shell = gps.generate_plan_shell(profile, plan, sides=16, samples_per_seg=3)
                self.assertTrue(
                    shell.is_closed_manifold,
                    f"{profile['id']} [{plan}] is not a closed manifold",
                )
                self.assertGreater(
                    shell.signed_volume_m3,
                    0.01,
                    f"{profile['id']} [{plan}] has non-positive volume {shell.signed_volume_m3}",
                )
                self.assertIn("head", shell.sockets)
                self.assertIn("head", shell.landmarks)
                built += 1
        self.assertGreaterEqual(built, 16)

    def test_unsupported_plan_rejected(self) -> None:
        wolf = next(p for p in self.profiles if p["id"] == "species.canid.wolf")
        with self.assertRaises(ValueError):
            gps.generate_plan_shell(wolf, "plan.naga")

    def test_obj_export_writes_valid_vertex_and_face_counts(self) -> None:
        naga = next(p for p in self.profiles if p["id"] == "species.serpentine.naga")
        shell = gps.generate_plan_shell(naga, "plan.naga", sides=16, samples_per_seg=2)
        with tempfile.TemporaryDirectory() as td:
            out = gps.write_obj(shell, Path(td) / "naga.obj")
            lines = out.read_text(encoding="utf-8").splitlines()
        v_lines = [ln for ln in lines if ln.startswith("v ")]
        f_lines = [ln for ln in lines if ln.startswith("f ")]
        self.assertEqual(len(v_lines), len(shell.positions))
        self.assertEqual(len(f_lines), len(shell.triangles))


if __name__ == "__main__":
    unittest.main()
