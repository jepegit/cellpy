"""The ``Batch`` object returned by ``cellpy.batch.load``.

Implementation module for `Batch`, `load`, `from_journal`,
and `from_cells`. Import those from ``cellpy.batch``, not from here.
"""

from __future__ import annotations

import logging
import os
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import fields, replace
from pathlib import Path
from typing import Any

import polars as pl

from cellpy.batch import aggregate, qc
from cellpy.batch.journal import (
    FILENAME,
    Journal,
    journal_from_frame,
    read_journal,
    write_journal,
)
from cellpy.batch.layout import BatchPaths, ensure_dirs
from cellpy.batch.policy import LoadPolicy, SourcePreference
from cellpy.batch.result import BatchResult
from cellpy.batch.progress import progress_scope
from cellpy.batch.runner import run
from cellpy.batch.store import CellStore
from cellpy.internals.progress import emit
from cellpy.parameters.internal_settings import get_headers_journal

_log = logging.getLogger(__name__)
_HDR_JOURNAL = get_headers_journal()
_CELLPY_FILE_COL = _HDR_JOURNAL["cellpy_file_name"]
_EXPORT_KWARGS = frozenset({"export_cycles", "export_raw", "export_ica"})
_EXPORT_KWARGS_WARNED = False
_MAX_LISTED_CELLS = 8


def _known_cells_hint(known: Sequence[str]) -> str:
    """Name the batch's cells for an unknown-label error or warning."""
    if not known:
        return "This batch has no cells."
    listed = ", ".join(repr(name) for name in known[:_MAX_LISTED_CELLS])
    if len(known) > _MAX_LISTED_CELLS:
        listed += f", … ({len(known)} cells in total)"
    return f"Known cells: {listed} (see b.cell_names)."


def _is_cell(value: Any) -> bool:
    """Duck-type test used everywhere a cell is read: it exposes ``.data``.

    Deliberately not ``isinstance(value, CellpyCell)`` -- consumers only ever
    reach for ``cell.data.summary`` / ``.steps`` / ``.raw``, so anything cell
    shaped (including test doubles) is legitimate here.

    Asks the *type*, never the instance: ``CellpyCell.data`` is a property that
    raises ``NoDataFound`` on a cell with nothing loaded yet, which would make
    an instance-level ``hasattr`` both raise and answer "not a cell".
    """
    return hasattr(type(value), "data") or "data" in getattr(value, "__dict__", {})


def _not_a_cell_message(offenders: Sequence[tuple[str, Any]]) -> str:
    """Name the values that are not cells, with the type that arrived."""
    listed = ", ".join(
        f"{label!r} ({type(value).__name__})"
        for label, value in offenders[:_MAX_LISTED_CELLS]
    )
    if len(offenders) > _MAX_LISTED_CELLS:
        listed += f", … ({len(offenders)} values in total)"
    message = (
        f"from_cells got values that are not cells: {listed}. "
        "A cell is what cellpy.get(...) returns."
    )
    if any(isinstance(value, (str, os.PathLike)) for _, value in offenders):
        message += (
            " A path is not a cell -- load it first with cellpy.get(path). "
            "Note that example_data.rate_file() hands back a path while "
            "example_data.cellpy_file() hands back a cell."
        )
    return message


