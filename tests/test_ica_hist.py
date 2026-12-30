"""Tests for the histogram dQ/dV method (``increment_method="hist"``).

The method shares out the measured charge between voltage bins, so the exact
answers are known without running any other part of the ICA code.
"""

from __future__ import annotations

import numpy as np
import pytest

from cellpy import ica

HIST = ica.IcaOptions(
    increment_method="hist",
    voltage_resolution=0.1,
    post_smoothing=False,
    normalize=False,
)


def binned_charge(result):
    """Charge per bin; the bins are equally wide."""
    return result.y * (result.x[1] - result.x[0])


def test_each_bin_gets_the_charge_measured_in_it():
    voltage = [0.0, 0.1, 0.2, 0.3]
    capacity = [0.0, 5.0, 6.0, 9.0]
    result = ica.transform_half_cycle(voltage, capacity, HIST)
    assert result.x == pytest.approx([0.05, 0.15, 0.25])
    assert result.y == pytest.approx([50.0, 10.0, 30.0])


def test_charge_between_two_points_is_shared_by_voltage_overlap():
    """One interval from 0.05 to 0.25 V covers half, all and half of a bin."""
    voltage = [0.0, 0.05, 0.25, 0.3]
    capacity = [0.0, 0.0, 4.0, 4.0]
    result = ica.transform_half_cycle(voltage, capacity, HIST)
    assert binned_charge(result) == pytest.approx([1.0, 2.0, 1.0])


def test_no_empty_bins_when_points_are_sparser_than_the_bins():
    result = ica.transform_half_cycle([0.0, 1.0], [0.0, 10.0], HIST)
    assert result.y == pytest.approx([10.0] * 10)


def test_voltage_reversals_add_up_in_their_bin():
    """Up 0.3, back 0.2, up 0.2: the middle voltages are passed three times."""
    voltage = [0.0, 0.3, 0.1, 0.3]
    capacity = [0.0, 3.0, 5.0, 7.0]
    result = ica.transform_half_cycle(voltage, capacity, HIST)
    assert binned_charge(result) == pytest.approx([1.0, 3.0, 3.0])


@pytest.mark.parametrize("hold_voltage", [0.0, 0.15, 0.3])
def test_charge_at_constant_voltage_is_kept(hold_voltage):
    """Also at the two ends of the voltage window."""
    voltage = np.sort([0.0, 0.1, 0.2, 0.3, hold_voltage, hold_voltage])
    capacity = np.arange(len(voltage), dtype=float)
    result = ica.transform_half_cycle(voltage, capacity, HIST)
    assert binned_charge(result).sum() == pytest.approx(capacity[-1])


def test_noise_does_not_change_the_total_or_the_sign():
    rng = np.random.default_rng(1)
    capacity = np.linspace(0.0, 100.0, 5000)
    voltage = 3.0 + 0.01 * capacity + rng.normal(0.0, 0.002, capacity.size)
    options = HIST.replace(voltage_resolution=0.02)
    result = ica.transform_half_cycle(voltage, capacity, options)
    assert binned_charge(result).sum() == pytest.approx(100.0)
    assert (result.y >= 0).all()
    assert result.y[2:-2] == pytest.approx(100.0, rel=0.15)


def test_sign_and_partner_follow_the_diff_method_on_a_discharge():
    capacity = np.linspace(0.0, 10.0, 501)
    voltage = 4.0 - 0.1 * capacity
    hist = ica.transform_half_cycle(voltage, capacity, HIST)
    diff = ica.transform_half_cycle(voltage, capacity, HIST.replace(increment_method="diff"))
    assert hist.y == pytest.approx(-10.0)
    assert diff.y == pytest.approx(-10.0)
    # capacity is counted from the start of the discharge, at the high voltage
    assert hist.partner == pytest.approx((4.0 - hist.x) * 10.0)


def test_area_normalization_uses_the_whole_binned_charge():
    voltage = [0.0, 0.1, 0.2, 0.3]
    capacity = [0.0, 5.0, 6.0, 9.0]
    options = HIST.replace(normalize="area", normalizing_factor=1.0)
    result = ica.transform_half_cycle(voltage, capacity, options)
    assert binned_charge(result) == pytest.approx([5 / 9, 1 / 9, 3 / 9])


def test_smoothing_keeps_the_area():
    voltage = np.linspace(0.0, 1.0, 101)
    capacity = np.sqrt(voltage)
    options = HIST.replace(voltage_resolution=0.01, post_smoothing=True, voltage_fwhm=0.05)
    result = ica.transform_half_cycle(voltage, capacity, options)
    assert result.post_smoothing_applied
    assert binned_charge(result).sum() == pytest.approx(1.0)


def test_default_bin_width_is_five_millivolt():
    options = ica.IcaOptions(increment_method="hist", post_smoothing=False)
    result = ica.transform_half_cycle(np.linspace(0, 1, 50), np.linspace(0, 1, 50), options)
    assert np.diff(result.x) == pytest.approx(0.005)


def test_a_voltage_that_never_changes_is_reported():
    with pytest.raises(ValueError, match="voltage does not change"):
        ica.transform_half_cycle([3.7, 3.7, 3.7], [0.0, 1.0, 2.0], HIST)


@pytest.mark.parametrize(
    "override",
    [
        {"pre_smoothing": True},
        {"diff_smoothing": True},
        {"capacity_resolution": 1.0},
        {"max_points": 100},
        {"interpolation_method": "cubic"},
    ],
)
def test_options_that_need_interpolation_are_rejected(override):
    with pytest.raises(ValueError, match=next(iter(override))):
        ica.IcaOptions(increment_method="hist", **override)


def test_dvdq_rejects_hist():
    with pytest.raises(ValueError, match="hist"):
        ica.transform_half_cycle([0.0, 1.0], [0.0, 1.0], HIST, derivative="dvdq")


def test_dvdq_verb_raises_instead_of_reporting_failed_half_cycles(dataset):
    with pytest.raises(ValueError, match="hist"):
        ica.dvdq(dataset, cycles=1, increment_method="hist")


def test_dqdv_on_a_cell_keeps_the_measured_capacity(dataset):
    frame = ica.dqdv(
        dataset, cycles=3, increment_method="hist", post_smoothing=False, normalize=False
    )
    assert set(frame["direction"]) == {"charge", "discharge"}
    measured = {
        "charge": dataset.get_ccap(3, as_frame=False)[0],
        "discharge": dataset.get_dcap(3, as_frame=False)[0],
    }
    for direction, part in frame.groupby("direction"):
        width = part["voltage"].diff().iloc[1]
        expected = np.ptp(measured[direction])
        assert abs(part["dqdv"].sum() * width) == pytest.approx(expected, rel=1e-6)


def test_ica_plot_accepts_hist(dataset):
    pytest.importorskip("matplotlib")
    from cellpy.plotting import ica_plot

    _, data = ica_plot(
        dataset, cycles=[2], increment_method="hist", backend="matplotlib", return_data=True
    )
    assert data.attrs["options"].increment_method == "hist"
