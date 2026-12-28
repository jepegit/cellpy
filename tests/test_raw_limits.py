"""The instrument's raw limits follow the data, also through a cellpy-file."""

import json
import shutil
import zipfile
from pathlib import Path

import pytest

import cellpy
from cellpy.parameters.internal_settings import get_default_raw_limits, merge_raw_limits
from cellpy.readers import updating
from cellpy.readers.cellpy_file.format import META_JSON_NAME
from cellpy.readers.instruments.pec_csv import PecCsvReader

from .incremental_support import NEWARE_KWARGS, NEWARE_UIO

pytestmark = [
    pytest.mark.essential,
    pytest.mark.filterwarnings("ignore"),
]

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"
PEC_LIMITS = dict(PecCsvReader.get_raw_limits())
GENERIC_LIMITS = dict(get_default_raw_limits())


@pytest.fixture
def pec_cell(tmp_path):
    raw_file = tmp_path / "pec.csv"
    shutil.copy(PEC_FILE, raw_file)
    return cellpy.get(raw_file, instrument="pec_csv", mass=1.0, nominal_capacity=2.0, testing=True)


@pytest.fixture
def saved_pec_file(pec_cell, tmp_path):
    path = tmp_path / "pec.cellpy"
    pec_cell.save(path)
    return path


def _as_saved_by_2_4_0(meta):
    """The limits as cellpy up to 2.4.0 wrote them, whatever the instrument."""
    meta["limits"] = GENERIC_LIMITS
    meta.pop("limits_recorded", None)


def _edit_meta(path, edit):
    """Rewrite the ``meta.json`` of a v9 file after ``edit(meta)``."""
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    meta = json.loads(members[META_JSON_NAME])
    edit(meta)
    members[META_JSON_NAME] = json.dumps(meta).encode()
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)


def _stored_limits(path):
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read(META_JSON_NAME))["limits"]


def _step_types_after_recalculation(cell):
    cell.make_step_table()
    return list(cell.data.steps[cell.schema.steps.step_type])


def test_loading_a_raw_file_records_the_limits_on_the_data(pec_cell):
    assert dict(pec_cell.data.raw_limits) == PEC_LIMITS
    assert dict(pec_cell.raw_limits) == PEC_LIMITS


def test_reopened_cell_keeps_limits_and_step_types(pec_cell, saved_pec_file):
    before = list(pec_cell.data.steps[pec_cell.schema.steps.step_type])
    assert _stored_limits(saved_pec_file) == PEC_LIMITS

    reopened = cellpy.get(saved_pec_file, testing=True)

    assert dict(reopened.raw_limits) == PEC_LIMITS
    assert _step_types_after_recalculation(reopened) == before


def test_file_saved_without_the_limits_is_repaired(pec_cell, saved_pec_file, tmp_path):
    """Files from cellpy up to 2.4.0 hold the generic limits; the provenance names the instrument."""
    before = list(pec_cell.data.steps[pec_cell.schema.steps.step_type])
    _edit_meta(saved_pec_file, _as_saved_by_2_4_0)

    reopened = cellpy.get(saved_pec_file, testing=True)

    assert dict(reopened.data.raw_limits) == PEC_LIMITS
    assert _step_types_after_recalculation(reopened) == before
    resaved = tmp_path / "resaved.cellpy"
    reopened.save(resaved)
    assert _stored_limits(resaved) == PEC_LIMITS


def test_read_frames_repairs_the_limits(saved_pec_file):
    _edit_meta(saved_pec_file, _as_saved_by_2_4_0)
    assert dict(cellpy.read_frames(saved_pec_file).raw_limits) == PEC_LIMITS


@pytest.mark.parametrize("source_type", [None, "custom", "local_instrument", "not_a_loader"])
def test_unknown_instrument_uses_the_limits_of_the_set_instrument(saved_pec_file, source_type):
    def forget_instrument(meta):
        _as_saved_by_2_4_0(meta)
        for test in meta["tests"].values():
            test["source_type"] = source_type

    _edit_meta(saved_pec_file, forget_instrument)
    reopened = cellpy.get(saved_pec_file, testing=True)

    assert dict(reopened.data.raw_limits) == GENERIC_LIMITS  # not guessed
    assert dict(reopened.raw_limits) == dict(reopened.loader_class.get_raw_limits())
    reopened.set_instrument("pec_csv")
    assert dict(reopened.raw_limits) == PEC_LIMITS


def test_recorded_limits_win_over_the_instrument(saved_pec_file):
    own_limits = {**PEC_LIMITS, "current_hard": 0.05}
    _edit_meta(saved_pec_file, lambda meta: meta.update(limits=own_limits))
    reopened = cellpy.get(saved_pec_file, testing=True)
    reopened.set_instrument("pec_csv")
    assert dict(reopened.raw_limits) == own_limits


