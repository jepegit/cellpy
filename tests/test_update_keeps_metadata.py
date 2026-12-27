"""What ``update()`` and ``append_raw()`` keep on the cell (#1428).

These tests record today's behaviour before the code moves out of ``CellpyCell``
(#1420): new rows must not change what the user has set. The frames themselves
are compared with a full load in ``test_cell_update.py`` and ``test_append_raw.py``.
"""

from __future__ import annotations

import copy
import shutil

import pandas as pd
import pytest

import cellpy
from tests.incremental_support import NEWARE_KWARGS, NEWARE_UIO, truncate_text_file

pytestmark = pytest.mark.essential

INCREMENTAL_ROWS = 6000  # inside cycle 3: update() reads only the new rows
FULL_RELOAD_ROWS = 2200  # inside cycle 1: update() has to reload the whole file
# Discharge capacity is above zero when this step starts, so the cut changes the raw rows.
CUT = {"test_id": 0, "cycle": 1, "step": 4, "visit": None, "columns": ["discharge"]}

# None of these is what the loader or the defaults give.
CELL_NAME = "named-by-user"
SET_BY_USER = {
    "cycle_mode": "cathode",
    "mass": 1.7,
    "tot_mass": 2.1,
    "active_electrode_area": 1.5,
    "nom_cap": 3.3,
    "nom_cap_specifics": "areal",
}


def _update(cell, raw_file):
    shutil.copyfile(NEWARE_UIO, raw_file)
    assert cell.update(model=NEWARE_KWARGS["model"]) is True


def _append(cell, raw_file):
    lines = NEWARE_UIO.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    next_file = raw_file.with_name("next.csv")
    next_file.write_text("".join(lines[:1] + lines[1 + INCREMENTAL_ROWS :]), encoding="utf-8")
    assert cell.append_raw(next_file, model=NEWARE_KWARGS["model"]) == [next_file.name]


# name: (rows in the cell at the start, how it gets more, ends with a load marker)
WAYS = {
    "incremental update": (INCREMENTAL_ROWS, _update, True),
    "full reload update": (FULL_RELOAD_ROWS, _update, False),
    "append_raw": (INCREMENTAL_ROWS, _append, False),
}


@pytest.fixture(params=WAYS)
def way(request):
    return WAYS[request.param]


@pytest.fixture(params=["loaded from raw", "reopened"])
def cell_and_file(request, way, tmp_path):
    """A cell with everything in ``SET_BY_USER`` and a counter reset, and its raw file."""
    raw_file = truncate_text_file(NEWARE_UIO, tmp_path / "live.csv", way[0])
    cell = cellpy.get(raw_file, testing=True, cell_name=CELL_NAME, **NEWARE_KWARGS)
    for name, value in SET_BY_USER.items():
        setattr(cell, name, value)
    cell.data.meta_common.comment = "a comment"
    cell.make_step_table()
    cell.make_summary()
    counter = cell.schema.raw.cumulative_discharge_capacity
    uncut = cell.data.raw[counter].copy()
    cell.reset_counters_at(cuts=[(CUT["test_id"], CUT["cycle"], CUT["step"])], columns=CUT["columns"])
    assert not cell.data.raw[counter].equals(uncut)
    if request.param == "reopened":
        cell.save(tmp_path / "cell.cellpy")
        cell = cellpy.get(tmp_path / "cell.cellpy", testing=True)
    return cell, raw_file


def _get_more_rows(way, cell, raw_file):
    n_rows, get_more_rows, has_marker = way
    get_more_rows(cell, raw_file)
    assert len(cell.data.raw) > n_rows
    assert (cell._load_marker is not None) is has_marker  # took the intended path


def test_values_set_by_the_user_are_kept(way, cell_and_file):
    cell, raw_file = cell_and_file
    _get_more_rows(way, cell, raw_file)
    assert {name: getattr(cell, name) for name in SET_BY_USER} == SET_BY_USER


def test_cell_name_is_kept(request, way, cell_and_file):
    cell, raw_file = cell_and_file
    if way is WAYS["full reload update"] and cell.cellpy_file_name is not None:
        reason = "a full reload renames a reopened cell after its raw file (found in #1428)"
        request.applymarker(pytest.mark.xfail(reason=reason, strict=True))
    assert cell.cell_name == CELL_NAME
    _get_more_rows(way, cell, raw_file)
    assert cell.cell_name == CELL_NAME


def test_all_common_metadata_is_kept(way, cell_and_file):
    cell, raw_file = cell_and_file
    before = copy.deepcopy(vars(cell.data.meta_common))
    assert before["comment"] == "a comment"
    _get_more_rows(way, cell, raw_file)
    assert vars(cell.data.meta_common) == before


def test_counter_resets_are_kept(way, cell_and_file):
    """The record stays, and the rows it was applied to stay cut."""
    cell, raw_file = cell_and_file
    counter = cell.schema.raw.cumulative_discharge_capacity
    n_rows = way[0]
    before = cell.data.raw[counter].reset_index(drop=True)
    _get_more_rows(way, cell, raw_file)
    assert cell.data.counter_resets == [CUT]
    after = cell.data.raw[counter].iloc[:n_rows].reset_index(drop=True)
    pd.testing.assert_series_equal(after, before)
