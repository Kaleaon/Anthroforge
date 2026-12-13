"""FACS expression evaluation engine — emotion masters, species channel gains,
soft couplings, and resting baseline clamps.

Implements the normative composition pipeline from
``anthroforge-v2/expression-system.md`` (§1.3, §2, §3, §4):

    final = shape_spec_vector                       (resting anatomy, head.*)
          + sum(master_intensity * master_weights)  (species channel gains, §4)
          + user fine-slider offsets                (expr.*)
          -> soft couplings                         (jaw-lip fade, felid flehmen)
          -> baseline & range clamps                (brow.scowl + brow.lower <= 100,
                                                     species ceilings, [min, max])
          + blink curve value                       (expr.lid.blink, animation tier)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Canonical 24 FACS fine sliders grouped by anatomical channel (§4)
EXPR_CHANNELS: dict[str, str] = {
    # Brow (3)
    "expr.brow.inner_raise": "brow",
    "expr.brow.outer_raise": "brow",
    "expr.brow.lower": "brow",
    # Lids & cheeks (4)
    "expr.lid.raise": "lids",
    "expr.lid.tighten": "lids",
    "expr.cheek.raise": "lids",
    "expr.lid.blink": "lids",
    # Nose & muzzle (3)
    "expr.nose.wrinkle": "snarl",
    "expr.lip.lift": "snarl",
    "expr.muzzle.whisker_pad": "whisker",
    # Lips & mouth (7)
    "expr.lip.corner_pull": "lips",
    "expr.lip.corner_depress": "lips",
    "expr.lip.pucker": "lips",
    "expr.lip.tighten": "lips",
    "expr.lip.stretch": "lips",
    "expr.chin.raise": "lips",
    "expr.lip.lower_depress": "lips",
    # Jaw (3) — rigid pose records
    "expr.jaw.open": "jaw",
    "expr.jaw.shift": "jaw",
    "expr.jaw.protrude": "jaw",
    # Ears (4) — pose + pinna-base fold
    "expr.ear.forward": "ears",
    "expr.ear.back": "ears",
    "expr.ear.flatten": "ears",
    "expr.ear.swivel": "ears",
}

FINE_EXPRESSION_IDS: tuple[str, ...] = tuple(EXPR_CHANNELS.keys())

# 7 emotion masters + 1 shipped variant (Threat defensive) (§3.1–§3.7)
MASTER_VECTORS: dict[str, dict[str, float]] = {
    "expr.master.happy": {
        "expr.cheek.raise": 0.80,
        "expr.lip.corner_pull": 0.75,
        "expr.lid.tighten": 0.25,
        "expr.ear.forward": 0.45,
        "expr.muzzle.whisker_pad": 0.35,
        "expr.jaw.open": 0.15,
        "expr.brow.inner_raise": 0.10,
    },
    "expr.master.angry": {
        "expr.brow.lower": 0.90,
        "expr.lid.tighten": 0.70,
        "expr.lid.raise": 0.30,
        "expr.lip.tighten": 0.65,
        "expr.nose.wrinkle": 0.35,
        "expr.jaw.protrude": 0.25,
        "expr.ear.back": 0.30,
        "expr.lip.corner_depress": 0.20,
    },
    "expr.master.threat": {
        "expr.lip.lift": 0.90,
        "expr.nose.wrinkle": 0.75,
        "expr.lid.raise": 0.55,
        "expr.lid.tighten": 0.45,
        "expr.brow.lower": 0.55,
        "expr.ear.forward": 0.60,
        "expr.jaw.protrude": 0.30,
        "expr.lip.lower_depress": 0.20,
    },
    "expr.master.threat_defensive": {
        "expr.lip.lift": 0.90,
        "expr.nose.wrinkle": 0.75,
        "expr.lid.raise": 0.55,
        "expr.lid.tighten": 0.45,
        "expr.brow.lower": 0.55,
        "expr.ear.flatten": 0.70,
        "expr.lip.corner_pull": 0.35,
        "expr.jaw.open": 0.25,
        "expr.jaw.protrude": 0.30,
        "expr.lip.lower_depress": 0.20,
    },
    "expr.master.fearful": {
        "expr.ear.flatten": 0.80,
        "expr.brow.inner_raise": 0.75,
        "expr.lid.raise": 0.70,
        "expr.lip.stretch": 0.55,
        "expr.jaw.open": 0.35,
        "expr.brow.outer_raise": 0.40,
        "expr.lip.corner_depress": 0.30,
        "expr.ear.swivel": 0.25,
    },
    "expr.master.surprised": {
        "expr.lid.raise": 0.85,
        "expr.ear.forward": 0.85,
        "expr.brow.outer_raise": 0.80,
        "expr.brow.inner_raise": 0.70,
        "expr.jaw.open": 0.55,
        "expr.lip.pucker": 0.15,
    },
    "expr.master.sad": {
        "expr.brow.inner_raise": 0.65,
        "expr.lip.corner_depress": 0.60,
        "expr.ear.back": 0.45,
        "expr.chin.raise": 0.35,
        "expr.brow.lower": 0.15,
        "expr.ear.swivel": 0.20,
        "expr.lid.tighten": 0.15,
        "expr.jaw.open": 0.05,
    },
    "expr.master.disgusted": {
        "expr.nose.wrinkle": 0.90,
        "expr.lip.lift": 0.70,
        "expr.chin.raise": 0.45,
        "expr.lip.corner_depress": 0.40,
        "expr.brow.lower": 0.35,
        "expr.lid.tighten": 0.30,
        "expr.lip.lower_depress": 0.25,
        "expr.ear.back": 0.25,
    },
}

MASTER_EXPRESSION_IDS: tuple[str, ...] = tuple(MASTER_VECTORS.keys())

DEFAULT_CHANNEL_GAINS: dict[str, float] = {
    "brow": 1.0,
    "lids": 1.0,
    "snarl": 1.0,
    "lips": 1.0,
    "jaw": 1.0,
    "ears": 1.0,
    "whisker": 1.0,
}

# Species expression gain profiles from expression-system.md §4.1–§4.2
SPECIES_EXPRESSION_PROFILES: dict[str, dict[str, Any]] = {
    "neutral": {
        "channels": dict(DEFAULT_CHANNEL_GAINS),
        "exceptions": {},
        "ceilings": {},
        "flehmen": False,
        "slow_blink_tempo": 1.0,
    },
    "wolf": {
        "channels": {"brow": 0.7, "lids": 0.9, "snarl": 1.1, "lips": 0.9, "jaw": 1.0, "ears": 1.1, "whisker": 0.5},
        "exceptions": {"expr.brow.inner_raise": 0.5},
        "ceilings": {},
        "flehmen": False,
        "slow_blink_tempo": 1.0,
    },
    "red_fox": {
        "channels": {"brow": 0.7, "lids": 1.0, "snarl": 1.0, "lips": 0.9, "jaw": 0.9, "ears": 1.2, "whisker": 0.7},
        "exceptions": {},
        "ceilings": {},
        "flehmen": False,
        "slow_blink_tempo": 1.0,
    },
    "fennec": {
        "channels": {"brow": 0.6, "lids": 1.0, "snarl": 0.9, "lips": 0.9, "jaw": 0.8, "ears": 1.3, "whisker": 0.7},
        "exceptions": {},
        "ceilings": {"expr.ear.flatten": 70.0},
        "flehmen": False,
        "slow_blink_tempo": 1.0,
    },
    "lion": {
        "channels": {"brow": 0.8, "lids": 1.0, "snarl": 1.2, "lips": 0.8, "jaw": 1.2, "ears": 0.9, "whisker": 1.1},
        "exceptions": {},
        "ceilings": {},
        "flehmen": True,
        "slow_blink_tempo": 0.5,
    },
    "panther": {
        "channels": {"brow": 0.8, "lids": 1.0, "snarl": 1.2, "lips": 0.8, "jaw": 1.1, "ears": 1.0, "whisker": 1.2},
        "exceptions": {},
        "ceilings": {},
        "flehmen": True,
        "slow_blink_tempo": 0.4,
    },
    "cat": {
        "channels": {"brow": 0.6, "lids": 1.2, "snarl": 1.0, "lips": 0.7, "jaw": 0.9, "ears": 1.3, "whisker": 1.3},
        "exceptions": {},
        "ceilings": {},
        "flehmen": True,
        "slow_blink_tempo": 0.3,
    },
    "dog": {
        "channels": {"brow": 1.1, "lids": 1.0, "snarl": 1.1, "lips": 1.0, "jaw": 1.0, "ears": 1.2, "whisker": 0.6},
        "exceptions": {},
        "ceilings": {},
        "flehmen": False,
        "slow_blink_tempo": 1.0,
    },
    "orc": {
        "channels": {"brow": 1.3, "lids": 1.1, "snarl": 1.1, "lips": 1.0, "jaw": 1.2, "ears": 0.4, "whisker": 0.0},
        "exceptions": {},
        "ceilings": {},
        "flehmen": False,
        "slow_blink_tempo": 1.0,
    },
    # Derived profiles for additional shipped species presets
    "bear": {
        "channels": {"brow": 0.9, "lids": 0.9, "snarl": 1.1, "lips": 0.85, "jaw": 1.1, "ears": 0.8, "whisker": 0.4},
        "exceptions": {},
        "ceilings": {},
        "flehmen": False,
        "slow_blink_tempo": 1.0,
    },
    "badger": {
        "channels": {"brow": 0.8, "lids": 0.95, "snarl": 1.15, "lips": 0.85, "jaw": 1.05, "ears": 0.85, "whisker": 0.7},
        "exceptions": {},
        "ceilings": {},
        "flehmen": False,
        "slow_blink_tempo": 1.0,
    },
    "serval": {
        "channels": {"brow": 0.6, "lids": 1.2, "snarl": 1.0, "lips": 0.7, "jaw": 0.9, "ears": 1.3, "whisker": 1.3},
        "exceptions": {},
        "ceilings": {"expr.ear.flatten": 80.0},
        "flehmen": True,
        "slow_blink_tempo": 0.3,
    },
    "clydesdale": {
        "channels": {"brow": 0.7, "lids": 1.0, "snarl": 0.8, "lips": 1.0, "jaw": 1.0, "ears": 1.25, "whisker": 0.5},
        "exceptions": {},
        "ceilings": {},
        "flehmen": False,
        "slow_blink_tempo": 1.0,
    },
    "owl": {
        "channels": {"brow": 1.0, "lids": 1.2, "snarl": 0.5, "lips": 0.4, "jaw": 0.8, "ears": 1.1, "whisker": 0.0},
        "exceptions": {},
        "ceilings": {},
        "flehmen": False,
        "slow_blink_tempo": 0.6,
    },
}


def resolve_species_profile(species_preset: dict[str, Any] | str | None) -> tuple[str, dict[str, Any]]:
    """Resolve a species expression profile from ``species_preset`` (which may
    carry an explicit ``expression_gains`` block or a ``species`` name string)."""
    if isinstance(species_preset, str):
        key = species_preset.strip().lower()
        if key in SPECIES_EXPRESSION_PROFILES:
            return key, SPECIES_EXPRESSION_PROFILES[key]
        for cand in ("wolf", "fennec", "red_fox", "fox", "lion", "panther", "cat",
                     "dog", "orc", "bear", "badger", "serval", "clydesdale", "owl"):
            if cand in key:
                norm = "red_fox" if cand == "fox" else cand
                return norm, SPECIES_EXPRESSION_PROFILES[norm]
        return "neutral", SPECIES_EXPRESSION_PROFILES["neutral"]

    if isinstance(species_preset, dict):
        # Start from inferred species name if available
        sp_name = str(species_preset.get("species", "")).lower()
        profile_name, base_prof = resolve_species_profile(sp_name)
        explicit = species_preset.get("expression_gains")
        if isinstance(explicit, dict):
            channels = dict(base_prof["channels"])
            raw_ch = explicit.get("channels", explicit)
            for ck in DEFAULT_CHANNEL_GAINS:
                if ck in raw_ch and isinstance(raw_ch[ck], (int, float)):
                    channels[ck] = float(raw_ch[ck])
            exceptions = dict(base_prof["exceptions"])
            if isinstance(explicit.get("exceptions"), dict):
                for ek, ev in explicit["exceptions"].items():
                    exceptions[str(ek)] = float(ev)
            ceilings = dict(base_prof["ceilings"])
            if isinstance(explicit.get("ceilings"), dict):
                for ck, cv in explicit["ceilings"].items():
                    ceilings[str(ck)] = float(cv)
            flehmen = bool(explicit.get("flehmen", base_prof["flehmen"]))
            slow_blink = float(explicit.get("slow_blink_tempo", base_prof["slow_blink_tempo"]))
            return profile_name, {
                "channels": channels,
                "exceptions": exceptions,
                "ceilings": ceilings,
                "flehmen": flehmen,
                "slow_blink_tempo": slow_blink,
            }
        return profile_name, base_prof

    return "neutral", SPECIES_EXPRESSION_PROFILES["neutral"]


@dataclass
class ExpressionEvaluationResult:
    """Resolved FACS fine-slider vector ready for geometry & pose evaluation."""

    fine_sliders: dict[str, float] = field(default_factory=dict)
    active_masters: dict[str, float] = field(default_factory=dict)
    species_profile: str = "neutral"
    flehmen_blend: float = 0.0
    warnings: list[str] = field(default_factory=list)


def evaluate_expressions(
    raw_sliders: dict[str, float],
    head_sliders: dict[str, float],
    slider_registry: Any | None = None,
    species_preset: dict[str, Any] | str | None = None,
) -> ExpressionEvaluationResult:
    """Evaluate emotion masters + species gains + fine offsets + soft couplings
    + baseline/range clamps per ``expression-system.md`` §1.3 & §4."""
    profile_name, profile = resolve_species_profile(species_preset)
    channels: dict[str, float] = profile["channels"]
    exceptions: dict[str, float] = profile["exceptions"]
    ceilings: dict[str, float] = profile["ceilings"]
    flehmen_enabled: bool = bool(profile.get("flehmen", False))

    warnings: list[str] = []
    active_masters: dict[str, float] = {}
    accum: dict[str, float] = {sid: 0.0 for sid in FINE_EXPRESSION_IDS}

    # 1. Expand master vectors weighted by species channel gains & exceptions
    for sid, val in raw_sliders.items():
        if not sid.startswith("expr.master."):
            continue
        intensity = max(0.0, min(100.0, float(val)))
        if intensity < 1e-12:
            continue
        weights = None
        if slider_registry is not None:
            rec = slider_registry.find(sid)
            if rec is not None and rec.weights:
                weights = rec.weights
        if weights is None:
            weights = MASTER_VECTORS.get(sid)
        if not weights:
            continue
        active_masters[sid] = intensity
        for fine_id, w in weights.items():
            if fine_id not in accum:
                continue
            ch = EXPR_CHANNELS[fine_id]
            gain = exceptions.get(fine_id, channels.get(ch, 1.0))
            accum[fine_id] += intensity * float(w) * float(gain)

    # 2. Add user fine-slider offsets (except blink, handled in animation tier below)
    blink_val = 0.0
    for sid, val in raw_sliders.items():
        if not sid.startswith("expr.") or sid.startswith("expr.master."):
            continue
        if sid == "expr.lid.blink":
            blink_val = float(val)
            continue
        if sid in accum:
            accum[sid] += float(val)

    # 3. Soft couplings (§1.3 & §4.2)
    # 3a. Felid flehmen remap when expr.lip.lift passes 60
    flehmen_blend = 0.0
    if flehmen_enabled and accum["expr.lip.lift"] > 60.0:
        flehmen_blend = min(1.0, (accum["expr.lip.lift"] - 60.0) / 40.0)
        accum["expr.jaw.open"] += 15.0 * flehmen_blend
        accum["expr.lid.tighten"] += 10.0 * flehmen_blend

    # 3b. Lip press fades with jaw opening: 1 - max(0, JawOpen - 40) / 60
    jaw_open_pre = max(0.0, min(100.0, accum["expr.jaw.open"]))
    if jaw_open_pre > 40.0 and accum["expr.lip.tighten"] > 0.0:
        fade = max(0.0, 1.0 - (jaw_open_pre - 40.0) / 60.0)
        accum["expr.lip.tighten"] *= fade

    # 4. Baseline clamps (§0.2, §2.1)
    # expr.brow.lower shares corrugator ceiling (100) with resting head.brow.scowl
    resting_scowl = max(0.0, float(head_sliders.get("head.brow.scowl", 0.0)))
    brow_lower_ceiling = max(0.0, 100.0 - resting_scowl)
    if accum["expr.brow.lower"] > brow_lower_ceiling:
        warnings.append(
            f"expr.brow.lower: clamped from {accum['expr.brow.lower']:.1f} to "
            f"{brow_lower_ceiling:.1f} (shared ceiling 100 with head.brow.scowl={resting_scowl:.1f})"
        )
        accum["expr.brow.lower"] = brow_lower_ceiling

    # 5. Range & per-species ceiling clamps
    final_fine: dict[str, float] = {}
    for sid, val in accum.items():
        lo = -100.0 if sid == "expr.jaw.shift" else 0.0
        hi = 100.0
        if slider_registry is not None:
            rec = slider_registry.find(sid)
            if rec is not None:
                lo = rec.range_min
                hi = rec.range_max
                if rec.safe_max is not None:
                    hi = min(hi, rec.safe_max)
        if sid in ceilings:
            hi = min(hi, float(ceilings[sid]))
        clamped = max(lo, min(hi, float(val)))
        if abs(clamped) >= 1e-12:
            final_fine[sid] = clamped

    # 6. Animation tier: blink
    if abs(blink_val) >= 1e-12:
        final_fine["expr.lid.blink"] = max(0.0, min(100.0, blink_val))

    return ExpressionEvaluationResult(
        fine_sliders=final_fine,
        active_masters=active_masters,
        species_profile=profile_name,
        flehmen_blend=flehmen_blend,
        warnings=warnings,
    )
