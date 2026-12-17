"""Warnings from files read in threads (``cellpy.readers.thread_warnings``, #1321)."""

from __future__ import annotations

import threading
import warnings

from cellpy.readers import thread_warnings


def test_capture_outside_threads_is_catch_warnings():
    with thread_warnings.capture(record=True) as caught:
        warnings.warn("recorded", UserWarning)
    assert [str(w.message) for w in caught] == ["recorded"]
    with warnings.catch_warnings(record=True) as shown:
        warnings.simplefilter("always")
        with thread_warnings.capture():
            warnings.warn("dropped", UserWarning)
    assert not shown


def test_threads_keep_their_own_captures_and_show_the_rest_after():
    barrier = threading.Barrier(2)
    caught = {}

    def recording():
        with thread_warnings.capture(record=True) as mine:
            barrier.wait()
            warnings.warn("for the recorder", UserWarning)
            barrier.wait()
        caught["recorder"] = [str(w.message) for w in mine]

    def ignoring():
        with thread_warnings.capture():
            barrier.wait()
            warnings.warn("ignored", UserWarning)
            barrier.wait()
        warnings.warn("uncaptured", UserWarning)

    filters_before = list(warnings.filters)
    with warnings.catch_warnings(record=True) as shown:
        warnings.simplefilter("always")
        with thread_warnings.threads():
            threads = [threading.Thread(target=recording), threading.Thread(target=ignoring)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            assert not shown  # shown after the threads, not while they run
    assert caught["recorder"] == ["for the recorder"]
    assert [str(w.message) for w in shown] == ["uncaptured"]
    assert warnings.filters == filters_before
