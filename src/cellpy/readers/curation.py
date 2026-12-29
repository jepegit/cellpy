"""Clean the raw data of a cell without losing the original (#1436).

``c.clean.<step>(...)`` returns a new cell. The new cell keeps

- the original raw data, in ``data._original_raw``, and
- the recipe: the steps done so far, in ``data.cleaning_steps``.

``data.raw`` is always the recipe applied to the original, and the step table and
summary are made from ``data.raw``. When new rows arrive (``update``,
``append_raw``), they are added to the original and the whole recipe is applied
again (`run_on_original`).

A cell can have a recipe but no original: it was read from a file saved with
``only_processed=True``. Such a cell cannot be reverted, updated or cleaned again.

The steps themselves are plain functions in `cellpy.utils.cleaning`.
Functions here take the ``CellpyCell`` as their first argument.
"""

from __future__ import annotations

import copy
import datetime
import logging
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Callable, List, Optional

import cellpy
from cellpy.readers import externals, summaries, summary_extras
from cellpy.utils.cleaning import CLEANING_STEPS

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CleaningStep:
    """One entry in the recipe of a cleaned cell.

    Attributes:
        name: The name of the step, as in ``c.clean.<name>``.
        params: The options it was called with, defaults included.
        timestamp: When it was called (UTC, ISO 8601).
        cellpy_version: The cellpy version it was called in.
    """

    name: str
    params: dict
    timestamp: str
    cellpy_version: str

    def __str__(self) -> str:
        return f"{self.name}({', '.join(f'{key}={value!r}' for key, value in self.params.items())})"


class Cleaner:
    """The cleaning steps of a cell, reached as ``c.clean``.

    Each method returns a **new** cell with the step added to its recipe, and
    leaves ``c`` as it was. The step table and summary of the new cell are made
    again with the default options.
    """

    def __init__(self, cell: "CellpyCell"):
        self._cell = cell

    def remove_spikes(self, threshold: float, column: Optional[str] = None, window: int = 5) -> "CellpyCell":
        """Drop the rows where a value jumps away from its neighbours and back.

        A row is dropped when its value is more than ``threshold`` from the
        median of the ``window`` rows around it. A steady rise or fall is never
        a spike, however steep. The first and last ``window // 2`` rows of each
        step are not checked, because the jump at a step change looks like a spike.

        Args:
            threshold: Largest accepted distance from the median, in the unit
                of the column (for the voltage, normally volt).
            column: The raw column to check. Default: the voltage
                (``c.schema.raw.potential``).
            window: Number of rows in the median, an odd number. Spikes of up
                to ``window // 2`` rows are found.

        Returns:
            A new, cleaned cell.

        Examples:
            >>> cleaned = c.clean.remove_spikes(threshold=0.05)
        """
        column = self._cell.schema.raw.potential if column is None else str(column)
        return _add_step(
            self._cell, "remove_spikes", {"threshold": float(threshold), "column": column, "window": int(window)}
        )

    def interpolate(self, every: float) -> "CellpyCell":
        """Put the raw data on an even time grid, step by step.

        Decimal numbers and dates are interpolated linearly in test time; other
        columns take the value of the row before. The first and last row of each
        step are kept as they are, so the last interval can be shorter. The data
        points are numbered again.

        Args:
            every: Seconds between the rows.

        Returns:
            A new, cleaned cell.

        Examples:
            >>> cleaned = c.clean.interpolate(every=10)
        """
        return _add_step(self._cell, "interpolate", {"every": float(every)})

    def downsample(self, every: float) -> "CellpyCell":
        """Keep one row in each time interval, and the last row of each step.

        Rows are picked, not averaged, so capacities and energies stay correct.

        Args:
            every: Length of the interval in seconds, counted from the start of
                each step.

        Returns:
            A new, cleaned cell.

        Examples:
            >>> smaller = c.clean.downsample(every=60)
        """
        return _add_step(self._cell, "downsample", {"every": float(every)})


def history(cell: "CellpyCell") -> List[CleaningStep]:
    """See ``CellpyCell.history``."""
    return [CleaningStep(**copy.deepcopy(record)) for record in _recipe(cell.data)]


def is_original(cell: "CellpyCell") -> bool:
    """See ``CellpyCell.is_original``."""
    return not _recipe(cell.data)


def revert_to_original(cell: "CellpyCell") -> "CellpyCell":
    """See ``CellpyCell.revert_to_original``."""
    refuse_only_processed(cell.data, "revert_to_original()")
    new_cell = _copy_cell(cell)
    if has_original(cell):
        _put_original_back(new_cell)
    return new_cell


def has_original(cell: "CellpyCell") -> bool:
    """True for a cleaned cell that still holds the original raw data."""
    return bool(_recipe(cell.data)) and cell.data._original_raw is not None


def refuse_only_processed(data, what: str) -> None:
    """Raise if ``data`` was cleaned and the original raw data is not there."""
    if _recipe(data) and data._original_raw is None:
        raise ValueError(
            f"{what} needs the original raw data, and this cell has only cleaned data "
            "(its file was saved with only_processed=True). Load the raw file or the original cellpy-file instead."
        )


def refuse_cleaned(data, what: str) -> None:
    """Raise if ``data`` is cleaned: ``what`` would change the cleaned rows but not the original."""
    if _recipe(data):
        raise ValueError(f"{what} does not work on a cleaned cell. Do it on the original cell first, and clean after.")


