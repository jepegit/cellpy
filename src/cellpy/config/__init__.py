"""Parallel pydantic-settings configuration stack.

Production code should use ``cellpy.config`` directly. Legacy ``cellpy.parameters.prms``
forwards here via a deprecated shim.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cellpy.config.loader import ActiveConfigFile, LoadOptions, active_config_file
from cellpy.config.models import CellpyConfig
from cellpy.config.session import (
    get_config,
    override,
    reload,
    reset_session,
    set_load_options,
    sources,
)

if TYPE_CHECKING:
    # What ``__getattr__`` below gives, for type checkers.
    from cellpy.config import models

    paths: models.PathsConfig
    file_names: models.FileNamesConfig
    reader: models.ReaderConfig
    db: models.DbConfig
    db_cols: models.DbColsConfig
    batch: models.BatchConfig
    instruments: models.InstrumentsConfig
    defaults: models.ScienceDefaults
    units: models.UnitsConfig
    rpt: models.RptConfig
    secrets: models.SecretsConfig

_SECTION_NAMES = frozenset(
    {
        "paths",
        "file_names",
        "reader",
        "db",
        "db_cols",
        "batch",
        "instruments",
        "defaults",
        "units",
        "rpt",
        "secrets",
    }
)

__all__ = [
    "ActiveConfigFile",
    "CellpyConfig",
    "LoadOptions",
    "active_config_file",
    "get_config",
    "override",
    "reload",
    "reset_session",
    "set_load_options",
    "sources",
]


def __getattr__(name: str) -> Any:
    if name in _SECTION_NAMES:
        return getattr(get_config(), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
