import logging
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from cellpycore.config import default_schema

import cellpy
from cellpy import log
from cellpy.readers.instruments.pec_csv import (
    LOADER,
    PecCsvReader,
    group_pec_csv_files_by_lot,
    load_pec_csv_groups_by_lot,
)

from . import fdv

log.setup_logging(default_level=logging.DEBUG, testing=True)

REPO_ROOT = Path(__file__).resolve().parents[1]
PEC_CSV = REPO_ROOT / "testdata/data/pec.csv"
PEC_WITH_CELL_ID = REPO_ROOT / "testdata/data/pec_multiple_tests/Test25195.csv"
GET_KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)
# Raw columns pec_csv always keeps: the schema's plus the canonical ones the
# schema does not own.
CORE_RAW_COLUMNS = set(default_schema().raw.dtype_map()) | {"date_time", "test", "sub_step_index", "sub_step_time"}


def _header_line_after_skiprows(path: Path, skiprows: int) -> str:
    with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
        for line_number, line in enumerate(handle, 1):
            if line_number == skiprows + 1:
                return line.strip()
    raise AssertionError(f"Could not read header line from {path}")


@pytest.mark.parametrize(
    "relative_path, expected_skiprows",
    [
        ("testdata/data/pec.csv", 32),
    ],
)
def test_detect_pec_header_row(relative_path, expected_skiprows):
    repo_root = Path(__file__).resolve().parents[1]
    path = repo_root / relative_path
    reader = PecCsvReader()
    reader.temp_file_path = path

    skiprows = reader._find_header_length()

    assert skiprows == expected_skiprows
    assert _header_line_after_skiprows(path, skiprows).startswith("Test,Cell,Rack,Shelf,Position,")


def test_loader_parses_pec_export():
    from cellpy.readers.instruments.binding import ContractLoaderBinding

    path = PEC_CSV
    data = ContractLoaderBinding(LOADER).loader_executor(path)
    raw = data.raw
    s = default_schema().raw

    assert not raw.empty
    assert data.start_datetime == datetime(2019, 2, 22, 16, 21, 35)
    assert data.test_ID == "187"
    assert data.custom_info["pec_metadata"]["lot_id"] is None
    assert raw[s.datapoint_num].iloc[0] == 1
    assert raw[s.cycle_num].min() == 1
    assert raw[s.potential].iloc[0] == pytest.approx(3.272632)
    assert raw[s.current].iloc[5] == pytest.approx(-1.6339)
    assert raw[s.cumulative_discharge_capacity].iloc[6] == pytest.approx(0.000455)
    assert raw[s.cumulative_discharge_energy].iloc[6] == pytest.approx(0.001487)


def test_group_pec_csv_files_by_lot_sorts_by_numeric_test_id():
    repo_root = Path(__file__).resolve().parents[1]
    file_a = repo_root / "testdata/data/pec_multiple_tests/Test25205.csv"
    file_b = repo_root / "testdata/data/pec_multiple_tests/Test25195.csv"
    file_c = repo_root / "testdata/data/pec_multiple_tests/Test25209.csv"

    grouped = group_pec_csv_files_by_lot([file_a, file_b, file_c])

    assert list(grouped["839"]) == [file_b, file_a]
    assert list(grouped["841"]) == [file_c]


def test_load_pec_csv_groups_by_lot_updates_custom_info():
    repo_root = Path(__file__).resolve().parents[1]
    file_a = repo_root / "testdata/data/pec_multiple_tests/Test25205.csv"
    file_b = repo_root / "testdata/data/pec_multiple_tests/Test25195.csv"
    file_c = repo_root / "testdata/data/pec_multiple_tests/Test25209.csv"

    cells = load_pec_csv_groups_by_lot([file_a, file_b, file_c])

    assert sorted(cells.keys()) == ["839", "841"]

    cell_839 = cells["839"]
    assert cell_839.data.custom_info["pec_metadata"]["lot_id"] == "839"
    assert cell_839.data.custom_info["pec_group_metadata"]["lot_ids"] == ["839"]
    assert cell_839.data.custom_info["pec_group_metadata"]["source_test_ids"] == [
        25195,
        25205,
    ]
    assert cell_839.data.test_ID == "25195"


def test_set_instrument(cellpy_data_instance, parameters):
    instrument = "pec_csv"
    cellpy_data_instance.set_instrument(instrument=instrument)
    cellpy_data_instance.from_raw(parameters.pec_file_path)
    cellpy_data_instance.cycle_mode = "cathode"
    cellpy_data_instance.mass = 50_000
    cellpy_data_instance.make_step_table()
    cellpy_data_instance.make_summary()
    temp_dir = tempfile.mkdtemp()
    cellpy_data_instance.to_csv(datadir=temp_dir)
    shutil.rmtree(temp_dir)


def test_get_reads_the_csv_once(monkeypatch):
    """The load reads the csv once (there is no legacy shell to build any more)."""
    reads = []
    read_csv = PecCsvReader._read_csv

    def counting_read_csv(self):
        reads.append(self.name)
        return read_csv(self)

    monkeypatch.setattr(PecCsvReader, "_read_csv", counting_read_csv)
    c = cellpy.get(PEC_CSV, **GET_KWARGS)

    assert len(reads) == 1
    assert c.data.raw_data_files_length == [len(c.data.raw)]
    assert c.data.raw_data_files[0].last_data_point == len(c.data.raw)


@pytest.mark.parametrize("listed", ["ambient_temperature_degc", "Ambient temperature (°C)"])
def test_passthrough_columns_keeps_the_core_and_the_listed_columns(listed):
    full = cellpy.get(PEC_CSV, **GET_KWARGS)
    slim = cellpy.get(PEC_CSV, passthrough_columns=[listed], **GET_KWARGS)

    assert set(slim.data.raw.columns) - CORE_RAW_COLUMNS == {"ambient_temperature_degc"}
    pd.testing.assert_frame_equal(slim.data.raw, full.data.raw[list(slim.data.raw.columns)])
    pd.testing.assert_frame_equal(slim.data.steps, full.data.steps)
    pd.testing.assert_frame_equal(slim.data.summary, full.data.summary)


def test_empty_passthrough_columns_keeps_only_core_columns_and_the_cell_id():
    full = cellpy.get(PEC_WITH_CELL_ID, **GET_KWARGS)
    slim = cellpy.get(PEC_WITH_CELL_ID, passthrough_columns=[], **GET_KWARGS)

    assert set(slim.data.raw.columns) <= CORE_RAW_COLUMNS
    assert set(full.data.raw.columns) - CORE_RAW_COLUMNS
    assert slim.data.custom_info["pec_metadata"]["cell_id"] == "345626_9356111_33_6"
    assert slim.data.custom_info == full.data.custom_info
    pd.testing.assert_frame_equal(slim.data.summary, full.data.summary)


def test_passthrough_columns_must_be_a_list_of_names():
    with pytest.raises(TypeError, match="passthrough_columns"):
        PecCsvReader(passthrough_columns="temp_degc")
    with pytest.raises(TypeError, match="passthrough_columns"):
        cellpy.get(PEC_CSV, passthrough_columns="temp_degc", **GET_KWARGS)


def test_clock_columns_convert_like_timestamp_to_seconds():
    values = pd.Series(["00:00:00.002", "123:04:05.500", None, "01:02:03", "junk"], dtype="str")

    seconds = PecCsvReader._clock_to_seconds(values).to_numpy()

    np.testing.assert_array_equal(seconds, [0.002, 443045.5, np.nan, 3723.0, np.nan])
    assert seconds[1] == PecCsvReader.timestamp_to_seconds("123:04:05.500")
