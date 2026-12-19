"""``from_raw`` reads through the loader contract (Stage 6 P1, #1366).

One file and several continuation files give the same raw dialect: the same
columns with the same dtypes. Before #1366 a multi-file load ran the legacy
``loader()`` plus ``to_native`` per file and lacked, for example,
``epoch_time_utc``.
"""

from __future__ import annotations

import warnings
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

CASES = {
    "pec_csv": REPO_ROOT / "testdata/data/pec.csv",
    "arbin_res": REPO_ROOT / "testdata/data/20160805_test001_45_cc_01.res",
}


def _raw(files, instrument):
    from cellpy.readers.cellreader import CellpyCell

    cell = CellpyCell()
    cell.set_instrument(instrument)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cell.from_raw([str(f) for f in files])
    return cell.data.raw


@pytest.mark.essential
@pytest.mark.parametrize("instrument", sorted(CASES))
def test_one_file_and_two_files_share_the_raw_dialect(instrument):
    source = CASES[instrument]
    if not source.is_file():
        pytest.skip(f"missing {source}")
    try:
        one = _raw([source], instrument)
    except Exception as exc:  # noqa: BLE001 - e.g. no mdbtools for .res
        pytest.skip(f"loader unavailable here: {exc}")
    two = _raw([source, source], instrument)

    assert list(two.columns) == list(one.columns)
    assert dict(two.dtypes) == dict(one.dtypes)
    assert len(two) == 2 * len(one)


@pytest.mark.essential
def test_continuation_file_is_offset_on_native_names():
    from cellpycore.config import default_schema

    source = CASES["pec_csv"]
    s = default_schema().raw
    one = _raw([source], "pec_csv")
    two = _raw([source, source], "pec_csv")
    second = two.iloc[len(one):]

    assert second[s.datapoint_num].min() > one[s.datapoint_num].max()
    assert second[s.cycle_num].min() > one[s.cycle_num].max()
    assert two[s.datapoint_num].is_monotonic_increasing
    # epoch time is absolute, so the copy repeats it unchanged
    assert (second[s.epoch_time_utc].to_numpy() == one[s.epoch_time_utc].to_numpy()).all()


@pytest.mark.essential
def test_off_switch_does_not_reach_a_ported_loader(monkeypatch):
    """``use_harmonized_raw = False`` keeps the old loader() + to_native path
    only for a loader still on the cellpy 1 shell; every built-in loader is
    ported (#1368), so pec_csv still reads through the contract."""
    from cellpy import config
    from cellpy.readers.cellreader import CellpyCell

    monkeypatch.setattr(config.reader, "use_harmonized_raw", False)
    calls = []
    original = CellpyCell._from_raw_native

    def spy(self, **kwargs):
        calls.append(1)
        return original(self, **kwargs)

    monkeypatch.setattr(CellpyCell, "_from_raw_native", spy)
    raw = _raw([CASES["pec_csv"]], "pec_csv")
    assert len(raw)
    assert calls
