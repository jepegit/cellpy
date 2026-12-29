"""cellpy.utils.readings: check-up readings with explicit units."""

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import cellpy
from cellpy.utils.readings import (
    CYCLE_POLICY_BALANCED,
    DEFAULT_BALANCE_TOLERANCE,
    DEFAULT_RATE_TOLERANCE,
    Reading,
    checkup_readings,
)

from . import fdv
from ._isolated_config import REAL_HOME

PEC_DIR = Path(fdv.raw_data_dir) / "pec_multiple_tests"

# Optional private fixture (cellpy/cellpy-pec-fixtures). Checked in order.
_PEC_FIXTURE_CANDIDATES = [
    Path("/tmp/pec-fixtures/Test13311.csv"),
    Path("/agent/repos/cellpy-pec-fixtures/LGV_JP3_SK05A30027/pec01/Test13311.csv"),
    REAL_HOME / "cellpy-pec-fixtures" / "LGV_JP3_SK05A30027" / "pec01" / "Test13311.csv",
]
TEST13311 = next((p for p in _PEC_FIXTURE_CANDIDATES if p.is_file()), None)
needs_test13311 = pytest.mark.skipif(
    TEST13311 is None,
    reason="Test13311.csv from cellpy-pec-fixtures is not available",
)


@pytest.fixture(scope="module")
def cycled():
    """A cycled coin cell from a cellpy file (no mdbtools needed)."""
    return cellpy.get(Path(fdv.raw_data_dir) / "20231115_rate_cc.h5")


def _by_name(readings):
    return {r.name: r for r in readings}


def _synthetic_checkup_cell(cycles):
    """Minimal cell: each cycle is (cycle_num, Qch, Qdis, has_charge, has_discharge[, c_rate])."""
    summary_rows = []
    step_rows = []
    for row in cycles:
        cycle_num, qch, qdis, has_charge, has_discharge = row[:5]
        c_rate = row[5] if len(row) > 5 else None
        summary_rows.append(
            {
                "cycle_num": cycle_num,
                "charge_capacity": qch,
                "discharge_capacity": qdis,
                "ir_discharge": 0.0,
            }
        )
        if has_charge:
            step = {"cycle_num": cycle_num, "step_type": "charge"}
            if c_rate is not None:
                step["c_rate"] = c_rate
            step_rows.append(step)
        if has_discharge:
            step = {"cycle_num": cycle_num, "step_type": "discharge"}
            if c_rate is not None:
                step["c_rate"] = c_rate
            step_rows.append(step)
    data = SimpleNamespace(
        summary=pd.DataFrame(summary_rows),
        steps=pd.DataFrame(step_rows),
        raw=pd.DataFrame(),
        raw_units=SimpleNamespace(charge="Ah"),
    )
    return SimpleNamespace(data=data, unit_scaler_from_raw=lambda *_a, **_k: 1.0)


@pytest.mark.parametrize(
    "name, volts",
    [("Test25195.csv", 3.568858), ("Test25205.csv", 0.063965), ("Test25209.csv", 3.753438)],
)
def test_pec_ocv_test_gives_only_the_rest_voltage(name, volts):
    c = cellpy.get(PEC_DIR / name, instrument="pec_csv")

    readings = checkup_readings(c)

    assert [r.name for r in readings] == ["ocv"]
    assert readings[0].unit == "V"
    assert readings[0].value == pytest.approx(volts, abs=1e-5)


def test_capacity_is_in_ah_from_the_last_complete_cycle(cycled):
    summary = cycled.data.summary
    readings = _by_name(checkup_readings(cycled))

    capacity = readings["capacity"]
    row = summary[summary["cycle_num"] == capacity.cycle].iloc[-1]
    # The base summary column is in the tester's unit, here Ah; the reading is in Ah
    # whatever the session's cellpy units are (mAh by default).
    assert cycled.data.raw_units.charge == "Ah"
    assert capacity.unit == "Ah"
    assert capacity.value == pytest.approx(row["discharge_capacity"])
    assert capacity.value * 1000 == pytest.approx(
        row["discharge_capacity"] * cycled.unit_scaler_from_raw("mAh", "charge")
    )
    assert readings["charge_capacity"].cycle == capacity.cycle
    steps = cycled.data.steps
    in_cycle = set(steps.loc[steps["cycle_num"] == capacity.cycle, "step_type"])
    assert {"charge", "discharge"} <= in_cycle


