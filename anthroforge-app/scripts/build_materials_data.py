"""Validate canonical PBR materials and fur budgets.

Checks ``library/materials/materials.json`` via :class:`core.materials.MaterialLibrary`
and ``library/fur/budgets.json`` via :class:`core.fur.FurLibrary`.
"""

from __future__ import annotations

import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from core.fur import FurLibrary
from core.materials import MaterialLibrary


def main() -> None:
    mat_lib = MaterialLibrary(APP / "library" / "materials")
    fur_lib = FurLibrary(APP / "library" / "fur")

    print(
        f"validated {len(mat_lib.material_ids())} material records + "
        f"{len(fur_lib.profile_ids())} fur profiles"
    )


if __name__ == "__main__":
    main()
