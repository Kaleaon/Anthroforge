"""Lazy body-plan registry — modular plan contracts from BODY_PLANS.md.

Design guardrail:
    Default ``plan.biped`` builds must open ZERO extra files so ``export_run``
    keeps its minimal file-open budget and sub-50 ms latency. ``PlanRegistry``
    therefore performs no filesystem I/O in ``__init__`` and loads/caches each
    ``library/plans/<plan_id>.json`` record strictly on demand.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .anatomy import BODY_PLANS
from .errors import AnthroForgeError

PLAN_FORMAT = "anthroforge.body-plan"
PLAN_VERSION = 1

# Plan-scoped slider prefixes/IDs that are saved/restored per plan when
# switching plans (BODY_PLANS.md §3.6 & §4.2). Shared sliders (head.*,
# torso/muscle/tissue) stay untouched across plan switches.
PLAN_SCOPED_PREFIXES: tuple[str, ...] = ("plan.", "serpent.")

# Slots incompatible with each plan (PARTS_STANDARD.md §2, BODY_PLANS.md §4.3).
PLAN_EXCLUDED_SLOTS: dict[str, frozenset[str]] = {
    "plan.biped": frozenset(),
    "plan.quadruped_taur": frozenset(),
    "plan.quadruped_feral": frozenset({"armL", "armR", "arm.L", "arm.R"}),
    "plan.naga": frozenset({
        "legL", "legR", "leg.digi.L", "leg.digi.R",
        "leg.fore.L", "leg.fore.R", "leg.hind.L", "leg.hind.R",
        "tail", "tail.base",
    }),
}

# Sliders unsupported on specific plans (saved into plan_sliders and
# restored on switching back — never silently zeroed or deleted).
PLAN_UNSUPPORTED_SLIDER_PREFIXES: dict[str, tuple[str, ...]] = {
    "plan.biped": ("plan.foreleg.", "plan.hindleg.", "serpent."),
    "plan.quadruped_taur": ("serpent.",),
    "plan.quadruped_feral": ("serpent.",),
    "plan.naga": ("plan.foreleg.", "plan.hindleg.", "body.himbo.legs_"),
}


class PlanRecordError(AnthroForgeError):
    """A body-plan record JSON file is missing or structurally invalid."""


@dataclass(frozen=True)
class PlanRecord:
    """One modular body-plan contract record (BODY_PLANS.md §3.1)."""

    id: str
    label: str
    leg_count: int
    posture: str
    root: dict[str, Any] = field(default_factory=dict)
    axial: dict[str, Any] = field(default_factory=dict)
    limb_sets: tuple[dict[str, Any], ...] = ()
    tail: dict[str, Any] = field(default_factory=dict)
    locomotion: dict[str, Any] = field(default_factory=dict)
    sockets: dict[str, Any] = field(default_factory=dict)
    slider_policy: dict[str, Any] = field(default_factory=dict)
    export: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: Any, *, source: str = "<plan>") -> PlanRecord:
        if not isinstance(data, dict):
            raise PlanRecordError(f"{source}: plan record must be a JSON object")
        if data.get("format") != PLAN_FORMAT:
            raise PlanRecordError(
                f"{source}: field 'format': expected {PLAN_FORMAT!r}, got {data.get('format')!r}"
            )
        if data.get("version") != PLAN_VERSION:
            raise PlanRecordError(
                f"{source}: field 'version': expected {PLAN_VERSION}, got {data.get('version')!r}"
            )
        pid = data.get("id")
        if not isinstance(pid, str) or pid not in BODY_PLANS:
            raise PlanRecordError(
                f"{source}: field 'id': unknown body plan {pid!r} (valid: {sorted(BODY_PLANS)})"
            )
        label = data.get("label")
        if not isinstance(label, str) or not label:
            raise PlanRecordError(f"{source}: field 'label' must be a non-empty string")
        leg_count = data.get("leg_count")
        if not isinstance(leg_count, int) or isinstance(leg_count, bool) or leg_count < 0:
            raise PlanRecordError(f"{source}: field 'leg_count' must be a non-negative integer")
        posture = data.get("posture")
        if not isinstance(posture, str) or not posture:
            raise PlanRecordError(f"{source}: field 'posture' must be a non-empty string")
        limb_sets = data.get("limb_sets", [])
        if not isinstance(limb_sets, list):
            raise PlanRecordError(f"{source}: field 'limb_sets' must be a list")
        return cls(
            id=pid,
            label=label,
            leg_count=leg_count,
            posture=posture,
            root=dict(data.get("root") or {}),
            axial=dict(data.get("axial") or {}),
            limb_sets=tuple(dict(item) for item in limb_sets),
            tail=dict(data.get("tail") or {}),
            locomotion=dict(data.get("locomotion") or {}),
            sockets=dict(data.get("sockets") or {}),
            slider_policy=dict(data.get("slider_policy") or {}),
            export=dict(data.get("export") or {}),
            raw=dict(data),
        )

    def supports_slot(self, slot: str) -> bool:
        """Return True iff the given part slot is compatible with this plan."""
        excluded = PLAN_EXCLUDED_SLOTS.get(self.id, frozenset())
        if slot in excluded:
            return False
        if self.sockets and "excluded_slots" in self.sockets:
            if slot in self.sockets["excluded_slots"]:
                return False
        return True

    def is_slider_unsupported(self, slider_id: str) -> bool:
        """Return True iff slider_id is unsupported on this plan."""
        prefixes = PLAN_UNSUPPORTED_SLIDER_PREFIXES.get(self.id, ())
        if any(slider_id.startswith(p) for p in prefixes):
            return True
        unsupported = self.slider_policy.get("unsupported", ())
        return slider_id in unsupported


class PlanRegistry:
    """Lazy registry for ``library/plans/<plan_id>.json`` records.

    Performs zero filesystem I/O until :meth:`get`, :meth:`ids`, or
    :meth:`__contains__` is called.
    """

    def __init__(self, folder: str | Path):
        self.folder = Path(folder)
        self._cache: dict[str, PlanRecord] = {}

    def get(self, plan_id: str) -> PlanRecord:
        if plan_id in self._cache:
            return self._cache[plan_id]
        if plan_id not in BODY_PLANS:
            raise PlanRecordError(
                f"unknown body plan {plan_id!r} (valid: {sorted(BODY_PLANS)})"
            )
        path = self.folder / f"{plan_id}.json"
        if not path.is_file():
            raise PlanRecordError(f"plan record not found: {path}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PlanRecordError(f"{path}: unreadable plan record ({exc})") from exc
        rec = PlanRecord.from_dict(data, source=str(path))
        if rec.id != plan_id:
            raise PlanRecordError(
                f"{path}: record id {rec.id!r} does not match filename stem {plan_id!r}"
            )
        self._cache[plan_id] = rec
        return rec

    def ids(self) -> list[str]:
        if not self.folder.is_dir():
            return []
        return sorted(p.stem for p in self.folder.glob("plan.*.json"))

    def __contains__(self, plan_id: str) -> bool:
        if plan_id in self._cache:
            return True
        return plan_id in BODY_PLANS and (self.folder / f"{plan_id}.json").is_file()

    def is_slot_compatible(self, plan_id: str, slot: str) -> bool:
        if plan_id in self._cache:
            return self._cache[plan_id].supports_slot(slot)
        return slot not in PLAN_EXCLUDED_SLOTS.get(plan_id, frozenset())
