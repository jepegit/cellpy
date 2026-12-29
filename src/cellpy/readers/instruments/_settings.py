"""Loader settings read from ``cellpy.config`` at call time (#1329).

Loaders call these functions instead of reading a module global, so
``config.override(...)`` and ``cellpy.toml`` reach them.
"""

from __future__ import annotations

import cellpy.config as config
from cellpy.config.models import bundled_mdb_export_path


def arbin_odbc() -> str:
    """ODBC module name for Arbin .res on Windows (``config.instruments.Arbin.odbc``)."""
    return config.instruments.Arbin.odbc


def arbin_search_for_odbc_driver() -> bool:
    """``config.instruments.Arbin.search_for_odbc_driver``."""
    return config.instruments.Arbin.search_for_odbc_driver


def arbin_sort_if_subprocess() -> bool:
    """``config.instruments.Arbin.sort_if_subprocess``."""
    return config.instruments.Arbin.sort_if_subprocess


def arbin_sub_process_path() -> str:
    """mdb-export path used on Windows when the subprocess route is on.

    ``config.instruments.Arbin.sub_process_path`` if set, else the bundled
    ``bin/mdbtools-win/mdb-export`` (``bundled_mdb_export_path()``).
    """
    return str(config.instruments.Arbin.sub_process_path or bundled_mdb_export_path())


def date_time_format() -> str:
    """``config.reader.date_time_format`` (Arbin SQL and Neware xlsx loaders)."""
    return config.reader.date_time_format


def neware_use_local_fastnda() -> bool:
    """``config.instruments.Neware.use_local_fastnda``."""
    return config.instruments.Neware.use_local_fastnda