def test_resistance_is_in_milliohm(cycled):
    readings = _by_name(checkup_readings(cycled))
    summary = cycled.data.summary
    row = summary[summary["cycle_num"] == readings["dc_resistance"].cycle].iloc[-1]
    ohm_per_raw = cycled.unit_scaler_from_raw("ohm", "resistance")

    assert readings["dc_resistance"].unit == "mOhm"
    assert readings["dc_resistance"].value == pytest.approx(row["ir_discharge"] * ohm_per_raw * 1000)


def test_a_chosen_cycle_is_used(cycled):
    readings = _by_name(checkup_readings(cycled, cycle=3))
    assert readings["capacity"].cycle == 3


def test_without_a_step_table_the_current_decides_the_ocv():
    c = cellpy.get(PEC_DIR / "Test25209.csv", instrument="pec_csv")
    c.data.steps = pd.DataFrame()

    assert [r.name for r in checkup_readings(c)] == ["ocv"]
    c.data.raw.loc[c.data.raw.index[-1], "current"] = 0.5  # A, not at rest
    assert checkup_readings(c) == []


def test_reading_as_dict():
    reading = Reading("ocv", 3.6, "V", 1, "note")
    assert reading.as_dict() == {"name": "ocv", "value": 3.6, "unit": "V", "cycle": 1, "note": "note"}


def test_default_policy_keeps_last_complete_even_when_unbalanced():
    """HPPC-like last complete cycle is still chosen unless balanced is requested."""
    cell = _synthetic_checkup_cell(
        [
            (1, 48.0, 0.0, True, False),
            (2, 62.4, 62.3, True, True),
            (3, 64.5, 64.3, True, True),
            (4, 66.0, 65.6, True, True),
            (5, 19.3, 85.0, True, True),  # pulse block
            (6, 32.8, 0.0, True, False),
        ]
    )

    default = _by_name(checkup_readings(cell))
    balanced = _by_name(checkup_readings(cell, cycle_policy=CYCLE_POLICY_BALANCED))

    assert default["capacity"].cycle == 5
    assert default["capacity"].value == pytest.approx(85.0)
    assert balanced["capacity"].cycle == 4
    assert balanced["capacity"].value == pytest.approx(65.6)
    assert balanced["charge_capacity"].value == pytest.approx(66.0)


def test_balanced_policy_falls_back_when_no_cycle_is_balanced():
    cell = _synthetic_checkup_cell(
        [
            (1, 10.0, 50.0, True, True),
            (2, 20.0, 80.0, True, True),
        ]
    )

    readings = _by_name(checkup_readings(cell, cycle_policy="balanced"))
    assert readings["capacity"].cycle == 2


def test_explicit_cycle_overrides_balanced_policy():
    cell = _synthetic_checkup_cell(
        [
            (2, 62.0, 62.0, True, True),
            (5, 19.0, 85.0, True, True),
        ]
    )

    readings = _by_name(checkup_readings(cell, cycle=5, cycle_policy="balanced"))
    assert readings["capacity"].cycle == 5


def test_balance_tolerance_controls_which_cycles_qualify():
    # Cycle 1 ratio = 1.15 → outside default 0.1, inside 0.2.
    # Cycle 2 is unbalanced so a tight tolerance falls back to it.
    cell = _synthetic_checkup_cell(
        [
            (1, 115.0, 100.0, True, True),
            (2, 20.0, 80.0, True, True),
        ]
    )
    tight = _by_name(checkup_readings(cell, cycle_policy="balanced"))
    loose = _by_name(
        checkup_readings(cell, cycle_policy="balanced", balance_tolerance=0.2)
    )

    assert tight["capacity"].cycle == 2  # cycle 1 rejected; fall back to last complete
    assert loose["capacity"].cycle == 1  # cycle 1 accepted as balanced


