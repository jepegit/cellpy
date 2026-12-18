"""Arbin MS SQL Server xlsx exports.

Ported to the loader contract (Stage 6, P2, #1367): `ArbinSqlXlsxLoader` is a
plain `InstrumentLoader` (``LOADER`` below), with no cellpy 1 base class.
Data come from the sheets whose name contains ``Channel`` (several are
concatenated). Internal resistance is filled forward and then backward, as
the legacy loader did.
"""
import logging
import pathlib
from pathlib import Path

import pandas as pd

import cellpy.config as config
from cellpy.exceptions import WrongFileVersion
from cellpy.parameters.internal_settings import get_headers_normal

logger = logging.getLogger(__name__)

headers_normal = get_headers_normal()

DEBUG_MODE = config.reader.diagnostics  # not used
ALLOW_MULTI_TEST_FILE = False  # not used

SHEET_NAME_KEYWORD = "Channel"

# Not used yet - only supporting loading raw data (normal)
FILE_NAME_POST_LABEL = {
    "statistics_cycle": "_StatisticByCycle.CSV",
    "statistics_step": "_StatisticBySteps.CSV",
    "normal": "_Wb_1.xlsx",
}

unit_labels = {
    "time": "s",
    "current": "A",
    "voltage": "V",
    "power": "W",
    "capacity": "Ah",
    "energy": "Wh",
    "resistance": "Ohm",
    "temperature": "C",
}

incremental_unit_labels = {
    "dv_dt": f"{unit_labels['voltage']}/{unit_labels['time']}",
    "dq_dv": f"{unit_labels['capacity']}/{unit_labels['voltage']}",
    "dv_dq": f"{unit_labels['voltage']}/{unit_labels['capacity']}",
}

# Contains several headers not encountered yet in the Arbin SQL Server tables
normal_headers_renaming_dict = {
    "data_point_txt": "Data_Point",
    "datetime_txt": "Date_Time",
    "test_time_txt": f"Test_Time({unit_labels['time']})",
    "step_time_txt": f"Step_Time({unit_labels['time']})",
    "cycle_index_txt": "Cycle_Index",
    "step_index_txt": "Step_Index",
    "sub_step_index_txt": "Sub_Step_Index",  # new
    "sub_step_time_txt": "Sub_Step_Time",  # new
    "current_txt": f"Current({unit_labels['current']})",
    "voltage_txt": f"Voltage({unit_labels['voltage']})",
    "power_txt": f"Power({unit_labels['power']})",  # TODO: include the new cols into internal settings
    "charge_capacity_txt": f"Charge_Capacity({unit_labels['capacity']})",
    "charge_energy_txt": f"Charge_Energy({unit_labels['energy']})",
    "discharge_capacity_txt": f"Discharge_Capacity({unit_labels['capacity']})",
    "discharge_energy_txt": f"Discharge_Energy({unit_labels['energy']})",
    "acr_txt": f"ACR({unit_labels['resistance']})",  # TODO: include the new cols into internal settings
    "internal_resistance_txt": f"Internal_Resistance({unit_labels['resistance']})",
    "dv_dt_txt": f"dV/dt({incremental_unit_labels['dv_dt']})",  # TODO: include the new cols into internal settings
    "dq_dv_txt": f"dV/dt({incremental_unit_labels['dq_dv']})",  # TODO: include the new cols into internal settings
    "dv_dq_txt": f"dV/dt({incremental_unit_labels['dv_dq']})",  # TODO: include the new cols into internal settings
    "aci_phase_angle_txt": "ACI_Phase_Angle",  # not observed yet
    "ref_aci_phase_angle_txt": "Reference_ACI_Phase_Angle",
    "ac_impedance_txt": f"AC_Impedance({unit_labels['resistance']})",
    "ref_ac_impedance_txt": "Reference_AC_Impedance",
    "is_fc_data_txt": "Is_FC_Data",
    "test_id_txt": "Test_ID",
    "ref_voltage_txt": f"Reference_Voltage({unit_labels['resistance']})",  # new
    "frequency_txt": "Frequency",  # new
    "amplitude_txt": "Amplitude",  # new
    "channel_id_txt": "Channel_ID",  # new Arbin SQL Server
    "data_flag_txt": "Data_Flags",  # new Arbin SQL Server
    "test_name_txt": "Test_Name",  # new Arbin SQL Server
}

