"""Per-step counters into cycle totals: the shared helper (#1290)."""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import polars as pl
import pytest
from cellpycore.config import default_schema
from cellpycore.units import CellpyUnits

from cellpy.readers.instruments.declarations import LoaderDeclarations, ResetGranularity
from cellpy.readers.instruments.harmonize import ResetGranularityWarning, normalize_reset_granularity
from cellpy.readers.instruments.step_counters import cumulate_per_step

SCHEMA = default_schema().raw

# The minimal case from #1290: charge 860, rest, pulse 14.3, rest. True total 874.3.
STEPS = [1, 1, 1, 2, 2, 3, 3, 3, 4, 4]
CYCLES = [1] * len(STEPS)
PER_STEP = [0.0, 400.0, 860.0, 0.0, 0.0, 0.0, 7.0, 14.3, 0.0, 0.0]
HELD = [0.0, 400.0, 860.0, 860.0, 860.0, 0.0, 7.0, 14.3, 14.3, 14.3]
EXPECTED = [0.0, 400.0, 860.0, 860.0, 860.0, 860.0, 867.0, 874.3, 874.3, 874.3]


@pytest.mark.essential
@pytest.mark.parametrize("values", [PER_STEP, HELD], ids=["zero_in_rests", "held_in_rests"])
def test_minimal_case_gives_the_true_total(values):
    out = cumulate_per_step(values, CYCLES, STEPS)
    np.testing.assert_allclose(out, EXPECTED)
    assert out[-1] == pytest.approx(874.3)


def test_a_dip_inside_a_step_is_not_counted_twice():
    values = [0.0, 5.0, 4.9, 10.0, 0.0, 0.0, 3.0]
    steps = [1, 1, 1, 1, 2, 3, 3]
    out = cumulate_per_step(values, [1] * 7, steps)
    np.testing.assert_allclose(out, [0.0, 5.0, 4.9, 10.0, 10.0, 10.0, 13.0])


def test_a_step_that_does_not_start_at_zero_keeps_its_full_value():
    values = [0.2, 5.0, 0.0, 0.1, 2.0]
    steps = [1, 1, 2, 3, 3]
    out = cumulate_per_step(values, [1] * 5, steps)
    np.testing.assert_allclose(out, [0.2, 5.0, 5.0, 5.1, 7.0])


def test_single_step_cycles_are_unchanged_bit_for_bit():
    rng = np.random.default_rng(1)
    values = np.r_[0.0, np.cumsum(rng.random(9)), 0.0, np.cumsum(rng.random(9))]
    cycles = [1] * 10 + [2] * 10
    steps = [1] * 10 + [2] * 10
    out = cumulate_per_step(values, cycles, steps)
    assert np.array_equal(out, values)


def test_cycles_and_tests_restart_the_total():
    values = [0.0, 2.0, 0.0, 3.0, 0.0, 4.0, 0.0, 1.0]
    cycles = [1, 1, 1, 1, 1, 1, 1, 1]
    steps = [1, 1, 2, 2, 1, 1, 2, 2]
    tests = [0, 0, 0, 0, 1, 1, 1, 1]
    out = cumulate_per_step(values, cycles, steps, tests)
    np.testing.assert_allclose(out, [0.0, 2.0, 2.0, 5.0, 0.0, 4.0, 4.0, 5.0])


def test_a_value_held_into_the_next_cycle_adds_nothing():
    # Charge ends cycle 1 at 5; cycle 2 opens with a discharge step that
    # holds the charge counter at 5, then charges from 0 to 6.
    values = [0.0, 5.0, 5.0, 5.0, 0.0, 6.0]
    cycles = [1, 1, 2, 2, 2, 2]
    steps = [1, 1, 2, 2, 3, 3]
    out = cumulate_per_step(values, cycles, steps)
    np.testing.assert_allclose(out, [0.0, 5.0, 0.0, 0.0, 0.0, 6.0])


def test_nan_stays_nan_and_does_not_break_the_total():
    values = [0.0, np.nan, 2.0, 0.0, 1.0]
    steps = [1, 1, 1, 2, 2]
    out = cumulate_per_step(values, [1] * 5, steps)
    assert np.isnan(out[1])
    np.testing.assert_allclose(out[[0, 2, 3, 4]], [0.0, 2.0, 2.0, 3.0])


