"""Append-only sidecar journal for persistent undo/redo on `.afchar.json` files.

Implements APP_BLUEPRINT §5.7 ("Undo, journal, autosave"):
- Every committed save appends a JSONL entry (``commit`` with ``before`` and
  ``after`` snapshots) to a portable sidecar file next to the `.afchar.json`
  record (Rule HF8: local user custody, no cloud account required).
- ``undo`` and ``redo`` walk the replayed timeline, atomically replace the
  target `.afchar.json` via :meth:`Character.save`, and append an ``undo`` or
  ``redo`` entry to the sidecar journal so yesterday's session stays undoable
  today.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .character import Character
from .errors import SchemaError


def journal_path_for(path: str | Path) -> Path:
    """Return the sidecar append-only JSONL journal path for a character file."""
    p = Path(path)
    return p.with_name(p.name + ".journal.jsonl")


@dataclass
class JournalState:
    """Replayed state of an append-only character sidecar journal."""

    history: list[dict[str, Any]] = field(default_factory=list)
    cursor: int = -1
    seq: int = 0

    @property
    def can_undo(self) -> bool:
        return self.cursor > 0

    @property
    def can_redo(self) -> bool:
        return 0 <= self.cursor < len(self.history) - 1

    @property
    def current(self) -> dict[str, Any] | None:
        if 0 <= self.cursor < len(self.history):
            return self.history[self.cursor]
        return None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _append_journal_entry(jpath: Path, entry: dict[str, Any]) -> None:
    """Append a single JSONL record to ``jpath`` with flush + fsync."""
    jpath.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with jpath.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def read_journal(path: str | Path) -> JournalState:
    """Replay the append-only sidecar journal for ``path``.

    Raises :class:`SchemaError` naming the journal file and line number if an
    entry is malformed.
    """
    jpath = journal_path_for(path)
    state = JournalState()
    if not jpath.is_file():
        return state

    try:
        raw_lines = jpath.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SchemaError(f"cannot read journal file {jpath}: {exc}") from exc

    for lineno, line in enumerate(raw_lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            entry = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise SchemaError(
                f"journal file {jpath} line {lineno} is not valid JSON: {exc}"
            ) from exc
        if not isinstance(entry, dict):
            raise SchemaError(
                f"journal file {jpath} line {lineno}: entry must be a JSON object"
            )
        op = entry.get("op")
        seq = entry.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool):
            state.seq = max(state.seq, seq)
        else:
            state.seq += 1

        if op == "commit":
            after = entry.get("after")
            if not isinstance(after, dict):
                raise SchemaError(
                    f"journal file {jpath} line {lineno}: 'commit' entry missing 'after' object"
                )
            before = entry.get("before")
            if not state.history and isinstance(before, dict):
                state.history = [before]
                state.cursor = 0
            if state.cursor < len(state.history) - 1:
                state.history = state.history[: state.cursor + 1]
            state.history.append(after)
            state.cursor = len(state.history) - 1
        elif op == "undo":
            steps = entry.get("steps", 1)
            if not isinstance(steps, int) or isinstance(steps, bool) or steps < 1:
                raise SchemaError(
                    f"journal file {jpath} line {lineno}: 'undo' entry has invalid 'steps'"
                )
            if state.history:
                state.cursor = max(0, state.cursor - steps)
        elif op == "redo":
            steps = entry.get("steps", 1)
            if not isinstance(steps, int) or isinstance(steps, bool) or steps < 1:
                raise SchemaError(
                    f"journal file {jpath} line {lineno}: 'redo' entry has invalid 'steps'"
                )
            if state.history:
                state.cursor = min(len(state.history) - 1, state.cursor + steps)
        else:
            raise SchemaError(
                f"journal file {jpath} line {lineno}: unknown journal op {op!r}"
            )

    return state


def save_character_with_journal(
    character: Character,
    path: str | Path,
    *,
    label: str = "character_save",
) -> dict[str, Any]:
    """Atomically save ``character`` to ``path`` and append a commit to its journal."""
    target = Path(path)
    jpath = journal_path_for(target)
    state = read_journal(target)

    before_dict: dict[str, Any] | None = None
    if target.is_file():
        before_dict = Character.load(target).to_dict()

    saved_path = character.save(target)
    after_dict = character.to_dict()

    if not state.history and before_dict is not None:
        state.history = [before_dict]
        state.cursor = 0
    if state.cursor < len(state.history) - 1:
        state.history = state.history[: state.cursor + 1]
    state.history.append(after_dict)
    state.cursor = len(state.history) - 1
    next_seq = state.seq + 1

    _append_journal_entry(
        jpath,
        {
            "seq": next_seq,
            "ts": _utc_now_iso(),
            "op": "commit",
            "label": label,
            "character_id": character.id,
            "before": before_dict,
            "after": after_dict,
        },
    )

    return {
        "ok": True,
        "path": str(saved_path),
        "journal_path": str(jpath),
        "character_id": character.id,
        "seq": next_seq,
        "cursor": state.cursor,
        "history_length": len(state.history),
        "can_undo": state.can_undo,
        "can_redo": state.can_redo,
    }


def _validate_steps(steps: int) -> int:
    if not isinstance(steps, int) or isinstance(steps, bool) or steps < 1:
        raise ValueError("steps must be a positive integer")
    return steps


def undo_character(path: str | Path, *, steps: int = 1) -> dict[str, Any]:
    """Walk backward in ``path``'s sidecar journal and atomically update ``path``."""
    steps = _validate_steps(steps)
    target = Path(path)
    jpath = journal_path_for(target)
    state = read_journal(target)

    if not state.can_undo:
        return {
            "ok": False,
            "changed": False,
            "reason": "nothing to undo",
            "path": str(target),
            "journal_path": str(jpath),
            "cursor": state.cursor,
            "history_length": len(state.history),
            "can_undo": False,
            "can_redo": state.can_redo,
        }

    new_cursor = max(0, state.cursor - steps)
    actual_steps = state.cursor - new_cursor
    target_record = state.history[new_cursor]
    character = Character.from_dict(target_record)
    character.save(target)

    next_seq = state.seq + 1
    _append_journal_entry(
        jpath,
        {
            "seq": next_seq,
            "ts": _utc_now_iso(),
            "op": "undo",
            "steps": actual_steps,
            "cursor": new_cursor,
            "character_id": character.id,
        },
    )

    state.cursor = new_cursor
    return {
        "ok": True,
        "changed": True,
        "steps": actual_steps,
        "path": str(target),
        "journal_path": str(jpath),
        "character_id": character.id,
        "character": character.to_dict(),
        "seq": next_seq,
        "cursor": state.cursor,
        "history_length": len(state.history),
        "can_undo": state.can_undo,
        "can_redo": state.can_redo,
    }