class Batch:
    """A loaded experiment: journal, cells, summaries, and a summary plot.

    Typical use::

        from cellpy import batch
        b = batch.load(name="exp", project="proj")
        b.summaries
        b.cells["cell_01"]
        b.plot()
        b.result.report()

    Attributes:
        journal: The `Journal` (pages + session).
        policy: The `LoadPolicy` used on the last load.
        pages (polars.DataFrame): Journal table (filename, mass, group, …).
        cell_names (list[str]): Labels in journal order.
        cells: Lazy `CellStore` of ``CellpyCell`` objects.
        summaries (polars.DataFrame): Combined per-cycle summaries.
        result: `BatchResult` from the last ``update``.
    """

    def __init__(
        self,
        journal: Journal,
        policy: LoadPolicy | None = None,
        _db: dict | None = None,
    ) -> None:
        self.journal = journal
        self.policy = policy or LoadPolicy()
        self._store = CellStore()
        self._result: BatchResult | None = None
        self._summaries: pl.DataFrame | None = None
        self._db = _db  # deferred db-read config for create_journal()

    @classmethod
    def from_db(
        cls, name: str, project: str, policy: LoadPolicy | None = None, **db_kwargs
    ) -> "Batch":
        """Build a batch by reading a database (Excel or JSON)."""
        from cellpy.batch.db import journal_from_db

        return cls(journal_from_db(name, project, **db_kwargs), policy=policy)

    @classmethod
    def from_source(
        cls,
        source: str | Any,
        key: str | None = None,
        *,
        kind: str = "tag",
        project: str | None = None,
        name: str | None = None,
        policy: LoadPolicy | None = None,
        file_search: bool = True,
        file_search_kwargs: Mapping[str, Any] | None = None,
        strict: bool = True,
        **extra: Any,
    ) -> "Batch":
        """Build a batch from an external metadata source's records (#1107).

        One journal row per record: cell metadata (mass, area, loading,
        nom_cap, cycle_mode) from the record and, when the source knows them,
        the raw / ``.cellpy`` files to open — ``filefinder`` runs only for
        records without file pointers (``file_search=False`` skips even that
        and leaves those paths ``None``).

        Args:
            source: registered source name (``"batbase"``) or a source object.
            key: lookup value (a tag, a project, a cell name ...).
            kind: what ``key`` is; ``"tag"`` by default for a batch.
            project: journal project; also scopes the source lookup
                (``MetaQuery.project``). Defaults to the source name.
            name: journal name (defaults to ``<source>_<kind>_<key>``).
            policy: `LoadPolicy` for the later ``update()``.
            file_search: search for files when a record has no pointers.
            file_search_kwargs: forwarded to the search (``pre_path``, ...).
            strict: raise when the source is unknown / unreachable (default
                True here — a batch cannot be built without the records).
            **extra: source-specific filters (``MetaQuery.extra``).

        Raises:
            NoDataFound: the source had no record for the query.
        """
        from cellpy.batch.source import default_batch_name, journal_from_records
        from cellpy.exceptions import NoDataFound
        from cellpy.readers.metadata_sources import MetaQuery, fetch_meta

        query = MetaQuery(key=key, kind=kind, project=project, extra=extra)
        records = fetch_meta(source, query, strict=strict)
        source_name = source if isinstance(source, str) else getattr(source, "name", str(source))
        if not records:
            raise NoDataFound(
                f"metadata source {source_name!r} has no records for {query.describe()}"
            )
        journal = journal_from_records(
            records,
            source_name=source_name,
            name=name or default_batch_name(source_name, kind, key),
            project=project or source_name,
            file_search=file_search,
            file_search_kwargs=file_search_kwargs,
        )
        return cls(journal, policy=policy)

    @classmethod
    def from_cells(
        cls,
        cells: Mapping[str, Any] | Sequence[Any],
        *,
        groups: Mapping[str, Any] | None = None,
        sub_groups: Mapping[str, Any] | None = None,
        group_labels: Mapping[Any, str] | None = None,
        selected: Mapping[str, bool] | None = None,
        name: str = "in_memory",
        project: str = "in_memory",
        policy: LoadPolicy | None = None,
    ) -> "Batch":
        """Build a batch from already-loaded ``CellpyCell`` objects.

        The pieces a batch needs -- a journal ``pages`` frame (polars, keyed by
        ``filename``) plus a populated cell store -- are constructed here, so a
        GUI/notebook holding cells in memory can feed them straight to
        `collect_summaries` / ``collect_cycles`` or
        ``batch.plot()`` without writing a journal to disk.

        Args:
            cells: ``{label: CellpyCell}`` or a sequence of cells (labels are
                taken from ``cell.cell_name``, falling back to ``cell_001`` ...,
                de-duplicated).
            groups / sub_groups: optional ``{label: value}`` maps (defaults:
                group 1 for all; sub_group 1..N).
            group_labels: optional ``{group: display label}`` map.
            selected: optional ``{label: bool}`` (defaults True) for the journal
                ``selected`` column.
            name / project: journal name/project.

        Raises:
            ValueError: if any value is not a cell. Collections used to narrow
                silently around such a value (#939), which reads downstream as
                a plot with fewer lines than the caller has cells.
        """
        if isinstance(cells, Mapping):
            cell_map: dict[str, Any] = dict(cells)
        else:
            cell_map = {}
            for i, cell in enumerate(cells, start=1):
                label = getattr(cell, "cell_name", None) or f"cell_{i:03d}"
                base, n = label, 1
                while label in cell_map:
                    n += 1
                    label = f"{base}_{n}"
                cell_map[label] = cell

        offenders = [(lbl, val) for lbl, val in cell_map.items() if not _is_cell(val)]
        if offenders:
            raise ValueError(_not_a_cell_message(offenders))

        labels = list(cell_map)
        groups = dict(groups or {})
        sub_groups = dict(sub_groups or {})
        selected = dict(selected or {})

        group_col = [groups.get(lbl, 1) for lbl in labels]
        pages_data: dict[str, list] = {
            FILENAME: labels,
            "group": group_col,
            "sub_group": [sub_groups.get(lbl, i) for i, lbl in enumerate(labels, 1)],
            "label": labels,
            "selected": [bool(selected.get(lbl, True)) for lbl in labels],
        }
        if group_labels:
            gl = dict(group_labels)
            pages_data["group_label"] = [gl.get(g) for g in group_col]

        pages = pl.DataFrame(pages_data)
        batch = cls(Journal(name=name, project=project, pages=pages), policy=policy)
        batch._store = CellStore.from_cells(cell_map)
        return batch

    # -- data surface ----------------------------------------------------
    @property
    def pages(self) -> pl.DataFrame:
        """Journal table (filename, mass, group, raw_file_names, …)."""
        return self.journal.pages

    @property
    def cell_names(self) -> list[str]:
        """Cell labels in journal order."""
        return self.journal.cell_names

    @property
    def cells(self) -> CellStore:
        """Loaded cells, keyed by label (``b.cells['cell_01']``)."""
        return self._store

    @property
    def result(self) -> BatchResult | None:
        """Per-cell load outcomes from the last ``update`` / ``load``.

        Use ``b.result.report()`` for a tidy frame (outcome, source, error).
        """
        return self._result

    def update(
        self,
        on_progress=None,
        executor: str = "serial",
        progress=None,
        live: bool = False,
        **overrides
    ) -> BatchResult:
        """Load every cell, caching them in the store.

        ``live=True`` does not reload: it calls ``CellpyCell.update()`` on
        every loaded cell instead (see `refresh`) and returns the unchanged
        ``result``; ``overrides`` are then forwarded to the cells' ``update``.

        ``executor`` is ``"serial"`` (default), ``"threads"`` or ``"processes"``.
        ``"threads"`` mainly speeds up *reopening* cells from local ``.cellpy``
        files; a first load of remote raw files does not overlap on the wire,
        and ``"processes"`` usually loses to spawn overhead on Windows.
        Process workers strip live cells; a raw load is written to ``.cellpy``
        in the worker so ``save_cellpy=True`` can persist without ``None.save``.
        ``progress`` is ``None`` (auto: TTY or Jupyter), ``False`` (off),
        ``True`` (force), or a callable that receives progress events.
        ``on_progress(i, n, result)`` still wins when set (3-arg callback).
        Known `LoadPolicy` fields in ``overrides`` update the policy;
        unknown (legacy) kwargs like ``testing`` are forwarded to the loader
        (``cellpy.get``) via ``loader_kwargs``.
        """
        if live:
            self.refresh(**overrides)
            return self._result
        policy = self.policy
        if overrides:
            known = {f.name for f in fields(LoadPolicy)}
            policy_over = {k: v for k, v in overrides.items() if k in known}
            extra = {k: v for k, v in overrides.items() if k not in known}
            if policy_over:
                policy = replace(policy, **policy_over)
            if extra:
                policy = replace(
                    policy, loader_kwargs={**policy.loader_kwargs, **extra}
                )
        with progress_scope(progress, len(self.cell_names), executor):
            self._result = run(
                self.journal, policy, on_progress=on_progress, executor=executor
            )
        self._store = _store_from_result(self._result, self.journal)
        self._summaries = None
        self._stamp_external_links()
        return self._result

    def _stamp_external_links(self) -> None:
        """Copy ``session["external_links"]`` onto the loaded cells (#1107).

        A batch built by `from_source` keeps one `ExternalLink` per label in
        the journal session; after a load each cell gets its link so "where
        did this mass come from?" answers the same as on the `cellpy.get`
        source path. Values are **not** re-applied (journal precedence stays).
        """
        from cellpy.batch.source import SESSION_KEY
        from cellpy.readers.metadata_sources import ExternalLink

        links = (self.journal.session or {}).get(SESSION_KEY) or {}
        if not links:
            return
        for label, payload in links.items():
            if not self._store.is_loaded(label):
                continue
            cell = self._store[label]
            try:
                link = ExternalLink.from_dict(payload)
                if getattr(cell.data, "external_links", None) is None:
                    cell.data.external_links = {}
                cell.data.external_links[link.source_name] = link
            except Exception as exc:  # noqa: BLE001 - never fail a load over a link
                _log.debug("from_source: could not stamp link on %r: %s", label, exc)

    def push_meta(self, source: str, labels: Sequence[str] | None = None, *, dry_run: bool = False) -> dict[str, Any]:
        """Tell an external source which files the cells were loaded from.

        Calls ``CellpyCell.push_meta`` on each cell; see there for what is
        sent. Nothing is sent unless you call this. One failing cell does not
        stop the others, but a source that is unknown, cannot receive
        metadata or refuses the credentials raises at once.

        Args:
            source: registered source name (``"batbase"``).
            labels: which cells (default: every loaded cell; cells of the
                journal that did not load are named in a warning).
            dry_run: only return what would be sent.

        Returns:
            ``{label: MetaRecord}`` with what was sent (or would be), or the
            exception object for a cell that failed.

        Raises:
            ValueError: a label is not a loaded cell.
        """
        from cellpy.readers.metadata_sources import MetadataSourceAuthError, get_push_source

        get_push_source(source)
        if labels is None:
            labels = list(self._store)
            not_loaded = [name for name in self.cell_names if name not in self._store]
            if not_loaded:
                _log.warning("push_meta: left out cells that are not loaded: %s", ", ".join(not_loaded))
        else:
            labels = [labels] if isinstance(labels, str) else list(labels)
            unknown = [label for label in labels if label not in self._store]
            if unknown:
                raise ValueError(f"push_meta: not loaded: {unknown}. {_known_cells_hint(list(self._store))}")

        outcome: dict[str, Any] = {}
        for label in labels:
            try:
                outcome[label] = self._store[label].push_meta(source, dry_run=dry_run)
            except MetadataSourceAuthError:
                raise
            except Exception as exc:  # noqa: BLE001 - reported per cell
                _log.error("push_meta: %s failed (%s)", label, exc)
                outcome[label] = exc
        return outcome

    def load(self, **overrides) -> BatchResult:
        """Load cells (alias of `update`, kept for the legacy surface).

        Takes the same ``executor`` / ``on_progress`` / ``progress`` / policy
        overrides as `update`, e.g. ``b.load(executor="threads")``.
        """
        return self.update(**overrides)

    def recalc(self, **overrides) -> BatchResult:
        """Reload every cell and remake step tables and summaries.

        Same kwargs as `update`.
        """
        return self.update(recalc=True, **overrides)

    # -- live refresh (#782) ---------------------------------------------
    def refresh(self, labels: Sequence[str] | None = None, raise_errors: bool = False, **update_kwargs) -> dict:
        """Pick up appended raw data on the loaded cells via ``CellpyCell.update()``.

        Only cells already in the store are touched (a lazy store never loads
        a cell just to refresh it); use `update` / `load` for a first load.
        The combined-summary cache is cleared when any cell changed, so
        ``summaries`` / ``plot()`` / collectors see the new data.

        Cells of a `from_source` batch whose record carried raw-file
        ``size`` / ``mtime`` skip the remote ``stat`` while those values match
        what was loaded (#1124); ``force=True`` reloads regardless.

        Args:
            labels: subset of cell labels (default: every loaded cell).
            raise_errors: re-raise a cell's ``update`` error instead of
                recording it (as the exception) in the returned map.
            **update_kwargs: forwarded to each ``CellpyCell.update`` (for
                example ``model=`` when the loader needs it, or ``force=True``).

        Returns:
            ``{label: changed}`` with ``True`` / ``False`` per cell, or the
            exception object for a cell whose refresh failed.
        """
        targets = list(labels) if labels is not None else [lbl for lbl in self._store if self._store.is_loaded(lbl)]
        outcome: dict[str, Any] = {}
        any_changed = False
        for label in targets:
            cell = self._store[label]
            try:
                changed = bool(cell.update(**update_kwargs))
            except Exception as exc:  # noqa: BLE001 - reported per cell
                if raise_errors:
                    raise
                _log.error("refresh: %s failed (%s)", label, exc)
                outcome[label] = exc
                continue
            outcome[label] = changed
            any_changed = any_changed or changed
        if any_changed:
            self._summaries = None
        return outcome

    def poll(
        self,
        interval: float = 60.0,
        on_update=None,
        until=None,
        max_polls: int | None = None,
        timeout: float | None = None,
        stop_when_complete: bool = True,
        raise_errors: bool = False,
        sleep=None,
        **update_kwargs,
    ):
        """Repeat `refresh` on an interval; rebuild summaries and report each tick.

        The batch counterpart of ``cellpy.utils.live.poll``. Every tick calls
        `refresh`; when any cell changed, ``summaries`` are rebuilt, the QC
        `report` is recomputed into ``last_report``, and ``on_update(batch,
        outcome)`` runs (``outcome`` is the `refresh` map).

        Stop conditions, checked before each wait: every loaded cell reports
        ``source_complete`` (``stop_when_complete``), ``until(batch)`` is true,
        ``max_polls`` ticks, or ``timeout`` seconds. ``KeyboardInterrupt``
        stops cleanly. Bookkeeping in the returned ``PollStatus`` (also on
        ``poll_status``).
        """
        import time

        from cellpy.utils.live import PollStatus

        sleep = sleep or time.sleep
        status = PollStatus()
        self.poll_status = status
        started = time.monotonic()

        def _all_complete() -> bool:
            loaded = [lbl for lbl in self._store if self._store.is_loaded(lbl)]
            return bool(loaded) and all(getattr(self._store[lbl], "source_complete", False) for lbl in loaded)

        try:
            while status.stopped_by is None:
                if stop_when_complete and _all_complete():
                    status.stopped_by = "complete"
                elif until is not None and until(self):
                    status.stopped_by = "until"
                elif max_polls is not None and status.polls >= max_polls:
                    status.stopped_by = "max_polls"
                elif timeout is not None and time.monotonic() - started >= timeout:
                    status.stopped_by = "timeout"
                if status.stopped_by is not None:
                    break
                sleep(interval)
                status.polls += 1
                outcome = self.refresh(raise_errors=raise_errors, **update_kwargs)
                failed = [exc for exc in outcome.values() if isinstance(exc, BaseException)]
                if failed and not raise_errors:
                    status.stopped_by, status.error = "error", failed[0]
                    break
                if any(v is True for v in outcome.values()):
                    status.updates += 1
                    self.combine_summaries()
                    self.last_report = self.report()
                    if on_update is not None:
                        on_update(self, outcome)
        except KeyboardInterrupt:
            status.stopped_by = "interrupted"
        _log.info("poll: finished %s", status)
        return status

    @property
    def summaries(self) -> pl.DataFrame:
        """Combined per-cycle summary frame across the batch (cached)."""
        if self._summaries is None:
            self._summaries = aggregate.combine_summaries(self._store, self.journal)
        return self._summaries

    def combine_summaries(self, **_kwargs) -> pl.DataFrame:
        """Rebuild and return the combined summary frame (clears the cache)."""
        self._summaries = aggregate.combine_summaries(self._store, self.journal)
        return self._summaries

    @property
    def tests(self) -> pl.DataFrame:
        """Per-test metadata across the batch (tidy long-format).

        One row per (cell, ``test_id``) with the native ``TestMeta`` fields plus
        ``cell``/``group``/``sub_group`` keys -- the per-test records a merged
        (campaign) cell carries. Empty frame if no cell exposes test metadata.
        """
        return aggregate.combine_tests(self._store, self.journal)

    def make_summaries(self) -> pl.DataFrame:
        """Alias of `combine_summaries`."""
        return self.combine_summaries()

    def report(self, check: bool = True) -> pl.DataFrame:
        """QC-style per-cell status frame (not the same as ``result.report()``).

        Args:
            check (bool): kept for the legacy surface; the frame is always built.
        """
        return qc.check(self._store, self.journal)

    # -- journal ops -----------------------------------------------------
    def save(self, path: Path | str | None = None) -> Path:
        """Write the journal JSON (default ``cellpy_batch_<name>.json`` in cwd).

        Args:
            path: Destination file. ``None`` uses the default name from
                ``journal.name``.
        """
        target = Path(path) if path else Path(
            f"cellpy_batch_{self.journal.name or 'batch'}.json"
        )
        return write_journal(self.journal, target)

    def export_journal(self, path: Path | str | None = None) -> Path:
        """Alias of `save`."""
        return self.save(path)

    def export_project(
        self,
        destination: Path | str,
        *,
        journal_path: Path | str | None = None,
    ) -> Path:
        """Write a shareable bundle: ``.cellpy`` files plus a rewritten journal.

        2.x replacement for 1.x ``duplicate_cellpy_files(location="standard")``.
        Each loaded cell is saved to ``<destination>/<label>.cellpy``, journal
        ``cellpy_file_name`` is rewritten to those paths (cwd-relative posix
        when possible), and the journal is saved (``Batch.save`` semantics:
        ``cellpy_batch_<name>.json`` in the cwd unless ``journal_path`` is
        given).

        Does not copy raw files or clear ``raw_file_names``. Unloaded cells
        raise ``ValueError`` — call `update` first.

        Args:
            destination: directory for the ``.cellpy`` files (created if needed).
            journal_path: optional journal JSON path; default is cwd
                ``cellpy_batch_<name>.json``.

        Returns:
            Path of the written journal.
        """
        dest_dir = Path(destination)
        dest_dir.mkdir(parents=True, exist_ok=True)

        unloaded = [
            label for label in self.cell_names if not self.cells.is_loaded(label)
        ]
        if unloaded:
            raise ValueError(
                "export_project requires loaded cells; not loaded: "
                f"{unloaded}. Call Batch.update() first."
            )

        cwd = Path.cwd().resolve()
        saved: list[str] = []
        for label in self.cell_names:
            cell_path = (dest_dir / f"{label}.cellpy").resolve()
            try:
                saved.append(cell_path.relative_to(cwd).as_posix())
            except ValueError:
                saved.append(cell_path.as_posix())

        self.journal.pages = self.pages.with_columns(
            pl.Series(_CELLPY_FILE_COL, saved)
        )
        target = (
            Path(journal_path)
            if journal_path is not None
            else Path(f"cellpy_batch_{self.journal.name or 'batch'}.json")
        )
        return _persist_cells(self, target, force_rewrite=True)

    def create_journal(self, **kwargs) -> Journal:
        """Populate the journal from the configured database (if any).

        Mirrors the legacy ``init()`` -> ``create_journal()`` flow: ``init``
        stores the db config, ``create_journal`` performs the read.
        """
        if self._db is not None:
            from cellpy.batch.db import journal_from_db

            config = {**self._db, **kwargs}
            self.journal = journal_from_db(
                self.journal.name, self.journal.project, **config
            )
            self._summaries = None
        return self.journal

    def paginate(self) -> tuple[Path, ...]:
        """Create the batch project folders and return their paths."""
        paths = BatchPaths.create(
            self.journal.name or "batch", self.journal.project or ""
        )
        return ensure_dirs(paths)

    def mark_as_bad(self, label: str) -> None:
        """Flag ``label`` in ``journal.session['bad_cells']`` (does not drop).

        Args:
            label: Cell name as in ``b.cell_names``.

        Raises:
            ValueError: If ``label`` is not a cell in this batch. Marking a
                name that does not exist can never drop anything later, so it
                is rejected here rather than silently recorded (#950).
        """
        known = self.journal.cell_names
        if label not in known:
            raise ValueError(
                f"Cannot mark {label!r} as bad: it is not a cell in this "
                f"batch. {_known_cells_hint(known)}"
            )
        bad = list(self.journal.session.get("bad_cells") or [])
        if label not in bad:
            bad.append(label)
        self.journal.session["bad_cells"] = bad

    def drop(self, label: str) -> "Batch":
        """Remove ``label`` from the journal and the store now.

        Args:
            label: Cell name as in ``b.cell_names``.

        Warns:
            UserWarning: If ``label`` is not a cell in this batch; the call
                is a no-op instead of a silent one (#950).
        """
        if label not in self.journal.cell_names and label not in self._store:
            warnings.warn(
                f"Nothing to drop: {label!r} is not a cell in this batch. "
                f"{_known_cells_hint(self.journal.cell_names)}",
                UserWarning,
                stacklevel=2,
            )
            return self
        self.journal.pages = self.journal.pages.filter(pl.col(FILENAME) != label)
        self._store.remove(label)
        self._summaries = None
        return self

    def drop_cells_marked_bad(self) -> "Batch":
        """Drop every label listed in ``journal.session["bad_cells"]``.

        Labels that are no longer in the journal are skipped quietly:
        ``bad_cells`` survives ``save`` / reload, so a cell dropped in an
        earlier session is still listed here and must not warn on every
        subsequent load (`_finalize` calls this on each `load`). Unknown
        labels are rejected up front by `mark_as_bad` instead.
        """
        bad = list(self.journal.session.get("bad_cells") or [])
        for label in bad:
            if label in self.journal.cell_names:
                self.drop(label)
        return self

    def link(self) -> "Batch":
        """No-op in batch v3 (the store loads lazily); kept for the surface."""
        return self

    # -- plotting (delegated; full wiring is Epic B) ---------------------
    def plot(self, backend: str | None = None, show: bool = False, **kwargs) -> Any:
        """Plot combined cycle-life summaries for this batch.

        The plotly figure is capacity, coulombic efficiency, and (by default)
        internal resistance versus cycle. ``rate=True`` adds a C-rate panel.
        Keyword arguments below are accepted through ``**kwargs`` and forwarded
        to ``cellpy.plotting.batch_summary.batch_summary_plot``. Unknown
        keywords are ignored. Names marked plotly-only do nothing when
        ``backend="matplotlib"``.

        Args:
            backend: ``"plotly"`` or ``"matplotlib"``. ``None`` uses
                ``config.batch.backend`` (plotly when unset). ``"seaborn"``
                and ``"bokeh"`` raise ``ValueError``.
            show: If True, call ``figure.show()`` for a plotly figure.
                Default False on this method.
            direction: ``"charge"`` (default) or ``"discharge"``. On plotly,
                selects the capacity column and the matching C-rate column.
                IR prefers ``ir_charge`` or ``ir_discharge`` for that
                direction and falls back to the other column with a
                ``UserWarning``. Matplotlib uses ``direction`` only for the
                IR column and always draws both charge and discharge capacity.
            rate: If True, add the C-rate panel when that summary column
                exists. Default False. Plotly only.
            ir: If True (default), add the IR panel when an IR column exists.
            capacity_specifics: Capacity columns to plot. ``"gravimetric"``
                (default), ``"areal"``, ``"absolute"``, or ``"raw"``.
                Plotly only (also applied while building the long frame).
            ce_range: Fixed y-range for the coulombic-efficiency panel, or
                ``None`` (default) to autoscale. Plotly only.
            min_cycle: Drop cycles below this index. Default ``None``.
                Plotly only.
            max_cycle: Drop cycles above this index. Default ``None``.
                Plotly only.
            title: Figure title. Default ``"Cycle Summary"``. Plotly only.
            x_label: X-axis title. Default ``"Cycle Number"``. Plotly only.
            x_range: Fixed x-range, or ``None`` (default). Plotly only.
            width: Figure width. Plotly default ``1000`` (pixels). Matplotlib
                default is ``config.batch.summary_plot_width`` (900).
            color_map: Plotly qualitative color sequence, or the name of one
                on ``plotly.express.colors.qualitative``. Default ``Set1``.
                Plotly only.
            base_template: Plotly template name, combined with the
                axes-border template. Default ``"plotly"``. Plotly only.
            group_legends: If True (default), traces that share a journal
                group share one legend group. Plotly only.
            inverted_mode: If True, color follows sub-group and symbol follows
                group (the reverse of the default), and legend ids are read
                as ``"subgroup, group"``. Default False. Plotly only.
            filter_by_group: Journal group id, or a sequence of ids, to keep.
                Default ``None`` (all groups). Plotly only.
            filter_by_name: Substring matched against cell labels. Default
                ``None``. Plotly only.
            trim_pages: If True, keep a fixed set of journal columns before
                merging them onto the summary frame. Default False. Plotly
                frame prep only.
            only_selected: If True, keep journal rows whose ``selected``
                column is greater than 0. Default False. Plotly frame prep
                only.
            height: Figure height for the matplotlib renderer. Default
                ``config.batch.summary_plot_height`` (800). Matplotlib only.
            height_fractions: Relative subplot heights for matplotlib.
                Default ``config.batch.summary_plot_height_fractions``
                (``[0.2, 0.5, 0.3]``). Matplotlib only.
            marker_size: Marker size in the matplotlib style dicts. Default
                ``None`` (renderer uses 10). Matplotlib only.
            legend_option: Matplotlib legend text. ``"clean"``, ``"mass"``,
                ``"loading"``, or ``"all"`` (default, mass and loading).
                Matplotlib only.

        Returns:
            A figure from the plotting layer (backend-dependent), or ``None``
            when summary prep or rendering fails.
        """
        from cellpy.plotting.batch_summary import batch_summary_plot

        return batch_summary_plot(
            _LegacyExperimentAdapter(self.journal, self._store),
            backend=backend,
            show=show,
            **kwargs,
        )

    @property
    def experiment(self) -> "_LegacyExperimentAdapter":
        """Backward-compat view for legacy consumers (helpers).

        ``cellpy.utils.helpers`` still reaches into
        ``b.experiment.{cell_names,data,journal.pages,summary_frames}``.
        This adapter keeps them working against the new Batch until they are
        migrated (Epic B/C); it is not part of the blessed API.
        """
        return _LegacyExperimentAdapter(self.journal, self._store)

    def __repr__(self) -> str:
        return (
            f"Batch(name={self.journal.name!r}, project={self.journal.project!r}, "
            f"cells={len(self.journal)})"
        )


