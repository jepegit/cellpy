"""The Arbin .res reader selects rows with pandas (mdb-export) or with sql (ODBC, Windows).

Both must give the same rows. The sql is run on sqlite here, so no Access driver is needed.
"""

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
