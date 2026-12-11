"""Append-only sidecar journal: commit, undo, redo, branching, and persistence."""

import json

import pytest

from core.character import Character
from core.errors import SchemaError
from core.journal import (
    journal_path_for,
    read_journal,
    redo_character,
    save_character_with_journal,
    undo_character,
)


def _make_char(name: str, belly: float) -> Character:
    return Character(
        name=name,
        sliders={"body.belly.protrusion": belly},
        id="chr_00000000000000000000000099",
    )


def test_journal_commit_undo_redo_is_append_only_and_persistent(tmp_path):
    target = tmp_path / "sen.afchar.json"
    jpath = journal_path_for(target)

    r1 = save_character_with_journal(_make_char("Step 1", 0.1), target, label="step_1")
    assert r1["ok"] is True
    assert r1["cursor"] == 0
    assert r1["can_undo"] is False
    assert r1["can_redo"] is False
    assert jpath.is_file()

    r2 = save_character_with_journal(_make_char("Step 2", 0.4), target, label="step_2")
    assert r2["cursor"] == 1
    assert r2["can_undo"] is True

    r3 = save_character_with_journal(_make_char("Step 3", 0.8), target, label="step_3")
    assert r3["cursor"] == 2
    assert Character.load(target).name == "Step 3"
    assert len(jpath.read_text(encoding="utf-8").splitlines()) == 3

    # Undo one step -> Step 2 (appends an 'undo' entry; log grows to 4 lines).
    u1 = undo_character(target)
    assert u1["ok"] is True
    assert u1["changed"] is True
    assert u1["cursor"] == 1
    assert u1["can_undo"] is True
    assert u1["can_redo"] is True
    assert Character.load(target).name == "Step 2"
    assert Character.load(target).sliders["body.belly.protrusion"] == 0.4
    assert len(jpath.read_text(encoding="utf-8").splitlines()) == 4

    # Undo again -> Step 1.
    u2 = undo_character(target)
    assert u2["ok"] is True
    assert u2["cursor"] == 0
    assert u2["can_undo"] is False
    assert u2["can_redo"] is True
    assert Character.load(target).name == "Step 1"

    # Undo past start -> clean non-destructive no-op.
    u3 = undo_character(target)
    assert u3["ok"] is False
    assert u3["changed"] is False
    assert Character.load(target).name == "Step 1"

    # Redo two steps -> Step 3.
    re = redo_character(target, steps=2)
    assert re["ok"] is True
    assert re["steps"] == 2
    assert re["cursor"] == 2
    assert re["can_redo"] is False
    assert Character.load(target).name == "Step 3"

    # Fresh read_journal replays the exact same state across sessions.
    replayed = read_journal(target)
    assert replayed.cursor == 2
    assert len(replayed.history) == 3
    assert replayed.current["name"] == "Step 3"


def test_journal_seeds_preexisting_file_and_branches_after_undo(tmp_path):
    target = tmp_path / "existing.afchar.json"
    _make_char("Original", 0.0).save(target)
    assert not journal_path_for(target).exists()

    # First journaled save over an existing file records 'before' so it is undoable.
    r1 = save_character_with_journal(_make_char("Edit A", 0.5), target, label="edit_a")
    assert r1["can_undo"] is True
    assert r1["cursor"] == 1

    u1 = undo_character(target)
    assert u1["ok"] is True
    assert Character.load(target).name == "Original"

    # Saving a new edit after undo branches history and clears redo tail.
    r2 = save_character_with_journal(_make_char("Edit B", 0.9), target, label="edit_b")
    assert r2["cursor"] == 1
    assert r2["can_undo"] is True
    assert r2["can_redo"] is False

    re = redo_character(target)
    assert re["ok"] is False
    assert re["changed"] is False
    assert Character.load(target).name == "Edit B"


def test_corrupt_journal_line_raises_schema_error(tmp_path):
    target = tmp_path / "bad.afchar.json"
    jpath = journal_path_for(target)
    jpath.write_text(json.dumps({"op": "commit", "after": {}}) + "\n{not json\n", encoding="utf-8")
    with pytest.raises(SchemaError, match="line 2"):
        read_journal(target)
