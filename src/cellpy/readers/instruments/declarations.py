"""Loader declarations — normalization described, not coded.

A loader keeps the part that is genuinely hard and vendor-specific (parsing the
file) and *declares* everything after it: which vendor column is which native
column, what the units are, how timestamps should be read, and — the dangerous
one — what reset granularity the vendor's cumulative columns use.

Declarations are validated **when they are constructed**, which is when the
configuration module is imported. A typo'd native column name is then an import
error naming the typo, instead of a confusing failure in the middle of someone's
load six months later (loader plan §2.2).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Callable, Mapping

from cellpy.parameters.cell_schema import default_schema
from cellpycore.units import CellpyUnits, validate_units

from cellpy.exceptions import LoaderError

#: ``aux_<quantity>_<name>`` — the harmonized-raw auxiliary naming scheme.
_AUX_PATTERN = re.compile(r"^aux_(temperature|potential|pressure|resistance)_\w+$")

#: The forms a ``date_time`` passthrough can take; see ``datetime_kind``.
DATETIME_KINDS = frozenset(
    {"datetime", "string", "epoch_seconds", "excel_serial", "arbin_epoch"}
)


class ResetGranularity(StrEnum):
    """How often a vendor's cumulative column resets to zero.

    The harmonized-raw target is **cycle-cumulative**: within a cycle the value
    accumulates across that cycle's steps for its direction, and resets at each
    cycle boundary. ``harmonize()`` converts the other two granularities to it.

    Getting this wrong does not raise — it silently changes every capacity in
    the dataset. It is declared per column, and the property test in
    ``tests/test_harmonize.py`` is what actually catches a wrong declaration.
    """

    #: Resets every step. Converted by accumulating step totals within a cycle.
    PER_STEP = "per_step"
    #: Resets every cycle. Already the target convention — left alone.
    PER_CYCLE = "per_cycle"
    #: Never resets. Converted by subtracting each cycle's starting value.
    PER_TEST = "per_test"


@dataclass(frozen=True)
class LoaderDeclarations:
    """Everything ``harmonize()`` needs to turn a vendor frame into native raw.

    Args:
        column_map: vendor column name → native ``RawCols`` name. Vendor
            columns not mentioned here are dropped; native names must exist.
        raw_units: the units the *file* is in, as a validated ``CellpyUnits``.
        timezone: IANA zone for naive vendor timestamps. ``None`` means "treat
            naive timestamps as **UTC**" (aligning
            with ``cellpycore.timestamps``) — recorded on ``TestMeta.time_zone``
            so the assumption is visible later. Set it when the cycler's local
            zone is known, so absolute times are correct rather than assumed.
        reset_granularity: native cumulative column → its granularity in the
            vendor file. Columns not listed are assumed already cycle-
            cumulative, which is the common case and the target convention.
        aux_map: vendor column → ``aux_<quantity>_<name>``.
        passthrough: vendor column → the name it keeps, for data the native
            schema has no column for. See the note below.
        post_hooks: callables applied to the vendor frame *before* renaming,
            for quirks no declaration can express (e.g. Maccor's single
            signed capacity column that must be split by direction).

    **On ``passthrough``.** ``harmonize()`` drops undeclared columns, which is
    what stops vendor junk leaking into native frames. But some real
    measurements have no native column *yet* — energies are the live
    example, and ``date_time`` may never get one. Dropping those
    would lose data that the current ``to_native()`` path preserves, so they
    are carried through under a stated name instead.

    This is deliberately a transitional escape hatch, and it is derived rather
    than hand-written (see ``declarations_from_configuration``): when the
    legacy⇄native mapping gains an entry, that column moves from
    ``passthrough`` into ``column_map`` on its own, with no loader edit.
    """

    column_map: Mapping[str, str]
    raw_units: CellpyUnits
    timezone: str | None = None
    reset_granularity: Mapping[str, ResetGranularity] = field(default_factory=dict)
    aux_map: Mapping[str, str] = field(default_factory=dict)
    passthrough: Mapping[str, str] = field(default_factory=dict)
    post_hooks: tuple[Callable, ...] = ()
    #: Vendor columns the loader knows about and deliberately discards
    #: (state flags already consumed by a post hook, trailing-separator
    #: artifacts, ...). harmonize() drops every undeclared column either way;
    #: listing one here only suppresses the unrecognised-column warning
    #: (#560 decision, 2026-07-20: unknown vendor columns are warn + drop).
    dropped: tuple[str, ...] = ()
    #: Native columns whose vendor form is an elapsed-time **string**
    #: (``"00:01:00"``, ``"0d 00:01:00.00"``) rather than a number of seconds.
    #: Parsed to float seconds by ``harmonize()``.
    #:
    #: This is not a nicety: the schema dtype for these columns is Float64, so
    #: without it the cast turns every value into null — the whole column, with
    #: no error. Neware and Maccor both ship such columns, which is why it is a
    #: framework feature rather than a per-loader post hook.
    duration_columns: tuple[str, ...] = ()
    #: How the ``date_time`` passthrough encodes its absolute timestamp, so
    #: ``harmonize()`` can parse it and derive the required ``epoch_time_utc``
    #: (int64 ns UTC). ``None`` means the loader carries no absolute timestamp.
    #: One of `DATETIME_KINDS`:
    #:
    #: - ``"datetime"``  — already a polars ``Datetime`` (pec).
    #: - ``"string"``    — a wall-clock string; parsed with ``pandas.to_datetime``
    #:   to match the legacy ``convert_date_time_to_datetime`` exactly (maccor's
    #:   US ``MM/DD/YYYY`` and neware's ISO both go through the same parser).
    #: - ``"epoch_seconds"`` — float seconds since the Unix epoch.
    #: - ``"excel_serial"``  — Excel serial days (arbin ``.res``).
    #: - ``"arbin_epoch"``   — integer 100 ns ticks since the Unix epoch, the
    #:   form the Arbin SQL Server / h5 exports use (``epoch seconds x 1e7``).
    datetime_kind: str | None = None
    #: Whole-file context when one raw file is harmonized in row chunks
    #: (``harmonize.ResetState``); ``None`` for a whole-file read.
    reset_state: Any = None
    #: Keep the value of a per-cycle counter that restarts once inside a cycle and
    #: counts nothing more there. ``False`` for a loader that can read a file in
    #: chunks: a chunk does not show what the counter does later in the cycle, and
    #: the chunks must give the same result as a whole-file read.
    keep_restarted_counters: bool = True

    def __post_init__(self) -> None:
        self._validate()

    # -- validation ------------------------------------------------------------
    def _validate(self) -> None:
        native_names = set(default_schema().raw.ordered_names())

        declared_vendor = (
            set(self.column_map) | set(self.aux_map) | set(self.passthrough)
        )
        both = sorted(set(self.dropped) & declared_vendor)
        if both:
            raise LoaderError(
                f"columns listed as both declared and dropped: {both} - a "
                "column is either mapped somewhere or deliberately discarded, "
                "not both"
            )

        unknown = sorted(set(self.column_map.values()) - native_names)
        if unknown:
            raise LoaderError(
                f"column_map targets columns that are not in the harmonized-raw "
                f"schema: {unknown}. Native columns are {sorted(native_names)}."
            )

        targets = list(self.column_map.values())
        duplicated = sorted({name for name in targets if targets.count(name) > 1})
        if duplicated:
            raise LoaderError(
                f"column_map maps more than one vendor column onto {duplicated}; "
                f"the later one would silently win."
            )

        try:
            validate_units(self.raw_units)
        except Exception as exc:
            raise LoaderError(f"raw_units is not a valid unit spec: {exc}") from exc

        bad_granularity = sorted(
            column for column in self.reset_granularity if column not in native_names
        )
        if bad_granularity:
            raise LoaderError(
                f"reset_granularity refers to columns that are not in the "
                f"harmonized-raw schema: {bad_granularity}."
            )

        undeclared = sorted(
            column
            for column in self.reset_granularity
            if column not in set(self.column_map.values())
        )
        if undeclared:
            raise LoaderError(
                f"reset_granularity declares {undeclared}, which column_map never "
                f"produces; the declaration would have no effect."
            )

        shadowing = sorted(set(self.passthrough.values()) & native_names)
        if shadowing:
            raise LoaderError(
                f"passthrough keeps {shadowing} under a name the native schema "
                f"already owns; map those in column_map instead so they are "
                f"cast and validated like any other native column."
            )

        bad_durations = sorted(
            column
            for column in self.duration_columns
            if column not in set(self.column_map.values())
        )
        if bad_durations:
            raise LoaderError(
                f"duration_columns declares {bad_durations}, which column_map "
                f"never produces; the declaration would have no effect."
            )

        if self.datetime_kind is not None and self.datetime_kind not in DATETIME_KINDS:
            raise LoaderError(
                f"datetime_kind {self.datetime_kind!r} is not one of "
                f"{sorted(DATETIME_KINDS)}."
            )

        bad_aux = sorted(
            target for target in self.aux_map.values() if not _AUX_PATTERN.match(target)
        )
        if bad_aux:
            raise LoaderError(
                f"aux_map targets {bad_aux} do not follow the "
                f"aux_<quantity>_<name> scheme (quantity is one of temperature, "
                f"potential, pressure, resistance)."
            )

    # -- convenience -----------------------------------------------------------
    @property
    def native_columns(self) -> tuple[str, ...]:
        """Native columns this loader produces, aux included."""
        return tuple(self.column_map.values()) + tuple(self.aux_map.values())

    @property
    def all_columns(self) -> tuple[str, ...]:
        """Every column the loader emits, passthrough included."""
        return self.native_columns + tuple(self.passthrough.values())
