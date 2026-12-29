"""The character record — the one file that *is* a character.

Implements APP_BLUEPRINT §3.1 (`.afchar.json`): base ids + a sparse
slider vector + parts manifest + materials + fur params, with a schema
version field. Everything else in the app is derived from this record.

Validation contract (task spec, blueprint §4.6 spirit):
- Structural problems (wrong ``format``, unsupported ``version``,
  unknown top-level fields, malformed sections) raise :class:`SchemaError`
  naming the field — at load time, never later.
- Semantic validation against a :class:`SliderRegistry` never raises
  silently and never drops data quietly: unknown slider ids are
  collected as named errors on the returned report; out-of-range values
  are clamped with the clamp events returned as warnings.
"""

from __future__ import annotations

import copy
import json
import math
import os
import secrets
import tempfile
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .anatomy import BODY_PLANS, LEG_STYLES, AnatomyLibrary, validate_character_anatomy
from .errors import SLIDER_RANGE, SchemaError, ValidationError
from .plans import (
    PLAN_EXCLUDED_SLOTS,
    PLAN_SCOPED_PREFIXES,
    PLAN_UNSUPPORTED_SLIDER_PREFIXES,
)
from .sliders import (
    ClampWarning,
    CouplingRegistry,
    EffectiveVector,
    ProvenanceSummary,
    SliderRegistry,
    evaluate_effective_vector,
    resolve_slider_provenance,
)

FORMAT = "anthroforge.character"
SCHEMA_VERSION = 1
SUPPORTED_VERSIONS = frozenset({1})

_TOP_LEVEL_FIELDS = frozenset({
    "format", "version", "id", "name", "body_plan", "leg_style", "base",
    "sliders", "plan_sliders", "species_preset", "parts", "fur",
    "materials", "identity", "pose", "provenance",
})

_POSE_FIELDS = frozenset({"stance", "joints"})
DEFAULT_BODY_PLAN = "plan.biped"
DEFAULT_LEG_STYLE = "plantigrade"
MERGEABLE_SECTIONS = frozenset({
    "species", "species_preset", "body", "head", "sliders",
    "pose", "parts", "fur", "materials", "colors",
})
DEFAULT_MERGE_SECTIONS: tuple[str, ...] = (
    "species", "body", "head", "pose", "parts", "fur", "materials",
)

_DEFAULT_BASE = {"body": "af_body_neutral_v1", "head": "af_head_neutral_v2"}

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_character_id() -> str:
    """ULID-shaped id: ``chr_`` + 26 Crockford-base32 chars
    (48-bit millisecond time + 80 bits of randomness), as in §3.1."""
    value = (int(time.time() * 1000) << 80) | secrets.randbits(80)
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "chr_" + "".join(reversed(chars))


@dataclass
class ValidationReport:
    """Result of :meth:`Character.validate`. ``ok`` is True iff no errors."""

    errors: list[str] = field(default_factory=list)
    warnings: list[ClampWarning] = field(default_factory=list)
    identity: dict[str, Any] = field(default_factory=dict)
    provenance_summary: ProvenanceSummary | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    def raise_if_errors(self) -> None:
        if self.errors:
            raise ValidationError(
                self,
                code=SLIDER_RANGE,
                recovery="Fix unknown or conflicting sliders in the character record before exporting.",
            )


