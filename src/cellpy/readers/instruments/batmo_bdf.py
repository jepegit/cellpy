""" batmo outputs in BDF format.

Ported to the loader contract (Stage 6, P3, #1368): `BatmoBdfLoader` is a
configuration-driven `ConfigTxtLoader` (``LOADER`` below) whose `parse`
also runs the BDF decode (hours to seconds, signed current from
``Step Type``, continuous step indices, step time, synthetic data point and
date time).
"""
from typing import Any

import cellpy.config as config

import pandas as pd

from cellpy.parameters.internal_settings import get_headers_normal, headers_normal
from cellpy.readers.instruments.config_txt import ConfigTxtLoader
SUPPORTED_MODELS = {
    "BDF": "batmo_bdf_bdf",
}

class BatmoBdfLoader(ConfigTxtLoader):
    """Loader for BatMo BDF csv files."""

    name = "batmo_bdf"
    instrument = "batmo"
    supported_suffixes = (".csv",)
    supported_models = SUPPORTED_MODELS
    default_model = config.instruments.Batmo.default_model

    #: The decode needs the whole file (continuous step indices, data
    #: points from 1), so there is no incremental read: ``update()`` reloads.
    load_since: Any = None

    def __init__(self, *, keep_passthrough: bool = False, instrument_config: dict | None = None) -> None:
        super().__init__(keep_passthrough=keep_passthrough, instrument_config=instrument_config)
        self._parsed_raw: Any = None
        self._per_step_capacity = True

    def parse(self, source, **kwargs):
        """Vendor stage: the BDF file decoded into a cellpy-named frame (polars)."""
        import polars as pl

        from cellpy.readers.data_structures import Data
        from cellpy.readers.instruments import _post_processors as post_processors

        vendor, params, _ = self._read(source, kwargs)
        vendor, self._per_step_capacity = _from_bdf_spec(vendor)
        self._config_params = params
        data = Data()
        data.raw = vendor
        # rename_headers is what turns "Test Time / h" into test_time, etc.
        data = post_processors.rename_headers(data, params)
        data = self._post_rename_headers(data)
        self._parsed_raw = data.raw
        return pl.from_pandas(data.raw.reset_index(drop=True))

    def declarations(self):
        """Declarations for the frame `parse` made.

        The parsed frame already uses cellpy header names, so the map is
        ``derive_column_maps`` over the identity ``{legacy_attr -> its own
        header name}`` restricted to columns this file produced.
        ``datetime_kind="datetime"`` because the decode builds a real
        datetime from test_time. ``cumulate_capacity_within_cycle`` in the
        configuration marks capacities as ``PER_STEP``.

        Raises:
            LoaderError: before `parse`.
        """
        from cellpycore.units import CellpyUnits

        from cellpy.exceptions import LoaderError
        from cellpy.readers.instruments.config_declarations import derive_column_maps
        from cellpy.readers.instruments.declarations import (
            LoaderDeclarations,
            ResetGranularity,
        )

        if self._parsed_raw is None:
            raise LoaderError("batmo_bdf.declarations() was called before parse().")

        produced = set(self._parsed_raw.columns)
        renaming = {attr: name for attr, name in get_headers_normal().items() if name in produced}
        column_map, passthrough, _ = derive_column_maps(renaming)

        raw_units = {
            key: value for key, value in dict(self._config_params.raw_units).items() if hasattr(CellpyUnits(), key)
        }
        granularity = {
            column: ResetGranularity.PER_STEP
            for column in ("cumulative_charge_capacity", "cumulative_discharge_capacity")
            if self._per_step_capacity and column in column_map.values()
        }
        # Protocol / step-type columns are decode inputs, not measurements;
        # anything else left under a vendor name is dropped too.
        claimed = set(column_map) | set(passthrough)
        dropped = tuple(column for column in self._parsed_raw.columns if column not in claimed)

        return LoaderDeclarations(
            column_map=column_map,
            raw_units=CellpyUnits(**raw_units),
            passthrough=passthrough,
            reset_granularity=granularity,
            dropped=dropped,
            datetime_kind="datetime",
        )

    def load(self, source, *, instrument_config=None, **kwargs):
        """One `LoaderResult` for the test in ``source``."""
        from cellpycore.metadata.models import TestMeta

        from cellpy.exceptions import LoaderError
        from cellpy.readers.instruments.porting import harmonized_result

        if instrument_config is not None and not isinstance(instrument_config, dict):
            raise LoaderError(f"{self.name}: instrument_config must be a dict, got {type(instrument_config).__name__}")
        try:
            vendor = self.parse(source, instrument_config=instrument_config, **kwargs)
        except LoaderError:
            raise
        except Exception as exc:  # noqa: BLE001 - the contract wraps vendor failures
            raise LoaderError(f"{self.name}: could not read {source}: {exc}") from exc
        # The decode's synthetic date time (epoch + test time), as before.
        datetime_col = headers_normal.datetime_txt
        start = None
        if len(self._parsed_raw) and datetime_col in self._parsed_raw.columns:
            start = pd.Timestamp(self._parsed_raw[datetime_col].iloc[0]).isoformat()
        result = harmonized_result(
            self.name,
            source,
            vendor,
            self.declarations(),
            test_meta=TestMeta(start_datetime=start),
            keep_passthrough=self.keep_passthrough,
        )
        return (result,)

    def _post_rename_headers(self, data):
        """Normalize BatMo columns after they have been renamed to cellpy names."""
        data.raw[headers_normal.data_point_txt] = range(1, len(data.raw) + 1)

        test_time_col = headers_normal.test_time_txt
        data.raw[test_time_col] = pd.to_numeric(
            data.raw[test_time_col], errors="coerce"
        )
        data.raw[test_time_col] = data.raw[test_time_col] * 3600.0

        state_col = "Step Type / 1"
        current_col = headers_normal.current_txt
        if state_col in data.raw.columns and current_col in data.raw.columns:
            state = data.raw[state_col].astype(str).str.lower()
            current = pd.to_numeric(data.raw[current_col], errors="coerce").abs()
            data.raw[current_col] = current.where(~state.eq("discharge"), -current)
            data.raw.loc[state.eq("rest"), current_col] = 0.0

        step_index_col = headers_normal.step_index_txt
        cycle_index_col = headers_normal.cycle_index_txt
        if step_index_col in data.raw.columns and cycle_index_col in data.raw.columns:
            group_col = (
                data.raw[cycle_index_col].astype(str)
                + "_"
                + data.raw[step_index_col].astype(str)
            )
            data.raw[step_index_col] = (group_col != group_col.shift()).cumsum()

        step_time_col = headers_normal.step_time_txt
        data.raw[step_time_col] = data.raw[test_time_col] - data.raw.groupby(
            step_index_col
        )[test_time_col].transform("first")

        datetime_col = headers_normal.datetime_txt
        data.raw[datetime_col] = pd.Timestamp("1970-01-01") + pd.to_timedelta(
            data.raw[test_time_col], unit="s"
        )

        return data


