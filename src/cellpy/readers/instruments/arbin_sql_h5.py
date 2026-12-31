"""Arbin MS SQL Server exported h5 data.

Ported to the loader contract (Stage 6, P2, #1367): `ArbinSqlH5Loader` is a
plain `InstrumentLoader` (``LOADER`` below), with no cellpy 1 base class.

The export can hold one test that was stopped and resumed: each resume gets a
new ``Test_ID`` in the data table (``info_df`` still lists one test), and
``Data_Point`` restarts at 1. `load` joins the segments into one test with
continuing data points, and puts rows that are out of order in the export in
order. ``Test_Time``, cycle and step numbers stay as Arbin recorded them (Arbin
already carries the test time on across a resume). Tests that ran at the same
time cannot be one resumed test; they are joined all the same, with a warning.
"""
import cellpy.config as config

import datetime
import logging
import pathlib
import warnings

import pandas as pd

from cellpy.readers.instruments import _settings
from cellpy.readers.instruments.harmonize import OverlappingTestsWarning
from pathlib import Path

logger = logging.getLogger(__name__)

DEBUG_MODE = config.reader.diagnostics  # not used
ALLOW_MULTI_TEST_FILE = False  # not used

normal_headers_renaming_dict = {
    "test_id_txt": "Test_ID",
    "data_point_txt": "Data_Point",
    "datetime_txt": "Date_Time",
    "test_time_txt": "Test_Time",
    "step_time_txt": "Step_Time",
    "cycle_index_txt": "Cycle_Index",
    "step_index_txt": "Step_Index",
    "current_txt": "Current",
    "voltage_txt": "Voltage",
    "power_txt": "Power",
    "charge_capacity_txt": "Charge_Capacity",
    "discharge_capacity_txt": "Discharge_Capacity",
    "charge_energy_txt": "Charge_Energy",
    "discharge_energy_txt": "Discharge_Energy",
    "internal_resistance_txt": "Internal_Resistance",
    "ref_voltage_txt": "Aux_Voltage_1",
}


def from_arbin_to_datetime(n):
    if not isinstance(n, str):
        # int, numpy.int64, ... - the export stores 100 ns ticks as integers
        n = str(int(n))
    ms_component = n[-7:]
    date_time_component = n[:-7]
    temp = f"{date_time_component}.{ms_component}"
    datetime_object = datetime.datetime.fromtimestamp(float(temp))
    time_in_str = datetime_object.strftime(_settings.date_time_format())
    return time_in_str


RAW_UNITS = {
    "current": "A",
    "charge": "Ah",
    "mass": "g",
    "voltage": "V",
    "nominal_capacity": "Ah/g",
}

RAW_LIMITS = {
    "current_hard": 0.000_000_000_000_1,
    "current_soft": 0.000_01,
    "stable_current_hard": 2.0,
    "stable_current_soft": 4.0,
    "stable_voltage_hard": 2.0,
    "stable_voltage_soft": 4.0,
    "stable_charge_hard": 0.001,
    "stable_charge_soft": 5.0,
    "ir_change": 0.00001,
}

_TEST_ID = normal_headers_renaming_dict["test_id_txt"]
_DATA_POINT = normal_headers_renaming_dict["data_point_txt"]
_DATE_TIME = normal_headers_renaming_dict["datetime_txt"]
_CYCLE = normal_headers_renaming_dict["cycle_index_txt"]

#: The overlap warning lists at most this many pairs of tests.
MAX_LISTED_OVERLAPS = 5


def read_h5(path) -> dict:
    """The ``data_df``, ``info_df`` and ``stat_df`` tables of an export."""
    frames = {}
    with pd.HDFStore(pathlib.Path(path), mode="r") as h5_file:
        for key in ("data_df", "info_df", "stat_df"):
            frames[key] = h5_file.select(key)
    return frames


