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


V2_COMMON_HEAD_MODULES: tuple[tuple[str, Path], ...] = (
    ("v2_common.head_measure", WS / "anthroforge-v2" / "v2_common" / "head_measure.py"),
    ("v2_common.head_mouth", WS / "anthroforge-v2" / "v2_common" / "head_mouth.py"),
)

# Pre-existing historical scripts in base-head-v2/v3 and build/inspect scripts
# outside the refactored base-head-v4/v5/v6 measurement and mouth-open scripts.
# Exact (rel_path, fn_name) matching guarantees any new script (e.g. base-head-v7)
# or any helper copied into the refactored scripts fails immediately.
BASE_HEAD_LEGACY_REDEF_ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    {
        ("anthroforge-v2/base-head-v3/work/stageB_measure.py", "cent"),
        ("anthroforge-v2/base-head-v3/work/stageC_neutralise.py", "cent"),
        ("anthroforge-v2/base-head-v3/work/stageC_neutralise.py", "measure"),
        ("anthroforge-v2/base-head-v3/work/stageF_final.py", "cent"),
        ("anthroforge-v2/base-head-v3/work/stageF_final.py", "measure"),
        ("anthroforge-v2/base-head-v4/work/build_v4.py", "key5"),
        ("anthroforge-v2/base-head-v4/work/build_v4b.py", "bvh"),
        ("anthroforge-v2/base-head-v4/work/diag_e.py", "cent"),
        ("anthroforge-v2/base-head-v5/work/inspect_v5.py", "world_verts"),
    }
)

BASE_HEAD_LEGACY_DUP_ALLOWLIST: frozenset[frozenset[tuple[str, str]]] = frozenset(
    {
        frozenset(
            {
                ("anthroforge-v2/base-head-v2/build_base_head_v2.py", "shoot"),
                ("anthroforge-v2/base-head-v3/work/stageG2_render.py", "shoot"),
                ("anthroforge-v2/base-head-v3/work/stageG_render.py", "shoot"),
            }
        ),
        frozenset(
            {
                ("anthroforge-v2/base-head-v3/work/stageB2_render.py", "mat"),
                ("anthroforge-v2/base-head-v3/work/stageB_measure.py", "mat"),
            }
        ),
        frozenset(
            {
                ("anthroforge-v2/base-head-v3/work/stageB_measure.py", "cent"),
                ("anthroforge-v2/base-head-v3/work/stageC_neutralise.py", "cent"),
                ("anthroforge-v2/base-head-v3/work/stageF_final.py", "cent"),
                ("anthroforge-v2/base-head-v4/work/diag_e.py", "cent"),
            }
        ),
        frozenset(
            {
                ("anthroforge-v2/base-head-v3/work/stageG2_render.py", "append_from"),
                ("anthroforge-v2/base-head-v3/work/stageG_render.py", "append_from"),
                ("anthroforge-v2/base-head-v3/work/stageH_compare.py", "append_from"),
            }
        ),
        frozenset(
            {
                ("anthroforge-v2/base-head-v3/work/stageG2_render.py", "unpose"),
                ("anthroforge-v2/base-head-v3/work/stageG_render.py", "unpose"),
            }
        ),
        frozenset(
            {
                ("anthroforge-v2/base-head-v4/work/build_v4.py", "addv"),
                ("anthroforge-v2/base-head-v5/work/build_v5.py", "addv"),
                ("anthroforge-v2/base-head-v6/work/build_v6.py", "addv"),
            }
        ),
        frozenset(
            {
                ("anthroforge-v2/base-head-v4/work/build_v4b.py", "muscle_test"),
                ("anthroforge-v2/base-head-v5/work/build_v5.py", "muscle_test"),
            }
        ),
    }
)


def exported_head_helpers() -> dict[str, str]:
    """Return ``{helper_name: canonical_module}`` for public exports of
    ``v2_common.head_measure`` and ``v2_common.head_mouth``."""
    exports: dict[str, str] = {}
    for mod_name, mod_path in V2_COMMON_HEAD_MODULES:
        tree = ast.parse(mod_path.read_text(encoding="utf-8"), filename=mod_path.as_posix())
        explicit_all: list[str] | None = None
        top_funcs: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                top_funcs.append(node.name)
            elif (
                isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets)
                and isinstance(node.value, (ast.List, ast.Tuple))
            ):
                explicit_all = [
                    elt.value
                    for elt in node.value.elts
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                ]
        for name in (explicit_all if explicit_all is not None else top_funcs):
            exports[name] = mod_name
    return exports


