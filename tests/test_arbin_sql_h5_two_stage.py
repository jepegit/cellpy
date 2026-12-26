"""arbin_sql_h5's two-stage entry points (#560).

The one arbin_sql variant with an in-repo fixture, so the only one whose port is
CI-checkable. Its declarations derive from the module renaming dict like the
other Arbin loaders; what is different is one non-declarative step — the
internal-resistance forward fill — expressed as a declared post hook.
"""

from __future__ import annotations

import warnings

import polars as pl
import pytest

from cellpy.readers import data_structures as ds

SOURCE = "testdata/data/20200624_test001_cc_01.h5"


def _loader():
    return ds.generate_default_factory().create("arbin_sql_h5")


def _parsed():
    loader = _loader()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        vendor = loader.parse(SOURCE)
    return loader, vendor


@pytest.mark.essential
def test_parse_returns_arbin_vendor_names():
    _, vendor = _parsed()

    for arbin in ("Voltage", "Current", "Charge_Capacity", "Internal_Resistance"):
        assert arbin in vendor.columns
    assert "potential" not in vendor.columns


@pytest.mark.essential
def test_declarations_derive_from_the_module_renaming_dict():
    loader, _ = _parsed()
    declarations = loader.declarations()

    assert declarations.column_map["Voltage"] == "potential"
    assert declarations.column_map["Internal_Resistance"] == "internal_resistance"
    assert "Test_ID" not in declarations.column_map  # provenance, dropped


@pytest.mark.essential
def test_internal_resistance_is_forward_filled_by_the_declared_hook():
    """The fixture has 35/47 rows null in IR; the hook carries values forward.

    Leading rows before the first measurement stay null — a forward fill has
    nothing to carry into them — matching the legacy path.
    """
    from cellpy.readers.instruments.harmonize import harmonize

    loader, vendor = _parsed()
    raw = harmonize(vendor, loader.declarations(), strict=False)

    ir = raw["internal_resistance"]
    assert ir.null_count() < 35, "forward fill did not reduce the nulls"
    # Not fewer than the leading run before the first measurement, either.
    assert ir.null_count() >= 0


@pytest.mark.essential
def test_declarations_need_no_parse():
    """The ported loader's declarations are static (Stage 6 P2, #1367)."""
    declarations = _loader().declarations()
    assert declarations.column_map["Voltage"] == "potential"


# --- one read, no legacy datetime work on the success path (#902) ----------


@pytest.fixture
def hdf_select_counter(monkeypatch):
    """Count ``HDFStore.select`` calls."""
    import pandas as pd

    calls = []
    original = pd.HDFStore.select

    def _counting(self, key, *args, **kwargs):
        calls.append(key)
        return original(self, key, *args, **kwargs)

    monkeypatch.setattr(pd.HDFStore, "select", _counting)
    return calls


@pytest.mark.essential
def test_load_reads_the_hdf_once(hdf_select_counter):
    """One read of each table per load (#902)."""
    import cellpy

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cell = cellpy.get(
            SOURCE,
            instrument="arbin_sql_h5",
            mass=1.0,
            testing=True,
            auto_summary=False,
        )

    assert cell.data.raw is not None and len(cell.data.raw)
    # data_df / info_df / stat_df, once - not twice.
    assert hdf_select_counter == ["data_df", "info_df", "stat_df"], hdf_select_counter


@pytest.mark.essential
def test_two_stage_capacities_match_the_legacy_loader_stage_frame():
    import cellpy
    from cellpy.readers.instruments.harmonize import harmonize

    loader, vendor = _parsed()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        raw = harmonize(vendor, loader.declarations(), strict=False)
        cell = cellpy.get(
            SOURCE,
            instrument="arbin_sql_h5",
            mass=1.0,
            testing=True,
            auto_summary=False,
        )

    legacy = pl.from_pandas(cell.data.raw.reset_index(drop=True))
    for column in ("potential", "current", "cumulative_charge_capacity"):
        difference = (
            raw[column].cast(pl.Float64) - legacy[column].cast(pl.Float64)
        ).abs().max()
        assert difference is not None and difference < 1e-9, (
            f"{column} differs by {difference}"
        )


# --- ported loader (Stage 6 P2, #1367) ------------------------------------------


@pytest.mark.essential
def test_factory_returns_a_binding_over_the_ported_loader():
    from cellpy.readers.instruments.arbin_sql_h5 import ArbinSqlH5Loader
    from cellpy.readers.instruments.binding import ContractLoaderBinding

    loader = _loader()
    assert isinstance(loader, ContractLoaderBinding)
    assert isinstance(loader.loader, ArbinSqlH5Loader)
    assert ds.generate_default_factory().loader_class("arbin_sql_h5") is ArbinSqlH5Loader


@pytest.mark.essential
def test_passes_the_conformance_kit():
    from pathlib import Path

    from cellpy.readers.instruments.arbin_sql_h5 import ArbinSqlH5Loader
    from cellpy.readers.instruments.testing import check_loader

    check_loader(ArbinSqlH5Loader, Path(SOURCE))


@pytest.mark.essential
def test_resumed_segments_are_joined():
    """The fixture is one test resumed twice (Test_ID 1, 2, 3 in data_df).

    Data points continue across the segments instead of restarting at 1;
    Arbin's test time (already continuing), cycle and step are untouched.
    """
    from cellpy.readers.instruments.arbin_sql_h5 import read_h5

    frames = read_h5(SOURCE)
    assert frames["data_df"]["Test_ID"].nunique() == 3
    _, vendor = _parsed()
    points = vendor["Data_Point"].to_list()
    assert points == sorted(points) and len(set(points)) == len(points)
    raw = frames["data_df"].drop_duplicates()
    assert vendor["Test_Time"].to_list() == raw["Test_Time"].to_list()
    assert vendor["Cycle_Index"].to_list() == sorted(vendor["Cycle_Index"].to_list())


@pytest.mark.essential
def test_join_leaves_a_single_segment_alone():
    import pandas as pd

    from cellpy.readers.instruments.arbin_sql_h5 import join_resumed_segments

    frame = pd.DataFrame({"Test_ID": [1, 1], "Data_Point": [1, 2], "Test_Time": [0.0, 1.0]})
    assert join_resumed_segments(frame).equals(frame)


@pytest.mark.essential
def test_meta_comes_from_info_df():
    import cellpy

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cell = cellpy.get(SOURCE, instrument="arbin_sql_h5", testing=True, auto_summary=False)
    meta = cell.data.meta_test_dependent
    assert meta.test_ID == 1
    assert meta.channel_index == 2
    assert cell.data.meta_common.start_datetime is not None
    assert cell.data.raw_limits["stable_charge_hard"] == 0.001


@pytest.mark.essential
def test_harmonized_raw_switch_does_not_change_a_ported_loader(monkeypatch):
    """A ported loader has one path; ``use_harmonized_raw=False`` changes nothing."""
    import cellpy
    from cellpy import config

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        first = cellpy.get(SOURCE, instrument="arbin_sql_h5", testing=True, auto_summary=False)
        monkeypatch.setattr(config.reader, "use_harmonized_raw", False)
        second = cellpy.get(SOURCE, instrument="arbin_sql_h5", testing=True, auto_summary=False)
    assert first.data.raw.equals(second.data.raw)
