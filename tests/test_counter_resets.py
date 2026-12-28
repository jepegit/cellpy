"""Caller-named counter resets inside a cycle (#1297)."""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pytest

from cellpy.readers import updating
from cellpy.utils import counter_resets as cr


def _pec_like_raw():
    """One cycle shaped like the PEC file in #1297, then a normal cycle.

    Cycle 1: a charge (step 1), a pulse loop that never resets the counter
    (steps 2 and 3 repeated three times, 1 Ah discharge per pulse), then the
    real discharge (step 4, 10 Ah) and a rest (step 5). Cycle 2 is plain.
    """
    rows = []  # (cycle, step, charge, discharge)
    q_c = q_d = 0.0
    for k in range(4):
        q_c += 2.5
        rows.append((1, 1, q_c, q_d))
    for _ in range(3):
        for _ in range(2):
            q_d += 0.5
            rows.append((1, 2, q_c, q_d))
        rows.append((1, 3, q_c, q_d))  # rest between pulses
    for _ in range(5):
        q_d += 2.0
        rows.append((1, 4, q_c, q_d))
    rows.append((1, 5, q_c, q_d))
    q_c = q_d = 0.0
    for k in range(3):
        q_c += 3.0
        rows.append((2, 1, q_c, q_d))
    for k in range(3):
        q_d += 3.0
        rows.append((2, 4, q_c, q_d))
    raw = pd.DataFrame(
        rows, columns=["cycle_num", "step_num", "cumulative_charge_capacity", "cumulative_discharge_capacity"]
    )
    raw.insert(0, "datapoint_num", np.arange(1, len(raw) + 1))
    raw.insert(0, "test_id", 0)
    raw["cumulative_discharge_energy"] = 3.6 * raw["cumulative_discharge_capacity"]
    return raw


def _cycle_total(raw, cycle, column):
    return raw.loc[raw.cycle_num == cycle, column].iloc[-1]


@pytest.mark.essential
def test_cut_before_real_discharge_gives_the_real_discharge():
    raw = _pec_like_raw()
    assert _cycle_total(raw, 1, "cumulative_discharge_capacity") == pytest.approx(13.0)
    out, report = cr.reset_counters_frame(raw, cr.make_cuts([(0, 1, 4)]))
    assert _cycle_total(out, 1, "cumulative_discharge_capacity") == pytest.approx(10.0)
    assert _cycle_total(out, 1, "cumulative_discharge_energy") == pytest.approx(36.0)
    # rows before the cut and the other direction are untouched
    before = raw.step_num.to_numpy() < 4
    before &= raw.cycle_num.to_numpy() == 1
    pd.testing.assert_series_equal(
        out.loc[before, "cumulative_discharge_capacity"], raw.loc[before, "cumulative_discharge_capacity"]
    )
    pd.testing.assert_series_equal(out.cumulative_charge_capacity, raw.cumulative_charge_capacity)
    row = report[report.column == "cumulative_discharge_capacity"].iloc[0]
    assert (row.cycle, row.steps, row.total_before, row.total_after) == (1, [4], 13.0, 10.0)


@pytest.mark.essential
def test_uncut_cycles_are_unchanged_bit_for_bit():
    raw = _pec_like_raw()
    out, _ = cr.reset_counters_frame(raw, cr.make_cuts([(0, 1, 4)], columns=("charge", "discharge")))
    other = raw.cycle_num == 2
    pd.testing.assert_frame_equal(out[other], raw[other])
    assert raw is not out


def test_repeated_step_every_visit_or_one_visit():
    raw = _pec_like_raw()
    every, _ = cr.reset_counters_frame(raw, cr.make_cuts([(0, 1, 2)]))
    # every pulse restarts: the cycle total is the last pulse plus the real discharge
    assert _cycle_total(every, 1, "cumulative_discharge_capacity") == pytest.approx(11.0)
    second, _ = cr.reset_counters_frame(raw, cr.make_cuts([(0, 1, 2, 2)]))
    assert _cycle_total(second, 1, "cumulative_discharge_capacity") == pytest.approx(12.0)


