"""GITT pulses, diffusivity and equilibrium voltage (`cellpy.gitt`)."""

import inspect

import numpy as np
import pandas as pd
import pytest

import cellpy
from cellpy import gitt
from cellpy.exporters import to_ampworks

from . import fdv

GITT_CYCLE = 5  # charge and discharge pulses of 180 s, with 900 s rests

RADIUS = 2e-6  # m
DIFFUSIVITY = 1e-16  # m2/s, so R2 / D is 40 000 s
OHMIC = 0.5  # ohm
CURRENT = 1e-3  # A
PULSE, REST = 600, 7200  # s
VOLTAGE_RISE = 1.0  # V for each unit of the average concentration
FILLING = 1e-5  # change in average concentration per second of charge


def _surface_excess(time):
    """Surface concentration of a sphere filled at a constant rate (exact, from t = 0)."""
    tau = np.clip(time, 0, None) * DIFFUSIVITY / RADIUS**2
    n = np.arange(1, 301)
    roots = n * np.pi
    for _ in range(50):  # the positive roots of tan(x) = x
        roots = n * np.pi + np.arctan(roots)
    series = (np.exp(-np.outer(tau, roots**2)) / roots**2).sum(axis=1)
    # FILLING = 3 * flux / R, and the average rises by 3 * tau in these units.
    scale = FILLING * RADIUS**2 / DIFFUSIVITY / 3
    return np.where(time > 0, scale * (3 * tau + 0.2 - 2 * series), 0.0)


def _gitt_raw(signs=(1, 1, 1), every=2.0, current=CURRENT):
    """Raw rows for one pulse per sign, with a rest before, between and after."""
    parts = [(0, 0.0, REST)]
    for sign in signs:
        parts += [(sign, parts[-1][2], parts[-1][2] + PULSE)]
        parts += [(0, parts[-1][2], parts[-1][2] + REST)]
    rows = []
    for number, (sign, start, stop) in enumerate(parts, start=1):
        # The first record of each step is logged one interval into it.
        time = np.arange(start + every, stop + every / 2, every)
        rows.append(pd.DataFrame({"time": time, "step_time": time - start, "current": sign * current, "step": number}))
    raw = pd.concat(rows, ignore_index=True)
    level = np.full(len(raw), 3.5)
    for sign, start, stop in parts:
        if sign:
            level += sign * VOLTAGE_RISE * (_surface_excess(raw.time - start) - _surface_excess(raw.time - stop))
    raw["voltage"] = level + raw.current * OHMIC
    return raw


def _cell(raw, cycle=1, **units):
    c = cellpy.get(initialize=True)
    cols = c.schema.raw
    c.data.raw = pd.DataFrame(
        {
            cols.test_id: 1,
            cols.cycle_num: cycle,
            cols.step_num: raw["step"],
            cols.test_time: raw["time"],
            cols.step_time: raw["step_time"],
            cols.current: raw["current"],
            cols.potential: raw["voltage"],
        }
    )
    c.data.raw_units.update(units)
    return c


@pytest.fixture(scope="module")
def gitt_cell():
    return cellpy.get(fdv.gitt_file_path)


@pytest.mark.parametrize("sign, direction", [(1, "charge"), (-1, "discharge")])
def test_known_diffusivity_is_found(sign, direction):
    table = gitt.pulses(_cell(_gitt_raw([sign] * 3)), radius=RADIUS)

    assert list(table.columns) == list(gitt.PULSE_COLS)
    assert table["direction"].tolist() == [direction] * 3
    # The sqrt(t) law is the limit for short times: the exact solution lies
    # a little above it, so the method gives a somewhat low value.
    assert table["diffusivity"].to_numpy() == pytest.approx(DIFFUSIVITY, rel=0.15)
    assert (table["diffusivity"] < DIFFUSIVITY).all()
    assert table["r_ohmic"].to_numpy() == pytest.approx(OHMIC, rel=0.15)
    assert (table["r_squared"] > 0.999).all()
    assert table["t_over_tau"].to_numpy() == pytest.approx(60 * DIFFUSIVITY / RADIUS**2, rel=0.15)


def test_shorter_fit_is_closer_to_the_known_diffusivity():
    cell = _cell(_gitt_raw(every=0.5))
    error = [
        abs(gitt.pulses(cell, radius=RADIUS, tmax=tmax)["diffusivity"].iloc[1] / DIFFUSIVITY - 1) for tmax in (10, 300)
    ]
    assert error[0] < error[1]


