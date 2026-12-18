"""Loader settings read from ``cellpy.config`` at call time (#1329).

Loaders used to read private module globals from ``cellpy.parameters.prms``
(``_odbc``, ``_search_for_odbc_driver``, ``_sub_process_path``,
``_sort_if_subprocess``, ``_date_time_format``, ``_use_local_fastnda``). These
now live on the config model, so ``config.override(...)`` and ``cellpy.toml``
reach them.

Compatibility until 2.5: if a user changed one of the old ``prms`` globals and
left the matching config field at its default, the ``prms`` value is still used
and a ``DeprecationWarning`` names the config field to set instead. An explicit
config value always wins. ``prms`` is never imported from here: the check only
looks at it when something else already imported it.
"""

from __future__ import annotations

import sys
from typing import Any

import cellpy.config as config
from cellpy._deprecation import warn_once
from cellpy.config.models import (
    ArbinConfig,
    NewareConfig,
    ReaderConfig,
    bundled_mdb_export_path,
)

_MISSING = object()
_PRMS_MODULE = "cellpy.parameters.prms"
REMOVAL = "2.5"
INTRODUCED = "2.3"

# old prms global -> (config path, shipped prms default)
LEGACY_PRMS_GLOBALS: dict[str, tuple[str, Any]] = {
    "_odbc": ("config.instruments.Arbin.odbc", "pyodbc"),
    "_search_for_odbc_driver": ("config.instruments.Arbin.search_for_odbc_driver", True),
    "_sort_if_subprocess": ("config.instruments.Arbin.sort_if_subprocess", True),
    "_sub_process_path": ("config.instruments.Arbin.sub_process_path", None),
    "_date_time_format": ("config.reader.date_time_format", "%Y-%m-%d %H:%M:%S:%f"),
    "_use_local_fastnda": ("config.instruments.Neware.use_local_fastnda", True),
}


def _legacy_prms_value(name: str, shipped_default: Any) -> Any:
    """The user-changed value of ``prms.<name>``, or ``_MISSING``."""
    prms = sys.modules.get(_PRMS_MODULE)
    if prms is None:
        return _MISSING
    value = getattr(prms, name, _MISSING)
    if value is _MISSING:
        return _MISSING
    try:
        if value == shipped_default:
            return _MISSING
    except Exception:  # pragma: no cover - odd user objects
        pass
    return value


def _warn_legacy(name: str) -> None:
    warn_once(
        f"cellpy.parameters.prms.{name}",
        LEGACY_PRMS_GLOBALS[name][0],
        removal=REMOVAL,
        introduced=INTRODUCED,
        stacklevel=3,
    )


def _setting(section: Any, model: type, field: str, prms_name: str) -> Any:
    value = getattr(section, field)
    if value != model.model_fields[field].default:
        return value
    legacy = _legacy_prms_value(prms_name, LEGACY_PRMS_GLOBALS[prms_name][1])
    if legacy is _MISSING:
        return value
    _warn_legacy(prms_name)
    return legacy


def arbin_odbc() -> str:
    """ODBC module name for Arbin .res on Windows (``config.instruments.Arbin.odbc``)."""
    return _setting(config.instruments.Arbin, ArbinConfig, "odbc", "_odbc")


def arbin_search_for_odbc_driver() -> bool:
    """``config.instruments.Arbin.search_for_odbc_driver``."""
    return _setting(
        config.instruments.Arbin,
        ArbinConfig,
        "search_for_odbc_driver",
        "_search_for_odbc_driver",
    )


def arbin_sort_if_subprocess() -> bool:
    """``config.instruments.Arbin.sort_if_subprocess``."""
    return _setting(
        config.instruments.Arbin,
        ArbinConfig,
        "sort_if_subprocess",
        "_sort_if_subprocess",
    )


def arbin_sub_process_path() -> str:
    """mdb-export path used on Windows when the subprocess route is on.

    ``config.instruments.Arbin.sub_process_path`` if set, else the bundled
    ``bin/mdbtools-win/mdb-export`` (``bundled_mdb_export_path()``).
    """
    configured = config.instruments.Arbin.sub_process_path
    if configured:
        return str(configured)
    bundled = bundled_mdb_export_path()
    legacy = _legacy_prms_value("_sub_process_path", bundled)
    if legacy is not _MISSING and legacy:
        _warn_legacy("_sub_process_path")
        return str(legacy)
    return str(bundled)


def date_time_format() -> str:
    """``config.reader.date_time_format`` (Arbin SQL and Neware xlsx loaders)."""
    return _setting(config.reader, ReaderConfig, "date_time_format", "_date_time_format")


def neware_use_local_fastnda() -> bool:
    """``config.instruments.Neware.use_local_fastnda``."""
    return _setting(
        config.instruments.Neware,
        NewareConfig,
        "use_local_fastnda",
        "_use_local_fastnda",
    )
