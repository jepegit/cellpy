"""The instrument-loader contract.

One formal contract every loader satisfies — built-in or third-party — so the
framework can discover, validate and route loaders without knowing anything
about the vendor formats behind them.

The contract is a `Protocol`, **not** a base class. A third-party
loader inherits nothing and imports nothing from cellpy; conformance is
structural. That is what makes an out-of-tree loader a first-class citizen
rather than a special case (architecture plan §5.1.1).

``load()`` **always returns a tuple**, even for a single test
-------------------------------------------------------------
Maintainer decision, 2026-07-19, frozen with the Protocol in 2.0: every caller
writes one unpacking path, and a format that grows multi-test support later
does not silently become a breaking change for its consumers. A loader for a
single-test format returns a 1-tuple.

What a loader fills in, and what it must not
---------------------------------------------
A loader fills only what the *file* actually knows. Provenance — where the file
came from, when it was read, what identity it was given — is stamped by the
framework, because the loader is not in a position to know it. A draft
``TestMeta`` arriving with ``source_uri`` already set is a contract violation,
and the conformance kit rejects it (architecture plan §5.1.3).

An optional second protocol, `SupportsIncrementalLoad`, lets a loader
re-read from a `LoadMarker`. It is not part of `InstrumentLoader`. Loaders
that cannot do a cheap partial read omit it, and a later ``update()`` falls
back to a full reload. cellpycore never sees the marker; overlap trimming
stays in ``update_data``.

Another optional protocol, `SupportsChunkedRead`, lets a loader read one
source a bounded number of rows at a time (``chunk_rows``). The streaming
builder routes on it, never on the instrument name.

See also
--------
``cellpy.readers.instruments.registry`` (discovery and routing) and
``cellpy.readers.instruments.testing`` (the conformance kit).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Protocol, runtime_checkable

if TYPE_CHECKING:  # pragma: no cover - typing only
    import polars as pl
    from cellpycore.metadata.models import CellMeta, TestMeta
    from cellpycore.units import CellpyUnits


@dataclass(frozen=True, slots=True)
class LoaderResult:
    """One test's worth of parsed data, on its way into the framework.

    Attributes:
        raw: the harmonized-raw frame — native ``RawCols`` names,
            ``epoch_time_utc`` as int64 ns UTC, ``datapoint_num`` as a
            *column* (never an index).
        raw_units: a validated ``CellpyUnits``; every label pint-parsable.
            Never an ad-hoc dict and never float scale factors.
        test_meta: a **draft** ``TestMeta`` — only fields the source file
            knows. Provenance fields must be left empty for the framework.
        cell_meta: an optional partial ``CellMeta``, for the rare file that
            carries masses or areas.
        warnings: non-fatal notes the framework surfaces to the user. A
            *fatal* problem is a ``LoaderError``, never a partial result.
    """

    raw: "pl.DataFrame"
    raw_units: "CellpyUnits"
    test_meta: "TestMeta"
    cell_meta: "CellMeta | None" = None
    warnings: tuple[str, ...] = field(default=())


class LoaderCapabilities(Protocol):
    """The class-level metadata the registry routes on.

    Kept in its own Protocol for a language reason: a ``runtime_checkable``
    Protocol carrying **non-method** members cannot be used with
    ``issubclass()``, and the registry must check a loader *class* without
    instantiating it. So the runtime structural check lives on
    `InstrumentLoader` (methods only) and these attributes are validated
    explicitly by the registry, which can also say precisely which one is
    missing. Use this Protocol for static typing.
    """

    #: Loader id, unique within the registry, e.g. ``"arbin_res"``.
    name: ClassVar[str]
    #: The instrument family, e.g. ``"arbin"``. Several loaders may share one.
    instrument: ClassVar[str]
    #: Suffixes this loader can route on, lowercase and dotted, e.g. ``(".res",)``.
    supported_suffixes: ClassVar[tuple[str, ...]]


@runtime_checkable
class InstrumentLoader(Protocol):
    """Structural contract for instrument loaders — the behaviour half.

    Implementations need not import or inherit anything from cellpy. Register
    via the ``cellpy.loaders`` entry-point group; see
    `registry`.

    A conforming loader also declares the `LoaderCapabilities`
    attributes (``name``, ``instrument``, ``supported_suffixes``); they are not
    members of *this* Protocol only so that ``issubclass()`` keeps working —
    the registry validates them separately and rejects a loader that omits
    them.

    Loaders must be **stateless across calls**: two ``load()`` calls on the
    same source give equal results, and nothing from one call leaks into the
    next. The registry routes on the class-level capability attributes without
    instantiating, so those must not depend on instance state.
    """

    def can_load(self, source: Path) -> bool:
        """Cheap sniff — suffix or magic bytes. Must not fully parse the file.

        The registry calls this while choosing between candidates, so a slow
        implementation makes every load slow. The conformance kit puts a time
        budget on it.
        """
        ...

    def load(
        self,
        source: Path,
        *,
        instrument_config: object | None = None,
        **kwargs: object,
    ) -> tuple[LoaderResult, ...]:
        """Parse one source into one result per test it contains.

        Args:
            source: a **local** path. The framework has already resolved any
                remote/OtherPath source to a local copy — a loader never
                encodes ssh or scheme semantics (architecture plan §5.1.8).
            instrument_config: the typed per-instrument configuration model,
                when the framework has one for this loader.
            **kwargs: loader-specific knobs. Unknown ones must be ignorable,
                so that a caller passing a knob meant for another loader is
                not an error.

        Returns:
            One `LoaderResult` per test in the source — always a tuple,
            length 1 for single-test formats.

        Raises:
            LoaderError: wrapping any vendor parse failure. Never return a
                partial or empty result to signal failure (conventions §1).
        """
        ...


@dataclass(frozen=True, slots=True)
class LoadMarker:
    """Where a previous incremental read stopped.

    Every field is optional. ``load_since(..., marker=None)`` and a marker
    with every field unset both mean "nothing stored yet": return every row.
    A loader sets the one field its source can seek on.

    Attributes:
        last_source_datapoint_num: last raw ``source_datapoint_num`` already
            stored. Core ``update_data`` trims overlap on this column, then
            on ``datapoint_num``.
        byte_offset: byte position for a text or csv re-read.
        row_count: rows already consumed, for sources that seek by row.
    """

    last_source_datapoint_num: int | None = None
    byte_offset: int | None = None
    row_count: int | None = None


@dataclass(frozen=True, slots=True)
class IncrementalChunk:
    """Rows read since a marker, plus the marker for the next call.

    Attributes:
        new_raw: native-schema raw rows. May overlap the tail of the
            existing raw frame. Overlap is trimmed by ``update_data``, not
            by the loader.
        marker: position to store for the next ``load_since``.
        complete: loader hint that the test has ended. Not a guarantee.
    """

    new_raw: "pl.DataFrame"
    marker: LoadMarker
    complete: bool = False


@runtime_checkable
class SupportsIncrementalLoad(Protocol):
    """Optional capability: re-read a source from a marker.

    Not part of `InstrumentLoader`. A loader that cannot do a cheap partial
    read omits this protocol. Structural, like `InstrumentLoader`: no base
    class is required, and the Protocol stays methods-only so
    ``issubclass`` works.
    """

    def load_since(self, source: Path, marker: LoadMarker | None) -> IncrementalChunk:
        """Return rows appended since ``marker``.

        Args:
            source: a local path. Remote sources are resolved before this
                call, same as `InstrumentLoader.load`.
            marker: previous position, or ``None`` when nothing has been
                read yet (return every row).

        Returns:
            The new rows (tail overlap allowed) and the marker to persist.
        """
        ...


class ChunkReader(Protocol):
    """One chunked read of one source, as `SupportsChunkedRead` hands it out.

    For static typing and documentation; the framework does not check it at
    runtime. The reader goes to the loader as the ``chunked`` keyword of
    ``load`` (``cellpy.get(..., chunked=reader)``); the load then holds only
    the first chunk of rows, and `next_frame` gives the others. A chunk ends
    wherever its last row is, also inside a cycle or a step; the streaming
    builder folds the chunks into the cell (``cellpy.readers.streaming``).

    The reader carries the state a whole-file read would compute once and
    every chunk needs to harmonize the same way: a pre-pass over the source
    fills `shift_cycles` and `reset_state` before the first chunk is parsed.
    Together the chunks must equal a whole-file read.

    Optional attributes the builder looks for with ``getattr``:
    ``polars_fold`` (chunks are folded as polars frames) and
    ``int_columns`` (float columns found to hold integers only).
    """

    #: the loader instance, once the load has started the read
    loader: object
    #: the pre-pass found zero-based cycles: every chunk shifts them by one
    shift_cycles: bool

    def reset_state(self, column_map: dict) -> object:
        """The ``harmonize.ResetState`` shared by every chunk of the source."""
        ...

    def next_frame(self) -> "pl.DataFrame | None":
        """The harmonized native frame of the next chunk (``None`` at the end)."""
        ...

    def close(self) -> None:
        """Release the source early (`next_frame` releases it at the end)."""
        ...

    def finish(self, data: object) -> None:
        """Make ``data``'s record of the source cover all its rows."""
        ...


@runtime_checkable
class SupportsChunkedRead(Protocol):
    """Optional capability: read one source ``chunk_rows`` rows at a time.

    Not part of `InstrumentLoader`. ``cellpy.get(..., chunk_rows=)``,
    ``build_cellpy_file(..., chunk_rows=)`` and auto-chunking work for the
    loaders that have it and raise ``ValueError`` for the others.
    Methods-only, so ``issubclass`` works on a loader class: the framework
    checks the class without instantiating it.
    """

    @classmethod
    def chunked_reader(cls, chunk_rows: int) -> ChunkReader:
        """A new `ChunkReader` for one source.

        Args:
            chunk_rows: the most rows a chunk holds; a positive integer
                (``ValueError`` otherwise).
        """
        ...
