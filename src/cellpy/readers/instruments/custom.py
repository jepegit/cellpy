"""This module is used for loading data using the ``instrument="custom"`` method.
If no ``instrument_file`` is given (either directly or through the use
of the ``::`` separator), the default instrument file (yaml) will be used.
"""
import cellpy.config as config

# This module works, but is by no means finished. The module is meant to
# be developed further allowing for example
# to provide custom parsers. At the moment, we anticipate that it only should
# work with "simple" files (txt-files, xlsx, ...), however, it is
# possible to extend the scope to allow for providing parsers that also can read
# binary files. The future will show.

import logging
from pathlib import Path

import pandas as pd

from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.local_instrument import LocalInstrumentLoader

logger = logging.getLogger(__name__)

#: ``formatters`` keys that pick and drive the reader for non-csv formats.
_FILE_FORMATS = ("csv", "xlsx", "xls", "parquet")


class CustomLoader(LocalInstrumentLoader):
    """Loader for files described by a YAML instrument file (``instrument="custom"``).

    Ported to the loader contract (Stage 6, P3, #1368). Like
    `LocalInstrumentLoader`, plus:

    - the instrument file is also looked up in ``config.paths.instrumentdir``;
    - ``formatters.file_format`` picks the reader (``csv``, ``xlsx``,
      ``xls``, ``parquet``; ``table_name`` names the sheet prefix);
    - every column the renaming dict declares must exist in the file, else
      `LoaderError` names the vendor header(s) (#761).
    """

    name = "custom"
    instrument = "custom"

    def instrument_file(self, options: dict) -> Path:
        instrument_file = super().instrument_file(options)
        if instrument_file.is_file():
            return instrument_file
        candidate = Path(config.paths.instrumentdir) / instrument_file
        if candidate.is_file():
            return candidate
        raise LoaderError(f"{self.name}: instrument definition file not found ({instrument_file})")

    def _read(self, source, options: dict, skiprows=None):
        params = self.configuration(options.get("instrument_config"))
        file_format = options.get("file_format") or (params.formatters or {}).get("file_format", "csv")
        if file_format not in _FILE_FORMATS:
            raise LoaderError(f"{self.name}: file_format {file_format!r} is not supported (use one of {_FILE_FORMATS})")
        if file_format == "csv":
            frame, params, fmt = super()._read(source, options, skiprows=skiprows)
        else:
            self._apply_overrides(params, options)
            fmt = {}
            frame = self._read_other(Path(source), file_format, params, options)
        self._check_declared_columns(frame, params)
        return frame, params, fmt

    def _read_other(self, path: Path, file_format: str, params, options: dict) -> pd.DataFrame:
        formatters = params.formatters or {}
        if file_format == "parquet":
            engine = options.get("engine") or formatters.get("engine", "auto")
            return pd.read_parquet(path, engine=engine)
        engine = "openpyxl" if file_format == "xlsx" else "xlrd"
        sheet_name = options.get("table_name") or formatters.get("table_name", "sheet 1")
        sheets = pd.read_excel(path, engine=engine, sheet_name=None)
        matching = [name for name in sheets if name.startswith(sheet_name)]
        if not matching:
            raise LoaderError(f"{self.name}: could not find the sheet {sheet_name} in {path}")
        return sheets[matching[0]]

    def _check_declared_columns(self, frame: pd.DataFrame, params) -> None:
        """Every declared vendor column must be in the file (#761)."""
        renaming = params.normal_headers_renaming_dict or {}
        missing = [vendor for vendor in renaming.values() if vendor not in frame.columns]
        if missing:
            raise LoaderError(f"Missing declared column(s) in raw file: {missing}")


LOADER = CustomLoader
