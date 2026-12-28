#!/usr/bin/env python3
"""Build static per-base web morph GLB + JSON registry bundles.

Emits ``<base_id>.morphs.glb`` and ``<base_id>.registry.json`` into
``anthroforge-app/telegram-miniapp/web-bundles/`` and validates each GLB
through ``anthroforge-v2/qa-gauntlet/validate_glb.py``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
sys.path.insert(0, str(APP))

from core.build import Library, build_web_bundle, run_qa_gauntlet  # noqa: E402

DEFAULT_OUT = APP / "telegram-miniapp" / "web-bundles"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--base",
        action="append",
        dest="bases",
        help="base id(s) to bundle (default: makehuman_hm08, makehuman_hm08_masculine)",
    )
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="output directory")
    ap.add_argument("--no-qa", action="store_true", help="skip QA gauntlet validation")
    args = ap.parse_args()

    bases = args.bases or ["makehuman_hm08", "makehuman_hm08_masculine"]
    lib = Library.load(APP / "library")
    out_dir = Path(args.out)

    for base_id in bases:
        res = build_web_bundle(base_id, lib, out_dir, workspace_root=WS)
        qa = None if args.no_qa else run_qa_gauntlet(res["glb_path"])
        qa_msg = ""
        if qa is not None:
            st = qa.get("status") or {}
            morph_st = st.get("morphs")
            uv_st = st.get("uvs")
            tan_st = st.get("tangents")
            parses = qa.get("parses")
            qa_msg = (
                f", qa parses={parses}, status.morphs={morph_st}, "
                f"status.uvs={uv_st}, status.tangents={tan_st}, blocked={qa.get('blocked')}"
            )
            if not parses or morph_st != "ok" or uv_st != "ok" or tan_st != "ok" or qa.get("blocked"):
                raise SystemExit(
                    f"web bundle {base_id!r} failed QA gauntlet: {qa}"
                )
        size_kb = Path(res["glb_path"]).stat().st_size / 1024.0
        print(
            f"ok  {res['base_id']}: {res['target_count']} targets "
            f"({res['instanced_slider_count']} sliders), {size_kb:.1f} KB{qa_msg}"
        )


if __name__ == "__main__":
    main()
