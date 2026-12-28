"""``CellpyCell.merge`` works on native column names (#1429)."""

from __future__ import annotations

import copy
from pathlib import Path

import pandas as pd
import pytest

import cellpy
from cellpy import legacy
from cellpy.readers import merger
from cellpy.readers.cellpy_file import translate
from cellpy.readers.cellreader import CellpyCell

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
FILES = [DATA / "pec_multiple_tests" / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
FRAMES = ("raw", "steps", "summary")

#: One merge per way the frames are joined.
MERGES = {
    "campaign": dict(mode="campaign"),
    "campaign, own cycle numbers": dict(mode="campaign", renumber_cycles=False),
    "continuation": dict(mode="continuation"),
    "continuation, summary": dict(mode="continuation", merge_summary=True),
    "continuation, no recalc": dict(mode="continuation", recalc=False, merge_summary=True, merge_step_table=True),
}


@pytest.fixture(scope="module")
def loaded():
    return [cellpy.get(f, instrument="pec_csv", mass=1.0, testing=True) for f in FILES]


@pytest.fixture
def cells(loaded):
    return copy.deepcopy(loaded)


def _legacy_cell(cell):
    legacy_cell = CellpyCell(initialize=True, native_schema=False)
    legacy_cell.data = legacy.to_legacy(copy.deepcopy(cell.data), injected_test_id=False)
    return legacy_cell


def _copies(data):
    return {name: getattr(data, name).copy() for name in FRAMES}


def _assert_same_frames(data, frames):
    for name in FRAMES:
        pd.testing.assert_frame_equal(getattr(data, name), frames[name], check_exact=True, obj=name)


@pytest.mark.parametrize("options", MERGES.values(), ids=MERGES)
def test_native_cell_is_merged_without_legacy_names(cells, monkeypatch, options):
    def refuse(*args, **kwargs):
        raise AssertionError("a native merge must not translate to legacy names")

    monkeypatch.setattr(translate, "to_legacy", refuse)
    first, *others = cells
    n_rows = sum(len(c.data.raw) for c in cells)

    first.merge(others, **options)

    assert len(first.data.raw) == n_rows


@pytest.mark.parametrize("options", MERGES.values(), ids=MERGES)
def test_legacy_cell_gives_the_same_frames_under_its_own_names(cells, options):
    legacy_first, *legacy_others = [_legacy_cell(c) for c in cells]
    cells[0].merge(cells[1:], **options)

    legacy_first.merge(legacy_others, **options)

    expected = legacy.to_legacy(copy.copy(cells[0].data), injected_test_id=False)
    _assert_same_frames(legacy_first.data, _copies(expected))


@pytest.mark.parametrize("as_legacy", [False, True], ids=["native", "legacy"])
@pytest.mark.parametrize("options", MERGES.values(), ids=MERGES)
def test_sources_are_not_changed(cells, options, as_legacy):
    first, *others = [_legacy_cell(c) for c in cells] if as_legacy else cells
    before = [_copies(c.data) for c in others]

    first.merge(others, **options)

    for other, frames in zip(others, before, strict=True):
        _assert_same_frames(other.data, frames)


def test_native_and_legacy_cells_can_be_mixed(cells):
    native_first, native_second = cells[0], cells[1]
    legacy_first, legacy_second = _legacy_cell(native_first), _legacy_cell(native_second)
    expected = copy.deepcopy(native_first)
    expected.merge(native_second)

    native_first.merge(legacy_second)
    legacy_first.merge(native_second)

    _assert_same_frames(native_first.data, _copies(expected.data))
    _assert_same_frames(translate.to_native(legacy_first.data), _copies(expected.data))


@pytest.mark.parametrize("as_legacy", [False, True], ids=["native", "legacy"])
def test_a_refused_merge_leaves_the_column_names_alone(cells, as_legacy):
    first, second, _ = [_legacy_cell(c) for c in cells] if as_legacy else cells
    columns = {name: list(getattr(first.data, name).columns) for name in FRAMES}
    second.data.raw_units["current"] = "a unit the first cell does not use"

    with pytest.raises(ValueError, match="raw_units differ"):
        first.merge(second)
    with pytest.raises(ValueError, match="unknown merge mode"):
        first.merge(second, mode="bogus")

    assert {name: list(getattr(first.data, name).columns) for name in FRAMES} == columns


def test_continuation_joins_the_step_tables(cells):
    first, second, _ = cells
    cycle = first.schema.steps.cycle_num
    last_cycle = first.data.raw[first.schema.raw.cycle_num].max()
    expected = [*first.data.steps[cycle], *(second.data.steps[cycle] + last_cycle)]

    first.merge(second, mode="continuation", merge_step_table=True)

    assert list(first.data.steps[cycle]) == expected


def test_continuation_into_an_empty_cell_takes_the_source(cells):
    source = cells[0]
    files = [f.name for f in source.data.raw_data_files]
    target = CellpyCell(initialize=True)

    target.merge(source, mode="continuation")
    target.merge(cells[1], mode="continuation")

    assert len(target.data.raw) == len(source.data.raw) + len(cells[1].data.raw)
    assert [f.name for f in target.data.raw_data_files] == files + [f.name for f in cells[1].data.raw_data_files]
    assert [f.name for f in source.data.raw_data_files] == files


@pytest.mark.parametrize("renumber_cycles", [True, False])
def test_native_many_equals_one_by_one(cells, renumber_cycles):
    first, *others = [c.data for c in cells]
    one_by_one = copy.deepcopy(first)
    for other in others:
        merger.campaign_fold(one_by_one, other, renumber_cycles=renumber_cycles)

    merger.campaign_fold_many(first, others, renumber_cycles=renumber_cycles)

    _assert_same_frames(first, _copies(one_by_one))


@pytest.mark.parametrize("as_legacy", [False, True], ids=["native", "legacy"])
def test_an_empty_cell_shares_nothing_with_the_source(cells, as_legacy):
    source, other, _ = [_legacy_cell(c) for c in cells] if as_legacy else cells
    frames = _copies(source.data)
    target = CellpyCell(initialize=True, native_schema=not as_legacy)
    target.merge(source, mode="continuation")

    target.merge(other)
    target.data.meta_common.cell_name = "changed"
    target.data.raw.loc[0, target.schema.raw.potential] = -1.0

    assert target.data.tests.test_ids == [0, 1]
    assert source.data.tests.test_ids == [0]
    assert source.data.meta_common.cell_name != "changed"
    _assert_same_frames(source.data, frames)


def test_an_empty_legacy_cell_gets_legacy_names_from_a_native_source(cells):
    expected = _copies(_legacy_cell(cells[0]).data)
    target = CellpyCell(initialize=True, native_schema=False)

    target.merge(cells[0], mode="continuation")

    _assert_same_frames(target.data, expected)
