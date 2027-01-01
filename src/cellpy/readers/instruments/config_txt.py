"""Configuration-driven text loaders on the loader contract (Stage 6, P2).

`ConfigTxtLoader` is the contract-native successor of the cellpy 1
``TxtLoader`` (``base.py``). A subclass names its configuration modules
(``cellpy.readers.instruments.configurations.<module>``) through
``supported_models`` / ``default_model``; the module's formatters,
renaming dict, units, limits, pre-processors and states drive the read.

Reading is: (copy +) pre-processors → formatter parameters (auto-detected
when ``sep`` is ``None``) → ``pandas.read_csv`` → ``harmonize`` with
declarations derived from the configuration. There is no ``Data`` building
and no post-processor run: the declarations carry what the post-processors
did (state splitting as hooks; the rest is ``harmonize``).

The delimiter detection (`find_delimiter_and_start`) moved here from
``base.py``, which re-exports it.
"""

from __future__ import annotations

import copy
import logging
import shutil
import tempfile
from pathlib import Path
from typing import Any, ClassVar

import pandas as pd

from cellpy.exceptions import LoaderError

logger = logging.getLogger(__name__)

#: Formatter keys a configuration module (or a keyword) can set.
FORMATTER_KEYS = ("sep", "skiprows", "header", "encoding", "decimal", "thousands")
_FORMATTER_DEFAULTS = {"sep": None, "skiprows": 0, "header": 0, "encoding": "utf-8", "decimal": ".", "thousands": None}
#: Load keywords that update the configuration's dictionaries.
_CONFIG_OVERRIDES = ("raw_units", "unit_labels", "raw_limits")


def find_delimiter_and_start(
    file_name,
    separators=None,
    checking_length_header=30,
    checking_length_whole=200,
    check_encoding=True,
):
    """Function to automatically detect the delimiter and what line the first data appears on.

    This function is fairly stupid. It reads a window of up to
    ``checking_length_whole`` non-empty lines and treats up to
    ``checking_length_header`` of the leading ones as a possible header. It
    counts the appearances of the different possible delimiters in the data
    rows past that header and selects a delimiter if its per-row count is both
    uniform and positive.

    The header window is clamped to the actual number of lines read, so a short
    file - down to a header line and a single data row - is inspected correctly
    rather than running off the end of the sample.

    The first line is defined as where the delimiter is used same number of times (probably a header line).

    Args:
        file_name: path to the file.
        separators: list of possible delimiters.
        checking_length_header: number of lines to check for header.
        checking_length_whole: number of lines to check for delimiter.
        check_encoding: check encoding.

    Returns:
        separator: the delimiter.
        first_index: the index of the first line with data.
        encoding: the encoding (None if not found or checked).

    Raises:
        LoaderError: if the file has no inspectable content, no candidate
            delimiter fits the data rows, or the header row cannot be located.
    """

    if separators is None:
        separators = [";", "\t", "|", ","]
    logger.debug(f"checking internals of the file {file_name}")

    encoding = None

    if check_encoding:
        import charset_normalizer

        results = charset_normalizer.from_path(
            file_name,
            steps=10,  # Number of steps/block to extract from my_byte_str
            chunk_size=512,  # Set block size of each extraction
        )
        if results:
            r = results.best()
            encoding = r.encoding  # type: ignore[union-attr]

    with open(file_name, "r") as fin:
        lines = []
        for _ in range(checking_length_whole):
            line = fin.readline()
            if not line:
                break
            if len(line.strip()):
                lines.append(line)

    if not lines:
        raise LoaderError(
            f"could not detect a delimiter in {file_name}: "
            "the file has no non-empty lines to inspect"
        )

    separator, number_of_hits = _find_separator(
        lines, separators, checking_length_header
    )

    if separator is None:
        candidates = ", ".join(repr(s) for s in separators)
        raise LoaderError(
            f"could not detect a delimiter in {file_name}: none of the "
            f"candidate delimiters ({candidates}) appears a consistent, "
            "positive number of times across the data rows"
        )

    if separator == "\t":
        logger.debug("seperator = TAB")
    elif separator == " ":
        logger.debug("seperator = SPACE")
    else:
        logger.debug(f"seperator = {separator}")

    first_index = _find_first_line_whit_delimiter(
        checking_length_header, lines, number_of_hits, separator
    )
    if first_index is None:
        raise LoaderError(
            f"detected delimiter {separator!r} in {file_name} but could not "
            f"locate the header row within the first {checking_length_header} "
            "lines"
        )
    logger.debug(f"First line with delimiter: {first_index}")
    return separator, first_index, encoding