def redo_character(path: str | Path, *, steps: int = 1) -> dict[str, Any]:
    """Walk forward in ``path``'s sidecar journal and atomically update ``path``."""
    steps = _validate_steps(steps)
    target = Path(path)
    jpath = journal_path_for(target)
    state = read_journal(target)

    if not state.can_redo:
        return {
            "ok": False,
            "changed": False,
            "reason": "nothing to redo",
            "path": str(target),
            "journal_path": str(jpath),
            "cursor": state.cursor,
            "history_length": len(state.history),
            "can_undo": state.can_undo,
            "can_redo": False,
        }

    new_cursor = min(len(state.history) - 1, state.cursor + steps)
    actual_steps = new_cursor - state.cursor
    target_record = state.history[new_cursor]
    character = Character.from_dict(target_record)
    character.save(target)

    next_seq = state.seq + 1
    _append_journal_entry(
        jpath,
        {
            "seq": next_seq,
            "ts": _utc_now_iso(),
            "op": "redo",
            "steps": actual_steps,
            "cursor": new_cursor,
            "character_id": character.id,
        },
    )

    state.cursor = new_cursor
    return {
        "ok": True,
        "changed": True,
        "steps": actual_steps,
        "path": str(target),
        "journal_path": str(jpath),
        "character_id": character.id,
        "character": character.to_dict(),
        "seq": next_seq,
        "cursor": state.cursor,
        "history_length": len(state.history),
        "can_undo": state.can_undo,
        "can_redo": state.can_redo,
    }