def join_resumed_segments(data_df: pd.DataFrame) -> pd.DataFrame:
    """One frame, in time order, for a test that was resumed (a new ``Test_ID`` per segment).

    Rows are de-duplicated (the export repeats rows) and put in order: some
    exports have a block of rows in the wrong place, and the jump back would
    look like a counter that restarts. For every segment after the first,
    ``Data_Point`` continues from the previous segment instead of restarting at
    1. Nothing else changes: Arbin's ``Test_Time`` already carries on across a
    resume, and cycle and step numbers are left alone.

    Warns (`OverlappingTestsWarning`) if the segments overlap in time.
    """
    frame = data_df.drop_duplicates().reset_index(drop=True)
    segments = [_in_order(part) for _, part in frame.groupby(_TEST_ID, sort=False)]
    if len(segments) < 2:
        return segments[0].reset_index(drop=True) if segments else frame
    segments.sort(key=lambda part: part[_DATE_TIME].min())
    _warn_about_overlaps(segments)
    parts = []
    last_point = 0
    for part in segments:
        part = part.assign(**{_DATA_POINT: part[_DATA_POINT] + last_point})
        last_point = int(part[_DATA_POINT].max())
        parts.append(part)
    logger.info(f"joined {len(segments)} resumed segments (Test_ID {[part[_TEST_ID].iloc[0] for part in parts]})")
    return pd.concat(parts, ignore_index=True)


def _in_order(segment: pd.DataFrame) -> pd.DataFrame:
    """The rows of one ``Test_ID`` in the order they were measured.

    ``Data_Point`` gives the order. If it repeats, it started again inside the
    segment, and sorting on it would mix the two parts. The time then decides,
    and the points are renumbered, because the summary reads the row with the
    highest number in each cycle.
    """
    points = segment[_DATA_POINT]
    if points.is_unique:
        ordered = segment if points.is_monotonic_increasing else segment.sort_values(_DATA_POINT)
    elif segment[_DATE_TIME].is_monotonic_increasing:
        # Not sorted: a restart can have the same time as the row before it.
        ordered = _with_rising_points(segment)
    else:
        ordered = _with_rising_points(segment.sort_values([_DATE_TIME, _CYCLE, _DATA_POINT], kind="stable"))
    if not ordered.index.equals(segment.index):
        logger.info(f"Test_ID {segment[_TEST_ID].iloc[0]}: put rows that were out of order in the export in order")
    return ordered


def _with_rising_points(segment: pd.DataFrame) -> pd.DataFrame:
    """``Data_Point`` goes on by 1 where it would repeat or go back."""
    points = segment[_DATA_POINT]
    steps = points.diff()
    steps = steps.where(steps > 0, 1)
    steps.iloc[0] = points.iloc[0]
    return segment.assign(**{_DATA_POINT: steps.cumsum().astype(points.dtype)})


def _warn_about_overlaps(segments: list[pd.DataFrame]) -> None:
    """Warn if a test started before an earlier one ended.

    A resumed test starts after the one before it. One row too many is let
    through: the last row of a stopped test can be written late.

    Args:
        segments: one frame per ``Test_ID``, by start time.
    """
    overlaps = []
    latest = segments[0]
    for segment in segments[1:]:
        start = segment[_DATE_TIME].min()
        if (latest[_DATE_TIME] > start).sum() > 1:
            end = min(latest[_DATE_TIME].max(), segment[_DATE_TIME].max())
            overlaps.append(
                f"{latest[_TEST_ID].iloc[0]} and {segment[_TEST_ID].iloc[0]} "
                f"(from {_start_datetime(start)} to {_start_datetime(end)} UTC)"
            )
        if segment[_DATE_TIME].max() > latest[_DATE_TIME].max():
            latest = segment
    if not overlaps:
        return
    listed = ", ".join(overlaps[:MAX_LISTED_OVERLAPS])
    if len(overlaps) > MAX_LISTED_OVERLAPS:
        listed += f" and {len(overlaps) - MAX_LISTED_OVERLAPS} more"
    warnings.warn(
        f"The file holds tests that ran at the same time: Test_ID {listed}. They cannot be one test that was "
        "stopped and resumed, but cellpy has joined them one after the other as if they were. Cycles that both "
        "tests have are mixed, so their capacities can be wrong. Check that the export holds the right tests.",
        OverlappingTestsWarning,
        stacklevel=3,
    )


def _declarations():
    from cellpycore.units import CellpyUnits

    from cellpy.readers.instruments.config_declarations import derive_column_maps
    from cellpy.readers.instruments.declarations import LoaderDeclarations
    from cellpy.readers.instruments.hooks import forward_fill

    column_map, passthrough, _ = derive_column_maps(dict(normal_headers_renaming_dict))
    raw_units = {key: value for key, value in RAW_UNITS.items() if hasattr(CellpyUnits(), key)}
    return LoaderDeclarations(
        column_map=column_map,
        raw_units=CellpyUnits(**raw_units),
        passthrough=passthrough,
        post_hooks=(forward_fill(columns=("Internal_Resistance",)),),
        datetime_kind="arbin_epoch",
    )


