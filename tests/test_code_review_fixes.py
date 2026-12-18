"""Regression tests for defects found in the December 2026 code review."""

import numpy as np
import pandas as pd
import pytest

from cellpy.exceptions import NoDataFound


def test_arbin_res_unknown_test_id_raises_no_data_found():
    from cellpy.readers.instruments import arbin_res

    loader = arbin_res.DataLoader()
    loader.name = "dummy.res"
    headers = loader.arbin_headers_global
    global_data = pd.DataFrame({headers.test_id_txt: [1], headers.channel_index_txt: [1]})

    with pytest.raises(NoDataFound):
        loader._init_data("dummy.res", global_data, test_no=2)


def test_arbin_res_repair_raises_not_implemented():
    from cellpy.readers.instruments import arbin_res

    with pytest.raises(NotImplementedError):
        arbin_res.DataLoader().repair("dummy.res")


def test_sql_reader_from_batch_can_include_cell_ids(tmp_path):
    from cellpy.readers import sql_dbreader

    reader = sql_dbreader.SQLReader()
    reader.create_db(f"sqlite:///{tmp_path / 'cells.db'}")
    batch = sql_dbreader.Batch(name="b1")
    batch.cells = [sql_dbreader.Cell(name="cell_a"), sql_dbreader.Cell(name="cell_b")]
    reader.add_batch_object(batch)  # used to be discarded: the session never committed

    pages = reader.from_batch("b1", include_key=True)

    id_key = sql_dbreader.hdr_journal["id_key"]
    assert sorted(pages[id_key]) == reader.select_batch("b1") == [1, 2]


def test_ocv_fit_without_data_returns_empty_result():
    pytest.importorskip("lmfit")
    from cellpy.utils.ocv_rlx import OcvFit

    fit = OcvFit()
    fit.set_data(np.array([]), np.array([]))
    fit.run_fit()

    assert fit.result == []