class _LegacyJournalAdapter:
    def __init__(self, journal: Journal) -> None:
        pdf = journal.pages.to_pandas()
        if FILENAME in pdf.columns:
            pdf = pdf.set_index(FILENAME, drop=False)
        self.pages = pdf


class _LegacyExperimentAdapter:
    """Minimal shim exposing the legacy ``experiment`` surface over a new Batch.

    Covers what ``helpers``/``collectors`` and the summary plotter read:
    ``journal.pages``, ``cell_names``, ``data``, ``summary_frames`` and
    ``memory_dumped``. Full migration of those consumers is Epic B/C.

    ``memory_dumped["summary_engine"]`` keeps the legacy *farm* layout that
    ``batch_summary_plot`` expects: one DataFrame per summary variable, with
    cell labels as columns and ``cycle_index`` as the index (``df.name`` =
    variable). ``summary_frames`` stays per-cell for helpers/collectors.
    """

    def __init__(self, journal: Journal, store: CellStore) -> None:
        import pandas as pd

        from cellpy.parameters.internal_settings import get_headers_summary

        self.journal = _LegacyJournalAdapter(journal)
        self.data = store
        self.cell_names = list(store)
        summary_frames: dict[str, Any] = {}
        per_cell: dict[str, Any] = {}
        cycle_col = get_headers_summary().cycle_index
        for label, cell in store.items():
            summary = getattr(getattr(cell, "data", None), "summary", None)
            if summary is None:
                continue
            pdf = summary.to_pandas() if hasattr(summary, "to_pandas") else summary
            if not isinstance(pdf, pd.DataFrame) or pdf.empty:
                continue
            pdf = pdf.copy()
            if cycle_col in pdf.columns:
                pdf = pdf.set_index(cycle_col)
            elif pdf.index.name != cycle_col:
                pdf.index.name = cycle_col
            per_cell[label] = pdf
            summary_frames[label] = pdf

        farms: list[Any] = []
        if per_cell:
            wide = pd.concat(per_cell, axis=1)
            wide = wide.swaplevel(0, 1, axis=1).sort_index(axis=1)
            for var in wide.columns.get_level_values(0).unique():
                farm = wide[var].copy()
                farm.name = var
                farms.append(farm)

        self.memory_dumped = {"summary_engine": farms}
        self.summary_frames = summary_frames



