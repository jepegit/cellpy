import logging
import os
import tempfile
import time

import pytest

from cellpy import log

from . import fdv

log.setup_logging(default_level="DEBUG", testing=True)


@pytest.mark.skip(reason="this is not needed in CI/CD pipeline")
def test_example_data():
    from cellpy.utils import example_data

    a = example_data.raw_file(testing=True)
    c = example_data.cellpy_file(testing=True)
    c.make_summary()

    assert a.data.summary.shape == (18, 61)
    assert c.data.summary.shape == (304, 61)


@pytest.mark.skip(reason="this is not needed in CI/CD pipeline")
def test_example_path_data():
    from cellpy.utils import example_data

    filepath = example_data.cellpy_file_path()
    assert filepath.is_file()


@pytest.mark.skip(reason="this is not needed in CI/CD pipeline")
def test_example_path_download_data():
    from cellpy.utils import example_data

    filepath = example_data.old_cellpy_file_path()
    assert filepath.is_file()


@pytest.mark.skip(reason="this is not needed in CI/CD pipeline")
def test_example_data_missing_file():
    from cellpy.utils import example_data
    import requests

    with pytest.raises(requests.HTTPError):
        example_data._download_if_missing("non_existing_file.txt")


@pytest.mark.skip(reason="this is not needed in CI/CD pipeline")
def test_example_data_remove_and_download():
    from cellpy.utils import example_data
    import requests

    filename = example_data.cellpy_file_path()
    assert filename.is_file()
    example_data._remove_file(filename.name)
    assert not filename.is_file()
    example_data._download_if_missing(filename.name)
    assert filename.is_file()


@pytest.mark.skip(reason="this is not needed in CI/CD pipeline")
def test_download_all_and_then_remove():
    from cellpy.utils import example_data

    example_data._download_all_files()
    for f in example_data.ExampleData:
        assert (example_data.DATA_PATH / f.value).is_file()
        example_data._remove_file(f.value)


@pytest.mark.skip(reason="this is not needed in CI/CD pipeline")
def test_download_all():
    from cellpy.utils import example_data

    example_data.download_all_files()
    for f in example_data.ExampleData:
        assert (example_data.DATA_PATH / f.value).is_file()


@pytest.mark.skip(reason="this is not needed in CI/CD pipeline")
def test_remove_all():
    from cellpy.utils import example_data

    example_data._remove_all_files()
    for f in example_data.ExampleData:
        assert not (example_data.DATA_PATH / f.value).is_file()


@pytest.mark.essential
def test_every_example_file_is_in_the_examples_folder(monkeypatch):
    """Missing files are downloaded from examples/data, so each must be there."""
    from pathlib import Path

    from cellpy.utils import example_data

    def no_download(filename):
        raise AssertionError(f"{filename} is not in examples/data")

    monkeypatch.setattr(example_data, "DATA_PATH", Path(__file__).parents[1] / "examples" / "data")
    monkeypatch.setattr(example_data, "_download_example_data", no_download)
    for name, function in vars(example_data).items():
        if "_path" in name and name.startswith(tuple("abcdefghijklmnopqrstuvwxyz")):
            assert function().is_file(), name
    for example in example_data.ExampleData:
        assert example_data._download_if_missing(example.value).is_file()


def test_the_biologic_example_file_loads():
    from pathlib import Path

    import cellpy
    from cellpy.utils import example_data

    source = Path(__file__).parents[1] / "examples" / "data" / example_data.ExampleData.BIOL_MPR.value
    cell = cellpy.get(source, instrument="biologics_mpr", mass=1.0)
    assert len(cell.data.raw) > 0
