"""Cells are refreshed and extended by ``readers/updating.py`` (#1432)."""

from __future__ import annotations

import ast
import shutil
from pathlib import Path

import pytest

import cellpy
from cellpy.readers import summaries, updating
from tests.incremental_support import NEWARE_KWARGS, NEWARE_UIO, truncate_text_file

pytestmark = pytest.mark.essential

SRC = Path(cellpy.__file__).parent
MID_CYCLE_3 = 6000  # rows; well inside the third of four cycles


@pytest.fixture
def live_file(tmp_path):
    return truncate_text_file(NEWARE_UIO, tmp_path / "live.csv", MID_CYCLE_3)


def _writes_load_marker(function: ast.FunctionDef) -> bool:
    return any(
        isinstance(node, ast.Attribute) and node.attr == "_load_marker" and isinstance(node.ctx, ast.Store)
        for node in ast.walk(function)
    )


def test_only_updating_writes_the_load_marker():
    """A marker that is set before the rows are in the cell makes the next update skip rows."""
    writers = set()
    for path in SRC.rglob("*.py"):
        functions = [n for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, ast.FunctionDef)]
        writers |= {(path.name, function.name) for function in functions if _writes_load_marker(function)}

    assert {name for name, _ in writers - {("cellreader.py", "__init__")}} == {"updating.py"}


def test_streaming_uses_nothing_private_of_the_cell():
    tree = ast.parse((SRC / "readers" / "streaming.py").read_text(encoding="utf-8"))

    private = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "cell"
        and node.attr.startswith("_")
    }

    assert not private


def test_warning_about_dropped_counter_resets_points_at_the_caller(live_file):
    cell = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    columns = cell.schema.steps
    steps = cell.data.steps
    last = steps[steps[columns.cycle_num] == steps[columns.cycle_num].max()]
    cut = tuple(int(last[name].iloc[0]) for name in (columns.test_id, columns.cycle_num, columns.step_num))
    cell.reset_counters_at([cut])
    shutil.copyfile(NEWARE_UIO, live_file)

    with pytest.warns(UserWarning, match="lost their counter resets") as caught:
        cell.update(reapply_counter_resets=False)

    assert [w.filename for w in caught if "lost their counter resets" in str(w.message)] == [__file__]
    assert cell.data.counter_resets == []


def test_rows_with_other_columns_get_the_columns_of_the_cell(live_file):
    cell = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    rows = cell.data.raw.head(3).drop(columns="potential").assign(pressure=1)

    joined = updating.union_raw_columns(cell, rows, "new.csv")

    assert list(joined.columns) == list(cell.data.raw.columns)
    assert joined["potential"].isna().all()
    assert cell.data.raw["pressure"].isna().all()


def test_optional_step_ir_columns_are_recognised_and_dropped(live_file):
    cell = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    before = list(cell.data.steps.columns)
    assert not summaries.has_step_ir(cell)

    cell.add_step_ir()

    assert summaries.has_step_ir(cell)
    assert list(summaries.drop_step_ir(cell.data.steps).columns) == before
