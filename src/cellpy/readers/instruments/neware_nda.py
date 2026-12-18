import dataclasses
import logging
import re
from datetime import datetime, timezone
from typing import Iterable
import pandas as pd
import pathlib

from cellpy.readers.instruments.base import BaseLoader
from cellpy import prms
from cellpy.parameters.internal_settings import HeaderDict, get_headers_normal
from cellpy.readers.data_structures import Data
import cellpy.config as config

logger = logging.getLogger(__name__)

headers_normal = get_headers_normal()

"""Neware NDA (or NDAX) data"""


DEBUG_MODE = config.reader.diagnostics  # not used
ALLOW_MULTI_TEST_FILE = prms._allow_multi_test_file  # not used
DATE_TIME_FORMAT = prms._date_time_format  # not used
USE_LOCAL_FASTNDA = prms._use_local_fastnda
CUSTOM_AUX_MAPPING = {
    102: "aux_102",
    # 103: "temperature_degC",
    103: "aux_103",
    335: "temperature_setpoint_degC",
    345: "humidity_%",
    1122: "my_custom_channel",  # your addition
}


CHARGE_DISCHARGE_CAP_COLUMNS: dict[str, str] = {"charge": "charge_capacity_mAh", "discharge": "discharge_capacity_mAh"}
CHARGE_DISCHARGE_ENERGY_COLUMNS: dict[str, str] = {"charge": "charge_energy_mWh", "discharge": "discharge_energy_mWh"}
CHARGE_DISCHARGE_POWER_COLUMNS: dict[str, str] = {"charge": "charge_power_mW", "discharge": "discharge_power_mW"}
FASTNDA_CHARGE_COLUMN = "capacity_mAh"
FASTNDA_ENERGY_COLUMN = "energy_mWh"
FASTNDA_POWER_COLUMN = "power_mW"
FASTNDA_CYCLE_COLUMN = "cycle_count"
FASTNDA_STEP_COUNT_COLUMN = "step_count"

FASTNDA_CHARGE_ID = "_Chg"
FASTNDA_DISCHARGE_ID = "_DChg"

normal_headers_renaming_dict = {
    "test_id_txt": "Test_ID",
    "data_point_txt": "index",
    "datetime_txt": "unix_time_s",
    "test_time_txt": "total_time_s",
    "step_time_txt": "step_time_s",
    "cycle_index_txt": FASTNDA_CYCLE_COLUMN,
    "step_index_txt": headers_normal.step_index_txt,
    "current_txt": "current_mA",
    "voltage_txt": "voltage_V",
    # "charge_power_txt": CHARGE_DISCHARGE_POWER_COLUMNS["charge"],  # not available yet
    # "discharge_power_txt": CHARGE_DISCHARGE_POWER_COLUMNS["discharge"],  # not available yet
    "charge_capacity_txt": CHARGE_DISCHARGE_CAP_COLUMNS["charge"],
    "discharge_capacity_txt": CHARGE_DISCHARGE_CAP_COLUMNS["discharge"],
    "charge_energy_txt": CHARGE_DISCHARGE_ENERGY_COLUMNS["charge"],
    "discharge_energy_txt": CHARGE_DISCHARGE_ENERGY_COLUMNS["discharge"],
    "internal_resistance_txt": "internal_resistance_mOhm",
}

# Longest suffix first so ``_mAh`` is not read as ``_mA``.
# ``mOhm`` is not pint-parsable; the Neware txt configs use ``mohm``.
_FASTNDA_UNIT_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("_mAh", "mAh"),
    ("_mWh", "mWh"),
    ("_mOhm", "mohm"),
    ("_mA", "mA"),
    ("_V", "V"),
)

# Header key -> CellpyUnits field. Charge and discharge must share a suffix.
_HEADER_TO_UNIT_PROPERTY: dict[str, str] = {
    "current_txt": "current",
    "voltage_txt": "voltage",
    "charge_capacity_txt": "charge",
    "discharge_capacity_txt": "charge",
    "charge_energy_txt": "energy",
    "discharge_energy_txt": "energy",
    "internal_resistance_txt": "resistance",
}


#: fastnda names aux channels ``aux<channel id>_<name>`` (``AUX_CHL_MAP`` in
#: ``local_fastnda/dicts.py``), e.g. ``aux1_temperature_cell_degC``.
_FASTNDA_AUX_COLUMN = re.compile(r"^aux(?P<channel>\d+)_(?P<name>.+)$")

