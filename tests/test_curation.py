"""Clean raw data without losing the original (#1436): ``c.clean``, ``history``, ``revert_to_original``."""

from __future__ import annotations

import shutil

import numpy as np
import pandas as pd
import pandas.testing as pdt
import pytest

import cellpy
from cellpy.readers import streaming
from cellpy.utils import cleaning
from cellpy.utils.energy import SUMMARY_ENERGY_COLUMNS
from tests.incremental_support import NEWARE_KWARGS, NEWARE_UIO, truncate_text_file
from tests.test_update_keeps_extras import PEC_FILES, PEC_KWARGS

pytestmark = pytest.mark.essential

GET_KWARGS = dict(testing=True, mass=1.0, nominal_capacity=2.0, **NEWARE_KWARGS)
FRAMES = ("raw", "steps", "summary")

RECIPES = {
    "spikes": lambda c: c.clean.remove_spikes(threshold=0.0001),
    "interpolate": lambda c: c.clean.interpolate(every=100),
    "downsample": lambda c: c.clean.downsample(every=300),
    "all": lambda c: c.clean.remove_spikes(threshold=0.0001).clean.interpolate(every=20).clean.downsample(every=200),
}


@pytest.fixture(scope="module")
def loaded():
    return cellpy.get(NEWARE_UIO, **GET_KWARGS)


@pytest.fixture
def cell(loaded):
    """A cell of its own for each test."""
    return loaded.revert_to_original()


def assert_same_frames(left, right):
    for name in FRAMES:
        pdt.assert_frame_equal(getattr(left.data, name), getattr(right.data, name), obj=name, rtol=1e-9, atol=1e-12)


def snapshot(c):
    return {name: getattr(c.data, name).copy(deep=True) for name in FRAMES}


# --- the steps, on small frames -------------------------------------------------


class Names:
    """Raw column names, as in ``c.schema.raw``."""

    test_id, cycle_num, step_num = "test_id", "cycle_num", "step_num"
    datapoint_num, test_time, potential = "datapoint_num", "test_time", "potential"
    epoch_time_utc = "epoch_time_utc"


def frame(potential, step=1, time=None, **columns):
    n = len(potential)
    return pd.DataFrame(
        {
            "test_id": 0,
            "cycle_num": 1,
            "step_num": step,
            "datapoint_num": np.arange(1, n + 1),
            "test_time": np.arange(n, dtype=float) if time is None else time,
            "potential": np.asarray(potential, dtype=float),
            **columns,
        }
    )


def spikes_removed(raw, threshold=0.05, window=5):
    out = cleaning.remove_spikes(raw, Names, threshold=threshold, column="potential", window=window)
    return sorted(set(raw.datapoint_num) - set(out.datapoint_num))


def test_a_spike_is_dropped():
    assert spikes_removed(frame([3.0, 3.01, 3.02, 3.5, 3.04, 3.05, 3.06])) == [4]


def test_a_spike_of_two_rows_needs_a_window_of_five():
    raw = frame([3.0, 3.0, 3.0, 3.5, 3.5, 3.0, 3.0, 3.0])
    assert spikes_removed(raw, window=5) == [4, 5]
    assert spikes_removed(raw, window=3) == []


def test_a_steep_but_steady_curve_has_no_spikes():
    assert spikes_removed(frame(4.2 - np.linspace(0, 1, 30) ** 4 * 3), threshold=1e-6) == []


def test_the_jump_at_a_step_change_is_not_a_spike():
    raw = frame([3.0] * 6 + [4.0] * 6, step=[1] * 6 + [2] * 6)
    assert spikes_removed(raw) == []


def test_missing_values_are_not_spikes():
    assert spikes_removed(frame([3.0, 3.0, np.nan, 3.0, 3.0, 3.0, 3.0])) == []


def test_downsample_keeps_one_row_per_interval_and_the_step_ends():
    raw = frame(np.arange(14), step=[1] * 8 + [2] * 6)
    out = cleaning.downsample(raw, Names, every=3)
    assert out.test_time.tolist() == [0, 3, 6, 7, 8, 11, 13]