def check_save(cell: "CellpyCell", only_processed: bool) -> None:
    """Raise if saving ``cell`` would lose its original raw data without the user having asked for it."""
    if has_original(cell) and not only_processed:
        raise ValueError(
            "this cell is cleaned, and a cellpy-file cannot hold both the original data and the recipe yet. Either "
            "save the original, c.revert_to_original().save(...), or save the cleaned data as its own file, "
            "c.save(..., only_processed=True)."
        )


def check_target(cell: "CellpyCell", path, fmt: str) -> None:
    """Raise if cleaned data would be saved over original data, or in a format that cannot say it is cleaned."""
    from cellpy.readers.cellpy_file import v9

    if is_original(cell):
        return
    if fmt != "v9":
        raise ValueError("cleaned data can only be saved as a .cellpy file (v9), not as HDF5")
    if not path.is_file():
        return
    try:
        holds_cleaned_data = bool(v9.read_meta(path).get("curation"))
    except Exception:  # noqa: BLE001 - not a v9 file, so not one we saved cleaned data in
        holds_cleaned_data = False
    if not holds_cleaned_data:
        raise ValueError(f"{path} exists and does not hold cleaned data. Save the cleaned data under another name.")


def run_on_original(cell: "CellpyCell", change: Callable):
    """Run ``change``, which adds raw rows to ``cell``, on the original data, and apply the recipe again.

    Returns what ``change`` returns; a false value means that no rows were
    added. If anything fails, the cell is as it was before.
    """
    cleaned, load_marker, source_complete = cell.data, cell._load_marker, cell.source_complete
    recipe = _recipe(cleaned)
    cell.data = _copy_data(cleaned)
    try:
        _put_original_back(cell)
        result = change()
        if result:
            _apply_recipe(cell, recipe)
    except BaseException:
        cell.data, cell._load_marker, cell.source_complete = cleaned, load_marker, source_complete
        raise
    if not result:
        # Same rows, but the size and time of the raw file may have been noted.
        cleaned.raw_data_files = cell.data.raw_data_files
        cleaned.raw_data_files_length = cell.data.raw_data_files_length
        cell.data = cleaned
    return result


def _recipe(data) -> List[dict]:
    return getattr(data, "cleaning_steps", None) or []


def _add_step(cell: "CellpyCell", name: str, params: dict) -> "CellpyCell":
    """A new cell with one more step in its recipe."""
    _check_can_be_cleaned(cell)
    new_cell = _copy_cell(cell)
    if not new_cell.data.has_steps:
        # The step table renumbers the cycles if cycle_opening is set; that belongs to the original.
        new_cell.make_step_table()
    record = asdict(
        CleaningStep(
            name=name,
            params=params,
            timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            cellpy_version=cellpy.__version__,
        )
    )
    _apply_recipe(new_cell, [record])
    return new_cell


def _check_can_be_cleaned(cell: "CellpyCell") -> None:
    data = cell.data
    refuse_only_processed(data, "cleaning")
    if not cell.native_schema:
        raise ValueError("cleaning needs a native-schema cell (the cellpy 2 default)")
    if not data.has_data:
        if getattr(data, "_raw_source", None):
            raise ValueError(
                "this cell was opened with load_raw=False, so it has no raw data to clean. "
                "Open the file again without load_raw=False."
            )
        raise ValueError("this cell has no raw data to clean")


def _apply_recipe(cell: "CellpyCell", recipe: List[dict]) -> None:
    """Apply the steps to ``cell`` and add them to its recipe. In place."""
    data = cell.data
    raw = data.raw
    for record in recipe:
        n_rows = len(raw)
        raw = CLEANING_STEPS[record["name"]](raw, cell.schema.raw, **record["params"])
        logger.info(f"{record['name']}: {n_rows} -> {len(raw)} raw rows")
    if data._original_raw is None:
        data._original_raw = data.raw
    data.raw = raw
    data.cleaning_steps = [*_recipe(data), *recipe]
    _remake_tables(cell)


def _put_original_back(cell: "CellpyCell") -> None:
    """Make ``cell`` an uncleaned cell again. In place."""
    data = cell.data
    data.raw = data._original_raw
    data._original_raw = None
    data.cleaning_steps = []
    _remake_tables(cell)


def _remake_tables(cell: "CellpyCell") -> None:
    """Make the step table and summary from the raw data, with the same additions as before."""
    find_ir = summaries.summary_has_ir(cell)
    has_step_ir = summaries.has_step_ir(cell)
    extras = summary_extras.optional_summary_columns(cell)
    cell.make_step_table()
    cell.make_summary(find_ir=find_ir, calculate_ir=has_step_ir)
    summary_extras.remake_optional_summary_columns(cell, extras)


def _copy_cell(cell: "CellpyCell") -> "CellpyCell":
    """A cell of its own: changing one of the two does not change the other."""
    new_cell = copy.copy(cell)
    new_cell.core = copy.copy(cell.core)
    new_cell.cellpy_units = copy.deepcopy(cell.cellpy_units)
    new_cell.output_units = copy.deepcopy(cell.output_units)
    new_cell.data = _copy_data(cell.data)
    return new_cell


def _copy_data(data):
    """A copy of ``data``. The frames share memory until one of them is changed (pandas copy-on-write)."""
    new_data = copy.copy(data)
    for name, value in vars(data).items():
        if isinstance(value, externals.pandas.DataFrame):
            setattr(new_data, name, value.copy(deep=False))
        elif name != "logger":
            setattr(new_data, name, copy.deepcopy(value))
    return new_data