#: fastnda aux name -> harmonized ``aux_<quantity>_<name>`` (#1184). Only the
#: unsuffixed ``aux_temperature_cell`` is the cell signal; the
#: ``temperature_cell_*`` summary columns are defined off that column alone.
#: The single-cell voltage is its own aux column, never ``potential``.
_FASTNDA_AUX_TARGETS: dict[str, str] = {
    "temperature_cell_degC": "aux_temperature_cell",
    "temperature_CPU_degC": "aux_temperature_cpu",
    "single_cell_voltage_V": "aux_potential_single_cell",
}


def aux_map_from_fastnda_columns(columns: Iterable[str]) -> dict[str, str]:
    """Build ``aux_map`` for the fastnda aux columns in ``columns``.

    The first channel of each kind (lowest channel id) gets the plain name,
    e.g. ``aux1_temperature_cell_degC`` -> ``aux_temperature_cell``. A second
    cell probe is named from its vendor channel id, Arbin style
    (``aux2_temperature_cell_degC`` -> ``aux_temperature_2``), so it does not
    feed the cell signal. Further CPU-temperature or single-cell-voltage
    channels get the channel id as a suffix. Aux names not listed in
    ``_FASTNDA_AUX_TARGETS`` are left out, and files without aux columns give
    an empty map.

    Args:
        columns: the column names of the parsed fastnda frame.

    Returns:
        ``fastnda column -> aux_<quantity>_<name>``.
    """
    channels_by_name: dict[str, list[tuple[int, str]]] = {}
    for column in columns:
        match = _FASTNDA_AUX_COLUMN.match(column)
        if match is None or match["name"] not in _FASTNDA_AUX_TARGETS:
            continue
        channels_by_name.setdefault(match["name"], []).append((int(match["channel"]), column))

    aux_map: dict[str, str] = {}
    for name, channels in channels_by_name.items():
        target = _FASTNDA_AUX_TARGETS[name]
        for position, (channel, column) in enumerate(sorted(channels)):
            if position == 0:
                aux_map[column] = target
            elif name == "temperature_cell_degC":
                aux_map[column] = f"aux_temperature_{channel}"
            else:
                aux_map[column] = f"{target}_{channel}"
    return aux_map


def _pint_unit_from_fastnda_column(name: str) -> str | None:
    """Return the pint unit baked into a fastnda column name, if known."""
    for suffix, unit in _FASTNDA_UNIT_SUFFIXES:
        if name.endswith(suffix):
            return unit
    return None


def units_from_fastnda_columns(renaming: dict[str, str]) -> dict[str, str]:
    """Build raw-unit strings from the fastnda column names in ``renaming``.

    ``mass`` is not in the frame. It stays ``g`` so a journal mass that is
    correct for Arbin stays correct here. ``nominal_capacity`` is left unset
    so the merge default ``mAh/g`` applies.

    Args:
        renaming: ``legacy header key -> fastnda column name``.

    Returns:
        Unit strings for the properties named by those columns, plus ``mass``.

    Raises:
        ValueError: A mapped column has no known unit suffix, or charge and
            discharge (or the two energy columns) disagree.
    """
    raw_units = {"mass": "g"}
    seen: dict[str, str] = {}
    for header_key, prop in _HEADER_TO_UNIT_PROPERTY.items():
        column = renaming[header_key]
        unit = _pint_unit_from_fastnda_column(column)
        if unit is None:
            raise ValueError(f"{column!r} ({header_key}) has no known fastnda unit suffix")
        previous = seen.get(prop)
        if previous is not None and previous != unit:
            raise ValueError(f"{prop} columns disagree: {previous!r} vs {unit!r} ({column})")
        seen[prop] = unit
        raw_units[prop] = unit
    return raw_units


