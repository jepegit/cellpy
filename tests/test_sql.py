"""arbin_sql on the loader contract (Stage 6 P2, #1367), without a SQL Server.

``_query_sql`` is replaced by the ``arbin_sql`` sheet of the mock workbook.
"""

import warnings

import pandas as pd
import pytest

from cellpy.readers.instruments import arbin_sql


@pytest.fixture
def raw_mock(parameters):
    raw = pd.read_excel(parameters.mock_file_path, sheet_name="arbin_sql")
    raw.Date_Time = raw.Date_Time.astype("int64")
    return raw


@pytest.fixture
def mocked_sql(raw_mock, monkeypatch):
    queried = []

    def fake_query(self, name, since_data_point=None):
        queried.append(name)
        return raw_mock.copy(), pd.DataFrame()

    monkeypatch.setattr(arbin_sql.ArbinSqlLoader, "_query_sql", fake_query)
    return queried


def test_loader_is_a_plain_contract_loader():
    from cellpy.readers.instruments import base

    assert arbin_sql.LOADER is arbin_sql.ArbinSqlLoader
    assert not issubclass(arbin_sql.LOADER, base.BaseLoader)
    assert arbin_sql.LOADER.is_db is True
    assert arbin_sql.LOADER().can_load("anything.res") is False


def test_load_harmonizes_the_normal_table(mocked_sql, raw_mock):
    (result,) = arbin_sql.LOADER().load("my_test")
    assert mocked_sql == ["my_test"]
    assert result.raw.height == len(raw_mock)
    for column in ("potential", "current", "cycle_num", "datapoint_num", "epoch_time_utc"):
        assert column in result.raw.columns
    assert result.test_meta.test_id == int(raw_mock["Test_ID"].iloc[0])
    assert result.test_meta.channel == raw_mock["Channel_ID"].iloc[0]
    assert result.test_meta.start_datetime is not None


def test_passes_the_conformance_kit_on_the_mock(mocked_sql, raw_mock, tmp_path):
    from cellpy.readers.instruments.testing import (
        check_capabilities,
        check_meta_is_a_draft,
        check_raw_frame,
        check_result_types,
        check_units,
    )

    check_capabilities(arbin_sql.LOADER)
    for result in check_result_types(arbin_sql.LOADER().load("my_test")):
        check_raw_frame(result)
        check_units(result)
        check_meta_is_a_draft(result)


def test_from_raw_builds_a_cell_from_a_test_name(mocked_sql, raw_mock):
    from cellpy.readers.cellreader import CellpyCell

    cell = CellpyCell()
    cell.set_instrument(instrument="arbin_sql")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cell.from_raw("my_test", is_a_file=False)
    assert len(cell.data.raw) == len(raw_mock)
    fid = cell.data.raw_data_files[0]
    assert fid.is_db is True
    assert str(cell.data.loaded_from).endswith(f":my_test:{int(raw_mock['Test_ID'].iloc[0])}")
    assert cell.data.meta_test_dependent.test_ID == int(raw_mock["Test_ID"].iloc[0])


def test_arbin_sql_7_reads_meta_from_the_test_list(monkeypatch):
    from cellpy.readers.instruments import arbin_sql_7

    raw = pd.DataFrame(
        {
            "Date_Time": [15930015334602000, 15930015434602000],
            "Data_Point": [1, 2],
            "Cycle_ID": [1, 1],
            "Step_ID": [1, 1],
            "Test_Time": [0.0, 10.0],
            "Step_Time": [0.0, 10.0],
            "Current": [0.1, 0.1],
            "Voltage": [3.0, 3.1],
            "Charge_Capacity": [0.0, 0.001],
            "Discharge_Capacity": [0.0, 0.0],
        }
    )
    meta = pd.DataFrame(
        {
            "Test_ID": [7],
            "IV_Ch_ID": [3],
            "Schedule_File_Name": ["s.sdx"],
            "First_Start_DateTime": [1593001533],
            "Creator": ["me"],
        }
    )
    monkeypatch.setattr(arbin_sql_7.ArbinSql7Loader, "_query_sql", lambda self, name: (raw, meta))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        (result,) = arbin_sql_7.LOADER().load("t7")
    assert result.raw.height == 2
    assert result.test_meta.test_id == 7
    assert result.test_meta.channel == 3
    assert result.test_meta.schedule_file_name == "s.sdx"
    assert result.test_meta.creator == "me"
