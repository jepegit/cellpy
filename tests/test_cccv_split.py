"""``cccv_split``: two step rows for a combined CCCV step, and ``cv_share`` (#312).

The search for the CV part is cellpy-core's and is tested there. These tests
check that cellpy keeps the setting everywhere the steps are made again.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import cellpy
from cellpy import config
from cellpy.readers import streaming
from tests.cccv_support import CHARGE, ROWS_PER_CYCLE, write_cccv_file
from tests.incremental_support import NEWARE_KWARGS, assert_cell_frames_equal, truncate_text_file

pytestmark = pytest.mark.essential

KWARGS = dict(testing=True, mass=1.0, nominal_capacity=1000.0, **NEWARE_KWARGS)
DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"


@pytest.fixture(scope="module")
def cccv_file(tmp_path_factory):
    return write_cccv_file(tmp_path_factory.mktemp("cccv") / "cccv.csv")


@pytest.fixture(scope="module")
def plain(cccv_file):
    return cellpy.get(cccv_file.path, **KWARGS)


@pytest.fixture(scope="module")
def split(cccv_file):
    return cellpy.get(cccv_file.path, cccv_split=True, **KWARGS)


def _charge_types(cell) -> list:
    """The step types of the charge step, cycle by cycle."""
    s = cell.schema.steps
    steps = cell.data.steps
    return [list(rows[s.step_type]) for _, rows in steps[steps[s.step_num] == CHARGE].groupby(s.cycle_num)]


def _assert_same_tables(cell, other):
    for name in ("steps", "summary"):
        left, right = (getattr(c.data, name).reset_index(drop=True) for c in (cell, other))
        pd.testing.assert_frame_equal(left, right[left.columns], obj=name, check_dtype=False)
        assert set(left.columns) == set(right.columns)


SPLIT_TYPES = [["charge", "cv_charge"]] * 3


def test_default_is_off(plain):
    assert plain.data.cccv_split is False
    assert _charge_types(plain) == [["charge"]] * 3
    assert plain.schema.summary.cv_share not in plain.data.summary.columns


def test_split_gives_two_rows_with_the_known_border(split, cccv_file):
    assert split.data.cccv_split is True
    assert _charge_types(split) == SPLIT_TYPES
    s = split.schema.steps
    rows = split.data.steps[split.data.steps[s.step_num] == CHARGE]
    assert list(rows[rows[s.step_type] == "charge"][s.datapoint_num_last]) == cccv_file.last_cc_points
    assert list(rows[rows[s.step_type] == "cv_charge"][s.datapoint_num_first]) == cccv_file.first_cv_points


def test_split_leaves_the_raw_data_alone(plain, split):
    pd.testing.assert_frame_equal(split.data.raw, plain.data.raw)


def test_cv_share_is_in_the_summary(split, cccv_file):
    share = split.data.summary[split.schema.summary.cv_share]
    assert share.to_list() == pytest.approx([cccv_file.cv_share] * 3, abs=1e-4)


def test_split_does_not_change_the_rest_of_the_summary(plain, split):
    m = plain.schema.summary
    # The C-rate of the charge is now that of the CC part only.
    columns = [name for name in plain.data.summary.columns if name != m.charge_c_rate]
    pd.testing.assert_frame_equal(split.data.summary[columns], plain.data.summary[columns])


def test_list_of_step_numbers(cccv_file):
    chosen = cellpy.get(cccv_file.path, cccv_split=[CHARGE], **KWARGS)
    assert chosen.data.cccv_split == [CHARGE]
    assert _charge_types(chosen) == SPLIT_TYPES
    other = cellpy.get(cccv_file.path, cccv_split=[99], **KWARGS)
    assert _charge_types(other) == [["charge"]] * 3


@pytest.mark.parametrize("value", ["yes", 5, [1.5], ["a"], [True]])
def test_bad_value_is_refused(cccv_file, value):
    with pytest.raises(ValueError, match="cccv_split"):
        cellpy.get(cccv_file.path, cccv_split=value, **KWARGS)


def test_an_empty_list_is_off(cccv_file):
    c = cellpy.get(cccv_file.path, cccv_split=[], **KWARGS)
    assert c.data.cccv_split is False


def test_make_step_table_sets_and_keeps_the_choice(cccv_file, split):
    c = cellpy.get(cccv_file.path, **KWARGS)
    c.make_step_table(cccv_split=True)
    c.make_summary(find_ir=True)
    _assert_same_tables(c, split)
    c.make_step_table()
    assert _charge_types(c) == SPLIT_TYPES
    c.make_step_table(cccv_split=False)
    c.make_summary(find_ir=True)
    assert c.data.cccv_split is False
    assert _charge_types(c) == [["charge"]] * 3
    assert c.schema.summary.cv_share not in c.data.summary.columns


def test_step_kwargs_work_too(cccv_file, split):
    _assert_same_tables(cellpy.get(cccv_file.path, step_kwargs={"cccv_split": True}, **KWARGS), split)


@pytest.mark.parametrize("method", ["back-and-forth", "forth-and-forth"])
def test_capacity_curves_are_unchanged(plain, split, method):
    pd.testing.assert_frame_equal(split.get_cap(cycle=2, method=method), plain.get_cap(cycle=2, method=method))


def test_cv_part_can_be_selected_and_left_out(split, cccv_file):
    c = split
    assert len(c.get_step_data(cycle=1, step="cv_charge")) + len(c.get_step_data(cycle=1, step="charge")) == len(
        c.get_step_data(cycle=1, step=CHARGE)
    )
    m = c.schema.summary
    whole = c.data.summary[m.charge_capacity].iloc[0]
    without_cv = c.make_summary(exclude_step_types=["cv_"], create_copy=True).data.summary[m.charge_capacity].iloc[0]
    assert 100 * (1 - without_cv / whole) == pytest.approx(cccv_file.cv_share, abs=1e-4)


def test_step_table_still_validates(split):
    assert split._validate_step_table()


# ---- the setting is kept ---------------------------------------------------


def test_cellpy_file_round_trip(split, plain, tmp_path):
    path = split_path = tmp_path / "split.cellpy"
    split.save(path)
    loaded = cellpy.get(path)
    assert loaded.data.cccv_split is True
    _assert_same_tables(loaded, split)

    path = tmp_path / "plain.cellpy"
    plain.save(path)
    assert "cccv_split" not in cellpy.read_meta(path)
    assert cellpy.get(path).data.cccv_split is False

    # a new value makes the tables again, the same one does not
    _assert_same_tables(cellpy.get(path, cccv_split=True), split)
    _assert_same_tables(cellpy.get(split_path, cccv_split=False), plain)
    with pytest.raises(ValueError, match="no raw rows"):
        cellpy.get(path, cccv_split=True, load_raw=False)


@pytest.mark.parametrize("rows_in_cycle_3", [0, 30, 75, 120])
def test_update_equals_a_full_load(cccv_file, split, tmp_path, rows_in_cycle_3):
    """The test stops in the cycle before, in the CC part, in the CV part and after it."""
    running = tmp_path / "running.csv"
    truncate_text_file(cccv_file.path, running, 2 * ROWS_PER_CYCLE + rows_in_cycle_3)
    c = cellpy.get(running, cccv_split=True, **KWARGS)
    truncate_text_file(cccv_file.path, running, 3 * ROWS_PER_CYCLE)
    assert c.update() is True
    assert_cell_frames_equal(c, split)


def test_full_reload_keeps_the_split(cccv_file, split, tmp_path, monkeypatch):
    from cellpy.readers import updating

    running = tmp_path / "running.csv"
    truncate_text_file(cccv_file.path, running, 2 * ROWS_PER_CYCLE)
    c = cellpy.get(running, cccv_split=[CHARGE], **KWARGS)
    truncate_text_file(cccv_file.path, running, 3 * ROWS_PER_CYCLE)

    def refuse(*args, **kwargs):
        raise ValueError("needs a full reload")

    monkeypatch.setattr(updating, "_update_incremental", refuse)
    assert c.update() is True
    assert c.data.cccv_split == [CHARGE]
    assert_cell_frames_equal(c, split)


def test_append_raw_keeps_the_split(cccv_file, tmp_path):
    second = write_cccv_file(tmp_path / "second.csv", n_cycles=2)
    both = cellpy.get([cccv_file.path, second.path], cccv_split=True, **KWARGS)
    c = cellpy.get(cccv_file.path, cccv_split=True, **KWARGS)
    c.append_raw(second.path)
    assert _charge_types(c) == [["charge", "cv_charge"]] * 5
    assert_cell_frames_equal(c, both)


def test_cleaning_and_selecting_cycles_keep_the_split(split):
    cleaned = split.clean.remove_spikes(threshold=1.0)
    assert cleaned.data.cccv_split is True
    assert _charge_types(cleaned) == SPLIT_TYPES
    some = split.with_cycles([1, 2])
    some.make_step_table()
    assert _charge_types(some) == SPLIT_TYPES[:2]


def test_merge_keeps_a_split(cccv_file):
    a = cellpy.get(cccv_file.path, **KWARGS)
    b = cellpy.get(cccv_file.path, cccv_split=[CHARGE], **KWARGS)
    a.merge([b])
    assert a.data.cccv_split == [CHARGE]


# ---- streaming -------------------------------------------------------------


@pytest.mark.parametrize("mode", ["continuation", "campaign"])
def test_streaming_build_and_append(cccv_file, tmp_path, mode):
    second = write_cccv_file(tmp_path / "second.csv", n_cycles=2)
    kwargs = {k: v for k, v in KWARGS.items()}
    built = tmp_path / "built.cellpy"
    streaming.build_cellpy_file([cccv_file.path, second.path], built, mode=mode, cccv_split=True, **kwargs)
    c = cellpy.get(built)
    assert c.data.cccv_split is True
    assert len(c.data.steps) == 5 * 5

    appended = tmp_path / "appended.cellpy"
    streaming.build_cellpy_file([cccv_file.path], appended, mode=mode, cccv_split=True, **kwargs)
    streaming.append_to_cellpy_file(appended, [second.path], mode=mode, **(kwargs if mode == "campaign" else {}))
    _assert_same_tables(cellpy.get(appended), c)


def test_chunked_read_is_refused(tmp_path):
    with pytest.raises(ValueError, match="cccv_split"):
        cellpy.get(DATA / "pec.csv", instrument="pec_csv", chunk_rows=500, cccv_split=True, testing=True)
    with pytest.raises(ValueError, match="cccv_split"):
        streaming.build_cellpy_file(
            [DATA / "pec.csv"], tmp_path / "x.cellpy", instrument="pec_csv", chunk_rows=500, cccv_split=True
        )


def test_big_file_is_read_whole_when_split_is_asked_for(monkeypatch):
    monkeypatch.setattr(config.reader, "auto_chunk_mib", 1e-6, raising=False)
    assert streaming.auto_chunk_rows(DATA / "pec.csv", "pec_csv", {}) is not None
    assert streaming.auto_chunk_rows(DATA / "pec.csv", "pec_csv", {"cccv_split": True}) is None


# ---- cv_share for testers with separate steps -------------------------------


def test_cv_share_for_separate_steps(tmp_path):
    """No split is needed when the tester has separate CC and CV steps."""
    written = write_cccv_file(tmp_path / "separate.csv", separate_steps=True)
    c = cellpy.get(written.path, **KWARGS)
    before = c.data.summary.copy()
    name = c.schema.summary.cv_share
    assert name not in before.columns
    c.make_summary(find_ir=True, calculate_cv_share=True)
    assert c.data.summary[name].to_list() == pytest.approx([written.cv_share] * 3, abs=1e-4)
    pd.testing.assert_frame_equal(c.data.summary.drop(columns=name), before)
    c.mass = 2.0
    c.refresh_after(("mass",))
    assert name in c.data.summary.columns


def test_cv_share_is_remade_by_update(cccv_file, tmp_path):
    running = tmp_path / "running.csv"
    truncate_text_file(cccv_file.path, running, 2 * ROWS_PER_CYCLE)
    c = cellpy.get(running, **KWARGS)
    c.make_summary(calculate_cv_share=True)
    truncate_text_file(cccv_file.path, running, 3 * ROWS_PER_CYCLE)
    assert c.update() is True
    assert c.data.summary[c.schema.summary.cv_share].to_list() == [0.0] * 3


def test_cv_share_can_be_left_out(cccv_file):
    c = cellpy.get(cccv_file.path, cccv_split=True, summary_kwargs={"calculate_cv_share": False}, **KWARGS)
    assert _charge_types(c) == SPLIT_TYPES
    assert c.schema.summary.cv_share not in c.data.summary.columns


# ---- batch and the old runtime ---------------------------------------------


def test_batch_load_passes_it_on(cccv_file, tmp_path, monkeypatch):
    import polars as pl

    from cellpy.batch import load
    from cellpy.batch.journal import FILENAME

    monkeypatch.chdir(tmp_path)
    frame = pl.DataFrame(
        {FILENAME: ["a"], "raw_file_names": [str(cccv_file.path)], "instrument": ["neware_txt"], "model": ["UIO"]}
    )
    b = load(name="n", project="p", frame=frame, journal_dir=tmp_path, save_cellpy=False, cccv_split=True)
    assert _charge_types(b.cells["a"]) == SPLIT_TYPES


def test_legacy_schema_cell_refuses(cccv_file):
    from cellpy.readers.cellreader import CellpyCell

    c = CellpyCell(native_schema=False)
    c.set_instrument(instrument="neware_txt", model="UIO")
    c.from_raw(cccv_file.path)
    with pytest.raises(ValueError, match="native-schema"):
        c.make_step_table(cccv_split=True)


def test_empty_cell_refuses():
    with pytest.raises(ValueError, match="make_step_table"):
        cellpy.get(cccv_split=True)