def _find_first_line_whit_delimiter(
    checking_length_header, lines, number_of_hits, separator
):
    """Return the index of the first line that carries the data-row delimiter count.

    Only the first ``checking_length_header`` lines are searched (the header is
    assumed to live there). Returns ``None`` if no line matches, so the caller
    can raise a delimiter error that names the file.
    """
    first_part = lines[:checking_length_header]
    for line_number, line in enumerate(first_part):
        if line.count(separator) == number_of_hits:
            return line_number
    return None


def _find_separator(lines, separators, checking_length_header):
    """Pick the delimiter from the data rows that follow a possible header.

    The header may be up to ``checking_length_header`` lines, but a short file
    cannot hold that many header lines - so the header window is clamped to the
    number of lines actually read, always leaving at least one data row to
    inspect. The delimiter is the highest-priority candidate whose per-row
    count is both uniform and positive across those data rows.

    Returns ``(None, None)`` when no candidate qualifies.
    """
    logger.debug("searching for separators")
    n = len(lines)

    # reserve up to checking_length_header leading lines as a possible header,
    # but never so many that no data row is left to inspect.
    header_window = min(checking_length_header, n - 1) if n > 1 else 0
    data_lines = lines[header_window:]

    # the final line can be truncated mid-write, so drop it - but only when a
    # data row can still be spared (a header + single data row must keep it).
    if len(data_lines) > 1:
        data_lines = data_lines[:-1]

    for candidate in separators:
        counts = {line.count(candidate) for line in data_lines}
        if len(counts) == 1:
            number_of_hits = counts.pop()
            if number_of_hits > 0:
                return candidate, number_of_hits

    return None, None


