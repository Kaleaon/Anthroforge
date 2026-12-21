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

import json
import math
import os
import secrets
import tempfile
import time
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
    "materials", "identity", "provenance",
})

DEFAULT_BODY_PLAN = "plan.biped"
DEFAULT_LEG_STYLE = "plantigrade"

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