# -- module-level constructors -------------------------------------------

_JSON_DB_READERS = frozenset({"custom_json_reader", "batbase_json_reader"})


def from_journal(
    journal_file: Path | str, policy: LoadPolicy | None = None, **_kwargs
) -> Batch:
    """Build a `Batch` from a cellpy journal file (.json or .xlsx).

    For BatBase / custom JSON downloads that need post-read file search, use
    `load` with ``db_reader="batbase_json_reader"`` or
    ``"custom_json_reader"`` (and ``column_map`` for custom JSON).
    """
    return Batch(read_journal(journal_file), policy=policy)


def from_cells(cells, **kwargs) -> Batch:
    """Build a `Batch` from already-loaded cells (see
    `from_cells`) -- feed it to ``collect_summaries`` /
    ``collect_cycles`` or call ``batch.plot()``."""
    return Batch.from_cells(cells, **kwargs)


def from_source(source, key=None, **kwargs) -> Batch:
    """Build a `Batch` from an external metadata source (see
    `Batch.from_source`), e.g. ``batch.from_source("batbase", "SAL_010")``
    for every test carrying that BatBase tag. Call ``update()`` to load."""
    return Batch.from_source(source, key, **kwargs)


def _journal_path(name: str, journal_dir: Path | str | None = None) -> Path:
    """Default autoload/save path: ``{journal_dir or cwd}/cellpy_batch_{name}.json``."""
    base = Path(journal_dir) if journal_dir is not None else Path.cwd()
    return base / f"cellpy_batch_{name}.json"