class ConfigTxtLoader:
    """Base for ported, configuration-driven text loaders.

    Subclasses set the contract attributes (``name``, ``instrument``,
    ``supported_suffixes``) plus ``supported_models`` (``{"NICK": module}``,
    nick names upper case) and ``default_model``.

    Args:
        keep_passthrough: keep columns ``harmonize`` passes through without
            a native name (``date_time``, vendor extras). ``False`` gives
            native columns only; ``from_raw`` passes ``True``.
        instrument_config: what ``set_instrument`` passed (``model=``,
            formatter keys, ``pre_processors=`` / ``post_processors=``
            overrides). ``load(instrument_config=...)`` takes the same.
    """

    name: ClassVar[str]
    instrument: ClassVar[str]
    supported_suffixes: ClassVar[tuple[str, ...]]
    supported_models: ClassVar[dict[str, str]]
    default_model: ClassVar[str]

    def __init__(self, *, keep_passthrough: bool = False, instrument_config: dict | None = None) -> None:
        self.keep_passthrough = keep_passthrough
        self.instrument_config = dict(instrument_config or {})
        self._config_params: Any = None

    # -- configuration -----------------------------------------------------
    def configuration(self, instrument_config: dict | None = None):
        """A fresh ``ModelParameters`` for the model in ``instrument_config``.

        Deep-copied, so load keywords that update it (``raw_units=``, ...)
        never touch the configuration module.
        """
        options = {**self.instrument_config, **(instrument_config or {})}
        params = copy.deepcopy(self._registered_configuration(options))
        for key in ("pre_processors", "post_processors"):
            if options.get(key):
                getattr(params, key).update(options[key])
        return params

    def _registered_configuration(self, options: dict):
        """The (shared, not copied) ``ModelParameters`` for ``options``.

        Looks the model up in ``supported_models``. Loaders whose
        configuration comes from elsewhere (a YAML file) override this.
        """
        from cellpy.readers.instruments.configurations import register_configuration_from_module

        model = options.get("model") or self.default_model
        module = self.supported_models.get(str(model).upper())
        if module is None:
            raise LoaderError(
                f"{self.name}: the model {model} has no configuration; "
                f"supported models are {[*self.supported_models]}"
            )
        return register_configuration_from_module(model, module)

    @property
    def model(self) -> str:
        """The configured model nick name (``instrument_config["model"]`` or the default)."""
        return str(self.instrument_config.get("model") or self.default_model)

    @property
    def raw_units(self) -> dict:
        """Raw units of the configured model (framework-facing extra)."""
        return dict(self.configuration().raw_units)

    @property
    def raw_limits(self) -> dict:
        """Resolution limits of the configured model (framework-facing extra)."""
        return dict(self.configuration().raw_limits)

    # -- reading -------------------------------------------------------------
    def can_load(self, source: Path) -> bool:
        return Path(source).suffix.lower() in self.supported_suffixes

    def formatter(self, params, path: Path, options: dict) -> dict:
        """``pandas.read_csv`` arguments: configuration, then keywords, then auto-detect."""
        fmt = dict(_FORMATTER_DEFAULTS)
        if params.formatters:
            fmt.update({key: params.formatters[key] for key in FORMATTER_KEYS if key in params.formatters})
        fmt.update({key: options[key] for key in FORMATTER_KEYS if options.get(key) is not None})
        if options.get("auto_formatter") or fmt["sep"] is None:
            separator, first_index, encoding = find_delimiter_and_start(
                path, separators=None, checking_length_header=100, checking_length_whole=200
            )
            fmt.update(sep=separator, skiprows=first_index - 1, header=0, encoding=encoding or "UTF-8")
            for key in ("encoding", "decimal", "thousands", "skiprows", "header"):
                if options.get(key):
                    fmt[key] = options[key]
        return fmt

    def _apply_overrides(self, params, options: dict) -> None:
        for key in _CONFIG_OVERRIDES:
            if options.get(key):
                getattr(params, key).update(options[key])

    def _read(self, source, options: dict, skiprows=None):
        """``(vendor frame, params, formatter)`` for ``source``."""
        from cellpy.readers.instruments import _pre_processors as pre_processors

        params = self.configuration(options.get("instrument_config"))
        self._apply_overrides(params, options)
        path = Path(source)
        active = [name for name, on in (params.pre_processors or {}).items() if on]
        workdir = None
        try:
            if active:
                # Pre-processors write next to their input: work on a copy.
                workdir = Path(tempfile.mkdtemp(prefix="cellpy_"))
                path = Path(shutil.copy2(path, workdir / path.name))
                for name in active:
                    if not hasattr(pre_processors, name):
                        raise LoaderError(f"{self.name}: pre-processor {name} is not supported")
                    path = Path(getattr(pre_processors, name)(path))
            fmt = self.formatter(params, path, options)
            read = dict(fmt)
            if skiprows is not None:
                read["skiprows"] = skiprows(fmt)
            frame = pd.read_csv(path, **read)
        finally:
            if workdir is not None:
                shutil.rmtree(workdir, ignore_errors=True)
        return frame, params, fmt

    # -- two-stage entry points ------------------------------------------------
    def parse(self, source, **kwargs):
        """Vendor stage: the file with vendor column names (polars)."""
        import polars as pl

        frame, params, _ = self._read(source, kwargs)
        self._config_params = params
        return pl.from_pandas(frame)

    def declarations(self):
        """Declarations of the most recently parsed file's configuration.

        Raises:
            LoaderError: before `parse` (column names can carry units read
                with the file, so the answer is only right afterwards).
        """
        from cellpy.readers.instruments.config_declarations import declarations_from_configuration

        if self._config_params is None:
            raise LoaderError(f"{type(self).__name__}.declarations() was called before parse().")
        return declarations_from_configuration(self._config_params)

    def start_datetime(self, vendor: pd.DataFrame, params) -> str | None:
        """ISO text of the first date-time value, if the file has one."""
        column = params.normal_headers_renaming_dict.get("datetime_txt")
        if not column or column not in vendor.columns or vendor.empty:
            return None
        try:
            return pd.Timestamp(pd.to_datetime(vendor[column].iloc[0])).isoformat()
        except (TypeError, ValueError):
            return str(vendor[column].iloc[0])

    def load(self, source, *, instrument_config=None, **kwargs):
        """One `LoaderResult` for the test in ``source``."""
        import polars as pl
        from cellpycore.metadata.models import TestMeta

        from cellpy.readers.instruments.config_declarations import declarations_from_configuration
        from cellpy.readers.instruments.porting import harmonized_result

        if instrument_config is not None and not isinstance(instrument_config, dict):
            raise LoaderError(f"{self.name}: instrument_config must be a dict, got {type(instrument_config).__name__}")
        try:
            vendor, params, _ = self._read(source, {**kwargs, "instrument_config": instrument_config})
        except LoaderError:
            raise
        except Exception as exc:  # noqa: BLE001 - the contract wraps vendor failures
            raise LoaderError(f"{self.name}: could not read {source}: {exc}") from exc
        result = harmonized_result(
            self.name,
            source,
            pl.from_pandas(vendor),
            declarations_from_configuration(params),
            test_meta=TestMeta(start_datetime=self.start_datetime(vendor, params)),
            keep_passthrough=self.keep_passthrough,
        )
        return (result,)

    def load_since(self, source, marker=None):
        """Rows appended since ``marker`` (`SupportsIncrementalLoad`, #780).

        Seeks by data row (``LoadMarker.row_count``), keeps the header line,
        and re-reads from the start of the last cycle seen, so the next call
        re-reads that cycle whole. A marker at or past the end gives an empty
        ``new_raw`` and the marker back unchanged.
        """
        import polars as pl

        from cellpy.readers.instruments.config_declarations import declarations_from_configuration
        from cellpy.readers.instruments.contract import IncrementalChunk, LoadMarker
        from cellpy.readers.instruments.harmonize import harmonize
        from cellpy.readers.instruments.hooks import is_in_seconds
        from cellpy.readers.instruments.incremental import last_cycle_start, vendor_column

        start = 0 if marker is None or marker.row_count is None else int(marker.row_count)
        if marker is None:
            marker = LoadMarker()

        def skip_rows(fmt):
            leading = max(int(fmt["skiprows"] or 0), 0)
            header_lines = (int(fmt["header"]) + 1) if isinstance(fmt["header"], int) else 0
            first_data_line = leading + header_lines

            def skip(line_index: int) -> bool:
                if line_index < leading:
                    return True
                return first_data_line <= line_index < first_data_line + start

            return skip

        vendor, params, _ = self._read(source, {}, skiprows=skip_rows)
        self._config_params = params
        if len(vendor) == 0:
            return IncrementalChunk(new_raw=pl.DataFrame(), marker=marker)
        vendor_pl = pl.from_pandas(vendor)
        names = params.normal_headers_renaming_dict
        clock = names.get("datetime_txt")
        if start and params.post_processors.get("convert_minutes_to_seconds") and clock in vendor_pl.columns:
            # The new rows can be too few to tell the unit: ask the whole file, as a full load does.
            whole = pl.from_pandas(self._read(source, {})[0])
            if is_in_seconds(whole[names["test_time_txt"]], whole[clock]):
                params.post_processors["convert_minutes_to_seconds"] = False
        declarations = declarations_from_configuration(params)
        new_raw = harmonize(vendor_pl, declarations, strict=False)
        rewind = last_cycle_start(vendor_pl, vendor_column(declarations, "cycle_num"))
        return IncrementalChunk(new_raw=new_raw, marker=LoadMarker(row_count=start + rewind))
