"""``CellpyCell`` must not grow while it is being split up (#1420, #1428).

The code behind its methods moves to modules of plain functions, so each step of
the split makes the class smaller. The limits below only go down.
"""

from __future__ import annotations

import ast

import pytest

from cellpy.readers import cellreader

pytestmark = pytest.mark.essential

# Lower these in every pull request that moves code out of the class.
MAX_CODE_LINES = 2747
MAX_METHODS = 163

HOW_TO_FIX = (
    "Put new code in a function that takes the cell (see readers/slicing.py) and call it from a "
    "short method. Design: cellpy-design-and-development, active/cellpy2-cellpycell-split.md"
)


def _cell_class(source: str) -> ast.ClassDef:
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef) and node.name == "CellpyCell":
            return node
    raise AssertionError("CellpyCell is not in the source")


def _methods(cell_class: ast.ClassDef) -> list[ast.FunctionDef]:
    return [node for node in cell_class.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _count_code_lines(method: ast.FunctionDef, lines: list[str]) -> int:
    """Lines in the body that are not docstring, blank or comment."""
    first_line = method.body[0].lineno
    if ast.get_docstring(method, clean=False) is not None:
        first_line = method.body[0].end_lineno + 1
    body = (line.strip() for line in lines[first_line - 1 : method.end_lineno])
    return sum(1 for line in body if line and not line.startswith("#"))


@pytest.fixture(scope="module")
def source() -> str:
    with open(cellreader.__file__, encoding="utf-8") as fh:
        return fh.read()


def test_only_code_in_the_body_is_counted():
    source = '''
class CellpyCell:
    def documented(
        self,
    ):
        """Two lines
        of docstring."""

        # a comment
        x = 1
        return x

    def only_a_docstring(self):
        """Nothing else."""
'''
    methods = _methods(_cell_class(source))
    assert [_count_code_lines(method, source.splitlines()) for method in methods] == [2, 0]


def test_cellpycell_has_no_more_code_lines_than_the_limit(source):
    lines = source.splitlines()
    n_lines = sum(_count_code_lines(method, lines) for method in _methods(_cell_class(source)))
    assert (
        n_lines <= MAX_CODE_LINES
    ), f"CellpyCell has {n_lines} code lines; the limit is {MAX_CODE_LINES}. {HOW_TO_FIX}"


def test_cellpycell_has_no_more_methods_than_the_limit(source):
    n_methods = len({method.name for method in _methods(_cell_class(source))})
    assert n_methods <= MAX_METHODS, f"CellpyCell has {n_methods} methods; the limit is {MAX_METHODS}. {HOW_TO_FIX}"
