"""Regression tests for bugs found by the 2.4.0b1 stress test."""

from __future__ import annotations

import copy

import pandas as pd
import pytest

pytest.importorskip("plotly")


def test_cycles_plot_plotly_one_non_formation_cycle(cell):
    """One cycle after the formation cycles used to divide by zero."""
    from cellpy.plotting import cycles_plot

    fig = cycles_plot(cell, cycles=[2, 5], backend="plotly", return_figure=True)
    assert len(fig.data) >= 2
    fig = cycles_plot(cell, cycles=[5], backend="plotly", return_figure=True)
    assert len(fig.data) >= 1


@pytest.mark.parametrize("backend", ["plotly", "matplotlib"])
def test_cycles_plot_no_curves_gives_clear_error(cell, backend):
    """A cycle that is not in the cell used to raise KeyError('cycle_num')."""
    pytest.importorskip("matplotlib")
    from cellpy.plotting import cycles_plot

    with pytest.raises(ValueError, match="no voltage-capacity curves"):
        cycles_plot(cell, cycles=[9999], backend=backend, return_figure=True)


def test_get_cycle_summary_filters_native_summary(cell):
    """Native summaries name the cycle column cycle_num, not cycle_index."""
    out = cell.get_cycle_summary(cycles=[2, 3])
    assert sorted(out["cycle_num"].tolist()) == [2, 3]


def test_batch_plot_without_group_columns_returns_figure(cell):
    """A journal with no group/sub_group columns used to give None."""
    from cellpy.batch.facade import _LegacyExperimentAdapter
    from cellpy.plotting.batch_summary import batch_summary_plot
    from cellpy import batch

    b = batch.from_cells([cell, copy.deepcopy(cell)])
    b.journal.pages = b.pages.drop([c for c in ("group", "sub_group") if c in b.pages.columns])
    fig = batch_summary_plot(_LegacyExperimentAdapter(b.journal, b._store), backend="plotly", show=False)
    assert fig is not None


def test_to_excel_splits_large_raw_without_overflow(cell, tmp_path, monkeypatch):
    """Each raw sheet holds the header plus at most EXCEL_MAX_DATA_ROWS rows."""
    from cellpy.exporters import tabular

    limit = 1000
    monkeypatch.setattr(tabular, "EXCEL_MAX_DATA_ROWS", limit)
    n_raw = len(cell.data.raw)
    assert n_raw > limit
    path = tmp_path / "raw.xlsx"
    cell.to_excel(path, raw=True)
    sheets = pd.read_excel(path, sheet_name=None)
    raw_sheets = [name for name in sheets if name.startswith("raw_")]
    assert len(raw_sheets) == -(-n_raw // limit)
    assert all(len(sheets[name]) <= limit for name in raw_sheets)
    assert sum(len(sheets[name]) for name in raw_sheets) == n_raw