def find_redefined_exports(
    roots: tuple[Path, ...] | list[Path],
    *,
    base_dir: Path,
    exports: dict[str, str],
    allowlist: frozenset[tuple[str, str]] = BASE_HEAD_LEGACY_REDEF_ALLOWLIST,
) -> list[tuple[str, str, int, str]]:
    """Return ``(rel_path, fn_name, lineno, canonical_module)`` for any function
    defined under ``roots`` whose name collides with an exported canonical helper."""
    hits: list[tuple[str, str, int, str]] = []
    for path in _iter_python_files(roots):
        rel = path.relative_to(base_dir).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            canonical = exports.get(node.name)
            if canonical is None:
                continue
            if (rel, node.name) in allowlist:
                continue
            hits.append((rel, node.name, node.lineno, canonical))
    hits.sort()
    return hits


def _base_head_roots() -> list[Path]:
    return sorted((WS / "anthroforge-v2").glob("base-head-v*"))


def test_base_head_scripts_do_not_redefine_v2_common_head_helpers():
    """Scoped CI gate: ``base-head-v*`` scripts must import canonical helpers
    from ``v2_common.head_measure`` / ``v2_common.head_mouth`` instead of
    redefining them locally."""
    exports = exported_head_helpers()
    assert len(exports) >= 18
    hits = find_redefined_exports(_base_head_roots(), base_dir=WS, exports=exports)
    if hits:
        lines = ["Found base-head-v* scripts redefining canonical v2_common head helpers:"]
        for rel, fn, ln, canonical in hits:
            lines.append(f"  - {rel}:{ln} redefines `{fn}` (import from `{canonical}` instead)")
        raise AssertionError("\n".join(lines))


def test_no_uncovered_duplicate_helpers_in_base_head_scripts():
    """Scoped CI gate: zero uncovered >= 3-statement duplicate helpers within
    ``anthroforge-v2/base-head-v*``."""
    dups = find_duplicate_helpers(
        _base_head_roots(),
        base_dir=WS,
        min_statements=3,
        allowlist=BASE_HEAD_LEGACY_DUP_ALLOWLIST,
    )
    if dups:
        lines = ["Found uncovered duplicate Python helpers (>= 3 statements) in base-head-v*:"]
        for i, group in enumerate(dups, 1):
            locs = ", ".join(f"{rel}:{ln} ({fn})" for rel, fn, ln in group)
            lines.append(f"  {i}. {locs}")
        raise AssertionError("\n".join(lines))


def test_scoped_base_head_gate_rejects_redefinition_and_short_duplicates(tmp_path: Path):
    """Regression test: redefining an exported head helper or duplicating a
    3-statement helper in a new ``base-head-v7`` script is rejected."""
    v7 = tmp_path / "base-head-v7" / "work"
    v8 = tmp_path / "base-head-v8" / "work"
    v7.mkdir(parents=True)
    v8.mkdir(parents=True)

    (v7 / "measure_v7.py").write_text(
        "def section(P, F, y):\n"
        "    return None\n"
        "\n"
        "def custom_three(xs):\n"
        "    a = xs[0]\n"
        "    b = a + 1\n"
        "    return b\n",
        encoding="utf-8",
    )
    (v8 / "measure_v8.py").write_text(
        "def strip_strain(P0, P1, tris):\n"
        "    return {}\n"
        "\n"
        "def custom_three_copy(xs):\n"
        "    a = xs[0]\n"
        "    b = a + 1\n"
        "    return b\n",
        encoding="utf-8",
    )

    exports = exported_head_helpers()
    redefs = find_redefined_exports([v7.parent, v8.parent], base_dir=tmp_path, exports=exports, allowlist=frozenset())
    assert [(rel, fn, canonical) for rel, fn, _, canonical in redefs] == [
        ("base-head-v7/work/measure_v7.py", "section", "v2_common.head_measure"),
        ("base-head-v8/work/measure_v8.py", "strip_strain", "v2_common.head_mouth"),
    ]

    dups = find_duplicate_helpers(
        [v7.parent, v8.parent],
        base_dir=tmp_path,
        min_statements=3,
        allowlist=frozenset(),
    )
    assert len(dups) == 1
    assert [(rel, fn) for rel, fn, _ in dups[0]] == [
        ("base-head-v7/work/measure_v7.py", "custom_three"),
        ("base-head-v8/work/measure_v8.py", "custom_three_copy"),
    ]


