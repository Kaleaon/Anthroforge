"""Validate canonical PBR materials + fur budgets and sync Mini App PBR bundle.

Checks ``library/materials/materials.json`` via :class:`core.materials.MaterialLibrary`
and ``library/fur/budgets.json`` via :class:`core.fur.FurLibrary`, then syncs
``library/materials/studio_pbr.js`` into ``telegram-miniapp/pbr-studio.js`` so
both Studio entrypoints execute the exact same calibrated PBR + budgeted fur
runtime even when ``telegram-miniapp/`` is deployed as a standalone static root.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from core.fur import FurLibrary
from core.materials import MaterialLibrary


def main() -> None:
    mat_lib = MaterialLibrary(APP / "library" / "materials")
    fur_lib = FurLibrary(APP / "library" / "fur")

    src_js = APP / "library" / "materials" / "studio_pbr.js"
    dst_js = APP / "telegram-miniapp" / "pbr-studio.js"
    if not src_js.is_file():
        raise SystemExit(f"missing shared PBR module: {src_js}")

    shutil.copyfile(src_js, dst_js)
    print(
        f"validated {len(mat_lib.material_ids())} material records + "
        f"{len(fur_lib.profile_ids())} fur profiles; synced {dst_js.name}"
    )


if __name__ == "__main__":
    main()
