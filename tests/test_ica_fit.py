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
