"""neware_nda's two-stage declarations (#560).

The real fastnda-based Neware loader (the parked zombie is ``ext_nda_reader``).
It needs the ``fastnda`` backend and an ``.nda*`` file, neither of which is an
in-repo fixture, so — like the fixture-less Arbin variants — it is checked at
the declaration level: vendor→native mapping, ``Test_ID`` dropped as provenance,
and ``datetime_kind="epoch_seconds"`` for its ``unix_time_s`` column.

The aux-channel mapping (#1184) is also checked end to end on the in-repo
BTS85 ``.ndax`` (``testdata/data``), which carries cell temperature.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cellpy.exceptions import LoaderError
from cellpy.parameters.internal_settings import merge_raw_units
from cellpy.readers.instruments import neware_nda

_LOCAL_NDAX = (
    Path(__file__).resolve().parents[1] / "local" / "data" / "20261013_nor110_04_fcnmp_cyc_20261013151333.ndax"
)


def _declarations():
    """declarations() needs only the static renaming dict, not parsed data (which
    would require fastnda), so we set the parsed flag directly."""
    loader = neware_nda.DataLoader()
    loader._parsed = True
    return loader.declarations()


@pytest.mark.essential
def test_declarations_map_fastnda_columns_to_native():
    column_map = _declarations().column_map
    assert column_map["voltage_V"] == "potential"
    assert column_map["current_mA"] == "current"
    assert column_map["charge_capacity_mAh"] == "cumulative_charge_capacity"
    assert column_map["discharge_capacity_mAh"] == "cumulative_discharge_capacity"
    assert column_map["internal_resistance_mOhm"] == "internal_resistance"


@pytest.mark.essential
def test_test_id_is_dropped_as_provenance():
    assert "Test_ID" not in _declarations().column_map


@pytest.mark.essential
def test_unix_time_is_declared_epoch_seconds():
    declarations = _declarations()
    assert declarations.datetime_kind == "epoch_seconds"
    # unix_time_s is kept as the date_time passthrough for harmonize to parse.
    assert declarations.passthrough.get("unix_time_s") == "date_time"


@pytest.mark.essential
def test_declarations_before_parse_raises():
    loader = neware_nda.DataLoader()
    with pytest.raises(LoaderError, match="before parse"):
        loader.declarations()


@pytest.mark.essential
def test_raw_units_follow_fastnda_column_suffixes():
    units = merge_raw_units(neware_nda.DataLoader.get_raw_units())
    assert units.current == "mA"
    assert units.charge == "mAh"
    assert units.energy == "mWh"
    assert units.resistance == "mohm"
    assert units.voltage == "V"
    assert units.mass == "g"
    assert units.nominal_capacity == "mAh/g"
    assert _declarations().raw_units.current == "mA"
    assert _declarations().raw_units.charge == "mAh"


@pytest.mark.essential
def test_charge_and_discharge_unit_suffixes_must_agree(monkeypatch):
    renaming = dict(neware_nda.normal_headers_renaming_dict)
    renaming["discharge_capacity_txt"] = "discharge_capacity_mWh"
    monkeypatch.setattr(neware_nda, "normal_headers_renaming_dict", renaming)
    with pytest.raises(ValueError, match="charge columns disagree"):
        neware_nda.DataLoader.get_raw_units()


@pytest.mark.skipif(not _LOCAL_NDAX.is_file(), reason="gitignored local ndax is absent")
def test_local_ndax_current_and_capacity_stay_in_milli_units():
    from cellpy import get

    cell = get(str(_LOCAL_NDAX), instrument="neware_nda", mass=1.0)
    raw = cell.data.raw
    assert cell.data.raw_units.current == "mA"
    assert cell.data.raw_units.charge == "mAh"
    assert abs(raw["current"]).max() == pytest.approx(65.7, abs=0.05)
    assert raw["cumulative_discharge_capacity"].max() == pytest.approx(933.6, rel=0.01)


_BTS85_AUX_COLUMNS = (
    "aux1_temperature_CPU_degC",
    "aux1_single_cell_voltage_V",
    "aux1_temperature_cell_degC",
)


@pytest.mark.essential
def test_aux_map_maps_fastnda_aux_channels():
    mapping = neware_nda.aux_map_from_fastnda_columns(("voltage_V", *_BTS85_AUX_COLUMNS))
    assert mapping == {
        "aux1_temperature_CPU_degC": "aux_temperature_cpu",
        "aux1_single_cell_voltage_V": "aux_potential_single_cell",
        "aux1_temperature_cell_degC": "aux_temperature_cell",
    }


@pytest.mark.essential
def test_second_cell_probe_is_named_from_its_channel_id():
    mapping = neware_nda.aux_map_from_fastnda_columns(("aux2_temperature_cell_degC", "aux1_temperature_cell_degC"))
    assert mapping["aux1_temperature_cell_degC"] == "aux_temperature_cell"
    assert mapping["aux2_temperature_cell_degC"] == "aux_temperature_2"


@pytest.mark.essential
def test_unknown_aux_names_are_not_mapped():
    columns = ("aux1_humidity_%", "aux1_temperature_setpoint_degC", "current_mA")
    assert neware_nda.aux_map_from_fastnda_columns(columns) == {}


@pytest.mark.essential
def test_declarations_without_aux_columns_are_unchanged():
    assert dict(_declarations().aux_map) == {}


@pytest.mark.essential
def test_declarations_declare_aux_channels_found_by_parse():
    loader = neware_nda.DataLoader()
    loader._parsed = True
    loader._parsed_vendor_columns = ("voltage_V", "current_mA", *_BTS85_AUX_COLUMNS)
    declarations = loader.declarations()
    assert declarations.aux_map["aux1_temperature_cell_degC"] == "aux_temperature_cell"
    assert declarations.aux_map["aux1_temperature_CPU_degC"] == "aux_temperature_cpu"
    assert declarations.aux_map["aux1_single_cell_voltage_V"] == "aux_potential_single_cell"
    # The single-cell voltage must not take over the cell potential.
    assert declarations.column_map["voltage_V"] == "potential"
    assert "potential" not in declarations.aux_map.values()
    assert not set(declarations.aux_map) & set(declarations.dropped)


def test_bts85_ndax_keeps_cell_temperature(parameters, caplog):
    import logging

    from cellpy import get
    from cellpy.utils.plotutils import raw_plot

    with caplog.at_level(logging.WARNING):
        cell = get(parameters.nw_nda_file_path, instrument="neware_nda", mass=2.08, testing=True)
    raw = cell.data.raw
    assert raw["aux_temperature_cell"].between(25.0, 28.0).all()
    assert raw["aux_temperature_cpu"].between(24.0, 27.0).all()
    assert "aux_potential_single_cell" in raw.columns
    dropped_warnings = [r.getMessage() for r in caplog.records if "does not recognise" in r.getMessage()]
    assert not any(column in message for column in _BTS85_AUX_COLUMNS for message in dropped_warnings)
    assert raw_plot(cell, y="aux_temperature_cell", backend="matplotlib") is not None


def _split_frame():
    """Two charge steps and a rest in one cycle, counters reset per step."""
    import pandas as pd

    return pd.DataFrame(
        {
            "cycle_count": [1] * 7,
            "step_count": [1, 1, 2, 2, 3, 3, 3],
            "step_type": ["CC_Chg", "CC_Chg", "Rest", "Rest", "CC_Chg", "CC_Chg", "CC_Chg"],
            "capacity_mAh": [0.0, 860.0, 0.0, 0.0, 0.0, 7.0, 14.3],
        }
    )


def test_split_cumulates_per_step_counters_within_the_cycle():
    """#1293: a SOC-setting charge plus a pulse sums to 874.3, not 14.3."""
    out = neware_nda.split_to_charge_discharge(_split_frame(), fillna_zero=True, cumulate=True)
    charge = out[neware_nda.CHARGE_DISCHARGE_CAP_COLUMNS["charge"]].to_list()
    assert charge == pytest.approx([0.0, 860.0, 860.0, 860.0, 860.0, 867.0, 874.3])
    assert out[neware_nda.CHARGE_DISCHARGE_CAP_COLUMNS["discharge"]].to_list() == [0.0] * 7


