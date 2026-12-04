#!/usr/bin/env python3
"""Measure coupling and cohesion proxies for a Python package.

Stdlib only (``ast``, ``tokenize``). From the cellpy repo root::

    uv run .issueflows/00-tools/coupling_cohesion_scan.py src/cellpy
    uv run .issueflows/00-tools/coupling_cohesion_scan.py src/cellpy --json /tmp/cc.json

The numbers are structural proxies (size, import edges, cycles, fan-in/out,
lazy imports, isinstance / instrument-name branches, repeated function
shapes). They do not by themselves prove a design is good or bad.

Runtime import edges are module-body imports, including imports inside
``try`` / ``if``, and excluding ``TYPE_CHECKING`` guards and
``if __name__ == "__main__"`` demo blocks. A *cycle dodge* is a
function-body import A→B where the runtime graph already has a path B→A.
Instrument-name branches include string equality and membership tests
against a list, tuple, or set of loader ids.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
import tokenize
from collections import defaultdict
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path


# Instrument framework modules: their names are not vendor format ids.
_FRAMEWORK_STEMS = frozenset(
    {
        "__init__",
        "base",
        "contract",
        "registry",
        "hooks",
        "harmonize",
        "declarations",
        "config_declarations",
        "incremental",
        "testing",
        "_aux_map",
    }
)

_CATEGORY_ROOTS = {
    "io": frozenset(
        {
            "pathlib",
            "os",
            "shutil",
            "h5py",
            "tables",
            "openpyxl",
            "csv",
            "json",
            "pickle",
            "sqlite3",
            "pyodbc",
            "sqlalchemy",
            "fsspec",
            "upath",
            "zipfile",
            "gzip",
            "tempfile",
            "io",
        }
    ),
    "dataframe": frozenset({"pandas", "polars", "numpy", "scipy", "duckdb", "pyarrow"}),
    "plot": frozenset({"matplotlib", "plotly", "bokeh", "seaborn", "kaleido"}),
    "cli": frozenset({"click", "argparse", "rich", "typer", "questionary"}),
    "net": frozenset({"requests", "httpx", "urllib", "smbclient", "paramiko", "ftplib"}),
}

# Second path component under the package → reporting bucket.
# ``readers.instruments`` is split out because that boundary is the loader seam.
_PACKAGE_BUCKETS = (
    "readers.instruments",
    "readers.cellpy_file",
    "readers.metadata_sources",
    "plotting.backends",
    "plotting.prepare",
    "parameters.legacy",
    "batch",
    "readers",
    "plotting",
    "parameters",
    "utils",
    "exporters",
    "internals",
    "libs",
    "collect",
    "filters",
    "config",
    "cli",
)


def _package_bucket(module: str) -> str:
    rest = module.split(".", 1)[1] if "." in module else module
    for bucket in _PACKAGE_BUCKETS:
        if rest == bucket or rest.startswith(bucket + "."):
            return bucket
    head = rest.split(".", 1)[0]
    if head in {"cli", "cli_api", "cli_plugins", "cli_ui"}:
        return "cli"
    return head


def _line_sets(source: str) -> tuple[set[int], set[int]]:
    """Return (code line numbers, comment-only line numbers). 1-based."""
    code: set[int] = set()
    comment: set[int] = set()
    try:
        tokens = tokenize.tokenize(BytesIO(source.encode("utf-8")).readline)
        for tok in tokens:
            if tok.type == tokenize.COMMENT:
                comment.add(tok.start[0])
            elif tok.type not in (
                tokenize.NL,
                tokenize.NEWLINE,
                tokenize.ENCODING,
                tokenize.ENDMARKER,
                tokenize.INDENT,
                tokenize.DEDENT,
                tokenize.COMMENT,
            ):
                code.add(tok.start[0])
    except (tokenize.TokenError, SyntaxError, IndentationError):
        for i, line in enumerate(source.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                comment.add(i)
            else:
                code.add(i)
    comment_only = comment - code
    return code, comment_only


def _span_code_lines(code_lines: set[int], start: int, end: int) -> int:
    return sum(1 for n in range(start, end + 1) if n in code_lines)


def _complexity(node: ast.AST) -> int:
    """McCabe-style complexity. Nested function and class bodies are excluded."""
    score = 1

    def walk(current: ast.AST) -> None:
        nonlocal score
        for child in ast.iter_child_nodes(current):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(
                child,
                (
                    ast.If,
                    ast.For,
                    ast.AsyncFor,
                    ast.While,
                    ast.ExceptHandler,
                    ast.With,
                    ast.AsyncWith,
                    ast.Assert,
                    ast.IfExp,
                ),
            ):
                score += 1
            elif isinstance(child, ast.BoolOp):
                score += max(len(child.values) - 1, 0)
            elif isinstance(child, ast.match_case):
                score += 1
            elif isinstance(child, ast.comprehension):
                score += len(child.ifs)
            walk(child)

    walk(node)
    return score


def _root_name(node: ast.AST) -> str | None:
    current = node
    while isinstance(current, ast.Attribute):
        current = current.value
    if isinstance(current, ast.Name):
        return current.id
    return None


def _is_type_checking(test: ast.AST) -> bool:
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def _is_main_guard(test: ast.AST) -> bool:
    """True for ``if __name__ == "__main__"`` (demo blocks, not library code)."""
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq):
        return False
    if len(test.comparators) != 1:
        return False
    left, right = test.left, test.comparators[0]

    def is_dunder_name(node: ast.AST) -> bool:
        return isinstance(node, ast.Name) and node.id == "__name__"

    def is_main(node: ast.AST) -> bool:
        return isinstance(node, ast.Constant) and node.value == "__main__"

    return (is_dunder_name(left) and is_main(right)) or (is_main(left) and is_dunder_name(right))


def _string_constants(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        found: list[str] = []
        for elt in node.elts:
            found.extend(_string_constants(elt))
        return found
    return []


def _call_name(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _structural_fingerprint(node: ast.AST) -> tuple[str, int]:
    parts: list[str] = []

    def walk(current: ast.AST, top: bool) -> None:
        if not top and isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            parts.append(type(current).__name__)
            return
        parts.append(type(current).__name__)
        for child in ast.iter_child_nodes(current):
            walk(child, False)

    walk(node, True)
    digest = hashlib.sha1(" ".join(parts).encode("utf-8")).hexdigest()[:12]
    return digest, len(parts)


@dataclass
class FuncRec:
    module: str
    qualname: str
    name: str
    lineno: int
    end_lineno: int
    code_lines: int
    complexity: int
    n_args: int
    is_method: bool


@dataclass
class ClassRec:
    module: str
    name: str
    lineno: int
    end_lineno: int
    code_lines: int
    n_methods: int
    n_public_methods: int
    n_self_attrs: int
    bases: list[str] = field(default_factory=list)
    method_names: list[str] = field(default_factory=list)


@dataclass
class ImportRec:
    source: str
    target: str
    lineno: int
    kind: str  # module | function | class
    function: str | None
    type_checking: bool
    in_try: bool


def _base_name(node: ast.expr) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return type(node).__name__


def _discover(root: Path) -> dict[str, Path]:
    modules: dict[str, Path] = {}
    root = root.resolve()
    # Package name is the directory name (``cellpy``), even under ``src/``.
    pkg = root.name
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root)
        parts = list(rel.parts)
        if parts[-1] == "__init__.py":
            parts = parts[:-1]
        else:
            parts[-1] = parts[-1][:-3]
        name = ".".join([pkg, *parts]) if parts else pkg
        modules[name] = path
    return modules


def _parent_package(module: str, is_package: bool) -> list[str]:
    parts = module.split(".")
    if is_package:
        return parts
    return parts[:-1]


def _resolve_import_from(
    module: str,
    is_package: bool,
    node: ast.ImportFrom,
    known: set[str],
) -> list[str]:
    if node.level:
        parts = _parent_package(module, is_package)
        up = node.level - 1
        if up:
            if up > len(parts):
                return []
            parts = parts[:-up]
        if node.module:
            parts.extend(node.module.split("."))
        base = ".".join(parts)
    else:
        base = node.module or ""
    targets: list[str] = []
    for alias in node.names:
        if alias.name == "*":
            if base:
                targets.append(base)
            continue
        candidate = f"{base}.{alias.name}" if base else alias.name
        if candidate in known:
            targets.append(candidate)
        elif base:
            targets.append(base)
        else:
            targets.append(alias.name)
    return targets


def _resolve_import(node: ast.Import) -> list[str]:
    return [alias.name for alias in node.names]


def _top_package(name: str) -> str:
    return name.split(".", 1)[0]


def _categories_for_targets(targets: list[str], source_bucket: str) -> set[str]:
    found: set[str] = set()
    for target in targets:
        root = _top_package(target)
        for category, roots in _CATEGORY_ROOTS.items():
            if root in roots:
                found.add(category)
        if target.startswith("cellpy."):
            bucket = _package_bucket(target)
            if bucket.startswith("plotting"):
                found.add("plot")
            elif bucket.startswith("config") or bucket.startswith("parameters"):
                found.add("config")
            elif bucket == "cli":
                found.add("cli")
            elif bucket.startswith("exporters") or bucket.startswith("internals"):
                found.add("io")
            elif bucket.startswith("readers"):
                if source_bucket != bucket:
                    found.add("readers")
            elif bucket.startswith("batch") or bucket.startswith("utils") or bucket.startswith("collect"):
                if source_bucket != bucket:
                    found.add(bucket.split(".", 1)[0])
    return found


def _self_attrs(class_node: ast.ClassDef) -> set[str]:
    attrs: set[str] = set()
    for node in ast.walk(class_node):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
            if isinstance(getattr(node, "ctx", None), ast.Store):
                attrs.add(node.attr)
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                ):
                    attrs.add(target.attr)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Attribute):
            target = node.target
            if isinstance(target.value, ast.Name) and target.value.id == "self":
                attrs.add(target.attr)
    return attrs


def _method_buckets(names: list[str]) -> dict[str, int]:
    rules = (
        ("dunder", lambda n: n.startswith("__") and n.endswith("__")),
        ("private", lambda n: n.startswith("_")),
        (
            "io",
            lambda n: n.startswith(
                ("load", "from_", "read", "save", "export", "to_", "append", "update", "merge", "open")
            ),
        ),
        (
            "summary",
            lambda n: n.startswith(("make_step", "make_summary", "summary", "step"))
            or "summary" in n
            or "step_table" in n,
        ),
        ("plot", lambda n: n.startswith(("plot", "ica", "dva")) or "plot" in n),
        ("accessor", lambda n: n.startswith(("get_", "set_"))),
    )
    counts: dict[str, int] = defaultdict(int)
    for name in names:
        placed = False
        for label, pred in rules:
            if pred(name):
                counts[label] += 1
                placed = True
                break
        if not placed:
            counts["other"] += 1
    return dict(counts)


def _tarjan(nodes: list[str], graph: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    stack: list[str] = []
    indices: dict[str, int] = {}
    low: dict[str, int] = {}
    onstack: set[str] = set()
    sccs: list[list[str]] = []

    def strong(vertex: str) -> None:
        nonlocal index
        indices[vertex] = index
        low[vertex] = index
        index += 1
        stack.append(vertex)
        onstack.add(vertex)
        for nxt in graph.get(vertex, ()):
            if nxt not in indices:
                strong(nxt)
                low[vertex] = min(low[vertex], low[nxt])
            elif nxt in onstack:
                low[vertex] = min(low[vertex], indices[nxt])
        if low[vertex] == indices[vertex]:
            comp: list[str] = []
            while True:
                popped = stack.pop()
                onstack.remove(popped)
                comp.append(popped)
                if popped == vertex:
                    break
            if len(comp) > 1:
                sccs.append(sorted(comp))

    for vertex in nodes:
        if vertex not in indices:
            strong(vertex)
    sccs.sort(key=len, reverse=True)
    return sccs


def _reaches(graph: dict[str, set[str]], start: str, goal: str) -> bool:
    if start == goal:
        return True
    seen = {start}
    queue = [start]
    while queue:
        current = queue.pop()
        for nxt in graph.get(current, ()):
            if nxt == goal:
                return True
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return False


def _instrument_names(modules: dict[str, Path]) -> set[str]:
    names: set[str] = set()
    for module in modules:
        if ".readers.instruments." not in module and not module.endswith(".readers.instruments"):
            continue
        stem = module.rsplit(".", 1)[-1]
        if stem in _FRAMEWORK_STEMS or stem == "instruments":
            continue
        if ".configurations." in module or ".loader_specific_modules." in module or ".processors." in module:
            continue
        names.add(stem)
    return names


def analyse(root: Path) -> dict:
    modules = _discover(root)
    known = set(modules)
    # A package path is also a valid import target (``cellpy.readers``).
    for name in list(known):
        parts = name.split(".")
        for i in range(1, len(parts)):
            known.add(".".join(parts[:i]))

    func_recs: list[FuncRec] = []
    class_recs: list[ClassRec] = []
    imports: list[ImportRec] = []
    module_stats: dict[str, dict] = {}
    instrument_names = _instrument_names(modules)
    branch_hits: list[dict] = []
    isinstance_hits: list[dict] = []
    name_hits: list[dict] = []
    globals_found: list[dict] = []
    fingerprints: dict[str, list[dict]] = defaultdict(list)

    for module, path in modules.items():
        source = path.read_text(encoding="utf-8")
        code_lines, comment_only = _line_sets(source)
        physical = len(source.splitlines())
        is_package = path.name == "__init__.py"
        try:
            tree = ast.parse(source, filename=str(path))
        except SyntaxError as exc:
            module_stats[module] = {
                "path": str(path),
                "physical_lines": physical,
                "code_lines": len(code_lines),
                "comment_lines": len(comment_only),
                "parse_error": str(exc),
            }
            continue

        def visit(
            node: ast.AST,
            func_stack: tuple[str, ...],
            class_stack: tuple[str, ...],
            type_checking: bool,
            in_try: bool,
        ) -> None:
            if isinstance(node, ast.If) and _is_type_checking(node.test):
                for child in node.body:
                    visit(child, func_stack, class_stack, True, in_try)
                for child in node.orelse:
                    visit(child, func_stack, class_stack, type_checking, in_try)
                return
            if isinstance(node, ast.If) and _is_main_guard(node.test):
                # ``python -m`` demos at the bottom of loaders import matplotlib
                # and call ``cellpy.get``. They are not part of the library graph.
                for child in node.orelse:
                    visit(child, func_stack, class_stack, type_checking, in_try)
                return
            if isinstance(node, ast.Try):
                for child in node.body:
                    visit(child, func_stack, class_stack, type_checking, True)
                for handler in node.handlers:
                    visit(handler, func_stack, class_stack, type_checking, in_try)
                for child in node.orelse:
                    visit(child, func_stack, class_stack, type_checking, in_try)
                for child in node.finalbody:
                    visit(child, func_stack, class_stack, type_checking, in_try)
                return
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = node.end_lineno or node.lineno
                args = node.args
                n_args = len(args.args) + len(args.posonlyargs) + len(args.kwonlyargs)
                if args.vararg:
                    n_args += 1
                if args.kwarg:
                    n_args += 1
                qual = ".".join((*class_stack, *func_stack, node.name))
                func_recs.append(
                    FuncRec(
                        module=module,
                        qualname=qual,
                        name=node.name,
                        lineno=node.lineno,
                        end_lineno=end,
                        code_lines=_span_code_lines(code_lines, node.lineno, end),
                        complexity=_complexity(node),
                        n_args=n_args,
                        is_method=bool(class_stack) and not func_stack,
                    )
                )
                digest, n_nodes = _structural_fingerprint(node)
                if n_nodes >= 80 and not node.name.startswith("__"):
                    fingerprints[digest].append(
                        {
                            "module": module,
                            "qualname": qual,
                            "lineno": node.lineno,
                            "code_lines": _span_code_lines(code_lines, node.lineno, end),
                            "nodes": n_nodes,
                        }
                    )
                new_funcs = func_stack + (node.name,)
                for child in ast.iter_child_nodes(node):
                    visit(child, new_funcs, class_stack, type_checking, in_try)
                return
            if isinstance(node, ast.ClassDef):
                end = node.end_lineno or node.lineno
                methods = [
                    n
                    for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]
                class_recs.append(
                    ClassRec(
                        module=module,
                        name=node.name,
                        lineno=node.lineno,
                        end_lineno=end,
                        code_lines=_span_code_lines(code_lines, node.lineno, end),
                        n_methods=len(methods),
                        n_public_methods=sum(1 for m in methods if not m.name.startswith("_")),
                        n_self_attrs=len(_self_attrs(node)),
                        bases=[_base_name(b) for b in node.bases],
                        method_names=[m.name for m in methods],
                    )
                )
                new_classes = class_stack + (node.name,)
                for child in ast.iter_child_nodes(node):
                    visit(child, func_stack, new_classes, type_checking, in_try)
                return
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                if isinstance(node, ast.Import):
                    targets = _resolve_import(node)
                else:
                    targets = _resolve_import_from(module, is_package, node, known)
                if func_stack:
                    kind = "function"
                elif class_stack:
                    kind = "class"
                else:
                    kind = "module"
                function = ".".join((*class_stack, *func_stack)) if func_stack or class_stack else None
                for target in targets:
                    imports.append(
                        ImportRec(
                            source=module,
                            target=target,
                            lineno=node.lineno,
                            kind=kind,
                            function=function if kind == "function" else None,
                            type_checking=type_checking,
                            in_try=in_try,
                        )
                    )
            if isinstance(node, ast.Compare):
                constants: list[str] = []
                constants.extend(_string_constants(node.left))
                for elt in node.comparators:
                    constants.extend(_string_constants(elt))
                for value in constants:
                    if value in instrument_names:
                        branch_hits.append(
                            {
                                "module": module,
                                "lineno": getattr(node, "lineno", None),
                                "instrument": value,
                                "function": ".".join((*class_stack, *func_stack)) or "<module>",
                            }
                        )
            if isinstance(node, ast.Call) and _call_name(node) == "isinstance" and len(node.args) >= 2:
                isinstance_hits.append(
                    {
                        "module": module,
                        "lineno": node.lineno,
                        "type": _base_name(node.args[1]),
                        "function": ".".join((*class_stack, *func_stack)) or "<module>",
                    }
                )
            if isinstance(node, ast.Name) and node.id in {"prms", "config"} and isinstance(node.ctx, ast.Load):
                name_hits.append(
                    {
                        "module": module,
                        "lineno": node.lineno,
                        "name": node.id,
                        "function": ".".join((*class_stack, *func_stack)) or "<module>",
                    }
                )
            for child in ast.iter_child_nodes(node):
                visit(child, func_stack, class_stack, type_checking, in_try)

        for stmt in tree.body:
            visit(stmt, (), (), False, False)
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                value = stmt.value
                mutable = isinstance(value, (ast.List, ast.Dict, ast.Set, ast.Call))
                if mutable:
                    for target in targets:
                        if isinstance(target, ast.Name):
                            globals_found.append(
                                {
                                    "module": module,
                                    "name": target.id,
                                    "lineno": stmt.lineno,
                                    "kind": type(value).__name__ if value is not None else "none",
                                    "call": _call_name(value) if isinstance(value, ast.Call) else None,
                                }
                            )

        try:
            rel_path = path.relative_to(root.parents[1]).as_posix()
        except (ValueError, IndexError):
            rel_path = path.as_posix()
        module_stats[module] = {
            "path": rel_path,
            "physical_lines": physical,
            "code_lines": len(code_lines),
            "comment_lines": len(comment_only),
            "is_package": is_package,
        }

    internal_prefix = root.name + "."
    pkg_name = root.name

    def is_internal(target: str) -> bool:
        return target == pkg_name or target.startswith(internal_prefix)

    runtime_graph: dict[str, set[str]] = defaultdict(set)
    lazy_graph: dict[str, set[str]] = defaultdict(set)
    type_graph: dict[str, set[str]] = defaultdict(set)
    for rec in imports:
        if not is_internal(rec.target):
            continue
        if rec.target == rec.source:
            continue
        # Only edges whose target is a real module (not a package prefix we
        # synthesised that has no file). Package ``__init__`` modules are real.
        if rec.target not in modules and rec.target != pkg_name:
            # Keep the edge if some file's package matches (``cellpy.readers``).
            if rec.target not in modules:
                continue
        if rec.type_checking:
            type_graph[rec.source].add(rec.target)
        elif rec.kind == "function":
            lazy_graph[rec.source].add(rec.target)
        else:
            runtime_graph[rec.source].add(rec.target)

    # Fan-in / fan-out on the runtime graph.
    fan_out = {name: set(runtime_graph.get(name, ())) for name in modules}
    fan_in: dict[str, set[str]] = {name: set() for name in modules}
    for src, targets in runtime_graph.items():
        for target in targets:
            if target in fan_in:
                fan_in[target].add(src)

    lazy_only: dict[str, set[str]] = {}
    for src, targets in lazy_graph.items():
        extra = targets - fan_out.get(src, set())
        if extra:
            lazy_only[src] = extra

    nodes = list(modules)
    sccs = _tarjan(nodes, {k: set(v) for k, v in runtime_graph.items()})
    full_graph = {name: set(fan_out.get(name, ())) | set(lazy_graph.get(name, ())) for name in modules}
    full_sccs = _tarjan(nodes, full_graph)

    dodges: list[dict] = []
    for src, targets in sorted(lazy_only.items()):
        for target in sorted(targets):
            if target not in modules:
                continue
            if _reaches(runtime_graph, target, src):
                sites = [
                    {"function": rec.function, "lineno": rec.lineno}
                    for rec in imports
                    if rec.source == src
                    and rec.target == target
                    and rec.kind == "function"
                    and not rec.type_checking
                ]
                dodges.append(
                    {
                        "source": src,
                        "target": target,
                        "sites": sites[:12],
                        "n_sites": len(sites),
                    }
                )

    # External + internal category mix per module (all non-type-checking imports).
    targets_by_module: dict[str, list[str]] = defaultdict(list)
    for rec in imports:
        if rec.type_checking:
            continue
        targets_by_module[rec.source].append(rec.target)

    for module, stats in module_stats.items():
        stats["fan_out"] = len(fan_out.get(module, ()))
        stats["fan_in"] = len(fan_in.get(module, ()))
        stats["fan_out_to"] = sorted(fan_out.get(module, ()))
        stats["fan_in_from"] = sorted(fan_in.get(module, ()))
        stats["lazy_targets"] = sorted(lazy_graph.get(module, ()))
        stats["lazy_only_targets"] = sorted(lazy_only.get(module, ()))
        connected = stats["fan_in"] + stats["fan_out"]
        stats["instability"] = round(stats["fan_out"] / connected, 3) if connected else None
        bucket = _package_bucket(module)
        stats["bucket"] = bucket
        stats["categories"] = sorted(_categories_for_targets(targets_by_module.get(module, []), bucket))
        module_classes = [c for c in class_recs if c.module == module]
        stats["n_classes"] = len(module_classes)
        stats["n_functions"] = sum(1 for f in func_recs if f.module == module)
        if module_classes:
            biggest = max(module_classes, key=lambda c: c.code_lines)
            stats["largest_class"] = biggest.name
            stats["largest_class_lines"] = biggest.code_lines
            stats["largest_class_methods"] = biggest.n_methods
            code = stats["code_lines"] or 1
            stats["largest_class_share"] = round(biggest.code_lines / code, 3)
        else:
            stats["largest_class"] = None
            stats["largest_class_lines"] = 0
            stats["largest_class_methods"] = 0
            stats["largest_class_share"] = 0.0

    # Cross-bucket runtime edges.
    bucket_edges: dict[str, int] = defaultdict(int)
    for src, targets in runtime_graph.items():
        src_b = _package_bucket(src)
        for target in targets:
            dst_b = _package_bucket(target)
            if src_b != dst_b:
                bucket_edges[f"{src_b} -> {dst_b}"] += 1

    clones = [group for group in fingerprints.values() if len({item["module"] for item in group}) >= 2]
    clones.sort(key=len, reverse=True)

    # Same function name in 3+ instrument loader modules.
    by_name: dict[str, list[dict]] = defaultdict(list)
    for rec in func_recs:
        if ".readers.instruments." not in rec.module:
            continue
        stem = rec.module.rsplit(".", 1)[-1]
        if stem in _FRAMEWORK_STEMS:
            continue
        if any(part in rec.module for part in (".configurations.", ".processors.", ".loader_specific_modules.")):
            continue
        if rec.name.startswith("_") and rec.name not in {"_query_data"}:
            # Keep private helpers: duplication often hides there. Record all non-dunder.
            if rec.name.startswith("__"):
                continue
        by_name[rec.name].append(
            {
                "module": rec.module,
                "qualname": rec.qualname,
                "code_lines": rec.code_lines,
                "complexity": rec.complexity,
            }
        )
    repeated_names = {
        name: items
        for name, items in by_name.items()
        if len({item["module"] for item in items}) >= 3 and name not in {"__init__"}
    }

    branch_by_module: dict[str, int] = defaultdict(int)
    for hit in branch_hits:
        branch_by_module[hit["module"]] += 1
    isinstance_by_module: dict[str, int] = defaultdict(int)
    for hit in isinstance_hits:
        isinstance_by_module[hit["module"]] += 1
    prms_by_module: dict[str, int] = defaultdict(int)
    config_by_module: dict[str, int] = defaultdict(int)
    for hit in name_hits:
        if hit["name"] == "prms":
            prms_by_module[hit["module"]] += 1
        else:
            config_by_module[hit["module"]] += 1

    classes_out = []
    for rec in class_recs:
        item = {
            "module": rec.module,
            "name": rec.name,
            "lineno": rec.lineno,
            "end_lineno": rec.end_lineno,
            "code_lines": rec.code_lines,
            "n_methods": rec.n_methods,
            "n_public_methods": rec.n_public_methods,
            "n_self_attrs": rec.n_self_attrs,
            "bases": rec.bases,
        }
        if rec.code_lines >= 400 or rec.n_methods >= 25:
            item["method_buckets"] = _method_buckets(rec.method_names)
            item["methods"] = rec.method_names
        classes_out.append(item)

    functions_out = [
        {
            "module": rec.module,
            "qualname": rec.qualname,
            "lineno": rec.lineno,
            "code_lines": rec.code_lines,
            "complexity": rec.complexity,
            "n_args": rec.n_args,
            "is_method": rec.is_method,
        }
        for rec in func_recs
    ]

    # Hotspot rank: relative, max-normalised. Documented in the report.
    def _max(key: str) -> float:
        return float(max((stats.get(key, 0) or 0) for stats in module_stats.values()) or 1)

    max_lines = _max("code_lines")
    max_out = _max("fan_out")
    max_in = _max("fan_in")
    max_class = _max("largest_class_lines")
    for stats in module_stats.values():
        n_cat = len(stats.get("categories") or [])
        stats["hotspot"] = round(
            0.40 * (stats["code_lines"] / max_lines)
            + 0.20 * (stats["fan_out"] / max_out)
            + 0.15 * (stats["fan_in"] / max_in)
            + 0.15 * ((stats.get("largest_class_lines") or 0) / max_class)
            + 0.10 * (n_cat / 6),
            4,
        )

    return {
        "root": str(root),
        "n_modules": len(modules),
        "n_code_lines": sum(s.get("code_lines", 0) for s in module_stats.values()),
        "n_physical_lines": sum(s.get("physical_lines", 0) for s in module_stats.values()),
        "n_functions": len(func_recs),
        "n_classes": len(class_recs),
        "n_runtime_edges": sum(len(v) for v in runtime_graph.values()),
        "n_lazy_edges": sum(len(v) for v in lazy_graph.values()),
        "n_type_checking_edges": sum(len(v) for v in type_graph.values()),
        "runtime_sccs": sccs,
        "full_sccs": [comp for comp in full_sccs if comp not in sccs],
        "cycle_dodges": dodges,
        "bucket_edges": dict(sorted(bucket_edges.items(), key=lambda kv: -kv[1])),
        "modules": module_stats,
        "classes": classes_out,
        "functions": functions_out,
        "clones": clones[:40],
        "repeated_instrument_functions": repeated_names,
        "instrument_branches": branch_hits,
        "instrument_branch_counts": dict(sorted(branch_by_module.items(), key=lambda kv: -kv[1])),
        "isinstance_hits": isinstance_hits,
        "isinstance_counts": dict(sorted(isinstance_by_module.items(), key=lambda kv: -kv[1])),
        "prms_counts": dict(sorted(prms_by_module.items(), key=lambda kv: -kv[1])),
        "config_name_counts": dict(sorted(config_by_module.items(), key=lambda kv: -kv[1])),
        "module_globals": globals_found,
        "instrument_names": sorted(instrument_names),
    }


def _print_summary(data: dict, top: int) -> None:
    print(f"modules {data['n_modules']}")
    print(f"physical_lines {data['n_physical_lines']}")
    print(f"code_lines {data['n_code_lines']}")
    print(f"functions {data['n_functions']}")
    print(f"classes {data['n_classes']}")
    print(f"runtime_edges {data['n_runtime_edges']}")
    print(f"lazy_edges {data['n_lazy_edges']}")
    print(f"type_checking_edges {data['n_type_checking_edges']}")
    print(f"runtime_sccs {len(data['runtime_sccs'])}")
    for comp in data["runtime_sccs"]:
        print(f"  scc ({len(comp)}): {', '.join(comp)}")
    print(f"cycle_dodges {len(data['cycle_dodges'])}")
    for dodge in data["cycle_dodges"][:top]:
        print(f"  {dodge['source']} -> {dodge['target']} sites={dodge['n_sites']}")
    print("--- hottest modules ---")
    ranked = sorted(data["modules"].items(), key=lambda kv: kv[1].get("hotspot", 0), reverse=True)
    for name, stats in ranked[:top]:
        print(
            f"{stats.get('hotspot', 0):.3f}  L{stats['code_lines']:<5} "
            f"out={stats['fan_out']:<3} in={stats['fan_in']:<3} "
            f"cls={stats.get('largest_class')}"
            f"({stats.get('largest_class_lines')}/{stats.get('largest_class_methods')}m) "
            f"cat={','.join(stats.get('categories') or [])}  {name}"
        )
    print("--- largest classes ---")
    classes = sorted(data["classes"], key=lambda c: c["code_lines"], reverse=True)
    for rec in classes[:top]:
        print(
            f"L{rec['code_lines']:<5} methods={rec['n_methods']:<3} "
            f"public={rec['n_public_methods']:<3} attrs={rec['n_self_attrs']:<3} "
            f"{rec['module']}.{rec['name']} buckets={rec.get('method_buckets')}"
        )
    print("--- largest functions ---")
    functions = sorted(data["functions"], key=lambda f: f["code_lines"], reverse=True)
    for rec in functions[:top]:
        print(
            f"L{rec['code_lines']:<5} cc={rec['complexity']:<3} args={rec['n_args']:<2} "
            f"{rec['module']}.{rec['qualname']}:{rec['lineno']}"
        )
    print("--- bucket edges ---")
    for key, count in list(data["bucket_edges"].items())[:top]:
        print(f"  {count:4} {key}")
    print("--- prms name loads (top) ---")
    for name, count in list(data["prms_counts"].items())[:top]:
        print(f"  {count:4} {name}")
    print("--- instrument string branches (top) ---")
    for name, count in list(data["instrument_branch_counts"].items())[:top]:
        print(f"  {count:4} {name}")
    print("--- isinstance (top) ---")
    for name, count in list(data["isinstance_counts"].items())[:top]:
        print(f"  {count:4} {name}")
    print(f"clone_groups {len(data['clones'])}")
    print(f"repeated_instrument_function_names {len(data['repeated_instrument_functions'])}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default="src/cellpy", type=Path)
    parser.add_argument("--json", type=Path, help="Write the full result as JSON")
    parser.add_argument("--top", type=int, default=20)
    args = parser.parse_args(argv)
    root = args.root
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    data = analyse(root)
    _print_summary(data, args.top)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