def test_limits_set_on_the_cell_are_saved(pec_cell, tmp_path):
    pec_cell.raw_limits = {**PEC_LIMITS, "current_hard": 0.05}
    path = tmp_path / "own_limits.cellpy"
    pec_cell.save(path)
    assert cellpy.get(path, testing=True).raw_limits["current_hard"] == 0.05


def test_limits_equal_to_the_defaults_are_kept(pec_cell, tmp_path):
    """A custom instrument file can declare exactly the generic values (the one in our docs does)."""
    pec_cell.raw_limits = GENERIC_LIMITS
    path = tmp_path / "generic_limits.cellpy"
    pec_cell.save(path)
    reopened = cellpy.get(path, testing=True)
    reopened.set_instrument("pec_csv")
    assert dict(reopened.raw_limits) == GENERIC_LIMITS


def _step_types(cell):
    return list(cell.data.steps[cell.schema.steps.step_type])


def _reopen(cell, path):
    cell.save(path)
    return cellpy.get(path, testing=True)


@pytest.mark.parametrize("reopen", [False, True])
def test_full_reload_keeps_limits_set_by_hand(pec_cell, tmp_path, reopen):
    """#1446: update() on a reopened cell went back to the instrument's limits."""
    instrument_step_types = _step_types(pec_cell)
    own_limits = {**PEC_LIMITS, "current_hard": 1e-13}
    pec_cell.raw_limits = own_limits
    own_step_types = _step_types_after_recalculation(pec_cell)
    assert own_step_types != instrument_step_types  # the limit matters for this file
    cell = _reopen(pec_cell, tmp_path / "own_limits.cellpy") if reopen else pec_cell

    assert cell.update(force=True)

    assert dict(cell.raw_limits) == own_limits
    assert _step_types(cell) == own_step_types
    assert dict(_reopen(cell, tmp_path / "updated.cellpy").raw_limits) == own_limits


def test_full_reload_keeps_a_limit_changed_in_place(pec_cell):
    pec_cell.raw_limits["current_hard"] = 0.05
    assert pec_cell.update(force=True)
    assert dict(pec_cell.raw_limits) == {**PEC_LIMITS, "current_hard": 0.05}


def test_full_reload_uses_the_instrument_when_no_limits_were_recorded(saved_pec_file):
    """The generic limits in an old file are not the user's, so they must not be kept."""

    def forget_limits(meta):
        _as_saved_by_2_4_0(meta)
        for test in meta["tests"].values():
            test["source_type"] = None

    _edit_meta(saved_pec_file, forget_limits)
    reopened = cellpy.get(saved_pec_file, testing=True)
    reopened.set_instrument("pec_csv")
    reopened.tester = "pec_csv"

    assert reopened.update(force=True)

    assert dict(reopened.data.raw_limits) == PEC_LIMITS


@pytest.mark.skipif(not NEWARE_UIO.is_file(), reason="neware_uio.csv fixture missing")
def test_incremental_update_keeps_limits_set_by_hand(tmp_path, monkeypatch):
    raw_file = tmp_path / "neware_uio.csv"
    shutil.copy(NEWARE_UIO, raw_file)
    cell = cellpy.get(raw_file, mass=1.0, testing=True, **NEWARE_KWARGS)
    own_limits = {**dict(cell.raw_limits), "current_hard": 0.05}
    cell.raw_limits = own_limits
    reopened = _reopen(cell, tmp_path / "own_limits.cellpy")
    monkeypatch.setattr(updating, "_update_full_reload", lambda *a, **k: pytest.fail("not incremental"))

    assert reopened.update(force=True, model=NEWARE_KWARGS["model"])

    assert dict(reopened.raw_limits) == own_limits


def test_split_cell_keeps_the_limits(pec_cell):
    cycle_col = pec_cell.schema.raw.cycle_num
    part = pec_cell.to_cycle(int(pec_cell.data.raw[cycle_col].min()))
    assert dict(part.raw_limits) == PEC_LIMITS


def test_hdf5_file_keeps_the_limits(pec_cell, tmp_path):
    pytest.importorskip("tables")
    path = tmp_path / "pec.h5"
    pec_cell.save(path)
    assert dict(cellpy.get(path, testing=True).raw_limits) == PEC_LIMITS


def test_merge_raw_limits_fills_gaps_and_skips_unknown_keys():
    limits = merge_raw_limits({"current_hard": 0.1, "no_such_limit": 1.0})
    assert dict(limits) == {**GENERIC_LIMITS, "current_hard": 0.1}