def test_cut_at_first_row_of_cycle_changes_nothing():
    raw = _pec_like_raw()
    out, report = cr.reset_counters_frame(raw, cr.make_cuts([(0, 1, 1)], columns="charge"))
    pd.testing.assert_frame_equal(out, raw)
    assert report.total_before.tolist() == report.total_after.tolist()


@pytest.mark.parametrize(
    "cut, message",
    [((0, 1, 99), "step 99"), ((0, 9, 1), "cycle 9"), ((5, 1, 1), "test_id=5"), ((0, 1, 2, 4), "visit 4")],
)
def test_unknown_cut_raises(cut, message):
    with pytest.raises(ValueError, match=message):
        cr.reset_counters_frame(_pec_like_raw(), cr.make_cuts([cut]))


@pytest.mark.parametrize(
    "bad", [dict(cuts=[(0, 1)]), dict(cuts=[(0, 1, 2)], columns=("both",)), dict(cuts=[(0, 1, 2, 0)])]
)
def test_malformed_cuts_raise(bad):
    with pytest.raises(ValueError):
        cr.make_cuts(**bad)


def test_record_round_trip():
    cut = cr.make_cuts([(1, 6, 269, 2)], columns=("charge", "discharge"))[0]
    assert cr.CounterCut.from_record(cut.to_record()) == cut


def test_warning_names_cycle_steps_and_totals():
    _, report = cr.reset_counters_frame(_pec_like_raw(), cr.make_cuts([(0, 1, 4)]))
    with pytest.warns(cr.CounterResetWarning, match=r"cycle 1 steps \[4\]: cumulative_discharge_capacity 13 -> 10"):
        cr.warn_about_changes(report)


def test_no_warning_when_nothing_changes():
    _, report = cr.reset_counters_frame(_pec_like_raw(), cr.make_cuts([(0, 1, 1)], columns="charge"))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        cr.warn_about_changes(report)


# ---------- on a real cell -------------------------------------------------


@pytest.fixture
def pec_cell(parameters):
    import cellpy

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return cellpy.get(parameters.pec_file_path, instrument="pec_csv")


def _summary_value(cell, cycle, column):
    summary = cell.data.summary
    return summary.loc[summary[cell.schema.summary.cycle_num] == cycle, column].iloc[0]


@pytest.mark.essential
def test_cell_reset_rewrites_raw_refreshes_summary_and_warns(pec_cell):
    c = pec_cell
    charge = c.schema.summary.charge_capacity
    assert _summary_value(c, 2, charge) > 40
    untouched = c.data.summary[c.data.summary[c.schema.summary.cycle_num] != 2].copy()
    # cycle 2: charge (step 8), rest, discharge (step 10), rest. Cutting the
    # charge counter at the discharge step leaves no charge in the cycle.
    with pytest.warns(cr.CounterResetWarning, match="cycle 2"):
        out = c.reset_counters_at(cuts=[(0, 2, 10)], columns=("charge",))
    assert out is c
    assert _summary_value(c, 2, charge) == pytest.approx(0.0, abs=1e-9)
    assert c.data.counter_resets == [{"test_id": 0, "cycle": 2, "step": 10, "visit": None, "columns": ["charge"]}]
    after = c.data.summary[c.data.summary[c.schema.summary.cycle_num] != 2]
    for column in (charge, c.schema.summary.discharge_capacity):
        np.testing.assert_array_equal(after[column].to_numpy(), untouched[column].to_numpy())


