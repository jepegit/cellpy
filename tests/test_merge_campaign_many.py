"""``merger.campaign_fold_many`` gives what one ``campaign_fold`` per source gives (#1321)."""

from __future__ import annotations

import copy
from pathlib import Path

import pandas as pd
import pytest

import cellpy
from cellpy.readers import merger

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
FILES = [DATA / "pec_multiple_tests" / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]


@pytest.fixture(scope="module")
def cells():
    return [cellpy.get(f, instrument="pec_csv", mass=1.0, testing=True) for f in FILES]


def _legacy(cell):
    from cellpy.readers.cellpy_file import translate

    data = copy.deepcopy(cell.data)
    if cell.native_schema:
        translate.to_legacy(data, injected_test_id=False)
    return data


@pytest.mark.parametrize("renumber_cycles", [True, False])
def test_many_equals_one_by_one(cells, renumber_cycles):
    one_by_one = _legacy(cells[0])
    for other in cells[1:]:
        merger.campaign_fold(one_by_one, _legacy(other), renumber_cycles=renumber_cycles)
    many = _legacy(cells[0])
    merger.campaign_fold_many(many, [_legacy(other) for other in cells[1:]], renumber_cycles=renumber_cycles)

    for frame in ("raw", "steps", "summary"):
        pd.testing.assert_frame_equal(getattr(many, frame), getattr(one_by_one, frame))
    assert list(many.tests.test_ids) == list(one_by_one.tests.test_ids)
    assert [f.name for f in many.raw_data_files] == [f.name for f in one_by_one.raw_data_files]
    assert many.raw_data_files_length == one_by_one.raw_data_files_length
    assert many.loaded_from == one_by_one.loaded_from


def test_many_clears_steps_when_a_source_has_none(cells):
    sources = [_legacy(other) for other in cells[1:]]
    sources[0].steps = pd.DataFrame()
    many = _legacy(cells[0])
    merger.campaign_fold_many(many, sources)
    assert many.steps.empty
    assert not many.summary.empty


def test_merge_of_several_cells_uses_one_fold(cells, monkeypatch):
    calls = []
    monkeypatch.setattr(merger, "campaign_fold", lambda *a, **k: calls.append(a))
    target = copy.deepcopy(cells[0])
    target.merge([copy.deepcopy(c) for c in cells[1:]], mode="campaign")
    assert not calls
    assert target.data.raw["test_id"].nunique() == 3
