"""The synthetic PEC export generator used by the large-ingest benchmarks (#1314).

Big exports are made on demand from ``testdata/data/pec.csv`` instead of being
committed. These tests keep the generator honest on small files: the output
loads as a PEC export, cycles and time keep increasing, and a chunked read of
it equals a whole-file read (with normal and with long cycles).
"""

from __future__ import annotations

import pandas as pd
import pytest

import cellpy
from benchmarks.synthetic_pec import write_synthetic_pec

pytestmark = pytest.mark.essential

KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True, passthrough_columns=[])


def test_continues_cycles_and_time(tmp_path):
    [path] = write_synthetic_pec(tmp_path / "pec.csv", copies=3)
    one = cellpy.get(write_synthetic_pec(tmp_path / "one.csv", copies=1)[0], **KWARGS)
    three = cellpy.get(path, **KWARGS)
    raw = three.data.raw
    assert len(raw) == 3 * len(one.data.raw)
    assert raw[three.schema.raw.test_time].is_monotonic_increasing
    assert raw[three.schema.raw.cycle_num].is_monotonic_increasing
    assert len(three.data.summary) == 3 * len(one.data.summary)


def test_files_continue_each_other(tmp_path):
    paths = write_synthetic_pec(tmp_path / "cell.csv", copies=1, files=2)
    assert [p.name for p in paths] == ["cell_000.csv", "cell_001.csv"]
    whole = cellpy.get(write_synthetic_pec(tmp_path / "whole.csv", copies=2)[0], **KWARGS)
    joined = cellpy.get(paths, **KWARGS)
    s = joined.schema.summary
    columns = [s.cycle_num, s.charge_capacity, s.discharge_capacity]
    pd.testing.assert_frame_equal(joined.data.summary[columns], whole.data.summary[columns], check_dtype=False)


def test_size_in_mib(tmp_path):
    [path] = write_synthetic_pec(tmp_path / "pec.csv", mib=6)
    assert 5 < path.stat().st_size / 2**20 < 7


@pytest.mark.parametrize("cycle_length", [1, 4])
def test_chunked_read_equals_whole_file(tmp_path, cycle_length):
    [path] = write_synthetic_pec(tmp_path / "pec.csv", copies=3, cycle_length=cycle_length)
    whole = cellpy.get(path, **KWARGS)
    chunked = cellpy.get(path, chunk_rows=5_000, **KWARGS)
    for name in ("raw", "steps", "summary"):
        pd.testing.assert_frame_equal(getattr(chunked.data, name), getattr(whole.data, name), obj=name)