def _start_datetime(ticks) -> str:
    """ISO text (naive UTC) for Arbin ``Date_Time`` ticks.

    Same instant and zone as the raw ``date_time`` column that ``harmonize()``
    derives (``datetime_kind="arbin_epoch"``), so the result does not depend on
    the host's time zone. The legacy loader decoded it host-local.
    """
    return pd.Timestamp(int(ticks) * 100, unit="ns").isoformat()


def _value(info_df: pd.DataFrame, column: str):
    if column not in info_df.columns or info_df.empty:
        return None
    value = info_df[column].iloc[0]
    if pd.isna(value):
        return None
    return value.item() if hasattr(value, "item") else value


class ArbinSqlH5Loader:
    """Loader for Arbin MS SQL Server h5 exports."""

    name = "arbin_sql_h5"
    instrument = "arbin"
    supported_suffixes = (".h5",)
    #: Framework-facing extras (not part of the contract).
    raw_units = RAW_UNITS
    raw_limits = RAW_LIMITS

    def __init__(self, *, keep_passthrough: bool = False) -> None:
        """
        Args:
            keep_passthrough: keep columns that ``harmonize`` passes through
                without a native name (``date_time``, ``power``,
                ``reference_voltage``). ``False`` gives native columns only,
                as the contract expects; ``from_raw`` passes ``True``.
        """
        self.keep_passthrough = keep_passthrough

    def can_load(self, source: Path) -> bool:
        return Path(source).suffix.lower() in self.supported_suffixes

    def parse(self, source, **kwargs):
        """Vendor stage: the joined, de-duplicated data table with Arbin names (polars)."""
        import polars as pl

        frames = read_h5(source)
        return pl.from_pandas(join_resumed_segments(frames["data_df"]))

    def declarations(self):
        """Column map, units, the IR forward fill and the Arbin tick datetime."""
        return _declarations()

    def load(self, source, *, instrument_config=None, **kwargs):
        """One `LoaderResult` for the (possibly resumed) test in ``source``."""
        import polars as pl
        from cellpycore.metadata.models import CellMeta, TestMeta

        from cellpy.exceptions import EmptyRawFile, LoaderError
        from cellpy.readers.instruments.contract import LoaderResult
        from cellpy.readers.instruments.harmonize import harmonize

        try:
            frames = read_h5(source)
            data_df = join_resumed_segments(frames["data_df"])
            if data_df.empty:
                raise EmptyRawFile(f"{self.name}: no data rows in {source}")
            declarations = _declarations()
            raw = harmonize(pl.from_pandas(data_df), declarations, strict=False)
            if not self.keep_passthrough:
                from cellpy.parameters.cell_schema import default_schema

                known = set(default_schema().raw.ordered_names())
                raw = raw.select([column for column in raw.columns if column in known])
        except LoaderError:
            raise
        except Exception as exc:  # noqa: BLE001 - the contract wraps vendor failures
            raise LoaderError(f"{self.name}: could not load {source}: {exc}") from exc

        info = frames["info_df"]
        test_id = _value(info, "Test_ID")
        channel = _value(info, "IV_Ch_ID")
        schedule = _value(info, "Schedule_File_Name")
        # test_id carries Arbin's own test number, as the legacy test_ID box
        # did; the framework replaces it with its compact grouping key in
        # the TestMeta record it derives.
        test_meta = TestMeta(
            start_datetime=_start_datetime(data_df[_DATE_TIME].iloc[0]),
            test_id=0 if test_id is None else int(test_id),
            channel=channel,
            schedule_file_name=schedule,
        )
        cell_kwargs = {}
        mass = _value(info, "SpecificMASS")
        nominal = _value(info, "SpecificCapacity")
        if mass is not None:
            cell_kwargs["mass"] = mass
        if nominal is not None:
            cell_kwargs["nom_cap"] = nominal
        cell_meta = CellMeta(**cell_kwargs) if cell_kwargs else None
        return (
            LoaderResult(
                raw=raw,
                raw_units=declarations.raw_units,
                test_meta=test_meta,
                cell_meta=cell_meta,
            ),
        )


LOADER = ArbinSqlH5Loader