def split_to_charge_discharge(
    df,
    original_col=FASTNDA_CHARGE_COLUMN,
    new_cols=CHARGE_DISCHARGE_CAP_COLUMNS,
    cycle_col=FASTNDA_CYCLE_COLUMN,
    fillna_zero=False,
    cumulate=False,
):
    """Create charge and discharge columns from the original capacity column.

    fastnda's capacity and energy counters restart at 0 at every step. With
    ``cumulate=True`` the two new columns are made cumulative within each
    cycle with the shared `cumulate_per_step` helper (#1290, #1293), so a
    cycle with several charge or discharge steps (pulses, DCIR, a
    SOC-setting charge) gets its full total on the summary.

    Args:
        df: DataFrame containing the original data (with original column names).
        original_col: The original column name containing the capacity data.
        new_cols: A dictionary containing the new column names for charge and discharge.
        cycle_col: The column name containing the cycle number.
        fillna_zero: If True, fill NaN values with 0.0.
        cumulate: If True, sum the per-step counter into cycle totals. Use it
            for capacity and energy, not for power.
    """
    if original_col not in df.columns:
        logger.debug(f"Original column {original_col} not found in dataframe")
        return df

    df.rename(columns={original_col: "_cap"}, inplace=True)
    charge_rows = df.step_type.str.contains(FASTNDA_CHARGE_ID)
    discharge_rows = df.step_type.str.contains(FASTNDA_DISCHARGE_ID)
    df.loc[charge_rows, new_cols["charge"]] = df.loc[charge_rows, "_cap"]
    df.loc[discharge_rows, new_cols["discharge"]] = -df.loc[discharge_rows, "_cap"]
    df.rename(columns={"_cap": original_col}, inplace=True)
    cols = [new_cols["charge"], new_cols["discharge"]]
    df[cols] = df.groupby(cycle_col, sort=False)[cols].ffill()
    if fillna_zero:
        df[cols] = df[cols].fillna(0.0)
    if cumulate:
        from cellpy.readers.instruments.step_counters import cumulate_per_step

        # step_count is fastnda's running step counter; step_index can repeat
        # inside a loop. Rests now hold the previous value (forward fill),
        # which the helper counts as nothing.
        step_col = FASTNDA_STEP_COUNT_COLUMN if FASTNDA_STEP_COUNT_COLUMN in df.columns else "step_index"
        cycles = df[cycle_col].to_numpy()
        steps = df[step_col].to_numpy()
        for col in cols:
            df[col] = cumulate_per_step(df[col].to_numpy(), cycles, steps)
    return df

def unix_time_s_to_datetime(unix_time_s: float | pd.Series, utc: bool = True) -> datetime | pd.Series:
    """Convert Unix time in seconds (e.g. Neware/fastnda unix_time_s) to datetime.

    Args:
        unix_time_s: Seconds since Unix epoch (scalar or pandas Series).
        utc: If True, return timezone-aware UTC; if False, return naive local time.

    Returns:
        datetime (or Series of datetime) for the given Unix timestamp(s).
    """
    if isinstance(unix_time_s, pd.Series):
        out = pd.to_datetime(unix_time_s.astype(float), unit="s")
        if utc:
            out = out.dt.tz_localize("UTC")
        return out
    t = float(unix_time_s)
    if utc:
        return datetime.fromtimestamp(t, tz=timezone.utc)
    return datetime.fromtimestamp(t)