def test_downsample_is_not_fooled_by_rounding():
    raw = frame(np.arange(10), time=np.arange(10) * 0.1)
    out = cleaning.downsample(raw, Names, every=0.3)
    assert out.datapoint_num.tolist() == [1, 4, 7, 10]


def test_interpolate_gives_an_even_grid():
    raw = frame([0.0, 1.0, 5.0], time=[0.0, 1.0, 5.0], count=[10, 11, 12], text=["a", "b", "c"])
    raw["date_time"] = pd.Timestamp("2026-01-01") + pd.to_timedelta(raw.test_time, unit="s")
    raw["epoch_time_utc"] = 1_700_000_000_000_000_000 + (raw.test_time * 1e9).astype("int64")
    out = cleaning.interpolate(raw, Names, every=2)
    assert out.test_time.tolist() == [0, 2, 4, 5]
    assert (out.epoch_time_utc - 1_700_000_000_000_000_000).tolist() == [0, 2e9, 4e9, 5e9]
    assert out.potential.tolist() == pytest.approx([0, 2, 4, 5])
    assert out["count"].tolist() == [10, 11, 11, 12]
    assert out.text.tolist() == ["a", "b", "b", "c"]
    assert out.date_time.dt.second.tolist() == [0, 2, 4, 5]
    assert out.datapoint_num.tolist() == [1, 2, 3, 4]
    assert (out.dtypes == raw.dtypes).all()


def test_interpolate_keeps_single_precision_columns():
    """Bio-Logic files have float32 columns; a new value must fit in them."""
    raw = frame([1.0, 1.1, 1.3], time=[0.0, 10.0, 30.0]).astype({"potential": "float32"})
    out = cleaning.interpolate(raw, Names, every=5)
    assert out["potential"].dtype == "float32"
    assert out["potential"].tolist() == pytest.approx([1.0, 1.05, 1.1, 1.15, 1.2, 1.25, 1.3])


def test_interpolate_does_not_cross_a_step_change():
    raw = frame([1.0, 1.0, 9.0, 9.0], step=[1, 1, 2, 2], time=[0.0, 4.0, 10.0, 14.0])
    out = cleaning.interpolate(raw, Names, every=1)
    assert set(out.potential) == {1.0, 9.0}
    assert out.test_time.between(4.1, 9.9).sum() == 0


def test_interpolate_leaves_a_missing_value_missing():
    out = cleaning.interpolate(frame([0.0, np.nan, 2.0, 3.0]), Names, every=0.5)
    assert out.potential.isna().tolist() == [False, True, True, True, False, False, False]


def test_interpolate_keeps_the_first_row_when_times_are_equal():
    out = cleaning.interpolate(frame([7.0, 8.0, 9.0], time=[0.0, 0.0, 2.0]), Names, every=1)
    assert out.potential.tolist() == [7.0, 8.5, 9.0]


def test_interpolate_keeps_both_ends_when_all_times_are_equal():
    out = cleaning.interpolate(frame([7.0, 8.0, 9.0], time=[5.0, 5.0, 5.0]), Names, every=1)
    assert out.potential.tolist() == [7.0, 9.0]


def test_interpolate_refuses_a_time_that_goes_backwards():
    with pytest.raises(ValueError, match="cycle 1, step 1"):
        cleaning.interpolate(frame([1, 2, 3], time=[0.0, 2.0, 1.0]), Names, every=1)


@pytest.mark.parametrize("step", ["interpolate", "downsample"])
def test_a_step_visit_of_one_row_is_kept(step):
    raw = frame([1.0, 2.0, 3.0], step=[1, 2, 1])
    pdt.assert_frame_equal(cleaning.CLEANING_STEPS[step](raw, Names, every=10), raw)


