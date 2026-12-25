"""Temporary copies of raw files belong to one load (#1412).

Files in different folders can share a name. Every copy used to go to
``<tempdir>/<file name>``, so parallel loads could read each other's data.
"""

import gc
import pathlib
import tempfile

import pytest
from upath import UPath

import cellpy
from cellpy.internals.connections import OtherPath

from . import fdv

PEC_CSV = pathlib.Path(fdv.raw_data_dir) / "pec.csv"
HOST = "ssh://user@host"


@pytest.fixture
def temp_dir(tmp_path, monkeypatch):
    """An empty folder that `tempfile` uses for this test."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def fake_remote(monkeypatch):
    """Serve ``ssh://user@host/<path>`` from the local file ``/<path>``."""
    original = OtherPath._upath_with_credentials

    def local_upath(self, *, testing=False):
        if not self.is_external:
            return original(self, testing=testing)
        return UPath(self.raw_path.lstrip("/") if ":" in self.raw_path else self.raw_path)

    monkeypatch.setattr(OtherPath, "_upath_with_credentials", local_upath)


def _as_remote(path) -> str:
    return f"{HOST}/{pathlib.Path(path).as_posix().lstrip('/')}"


@pytest.fixture
def same_name(tmp_path):
    """Two PEC exports with the same name; the second has 100 rows less."""
    lines = PEC_CSV.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    paths = []
    for folder, content in (("a", lines), ("b", lines[:-100])):
        path = tmp_path / folder / "same.csv"
        path.parent.mkdir()
        path.write_text("".join(content), encoding="utf-8")
        paths.append(path)
    return paths


@pytest.mark.essential
@pytest.mark.parametrize("remote", [False, True])
def test_copies_of_same_named_files_are_separate(same_name, temp_dir, fake_remote, remote):
    sources = [OtherPath(_as_remote(p) if remote else p) for p in same_name]
    copies = [source.copy() for source in sources]
    assert [c.name for c in copies] == ["same.csv", "same.csv"]
    assert [c.read_bytes() for c in copies] == [p.read_bytes() for p in same_name]


@pytest.mark.parametrize("remote", [False, True])
def test_copy_to_a_given_destination(same_name, tmp_path, temp_dir, fake_remote, remote):
    source = OtherPath(_as_remote(same_name[0]) if remote else same_name[0])
    assert source.copy(tmp_path) == tmp_path / "same.csv"
    assert not list(temp_dir.iterdir())


@pytest.mark.parametrize("remote", [False, True])
def test_failed_copy_leaves_nothing(tmp_path, temp_dir, fake_remote, remote):
    missing = tmp_path / "missing.csv"
    with pytest.raises(FileNotFoundError):
        OtherPath(_as_remote(missing) if remote else missing).copy()
    assert not list(temp_dir.iterdir())


def test_as_local_reads_a_local_file_in_place(same_name, temp_dir):
    with OtherPath(same_name[0]).as_local() as local:
        assert local == same_name[0]
    assert same_name[0].is_file()


def test_as_local_removes_the_copy_after_an_error(same_name, temp_dir, fake_remote):
    with pytest.raises(RuntimeError):
        with OtherPath(_as_remote(same_name[0])).as_local() as local:
            assert local.is_file()
            raise RuntimeError
    assert not list(temp_dir.iterdir())


@pytest.mark.essential
@pytest.mark.parametrize("remote", [False, True])
def test_load_is_not_disturbed_by_a_same_named_file(same_name, temp_dir, fake_remote, monkeypatch, remote):
    """Another load copies its ``same.csv`` right after this load made its copy."""
    mine, other = [_as_remote(p) if remote else str(p) for p in same_name]
    expected = len(cellpy.get(mine, instrument="pec_csv").data.raw)
    copy = OtherPath.copy

    def copy_then_clash(self, *args, **kwargs):
        copied = copy(self, *args, **kwargs)
        if not args:
            copy(OtherPath(other))
        return copied

    monkeypatch.setattr(OtherPath, "copy", copy_then_clash)
    assert len(cellpy.get(mine, instrument="pec_csv").data.raw) == expected


@pytest.mark.parametrize("remote", [False, True])
@pytest.mark.parametrize(
    "file_name, kwargs",
    [
        ("pec.csv", dict(instrument="pec_csv")),
        ("maccor_001.txt", dict(instrument="maccor_txt", model="one")),
        ("20160805_test001_45_cc_01.res", dict(instrument="arbin_res")),
        ("biol.mpr", dict(instrument="biologics_mpr")),
        ("20200624_test001_cc_01.h5", dict(instrument="arbin_sql_h5")),
    ],
)
def test_load_removes_its_copy(temp_dir, fake_remote, remote, file_name, kwargs):
    source = PEC_CSV.with_name(file_name)
    cell = cellpy.get(_as_remote(source) if remote else source, **kwargs)
    assert len(cell.data.raw)
    assert source.is_file()
    assert not list(temp_dir.iterdir())


@pytest.mark.essential
def test_get_names_a_remote_raw_file_like_a_local_one(temp_dir, fake_remote):
    """``Path()`` refuses a remote ``OtherPath``, so this raised ``TypeError``."""
    local = cellpy.get(PEC_CSV, instrument="pec_csv")
    remote = cellpy.get(_as_remote(PEC_CSV), instrument="pec_csv")
    assert remote.cell_name == local.cell_name == "pec"


def test_remote_fid_table_removes_its_copy(temp_dir, fake_remote):
    from cellpy.readers.cellpy_file.fids import read_fid_table

    assert read_fid_table(_as_remote(fdv.cellpy_file_path)) is not None
    assert not list(temp_dir.iterdir())


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_loader_that_only_copies_removes_the_copy_when_it_goes(same_name, temp_dir):
    """A plugin's ``parse()`` can copy without a ``loader_executor()`` after it."""
    from cellpy.readers.instruments.base import AtomicLoad

    loader = AtomicLoad()
    for path in same_name:
        loader.name = path
        loader.copy_to_temporary()
        assert loader.temp_file_path.read_bytes() == path.read_bytes()
        assert len(list(temp_dir.iterdir())) == 1
    del loader
    gc.collect()
    assert not list(temp_dir.iterdir())


@pytest.mark.parametrize("suffix", [".cellpy", ".h5"])
def test_remote_cellpy_file_is_read_from_a_temporary_copy(tmp_path, temp_dir, fake_remote, suffix):
    if suffix == ".h5":
        source = pathlib.Path(fdv.raw_data_dir) / "20231115_rate_cc.h5"
    else:
        source = tmp_path / "cell.cellpy"
        cellpy.get(str(PEC_CSV), instrument="pec_csv").save(source)
    expected = len(cellpy.get(str(source)).data.raw)
    loaded = cellpy.get(_as_remote(source))
    assert len(loaded.data.raw) == expected
    assert loaded.data.loaded_from == _as_remote(source)
    assert not list(temp_dir.iterdir())


def test_remote_cellpy_file_without_raw_is_refused(fake_remote):
    """A later save would look for the raw frame in the removed copy."""
    with pytest.raises(ValueError, match="needs a local file"):
        cellpy.get(_as_remote("/data/cell.cellpy"), load_raw=False)
