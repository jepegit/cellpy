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
import sys
from abc import ABC
from pathlib import Path

import pandas as pd

from cellpy.exceptions import LoaderError
from cellpy.parameters.internal_settings import headers_normal
from cellpy.readers.instruments.base import find_delimiter_and_start, AutoLoader
from cellpy.readers.instruments.configurations import (
    register_local_configuration_from_yaml_file,
)

logger = logging.getLogger(__name__)


class DataLoader(AutoLoader, ABC):
    """Class for loading data from txt files."""

    instrument_name = "custom"
    raw_ext = "*"

    def __init__(self, instrument_file=None, **kwargs):
        if instrument_file is None:
            logger.debug("No instrument_file provided - checking default for one")
            # currently using the name custom_instrument_definitions_file for this also
            # consider adding a separate config parameter for the default instrument file
            # e.g. local_instrument_default_file
            instrument_file = config.instruments.custom_instrument_definitions_file
        if not instrument_file:
            raise FileExistsError(
                "Missing instrument definition file "
                "(not given and not defined in config)"
            )
        if not Path(instrument_file).is_file():
            # searching in the Instruments folder:
            instrument_dir = Path(config.paths.instrumentdir)
            logger.debug(f"Looking for file in {instrument_dir}")
            instrument_file_in_instrument_dir = instrument_dir / instrument_file
            if not instrument_file_in_instrument_dir.is_file():
                logger.debug(f"Could not find {instrument_file_in_instrument_dir}")
                raise FileExistsError(
                    f"Instrument definition file not found! ({instrument_file})"
                )
            instrument_file = instrument_file_in_instrument_dir

        logger.debug(f"Instrument definition file: {instrument_file}")
        self.local_instrument_file = instrument_file
        super().__init__()

    default_model = None
    supported_models = None

    def pre_init(self):
        self.auto_register_config = False
        self.config_params = register_local_configuration_from_yaml_file(
            self.local_instrument_file
        )

    def validate(self, data):
        """Require every declared renaming column to exist after rename.

        ``DataFrame.rename`` silently drops source names that are absent from
        the file. Surface that as a load-time ``LoaderError`` naming the
        vendor header(s) (#761).
        """
        missing_vendor = []
        renaming = self.config_params.normal_headers_renaming_dict
        for key, vendor_header in renaming.items():
            try:
                cellpy_header = headers_normal[key]
            except KeyError:
                continue
            if cellpy_header not in data.raw.columns:
                missing_vendor.append(vendor_header)
        if missing_vendor:
            raise LoaderError(
                f"Missing declared column(s) in raw file: {missing_vendor}"
            )
        return data

    # TODO: rewrite this:
    def parse_loader_parameters(self, **kwargs):
        auto_format = kwargs.get("auto_format", False)
        if auto_format:
            self._auto_formatter()

    def _config_sub_parser(self, key_label, default_value=None, **kwargs):
        return kwargs.pop(
            key_label, self.config_params.formatters.get(key_label, default_value)
        )

    # TODO: rewrite this:
    def parse_formatter_parameters(self, **kwargs):
        self.file_format = self._config_sub_parser(
            "file_format", default_value="csv", **kwargs
        )
        # print("FORMATTERS".center(80, "="))
        # print(self.config_params.formatters)

        # rewrite this on a later stage to use functions and dict lookup instead of if - else
        if self.file_format == "csv":
            self.sep = self._config_sub_parser("sep", default_value=None, **kwargs)
            self.skiprows = self._config_sub_parser(
                "skiprows", default_value=0, **kwargs
            )
            self.header = self._config_sub_parser("header", default_value=0, **kwargs)
            self.encoding = self._config_sub_parser(
                "encoding", default_value="utf-8", **kwargs
            )
            self.decimal = self._config_sub_parser(
                "decimal", default_value=".", **kwargs
            )
            self.thousands = self._config_sub_parser(
                "thousands", default_value=None, **kwargs
            )

        elif self.file_format == "xlsx":
            self.table_name = self._config_sub_parser(
                "table_name", default_value="sheet 1", **kwargs
            )

        elif self.file_format == "xls":
            self.table_name = self._config_sub_parser(
                "table_name", default_value="sheet 1", **kwargs
            )

        elif self.file_format == "parquet":
            self.engine = self._config_sub_parser(
                "engine", default_value="auto", **kwargs
            )

        elif self.file_format == "json":
            logger.error("json not implemented yet")
            sys.exit()

        else:
            logger.error("%s not implemented yet", self.file_format)
            sys.exit()

    # TODO: consider rewriting this:
    def _auto_formatter(self):
        separator, first_index, encoding = find_delimiter_and_start(
            self.name,
            separators=None,
            checking_length_header=100,
            checking_length_whole=200,
        )
        self.encoding = "UTF-8"  # consider adding a find_encoding function
        self.sep = separator
        self.skiprows = first_index - 1  # consider adding a find_rows_to_skip function
        self.header = 0  # consider adding a find_header function

        logger.critical(
            f"auto-formatting:\n  {self.sep=}\n  {self.skiprows=}\n  {self.header=}\n  {self.encoding=}\n"
        )

    def query_file(self, name):
        """Query the file and return a pandas dataframe."""

        # rewrite this on a later stage to use functions and dict lookup instead of if - else
        if self.file_format == "csv":
            logger.debug(f"parsing with pandas.read_csv: {name}")
            logger.critical(
                f"{self.sep=}, {self.skiprows=}, {self.header=}, {self.encoding=}, {self.decimal=}"
            )
            data_df = pd.read_csv(
                name,
                sep=self.sep,
                skiprows=self.skiprows,
                header=self.header,
                encoding=self.encoding,
                decimal=self.decimal,
                thousands=self.thousands,
            )
        elif self.file_format == "xls":
            logger.debug(
                f"parsing with pandas.read_excel using xlrd (old format): {name}"
            )
            sheet_name = self.table_name

            raw_frame = pd.read_excel(name, engine="xlrd", sheet_name=None)
            matching = [s for s in raw_frame.keys() if s.startswith(sheet_name)]
            if matching:
                return raw_frame[matching[0]]
            raise IOError(f"Could not find the sheet {sheet_name} in {name}")

        elif self.file_format == "xlsx":
            logger.debug(f"parsing with pandas.read_excel: {name}")
            sheet_name = self.table_name
            raw_frame = pd.read_excel(
                name, engine="openpyxl", sheet_name=None
            )  # TODO: replace this with pd.ExcelReader
            matching = [s for s in raw_frame.keys() if s.startswith(sheet_name)]
            if matching:
                logger.debug(f"read sheet: {sheet_name}")
                return raw_frame[matching[0]]
            raise IOError(f"Could not find the sheet {sheet_name} in {name}")

        elif self.file_format == "parquet":
            logger.debug(f"parsing with pandas.read_parquet: {name}")
            logger.critical(f"{self.engine=}")
            data_df = pd.read_parquet(
                path=name,
                engine=self.engine,
            )

        elif self.file_format == "json":
            raise IOError(
                f"Could not read {name}, {self.file_format} not supported yet"
            )
        else:
            raise IOError(
                f"Could not read {name}, {self.file_format} not supported yet"
            )

        return data_df