def _warn_ignored_export_kwargs(kwargs: dict[str, Any]) -> None:
    global _EXPORT_KWARGS_WARNED
    hit = sorted(_EXPORT_KWARGS.intersection(kwargs))
    if not hit or _EXPORT_KWARGS_WARNED:
        return
    _EXPORT_KWARGS_WARNED = True
    warnings.warn(
        f"batch.load ignores {hit} in batch v3; use collectors / export helpers "
        "instead.",
        UserWarning,
        stacklevel=3,
    )


def _resolve_policy(
    *,
    policy: LoadPolicy | None,
    force_raw_file: bool,
    force_cellpy: bool,
    force_recalc: bool,
    accept_errors: bool | None,
    max_cycle: int | None,
) -> LoadPolicy:
    """Map legacy force_* flags onto a `LoadPolicy`.

    Raises:
        ValueError: if ``policy`` conflicts with force_raw_file / force_cellpy.
    """
    if force_raw_file and force_cellpy:
        raise ValueError("force_raw_file and force_cellpy cannot both be True")

    if force_raw_file:
        wanted = SourcePreference.RAW_ONLY
    elif force_cellpy:
        wanted = SourcePreference.CELLPY_ONLY
    else:
        wanted = None

    if policy is not None and wanted is not None and policy.source != wanted:
        raise ValueError(
            f"conflicting load source: policy.source={policy.source!r} vs "
            f"force flags implying {wanted!r}"
        )

    base = policy or LoadPolicy()
    updates: dict[str, Any] = {}
    if wanted is not None:
        updates["source"] = wanted
    if force_recalc:
        updates["recalc"] = True
    if accept_errors is not None:
        updates["accept_errors"] = accept_errors
    if max_cycle is not None:
        updates["max_cycle"] = max_cycle
    return replace(base, **updates) if updates else base