class DataLoader(BaseLoader):
    """Class for loading data from Neware NDA files using the `fastnda` library."""

    instrument_name = "neware_nda"
    raw_ext = "nda*"

    # override this if needed
    def __init__(self, *args, **kwargs):
        self.fastnda_headers_normal = (
            self.get_headers_normal()
        )  # the column headers defined by fastnda
        self.cellpy_headers_normal = (
            get_headers_normal()
        )  # the column headers defined by cellpy

    @staticmethod
    def get_headers_normal():
        """Defines the so-called normal column headings"""
        # covered by cellpy at the moment
        return get_headers_normal()

    @staticmethod
    def get_headers_aux(df):
        """Defines the so-called auxiliary table column headings"""
        headers = HeaderDict()
        for col in df.columns:
            if col.startswith("Aux_"):
                ncol = col.replace("/", "_")
                ncol = "".join(ncol.split("(")[0])
                headers[col] = ncol.lower()

        return headers

    @staticmethod
    def get_raw_units():
        """Raw units taken from the fastnda column-name suffixes.

        The ``.ndax`` file does not store a unit string. After decoding, the
        frame columns are named ``current_mA``, ``*_mAh``, and so on.
        """
        return units_from_fastnda_columns(normal_headers_renaming_dict)

    @staticmethod
    def get_raw_limits():
        """returns a dictionary with resolution limits"""
        raw_limits = dict()
        raw_limits["current_hard"] = 0.000_000_000_000_1
        raw_limits["current_soft"] = 0.000_01
        raw_limits["stable_current_hard"] = 2.0
        raw_limits["stable_current_soft"] = 4.0
        raw_limits["stable_voltage_hard"] = 2.0
        raw_limits["stable_voltage_soft"] = 4.0
        raw_limits["stable_charge_hard"] = 0.001
        raw_limits["stable_charge_soft"] = 5.0
        raw_limits["ir_change"] = 0.00001
        return raw_limits

    def parse(self, source, **kwargs):
        """Vendor stage: read the nda/ndax file into a fastnda-named frame.

        Taps the same ``_run_fastnda`` read as `loader` — including its
        charge/discharge split of the signed capacity/energy/power columns, which
        is vendor decoding rather than a declarative rename — and stops before
        ``_post_process`` (the rename, the Unix-time datetime conversion). The
        ``drop_duplicates`` is vendor cleanup, kept here as in the legacy path.

        Needs the ``fastnda`` backend and an ``.nda*`` file, neither shipped as an
        in-repo fixture, so the port is exercised at the declaration level. The
        ``unix_time_s`` column is Unix epoch seconds (``datetime_kind`` =
        ``"epoch_seconds"``), decoded as absolute UTC, which is what the legacy
        ``unix_time_s_to_datetime(..., utc=True)`` also produces.
        """
        import polars as pl
        from pathlib import Path

        self.name = source if isinstance(source, Path) else Path(source)
        self.copy_to_temporary()
        raw_data = self._run_fastnda().drop_duplicates()
        # Remember the vendor columns so declarations() can build aux_map.
        self._parsed_vendor_columns = tuple(raw_data.columns)
        self._parsed = True
        return pl.from_pandas(raw_data.reset_index(drop=True))

    def declarations(self):
        """Declarations for Neware nda/ndax via fastnda.

        ``datetime_kind="epoch_seconds"`` — the vendor ``unix_time_s`` is float
        seconds since the Unix epoch.

        Aux channels fastnda decodes (cell temperature, CPU temperature,
        single-cell voltage) are declared via ``aux_map`` so ``harmonize()``
        keeps them instead of warn-and-dropping them (#1184); see
        `aux_map_from_fastnda_columns`.
        """
        from cellpy.readers.instruments.config_declarations import (
            declarations_from_renaming,
        )

        declarations = declarations_from_renaming(
            self.get_raw_units(),
            normal_headers_renaming_dict,
            "epoch_seconds",
            getattr(self, "_parsed", False),
            "neware_nda",
        )
        aux_map = aux_map_from_fastnda_columns(getattr(self, "_parsed_vendor_columns", ()))
        if not aux_map:
            return declarations
        return dataclasses.replace(declarations, aux_map=aux_map)

    # TODO: rename this (for all instruments) to e.g. load
    # TODO: implement more options (bad_cycles, ...)
    def loader(self, name, **kwargs):
        """returns a Data object with loaded data.

        Loads data from Neware NDA (or NDAX) file using the `fastnda` library.

        Args:
            name (str): name of the file

        Returns:
            data object
        """
        # self.name = name
        # self.copy_to_temporary()
        raw_data = self._run_fastnda()
        data = Data()

        # # some metadata is available in the info_df part of the h5 file
        # data.loaded_from = self.name
        # data.channel_index = data_dfs["info_df"]["IV_Ch_ID"].iloc[0]
        # data.test_ID = data_dfs["info_df"]["Test_ID"].iloc[0]
        # data.test_name = self.name.name
        # data.creator = None
        # data.schedule_file_name = data_dfs["info_df"]["Schedule_File_Name"].iloc[0]
        # # TODO: convert to datetime (note that this seems to be set also in the postprocessing)
        # data.start_datetime = data_dfs["info_df"]["First_Start_DateTime"].iloc[0]
        # data.mass = data_dfs["info_df"]["SpecificMASS"].iloc[0]
        # data.nom_cap = data_dfs["info_df"]["SpecificCapacity"].iloc[0]

        # Generating a FileID project:
        self.generate_fid()
        data.raw_data_files.append(self.fid)

        data.raw = raw_data
        data.raw_data_files_length.append(len(raw_data))
        data.summary = (
            pd.DataFrame()
        )  # creating an empty frame - loading summary is not implemented yet
        data = self._post_process(data)
        data = self.identify_last_data_point(data)
        return data

    def _post_process(self, data):
        set_index = False
        rename_headers = True
        split_capacity = True
        set_dtypes = True
        fix_duplicated_rows = True

        if fix_duplicated_rows:
            data.raw = data.raw.drop_duplicates()

        if split_capacity:
            logger.debug("splitting capacity is not implemented yet")

        if rename_headers:
            columns = {}
            for key in normal_headers_renaming_dict:
                old_header = normal_headers_renaming_dict[key]
                new_header = self.cellpy_headers_normal[key]
                columns[old_header] = new_header

            data.raw.rename(index=str, columns=columns, inplace=True)
            new_aux_headers = self.get_headers_aux(data.raw)
            data.raw.rename(index=str, columns=new_aux_headers, inplace=True)

        if set_dtypes:
            logger.debug("setting data types")
            # test_time_txt = self.cellpy_headers_normal.test_time_txt
            # step_time_txt = self.cellpy_headers_normal.step_time_txt
            date_time_txt = self.cellpy_headers_normal.datetime_txt
            logger.debug("converting to datetime format")
            try:
                # data.raw[test_time_txt] = pd.to_timedelta(data.raw[test_time_txt])  # cellpy is not ready for this
                # data.raw[step_time_txt] = pd.to_timedelta(data.raw[step_time_txt])  # cellpy is not ready for this
                data.raw[date_time_txt] = unix_time_s_to_datetime(
                    data.raw[date_time_txt], utc=True
                )

            except ValueError:
                logger.debug("could not convert to datetime format")

        if set_index:
            hdr_data_point = self.cellpy_headers_normal.data_point_txt
            if data.raw.index.name != hdr_data_point:
                data.raw = data.raw.set_index(
                    hdr_data_point, drop=False
                )  # TODO: check if this is standard


        hdr_date_time = self.cellpy_headers_normal.datetime_txt
        start = data.raw[hdr_date_time].iat[0]
        # TODO: convert to datetime:
        data.start_datetime = start

        return data

    def _run_fastnda(self, **kwargs):
        if USE_LOCAL_FASTNDA:
            from cellpy.libs import local_fastnda as fnda
        else:
            try:
                if CUSTOM_AUX_MAPPING is not None:
                    from types import MappingProxyType
                    import fastnda.ndax as _ndax
                    _ndax.AUX_CHL_MAP = MappingProxyType(CUSTOM_AUX_MAPPING)
                import fastnda as fnda
            except ImportError:
                raise ImportError("fastnda is not installed. Please install it using `pip install fastnda`.")

        file_name = self.temp_file_path
        file_name = pathlib.Path(file_name)

        raw_data = fnda.read(file_name, **kwargs)
        raw_data = raw_data.to_pandas()
        raw_data = split_to_charge_discharge(
            raw_data,
            original_col=FASTNDA_CHARGE_COLUMN,
            new_cols=CHARGE_DISCHARGE_CAP_COLUMNS,
            cycle_col=FASTNDA_CYCLE_COLUMN,
            fillna_zero=True,
            cumulate=True,
        )
        raw_data = split_to_charge_discharge(
            raw_data,
            original_col=FASTNDA_ENERGY_COLUMN,
            new_cols=CHARGE_DISCHARGE_ENERGY_COLUMNS,
            cycle_col=FASTNDA_CYCLE_COLUMN,
            fillna_zero=True,
            cumulate=True,
        )
        raw_data = split_to_charge_discharge(raw_data, original_col=FASTNDA_POWER_COLUMN, new_cols=CHARGE_DISCHARGE_POWER_COLUMNS, cycle_col=FASTNDA_CYCLE_COLUMN, fillna_zero=True)

        if not USE_LOCAL_FASTNDA:
            raw_data = _process_fastnda_data(raw_data)
        return raw_data


def _process_fastnda_data(raw_data):
    print("PROCESSING FASTNDA DATA FROM NON-LOCALFASTNDA LIBRARY".center(100, "="))
    print(".... not needed yet (still in sync)?")
    return raw_data
