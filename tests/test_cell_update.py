"""``CellpyCell.update()`` (#164): refresh a cell from a raw source that grew.

The oracle is a full ``cellpy.get`` of the complete file: a cell loaded from a
truncated copy, then ``update()``-ed after the copy grew, must carry the same
raw / steps / summary frames.
"""

from __future__ import annotations

import shutil

import pytest

import cellpy
from cellpy.exceptions import NoDataFound
from cellpy.readers import updating
from cellpy.readers.cellreader import CellpyCell
from tests.incremental_support import (
    NEWARE_KWARGS,
    NEWARE_UIO,
    assert_cell_frames_equal,
    truncate_text_file,
)

pytestmark = pytest.mark.essential

MID_CYCLE_3 = 6000  # rows; well inside the third of four cycles
MID_CYCLE_4 = 8800
SINGLE_CYCLE = 1000  # rows; still inside the first cycle


@pytest.fixture(scope="module")
def full_cell():
    return cellpy.get(NEWARE_UIO, testing=True, **NEWARE_KWARGS)


@pytest.fixture
def live_file(tmp_path):
    return truncate_text_file(NEWARE_UIO, tmp_path / "live.csv", MID_CYCLE_3)


def _grow(path, n_rows=None):
    if n_rows is None:
        shutil.copyfile(NEWARE_UIO, path)
    else:
        truncate_text_file(NEWARE_UIO, path, n_rows)


def test_update_on_unchanged_source_is_a_noop(live_file):
    c = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    n_raw = len(c.data.raw)
    assert c.update() is False
    assert len(c.data.raw) == n_raw


def test_update_after_growth_equals_full_load(live_file, full_cell):
    c = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    _grow(live_file)
    assert c.update() is True
    assert_cell_frames_equal(c, full_cell)


def test_update_twice_tracks_the_marker(live_file, full_cell):
    c = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    _grow(live_file, MID_CYCLE_4)
    assert c.update() is True
    assert len(c.data.raw) == MID_CYCLE_4
    marker = c._load_marker
    assert marker is not None and marker.row_count is not None
    assert marker.row_count < MID_CYCLE_4  # rewound to the last cycle start
    _grow(live_file)
    assert c.update() is True
    assert_cell_frames_equal(c, full_cell)


def test_update_refreshes_file_id(live_file):
    c = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    fid = c.data.raw_data_files[0]
    old_size, old_last = fid.size, fid.last_data_point
    _grow(live_file)
    c.update()
    assert fid.size > old_size
    assert fid.last_data_point > old_last
    assert fid.last_data_point == int(c.data.raw[c.schema.raw.datapoint_num].max())
    assert c.data.raw_data_files_length[-1] == len(c.data.raw)
    assert c.update() is False  # stats now match the file again


def test_update_after_cellpy_file_round_trip(live_file, tmp_path):
    c = cellpy.get(live_file, testing=True, mass=1.3, **NEWARE_KWARGS)
    cellpy_file = tmp_path / "live.cellpy"
    c.save(cellpy_file)
    reloaded = cellpy.get(cellpy_file, testing=True)
    assert reloaded.tester != "neware_txt"  # the file does not carry the loader
    _grow(live_file)
    assert reloaded.update() is True
    assert reloaded.tester == "neware_txt"
    assert reloaded.mass == pytest.approx(1.3)
    expected = cellpy.get(NEWARE_UIO, testing=True, mass=1.3, **NEWARE_KWARGS)
    assert_cell_frames_equal(reloaded, expected)


def test_update_falls_back_to_full_reload_and_keeps_meta(tmp_path):
    live = truncate_text_file(NEWARE_UIO, tmp_path / "live.csv", SINGLE_CYCLE)
    c = cellpy.get(live, testing=True, mass=2.5, **NEWARE_KWARGS)
    c.cell_name = "keep-me"
    _grow(live)
    # A single-cycle head leaves nothing before the rewind point, so core
    # rejects the chunk and update() reloads the whole file instead.
    assert c.update() is True
    assert c.mass == pytest.approx(2.5)
    assert c.cell_name == "keep-me"
    expected = cellpy.get(NEWARE_UIO, testing=True, mass=2.5, **NEWARE_KWARGS)
    assert_cell_frames_equal(c, expected)


def test_update_force_reloads_an_unchanged_source(live_file):
    c = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    before = c.data.raw.copy()
    assert c.update(force=True) is True
    assert len(c.data.raw) == len(before)


def test_update_without_raw_source_raises():
    c = CellpyCell(initialize=True)
    with pytest.raises(NoDataFound):
        c.update()