def _store_from_result(result, journal: Journal) -> CellStore:
    """Live cells when present; otherwise lazy reopen from ``.cellpy`` paths.

    ``executor="processes"`` strips live objects. Workers save raw loads to
    disk first; the parent reopens those files on first ``store[label]``.
    """
    from cellpy import get as cellpy_get

    cells = result.cells()
    loaders: dict[str, Any] = {}
    paths: dict[str, Path] = {}
    if _CELLPY_FILE_COL in journal.pages.columns:
        for row in journal.pages.iter_rows(named=True):
            raw = row.get(_CELLPY_FILE_COL)
            if raw:
                paths[row[FILENAME]] = Path(raw).with_suffix(".cellpy")
    for item in result.loaded:
        if item.cell is not None or item.label in cells:
            continue
        dest = paths.get(item.label) or _default_cellpy_path(item.label)
        if dest.is_file():
            loaders[item.label] = lambda p=dest: cellpy_get(cellpy_file=p)
    return CellStore(loaders=loaders, cells=cells)


def _default_cellpy_path(label: str) -> Path:
    """Fallback ``.cellpy`` path under ``config.paths.cellpydatadir``."""
    import cellpy.config as config

    return Path(config.paths.cellpydatadir) / f"{label}.cellpy"


def _should_rewrite_cellpy(batch: Batch, label: str, dest: Path) -> bool:
    """Whether to rewrite ``dest`` after a load.

    Skip when the cell was already loaded from an existing ``.cellpy`` file
    (``AUTO`` / ``CELLPY_ONLY``). Always rewrite after raw loads, ``NEWEST``,
    or ``recalc``.
    """
    if label not in batch.cells or not batch.cells.is_loaded(label):
        return False
    policy = batch.policy or LoadPolicy()
    if policy.recalc or policy.source is SourcePreference.NEWEST:
        return True
    result = batch.result[label] if batch.result is not None else None
    if (
        result is not None
        and result.source == "cellpy"
        and dest.is_file()
    ):
        return False
    return True


