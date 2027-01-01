"""The Arbin .res reader selects rows with pandas (mdb-export) or with sql (ODBC, Windows).

Both must give the same rows. The sql is run on sqlite here, so no Access driver is needed.
"""

import os
import sqlite3
from types import SimpleNamespace

import pandas as pd
import pytest

import cellpy.config as config
from cellpy.readers.instruments import arbin_res


@pytest.fixture
def normal_table():
    """Two tests with three cycles each, and two steps with two points in each cycle."""
    rows = [
        {"Test_ID": test_id, "Cycle_Index": cycle, "Step_Index": step}
        for test_id in (1, 2)
        for cycle in (1, 2, 3)
        for step in (1, 2)
        for _ in range(2)
    ]
    frame = pd.DataFrame(rows)
    frame["Data_Point"] = range(1, len(frame) + 1)
    frame["DateTime"] = frame["Data_Point"] / 1000
    return frame


@pytest.mark.parametrize("limit_loaded_cycles", [None, [2], [1, 3]])
@pytest.mark.parametrize("bad_steps", [None, (2, 1), [(2, 1), (3, 2)]])
@pytest.mark.parametrize("data_points", [None, (6, None), (None, 7), (3, 10)])
def test_sql_and_pandas_select_the_same_rows(normal_table, monkeypatch, limit_loaded_cycles, bad_steps, data_points):
    monkeypatch.setattr(config.reader, "limit_loaded_cycles", limit_loaded_cycles)
    reader = arbin_res.ResReader()

    with_pandas = reader._select_rows(normal_table, [1], bad_steps, data_points)
    connection = sqlite3.connect(":memory:")
    normal_table.to_sql(arbin_res.TABLE_NAMES["normal"], connection, index=False)
    with_sql = pd.read_sql_query(reader._build_normal_table_query([1], bad_steps, data_points), connection)
    connection.close()

    assert with_sql["Data_Point"].tolist() == with_pandas["Data_Point"].tolist()


def test_one_loaded_cycle_does_not_bring_back_the_bad_steps(monkeypatch):
    monkeypatch.setattr(config.reader, "limit_loaded_cycles", [2])

    sql = arbin_res.ResReader()._build_normal_table_query([1], [(2, 1)], None)

    assert "NOT (Cycle_Index=2 AND Step_Index=1)" in sql  # used to be lost
    assert "Cycle_Index=2 order by" in sql


def test_odbc_module_that_cannot_list_drivers_uses_the_configured_one(monkeypatch):
    monkeypatch.setattr(arbin_res._settings, "arbin_search_for_odbc_driver", lambda: True)
    monkeypatch.setattr(arbin_res, "_is_macos", False)
    monkeypatch.setattr(config.instruments.Arbin, "odbc_driver", "my_driver", raising=False)

    assert arbin_res.ResReader._find_odbc_driver(SimpleNamespace()) == "my_driver"


@pytest.fixture
def load_over_sql(tmp_path, monkeypatch):
    """Gives a function that loads a normal table with the ODBC route, from a sqlite file."""
    sa = pytest.importorskip("sqlalchemy")
    path = tmp_path / "test.res"
    engine = sa.create_engine(f"sqlite:///{path}", poolclass=sa.pool.NullPool)  # as sqlalchemy-access
    monkeypatch.setattr(arbin_res, "_keep_access_loaded", lambda: None)

    def load(normal_table, calls=None):
        reader = arbin_res.ResReader()
        reader.name = path
        test_ids = normal_table["Test_ID"].unique()
        header = dict.fromkeys(reader.arbin_headers_global.values(), 1)
        tables = {
            "global": pd.DataFrame([{**header, "Test_ID": test_id} for test_id in test_ids]),
            "normal": normal_table.assign(Test_Time=0.0),
            "aux_global": pd.DataFrame(columns=["Channel_Index"]),
        }
        for key, frame in tables.items():
            frame.to_sql(arbin_res.TABLE_NAMES[key], engine, index=False)
        engine.dispose()
        if calls is not None:
            sa.event.listen(engine, "connect", lambda *args: calls.append("open"))
            sa.event.listen(engine, "close", lambda *args: calls.append("close"))
        monkeypatch.setattr(reader, "_get_connection_or_engine", lambda temp_filename: engine)
        return reader._loader_win(path, path).raw

    return load


def test_the_database_is_opened_once_and_closed(load_over_sql, normal_table):
    """Each opening of an Access file costs about half a second."""
    calls = []

    raw = load_over_sql(normal_table, calls)

    assert len(raw) == 24
    assert calls == ["open", "close"]


@pytest.mark.parametrize("select_minimal", [False, True])
def test_rows_stay_in_order_when_the_clock_goes_back(load_over_sql, normal_table, monkeypatch, select_minimal):
    """The clock goes back in October. Sorted on time, rows from two cycles were mixed."""
    monkeypatch.setattr(config.reader, "select_minimal", select_minimal)
    for column in set(arbin_res.MINIMUM_SELECTION) - set(normal_table.columns) - {"Test_Time"}:
        normal_table[column] = 0.0
    one_test = normal_table[normal_table["Test_ID"] == 1].copy()
    one_test.loc[one_test["Data_Point"] > 5, "DateTime"] -= 0.0025

    raw = load_over_sql(one_test)

    assert raw["Data_Point"].tolist() == list(range(1, 13))


def test_several_tests_come_in_the_order_they_were_started(load_over_sql, normal_table):
    """Test_ID is not always in time order, and Data_Point can start again in each test."""
    second = normal_table["Test_ID"] == 2
    normal_table.loc[second, "Data_Point"] -= 12
    normal_table.loc[second, "DateTime"] -= 1

    raw = load_over_sql(normal_table)

    assert raw["Test_ID"].tolist() == [2] * 12 + [1] * 12
    assert raw["Data_Point"].tolist() == list(range(1, 13)) * 2


@pytest.mark.parametrize("has_driver", [True, False])
def test_access_is_kept_loaded_with_one_connection(monkeypatch, has_driver):
    folders = []

    def connect(connection_string, autocommit):
        assert "Text Driver" in connection_string  # no .res file is kept open
        folders.append(connection_string.split("Dbq=")[1].rstrip(";"))
        if not has_driver:
            raise RuntimeError("no such driver")
        return object()

    monkeypatch.setattr(arbin_res, "_access_keeper", None)
    monkeypatch.setattr(arbin_res, "_get_dbloader", lambda: SimpleNamespace(connect=connect))

    arbin_res._keep_access_loaded()
    arbin_res._keep_access_loaded()

    assert len(folders) == 1
    assert not os.path.exists(folders[0])