def test_split_without_cumulate_keeps_the_raw_counter():
    out = neware_nda.split_to_charge_discharge(_split_frame(), fillna_zero=True)
    assert out[neware_nda.CHARGE_DISCHARGE_CAP_COLUMNS["charge"]].iloc[-1] == pytest.approx(14.3)


@pytest.mark.essential
@pytest.mark.parametrize("harmonized", [True, False], ids=["harmonized", "legacy"])
def test_ndax_cycle_totals_are_the_sum_of_their_steps(parameters, monkeypatch, harmonized):
    """#1293: cycle 1 of the test .ndax has four charge steps (1418.76 mAh).

    Pins the counter behaviour on both load paths so a later loader change
    cannot revert it silently.
    """
    import warnings

    import cellpy
    import cellpy.config as config
    from cellpy.readers.instruments.harmonize import ResetGranularityWarning

    monkeypatch.setattr(config.reader, "use_harmonized_raw", harmonized)
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResetGranularityWarning)
        c = cellpy.get(parameters.nw_nda_file_path, instrument="neware_nda")
    steps = c.data.steps
    first = steps[steps["cycle_num"] == 1]
    charge_steps = first[first["step_type"] == "charge"]
    summary = c.data.summary.reset_index(drop=True)

    # The steps' own deltas (last - first) add up to the cycle total.
    deltas = (charge_steps["charge_capacity_last"] - charge_steps["charge_capacity_first"]).sum()
    assert deltas == pytest.approx(1418.757, abs=0.01)
    assert summary["charge_capacity"].iloc[0] == pytest.approx(1418.757, abs=0.01)
    raw = c.data.raw
    cycle_one = raw["cycle_num"] == 1
    for column in ("cumulative_charge_capacity", "cumulative_charge_energy"):
        assert raw.loc[cycle_one, column].is_monotonic_increasing, column
