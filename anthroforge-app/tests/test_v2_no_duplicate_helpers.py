"""AST CI gate preventing exact duplicate Python helpers (>= 5 statements)
across ``anthroforge-app`` and ``anthroforge-v2``.

Three GLB-parser duplicate groups are explicitly allowlisted because they are
tracked for a separate GLB-parser consolidation pass:
- ``_quat_to_mat`` / ``quat_to_mat`` in ``export_glb.py`` & ``validate_glb.py``
- ``add_view`` in ``build_atlas.py`` & ``remap_glb.py``
- ``node_local`` in ``b20_inspect.py`` & ``reframe_panel.py``
"""

from __future__ import annotations

import ast
import copy
from collections import defaultdict
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
SCAN_ROOTS = (APP, WS / "anthroforge-v2")
SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache"}

GLB_PARSER_ALLOWLIST: frozenset[frozenset[tuple[str, str]]] = frozenset(
    {
        frozenset(
            {
                (
                    "anthroforge-v2/parts-lab/kaleaon-anatomy/scripts/export_glb.py",
                    "_quat_to_mat",
                ),
                ("anthroforge-v2/qa-gauntlet/validate_glb.py", "quat_to_mat"),
            }
        ),
        frozenset(
            {
                ("anthroforge-v2/fur-craft/a13-atlas/scripts/build_atlas.py", "add_view"),
                ("anthroforge-v2/fur-craft/a13-atlas/scripts/remap_glb.py", "add_view"),
            }
        ),
        frozenset(
            {
                (
                    "anthroforge-v2/model-craft/b20-critique/tools/b20_inspect.py",
                    "node_local",
                ),
                (
                    "anthroforge-v2/model-craft/b20-critique/tools/reframe_panel.py",
                    "node_local",
                ),
            }
        ),
    }
)


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return body[1:]
    return body


def _iter_python_files(roots: tuple[Path, ...] | list[Path]) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            files.append(path)
    return files


def find_duplicate_helpers(
    roots: tuple[Path, ...] | list[Path],
    *,
    base_dir: Path,
    min_statements: int = 5,
    allowlist: frozenset[frozenset[tuple[str, str]]] = GLB_PARSER_ALLOWLIST,
) -> list[list[tuple[str, str, int]]]:
    """Return groups of structurally identical functions (>= ``min_statements``
    excluding docstrings, ignoring function name and source locations) that
    appear in at least two distinct files and are not in ``allowlist``."""
    by_ast: dict[str, list[tuple[str, str, int]]] = defaultdict(list)

    for path in _iter_python_files(roots):
        rel = path.relative_to(base_dir).as_posix()
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = _strip_docstring(list(node.body))
            if len(body) < min_statements:
                continue
            clone = copy.deepcopy(node)
            clone.name = "__fn__"
            clone.body = body
            sig = ast.dump(clone, include_attributes=False)
            by_ast[sig].append((rel, node.name, node.lineno))

    duplicates: list[list[tuple[str, str, int]]] = []
    for occs in by_ast.values():
        distinct_files = {rel for rel, _, _ in occs}
        if len(distinct_files) < 2:
            continue
        key = frozenset((rel, fn_name) for rel, fn_name, _ in occs)
        if key in allowlist:
            continue
        duplicates.append(sorted(occs))
    duplicates.sort()
    return duplicates


def test_no_uncovered_duplicate_helpers_in_app_and_v2():
    """Zero uncovered >= 5-statement duplicate Python helpers exist across
    ``anthroforge-app`` and ``anthroforge-v2``."""
    dups = find_duplicate_helpers(SCAN_ROOTS, base_dir=WS)
    if dups:
        lines = ["Found uncovered duplicate Python helper groups (>= 5 statements):"]
        for i, group in enumerate(dups, 1):
            locs = ", ".join(f"{rel}:{ln} ({fn})" for rel, fn, ln in group)
            lines.append(f"  {i}. {locs}")
        raise AssertionError("\n".join(lines))


def test_duplicate_helper_gate_rejects_new_five_statement_duplicate(tmp_path: Path):
    """Regression test: adding a new >= 5-statement duplicate across two files
    is rejected even when renamed or given different docstrings, while a
    4-statement helper is below threshold."""
    a = tmp_path / "mod_a.py"
    b = tmp_path / "mod_b.py"
    a.write_text(
        'def helper_alpha(xs):\n'
        '    """Doc A."""\n'
        '    total = 0\n'
        '    for x in xs:\n'
        '        if x > 0:\n'
        '            total += x\n'
        '    scale = max(len(xs), 1)\n'
        '    out = total / scale\n'
        '    return out\n'
        '\n'
        'def tiny(x):\n'
        '    a = x + 1\n'
        '    b = a * 2\n'
        '    c = b - 3\n'
        '    return c\n',
        encoding="utf-8",
    )
    b.write_text(
        'def helper_beta(xs):\n'
        '    """Different docstring B."""\n'
        '    total = 0\n'
        '    for x in xs:\n'
        '        if x > 0:\n'
        '            total += x\n'
        '    scale = max(len(xs), 1)\n'
        '    out = total / scale\n'
        '    return out\n'
        '\n'
        'def tiny_copy(x):\n'
        '    a = x + 1\n'
        '    b = a * 2\n'
        '    c = b - 3\n'
        '    return c\n',
        encoding="utf-8",
    )

    dups = find_duplicate_helpers([tmp_path], base_dir=tmp_path, allowlist=frozenset())
    assert len(dups) == 1
    assert [(rel, fn) for rel, fn, _ in dups[0]] == [
        ("mod_a.py", "helper_alpha"),
        ("mod_b.py", "helper_beta"),
    ]


def test_duplicate_helper_gate_respects_exact_allowlist(tmp_path: Path):
    """Allowlist entries match exact ``(rel_path, func_name)`` pairs so new
    duplicates added to allowlisted files are still caught."""
    a = tmp_path / "p1.py"
    b = tmp_path / "p2.py"
    body = (
        "    s = 0\n"
        "    for v in vals:\n"
        "        s += v\n"
        "    n = len(vals)\n"
        "    m = max(n, 1)\n"
        "    return s / m\n"
    )
    a.write_text(f"def allowed_fn(vals):\n{body}\ndef extra_fn(vals):\n{body}", encoding="utf-8")
    b.write_text(f"def allowed_fn(vals):\n{body}\ndef extra_fn(vals):\n{body}", encoding="utf-8")

    allow = frozenset({frozenset({("p1.py", "allowed_fn"), ("p2.py", "allowed_fn")})})
    dups = find_duplicate_helpers([tmp_path], base_dir=tmp_path, allowlist=allow)
    assert len(dups) == 1
    assert [(rel, fn) for rel, fn, _ in dups[0]] == [
        ("p1.py", "allowed_fn"),
        ("p1.py", "extra_fn"),
        ("p2.py", "allowed_fn"),
        ("p2.py", "extra_fn"),
    ]
