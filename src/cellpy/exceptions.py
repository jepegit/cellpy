"""Exceptions defined within cellpy."""

from cellpycore.exceptions import CellpyError, NoDataFound


class Error(CellpyError):
    """Legacy base class, kept for compatibility.

    It derives from `CellpyError`, so ``except CellpyError`` catches every
    cellpy exception. New exceptions should derive from `CellpyError`.
    """

    pass


class ConfigFileNotWritten(Error):
    """Raised when the configuration file cannot be written"""

    pass


class ConfigFileNotRead(Error):
    """Raised when the configuration file cannot be read"""

    pass


class FileNotFound(Error):
    """Raised when the given file is not found"""

    pass


class SearchError(Error):
    """Raised when the search function fails"""

    pass


class WrongFileVersion(Error):
    """Raised when the file version is wrong"""

    pass


class CorruptCellpyFile(OSError, CellpyError):
    """Raised when a cellpy file is structurally corrupt."""

    pass


class OptionalDependencyError(ImportError, CellpyError):
    """A feature needs an optional dependency that is not installed.

    The message names the extra or system package to install (e.g.
    ``pip install cellpy[legacy-files]``, or ``apt install mdbtools``),
    so the fix travels with the error.
    """

    pass


class ConfigurationError(CellpyError):
    """Raised when configuration validation fails."""

    pass


class UnitsError(ValueError, CellpyError):
    """Raised when unit labels or scales are invalid."""

    pass


class LoaderError(CellpyError):
    """Raised when instrument ingestion fails."""

    pass


class EmptyRawFile(NoDataFound, LoaderError, OSError):
    """Raised when a raw file was read but holds no data rows.

    Typically a test that was set up but never ran, so its export is only a
    header. A missing or unreadable file raises another exception. The bases
    are the types cellpy raised for this case before (``OSError`` up to 2.3,
    `LoaderError` in 2.4), so code that catches those keeps working.
    """

    pass


class MixedCycleModesError(CellpyError):
    """Raised when engine compute is requested on a multi-test object whose
    tests carry different ``cycle_mode`` values (per-test engine polarity is
    not implemented yet)."""

    pass


class DeprecatedFeature(Error):
    """Raised when the feature is recently deprecated"""

    pass


class ExportFailed(Error):
    """Raised when exporting data failed"""

    pass


class CellpyIOError(Error):
    """Raised when a file cannot be read as expected (e.g. required columns are missing)."""

    pass


# Old name, kept so ``cellpy.exceptions.IOError`` still works. It is left out
# of ``__all__`` so ``from cellpy.exceptions import *`` no longer shadows the
# builtin ``IOError``.
IOError = CellpyIOError


class NullData(Error):
    """Raised when required data is missing (e.g. voltage = None or summary_frames are missing)"""

    pass


class UnderDefined(Error):
    """Raised when trying something that requires you to set
    a missing prm on environment variable first"""

    pass


__all__ = [
    "CellpyError",
    "NoDataFound",
    "Error",
    "ConfigFileNotWritten",
    "ConfigFileNotRead",
    "FileNotFound",
    "SearchError",
    "WrongFileVersion",
    "CorruptCellpyFile",
    "ConfigurationError",
    "UnitsError",
    "LoaderError",
    "EmptyRawFile",
    "MixedCycleModesError",
    "DeprecatedFeature",
    "ExportFailed",
    "CellpyIOError",
    "NullData",
    "UnderDefined",
]
