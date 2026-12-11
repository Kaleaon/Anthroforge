#!/usr/bin/env python3
"""Sen head rebuild driver — generic builder on neutral_base_head_v6 + Sen's
1.3x tongue direction with lingual/occlusal containment.

Runs the shared generic builder (characters/common/build_head.py) against
base-head-v6/neutral_base_head_v6.glb with Sen's UNCHANGED batch-1 vector
(scripts/sen_vector.json) and --tongue-scale 1.3 in one Blender session,
applying Sen's 1.3x tongue direction about the posterior base followed by
lingual containment so 0/-10/-20/-30 deg poses record 0 BVH overlaps across
lips, teeth, and Tongue, and exporting sen_head.glb and sen_head.blend with
Tongue's hinge origin preserved.

Run: PYTHONDONTWRITEBYTECODE=1 HOME=/tmp/af_home xvfb-run -a blender -b \
     --threads 2 --python anthroforge-v2/characters/sen/scripts/build_sen_head.py
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEN = HERE.parent
CHARS = SEN.parent
V2 = CHARS.parent
if str(CHARS) not in sys.path:
    sys.path.insert(0, str(CHARS))

from common.build_head import build_head  # noqa: E402

DEFAULT_VECTOR = HERE / "sen_vector.json"
DEFAULT_BASE = V2 / "base-head-v6" / "neutral_base_head_v6.glb"
BUILD_DRIVER = (
    "characters/sen/scripts/build_sen_head.py — "
    "v6 generic builder (common/build_head.py) + tongue x1.3 lingual-seated step"
)


def main(argv=None):
    if argv is None:
        argv = (sys.argv[sys.argv.index("--") + 1:]
                if "--" in sys.argv else [])
    ap = argparse.ArgumentParser()
    ap.add_argument("--vector", default=str(DEFAULT_VECTOR))
    ap.add_argument("--base", default=str(DEFAULT_BASE))
    ap.add_argument("--outdir", default=str(SEN))
    ap.add_argument("--tongue-scale", type=float, default=1.3)
    A = ap.parse_args(argv)
    report = build_head(
        char="sen",
        vector=A.vector,
        base=A.base,
        outdir=A.outdir,
        tongue_scale=A.tongue_scale,
        build_driver=BUILD_DRIVER,
    )
    print("SEN HEAD REBUILD DONE (v6 builder + tongue x1.3)")
    return report


if __name__ == "__main__":
    main()
