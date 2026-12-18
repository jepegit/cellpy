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


def test_every_cellpy_exception_is_a_cellpy_error():
    import builtins
    import inspect

    from cellpy import exceptions

    classes = [getattr(exceptions, name) for name in exceptions.__all__]
    assert all(issubclass(cls, exceptions.CellpyError) for cls in classes if inspect.isclass(cls))
    assert exceptions.IOError is exceptions.CellpyIOError
    assert "IOError" not in exceptions.__all__
    namespace = {}
    exec("from cellpy.exceptions import *", namespace)
    assert namespace.get("IOError", builtins.IOError) is builtins.IOError


def test_cellpy_logging_setup_leaves_the_root_logger_alone():
    import logging

    from cellpy import log

    root = logging.getLogger()
    handlers_before = list(root.handlers)
    level_before = root.level

    log.setup_logging(default_level="INFO", testing=True)

    assert root.handlers == handlers_before
    assert root.level == level_before
    cellpy_logger = logging.getLogger("cellpy")
    assert {h.name for h in cellpy_logger.handlers} >= {"console", "debug_file_handler"}
    assert log.is_configured()


def test_modules_log_under_the_cellpy_logger(caplog):
    import logging

    from cellpy.readers import cellreader

    assert cellreader._module_logger.name == "cellpy.readers.cellreader"
    with caplog.at_level(logging.DEBUG, logger="cellpy"):
        cellreader._module_logger.debug("hello from cellreader")
    assert any(r.name == "cellpy.readers.cellreader" for r in caplog.records)


def test_figure_functions_are_reachable_from_cellpy_plotting():
    import cellpy.plotting as plotting
    from cellpy.utils import plotutils

    for name in ("summary_plot", "raw_plot", "cycle_info_plot", "cycles_plot", "ica_plot", "dva_plot"):
        assert getattr(plotting, name) is getattr(plotutils, name)
        assert name in plotting.__all__
    assert "_register_family" not in plotting.__all__
    from cellpy.plotting import summary_plot  # noqa: F401


def test_get_configures_logging_only_when_asked(monkeypatch):
    import cellpy
    from cellpy import log

    calls = []
    monkeypatch.setattr(log, "setup_logging", lambda **kwargs: calls.append(kwargs))

    cellpy.get()
    assert calls == []

    cellpy.get(logging_mode="INFO")
    assert calls and calls[-1]["default_level"] == "INFO"


def test_utils_batch_entry_points_are_deprecated_for_2_4(tmp_path):
    import warnings

    from cellpy import _deprecation
    from cellpy.utils import batch as old_batch

    _deprecation._WARNED_SITES.clear()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", DeprecationWarning)
        old_batch.naked(name="x", project="y")
    messages = [str(w.message) for w in caught if issubclass(w.category, DeprecationWarning)]
    assert any("cellpy.utils.batch.naked" in m and "2.4" in m for m in messages)
    assert caught[0].filename == __file__  # points at the caller, not the shim