not_implemented_in_cellpy_yet_renaming_dict = {
    f"Power({unit_labels['power']})": headers_normal.power_txt,
    f"ACR({unit_labels['resistance']})": "acr",
    f"dV/dt({incremental_unit_labels['dv_dt']})": headers_normal.dv_dt_txt,
    f"dQ/dV({incremental_unit_labels['dq_dv']})": "dq_dv",
    f"dV/dQ({incremental_unit_labels['dv_dq']})": "dv_dq",
}


RAW_UNITS = {"current": "A", "charge": "Ah", "mass": "g", "voltage": "V"}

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

_DATE_TIME = normal_headers_renaming_dict["datetime_txt"]
_IR = normal_headers_renaming_dict["internal_resistance_txt"]


def read_xlsx(path) -> pd.DataFrame:
    """The ``Channel`` sheets of the export, concatenated, ``Date_Time`` parsed."""
    file_name = pathlib.Path(path)
    xlsx_file = pd.ExcelFile(file_name)
    sheet_names = [sheet for sheet in xlsx_file.sheet_names if SHEET_NAME_KEYWORD.upper() in sheet.upper()]
    if not sheet_names:
        raise WrongFileVersion(f"Could not locate the correct sheet (should contain {SHEET_NAME_KEYWORD})")
    if len(sheet_names) > 1:
        logger.warning(f"Found several matching sheet-names: {sheet_names} - will perform a simple merge")
    raw_frames = pd.read_excel(file_name, engine="openpyxl", sheet_name=sheet_names, parse_dates=[_DATE_TIME])
    return pd.concat(raw_frames).reset_index(drop=True)


def _declarations():
    """``datetime_kind="datetime"`` (pandas parsed it); IR filled forward then backward."""
    from cellpy.readers.instruments.config_declarations import declarations_from_renaming
    from cellpy.readers.instruments.hooks import backward_fill, forward_fill

    return declarations_from_renaming(
        RAW_UNITS,
        normal_headers_renaming_dict,
        "datetime",
        True,
        "arbin_sql_xlsx",
        post_hooks=(forward_fill(columns=(_IR,)), backward_fill(columns=(_IR,))),
    )


class ArbinSqlXlsxLoader:
    """Loader for Arbin MS SQL Server xlsx exports."""

    name = "arbin_sql_xlsx"
    instrument = "arbin"
    supported_suffixes = (".xlsx",)
    #: Framework-facing extras (not part of the contract).
    raw_units = RAW_UNITS
    raw_limits = RAW_LIMITS

    def __init__(self, *, keep_passthrough: bool = False) -> None:
        """
        Args:
            keep_passthrough: keep columns ``harmonize`` passes through
                without a native name (``date_time``, ``power``, ...).
                ``False`` gives native columns only; ``from_raw`` passes ``True``.
        """
        self.keep_passthrough = keep_passthrough

    def can_load(self, source: Path) -> bool:
        return Path(source).suffix.lower() in self.supported_suffixes

    def parse(self, source, **kwargs):
        """Vendor stage: the ``Channel`` sheets with Arbin names (polars)."""
        import polars as pl

        return pl.from_pandas(read_xlsx(source))

    def declarations(self):
        """Column map, units and the IR fill hooks."""
        return _declarations()

    def load(self, source, *, instrument_config=None, **kwargs):
        """One `LoaderResult` for the test in ``source``."""
        import polars as pl
        from cellpycore.metadata.models import TestMeta

        from cellpy.exceptions import LoaderError
        from cellpy.readers.instruments.porting import harmonized_result

        try:
            data_df = read_xlsx(source)
        except Exception as exc:  # noqa: BLE001 - the contract wraps vendor failures
            raise LoaderError(f"{self.name}: could not read {source}: {exc}") from exc
        start = None
        if len(data_df) and _DATE_TIME in data_df.columns:
            start = pd.Timestamp(data_df[_DATE_TIME].iat[0]).isoformat()
        result = harmonized_result(
            self.name,
            source,
            pl.from_pandas(data_df),
            _declarations(),
            test_meta=TestMeta(start_datetime=start),
            keep_passthrough=self.keep_passthrough,
        )
        return (result,)


LOADER = ArbinSqlXlsxLoader
