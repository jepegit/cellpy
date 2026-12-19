"""Neware xlsx exports through the ported loader (Stage 6, P3, #1368).

No real export is in the repository, so the file is built here with the
sheets the loader reads (``unit``, ``test``, ``step``, ``record``).
"""

from __future__ import annotations

import pandas as pd
import pytest

from cellpy.readers.instruments import neware_xlsx
from cellpy.readers.instruments.testing import check_loader

pytestmark = pytest.mark.essential


def _write_export(path):
    start = pd.Timestamp("2024-05-01 10:00:00")
    steps = pd.DataFrame(
        {
            "Step Type": ["CC Chg", "Rest", "CC DChg"],
            "Step Number": [1, 2, 3],
            "Step Index": [1, 2, 3],
            "Cycle Index": [1, 1, 1],
            "Oneset Date": [start, start + pd.Timedelta(seconds=30), start + pd.Timedelta(seconds=40)],
            "End Date": [
                start + pd.Timedelta(seconds=20),
                start + pd.Timedelta(seconds=30),
                start + pd.Timedelta(seconds=60),
            ],
        }
    )
    seconds = [0, 10, 20, 30, 40, 50, 60]
    types = ["CC Chg", "CC Chg", "CC Chg", "Rest", "CC DChg", "CC DChg", "CC DChg"]
    record = pd.DataFrame(
        {
            "DataPoint": range(1, 8),
            "Step Type": types,
            "Date": [start + pd.Timedelta(seconds=s) for s in seconds],
            "Total Time": [f"00:00:{s:02d}" if s < 60 else "00:01:00" for s in seconds],
            "Step Time": ["00:00:00", "00:00:10", "00:00:20", "00:00:00", "00:00:00", "00:00:10", "00:00:20"],
            "Current(A)": [0.1, 0.1, 0.1, 0.0, -0.1, -0.1, -0.1],
            "Voltage(V)": [3.0, 3.5, 4.0, 3.9, 3.8, 3.4, 3.0],
            "Capacity(Ah)": [0.0, 0.001, 0.002, 0.0, 0.0, 0.001, 0.002],
            "Energy(Wh)": [0.0, 0.003, 0.007, 0.0, 0.0, 0.004, 0.007],
            "Power(W)": [0.30, 0.35, 0.40, 0.0, -0.38, -0.34, -0.30],
        }
    )
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame([["cell"]]).to_excel(writer, sheet_name="unit", header=False, index=False)
        pd.DataFrame([["test"]]).to_excel(writer, sheet_name="test", header=False, index=False)
        steps.to_excel(writer, sheet_name="step", index=False)
        record.to_excel(writer, sheet_name="record", index=False)
    return path


@pytest.fixture
def export(tmp_path):
    return _write_export(tmp_path / "neware_export.xlsx")


def test_neware_xlsx_passes_check_loader(export):
    check_loader(neware_xlsx.LOADER, export)


def test_neware_xlsx_loads_with_cellpy_get(export):
    import cellpy

    c = cellpy.get(export, instrument="neware_xlsx", mass=1.0)
    raw, s = c.data.raw, c.schema.raw
    assert len(raw) == 7
    assert raw[s.test_time].tolist() == [0, 10, 20, 30, 40, 50, 60]
    assert raw[s.cycle_num].tolist() == [1] * 7
    # the single capacity column is split by step type
    assert raw[s.cumulative_charge_capacity].max() > 0
    assert raw[s.cumulative_discharge_capacity].max() > 0
    assert c.data.meta_common.start_datetime is not None
