"""Skip tests whose optional dependencies are missing (#1248).

Contributors who do not work with, e.g., Arbin ``.res`` files should not need
mdbtools or an ODBC driver manager for the suite to pass. Two hooks do that;
``tests/conftest.py`` and ``benchmarks/conftest.py`` import them.

- A test that fails with an `OptionalDependencyError` anywhere in its
  exception chain (the error names what to install) is reported as skipped.
  Every other error still fails.
- A test marked ``needs_mdbtools``, or using a fixture in
  `MDBTOOLS_FIXTURES`, is skipped before it runs when the posix
  ``mdb-export`` is missing. Use the marker where the missing tool does not
  surface as an error, e.g. a batch run that marks the cell as failed and
  goes on.

Set ``CELLPY_TEST_STRICT_DEPS=1`` (as CI does) to turn both off, so a
missing tool fails loudly.
"""

from __future__ import annotations

import os

import pytest

from cellpy.exceptions import OptionalDependencyError


#: fixtures that load Arbin ``.res`` files through a batch (failures there are
#: logged, not raised, so the error hook cannot see them)
MDBTOOLS_FIXTURES = frozenset({"populated_batch"})


def _strict() -> bool:
    return bool(os.environ.get("CELLPY_TEST_STRICT_DEPS"))


def _missing_optional_dependency(excinfo) -> OptionalDependencyError | None:
    """The `OptionalDependencyError` behind a test error, if there is one.

    Loaders wrap it (an ``arbin_res`` ``LoaderError`` carries the missing
    mdbtools error as its cause), so the whole exception chain is searched.
    """
    exc = excinfo.value if excinfo is not None else None
    seen = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, OptionalDependencyError):
            return exc
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return None


def pytest_collection_modifyitems(config, items):
    """Skip ``needs_mdbtools`` tests when ``mdb-export`` is missing."""
    if _strict():
        return
    from cellpy.readers.instruments.arbin_res import mdb_export_unavailable_reason

    reason = mdb_export_unavailable_reason()
    if reason is None:
        return
    skip = pytest.mark.skip(reason=f"optional dependency missing: {reason}")
    for item in items:
        if "needs_mdbtools" in item.keywords or MDBTOOLS_FIXTURES.intersection(getattr(item, "fixturenames", ())):
            item.add_marker(skip)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Report a test that failed on a missing optional dependency as skipped."""
    outcome = yield
    report = outcome.get_result()
    if report.outcome != "failed" or call.excinfo is None or _strict():
        return
    missing = _missing_optional_dependency(call.excinfo)
    if missing is None:
        return
    reason = f"optional dependency missing: {str(missing).splitlines()[0]}"
    report.outcome = "skipped"
    report.longrepr = (str(item.path), (item.location[1] or 0) + 1, f"Skipped: {reason}")
