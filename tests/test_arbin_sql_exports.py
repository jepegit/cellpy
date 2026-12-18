"""arbin_sql_csv / arbin_sql_xlsx on the loader contract (Stage 6 P2, #1367).

No vendor export is committed, so each test writes a small synthetic one with
the Arbin SQL Server column names (two cycles: charge, rest, discharge).
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pytest

from cellpy import config

N = 24


def _export() -> pd.DataFrame:
    step = np.repeat([1, 2, 3], N // 6).tolist() * 2
    cycle = [1] * (N // 2) + [2] * (N // 2)
    current = [{1: 0.01, 2: 0.0, 3: -0.01}[s] for s in step]
    ir = [np.nan] * N
    ir[3] = 0.5
    ir[15] = 0.6
    t = np.arange(N, dtype=float) * 60.0
    return pd.DataFrame(
        {
            "Data_Point": np.arange(1, N + 1),
            "Date_Time": [
                (pd.Timestamp("2020-06-24 14:25:33") + pd.Timedelta(seconds=x)).strftime("%Y-%m-%d %H:%M:%S")
                for x in t
            ],
            "Test_Time(s)": t,
            "Step_Time(s)": t % 240,
            "Cycle_Index": cycle,
            "Step_Index": step,
            "Current(A)": current,
            "Voltage(V)": np.linspace(3.0, 4.0, N),
            "Power(W)": np.zeros(N),
            "Charge_Capacity(Ah)": np.cumsum([max(c, 0) for c in current]) / 60,
            "Discharge_Capacity(Ah)": np.cumsum([max(-c, 0) for c in current]) / 60,
            "Charge_Energy(Wh)": np.zeros(N),
            "Discharge_Energy(Wh)": np.zeros(N),
            "Internal_Resistance(Ohm)": ir,
        }
    )


@pytest.fixture
def csv_file(tmp_path):
    path = tmp_path / "arbin_export_Wb_1.csv"
    _export().to_csv(path, sep=config.reader.sep, index=False)
    return path


@pytest.fixture
def xlsx_file(tmp_path):
    path = tmp_path / "arbin_export.xlsx"
    frame = _export()
    frame["Date_Time"] = pd.to_datetime(frame["Date_Time"])
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame({"info": ["x"]}).to_excel(writer, sheet_name="Global_Info", index=False)
        frame.to_excel(writer, sheet_name="Channel_1_1", index=False)
    return path


def _get(path, instrument, **kwargs):
    import cellpy

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return cellpy.get(path, instrument=instrument, mass=1.0, testing=True, **kwargs)


@pytest.mark.essential
@pytest.mark.parametrize("name, fixture", [("arbin_sql_csv", "csv_file"), ("arbin_sql_xlsx", "xlsx_file")])
def test_passes_the_conformance_kit(name, fixture, request):
    from cellpy.readers.instruments import registry
    from cellpy.readers.instruments.testing import check_loader

    check_loader(registry.find_loader(instrument=name), request.getfixturevalue(fixture))


@pytest.mark.essential
@pytest.mark.parametrize("name, fixture", [("arbin_sql_csv", "csv_file"), ("arbin_sql_xlsx", "xlsx_file")])
def test_get_builds_a_cell(name, fixture, request):
    path = request.getfixturevalue(fixture)
    cell = _get(path, name)
    assert len(cell.data.raw) == N
    assert len(cell.data.summary) == 2
    assert str(cell.data.meta_common.start_datetime).startswith("2020-06-24")


@pytest.mark.essential
@pytest.mark.parametrize("name, fixture", [("arbin_sql_csv", "csv_file"), ("arbin_sql_xlsx", "xlsx_file")])
def test_legacy_schema_gets_legacy_names(name, fixture, request):
    from cellpy.readers.cellreader import CellpyCell

    cell = CellpyCell(native_schema=False)
    cell.set_instrument(instrument=name)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cell.from_raw(str(request.getfixturevalue(fixture)))
    for column in ("data_point", "voltage", "current", "date_time"):
        assert column in cell.data.raw.columns
    assert "epoch_time_utc" not in cell.data.raw.columns


@pytest.mark.essential
def test_csv_keeps_ir_as_recorded(csv_file):
    """The legacy csv loader never filled internal resistance; neither does the port."""
    from cellpy.readers.instruments.arbin_sql_csv import ArbinSqlCsvLoader

    (result,) = ArbinSqlCsvLoader().load(csv_file)
    assert result.raw["internal_resistance"].null_count() == N - 2


@pytest.mark.essential
def test_xlsx_fills_ir_forward_and_backward(xlsx_file):
    """As the legacy xlsx loader did: ffill, then bfill for the leading rows."""
    from cellpy.readers.instruments.arbin_sql_xlsx import ArbinSqlXlsxLoader

    (result,) = ArbinSqlXlsxLoader().load(xlsx_file)
    ir = result.raw["internal_resistance"].to_list()
    assert ir[0] == 0.5 and ir[14] == 0.5 and ir[15] == 0.6 and ir[-1] == 0.6


@pytest.mark.essential
def test_xlsx_without_a_channel_sheet_is_a_loader_error(tmp_path):
    from cellpy.exceptions import LoaderError
    from cellpy.readers.instruments.arbin_sql_xlsx import ArbinSqlXlsxLoader

    path = tmp_path / "no_channel.xlsx"
    pd.DataFrame({"a": [1]}).to_excel(path, sheet_name="Global_Info", index=False)
    with pytest.raises(LoaderError, match="Channel"):
        ArbinSqlXlsxLoader().load(path)


@pytest.mark.essential
def test_start_datetime_is_the_first_wall_clock_value(csv_file):
    from cellpy.readers.instruments.arbin_sql_csv import ArbinSqlCsvLoader

    (result,) = ArbinSqlCsvLoader().load(csv_file)
    assert result.test_meta.start_datetime == "2020-06-24T14:25:33"
