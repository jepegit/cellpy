"""Two rounds in one cycle, with the counters set back to 0 between them."""

import warnings

import pandas as pd
import pytest

import cellpy
from cellpy.readers.instruments.harmonize import ResetGranularityWarning

ROUND_1 = (0.00316, 0.00345)  # charge, discharge (Ah)
ROUND_2 = (0.00271, 0.00275)
CURRENT = 1e-4
ROWS_PER_STEP = 20
SPLIT_AT = 5 * ROWS_PER_STEP + 1  # each round has five steps


def _export(path, *, carry_on=False, discharge_restarts_late=False, drop_points=()):
    """An Arbin SQL .h5 export: two rounds in cycle 1, then one more cycle.

    carry_on: the counters do not restart in round 2.
    discharge_restarts_late: the discharge counter restarts first when round 2 discharges.
    """
    rows, time = [], 0.0
    charge = discharge = 0.0
    rounds = [(1, 0, ROUND_1), (1, 10, ROUND_2), (2, 0, ROUND_2)]
    for number, (cycle, first_step, (q_charge, q_discharge)) in enumerate(rounds):
        in_round_2 = number == 1
        if not (in_round_2 and carry_on):
            charge = 0.0
            if not (in_round_2 and discharge_restarts_late):
                discharge = 0.0
        for step, sign in enumerate((0, -1, 0, 1, 0), start=first_step + 1):
            if in_round_2 and discharge_restarts_late and sign < 0:
                discharge = 0.0
            amount = {0: 0.0, 1: q_charge, -1: q_discharge}[sign]
            duration = amount / CURRENT * 3600 or 600.0
            for i in range(ROWS_PER_STEP):
                part = i / (ROWS_PER_STEP - 1)
                q_c = charge + part * amount * (sign > 0)
                q_d = discharge + part * amount * (sign < 0)
                rows.append(
                    {
                        "Test_ID": 1,
                        "Data_Point": len(rows) + 1,
                        "Date_Time": int((1.77e9 + time + part * duration) * 1e7),
                        "Test_Time": time + part * duration,
                        "Step_Time": part * duration,
                        "Cycle_Index": cycle,
                        "Step_Index": step,
                        "Current": sign * CURRENT,
                        "Voltage": {0: 3.3, 1: 3.0 + 1.2 * part, -1: 4.2 - 1.2 * part}[sign],
                        "Power": 0.0,
                        "Charge_Capacity": q_c,
                        "Discharge_Capacity": q_d,
                        "Charge_Energy": 3.5 * q_c,
                        "Discharge_Energy": 3.3 * q_d,
                        "Internal_Resistance": 0.0,
                        "Aux_Voltage_1": 0.0,
                    }
                )
            charge, discharge, time = q_c, q_d, time + duration + 1
    data = pd.DataFrame(rows)
    data = data[~data["Data_Point"].isin(drop_points)]
    with pd.HDFStore(path, mode="w") as store:
        store.put("data_df", data)
        store.put("info_df", pd.DataFrame({"Test_ID": [1], "IV_Ch_ID": [2], "SpecificMASS": [1.0]}))
        store.put("stat_df", pd.DataFrame({"Test_ID": [1]}))
    return path


def _load(path):
    """The cell and its counter warnings."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cell = cellpy.get(path, instrument="arbin_sql_h5", mass=1.0)
    return cell, [str(w.message) for w in caught if issubclass(w.category, ResetGranularityWarning)]


def _capacities(cell):
    summary = cell.data.summary
    return list(zip(summary["charge_capacity"], summary["discharge_capacity"], strict=True))


@pytest.mark.essential
def test_one_warning_names_the_cycle_and_the_data_point(tmp_path):
    cell, messages = _load(_export(tmp_path / "restart.h5"))
    assert _capacities(cell)[0] == pytest.approx(ROUND_2)  # not changed on load
    assert len(messages) == 1
    assert f"inside 1 of 2 cycles: cycle 1 at data point {SPLIT_AT} (" in messages[0]
    assert "mod_raw_split_cycle" in messages[0]


@pytest.mark.essential
@pytest.mark.parametrize(
    "export",
    [
        {},
        {"carry_on": True},
        {"discharge_restarts_late": True},
        {"drop_points": (SPLIT_AT - 1,)},
    ],
    ids=["restarted", "carried_on", "discharge_restarts_late", "gap_before_split"],
)
def test_split_gives_each_round_its_own_capacity(tmp_path, export):
    cell, _ = _load(_export(tmp_path / "rounds.h5", **export))
    cell.mod_raw_split_cycle([SPLIT_AT])
    cell.make_step_table()
    cell.make_summary()
    assert [pytest.approx(c) for c in _capacities(cell)] == [ROUND_1, ROUND_2, ROUND_2]
    raw = cell.data.raw
    ends = raw.groupby("cycle_num")[["cumulative_charge_energy", "cumulative_discharge_energy"]].last()
    assert ends.loc[2].tolist() == pytest.approx([3.5 * ROUND_2[0], 3.3 * ROUND_2[1]])


def test_the_second_file_is_split_at_its_shifted_data_point(tmp_path):
    files = [_export(tmp_path / "cell_01.h5"), _export(tmp_path / "cell_02.h5")]
    with pytest.warns(ResetGranularityWarning, match="the raw file's own"):
        cell = cellpy.get(files, instrument="arbin_sql_h5", mass=1.0)
    rows_per_file = len(cell.data.raw) // 2
    cell.mod_raw_split_cycle([SPLIT_AT, rows_per_file + SPLIT_AT])
    cell.make_step_table()
    cell.make_summary()
    assert [pytest.approx(c) for c in _capacities(cell)] == 2 * [ROUND_1, ROUND_2, ROUND_2]


def test_many_restarts_are_cut_short():
    import polars as pl
    from cellpycore.config import default_schema
    from cellpycore.units import CellpyUnits

    from cellpy.readers.instruments.declarations import LoaderDeclarations
    from cellpy.readers.instruments.harmonize import normalize_reset_granularity

    schema = default_schema().raw
    frame = pl.DataFrame(
        {
            schema.datapoint_num: range(1, 17),
            schema.cycle_num: [1] * 16,
            schema.cumulative_charge_capacity: [0.0, 1.0] * 8,
        }
    )
    with pytest.warns(ResetGranularityWarning, match=r"at data point 11 .*; and 2 more\."):
        normalize_reset_granularity(frame, LoaderDeclarations(column_map={}, raw_units=CellpyUnits()))