@dataclass
class Character:
    """A character record (blueprint §3.1). Sliders are sparse:
    an absent slider id means the record's default value."""

    name: str = "Unnamed"
    body_plan: str = DEFAULT_BODY_PLAN
    leg_style: str = DEFAULT_LEG_STYLE
    base: dict = field(default_factory=lambda: dict(_DEFAULT_BASE))
    sliders: dict[str, float] = field(default_factory=dict)
    plan_sliders: dict[str, dict[str, float]] = field(default_factory=dict)
    species_preset: dict | None = None
    parts: list[dict] = field(default_factory=list)
    fur: dict = field(default_factory=dict)
    materials: dict = field(default_factory=dict)
    identity: dict = field(default_factory=dict)
    pose: dict = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)
    id: str = field(default_factory=new_character_id)
    version: int = SCHEMA_VERSION

    # -- serialisation ----------------------------------------------------

    def to_dict(self, *, include_provenance: bool = True) -> dict:
        """The record as a plain dict, in blueprint §3.1 key order.
        Share codes use ``include_provenance=False`` (§3.2).

        Default ``plan.biped`` / ``plantigrade`` / empty ``plan_sliders`` are
        omitted so legacy v1 records round-trip bit-identically; non-default
        values are always emitted and round-trip losslessly.
        """
        d: dict[str, Any] = {
            "format": FORMAT,
            "version": self.version,
            "id": self.id,
            "name": self.name,
        }
        if self.body_plan != DEFAULT_BODY_PLAN:
            d["body_plan"] = self.body_plan
        if self.leg_style != DEFAULT_LEG_STYLE:
            d["leg_style"] = self.leg_style
        d["base"] = dict(self.base)
        d["sliders"] = dict(self.sliders)
        if self.plan_sliders:
            d["plan_sliders"] = {
                pid: dict(vals) for pid, vals in self.plan_sliders.items()
            }
        d.update({
            "species_preset": self.species_preset,
            "parts": [dict(p) for p in self.parts],
            "fur": self.fur,
            "materials": self.materials,
            "identity": self.identity,
        })
        if self.pose:
            d["pose"] = dict(self.pose)
            if "joints" in self.pose and isinstance(self.pose["joints"], dict):
                d["pose"]["joints"] = {
                    k: list(v) for k, v in self.pose["joints"].items()
                }
        if include_provenance:
            d["provenance"] = self.provenance
        return d

    @classmethod
    def from_dict(cls, data: Any) -> Character:
        """Build from a parsed dict, structurally validating every
        section. Raises :class:`SchemaError` naming the bad field."""
        if not isinstance(data, dict):
            raise SchemaError("character record must be a JSON object")
        fmt = data.get("format")
        if fmt != FORMAT:
            raise SchemaError(f"field 'format': expected {FORMAT!r}, got {fmt!r}")
        version = data.get("version")
        if not isinstance(version, int) or isinstance(version, bool) \
                or version not in SUPPORTED_VERSIONS:
            raise SchemaError(
                f"field 'version': unsupported version {version!r} "
                f"(supported: {sorted(SUPPORTED_VERSIONS)})"
            )
        unknown = sorted(set(data) - _TOP_LEVEL_FIELDS)
        if unknown:
            raise SchemaError(f"unknown top-level field(s): {', '.join(unknown)}")

        cid = data.get("id")
        if cid is not None and (not isinstance(cid, str) or not cid):
            raise SchemaError("field 'id' must be a non-empty string")
        name = data.get("name", "Unnamed")
        if not isinstance(name, str):
            raise SchemaError("field 'name' must be a string")

        body_plan = data.get("body_plan", DEFAULT_BODY_PLAN)
        if not isinstance(body_plan, str) or body_plan not in BODY_PLANS:
            raise SchemaError(
                f"field 'body_plan': unsupported body plan {body_plan!r} "
                f"(supported: {sorted(BODY_PLANS)})"
            )

        leg_style = data.get("leg_style", DEFAULT_LEG_STYLE)
        if not isinstance(leg_style, str) or leg_style not in LEG_STYLES:
            raise SchemaError(
                f"field 'leg_style': unsupported leg style {leg_style!r} "
                f"(supported: {sorted(LEG_STYLES)})"
            )

        base = dict(_DEFAULT_BASE)
        raw_base = data.get("base")
        if raw_base is not None:
            if not isinstance(raw_base, dict):
                raise SchemaError("field 'base' must be an object with 'body' and 'head'")
            for part in ("body", "head"):
                if part in raw_base:
                    if not isinstance(raw_base[part], str) or not raw_base[part]:
                        raise SchemaError(f"field 'base.{part}' must be a non-empty string")
                    base[part] = raw_base[part]

        sliders: dict[str, float] = {}
        raw_sliders = data.get("sliders", {})
        if not isinstance(raw_sliders, dict):
            raise SchemaError("field 'sliders' must be an object mapping slider id -> number")
        for sid, val in raw_sliders.items():
            if not isinstance(sid, str) or not sid:
                raise SchemaError("field 'sliders': slider ids must be non-empty strings")
            if not isinstance(val, (int, float)) or isinstance(val, bool) \
                    or not math.isfinite(val):
                raise SchemaError(f"field 'sliders.{sid}': value must be a finite number")
            sliders[sid] = float(val)

        plan_sliders: dict[str, dict[str, float]] = {}
        raw_plan_sliders = data.get("plan_sliders", {})
        if not isinstance(raw_plan_sliders, dict):
            raise SchemaError("field 'plan_sliders' must be an object mapping plan id -> slider map")
        for pid, pmap in raw_plan_sliders.items():
            if not isinstance(pid, str) or pid not in BODY_PLANS:
                raise SchemaError(
                    f"field 'plan_sliders.{pid}': unsupported body plan {pid!r} "
                    f"(supported: {sorted(BODY_PLANS)})"
                )
            if not isinstance(pmap, dict):
                raise SchemaError(f"field 'plan_sliders.{pid}' must be an object mapping slider id -> number")
            cleaned: dict[str, float] = {}
            for sid, val in pmap.items():
                if not isinstance(sid, str) or not sid:
                    raise SchemaError(f"field 'plan_sliders.{pid}': slider ids must be non-empty strings")
                if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
                    raise SchemaError(f"field 'plan_sliders.{pid}.{sid}': value must be a finite number")
                cleaned[sid] = float(val)
            plan_sliders[pid] = cleaned

        species_preset = data.get("species_preset")
        if species_preset is not None and not isinstance(species_preset, dict):
            raise SchemaError("field 'species_preset' must be an object or null")

        parts: list[dict] = []
        raw_parts = data.get("parts", [])
        if not isinstance(raw_parts, list):
            raise SchemaError("field 'parts' must be a list of part entries")
        for i, entry in enumerate(raw_parts):
            if not isinstance(entry, dict):
                raise SchemaError(f"field 'parts[{i}]' must be an object")
            for key in ("slot", "part"):
                if not isinstance(entry.get(key), str) or not entry.get(key):
                    raise SchemaError(f"field 'parts[{i}].{key}' must be a non-empty string")
            parts.append(dict(entry))

        sections: dict[str, dict] = {}
        for key in ("fur", "materials", "identity", "provenance"):
            raw = data.get(key, {})
            if not isinstance(raw, dict):
                raise SchemaError(f"field '{key}' must be an object")
            sections[key] = raw

        pose: dict[str, Any] = {}
        raw_pose = data.get("pose")
        if raw_pose is not None:
            if not isinstance(raw_pose, dict):
                raise SchemaError("field 'pose' must be an object")
            unknown_pose = sorted(set(raw_pose) - _POSE_FIELDS)
            if unknown_pose:
                raise SchemaError(
                    f"field 'pose': unknown key(s): {', '.join(unknown_pose)}"
                )
            if "stance" in raw_pose and raw_pose["stance"] is not None:
                stance = raw_pose["stance"]
                if not isinstance(stance, str) or not stance:
                    raise SchemaError("field 'pose.stance' must be a non-empty string")
                pose["stance"] = stance
            if "joints" in raw_pose and raw_pose["joints"] is not None:
                raw_joints = raw_pose["joints"]
                if not isinstance(raw_joints, dict):
                    raise SchemaError(
                        "field 'pose.joints' must be an object mapping bone name -> [rx, ry, rz]"
                    )
                joints: dict[str, list[float]] = {}
                for bname, vec in raw_joints.items():
                    if not isinstance(bname, str) or not bname:
                        raise SchemaError("field 'pose.joints': bone names must be non-empty strings")
                    if not isinstance(vec, (list, tuple)) or len(vec) != 3:
                        raise SchemaError(
                            f"field 'pose.joints.{bname}' must be a 3-element [rx, ry, rz] list"
                        )
                    nums: list[float] = []
                    for comp in vec:
                        if not isinstance(comp, (int, float)) or isinstance(comp, bool) \
                                or not math.isfinite(comp):
                            raise SchemaError(
                                f"field 'pose.joints.{bname}': rotation angles must be finite numbers"
                            )
                        nums.append(float(comp))
                    if any(abs(c) > 1e-6 for c in nums):
                        joints[bname] = nums
                if joints or "stance" in pose:
                    pose["joints"] = joints

        return cls(
            name=name,
            body_plan=body_plan,
            leg_style=leg_style,
            base=base,
            sliders=sliders,
            plan_sliders=plan_sliders,
            species_preset=species_preset,
            parts=parts,
            fur=sections["fur"],
            materials=sections["materials"],
            identity=sections["identity"],
            pose=pose,
            provenance=sections["provenance"],
            id=cid if cid is not None else new_character_id(),
            version=version,
        )

    # -- file I/O -----------------------------------------------------------

    def save(self, path: str | Path) -> Path:
        """Write the record as `.afchar.json` atomically (indent 2, §3.1 order).

        Writes to a temporary sibling file in the same directory, flushes and
        fsyncs it, then swaps it into place with :func:`os.replace` so an
        interrupted write never corrupts an existing `.afchar.json` file.
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n"
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(payload)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_path, path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        return path

    @classmethod
    def load(cls, path: str | Path) -> Character:
        path = Path(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise SchemaError(f"cannot read character file {path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise SchemaError(f"character file {path} is not valid JSON: {exc}") from exc
        return cls.from_dict(data)

    # -- plan migration (BODY_PLANS.md §3.6) --------------------------------

    def switch_plan(
        self,
        new_plan: str,
        *,
        leg_style: str | None = None,
    ) -> dict[str, Any]:
        """Migrate this character to ``new_plan`` per BODY_PLANS.md §3.6.

        - Preserves shared sliders (including all ``head.*`` vectors) unchanged.
        - Stores active plan-scoped / newly-unsupported sliders under
          ``plan_sliders[old_plan]`` and restores any stored values for
          ``new_plan``.
        - Unequips incompatible parts into ``identity['inventory']`` instead of
          deleting them.
        """
        if not isinstance(new_plan, str) or new_plan not in BODY_PLANS:
            raise SchemaError(
                f"field 'body_plan': unsupported body plan {new_plan!r} "
                f"(supported: {sorted(BODY_PLANS)})"
            )
        if leg_style is not None:
            if not isinstance(leg_style, str) or leg_style not in LEG_STYLES:
                raise SchemaError(
                    f"field 'leg_style': unsupported leg style {leg_style!r} "
                    f"(supported: {sorted(LEG_STYLES)})"
                )
        old_plan = self.body_plan
        unsupported_prefixes = PLAN_UNSUPPORTED_SLIDER_PREFIXES.get(new_plan, ())

        # 1. Save outgoing plan-scoped and newly-unsupported sliders under old_plan
        saved_bucket = dict(self.plan_sliders.get(old_plan) or {})
        unsupported_moved: list[str] = []
        for sid in list(self.sliders):
            is_plan_scoped = sid.startswith(PLAN_SCOPED_PREFIXES)
            is_newly_unsupported = any(sid.startswith(p) for p in unsupported_prefixes)
            if is_plan_scoped or is_newly_unsupported:
                saved_bucket[sid] = self.sliders.pop(sid)
                if is_newly_unsupported:
                    unsupported_moved.append(sid)
        if saved_bucket:
            self.plan_sliders[old_plan] = saved_bucket

        # 2. Restore stored sliders for new_plan (never overwriting shared head.*)
        restored_sliders: list[str] = []
        incoming_bucket = self.plan_sliders.get(new_plan)
        if incoming_bucket:
            for sid, val in incoming_bucket.items():
                if not any(sid.startswith(p) for p in unsupported_prefixes):
                    self.sliders[sid] = float(val)
                    restored_sliders.append(sid)

        # 3. Unequip incompatible parts to inventory (never delete user selections)
        #    and restore compatible parts from inventory if their slot is now free.
        excluded_slots = PLAN_EXCLUDED_SLOTS.get(new_plan, frozenset())
        kept_parts: list[dict] = []
        unequipped_parts: list[dict] = []
        for entry in self.parts:
            slot = entry.get("slot", "")
            if slot in excluded_slots:
                unequipped_parts.append(dict(entry))
            else:
                kept_parts.append(entry)

        occupied_slots = {p.get("slot", "") for p in kept_parts}
        existing_inv = list(self.identity.get("inventory") or [])
        restored_parts: list[dict] = []
        remaining_inv: list[dict] = []
        for entry in existing_inv:
            slot = entry.get("slot", "")
            if slot and slot not in excluded_slots and slot not in occupied_slots:
                kept_parts.append(dict(entry))
                restored_parts.append(dict(entry))
                occupied_slots.add(slot)
            else:
                remaining_inv.append(entry)

        remaining_inv.extend(unequipped_parts)
        self.parts = kept_parts
        if remaining_inv:
            self.identity["inventory"] = remaining_inv
        elif "inventory" in self.identity:
            self.identity.pop("inventory", None)

        self.body_plan = new_plan
        if leg_style is not None:
            self.leg_style = leg_style

        return {
            "from_plan": old_plan,
            "to_plan": self.body_plan,
            "leg_style": self.leg_style,
            "unequipped_parts": unequipped_parts,
            "restored_parts": restored_parts,
            "restored_sliders": sorted(restored_sliders),
            "unsupported_sliders": sorted(unsupported_moved),
        }

    # -- semantic validation --------------------------------------------------

    def validate(
        self,
        registry: SliderRegistry | None = None,
        *,
        apply_clamps: bool = True,
        anatomy_library: AnatomyLibrary | None = None,
        body_plan: str | None = None,
        adult_content_enabled: bool | None = None,
        strict_parts: bool = True,
        materials: Any | None = None,
        fur: Any | None = None,
    ) -> ValidationReport:
        """Validate the character against slider, anatomy, material, and fur registries.

        Unknown slider ids, unknown material ids, malformed pattern layers,
        and unknown fur profiles become named errors on the report (the data
        is kept in the record — rejection means the report fails, not that
        data vanishes). Known-but-out-of-range slider values produce clamp
        warnings; the stored record is never rewritten — validation is a
        read, not an edit. ``apply_clamps`` is kept for signature
        compatibility and no longer writes anything back; callers that need
        clamped values clamp a copy (see :meth:`effective_sliders`).

        Equipped ``parts`` are validated against ``anatomy_library``
        (defaulting to an empty :class:`AnatomyLibrary` when omitted)
        via :func:`validate_character_anatomy` so missing manifests or
        incompatible body plans are never silently dropped.
        """
        report = ValidationReport()
        if self.body_plan not in BODY_PLANS:
            report.errors.append(f"unknown body plan: {self.body_plan!r}")
        if self.leg_style not in LEG_STYLES:
            report.errors.append(f"unknown leg style: {self.leg_style!r}")
        if registry is not None:
            for sid, value in self.sliders.items():
                rec = registry.find(sid)
                if rec is None:
                    report.errors.append(
                        f"[{SLIDER_RANGE}] unknown slider id: {sid!r} (not in the slider registry)"
                    )
                    continue
                _, warnings = rec.clamp(value)
                report.warnings.extend(warnings)
                if rec.components and abs(float(value) - rec.default) >= 1e-12:
                    active_components = []
                    for comp_id in rec.components:
                        if comp_id not in self.sliders:
                            continue
                        comp_rec = registry.find(comp_id)
                        comp_default = comp_rec.default if comp_rec is not None else 0.0
                        if abs(float(self.sliders[comp_id]) - comp_default) >= 1e-12:
                            active_components.append(comp_id)
                    if active_components:
                        joined = ", ".join(active_components)
                        report.errors.append(
                            f"[{SLIDER_RANGE}] composite slider {sid!r} cannot be stacked "
                            f"with its component slider(s): {joined} — remove either the "
                            f"composite slider or its component(s) to prevent double-stacking folds"
                        )
            for pid, pmap in self.plan_sliders.items():
                for sid, value in pmap.items():
                    rec = registry.find(sid)
                    if rec is None:
                        report.errors.append(
                            f"[{SLIDER_RANGE}] unknown slider id in plan_sliders[{pid!r}]: {sid!r} "
                            "(not in the slider registry)"
                        )
                        continue
                    _, warnings = rec.clamp(value)
                    report.warnings.extend(warnings)
            report.provenance_summary = resolve_slider_provenance(self.sliders, registry)
        if self.parts or anatomy_library is not None:
            lib = anatomy_library if anatomy_library is not None else AnatomyLibrary()
            plan = (
                body_plan
                if body_plan is not None
                else self.identity.get("body_plan", "plan.biped")
            )
            if adult_content_enabled is not None:
                adult = adult_content_enabled
            else:
                raw_adult = self.identity.get("adult_content_enabled", False)
                adult = raw_adult if isinstance(raw_adult, bool) else False
            anatomy_report = validate_character_anatomy(
                self.parts,
                lib,
                body_plan=plan,
                adult_content_enabled=adult,
                strict_unknown=strict_parts,
            )
            report.errors.extend(anatomy_report.errors)
            for warning in anatomy_report.warnings:
                report.warnings.append(
                    ClampWarning("anatomy_part", 0.0, 0.0, "anatomy", warning)
                )
        if materials is not None:
            report.errors.extend(materials.validate_character_materials(self.materials))
        if fur is not None:
            report.errors.extend(fur.validate_character_fur(self.fur))
        return report

    def effective_sliders(
        self,
        registry: SliderRegistry,
        couplings: CouplingRegistry,
    ) -> EffectiveVector:
        """The character's EFFECTIVE slider vector: the raw vector
        passed through the coupling layer (MUSCLE_TISSUE_MODEL.md).
        The stored record keeps the RAW vector — couplings are an
        evaluation, never an edit. The coupling pass clamps a *copy*
        of the vector first, so couplings see the same in-range
        values they saw when validate() clamped the record in place;
        the record itself is left untouched. (Clamp warnings for the
        copy are not re-reported here — validate() is the reporting
        path for them.)"""
        clamped: dict[str, float] = {}
        for sid, value in self.sliders.items():
            rec = registry.find(sid)
            clamped[sid] = rec.clamp(value)[0] if rec is not None else value
        return evaluate_effective_vector(registry, couplings, clamped)

    # -- weighted section merge (per-layer remix / preset apply) -------------

    def merge_sections(
        self,
        source: Character,
        *,
        sections: Iterable[str] | None = None,
        weight: float = 1.0,
    ) -> dict[str, Any]:
        """Merge selected sections from ``source`` into ``self`` with
        interpolation ``weight`` in ``[0.0, 1.0]``.

        Supported section names:
        - ``species`` (alias ``species_preset``): species metadata + export_scale
        - ``body``: non-``head.*`` sliders (weighted interpolation)
        - ``head``: ``head.*`` sliders + ``species_preset["head_sliders"]`` (weighted)
        - ``sliders``: shorthand for both ``body`` and ``head``
        - ``pose``: ``identity["pose"]`` (including ``manualBoneOffsets``) and ``identity["drivers"]``
        - ``parts``: ``parts`` list
        - ``fur``: ``fur`` dict
        - ``materials`` (alias ``colors``): ``materials`` dict

        Never mutates ``source``. Returns a diff summary of what changed.
        """
        if not isinstance(weight, (int, float)) or isinstance(weight, bool) \
                or not math.isfinite(weight) or not (0.0 <= float(weight) <= 1.0):
            raise ValueError(f"weight must be a finite number in [0.0, 1.0], got {weight!r}")
        w = float(weight)

        raw_sections = list(DEFAULT_MERGE_SECTIONS) if sections is None else list(sections)
        if not raw_sections:
            raise ValueError("sections must contain at least one section name")
        invalid = [s for s in raw_sections if s not in MERGEABLE_SECTIONS]
        if invalid:
            raise ValueError(
                f"unknown section(s): {', '.join(invalid)} "
                f"(valid: {', '.join(sorted(MERGEABLE_SECTIONS))})"
            )

        normalised: list[str] = []
        for s in raw_sections:
            if s == "species_preset":
                mapped = ("species",)
            elif s == "colors":
                mapped = ("materials",)
            elif s == "sliders":
                mapped = ("body", "head")
            else:
                mapped = (s,)
            for item in mapped:
                if item not in normalised:
                    normalised.append(item)

        changed_sliders: dict[str, dict[str, float | None]] = {}
        changed_head_sliders: dict[str, dict[str, float | None]] = {}
        changed_sections: list[str] = []

        if w == 0.0:
            return {
                "sections": normalised,
                "weight": w,
                "changed_sliders": changed_sliders,
                "changed_head_sliders": changed_head_sliders,
                "changed_sections": changed_sections,
            }

        def _interp_slider_group(predicate) -> bool:
            moved = False
            src_keys = {k for k in source.sliders if predicate(k)}
            cur_keys = {k for k in self.sliders if predicate(k)}
            for sid in sorted(src_keys | cur_keys):
                before = self.sliders.get(sid)
                cur_val = 0.0 if before is None else float(before)
                if sid in src_keys:
                    tgt_val = float(source.sliders[sid])
                    after = tgt_val if w == 1.0 else cur_val * (1.0 - w) + tgt_val * w
                    if before is None or abs(after - cur_val) > 1e-12:
                        changed_sliders[sid] = {"before": before, "after": after}
                        moved = True
                    self.sliders[sid] = after
                elif w == 1.0:
                    del self.sliders[sid]
                    changed_sliders[sid] = {"before": before, "after": None}
                    moved = True
                else:
                    after = cur_val * (1.0 - w)
                    if abs(after - cur_val) > 1e-12:
                        changed_sliders[sid] = {"before": before, "after": after}
                        moved = True
                    self.sliders[sid] = after
            return moved

        if "species" in normalised:
            preserved_head_sliders = None
            if "head" not in normalised and isinstance(self.species_preset, dict) \
                    and "head_sliders" in self.species_preset:
                preserved_head_sliders = copy.deepcopy(self.species_preset["head_sliders"])
            before_sp = copy.deepcopy(self.species_preset)
            if source.species_preset is not None:
                next_sp = copy.deepcopy(source.species_preset)
                if "head" not in normalised:
                    if preserved_head_sliders is not None:
                        next_sp["head_sliders"] = preserved_head_sliders
                    else:
                        next_sp.pop("head_sliders", None)
                self.species_preset = next_sp
            elif "head" not in normalised and preserved_head_sliders is not None:
                self.species_preset = {"head_sliders": preserved_head_sliders}
            else:
                self.species_preset = None
            if "species" in source.identity:
                self.identity["species"] = source.identity["species"]
            if self.species_preset != before_sp:
                changed_sections.append("species")

        if "body" in normalised:
            if _interp_slider_group(lambda k: not k.startswith("head.")):
                changed_sections.append("body")

        if "head" in normalised:
            head_moved = _interp_slider_group(lambda k: k.startswith("head."))
            src_hs = (source.species_preset or {}).get("head_sliders")
            if isinstance(src_hs, dict):
                if self.species_preset is None:
                    self.species_preset = {}
                cur_hs = self.species_preset.get("head_sliders")
                if not isinstance(cur_hs, dict):
                    cur_hs = {}
                next_hs = dict(cur_hs)
                for hk in sorted(set(cur_hs) | set(src_hs)):
                    before_v = cur_hs.get(hk)
                    cur_v = 0.0 if before_v is None else float(before_v)
                    if hk in src_hs and isinstance(src_hs[hk], (int, float)):
                        tgt_v = float(src_hs[hk])
                        after_v = tgt_v if w == 1.0 else cur_v * (1.0 - w) + tgt_v * w
                        if before_v is None or abs(after_v - cur_v) > 1e-12:
                            changed_head_sliders[hk] = {"before": before_v, "after": after_v}
                            head_moved = True
                        next_hs[hk] = after_v
                    elif w == 1.0 and hk in next_hs:
                        del next_hs[hk]
                        changed_head_sliders[hk] = {"before": before_v, "after": None}
                        head_moved = True
                self.species_preset["head_sliders"] = next_hs
            if "head_shape" in source.identity:
                self.identity["head_shape"] = copy.deepcopy(source.identity["head_shape"])
                head_moved = True
            if "head_sculpt" in source.identity:
                self.identity["head_sculpt"] = copy.deepcopy(source.identity["head_sculpt"])
                head_moved = True
            if head_moved:
                changed_sections.append("head")

        if "pose" in normalised:
            pose_moved = False
            src_pose = source.identity.get("pose")
            if isinstance(src_pose, dict):
                cur_pose = self.identity.get("pose") if isinstance(self.identity.get("pose"), dict) else {}
                next_pose = copy.deepcopy(src_pose) if w == 1.0 else copy.deepcopy(cur_pose)
                src_bones = src_pose.get("manualBoneOffsets")
                if isinstance(src_bones, dict):
                    cur_bones = cur_pose.get("manualBoneOffsets") if isinstance(cur_pose.get("manualBoneOffsets"), dict) else {}
                    merged_bones: dict[str, dict[str, float]] = {}
                    for bone in sorted(set(cur_bones) | set(src_bones)):
                        cb = cur_bones.get(bone, {})
                        sb = src_bones.get(bone, {})
                        axes = {}
                        for axis in ("rx", "ry", "rz"):
                            cv = float(cb.get(axis, 0.0))
                            sv = float(sb.get(axis, 0.0))
                            axes[axis] = sv if w == 1.0 else cv * (1.0 - w) + sv * w
                        if any(abs(v) > 1e-12 for v in axes.values()):
                            merged_bones[bone] = axes
                    next_pose["manualBoneOffsets"] = merged_bones
                if next_pose != cur_pose:
                    pose_moved = True
                self.identity["pose"] = next_pose
            elif w == 1.0 and "pose" in self.identity:
                del self.identity["pose"]
                pose_moved = True

            src_drivers = source.identity.get("drivers")
            if isinstance(src_drivers, dict):
                cur_drivers = self.identity.get("drivers") if isinstance(self.identity.get("drivers"), dict) else {}
                next_drivers = dict(cur_drivers)
                for dk, dv in src_drivers.items():
                    if isinstance(dv, (int, float)):
                        cv = float(cur_drivers.get(dk, 0.0))
                        next_drivers[dk] = float(dv) if w == 1.0 else cv * (1.0 - w) + float(dv) * w
                if next_drivers != cur_drivers:
                    pose_moved = True
                self.identity["drivers"] = next_drivers
            if pose_moved:
                changed_sections.append("pose")

        if "parts" in normalised:
            next_parts = [copy.deepcopy(p) for p in source.parts]
            if next_parts != self.parts:
                self.parts = next_parts
                changed_sections.append("parts")

        if "fur" in normalised:
            next_fur = copy.deepcopy(source.fur)
            if next_fur != self.fur:
                self.fur = next_fur
                changed_sections.append("fur")

        if "materials" in normalised:
            next_mat = copy.deepcopy(source.materials)
            if next_mat != self.materials:
                self.materials = next_mat
                changed_sections.append("materials")

        return {
            "sections": normalised,
            "weight": w,
            "changed_sliders": changed_sliders,
            "changed_head_sliders": changed_head_sliders,
            "changed_sections": changed_sections,
        }


def blend_body_composition(
    character: Character,
    *,
    point: list[float] | tuple[float, float] | None = None,
    weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Evaluate the APP_BLUEPRINT §5.3 body composition triangle
    (mass <-> muscle <-> lean) onto ``character.sliders``."""
    if point is not None:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError("point must be a 2-element [x, y] sequence")
        x, y = float(point[0]), float(point[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("point coordinates must be finite numbers")
        x = max(0.0, min(1.0, x))
        y = max(0.0, min(1.0, y))
        total = x + y
        if total > 1.0:
            x /= total
            y /= total
        w_muscle, w_mass, w_lean = x, y, max(0.0, 1.0 - x - y)
    elif weights is not None:
        if not isinstance(weights, dict):
            raise ValueError("weights must be an object mapping axis -> number")
        w_mass = float(weights.get("mass", 0.0))
        w_muscle = float(weights.get("muscle", 0.0))
        w_lean = float(weights.get("lean", 0.0))
        for axis, val in (("mass", w_mass), ("muscle", w_muscle), ("lean", w_lean)):
            if not math.isfinite(val) or val < 0.0:
                raise ValueError(f"weight '{axis}' must be a non-negative finite number")
        total = w_mass + w_muscle + w_lean
        if total > 1.0:
            w_mass /= total
            w_muscle /= total
            w_lean /= total
    else:
        raise ValueError("body_composition blend requires 'point' [x, y] or 'weights'")

    updates = {
        "body.muscle": round(w_muscle, 4),
        "body.chubby": round(w_mass, 4),
        "body.himbo.lean": round(max(-1.0, min(1.0, w_lean - w_mass)), 4),
    }
    character.sliders.update(updates)
    return {
        "weights": {
            "mass": round(w_mass, 4),
            "muscle": round(w_muscle, 4),
            "lean": round(w_lean, 4),
        },
        "sliders": updates,
    }


def blend_species_poles(
    character: Character,
    *,
    weights: dict[str, float],
    poles: dict[str, Character],
) -> dict[str, Any]:
    """Evaluate the APP_BLUEPRINT §5.3 species pole blend: weighted linear
    interpolation of slider vectors (and ``head_sliders``) across ``poles``."""
    if not isinstance(weights, dict) or not weights:
        raise ValueError("species_poles blend requires a non-empty 'weights' mapping")
    positive: dict[str, float] = {}
    for pole_id, raw_w in weights.items():
        if not isinstance(raw_w, (int, float)) or isinstance(raw_w, bool) \
                or not math.isfinite(raw_w) or raw_w < 0.0:
            raise ValueError(f"pole weight for {pole_id!r} must be a non-negative finite number")
        if pole_id not in poles:
            raise ValueError(f"unknown pole preset: {pole_id!r}")
        if raw_w > 0.0:
            positive[pole_id] = float(raw_w)
    total = sum(positive.values())
    if total <= 0.0:
        raise ValueError("species_poles weights must sum to a positive number")
    norm = {k: v / total for k, v in positive.items()}

    all_sids: set[str] = set()
    all_head_sids: set[str] = set()
    for pid in norm:
        all_sids.update(poles[pid].sliders.keys())
        hs = (poles[pid].species_preset or {}).get("head_sliders")
        if isinstance(hs, dict):
            all_head_sids.update(hs.keys())

    blended_sliders: dict[str, float] = {}
    for sid in sorted(all_sids):
        val = sum(norm[pid] * float(poles[pid].sliders.get(sid, 0.0)) for pid in norm)
        if abs(val) > 1e-12:
            blended_sliders[sid] = round(val, 6)
    character.sliders = blended_sliders

    blended_head_sliders: dict[str, float] = {}
    for hk in sorted(all_head_sids):
        val = sum(
            norm[pid] * float(((poles[pid].species_preset or {}).get("head_sliders") or {}).get(hk, 0.0))
            for pid in norm
        )
        blended_head_sliders[hk] = round(val, 6)
    if blended_head_sliders:
        if character.species_preset is None:
            character.species_preset = {}
        character.species_preset["head_sliders"] = blended_head_sliders
        character.species_preset["blend_poles"] = {k: round(v, 4) for k, v in norm.items()}

    return {
        "weights": {k: round(v, 4) for k, v in norm.items()},
        "sliders": blended_sliders,
        "head_sliders": blended_head_sliders,
    }