@pytest.mark.parametrize(
    "clean",
    [
        lambda c: c.remove_spikes(threshold=0),
        lambda c: c.remove_spikes(threshold=0.1, window=4),
        lambda c: c.remove_spikes(threshold=0.1, window=1),
        lambda c: c.remove_spikes(threshold=0.1, column="no_such_column"),
        lambda c: c.interpolate(every=0),
        lambda c: c.downsample(every=float("nan")),
    ],
)
def test_options_that_make_no_sense_are_refused(cell, clean):
    with pytest.raises(ValueError):
        clean(cell.clean)


# --- the cell -------------------------------------------------------------------


@pytest.mark.parametrize("recipe", RECIPES)
def test_the_same_recipe_gives_the_same_result(loaded, recipe):
    first, second = RECIPES[recipe](loaded), RECIPES[recipe](loaded)
    assert_same_frames(first, second)
    assert len(first.data.raw) < len(loaded.data.raw)  # the recipe does something


def test_cleaning_leaves_the_cell_as_it_was(cell):
    before = snapshot(cell)
    cleaned = RECIPES["all"](cell)
    for name in FRAMES:
        pdt.assert_frame_equal(getattr(cell.data, name), before[name])
    assert cell.is_original() and not cleaned.is_original()
    assert cell.history() == []


def test_changing_the_old_cell_does_not_change_the_new_one(cell):
    before = snapshot(cell)
    cleaned = cell.clean.downsample(every=300)
    cell.data.raw["potential"] = 0.0
    cell.mass = 5.0
    pdt.assert_frame_equal(cleaned.revert_to_original().data.raw, before["raw"])
    assert cleaned.mass == 1.0


@pytest.mark.parametrize("recipe", RECIPES)
def test_revert_brings_the_original_back(loaded, recipe):
    cleaned = RECIPES[recipe](loaded)
    reverted = cleaned.revert_to_original()
    assert_same_frames(reverted, loaded)
    assert reverted.is_original() and reverted.history() == []
    assert not cleaned.is_original()


def test_history_tells_what_was_done(cell):
    cleaned = cell.clean.remove_spikes(threshold=0.05).clean.downsample(every=60)
    assert [str(step) for step in cleaned.history()] == [
        "remove_spikes(threshold=0.05, column='potential', window=5)",
        "downsample(every=60.0)",
    ]
    assert cleaned.history()[0].cellpy_version == cellpy.__version__


def test_step_table_and_summary_are_made_from_the_cleaned_data(cell):
    cleaned = cell.clean.downsample(every=300)
    raw, steps = cleaned.data.raw, cleaned.data.steps
    assert steps[cell.schema.steps.datapoint_num_last].isin(raw[cell.schema.raw.datapoint_num]).all()
    # The ends of the steps are kept, so the capacities do not change.
    capacity = cell.schema.summary.discharge_capacity
    pdt.assert_series_equal(cleaned.data.summary[capacity], cell.data.summary[capacity])


def test_additions_to_the_tables_are_kept(cell):
    cleaned = cell.add_step_ir().add_energy_columns().clean.downsample(every=60)
    assert set(SUMMARY_ENERGY_COLUMNS) <= set(cleaned.data.summary.columns)
    assert "ir_start" in cleaned.data.steps.columns


@pytest.mark.parametrize("n_rows", [6000, 1000], ids=["incremental", "full_reload"])
@pytest.mark.parametrize("recipe", RECIPES)
def test_update_equals_loading_everything_and_then_cleaning(tmp_path, loaded, recipe, n_rows):
    live = tmp_path / "live.csv"
    c = RECIPES[recipe](cellpy.get(truncate_text_file(NEWARE_UIO, live, n_rows), **GET_KWARGS))
    recipe_before = c.history()
    shutil.copyfile(NEWARE_UIO, live)

    assert c.update() is True

    assert (c._load_marker is not None) == (n_rows == 6000)  # took the intended path
    assert c.history() == recipe_before
    expected = RECIPES[recipe](loaded)
    for name in FRAMES:
        left, right = getattr(c.data, name), getattr(expected.data, name)
        pdt.assert_frame_equal(left, right[left.columns], check_dtype=False, rtol=1e-9, atol=1e-12, obj=name)
        assert set(left.columns) == set(right.columns)
    pdt.assert_frame_equal(
        c.revert_to_original().data.raw, loaded.data.raw, check_dtype=False, check_like=True, rtol=1e-9
    )
    assert c.update() is False


