"""Impedance points inside the cycling record: ``cellpy.eis`` and its exporters.

The test cell has no impedance data, so sweeps of a known circuit (a resistor
in series with a resistor and capacitor in parallel) are written over the rows
of a few long steps.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from cellpy import eis
from cellpy.exporters import to_eis_arrays, to_eis_csv

R0, R1, C1 = 2.0, 10.0, 1e-4  # Ohm, Ohm, F
POINTS_PER_SWEEP = 20


def circuit(frequency: np.ndarray) -> np.ndarray:
    return R0 + R1 / (1 + 2j * np.pi * frequency * R1 * C1)


def _long_steps(cell, n_steps: int, n_rows: int) -> pd.DataFrame:
    """The first steps with at least ``n_rows`` rows (not the step that opens the file)."""
    steps, hdr = cell.data.steps, cell.schema.steps
    n = steps[hdr.datapoint_num_last] - steps[hdr.datapoint_num_first] + 1
    opens_the_file = steps[hdr.datapoint_num_first] == steps[hdr.datapoint_num_first].min()
    return steps.loc[(n >= n_rows) & ~opens_the_file].sort_values(hdr.datapoint_num_first).head(n_steps)


def _write_sweeps(cell, step, n_sweeps: int, modulus_column: str) -> None:
    """Write ``n_sweeps`` sweeps (1 MHz to 0.1 Hz) over the first rows of a step."""
    raw, raw_hdr, steps_hdr = cell.data.raw, cell.schema.raw, cell.schema.steps
    first = step[steps_hdr.datapoint_num_first]
    datapoints = np.arange(first, first + n_sweeps * POINTS_PER_SWEEP)
    rows = raw.index[raw[raw_hdr.datapoint_num].isin(datapoints)]
    frequency = np.tile(np.logspace(6, -1, POINTS_PER_SWEEP), n_sweeps)
    z = circuit(frequency)
    raw.loc[rows, eis.FREQUENCY] = frequency.astype(np.float32)  # testers store float32
    raw.loc[rows, modulus_column] = np.abs(z)
    raw.loc[rows, eis.PHASE] = np.rad2deg(np.angle(z))


@pytest.fixture(params=["amplitude", "ac_impedance"])
def eis_cell(cell, request):
    """A cell with one sweep in one step and two sweeps in a later step."""
    modulus_column = request.param
    raw = cell.data.raw
    other = next(name for name in eis.MODULUS_CANDIDATES if name != modulus_column)
    cell.data.raw = raw.drop(columns=[other, eis.PHASE], errors="ignore").assign(
        **{eis.FREQUENCY: 0.0, modulus_column: np.nan, eis.PHASE: np.nan}
    )
    one_sweep, two_sweeps = (step for _, step in _long_steps(cell, 2, 2 * POINTS_PER_SWEEP + 5).iterrows())
    _write_sweeps(cell, one_sweep, 1, modulus_column)
    _write_sweeps(cell, two_sweeps, 2, modulus_column)
    cell.eis_steps = [one_sweep, two_sweeps]
    return cell


def test_cell_without_impedance_points_gives_empty_frames(cell):
    assert not eis.has_eis(cell)
    assert eis.get_eis(cell).empty
    assert list(eis.get_eis(cell).columns) == eis.POINT_COLUMNS
    assert eis.get_eis_spectra(cell).empty
    assert eis.label_eis_steps(cell) == 0


def test_points_are_split_into_sweeps_with_signed_imaginary_part(eis_cell):
    points = eis.get_eis(eis_cell)

    assert eis.has_eis(eis_cell)
    assert list(points.columns) == eis.POINT_COLUMNS
    assert points.groupby("spectrum").size().to_dict() == {1: 20, 2: 20, 3: 20}
    assert points["frequency"].dtype == np.float64

    expected = circuit(points["frequency"].to_numpy())
    np.testing.assert_allclose(points["z_real"], expected.real, rtol=1e-6)
    np.testing.assert_allclose(points["z_imag"], expected.imag, rtol=1e-6)
    assert (points["z_imag"] < 0).all()  # capacitive


def test_spectra_say_where_each_sweep_sits(eis_cell):
    spectra = eis.get_eis_spectra(eis_cell)
    steps_hdr, raw_hdr = eis_cell.schema.steps, eis_cell.schema.raw
    one_sweep, two_sweeps = eis_cell.eis_steps

    assert list(spectra.index) == [1, 2, 3]
    assert spectra["cycle_num"].tolist() == [one_sweep[steps_hdr.cycle_num]] + 2 * [two_sweeps[steps_hdr.cycle_num]]
    assert spectra["step_num"].tolist() == [one_sweep[steps_hdr.step_num]] + 2 * [two_sweeps[steps_hdr.step_num]]
    assert (spectra["n_points"] == POINTS_PER_SWEEP).all()
    np.testing.assert_allclose(spectra["frequency_max"], 1e6)
    np.testing.assert_allclose(spectra["frequency_min"], 0.1)

    # the state of the cell is the last row before the sweep
    raw = eis_cell.data.raw
    before = raw.loc[raw[raw_hdr.datapoint_num] == one_sweep[steps_hdr.datapoint_num_first] - 1].iloc[0]
    assert spectra.loc[1, "potential_before"] == before[raw_hdr.potential]
    assert spectra.loc[1, "charge_before"] == before[raw_hdr.cumulative_charge_capacity]

    # numbers that need no model
    np.testing.assert_allclose(spectra["z_real_at_frequency_max"], circuit(np.array([1e6])).real[0], rtol=1e-6)
    np.testing.assert_allclose(spectra["z_real_at_frequency_min"], R0 + R1, rtol=1e-3)
    np.testing.assert_allclose(spectra["z_abs_at_1khz"], abs(circuit(np.array([1e3]))[0]), rtol=0.05)
    top = 1 / (2 * np.pi * R1 * C1)  # 159 Hz
    assert ((spectra["frequency_at_top"] > top / 3) & (spectra["frequency_at_top"] < top * 3)).all()


def _keep_only_impedance_points_in_first_eis_step(eis_cell) -> None:
    """Make the first step with a sweep short enough to be mostly impedance points."""
    steps_hdr, raw_hdr = eis_cell.schema.steps, eis_cell.schema.raw
    one_sweep = eis_cell.eis_steps[0]
    raw = eis_cell.data.raw
    in_first_step = raw[raw_hdr.datapoint_num].between(
        one_sweep[steps_hdr.datapoint_num_first], one_sweep[steps_hdr.datapoint_num_last]
    )
    eis_cell.data.raw = raw.loc[~(in_first_step & ~(raw[eis.FREQUENCY] > 0))].reset_index(drop=True)


def test_step_table_labels_only_steps_that_are_mostly_impedance_points(eis_cell):
    steps_hdr = eis_cell.schema.steps
    _keep_only_impedance_points_in_first_eis_step(eis_cell)

    eis_cell.make_step_table()

    steps = eis_cell.data.steps
    labelled = steps.loc[steps[steps_hdr.step_type] == eis.STEP_TYPE]
    assert len(labelled) >= 1
    for _, step in labelled.iterrows():
        rows = eis_cell.data.raw[eis_cell.schema.raw.datapoint_num].between(
            step[steps_hdr.datapoint_num_first], step[steps_hdr.datapoint_num_last]
        )
        is_point = eis_cell.data.raw.loc[rows, eis.FREQUENCY] > 0
        assert is_point.mean() > 0.5
    assert eis.STEP_TYPE in eis_cell.list_of_step_types


def test_impedance_steps_can_be_picked_by_their_type(eis_cell):
    _keep_only_impedance_points_in_first_eis_step(eis_cell)
    eis_cell.make_step_table()

    trace = eis_cell.get_first_rest(step_type=eis.STEP_TYPE)

    assert len(trace) > 0
    assert set(trace["step_type"]) == {eis.STEP_TYPE}


def test_arrays_are_float64_and_complex128(eis_cell):
    frequencies, z = to_eis_arrays(eis_cell, spectrum=2)

    assert frequencies.dtype == np.float64
    assert z.dtype == np.complex128
    assert len(frequencies) == POINTS_PER_SWEEP
    np.testing.assert_allclose(z, circuit(frequencies), rtol=1e-6)


def test_arrays_for_an_unknown_spectrum_raise(eis_cell):
    with pytest.raises(ValueError, match=r"no spectrum 9.*\[1, 2, 3\]"):
        to_eis_arrays(eis_cell, spectrum=9)


def test_csv_files_hold_frequency_real_and_imaginary_part(eis_cell, tmp_path):
    paths = to_eis_csv(eis_cell, tmp_path / "spectra")

    assert [path.name for path in paths] == [f"{eis_cell.cell_name}_eis_{n:03d}.csv" for n in (1, 2, 3)]
    written = np.loadtxt(paths[0], delimiter=",")
    frequencies, z = to_eis_arrays(eis_cell, spectrum=1)
    np.testing.assert_allclose(written[:, 0], frequencies)
    np.testing.assert_allclose(written[:, 1] + 1j * written[:, 2], z)


def test_csv_files_can_have_a_header_and_be_picked(eis_cell, tmp_path):
    (path,) = to_eis_csv(eis_cell, tmp_path, spectra=[3], header=True)

    assert list(pd.read_csv(path).columns) == ["frequency", "z_real", "z_imag"]
    with pytest.raises(ValueError, match="no spectrum"):
        to_eis_csv(eis_cell, tmp_path, spectra=[4])


def test_arbin_style_amplitude_is_not_taken_for_the_modulus(eis_cell, request):
    if "ac_impedance" not in request.node.name:
        pytest.skip("only where the modulus is in ac_impedance")
    expected = eis.get_eis(eis_cell)
    eis_cell.data.raw["amplitude"] = 0.01  # the excitation, on every row

    pd.testing.assert_frame_equal(eis.get_eis(eis_cell), expected)


def test_narrow_sweeps_run_again_in_one_step_are_split(eis_cell):
    raw = eis_cell.data.raw
    is_point = raw[eis.FREQUENCY] > 0
    # squeeze every sweep into half a decade: 1000 Hz down to 316 Hz
    raw.loc[is_point, eis.FREQUENCY] = np.tile(np.logspace(3, 2.5, POINTS_PER_SWEEP), 3)

    assert eis.get_eis(eis_cell).groupby("spectrum").size().to_dict() == {1: 20, 2: 20, 3: 20}


def test_a_sweep_back_up_in_the_same_step_is_one_more_sweep(eis_cell):
    raw = eis_cell.data.raw
    is_point = raw[eis.FREQUENCY] > 0
    down = np.logspace(6, -1, POINTS_PER_SWEEP)
    # the step with two sweeps now goes down and then back up
    raw.loc[is_point, eis.FREQUENCY] = np.concatenate([down, down, down[::-1]])

    assert eis.get_eis(eis_cell).groupby("spectrum").size().to_dict() == {1: 20, 2: 20, 3: 20}


def test_step_types_given_by_the_caller_are_kept(eis_cell):
    steps_hdr = eis_cell.schema.steps
    _keep_only_impedance_points_in_first_eis_step(eis_cell)
    eis_cell.make_step_table()
    steps = eis_cell.data.steps
    eis_step_numbers = set(steps.loc[steps[steps_hdr.step_type] == eis.STEP_TYPE, steps_hdr.step_num])
    assert eis_step_numbers

    # naming another step leaves the eis label alone
    other = next(n for n in steps[steps_hdr.step_num].unique() if n not in eis_step_numbers)
    eis_cell.make_step_table(override_step_types={other: "rest"})
    steps = eis_cell.data.steps
    assert set(steps.loc[steps[steps_hdr.step_type] == eis.STEP_TYPE, steps_hdr.step_num]) == eis_step_numbers

    # naming the eis step itself wins
    eis_cell.make_step_table(override_step_types={n: "rest" for n in eis_step_numbers})
    assert not (eis_cell.data.steps[steps_hdr.step_type] == eis.STEP_TYPE).any()


@pytest.mark.parametrize(
    "frequency, expected",
    [
        ([9, 7, 5, 3, 1], []),  # one sweep
        ([9, 7, 5, 9, 7, 5], [3]),  # run again
        ([9, 7, 5, 5, 9, 7, 5], [4]),  # the end measured twice, then run again
        ([9, 7, 5, 9, 9, 7, 5], [3]),  # run again, the start measured twice
        ([9, 7, 5, 5, 9, 9, 7, 5], [4]),  # both
        ([9, 7, 5, 7, 9], [3]),  # down and back up
        ([9, 7, 5, 5, 7, 9], [3]),  # down and back up, the turn measured twice
        ([9, 7, 5, 9, 7, 5, 9, 7, 5], [3, 6]),  # three times
        ([1, 3, 5, 1, 3, 5], [3]),  # rising sweeps
        ([9, 9, 9], []),  # one frequency only
        ([5], []),
    ],
)
def test_sweep_starts_in_a_step(frequency, expected):
    assert eis._sweep_starts_in_step(np.array(frequency, dtype=float)).tolist() == expected
