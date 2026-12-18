"""Deprecated shim: ``cellpy.utils.batch`` -> `batch`.

The batch subsystem was redesigned and now lives in `batch`
(journal / policy / runner / store / aggregate / qc / outputs / facade). This
module keeps the historical import path and entry points working -- returning
the new `Batch` -- until it is **removed in 2.4**. Use ``from cellpy import
batch`` instead. The legacy ``batch_tools`` internals were removed in 2.1;
the DB-journal path they used to own is now native in `batch`.
"""

from __future__ import annotations

import logging
from typing import Any

from cellpy import log
from cellpy._deprecation import warn_once
from cellpy.batch import (
    Batch,
    CellSpec,
    LoadPolicy,
    SourcePreference,
    combine_summaries,
    journal_from_frame,
    read_journal,
)
from cellpy.batch import from_journal as _new_from_journal
from cellpy.batch import from_source
from cellpy.batch import load as _new_load
from cellpy.batch.journal import Journal

__all__ = [
    "Batch",
    "LoadPolicy",
    "CellSpec",
    "SourcePreference",
    "combine_summaries",
    "load",
    "init",
    "naked",
    "from_journal",
    "from_source",
    "init2",
    "from_journal2",
    "load_journal",
    "load_pages",
    "process_batch",
    "iterate_batches",
]

_JSON_DB_READERS = ("custom_json_reader", "batbase_json_reader")


_REMOVAL = "2.4"


def _warn_moved(name: str, replacement: str) -> None:
    warn_once(
        f"cellpy.utils.batch.{name}",
        replacement,
        removal=_REMOVAL,
        introduced="2.2",
        stacklevel=3,
    )


def _setup_logging(default_log_level=None, testing=False) -> None:
    # Logging is opt-in: only configure it when the caller asked for a level.
    if default_log_level is None and not testing:
        return
    try:
        log.setup_logging(
            default_level=default_log_level, testing=testing, reset_big_log=True
        )
    except TypeError:  # older/newer signature
        try:
            log.setup_logging(default_level=default_log_level, testing=testing)
        except Exception:  # noqa: BLE001 - logging setup must never block loading
            logging.getLogger(__name__).debug("could not set up logging")


def init(name=None, project=None, *, empty=False, **kwargs) -> Batch:
    """Initialise a batch (shim -> `load`).

    Legacy flow ``init() -> create_journal() -> update()`` is preserved: with a
    database source, ``init`` defers the read to ``create_journal``.
    """
    _warn_moved("init", "cellpy.batch.load")
    _setup_logging(kwargs.pop("default_log_level", None), kwargs.pop("testing", False))
    file_name = kwargs.pop("file_name", None)
    frame = kwargs.pop("frame", None)
    batch_col = kwargs.pop("batch_col", None)
    db_reader = kwargs.pop("db_reader", "default")

    if empty or db_reader is None:
        return Batch(Journal(name=name, project=project))
    if file_name is not None:
        return _new_from_journal(file_name)
    if frame is not None:
        return Batch(journal_from_frame(frame, name=name, project=project))

    reader = "simple_excel_reader" if db_reader == "default" else db_reader
    return Batch(
        Journal(name=name, project=project),
        _db={"db_reader": reader, "batch_col": batch_col},
    )


def naked(name=None, project=None) -> Batch:
    """Return an empty batch (shim)."""
    _warn_moved("naked", "cellpy.batch.Batch(cellpy.batch.journal.Journal(name=..., project=...))")
    return Batch(Journal(name=name, project=project))


def from_journal(journal_file, autolink=True, testing=False, **kwargs) -> Batch:
    """Create a batch from a journal file (shim -> `from_journal`)."""
    _warn_moved("from_journal", "cellpy.batch.from_journal(...).link()")
    _setup_logging(testing=testing)
    b = _new_from_journal(journal_file)
    if autolink:
        b.link()
    return b


def load(
    name=None,
    project=None,
    *,
    journal_file=None,
    reader=None,
    column_map=None,
    batch_col=None,
    frame=None,
    testing=False,
    raw_file_dir=None,
    cellpy_file_dir=None,
    policy=None,
    **kwargs,
) -> Batch:
    """Load a batch (shim -> orchestrated `load`)."""
    _warn_moved("load", "cellpy.batch.load")
    _setup_logging(kwargs.pop("default_log_level", None), testing)

    if column_map is not None:
        kwargs["column_map"] = column_map
    if raw_file_dir is not None:
        kwargs["raw_file_dir"] = raw_file_dir
    if cellpy_file_dir is not None:
        kwargs["cellpy_file_dir"] = cellpy_file_dir
    if testing:
        kwargs["testing"] = testing

    return _new_load(
        name,
        project,
        journal_file=journal_file,
        reader=reader,
        batch_col=batch_col,
        frame=frame,
        policy=policy,
        **kwargs,
    )


# -- deprecated aliases (kept importable, warn once) ---------------------


def init2(*args, **kwargs) -> Batch:
    _warn_moved("init2", "cellpy.batch.load")
    return init(*args, **kwargs)


def from_journal2(journal_file, **kwargs) -> Batch:
    _warn_moved("from_journal2", "cellpy.batch.from_journal")
    return from_journal(journal_file, **kwargs)


def load_journal(journal_file, **kwargs) -> Batch:
    _warn_moved("load_journal", "cellpy.batch.from_journal")
    return _new_from_journal(journal_file)


def load_pages(file_name) -> Any:
    _warn_moved("load_pages", "cellpy.batch.read_journal(...).pages")
    return read_journal(file_name).pages


def process_batch(*args, **kwargs) -> Batch:
    _warn_moved("process_batch", "cellpy.batch.load(...)")
    return load(*args, **kwargs)


def iterate_batches(*args, **kwargs) -> None:
    _warn_moved(
        "iterate_batches",
        "a loop over cellpy.batch.load(...) (see the migration guide recipe)",
    )
    raise NotImplementedError(
        "iterate_batches is a docs recipe in batch v3; see the migration guide."
    )
