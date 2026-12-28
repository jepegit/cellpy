"""`update()` and `append_raw()` keep what the user added to a cell (#1433).

The oracle is a fresh load of the complete file(s) with the same addition.
"""

from __future__ import annotations

import shutil
import warnings
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import cellpy
from cellpy.readers import streaming
from cellpy.utils.energy import SUMMARY_ENERGY_COLUMNS
from cellpy.utils.soc import SOC_END, SOC_START
from tests.incremental_support import NEWARE_KWARGS, NEWARE_UIO, assert_cell_frames_equal, truncate_text_file

pytestmark = pytest.mark.essential

GET_KWARGS = dict(testing=True, mass=1.0, nominal_capacity=2.0, **NEWARE_KWARGS)
MID_CYCLE_3 = 6000  # rows; the next update() reads only the new rows
SINGLE_CYCLE = 1000  # rows; the next update() reloads the whole file

PEC_DIR = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec_multiple_tests"
PEC_FILES = [PEC_DIR / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
PEC_KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)

ADDITIONS = {
    "soc": lambda c: c.add_soc(),
    "soc_options": lambda c: c.add_soc(
        anchor=0.001, cycle_order="charge_then_discharge", nom_cap=3.0, nom_cap_specifics="absolute"
    ),
    "soc_reanchor": lambda c: c.add_soc(
        anchor="empty_at_start", reanchor="full_charge", reanchor_fraction=0.01, reanchor_reference="previous"
    ),
    "energy": lambda c: c.add_energy_columns(),
    "energy_in_summary": lambda c: c.make_summary(find_ir=True, calculate_energy=True),
    "all": lambda c: c.add_step_ir().add_energy_columns().add_soc(anchor="empty_at_start"),
}


def _load(path, n_rows):
    return cellpy.get(truncate_text_file(NEWARE_UIO, path, n_rows), **GET_KWARGS)


@pytest.mark.parametrize("n_rows", [MID_CYCLE_3, SINGLE_CYCLE], ids=["incremental", "full_reload"])
@pytest.mark.parametrize("addition", ADDITIONS)
def test_update_equals_a_fresh_load_with_the_same_addition(tmp_path, addition, n_rows):
    add = ADDITIONS[addition]
    live = tmp_path / "live.csv"
    c = _load(live, n_rows)
    add(c)
    shutil.copyfile(NEWARE_UIO, live)
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        assert c.update() is True
    assert (c._load_marker is not None) == (n_rows == MID_CYCLE_3)  # took the intended path

    full = cellpy.get(NEWARE_UIO, **GET_KWARGS)
    add(full)
    assert_cell_frames_equal(c, full)


def test_energy_option_max_dt_is_kept(tmp_path):
    live = tmp_path / "live.csv"
    c = _load(live, MID_CYCLE_3).add_energy_columns(max_dt=1234.0)
    shutil.copyfile(NEWARE_UIO, live)
    c.update()
    assert c.data.summary_extra_options["energy"]["max_dt"] == 1234.0


def test_a_plain_make_summary_forgets_the_additions(tmp_path):
    live = tmp_path / "live.csv"
    c = _load(live, MID_CYCLE_3).add_soc().add_energy_columns()
    c.make_summary()
    shutil.copyfile(NEWARE_UIO, live)
    c.update()
    assert not {SOC_START, SOC_END, *SUMMARY_ENERGY_COLUMNS} & set(c.data.summary.columns)


def test_reopened_cell_gets_default_options_with_a_warning(tmp_path):
    live = tmp_path / "live.csv"
    _load(live, MID_CYCLE_3).add_soc(anchor="empty_at_start").add_energy_columns().save(tmp_path / "c.cellpy")
    c = cellpy.get(tmp_path / "c.cellpy", testing=True)
    shutil.copyfile(NEWARE_UIO, live)
    with pytest.warns(UserWarning, match="not stored in cellpy-files") as caught:
        c.update()
    assert len([w for w in caught if "not stored in cellpy-files" in str(w.message)]) == 2
    assert {SOC_END, *SUMMARY_ENERGY_COLUMNS} <= set(c.data.summary.columns)


