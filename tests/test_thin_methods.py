"""Methods of ``CellpyCell`` whose code is a function in another module (#1434).

Such a function has the docstring "See ``CellpyCell.<name>``.". New ones are
found by that docstring, so nothing has to be added here when code is moved.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import textwrap

import pytest

from cellpy.readers.cellreader import CellpyCell

pytestmark = pytest.mark.essential

MODULES = ["cell_files", "cell_metadata", "curation", "queries", "summaries", "updating"]


def moved_functions():
    for module_name in MODULES:
        module = importlib.import_module(f"cellpy.readers.{module_name}")
        for name, function in inspect.getmembers(module, inspect.isfunction):
            if function.__module__ == module.__name__ and function.__doc__ == f"See ``CellpyCell.{name}``.":
                yield pytest.param(getattr(CellpyCell, name), function, id=f"{module_name}.{name}")


@pytest.mark.parametrize("method, function", moved_functions())
def test_method_and_function_have_the_same_options(method, function):
    """An option added to one of them only would be ignored or refused."""

    def options(function):
        parameters = list(inspect.signature(function).parameters.values())[1:]
        return [(parameter.name, parameter.kind, parameter.default) for parameter in parameters]

    assert options(method) == options(function)


@pytest.mark.parametrize("method, function", moved_functions())
def test_method_passes_every_option_on(method, function):
    """A thin method that forgets an option would silently use its default."""
    call = ast.parse(textwrap.dedent(inspect.getsource(method))).body[0].body[-1].value
    passed = {ast.unparse(argument) for argument in call.args}
    passed |= {ast.unparse(keyword.value) for keyword in call.keywords}

    assert set(inspect.signature(method).parameters) <= passed


@pytest.mark.parametrize("module_name", MODULES)
def test_every_module_has_moved_functions(module_name):
    """Guards the two tests above against finding nothing to check."""
    assert any(case.id.startswith(f"{module_name}.") for case in moved_functions())