def test_unknown_cycle_policy_raises():
    cell = _synthetic_checkup_cell([(1, 1.0, 1.0, True, True)])
    with pytest.raises(ValueError, match="cycle_policy"):
        checkup_readings(cell, cycle_policy="soc_end")


def test_negative_balance_tolerance_raises():
    cell = _synthetic_checkup_cell([(1, 1.0, 1.0, True, True)])
    with pytest.raises(ValueError, match="balance_tolerance"):
        checkup_readings(cell, cycle_policy="balanced", balance_tolerance=-0.1)


def test_default_balance_tolerance_is_ten_percent():
    assert DEFAULT_BALANCE_TOLERANCE == pytest.approx(0.1)


@needs_test13311
def test_test13311_balanced_policy_skips_hppc_pulse_block():
    """SK05A30027 Test13311 (LG25oC charact P1a): last complete is HPPC cycle 5."""
    c = cellpy.get(
        TEST13311,
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
    )

    default = _by_name(checkup_readings(c))
    balanced = _by_name(checkup_readings(c, cycle_policy="balanced"))

    assert default["capacity"].cycle == 5
    assert default["capacity"].value == pytest.approx(85.02, abs=0.05)
    assert default["charge_capacity"].value == pytest.approx(19.35, abs=0.05)

    # Last balanced capacity-check cycle is C/20 (cycle 4), not the pulse block.
    assert balanced["capacity"].cycle == 4
    assert balanced["capacity"].value == pytest.approx(65.65, abs=0.05)
    assert balanced["charge_capacity"].value == pytest.approx(65.98, abs=0.05)


def test_rates_emit_rated_names_and_omit_anonymous_capacity():
    cell = _synthetic_checkup_cell(
        [
            (2, 62.4, 62.3, True, True, 0.75),
            (3, 64.5, 64.3, True, True, 0.25),
            (4, 66.0, 65.6, True, True, 0.05),
            (5, 19.3, 85.0, True, True, 0.75),  # peak 0.75 but also need multi-regime
        ]
    )
    # Make cycle 5 multi-regime so it does not steal 3c4.
    cell.data.steps = pd.concat(
        [
            cell.data.steps,
            pd.DataFrame([{"cycle_num": 5, "step_type": "discharge", "c_rate": 0.25}]),
        ],
        ignore_index=True,
    )

    readings = _by_name(checkup_readings(cell, rates=("3c4", "c4", "c20")))

    assert "capacity" not in readings
    assert readings["capacity_3c4"].cycle == 2
    assert readings["capacity_3c4"].value == pytest.approx(62.3)
    assert readings["capacity_c4"].cycle == 3
    assert readings["capacity_c4"].value == pytest.approx(64.3)
    assert readings["capacity_c20"].cycle == 4
    assert readings["capacity_c20"].value == pytest.approx(65.6)
    assert readings["charge_capacity_c4"].value == pytest.approx(64.5)


def test_rates_none_keeps_default_behaviour():
    cell = _synthetic_checkup_cell(
        [
            (2, 62.0, 62.0, True, True, 0.25),
            (5, 19.0, 85.0, True, True, 0.75),
        ]
    )
    readings = _by_name(checkup_readings(cell))
    assert readings["capacity"].cycle == 5
    assert "capacity_c4" not in readings


def test_default_rate_tolerance_constant():
    assert DEFAULT_RATE_TOLERANCE == pytest.approx(0.05)


def test_negative_rate_tolerance_raises():
    cell = _synthetic_checkup_cell([(1, 1.0, 1.0, True, True, 0.25)])
    with pytest.raises(ValueError, match="rate_tolerance"):
        checkup_readings(cell, rates=("c4",), rate_tolerance=-0.01)


