"""Regression tests for the open items of the 2.4.0b1 stress test (#1397)."""

from __future__ import annotations

import copy
import warnings
import logging

import pandas as pd
import pytest

import cellpy
from cellpy.exceptions import CellpyError, CorruptCellpyFile, DeprecatedFeature, LoaderError


def _slow_recipe():
    from cellpy.utils.rpt import ReferencePerformanceTest, RptRole

    return ReferencePerformanceTest(
        name="slow", roles=(RptRole(name="capacity", discharge_rate=0.1, rate_tolerance=1.0),), temperature=None
    )


# -- rpt on a native cell -------------------------------------------------------
def test_rpt_works_on_native_summary(cell):
    from cellpy.utils import rpt

    assert "cycle_num" in cell.data.summary.columns
    assert rpt.find_slow_cycles(cell, discharge_rate=0.1, rate_tolerance=1.0, temperature=None)
    recipe = _slow_recipe()
    assert rpt.find_rpt_blocks(cell, recipe)
    assert len(rpt.rpt_values(cell, recipe)) >= 1
    labelled = cell.get_cycle_summary(rpt=recipe)
    assert {"cycle_num", "rpt_name", "rpt_role"} <= set(labelled.columns)


def test_rpt_plot_on_native_summary(cell):
    pytest.importorskip("matplotlib")
    import matplotlib

    matplotlib.use("Agg")
    from cellpy.utils import rpt

    assert rpt.plot_rpt(cell, _slow_recipe()) is not None


def test_rpt_temperature_filter_without_temperature_column_says_how(cell):
    from cellpy.utils import rpt

    with pytest.raises(KeyError, match="temperature=None"):
        rpt.find_rpt_blocks(cell, rpt.BUILTIN_RPT_NAME)


# -- helpers on the 2.x schema --------------------------------------------------
def test_add_c_rate_on_native_steps(cell):
    from cellpy.utils import helpers

    out = helpers.add_c_rate(copy.deepcopy(cell))
    assert "rate_avr" in out.data.steps.columns
    assert out.data.steps["rate_avr"].notna().any()


def test_add_normalized_capacity_uses_cycle_numbers(cell):
    from cellpy.utils import helpers

    out = helpers.add_normalized_capacity(copy.deepcopy(cell), norm_cycles=[2, 3])
    s = out.data.summary
    picked = s.loc[s["cycle_num"].isin([2, 3]), "normalized_charge_capacity"]
    assert picked.mean() == pytest.approx(1.0)
    with pytest.raises(KeyError, match="norm_cycles"):
        helpers.add_normalized_capacity(copy.deepcopy(cell), norm_cycles=[9999])


def test_concat_summaries_on_batch(cell):
    from cellpy import batch
    from cellpy.utils import helpers

    other = copy.deepcopy(cell)
    other.cell_name = "other_cell"
    b = batch.from_cells([cell, other])
    with warnings.catch_warnings():
        # deprecated (warns once per process, so do not assert on the warning here)
        warnings.simplefilter("ignore", DeprecationWarning)
        out = helpers.concat_summaries(b)
    assert len(out) == 2 * len(cell.data.summary)


# -- exporters ------------------------------------------------------------------
@pytest.mark.parametrize("header_style", ["preferred", "machine"])
def test_to_bdf_reads_back(cell, tmp_path, header_style):
    path = tmp_path / "cell.bdf.csv"
    cell.to_bdf(path, header_style=header_style)
    back = cellpy.get(path, instrument="batmo_bdf", mass=cell.mass)
    a, b = cell.data.summary, back.data.summary
    assert len(a) == len(b)
    for column in ("charge_capacity", "discharge_capacity"):
        assert b[column].to_numpy() == pytest.approx(a[column].to_numpy(), rel=1e-6, abs=1e-9)


def test_to_csv_creates_missing_folder(cell, tmp_path):
    target = tmp_path / "new" / "folder"
    cell.to_csv(target)
    assert any(target.glob("*_stats.csv"))


def test_truncated_cellpy_file_is_corrupt_cellpy_file(cell, tmp_path):
    good = tmp_path / "good.cellpy"
    cell.save(good)
    bad = tmp_path / "bad.cellpy"
    data = good.read_bytes()
    bad.write_bytes(data[: len(data) // 2])
    with pytest.raises(CorruptCellpyFile):
        cellpy.get(bad)


def test_get_ir_says_where_ir_is(cell):
    with pytest.raises(DeprecatedFeature, match="ir_charge"):
        cell.get_ir()


# -- batch / collect ------------------------------------------------------------
def test_combine_summaries_accepts_batch(cell):
    from cellpy import batch

    b = batch.from_cells([cell])
    assert batch.combine_summaries(b).height == len(cell.data.summary)
    assert batch.combine_tests(b) is not None
    with pytest.raises(TypeError, match="Batch or a mapping"):
        batch.combine_summaries([cell])


def test_first_rest_plot_accepts_seaborn():
    pytest.importorskip("matplotlib")
    import matplotlib

    matplotlib.use("Agg")
    from cellpy.collect.rest_plot import plot_first_rest

    frame = pd.DataFrame({"cell": ["a"] * 3, "step_time": [0.0, 1.0, 2.0], "potential": [3.0, 3.1, 3.2]})
    assert plot_first_rest(frame, backend="seaborn") is not None


def test_load_collection_from_directory(cell, tmp_path):
    from cellpy import batch
    from cellpy.collect import collect_summaries, load_collection

    collection = collect_summaries(batch.from_cells([cell]))
    collection.save(tmp_path)
    loaded = load_collection(tmp_path)
    assert loaded.data.shape == collection.data.shape


# -- config / loading hints -----------------------------------------------------
def test_bundled_default_conf_is_not_reported_as_legacy_user_config(caplog):
    from cellpy.config import legacy, loader

    bundled = legacy.bundled_default_file()
    assert legacy.is_bundled_default(bundled)
    loader._LEGACY_CONFIG_WARNED.discard(bundled)
    with caplog.at_level(logging.WARNING, logger="cellpy.config.loader"):
        loader._warn_legacy_config_once(bundled)
    assert "legacy config" not in caplog.text


def test_no_instrument_hint_names_a_loader():
    from cellpy.readers.cellreader import _no_instrument_hint

    assert "biologics_mpr" in _no_instrument_hint("x.mpr", "arbin_res")
    assert "pec_csv" in _no_instrument_hint(["a.csv", "b.csv"], "arbin_res")
    assert "try" not in _no_instrument_hint("x.res", "arbin_res")


def test_get_without_instrument_hints(parameters):
    try:
        cellpy.get(parameters.mpr_file_path)
    except LoaderError as e:
        assert "no instrument= was given" in str(e)
    except CellpyError:
        pass  # the configured default loader may differ; nothing to hint then