def test_cell_save_and_reload_keeps_cuts_and_values(pec_cell, tmp_path):
    import cellpy

    c = pec_cell
    with pytest.warns(cr.CounterResetWarning):
        c.reset_counters_at(cuts=[(0, 2, 10)], columns=("charge",))
    path = tmp_path / "cut.cellpy"
    c.save(path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        reloaded = cellpy.get(path)
    assert reloaded.data.counter_resets == c.data.counter_resets
    charge = c.schema.summary.charge_capacity
    assert _summary_value(reloaded, 2, charge) == pytest.approx(0.0, abs=1e-9)
    assert cellpy.read_meta(path)["counter_resets"] == c.data.counter_resets


def test_apply_counter_resets_on_a_fresh_raw_load(pec_cell, parameters):
    import cellpy

    with pytest.warns(cr.CounterResetWarning):
        pec_cell.reset_counters_at(cuts=[(0, 2, 10)], columns=("charge",))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fresh = cellpy.get(parameters.pec_file_path, instrument="pec_csv")
    assert fresh.data.counter_resets == []
    with pytest.warns(cr.CounterResetWarning):
        fresh.apply_counter_resets(pec_cell.data.counter_resets)
    raw_column = "cumulative_charge_capacity"
    np.testing.assert_array_equal(fresh.data.raw[raw_column].to_numpy(), pec_cell.data.raw[raw_column].to_numpy())
    assert fresh.data.counter_resets == pec_cell.data.counter_resets


# ---------- update() keeps the cuts on a growing file ---------------------

HEAD_ROWS = 7000  # inside cycle 3 of the neware UIO file (step 6)
CUT = [(0, 3, 4)]  # cycle 3, step 4 (a discharge)


@pytest.fixture
def growing_cut_cell(tmp_path):
    """A head of a live file, cut in its last (still open) cycle."""
    import cellpy
    from tests.incremental_support import NEWARE_KWARGS, NEWARE_UIO, truncate_text_file

    live = truncate_text_file(NEWARE_UIO, tmp_path / "live.csv", HEAD_ROWS)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = cellpy.get(live, **NEWARE_KWARGS)
        c.reset_counters_at(cuts=CUT, columns=("discharge",))
    return c, live


def _full_neware(cut):
    import cellpy
    from tests.incremental_support import NEWARE_KWARGS, NEWARE_UIO

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = cellpy.get(NEWARE_UIO, **NEWARE_KWARGS)
        if cut:
            c.reset_counters_at(cuts=CUT, columns=("discharge",))
    return c


def _grow(live):
    import shutil

    from tests.incremental_support import NEWARE_UIO

    shutil.copyfile(NEWARE_UIO, live)


def _assert_same_counters(cell, reference):
    for column in ("cumulative_charge_capacity", "cumulative_discharge_capacity"):
        np.testing.assert_allclose(cell.data.raw[column].to_numpy(), reference.data.raw[column].to_numpy())
    np.testing.assert_allclose(
        cell.data.summary.discharge_capacity.to_numpy(), reference.data.summary.discharge_capacity.to_numpy()
    )


@pytest.mark.essential
def test_incremental_update_reapplies_cut_to_the_growing_cycle(growing_cut_cell):
    c, live = growing_cut_cell
    records = list(c.data.counter_resets)
    _grow(live)
    assert c.update() is True
    assert c._load_marker is not None  # went through the incremental path
    _assert_same_counters(c, _full_neware(cut=True))
    assert c.data.counter_resets == records


def test_update_with_a_cut_keeps_step_ir(growing_cut_cell):
    c, live = growing_cut_cell
    c.add_step_ir()
    _grow(live)
    assert c.update() is True
    reference = _full_neware(cut=True).add_step_ir()
    for column in ("ir_start_discharge", "ir_end_discharge"):
        assert reference.data.summary[column].notna().any()
        np.testing.assert_allclose(c.data.summary[column].to_numpy(), reference.data.summary[column].to_numpy())


def test_full_reload_update_reapplies_cut(growing_cut_cell, monkeypatch):
    c, live = growing_cut_cell
    monkeypatch.setattr(updating, "_update_incremental", lambda *a, **k: (_ for _ in ()).throw(ValueError("no")))
    _grow(live)
    assert c.update() is True
    _assert_same_counters(c, _full_neware(cut=True))
    assert c.data.counter_resets == [{"test_id": 0, "cycle": 3, "step": 4, "visit": None, "columns": ["discharge"]}]


@pytest.mark.parametrize("how", ["keyword", "config"])
def test_update_can_leave_the_cut_off(growing_cut_cell, monkeypatch, how):
    from cellpy import config

    c, live = growing_cut_cell
    kwargs = {}
    if how == "keyword":
        kwargs["reapply_counter_resets"] = False
    else:
        monkeypatch.setattr(config.reader, "reapply_counter_resets", False)
    _grow(live)
    with pytest.warns(UserWarning, match="lost their counter resets"):
        assert c.update(**kwargs) is True
    _assert_same_counters(c, _full_neware(cut=False))
    assert c.data.counter_resets == []