def test_update_without_new_rows_changes_nothing(tmp_path):
    live = tmp_path / "live.csv"
    c = cellpy.get(truncate_text_file(NEWARE_UIO, live, 6000), **GET_KWARGS).clean.downsample(every=300)
    before = snapshot(c)
    assert c.update() is False
    for name in FRAMES:
        pdt.assert_frame_equal(getattr(c.data, name), before[name])


def test_a_failed_update_leaves_the_cleaned_cell_as_it_was(tmp_path, monkeypatch):
    live = tmp_path / "live.csv"
    c = cellpy.get(truncate_text_file(NEWARE_UIO, live, 6000), **GET_KWARGS).clean.downsample(every=300)
    before = snapshot(c)
    shutil.copyfile(NEWARE_UIO, live)

    def fail(*args, **kwargs):
        raise RuntimeError("no luck")

    with monkeypatch.context() as patch:
        patch.setitem(cleaning.CLEANING_STEPS, "downsample", fail)
        with pytest.raises(RuntimeError):
            c.update()
    for name in FRAMES:
        pdt.assert_frame_equal(getattr(c.data, name), before[name])
    assert c.update() is True  # the new rows are still seen as new


def test_append_raw_equals_loading_everything_and_then_cleaning():
    c = cellpy.get(PEC_FILES[0], **PEC_KWARGS).clean.downsample(every=600)
    assert c.append_raw(PEC_FILES[:2]) == [PEC_FILES[1].name]
    expected = cellpy.get(PEC_FILES[:2], **PEC_KWARGS).clean.downsample(every=600)
    pdt.assert_frame_equal(
        c.data.raw.reset_index(drop=True), expected.data.raw[c.data.raw.columns], check_dtype=False, rtol=1e-9
    )


def test_a_selection_of_cycles_can_make_its_summary(cell):
    """The selection keeps the unit of the nominal capacity (here mAh, not the default mAh/g)."""
    part = cell.with_cycles([2])
    part.make_summary()
    assert part.cellpy_units == cell.cellpy_units


def test_selecting_cycles_selects_in_the_original_too(cell):
    cleaned = cell.clean.downsample(every=300)
    cycle = cell.schema.raw.cycle_num
    later = set(cell.get_cycle_numbers()) - {1, 2}
    for part, cycles in ((cleaned.with_cycles([2]), {2}), (cleaned.from_cycle(3), later)):
        assert not part.is_original()
        assert set(part.data.raw[cycle]) == cycles
        original = part.revert_to_original().data.raw
        expected = cell.data.raw[cell.data.raw[cycle].isin(cycles)]
        pdt.assert_frame_equal(original.reset_index(drop=True), expected.reset_index(drop=True))


# --- saving ---------------------------------------------------------------------


def test_save_names_the_two_choices(cell, tmp_path):
    cleaned = cell.clean.downsample(every=300)
    with pytest.raises(ValueError, match=r"revert_to_original\(\).*only_processed=True"):
        cleaned.save(tmp_path / "c.cellpy")
    assert not (tmp_path / "c.cellpy").exists()


def test_a_reverted_cell_can_be_saved(cell, tmp_path):
    cell.clean.downsample(every=300).revert_to_original().save(tmp_path / "c.cellpy")
    reopened = cellpy.get(tmp_path / "c.cellpy", testing=True)
    assert reopened.is_original()
    assert len(reopened.data.raw) == len(cell.data.raw)


@pytest.fixture
def processed_file(cell, tmp_path):
    path = tmp_path / "processed.cellpy"
    cell.clean.downsample(every=300).save(path, only_processed=True)
    return path