def test_times_and_capacity_when_the_first_record_is_late():
    # Records every 10 s: the pulse starts at the switch, not at its first record.
    table = gitt.pulses(_cell(_gitt_raw([1, 1, -1], every=10.0)))

    assert table["time"].tolist() == [7200, 15000, 22800]
    assert table["pulse_duration"].tolist() == [PULSE] * 3
    # The file starts with the first record, so that rest is one interval shorter.
    assert table["rest_before"].tolist() == [REST - 10, REST, REST]
    assert table["current"].tolist() == [CURRENT, CURRENT, -CURRENT]
    charge = CURRENT * PULSE / 3600
    assert table["capacity"].to_numpy() == pytest.approx([0, charge, 2 * charge])
    assert table["v_eq_after"].iloc[:-1].tolist() == table["v_eq"].iloc[1:].tolist()


def test_length_and_charge_when_the_last_record_is_early():
    # Without the last record, the pulse still ends where the next step begins.
    raw = _gitt_raw([1, 1], every=10.0)
    expected = gitt.pulses(_cell(raw), radius=RADIUS)
    is_last = raw.step != raw.step.shift(-1)
    table = gitt.pulses(_cell(raw[~is_last]), radius=RADIUS)

    for column in ("pulse_duration", "rest_before", "capacity"):
        assert table[column].to_numpy() == pytest.approx(expected[column].to_numpy()), column
    assert table["diffusivity"].to_numpy() == pytest.approx(expected["diffusivity"].to_numpy(), rel=0.02)


def test_start_when_the_pulse_step_begins_with_a_record_without_current():
    raw = _gitt_raw([1, 1], every=10.0)
    expected = gitt.pulses(_cell(raw), radius=RADIUS)
    first = raw.index[(raw.step % 2 == 0) & (raw.step_time == 10.0)]
    extra = raw.loc[first - 1].assign(step=raw.loc[first, "step"].to_numpy(), step_time=0.0)
    with_extra = pd.concat([raw, extra]).sort_values(["time", "step"], kind="stable")
    table = gitt.pulses(_cell(with_extra), radius=RADIUS)

    # The extra record is the last one of the rest, so the drift changes a little.
    pd.testing.assert_frame_equal(table.drop(columns="rest_drift"), expected.drop(columns="rest_drift"))


def test_start_is_the_first_record_when_a_step_holds_both_rest_and_pulse():
    raw = _gitt_raw([1], every=10.0).assign(step=1)
    raw["step_time"] = raw["time"]
    assert gitt.pulses(_cell(raw))["time"].tolist() == [REST + 10]


def test_start_when_the_current_is_switched_inside_a_sparsely_logged_step():
    # Step 3 begins with a rest that has only one record, 10 s into the step.
    raw = _gitt_raw([1, 1], every=2.0)
    pulse = raw.step == 4
    switch = raw.time[pulse].iloc[0]
    in_rest = (raw.step == 3) & (raw.step_time > 3600)
    raw.loc[in_rest, "step_time"] -= 3600
    raw.loc[pulse, "step_time"] += 3600
    raw.loc[in_rest | pulse, "step"] = 4
    raw = raw[~in_rest | (raw.step_time == 10)]

    table = gitt.pulses(_cell(raw))
    assert table["time"].iloc[1] == switch
    assert table["rest_before"].iloc[1] == pytest.approx(REST, abs=2)


@pytest.mark.parametrize("same_step_number", [True, False])
def test_start_when_the_step_begins_at_the_last_rest_record(same_step_number):
    # The first pulse record comes 5 s into the step, and the next ones every 2 s.
    raw = _gitt_raw([1, 1], every=1.0)
    raw = raw[(raw.step % 2 == 1) | ((raw.step_time >= 5) & (raw.step_time % 2 == 1))]
    if same_step_number:
        raw = raw.assign(step=1)
    rounding = 1e-6
    table = gitt.pulses(_cell(raw.assign(step_time=raw.step_time + rounding)))
    assert table["time"].to_numpy() == pytest.approx([REST, 2 * REST + PULSE], abs=1e-5)


def test_radius_of_a_thick_flat_electrode():
    assert gitt.pulses(_cell(_gitt_raw([1])), radius=3 * 5e-4)["diffusivity"].notna().all()


def test_units_are_converted():
    raw = _gitt_raw()
    expected = gitt.pulses(_cell(raw), radius=RADIUS)
    scaled = raw.assign(current=raw.current * 1000, voltage=raw.voltage * 1000)
    table = gitt.pulses(_cell(scaled, current="mA", voltage="mV"), radius=RADIUS)
    pd.testing.assert_frame_equal(table, expected, check_dtype=False)