CONSOLIDATED_REPAIR_SCRIPTS: dict[str, set[str]] = {
    "anthroforge-app/scripts/build_instance_packs.py": {"repair_inc"},
    "anthroforge-v2/hyper/scripts/build_hyper_proof.py": {"repair_quantised"},
    "anthroforge-v2/hyper/scripts/fix_coupling_defects.py": {"repair_quantised"},
    "anthroforge-v2/first-proof/scripts/build_belly_v2.py": {"repair_attenuated"},
    "anthroforge-v2/first-proof/scripts/build_belly_v3.py": {"repair_attenuated"},
    "anthroforge-v2/first-proof/scripts/build_belly_v4.py": {"repair_attenuated"},
    "anthroforge-v2/first-proof/scripts/build_belly_v5.py": {"graph_smooth", "repair_attenuated"},
    "anthroforge-v2/first-proof/scripts/build_belly_v51.py": {"graph_smooth", "repair_attenuated"},
    "anthroforge-v2/first-proof/scripts/build_belly_v52.py": {"repair_attenuated"},
    "anthroforge-v2/first-proof/scripts/build_target.py": {"relax_folds"},
    "anthroforge-v2/masculine-base/scripts/build_masculine.py": {"relax_folds"},
}

FORBIDDEN_LOCAL_REPAIR_DEFS: frozenset[str] = frozenset(
    {
        "_body_edges",
        "_repair_increment",
        "fold_repair_q",
        "repair",
        "repair_inc",
        "graph_smooth",
        "graph_smooth_support",
        "bad_faces",
        "relax_folds",
    }
)


def _has_inline_fold_repair_loop(tree: ast.AST) -> bool:
    """Detect inline fold-repair attenuation or relaxation ``for`` loops."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.For):
            continue
        names = {
            n.id for n in ast.walk(node) if isinstance(n, ast.Name)
        }
        # Attenuation loop pattern (bad_verts/badv + att *= ...)
        has_att_mult = any(
            isinstance(n, ast.AugAssign)
            and isinstance(n.op, ast.Mult)
            and isinstance(n.target, ast.Subscript)
            and isinstance(n.target.value, ast.Name)
            and n.target.value.id == "att"
            for n in ast.walk(node)
        )
        if has_att_mult and ({"bad_verts", "badv"} & names):
            return True
        # Relaxation loop pattern (bad_verts + grow + Lop @ ...)
        has_matmul_lop = any(
            isinstance(n, ast.BinOp)
            and isinstance(n.op, ast.MatMult)
            and isinstance(n.left, ast.Name)
            and n.left.id == "Lop"
            for n in ast.walk(node)
        )
        if has_matmul_lop and {"bad_verts", "grow"}.issubset(names):
            return True
    return False


def _is_smoothing_helper(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Detect local Laplacian smoothing helpers (``for`` loop with ``@`` matmul)."""
    has_for = any(isinstance(n, ast.For) for n in ast.walk(fn))
    has_matmul = any(
        isinstance(n, ast.BinOp) and isinstance(n.op, ast.MatMult)
        for n in ast.walk(fn)
    )
    return has_for and has_matmul


def test_eleven_scripts_delegate_fold_repair_and_smoothing():
    """None of the eleven consolidated body/pack scripts define local fold-repair
    helpers, duplicate 3-statement smoothing helpers, or inline fold-repair loops;
    each imports and calls its canonical repair helper."""
    by_3stmt_smooth: dict[str, list[tuple[str, str, int]]] = defaultdict(list)

    for rel, required_helpers in CONSOLIDATED_REPAIR_SCRIPTS.items():
        path = WS / rel
        assert path.is_file(), f"missing script: {rel}"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel)

        imported: set[str] = set()
        defined: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    imported.add(alias.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defined.add(node.name)
                body = _strip_docstring(list(node.body))
                if len(body) >= 3 and _is_smoothing_helper(node):
                    clone = copy.deepcopy(node)
                    clone.name = "__fn__"
                    clone.body = body
                    sig = ast.dump(clone, include_attributes=False)
                    by_3stmt_smooth[sig].append((rel, node.name, node.lineno))

        forbidden = defined & FORBIDDEN_LOCAL_REPAIR_DEFS
        assert not forbidden, f"{rel} still defines local repair/smoothing helper(s): {sorted(forbidden)}"
        assert not _has_inline_fold_repair_loop(tree), f"{rel} still contains an inline fold-repair loop"
        missing = required_helpers - imported
        assert not missing, f"{rel} does not import canonical helper(s): {sorted(missing)}"

    # Zero duplicate >= 3-statement smoothing helpers across the 11 scripts.
    dups_3 = [
        sorted(occs)
        for occs in by_3stmt_smooth.values()
        if len({rel for rel, _, _ in occs}) >= 2
    ]
    assert not dups_3, f"Found duplicate >= 3-statement smoothing helpers across consolidated scripts: {dups_3}"

