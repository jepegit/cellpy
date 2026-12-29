"""Pytest configuration for the cellpy performance benchmark suite."""

from __future__ import annotations

# Must come before anything that imports cellpy: it hides the user's own settings (#242).
from tests import _isolated_config  # noqa: F401  isort: skip

import platform
import shutil
import sys

import pytest

from benchmarks.paths import COMMITTED_BASELINE, REPO_ROOT, RES_FILE, V8_FILE
from cellpy import config
from tests._optional_deps import pytest_runtest_makereport  # noqa: F401

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

pytestmark = pytest.mark.benchmark


def _machine_subdir() -> str:
    return f"{platform.system()}-CPython-{platform.python_version()}-{platform.architecture()[0]}"


def pytest_configure(config: pytest.Config) -> None:
    """Seed pytest-benchmark storage from the committed baseline when comparing."""
    if not config.getoption("benchmark_compare", default=None):
        return
    if not COMMITTED_BASELINE.is_file():
        return

    dest_dir = REPO_ROOT / ".benchmarks" / _machine_subdir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(COMMITTED_BASELINE, dest_dir / "0001_v1x.json")


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if RES_FILE.is_file() and V8_FILE.is_file():
        return
    skip = pytest.mark.skip(
        reason=f"missing golden fixtures: res={RES_FILE.is_file()}, v8={V8_FILE.is_file()}"
    )
    for item in items:
        item.add_marker(skip)


def peak_rss_kib() -> int | None:
    """Peak RSS in KiB on Linux; ``None`` elsewhere."""
    if sys.platform != "linux":
        return None
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


@pytest.fixture(scope="module")
def pipeline_cell():
    """CellpyCell with step table and summary built from the canonical Arbin ``.res``."""
    from cellpy.readers import cellreader

    cell = cellreader.CellpyCell()
    cell.from_raw(str(RES_FILE))
    cell.mass = 1.0
    cell.make_step_table()
    cell.make_summary()
    return cell


@pytest.fixture(scope="module")
def batch_twenty_cells():
    """Batch with 20 cells loaded from the same v8 oracle (unique virtual file names)."""
    import cellpy
    import polars as pl
    from cellpy import log
    from cellpy.batch import Batch, Journal
    from cellpy.batch.journal import FILENAME
    from cellpy.batch.store import CellStore
    from tests import fdv

    log.setup_logging(testing=True)
    config.paths.rawdatadir = fdv.raw_data_dir
    config.paths.cellpydatadir = fdv.cellpy_data_dir
    config.paths.db_path = fdv.db_dir
    config.paths.db_filename = fdv.db_file_name
    config.paths.outdatadir = fdv.output_dir
    config.batch.auto_use_file_list = False

    cells = {}
    for i in range(20):
        label = f"bench_cell_{i}"
        cell = cellpy.get(str(V8_FILE), testing=True)
        cell.cell_name = label
        cell.cellpy_file_name = f"{label}_{V8_FILE.name}"
        cells[label] = cell

    journal = Journal(
        name="bench", project="bench", pages=pl.DataFrame({FILENAME: list(cells)})
    )
    batch = Batch(journal)
    batch._store = CellStore.from_cells(cells)
    return batch
