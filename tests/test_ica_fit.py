"""Tests for automatic peak fitting of incremental capacity (`cellpy.ica_fit`).

The synthetic curves are built from the peak model itself with known
parameters, so the tests can ask whether the fitter gives those parameters
back. The cell test pins what the fitter finds on the silicon half-cell in
the test data.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.integrate import cumulative_trapezoid

pytest.importorskip("lmfit")

from cellpy import ica, ica_fit  # noqa: E402

# center (V), area (capacity), fwhm (V), eta
TWO_PEAKS = [(0.28, 500.0, 0.10, 0.2), (0.46, 1000.0, 0.12, 0.2)]
THREE_OVERLAPPING_PEAKS = [
    (0.28, 1200.0, 0.12, 0.2),
    (0.45, 1500.0, 0.08, 0.2),
    (0.52, 500.0, 0.06, 0.2),
]
BACKGROUND = 100.0
V_MIN, V_MAX = 0.1, 1.0


def synthetic_half_cycle(peaks, noise=0.0002, n_points=300, seed=1, discharge=False):
    """A constant-current half-cycle: even steps in capacity, noise on the voltage."""
    fine_voltage = np.linspace(V_MIN, V_MAX, 20001)
    fine_capacity = BACKGROUND * (fine_voltage - V_MIN) + sum(
        area * ica_fit.pseudo_voigt_integral(fine_voltage, center, fwhm, eta) for center, area, fwhm, eta in peaks
    )
    fine_capacity -= fine_capacity[0]
    capacity = np.linspace(0.0, fine_capacity[-1], n_points)
    voltage = np.interp(capacity, fine_capacity, fine_voltage)
    voltage += np.random.default_rng(seed).normal(0.0, noise, n_points)
    if discharge:
        # the same curve run from high to low voltage
        return voltage[::-1], capacity
    return voltage, capacity


def start_near(peaks):
    return [(center + 0.008, area * 0.8, fwhm * 1.2) for center, area, fwhm, _ in peaks]


# --- options -----------------------------------------------------------------


def test_options_are_frozen_and_replace_validates():
    options = ica_fit.IcaFitOptions()
    with pytest.raises(AttributeError):
        options.domain = "dqdv"
    assert options.replace(domain="dqdv").domain == "dqdv"
    with pytest.raises(TypeError, match="unknown IcaFitOptions"):
        options.replace(no_such_field=1)


@pytest.mark.parametrize(
    "bad",
    [
        {"domain": "voltage"},
        {"n_peaks": 0},
        {"max_peaks": 0},
        {"fwhm_min": 0.6},
        {"max_relative_area_error": 0},
        {"ica": ica.IcaOptions()},  # normalizes to area by default
    ],
)
def test_options_reject_bad_values(bad):
    with pytest.raises(ValueError):
        ica_fit.IcaFitOptions(**bad)


# --- the peak model ----------------------------------------------------------


@pytest.mark.parametrize("eta", [0.0, 0.5, 1.0])
def test_peak_integral_is_the_integral_of_the_peak(eta):
    voltage = np.linspace(-5.0, 5.0, 200001)
    peak = ica_fit.pseudo_voigt(voltage, 0.3, 0.1, eta)
    integral = ica_fit.pseudo_voigt_integral(voltage, 0.3, 0.1, eta)
    numerical = cumulative_trapezoid(peak, voltage, initial=0.0)
    np.testing.assert_allclose(integral, numerical + integral[0], atol=1e-6)
    # full width at half maximum is what the name says
    above_half = voltage[peak >= peak.max() / 2]
    assert above_half[-1] - above_half[0] == pytest.approx(0.1, abs=1e-3)


# --- recovery of known peaks -------------------------------------------------


@pytest.mark.parametrize("domain", ["capacity", "dqdv"])
def test_finds_two_separated_peaks(domain):
    voltage, capacity = synthetic_half_cycle(TWO_PEAKS)
    fit = ica_fit.fit_half_cycle(voltage, capacity, ica_fit.IcaFitOptions(domain=domain))

    assert fit.n_peaks == 2
    assert fit.identifiable
    for found, (center, area, fwhm, _) in zip(fit.peaks, TWO_PEAKS, strict=True):
        assert found["center"] == pytest.approx(center, abs=0.003)
        assert found["area"] == pytest.approx(area, rel=0.08)
        assert found["fwhm"] == pytest.approx(fwhm, rel=0.08)


def test_capacity_domain_recovers_three_overlapping_peaks_from_a_near_start():
    voltage, capacity = synthetic_half_cycle(THREE_OVERLAPPING_PEAKS)
    fit = ica_fit.fit_half_cycle(voltage, capacity, start=start_near(THREE_OVERLAPPING_PEAKS))

    assert fit.n_peaks == 3
    for found, (center, area, fwhm, _) in zip(fit.peaks, THREE_OVERLAPPING_PEAKS, strict=True):
        assert found["center"] == pytest.approx(center, abs=0.002)
        assert found["area"] == pytest.approx(area, rel=0.08)
        assert found["fwhm"] == pytest.approx(fwhm, rel=0.08)
    assert fit.background == pytest.approx(BACKGROUND, rel=0.25)


def test_capacity_domain_standard_errors_match_the_scatter():
    """The reported standard error of a centre is about the spread over repeats."""
    centers, errors = [], []
    for seed in range(40):
        voltage, capacity = synthetic_half_cycle(TWO_PEAKS, noise=0.001, seed=seed)
        fit = ica_fit.fit_half_cycle(voltage, capacity, start=start_near(TWO_PEAKS))
        centers.append(fit.peaks[0]["center"])
        errors.append(fit.peaks[0]["center_se"])
    ratio = np.median(errors) / np.std(centers)
    assert 0.5 < ratio < 2.0


def test_discharge_curve_gives_the_same_peaks_as_its_mirror():
    charge = ica_fit.fit_half_cycle(*synthetic_half_cycle(TWO_PEAKS))
    discharge = ica_fit.fit_half_cycle(*synthetic_half_cycle(TWO_PEAKS, discharge=True))

    assert discharge.n_peaks == charge.n_peaks == 2
    # peaks are sorted by rising voltage in both; running the curve the other
    # way moves no peak and changes no area
    for found, expected in zip(discharge.peaks, charge.peaks, strict=True):
        assert found["center"] == pytest.approx(expected["center"], abs=0.003)
        assert found["area"] == pytest.approx(expected["area"], rel=0.05)
    assert discharge.voltage_window == pytest.approx(charge.voltage_window, abs=0.002)


# --- how many peaks ----------------------------------------------------------


def test_fixed_number_of_peaks_is_respected():
    voltage, capacity = synthetic_half_cycle(TWO_PEAKS)
    for n_peaks in (1, 3):
        fit = ica_fit.fit_half_cycle(voltage, capacity, ica_fit.IcaFitOptions(n_peaks=n_peaks))
        assert fit.n_peaks == n_peaks


def test_extra_peaks_are_flagged_as_not_identifiable():
    """Forcing more peaks than the data hold lowers the residual but fails the gate."""
    voltage, capacity = synthetic_half_cycle(TWO_PEAKS, noise=0.001)
    found = ica_fit.fit_half_cycle(voltage, capacity)
    forced = ica_fit.fit_half_cycle(voltage, capacity, ica_fit.IcaFitOptions(n_peaks=4))

    assert found.n_peaks == 2 and found.identifiable
    assert forced.rms_residual <= found.rms_residual
    assert not forced.identifiable


def test_too_few_points_raises():
    voltage, capacity = synthetic_half_cycle(TWO_PEAKS, n_points=20)
    with pytest.raises(ValueError, match="usable points"):
        ica_fit.fit_half_cycle(voltage, capacity)


# --- fit_peaks: sources and frames -------------------------------------------


def test_fit_peaks_on_arrays_returns_the_specced_frames():
    fit = ica.fit_peaks(synthetic_half_cycle(TWO_PEAKS))

    assert list(fit.peaks.columns) == list(ica_fit.PEAK_COLS)
    assert list(fit.report.columns) == list(ica_fit.REPORT_COLS)
    assert list(fit.curves.columns) == list(ica_fit.CURVE_COLS)
    assert fit.peaks["peak"].tolist() == [1, 2]
    assert set(fit.curves["component"]) == {"model", "background", "peak_1", "peak_2"}
    assert fit.report.loc[0, "n_peaks"] == 2
    assert (0, "charge") in fit.fits

    # the components add up to the model
    wide = fit.curves.pivot(index="voltage", columns="component", values="dqdv")
    parts = wide[["background", "peak_1", "peak_2"]].sum(axis=1)
    np.testing.assert_allclose(wide["model"], parts)


def test_fit_peaks_overrides_and_bad_direction():
    fit = ica.fit_peaks(synthetic_half_cycle(TWO_PEAKS), n_peaks=1)
    assert fit.options.n_peaks == 1
    assert len(fit.peaks) == 1
    with pytest.raises(ValueError, match="direction"):
        ica.fit_peaks(synthetic_half_cycle(TWO_PEAKS), direction="up")


def curve_frame(cycles):
    """A frame like `get_cap(categorical_column=True, label_cycle_number=True)`.

    Direction code 1 is a charge for the default cycle mode.
    """
    frames = []
    for cycle, shift in cycles.items():
        peaks = [(center + shift, area, fwhm, eta) for center, area, fwhm, eta in TWO_PEAKS]
        voltage, capacity = synthetic_half_cycle(peaks, seed=cycle)
        frames.append(pd.DataFrame({"cycle_num": cycle, "potential": voltage, "capacity": capacity, "direction": 1}))
    return pd.concat(frames, ignore_index=True)


def test_tracking_follows_a_drifting_peak_over_cycles():
    shifts = {1: 0.0, 2: 0.004, 3: 0.008, 4: 0.012}
    fit = ica.fit_peaks(curve_frame(shifts))

    assert fit.report["n_peaks"].tolist() == [2, 2, 2, 2]
    assert fit.report["direction"].unique().tolist() == ["charge"]
    first_peak = fit.peaks[fit.peaks["peak"] == 1].set_index("cycle")["center"]
    for cycle, shift in shifts.items():
        assert first_peak[cycle] == pytest.approx(0.28 + shift, abs=0.003)


def test_short_half_cycle_is_reported_not_fitted():
    frame = curve_frame({1: 0.0, 2: 0.0})
    frame = pd.concat([frame[frame["cycle_num"] == 1], frame[frame["cycle_num"] == 2].head(10)])
    fit = ica.fit_peaks(frame)

    report = fit.report.set_index("cycle")
    assert report.loc[1, "n_peaks"] == 2
    assert report.loc[2, "n_peaks"] == 0
    assert "usable points" in report.loc[2, "message"]
    assert set(fit.peaks["cycle"]) == {1}


# --- a real cell -------------------------------------------------------------


def test_silicon_half_cell_has_two_delithiation_peaks_in_every_cycle(cell):
    """The test cell is a silicon half-cell: delithiation shows two broad peaks."""
    cycles = list(range(2, 12))
    fit = ica.fit_peaks(cell, cycles=cycles, direction="charge")

    assert fit.report["cycle"].tolist() == cycles
    assert (fit.report["n_peaks"] == 2).all()
    assert fit.report["identifiable"].all()

    centers = fit.peaks.pivot(index="cycle", columns="peak", values="center")
    assert centers[1].between(0.25, 0.31).all()
    assert centers[2].between(0.44, 0.48).all()
    # the peaks inside the window do not hold more than the measured capacity
    capacity = cell.get_cap(cycle=cycles[0], method="forth-and-forth", categorical_column=True)
    capacity = capacity.loc[capacity["direction"] == 1, "capacity"].max()
    in_window = fit.peaks.loc[fit.peaks["cycle"] == cycles[0], "area_in_window"].sum()
    assert 0.5 * capacity < in_window <= capacity


# --- the silicon delithiation model -------------------------------------------

# Phase I has no Lorentzian part (weight 1), as on real silicon data.
SILICON_PHASES = [
    {"capacity": 750.0, "center": 0.23, "scale": 0.12, "skew": 5.0, "hwhm": 0.02, "weight": 1.0},
    {"capacity": 800.0, "center": 0.47, "scale": 0.21, "skew": 6.0, "hwhm": 0.04, "weight": 0.5},
]


def _silicon_curve(v_max=1.0, noise=0.5, seed=0, n=600):
    """A delithiation curve from the model, starting at zero capacity like a measured one."""
    voltage = np.linspace(0.05, v_max, n)
    capacity = ica_fit.silicon_delithiation_capacity(voltage, SILICON_PHASES)
    capacity = capacity - capacity[0] + np.random.default_rng(seed).normal(0, noise, n)
    return voltage, capacity


def test_silicon_model_is_a_sum_of_steps_from_zero_to_the_phase_capacity():
    voltage = np.array([-50.0, 50.0])
    assert ica_fit.silicon_delithiation_capacity(voltage, SILICON_PHASES) == pytest.approx([0, 1550], abs=1)


def test_silicon_model_without_skew_or_lorentzian_is_a_gaussian_step():
    voltage = np.linspace(0, 1, 50)
    phase = {"capacity": 1.0, "center": 0.4, "scale": 0.1, "skew": 0.0, "hwhm": 0.02, "weight": 1.0}
    sigma_as_fwhm = 0.1 * 2 * np.sqrt(2 * np.log(2))
    expected = ica_fit.pseudo_voigt_integral(voltage, 0.4, sigma_as_fwhm, 0)
    assert ica_fit.silicon_delithiation_capacity(voltage, [phase]) == pytest.approx(expected, abs=1e-9)


def test_silicon_fit_dqdv_is_the_derivative_of_its_capacity():
    fit = ica_fit.fit_silicon_half_cycle(*_silicon_curve())
    voltage = np.linspace(0.05, 1.0, 2000)
    parts = fit.model(voltage)
    assert parts["model"] == pytest.approx(np.gradient(fit.capacity(voltage), voltage), rel=0.01, abs=5)
    assert parts["model"] == pytest.approx(parts["phase_I"] + parts["phase_II"])
    assert parts["phase_II"] == pytest.approx(parts["phase_II_skew_gaussian"] + parts["phase_II_lorentzian"])


def test_silicon_fit_gives_the_phase_capacities_back():
    """A measured capacity is zero at the first voltage; `zero_at_start` takes that into account."""
    fit = ica_fit.fit_silicon_half_cycle(*_silicon_curve(), zero_at_start=True)

    for found, true in zip(fit.phases, SILICON_PHASES, strict=True):
        assert found["capacity"] == pytest.approx(true["capacity"], rel=0.02)
        assert found["center"] == pytest.approx(true["center"], abs=0.01)
    assert fit.rms_residual == pytest.approx(0.5, rel=0.2)  # the noise that was added
    assert fit.capacity_model == pytest.approx(1550, rel=0.01)


def test_silicon_function_as_printed_is_biased_on_a_curve_that_starts_at_zero():
    """Without `zero_at_start` the tail below the first voltage is pushed into the phases."""
    fit = ica_fit.fit_silicon_half_cycle(*_silicon_curve())

    assert fit.rms_residual > 1.5  # three times the noise
    assert abs(fit.phases[0]["capacity"] - 750) > 50


def test_silicon_phase_without_a_lorentzian_part_has_no_error_for_its_width():
    fit = ica_fit.fit_silicon_half_cycle(*_silicon_curve())

    assert fit.at_bound == ["I_weight"]
    assert fit.phases[0]["weight"] == 1.0
    assert np.isnan(fit.phases[0]["hwhm_se"])
    assert np.isfinite(fit.phases[0]["capacity_se"])
    assert np.isfinite(fit.phases[1]["hwhm_se"])


def test_silicon_reservoir_grows_when_the_step_stops_early():
    full = ica_fit.fit_silicon_half_cycle(*_silicon_curve(v_max=1.0), zero_at_start=True)
    cut = ica_fit.fit_silicon_half_cycle(*_silicon_curve(v_max=0.7), zero_at_start=True)

    assert cut.capacity_measured < full.capacity_measured
    assert cut.reservoir > full.reservoir > 0
    assert cut.reservoir == pytest.approx(cut.capacity_model - cut.capacity_measured)
    assert 0 < cut.capacity_above_window < cut.reservoir
    # the modelled capacity is still that of the two phases
    assert cut.capacity_model == pytest.approx(1550, rel=0.02)


def test_silicon_fit_refuses_a_lithiation_curve_and_a_short_curve():
    voltage, capacity = _silicon_curve()
    with pytest.raises(ValueError, match="delithiation"):
        ica_fit.fit_silicon_half_cycle(voltage[::-1], capacity)
    with pytest.raises(ValueError, match="usable points"):
        ica_fit.fit_silicon_half_cycle(voltage[:10], capacity[:10])


def test_silicon_delithiation_of_the_test_cell(cell):
    """Pins the result on the silicon half-cell in the test data."""
    fit = ica.fit_silicon_delithiation(cell, cycles=[6, 7])

    assert list(fit.phases.columns) == list(ica_fit.SILICON_PHASE_COLS)
    assert list(fit.report.columns) == list(ica_fit.SILICON_REPORT_COLS)
    assert list(fit.curves.columns) == list(ica_fit.CURVE_COLS)
    report = fit.report.set_index("cycle")
    assert sorted(fit.fits) == [6, 7]

    fitted = report.loc[[6, 7]]
    assert (fitted["max_residual_fraction"] < 0.015).all()
    assert fitted["reservoir_fraction"].between(0.003, 0.012).all()
    phases = fit.phases.set_index(["cycle", "phase"])
    assert phases.xs("I", level="phase")["share"].between(0.45, 0.52).all()
    assert phases.xs("I", level="phase")["center"].between(0.21, 0.25).all()
    assert phases.xs("II", level="phase")["center"].between(0.45, 0.49).all()
    assert ((phases["capacity_se"] / phases["capacity"]) < 0.05).all()