def test_update_uses_full_reload_for_non_incremental_loader(live_file, full_cell, monkeypatch):
    c = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    calls = []

    def _no_incremental(*args, **kwargs):
        calls.append(1)
        raise AssertionError("incremental path must not run")

    monkeypatch.setattr(updating, "_update_incremental", _no_incremental)
    # Pretend the loader lacks load_since (a fresh subclass sidesteps the ABC
    # isinstance cache): the protocol check must route to full reload.
    # A ported loader sits inside a binding (Stage 6 P2); the check looks at it.
    target = getattr(c.loader_class, "loader", c.loader_class)
    not_incremental = type("NotIncremental", (type(target),), {"load_since": None})
    target.__class__ = not_incremental
    _grow(live_file)
    assert c.update() is True
    assert calls == []
    assert_cell_frames_equal(c, full_cell)


# ---------------------------------------------------------------------------
# after add_step_ir(): the step table has columns that core does not make
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def full_cell_with_step_ir():
    c = cellpy.get(NEWARE_UIO, testing=True, **NEWARE_KWARGS).add_step_ir()
    assert c.data.summary["ir_start_discharge"].notna().any()
    return c


def test_update_after_add_step_ir_equals_full_load(live_file, full_cell_with_step_ir):
    c = cellpy.get(live_file, testing=True, **NEWARE_KWARGS).add_step_ir()
    _grow(live_file, MID_CYCLE_4)
    assert c.update() is True
    _grow(live_file)
    assert c.update() is True
    assert c._load_marker is not None  # went through the incremental path
    assert_cell_frames_equal(c, full_cell_with_step_ir)


def test_update_after_add_step_ir_and_cellpy_file_round_trip(live_file, tmp_path, full_cell_with_step_ir):
    cellpy_file = tmp_path / "live.cellpy"
    cellpy.get(live_file, testing=True, **NEWARE_KWARGS).add_step_ir().save(cellpy_file)
    reloaded = cellpy.get(cellpy_file, testing=True)
    _grow(live_file)
    assert reloaded.update() is True
    assert_cell_frames_equal(reloaded, full_cell_with_step_ir)


def test_full_reload_update_keeps_step_ir(tmp_path, full_cell_with_step_ir):
    live = truncate_text_file(NEWARE_UIO, tmp_path / "live.csv", SINGLE_CYCLE)
    c = cellpy.get(live, testing=True, **NEWARE_KWARGS).add_step_ir()
    _grow(live)
    assert c.update() is True
    assert c._load_marker is None  # went through the full reload
    assert_cell_frames_equal(c, full_cell_with_step_ir)


def test_update_that_fails_does_not_skip_rows_the_next_time(live_file, full_cell, monkeypatch):
    """The marker moves only when the rows are in the cell."""
    c = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    before = c.data.raw.copy()

    def _fail(*args, **kwargs):
        raise RuntimeError("core failed")

    _grow(live_file)
    with monkeypatch.context() as patch:
        patch.setattr(c.core, "update_core_data", _fail)
        with pytest.raises(RuntimeError, match="core failed"):
            c.update()
    assert c._load_marker is None
    assert c.data.raw.equals(before)
    assert c.update() is True
    assert_cell_frames_equal(c, full_cell)


# ---------------------------------------------------------------------------
# loaded with auto_summary=False: no step table and no summary (#1443)
# ---------------------------------------------------------------------------


def test_update_without_step_table_and_summary_equals_full_load(live_file):
    c = cellpy.get(live_file, testing=True, mass=1.3, auto_summary=False, **NEWARE_KWARGS)
    assert not c.data.has_steps
    assert not c.data.has_summary
    _grow(live_file, MID_CYCLE_4)
    assert c.update() is True
    _grow(live_file)
    assert c.update() is True
    assert c._load_marker is not None  # went through the incremental path
    expected = cellpy.get(NEWARE_UIO, testing=True, mass=1.3, **NEWARE_KWARGS)
    assert_cell_frames_equal(c, expected)


def test_update_with_step_table_but_no_summary_equals_full_load(live_file, full_cell):
    c = cellpy.get(live_file, testing=True, auto_summary=False, **NEWARE_KWARGS)
    c.make_step_table()
    _grow(live_file)
    assert c.update() is True
    assert_cell_frames_equal(c, full_cell)


def test_full_reload_update_without_summary_equals_full_load(tmp_path, full_cell):
    live = truncate_text_file(NEWARE_UIO, tmp_path / "live.csv", SINGLE_CYCLE)
    c = cellpy.get(live, testing=True, auto_summary=False, **NEWARE_KWARGS)
    _grow(live)
    assert c.update() is True
    assert c._load_marker is None  # went through the full reload
    assert_cell_frames_equal(c, full_cell)