def test_excluded_steps_are_not_kept_in_the_energies_either(tmp_path):
    """The remade capacities include every step; the energies must match them."""
    live = tmp_path / "live.csv"
    c = _load(live, MID_CYCLE_3)
    c.make_summary(find_ir=True, calculate_energy=True, exclude_step_types=["discharge"])
    shutil.copyfile(NEWARE_UIO, live)
    with pytest.warns(UserWarning, match="exclude_step_types is not kept"):
        c.update()
    full = cellpy.get(NEWARE_UIO, **GET_KWARGS).add_energy_columns()
    assert_cell_frames_equal(c, full)


def test_columns_that_cannot_be_made_do_not_stop_the_update(tmp_path, monkeypatch):
    live = tmp_path / "live.csv"
    c = _load(live, MID_CYCLE_3).add_soc()
    shutil.copyfile(NEWARE_UIO, live)

    def _fail(**kwargs):
        raise ValueError("no nominal capacity")

    monkeypatch.setattr(c, "add_soc", _fail)
    with pytest.warns(UserWarning, match=r"could not remake the columns of add_soc\(\): no nominal capacity"):
        assert c.update() is True
    assert_cell_frames_equal(c, cellpy.get(NEWARE_UIO, **GET_KWARGS))


def test_additions_survive_reapplied_counter_resets(tmp_path):
    """Re-applying a cut remakes the summary once more."""
    live = tmp_path / "live.csv"
    c = _load(live, MID_CYCLE_3)
    raw, rc = c.data.raw, c.schema.raw
    last_cycle = int(raw[rc.cycle_num].max())
    step = int(raw.loc[raw[rc.cycle_num] == last_cycle, rc.step_num].iloc[-1])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c.reset_counters_at([(0, last_cycle, step)], columns=("charge", "discharge"))
    c.add_soc().add_energy_columns()
    shutil.copyfile(NEWARE_UIO, live)
    c.update()
    assert c.data.counter_resets
    assert {SOC_END, *SUMMARY_ENERGY_COLUMNS} <= set(c.data.summary.columns)


def test_full_reload_keeps_links_uuid_and_test_metadata(tmp_path):
    live = tmp_path / "live.csv"
    c = _load(live, SINGLE_CYCLE)
    link = SimpleNamespace(file_refs=())
    c.data.external_links["labdb"] = link
    c.data.meta_test_dependent.voltage_lim_high = 4.25
    uuids = [test.uuid for test in c.data.tests]
    loaded = c.data._provenance["loaded_datetime"]
    assert all(uuids)

    shutil.copyfile(NEWARE_UIO, live)
    assert c.update() is True
    assert c._load_marker is None  # went through the full reload
    assert c.external_links == {"labdb": link}
    assert [test.uuid for test in c.data.tests] == uuids
    assert c.data.meta_test_dependent.voltage_lim_high == 4.25
    assert c.data._provenance["loaded_datetime"] != loaded  # the rest describes the new load


def test_full_reload_keeps_the_name_of_a_reopened_cell(tmp_path):
    live = truncate_text_file(NEWARE_UIO, tmp_path / "live.csv", SINGLE_CYCLE)
    cellpy.get(live, cell_name="SAL_010", **GET_KWARGS).save(tmp_path / "c.cellpy")
    c = cellpy.get(tmp_path / "c.cellpy", testing=True)
    shutil.copyfile(NEWARE_UIO, live)
    assert c.update() is True
    assert c._load_marker is None  # went through the full reload
    assert c.cell_name == "SAL_010"


def test_append_raw_equals_a_fresh_load_with_the_same_addition():
    def add(c):
        return c.add_energy_columns().add_soc(anchor="empty_at_start", nom_cap=40.0)

    c = add(cellpy.get(PEC_FILES[:1], **PEC_KWARGS))
    c.append_raw(PEC_FILES)
    full = add(cellpy.get(PEC_FILES, **PEC_KWARGS))
    pd.testing.assert_frame_equal(c.data.summary.reset_index(drop=True), full.data.summary.reset_index(drop=True))


def test_append_to_cellpy_file_drops_the_energy_columns_with_a_warning(tmp_path):
    """Only some raw rows are in memory, so the energies cannot be integrated there."""
    path = tmp_path / "cell.cellpy"
    cellpy.get(PEC_FILES[:1], **PEC_KWARGS).add_energy_columns().add_soc(nom_cap=40.0).save(path)
    with pytest.warns(UserWarning, match="energy columns were dropped"):
        streaming.append_to_cellpy_file(path, PEC_FILES)
    columns = cellpy.get(path, testing=True).data.summary.columns
    assert SOC_END in columns
    assert not set(SUMMARY_ENERGY_COLUMNS) & set(columns)