#: BDF spec headers (as written by ``CellpyCell.to_bdf``, preferred or
#: machine style) -> the BatMo header this loader's configuration reads.
_BDF_SPEC_TO_BATMO = {
    ("Current / A", "current_ampere"): "Current / A",
    ("Voltage / V", "voltage_volt"): "Voltage / V",
    ("Step Index / 1", "step_index"): "Step Index / 1",
    ("Cycle Count / 1", "cycle_count"): "Cycle Count / 1",
    ("Charging Capacity / Ah", "charging_capacity_ah"): "Charge Capacity / Ah",
    ("Discharging Capacity / Ah", "discharging_capacity_ah"): "Discharge Capacity / Ah",
}


def _from_bdf_spec(frame):
    """Translate a BDF-spec csv (test time in seconds) to the BatMo layout.

    BatMo files give ``Test Time / h`` and per-step capacities. Files that
    follow the BDF spec, such as the ones ``CellpyCell.to_bdf`` writes, give
    ``Test Time / s`` (or ``test_time_second``) and capacities that already
    run over the cycle. Returns ``(frame, per_step_capacity)``.
    """
    if "Test Time / h" in frame.columns:
        return frame, True
    time_column = next((c for c in ("Test Time / s", "test_time_second") if c in frame.columns), None)
    if time_column is None:
        return frame, True
    frame = frame.copy()
    frame["Test Time / h"] = pd.to_numeric(frame.pop(time_column), errors="coerce") / 3600.0
    for names, target in _BDF_SPEC_TO_BATMO.items():
        found = next((name for name in names if name in frame.columns), None)
        if found is not None and found != target:
            frame = frame.rename(columns={found: target})
    return frame, False


LOADER = BatmoBdfLoader