def _persist_cells(
    batch: Batch, journal_path: Path, *, force_rewrite: bool = False
) -> Path:
    """Save loaded cells as ``.cellpy`` and write the journal JSON.

    When ``cellpy_file_name`` is missing or null (e.g. ``load(frame=...)``),
    paths default to ``{cellpydatadir}/{label}.cellpy``.

    Cells already loaded from an on-disk ``.cellpy`` are not rewritten unless
    ``policy.source`` is ``NEWEST`` or ``policy.recalc`` is set, or
    ``force_rewrite`` is True (used by `export_project`).
    """
    if _CELLPY_FILE_COL not in batch.pages.columns:
        defaults = [_default_cellpy_path(lbl).as_posix() for lbl in batch.cell_names]
        batch.journal.pages = batch.pages.with_columns(
            pl.Series(_CELLPY_FILE_COL, defaults)
        )

    saved: list[str] = []
    for row in batch.pages.iter_rows(named=True):
        label = row[FILENAME]
        dest_raw = row.get(_CELLPY_FILE_COL)
        dest = (
            Path(dest_raw).with_suffix(".cellpy")
            if dest_raw
            else _default_cellpy_path(label)
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        do_save = batch.cells.is_loaded(label) and (
            force_rewrite or _should_rewrite_cellpy(batch, label, dest)
        )
        if do_save:
            _log.info("saving %s -> %s", label, dest)
            emit("save", label=label)
            batch.cells[label].save(dest, overwrite=True)
            emit("save", label=label, n=1, total_n=1)
        else:
            _log.debug("skip save (already from cellpy or not loaded): %s", label)
        saved.append(dest.as_posix())

    batch.journal.pages = batch.journal.pages.with_columns(
        pl.Series(_CELLPY_FILE_COL, saved)
    )
    journal_path = Path(journal_path)
    journal_path.parent.mkdir(parents=True, exist_ok=True)
    return batch.save(journal_path)


def _finalize(
    batch: Batch,
    *,
    policy: LoadPolicy,
    drop_bad_cells: bool,
    save_cellpy: bool,
    journal_path: Path | None,
    update_kwargs: dict[str, Any],
) -> Batch:
    """Shared post-construction pipeline: drop bad → update → persist."""
    batch.policy = policy
    if drop_bad_cells:
        batch.drop_cells_marked_bad()
    batch.update(**update_kwargs)
    if batch.result is not None and batch.result.failed:
        labels = ", ".join(item.label for item in batch.result.failed)
        warnings.warn(
            f"{len(batch.result.failed)} cell(s) failed to load: {labels}. "
            "See batch.result.report() for per-cell errors "
            "(missing raw files are a common cause).",
            UserWarning,
            stacklevel=2,
        )
    batch.combine_summaries()
    if save_cellpy:
        if journal_path is None:
            name = batch.journal.name or "batch"
            journal_path = _journal_path(name)
        emit("persist")
        _persist_cells(batch, journal_path)
    return batch


def load(
    name: str | None = None,
    project: str | None = None,
    *,
    journal: Journal | None = None,
    journal_file: Path | str | None = None,
    journal_dir: Path | str | None = None,
    frame: Any | None = None,
    db: str | bool | None = None,
    db_reader: str | None = None,
    reader: str | None = None,
    reader_path: str | None = None,
    batch_col: str | None = None,
    policy: LoadPolicy | None = None,
    allow_from_journal: bool = True,
    force_reload: bool = False,
    force_raw_file: bool = False,
    force_cellpy: bool = False,
    force_recalc: bool = False,
    drop_bad_cells: bool = True,
    save_cellpy: bool = True,
    accept_errors: bool | None = None,
    max_cycle: int | None = None,
    **kwargs,
) -> Batch:
    """Load a batch the notebook-friendly way (v1 orchestration on v3).

    Resolves a journal (explicit file, cwd/`journal_dir` autoload, or database),
    runs `update`, optionally drops bad cells, and by default
    persists ``.cellpy`` files plus the journal JSON.

    Journal location: ``journal_dir`` or `cwd` (typically the
    notebook folder when the kernel was started there). Autoload looks for
    ``cellpy_batch_{name}.json`` in that directory when ``allow_from_journal``
    is True.

    Args:
        name / project: batch identity (required for DB / autoload paths).
            ``project`` must be the **exact** folder name under
            ``rawdatadir`` when ``config.batch.auto_use_file_list`` is on
            (that dump joins ``rawdatadir / project`` — no fuzzy match).
        journal: explicit in-memory journal model.
        journal_file: path to a cellpy journal, or a BatBase/custom JSON DB file
            when ``reader`` / ``db_reader`` is a JSON reader.
        journal_dir: directory for journal autoload/save (default: cwd).
        frame: build journal pages from a dataframe.
        db / db_reader / reader: database reader selection (``reader`` aliases
            ``db_reader``).
        reader_path: DB file path for non-default readers.
        batch_col: Excel batch column (default ``b01`` when reading the DB).
        policy: explicit `LoadPolicy` (conflicts with force_* raise).
        allow_from_journal: autoload ``cellpy_batch_{name}.json`` when present.
        force_reload: kept for API parity; journal hits always ``update()``.
        force_raw_file / force_cellpy: map to ``RAW_ONLY`` / ``CELLPY_ONLY``.
            Default source is ``AUTO`` (existing local ``.cellpy``, else raw).
            Use ``policy=LoadPolicy(source=SourcePreference.NEWEST)`` for the
            raw-vs-cellpy freshness check.
        force_recalc: remake step table + summary after load (needed when journal meta like ``nom_cap`` changed).
        drop_bad_cells: drop ``session["bad_cells"]`` before update.
        save_cellpy: write journal JSON and any newly-needed ``.cellpy`` files (default True). Skips rewriting cells already loaded from disk.
        accept_errors / max_cycle: forwarded into the load policy.
        **kwargs: DB engine knobs (``column_map``, ``raw_file_dir``, …), load
            knobs forwarded to `update` (``executor``,
            ``on_progress``, ``progress`` and `LoadPolicy` fields) and
            loader extras (``testing``, …). ``progress=None`` auto-shows tqdm
            on a TTY or in Jupyter; ``False`` disables; ``True`` forces;
            a callable receives progress events. ``executor="threads"`` speeds
            up reopening cells from local ``.cellpy`` files; a first load of
            remote raw files stays serial on the wire. ``executor="processes"``
            cannot return live cells (pickle); raw loads are saved in the
            worker and reopened from ``.cellpy`` so ``save_cellpy=True`` works.
            ``export_cycles`` /
            ``export_raw`` / ``export_ica`` are accepted but ignored (warned
            once).

    Note:
        ``executor`` chooses how cells are loaded (forwarded to
        `update`). Suggested use:

        * ``"serial"`` (default) — first load from remote raw files. SFTP
          copies do not overlap, so threads buy almost nothing on the
          download path (keep this for ``force_raw_file=True`` / a missing
          ``.cellpy``).
        * ``"threads"`` — reopen from local ``.cellpy`` files (the usual
          second ``batch.load`` after ``save_cellpy=True``). Measured ~2–3×
          on a warm 25-cell batch. Progress shows one child bar per
          in-flight cell.
        * ``"processes"`` — rarely worth it; starting the processes usually
          eats the gain, and workers return outcomes only (no live cells).
          A script needs an ``if __name__ == "__main__":`` guard around it.

        ``config.batch.auto_use_file_list`` (default ``False``) is a config
        flag, not a ``load()`` kwarg. When True, file search dumps
        ``rawdatadir / project`` once. ``project`` must match that folder
        name exactly or the dump raises. Leave it False unless the raw
        tree is large enough that a per-cell walk hurts.

    Examples:
        First load (leave serial on the wire):

        ```python
        b = batch.load(name="exp", project="Proj")
        ```

        Later reopen from saved ``.cellpy`` files:

        ```python
        b = batch.load(name="exp", project="Proj", executor="threads")
        ```

    Returns:
        Populated `Batch`.

    Raises:
        ValueError: missing required args, force-flag conflicts, missing journal
            when ``journal_file`` is set but absent.
        FileNotFoundError: ``journal_file`` path does not exist.
    """
    _ = force_reload  # journal hits always update(); flag kept for call-site parity
    _warn_ignored_export_kwargs(kwargs)
    for key in _EXPORT_KWARGS:
        kwargs.pop(key, None)

    if db_reader is None and reader is not None:
        db_reader = reader
    elif db_reader is not None and reader is not None and db_reader != reader:
        raise ValueError(
            f"conflicting db_reader={db_reader!r} and reader={reader!r}; "
            "pass only db_reader= (canonical) or only reader= (alias)"
        )

    resolved = _resolve_policy(
        policy=policy,
        force_raw_file=force_raw_file,
        force_cellpy=force_cellpy,
        force_recalc=force_recalc,
        accept_errors=accept_errors,
        max_cycle=max_cycle,
    )

    # Split kwargs: known LoadPolicy extras / loader vs DB engine args.
    policy_field_names = {f.name for f in fields(LoadPolicy)}
    progress = kwargs.pop("progress", None)
    update_kwargs = {
        k: kwargs.pop(k)
        for k in list(kwargs)
        if k in policy_field_names or k in {"testing", "executor", "on_progress", "cycle_opening", "cccv_split"}
    }
    db_kwargs = dict(kwargs)
    if batch_col is not None:
        db_kwargs.setdefault("batch_col", batch_col)
    if reader_path is not None:
        db_kwargs.setdefault("db_file", reader_path)

    executor = update_kwargs.get("executor", "serial")
    with progress_scope(progress, 0, executor) as display:
        emit("journal")
        return _load_after_progress(
            name=name,
            project=project,
            journal=journal,
            journal_file=journal_file,
            journal_dir=journal_dir,
            frame=frame,
            db=db,
            db_reader=db_reader,
            allow_from_journal=allow_from_journal,
            drop_bad_cells=drop_bad_cells,
            save_cellpy=save_cellpy,
            batch_col=batch_col,
            resolved=resolved,
            db_kwargs=db_kwargs,
            update_kwargs=update_kwargs,
            display=display,
        )


def _load_after_progress(
    *,
    name,
    project,
    journal,
    journal_file,
    journal_dir,
    frame,
    db,
    db_reader,
    allow_from_journal,
    drop_bad_cells,
    save_cellpy,
    batch_col,
    resolved,
    db_kwargs,
    update_kwargs,
    display,
) -> Batch:
    journal_path: Path | None = None
    batch: Batch | None = None

    if journal is not None:
        batch = Batch(journal, policy=resolved)
        if name or project:
            journal_path = _journal_path(
                name or batch.journal.name or "batch", journal_dir
            )
    elif journal_file is not None:
        journal_file = Path(journal_file)
        if not journal_file.is_file():
            raise FileNotFoundError(f"journal_file not found: {journal_file}")
        if db_reader in _JSON_DB_READERS:
            if not name or not project:
                raise ValueError(
                    "name and project are required when loading a JSON db file "
                    f"with db_reader={db_reader!r}"
                )
            batch = Batch.from_db(
                name,
                project,
                db_reader=db_reader,
                db_file=str(journal_file),
                policy=resolved,
                **db_kwargs,
            )
            journal_path = _journal_path(name, journal_dir)
        else:
            batch = Batch(read_journal(journal_file), policy=resolved)
            journal_path = Path(journal_file)
    elif frame is not None:
        batch = Batch(
            journal_from_frame(frame, name=name, project=project), policy=resolved
        )
        if name:
            journal_path = _journal_path(name, journal_dir)
    else:
        # Autoload journal from journal_dir/cwd, else DB.
        if allow_from_journal and name:
            candidate = _journal_path(name, journal_dir)
            if candidate.is_file():
                _log.info("loading journal %s", candidate)
                if db is not None or db_reader is not None or db_kwargs:
                    # The caller asked for a db read, but the cached journal wins;
                    # stale journals then show up as empty/old meta (#1008).
                    warnings.warn(
                        f"batch.load: reusing journal {candidate} — the database was "
                        "not read. Pass allow_from_journal=False (or delete the "
                        "journal file) to rebuild the journal from the database.",
                        UserWarning,
                        stacklevel=3,
                    )
                batch = Batch(read_journal(candidate), policy=resolved)
                journal_path = candidate

        if batch is None:
            if not name or not project:
                if db is not None or db_reader is not None:
                    raise ValueError(
                        "name and project are required when loading from a database"
                    )
                return Batch(Journal(name=name, project=project), policy=resolved)
            chosen = db_reader
            if chosen is None:
                chosen = db if isinstance(db, str) else "default"
            if chosen == "default":
                chosen = "simple_excel_reader"
            if batch_col is None:
                db_kwargs.setdefault("batch_col", "b01")
            batch = Batch.from_db(
                name, project, db_reader=chosen, policy=resolved, **db_kwargs
            )
            journal_path = _journal_path(name, journal_dir)
            ensure_dirs(
                BatchPaths.create(name, project, project_dir=journal_dir or Path.cwd())
            )

    assert batch is not None
    if display is not None:
        display.set_n_cells(len(batch.cell_names))
    return _finalize(
        batch,
        policy=resolved,
        drop_bad_cells=drop_bad_cells,
        save_cellpy=save_cellpy,
        journal_path=journal_path,
        update_kwargs=update_kwargs,
    )
