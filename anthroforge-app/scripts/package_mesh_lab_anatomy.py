#!/usr/bin/env python3
"""Package single-member species-mesh-lab anatomy profiles into library/parts/."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = APP_ROOT.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core.mesh_lab_adapter import (
    load_mesh_lab_anatomy_profiles,
    package_anatomy_profile,
)

DEFAULT_PROFILES = WORKSPACE_ROOT / "anthroforge-v2" / "species-mesh-lab" / "anatomy_profiles.v1.json"
DEFAULT_OUT = APP_ROOT / "library" / "parts"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profiles",
        type=Path,
        default=DEFAULT_PROFILES,
        help="Path to species-mesh-lab anatomy_profiles.v1.json",
    )
    parser.add_argument(
        "--profile",
        default="adult_feline_modular",
        help="Anatomy profile ID to package (must be single-member)",
    )
    parser.add_argument(
        "--member-count",
        type=int,
        default=None,
        help="Optional member count override (only 1 is supported by the 36-bone rig contract)",
    )
    parser.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="Scale multiplier (0.15..8.0)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help="Destination library/parts directory",
    )
    parser.add_argument(
        "--enable-adult-content",
        action="store_true",
        help="Explicitly enable adult-only anatomy packaging (disabled by default)",
    )
    args = parser.parse_args(argv)

    profiles = load_mesh_lab_anatomy_profiles(args.profiles)
    if args.profile not in profiles:
        print(f"Unknown anatomy profile: {args.profile!r}", file=sys.stderr)
        return 1
    part_dir, manifest = package_anatomy_profile(
        profiles[args.profile],
        args.out,
        member_count=args.member_count,
        scale=args.scale,
        adult_content_enabled=args.enable_adult_content,
    )
    print(f"PACKAGED {manifest['id']} -> {part_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