def _frame(values):
    return pl.DataFrame(
        {
            SCHEMA.cycle_num: CYCLES,
            SCHEMA.step_num: STEPS,
            SCHEMA.cumulative_charge_capacity: values,
            SCHEMA.cumulative_charge_energy: [v * 3.3 for v in values],
        }
    )


def _declarations(granularity):
    return LoaderDeclarations(
        column_map={
            "cyc": SCHEMA.cycle_num,
            "stp": SCHEMA.step_num,
            "cap": SCHEMA.cumulative_charge_capacity,
            "en": SCHEMA.cumulative_charge_energy,
        },
        raw_units=CellpyUnits(),
        reset_granularity={
            SCHEMA.cumulative_charge_capacity: granularity,
            SCHEMA.cumulative_charge_energy: granularity,
        },
    )


@pytest.mark.essential
@pytest.mark.parametrize("values", [PER_STEP, HELD], ids=["zero_in_rests", "held_in_rests"])
def test_harmonize_per_step_uses_the_helper_for_capacity_and_energy(values):
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        out = normalize_reset_granularity(_frame(values), _declarations(ResetGranularity.PER_STEP))
    assert out[SCHEMA.cumulative_charge_capacity][-1] == pytest.approx(874.3)
    assert out[SCHEMA.cumulative_charge_energy][-1] == pytest.approx(874.3 * 3.3)


@pytest.mark.essential
def test_per_cycle_declaration_on_a_per_step_counter_warns():
    frame = _frame(PER_STEP)
    with pytest.warns(ResetGranularityWarning, match="restart inside 1 of 1 cycles: cycle 1 "):
        out = normalize_reset_granularity(frame, _declarations(ResetGranularity.PER_CYCLE))
    # The values are left as they are; the declaration needs fixing.
    assert out[SCHEMA.cumulative_charge_capacity].to_list() == PER_STEP


def test_a_true_per_cycle_counter_does_not_warn():
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        normalize_reset_granularity(_frame(EXPECTED), _declarations(ResetGranularity.PER_CYCLE))


def test_post_processor_uses_the_helper_for_capacity_and_energy():
    from types import SimpleNamespace

    from cellpy.parameters.internal_settings import get_headers_normal
    from cellpy.readers.instruments._post_processors import cumulate_capacity_within_cycle

    hdr = get_headers_normal()
    raw = pd.DataFrame(
        {
            hdr.cycle_index_txt: CYCLES,
            hdr.step_index_txt: STEPS,
            hdr.charge_capacity_txt: HELD,
            hdr.discharge_capacity_txt: [0.0] * len(STEPS),
            hdr.charge_energy_txt: PER_STEP,
        }
    )
    data = cumulate_capacity_within_cycle(SimpleNamespace(raw=raw), None)
    np.testing.assert_allclose(data.raw[hdr.charge_capacity_txt], EXPECTED)
    np.testing.assert_allclose(data.raw[hdr.charge_energy_txt], EXPECTED)
    np.testing.assert_allclose(data.raw[hdr.discharge_capacity_txt], 0.0)


@pytest.mark.essential
def test_neware_txt_gives_the_same_totals_on_both_load_paths(parameters, monkeypatch):
    """Harmonized single-file read and the legacy loader()+to_native path agree."""
    import cellpy
    import cellpy.config as config

    columns = ["charge_capacity", "discharge_capacity"]
    harmonized = cellpy.get(parameters.nw_file_path, instrument="neware_txt", model="one")
    monkeypatch.setattr(config.reader, "use_harmonized_raw", False)
    legacy = cellpy.get(parameters.nw_file_path, instrument="neware_txt", model="one")
    pd.testing.assert_frame_equal(
        harmonized.data.summary[columns].reset_index(drop=True),
        legacy.data.summary[columns].reset_index(drop=True),
    )


@pytest.mark.essential
def test_cellpy_get_shows_the_reset_warning(parameters, monkeypatch):
    """A per-step counter declared per cycle is reported, not silenced.

    neware_nda is fixed (#1293), so undo its fix here to get such a counter.
    """
    import cellpy
    from cellpy.readers.instruments import neware_nda

    original = neware_nda.split_to_charge_discharge

    def without_cumulate(*args, **kwargs):
        kwargs["cumulate"] = False
        return original(*args, **kwargs)

    monkeypatch.setattr(neware_nda, "split_to_charge_discharge", without_cumulate)
    with pytest.warns(ResetGranularityWarning, match="restart inside .* at data point"):
        cellpy.get(parameters.nw_nda_file_path, instrument="neware_nda")