def test_a_processed_file_says_that_it_is_cleaned(cell, processed_file):
    c = cellpy.get(processed_file, testing=True)
    assert not c.is_original()
    assert [str(step) for step in c.history()] == ["downsample(every=300.0)"]
    pdt.assert_frame_equal(c.data.raw, cell.clean.downsample(every=300).data.raw, check_like=True)


def test_a_processed_cell_can_be_saved_again(processed_file, tmp_path):
    cellpy.get(processed_file, testing=True).save(processed_file)
    cellpy.get(processed_file, testing=True, load_raw=False).save(tmp_path / "copy.cellpy")
    assert not cellpy.get(tmp_path / "copy.cellpy", testing=True).is_original()


@pytest.mark.parametrize(
    "use",
    [
        lambda c: c.revert_to_original(),
        lambda c: c.clean.downsample(every=600),
        lambda c: c.update(force=True),
        lambda c: c.append_raw(PEC_FILES[0]),
    ],
    ids=["revert", "clean", "update", "append_raw"],
)
def test_a_processed_cell_has_no_original(processed_file, use):
    with pytest.raises(ValueError, match="only cleaned data"):
        use(cellpy.get(processed_file, testing=True))


def test_raw_files_are_not_appended_to_a_processed_file(processed_file):
    with pytest.raises(ValueError, match="only cleaned data"):
        streaming.append_to_cellpy_file(processed_file, [PEC_FILES[0]])


def test_cleaned_data_does_not_replace_an_original_file(cell, processed_file, tmp_path):
    original = tmp_path / "c.cellpy"
    cell.save(original)
    cleaned = cell.clean.downsample(every=300)
    with pytest.raises(ValueError, match="another name"):
        cleaned.save(original, only_processed=True)
    assert cellpy.get(original, testing=True).is_original()
    cleaned.save(processed_file, only_processed=True)  # cleaned data can be replaced


def test_cleaned_data_is_not_saved_as_hdf5(cell, tmp_path):
    with pytest.raises(ValueError, match="HDF5"):
        cell.clean.downsample(every=300).save(tmp_path / "c.h5", only_processed=True)


# --- what a cleaned cell refuses ------------------------------------------------


def test_a_cell_without_raw_data_cannot_be_cleaned(cell, tmp_path):
    cell.save(tmp_path / "c.cellpy")
    c = cellpy.get(tmp_path / "c.cellpy", testing=True, load_raw=False)
    with pytest.raises(ValueError, match="load_raw=False"):
        c.clean.downsample(every=60)


@pytest.mark.parametrize(
    "change",
    [
        lambda c: c.reset_counters_at(cuts=[(0, 1, 1)]),
        lambda c: c.mod_raw_split_cycle([100]),
        lambda c: c.merge([c]),
    ],
    ids=["reset_counters", "split_cycle", "merge"],
)
def test_changes_that_would_miss_the_original_are_refused(cell, change):
    cleaned = cell.clean.downsample(every=300)
    before = snapshot(cleaned)
    with pytest.raises(ValueError, match="cleaned cell"):
        change(cleaned)
    pdt.assert_frame_equal(cleaned.data.raw, before["raw"])


def test_a_refused_renumbering_leaves_the_cell_as_it_was(cell):
    cleaned = cell.clean.downsample(every=300)
    before = snapshot(cleaned)
    refused = 0
    for opening in ("charge", "discharge"):
        cleaned.cycle_opening = opening
        try:
            cleaned.make_step_table()
        except ValueError as error:
            assert "cleaned cell" in str(error)
            refused += 1
            for name in FRAMES:
                pdt.assert_frame_equal(getattr(cleaned.data, name), before[name])
    assert refused


def test_cycle_opening_is_set_before_cleaning(cell):
    cell.cycle_opening = "charge"
    cell.make_step_table()
    cell.make_summary()
    cleaned = cell.clean.downsample(every=300)
    assert set(cleaned.get_cycle_numbers()) == set(cell.get_cycle_numbers())
    pdt.assert_frame_equal(cleaned.revert_to_original().data.raw, cell.data.raw)