def test_no_radius_gives_only_the_ratio():
    table = gitt.pulses(_cell(_gitt_raw()))
    assert table["diffusivity"].isna().all()
    assert table["d_over_r2"].to_numpy() == pytest.approx(DIFFUSIVITY / RADIUS**2, rel=0.15)


def test_only_pulses_between_long_rests_count():
    cell = _cell(_gitt_raw())
    assert len(gitt.pulses(cell)) == 3
    assert gitt.pulses(cell, min_rest=REST + 1).empty
    assert gitt.pulses(cell, max_pulse=PULSE - 1).empty
    assert list(gitt.pulses(cell, max_pulse=PULSE - 1).columns) == list(gitt.PULSE_COLS)
    assert len(gitt.pulses(cell, max_pulse=None)) == 3

    raw = _gitt_raw()
    no_rest_at_the_end = raw[raw.step < 7]
    assert len(gitt.pulses(_cell(no_rest_at_the_end))) == 2


def test_no_diffusivity_when_the_current_falls():
    raw = _gitt_raw()
    tail = (raw.step == 4) & (raw.step_time > 400)
    raw.loc[tail, "current"] *= 0.5
    table = gitt.pulses(_cell(raw), radius=RADIUS)
    assert table["diffusivity"].isna().tolist() == [False, True, False]
    assert table["slope"].notna().all()


def test_no_diffusivity_when_the_rest_voltage_goes_the_wrong_way():
    raw = _gitt_raw([1])
    raw.loc[raw.step == 3, "voltage"] = 3.4
    table = gitt.pulses(_cell(raw), radius=RADIUS)
    assert table["diffusivity"].isna().all()


def test_too_few_records_give_no_fit():
    table = gitt.pulses(_cell(_gitt_raw(every=30.0)), radius=RADIUS)
    assert table["n_fit"].tolist() == [2, 2, 2]
    assert table[["slope", "diffusivity"]].isna().all(axis=None)
    assert table["v_eq"].notna().all()


@pytest.mark.parametrize(
    "arguments, message",
    [
        ({"direction": "up"}, "direction"),
        ({"radius": 1.8}, "metres"),
        ({"radius": 0}, "metres"),
        ({"tmin": 60, "tmax": 60}, "tmin"),
        ({"cycles": 7}, "no raw data"),
    ],
)
def test_bad_arguments(arguments, message):
    with pytest.raises(ValueError, match=message):
        gitt.pulses(_cell(_gitt_raw([1])), **arguments)


def test_measured_cell(gitt_cell):
    table = gitt.pulses(gitt_cell, cycles=GITT_CYCLE, radius=1.8e-6)

    assert table["direction"].value_counts().to_dict() == {"discharge": 94, "charge": 93}
    charge = gitt.pulses(gitt_cell, cycles=GITT_CYCLE, direction="charge", radius=1.8e-6)
    assert len(charge) == 93
    assert (charge["r_squared"] > 0.98).all()
    assert (charge["t_over_tau"] < 0.01).all()
    assert charge["v_eq"].is_monotonic_increasing
    # ampworks 0.2.0.dev0 gives a median of 1.56e-16 m2/s for these pulses. It
    # takes dE/dt over two pulses, so single pulses differ more.
    assert charge["diffusivity"].median() == pytest.approx(1.56e-16, rel=0.03)

    # The capacity follows the tester's own counter.
    raw = gitt_cell.data.raw
    raw = raw[raw["cycle_num"] == GITT_CYCLE]
    at_last_pulse = raw.loc[raw["test_time"] >= charge["time"].iloc[-1], "cumulative_charge_capacity"].iloc[0]
    assert charge["capacity"].iloc[-1] == pytest.approx(at_last_pulse, rel=0.005)


def test_same_fit_as_ampworks(gitt_cell):
    amp = pytest.importorskip("ampworks")
    if "return_stats" not in inspect.signature(amp.gitt.extract_params).parameters:
        pytest.skip("ampworks 0.1 returns other columns")
    data = to_ampworks(gitt_cell, cycles=GITT_CYCLE, direction="charge")
    _, stats = amp.gitt.extract_params(data, radius=1.8e-6, return_stats=True)
    table = gitt.pulses(gitt_cell, cycles=GITT_CYCLE, direction="charge")
    assert table["slope"].to_numpy() == pytest.approx(stats["dUdrt"].to_numpy(), rel=1e-5)
    assert table["v_fit_start"].to_numpy() == pytest.approx(stats["Eeq"].to_numpy(), abs=1e-6)