@needs_test13311
def test_test13311_rates_pick_checkup_cycles_not_hppc():
    """SK05A30027 Test13311: 0.75C / C/4 / C/20 → cycles 2, 3, 4 (~62.3 / 64.3 / 65.6 Ah)."""
    c = cellpy.get(
        TEST13311,
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
    )

    readings = _by_name(checkup_readings(c, rates=("3c4", "c4", "c20")))

    assert readings["capacity_3c4"].cycle == 2
    assert readings["capacity_3c4"].value == pytest.approx(62.33, abs=0.05)
    assert readings["capacity_c4"].cycle == 3
    assert readings["capacity_c4"].value == pytest.approx(64.34, abs=0.05)
    assert readings["capacity_c20"].cycle == 4
    assert readings["capacity_c20"].value == pytest.approx(65.65, abs=0.05)
    assert "capacity" not in readings
    # Multi-regime HPPC pulse block (cycle 5, ~85/19 Ah) must not win any rate.
    assert {readings[name].cycle for name in ("capacity_3c4", "capacity_c4", "capacity_c20")} == {2, 3, 4}


# Optional HPPC-only and cycling fixtures from the same private repo.
_HPPC_CANDIDATES = [
    Path("/tmp/pec-fixtures/Test16472.csv"),
    Path("/agent/repos/cellpy-pec-fixtures/LGV_JP3_SK05A30027/pec01/Test16472.csv"),
]
_CYCLING_CANDIDATES = [
    Path("/tmp/pec-fixtures/Test14242.csv"),
    Path("/agent/repos/cellpy-pec-fixtures/LGV_JP3_SK05A30027/pec01/Test14242.csv"),
]
TEST16472 = next((p for p in _HPPC_CANDIDATES if p.is_file()), None)
TEST14242 = next((p for p in _CYCLING_CANDIDATES if p.is_file()), None)
needs_test16472 = pytest.mark.skipif(TEST16472 is None, reason="Test16472.csv not available")
needs_test14242 = pytest.mark.skipif(TEST14242 is None, reason="Test14242.csv not available")


@needs_test16472
def test_hppc_fixture_pulse_cycle_does_not_match_rates():
    """Test16472: multi-regime pulse cycle (~76/20 Ah) is rejected; a prior C/4 check-up may match."""
    from cellpy.utils.rate_match import match_rate_cycle, match_rate_cycles

    c = cellpy.get(
        TEST16472,
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
    )
    pulse_cycle = 3
    for token in ("3c4", "c4", "c20"):
        assert pulse_cycle not in match_rate_cycles(c.data.steps, token)
    readings = _by_name(checkup_readings(c, rates=("3c4", "c4", "c20")))
    # Pulse throughput must not be posted under a rate name.
    for name, reading in readings.items():
        if name.startswith("capacity"):
            assert reading.cycle != pulse_cycle
            assert reading.value < 70.0
    assert match_rate_cycle(c.data.steps, "3c4") is None
    assert match_rate_cycle(c.data.steps, "c20") is None


@needs_test14242
def test_cycling_fixture_has_no_c20_checkup_and_no_pulse_capacity():
    """Cycling (Test14242): no C/20 check-up; rated hits are balanced full cycles, not pulse Ah."""
    c = cellpy.get(
        TEST14242,
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
        passthrough_columns=[],
    )
    readings = _by_name(checkup_readings(c, rates=("3c4", "c4", "c20")))
    assert "capacity_c20" not in readings
    assert "capacity_c4" not in readings
    if "capacity_3c4" in readings:
        # Legitimate 0.75C cycling plateaus may match; they are balanced, not HPPC-like.
        assert readings["capacity_3c4"].value == pytest.approx(
            readings["charge_capacity_3c4"].value, rel=0.1
        )
        assert readings["capacity_3c4"].value < 70.0
