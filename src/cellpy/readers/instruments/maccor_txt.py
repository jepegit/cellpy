"""Maccor txt data"""
import cellpy.config as config

import pandas as pd

from cellpy import exceptions
from cellpy.parameters.internal_settings import (
    HeaderDict,
    base_columns_float,
    base_columns_int,
    headers_normal,
)
from cellpy.readers.instruments.base import TxtLoader


SUPPORTED_MODELS = {
    "ZERO": "maccor_txt_zero",  # needs to be updated (does no postprocessing at the moment)
    "ONE": "maccor_txt_one",
    "TWO": "maccor_txt_two",
    "THREE": "maccor_txt_three",
    "S4000-UBHAM": "maccor_txt_one",
    "S4000-KIT": "maccor_txt_two",
    "S4000-WMG": "maccor_txt_three",
}


MUST_HAVE_RAW_COLUMNS = [
    headers_normal.test_time_txt,
    headers_normal.step_time_txt,
    headers_normal.current_txt,
    headers_normal.voltage_txt,
    headers_normal.step_index_txt,
    headers_normal.cycle_index_txt,
    headers_normal.charge_capacity_txt,
    headers_normal.discharge_capacity_txt,
]


class DataLoader(TxtLoader):
    """Class for loading data from Maccor txt files."""

    instrument_name = "maccor_txt"
    raw_ext = "txt"

    default_model = config.instruments.Maccor.default_model  # Required
    supported_models = SUPPORTED_MODELS  # Required

    def load_since(self, source, marker=None):
        """Rows appended since ``marker`` (`SupportsIncrementalLoad`, #780).

        Seeks by data row (``LoadMarker.row_count``) and re-reads from the
        start of the last cycle seen; see ``TxtLoader._load_since_rows``.
        """
        return self._load_since_rows(source, marker)

    @staticmethod
    def get_headers_aux(raw):
        """Defines the so-called auxiliary table column headings"""

        headers = HeaderDict()
        for col in raw.columns:
            if col.startswith("Aux_"):
                ncol = col.replace("/", "_")
                ncol = "".join(ncol.split("(")[0])
                headers[col] = ncol.lower()

        return headers

    def validate(self, data):
        """A simple check that all the needed columns has been successfully
        loaded and that they get the correct type"""
        missing_must_have_columns = []

        # validating the float-type raw data
        for col in base_columns_float:
            if col in data.raw.columns:
                data.raw[col] = pd.to_numeric(data.raw[col], errors="coerce")
            else:
                if col in MUST_HAVE_RAW_COLUMNS:
                    missing_must_have_columns.append(col)

        # validating the integer-type raw data
        for col in base_columns_int:
            if col in data.raw.columns:
                data.raw[col] = pd.to_numeric(
                    data.raw[col], errors="coerce", downcast="integer"
                )
            else:
                if col in MUST_HAVE_RAW_COLUMNS:
                    missing_must_have_columns.append(col)

        if missing_must_have_columns:
            raise exceptions.CellpyIOError(
                f"Missing needed columns: {missing_must_have_columns}\nAborting!"
            )
        return data
