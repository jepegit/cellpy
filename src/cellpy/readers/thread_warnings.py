"""Warnings from files read in threads (#1321).

``warnings.catch_warnings`` changes process-wide state, so two threads that
use it at the same time can leave each other's filters in place or catch
each other's warnings (Python < 3.14). The readers use `capture` instead:
outside `threads` it is ``catch_warnings``; inside, each thread records or
drops its own warnings, and the warnings no capture takes are shown after the
threads are done, in the calling thread, under the caller's filters.
"""

from __future__ import annotations

import threading
import warnings
from contextlib import contextmanager

_local = threading.local()
_lock = threading.Lock()
_active = False
_deferred: list = []
_IGNORE = object()


@contextmanager
def capture(record: bool = False):
    """``catch_warnings(record=record)`` with ``simplefilter("always" if record else "ignore")``.

    Yields the list of caught warnings when ``record`` (else ``None``).
    """
    if not _active:
        with warnings.catch_warnings(record=record) as caught:
            warnings.simplefilter("always" if record else "ignore")
            yield caught
        return
    caught = [] if record else None
    previous = getattr(_local, "sink", None)
    _local.sink = caught if record else _IGNORE
    try:
        yield caught
    finally:
        _local.sink = previous


def _show(message, category, filename, lineno, file=None, line=None):
    sink = getattr(_local, "sink", None)
    if sink is _IGNORE:
        return
    item = warnings.WarningMessage(message, category, filename, lineno, file, line)
    if sink is None:
        with _lock:
            _deferred.append(item)
    else:
        sink.append(item)


@contextmanager
def threads():
    """Run code that calls `capture` from several threads (enter and leave in one thread)."""
    global _active
    if _active:  # nested: the outer call shows the warnings
        yield
        return
    with warnings.catch_warnings():
        warnings.simplefilter("always")
        warnings.showwarning = _show
        _active = True
        try:
            yield
        finally:
            _active = False
    with _lock:
        items = list(_deferred)
        _deferred.clear()
    seen = set()
    for item in items:
        key = (str(item.message), item.category, item.filename, item.lineno)
        if key in seen:
            continue
        seen.add(key)
        warnings.warn_explicit(item.message, item.category, item.filename, item.lineno)
