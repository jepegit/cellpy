"""Reading an HDF5 file must not need write access to it.

``pandas.HDFStore`` opens a file for appending unless it is told otherwise, so
a read-only file fails even when nothing is written.
"""

import os
import shutil
import stat

import pytest

import cellpy
from cellpy.parameters import prms
from cellpy.readers.cellpy_file.fids import read_fid_table
from cellpy.readers.cellpy_file.read import read_table

pytest.importorskip("tables")


@pytest.fixture
def read_only_copy(tmp_path, monkeypatch):
    """Return a function that makes a read-only copy of a file.

    File permissions do not stop root (common in containers), so ``os.access``,
    which PyTables asks before it opens a file, is made to answer from the
    permission bits as it does for a normal user.
    """
    real_access = os.access

    def access_as_normal_user(path, mode, **kwargs):
        if mode & os.W_OK and os.path.isfile(path):
            if not os.stat(path).st_mode & stat.S_IWUSR:
                return False
        return real_access(path, mode, **kwargs)

    monkeypatch.setattr(os, "access", access_as_normal_user)
    copies = []

    def make(source):
        copy = tmp_path / os.path.basename(source)
        shutil.copyfile(source, copy)
        copy.chmod(stat.S_IREAD)
        copies.append(copy)
        return copy

    yield make

    for copy in copies:  # Windows cannot delete a read-only file
        copy.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_load_read_only_arbin_sql_h5(parameters, read_only_copy):
    path = read_only_copy(parameters.arbin_sql_h5_path)
    c = cellpy.get(path, instrument="arbin_sql_h5", mass=1.0)
    assert len(c.data.raw) > 0


@pytest.mark.parametrize("version", ["v4", "v5", "v6", "v7", "v8"])
def test_load_read_only_cellpy_file(parameters, read_only_copy, version):
    name = f"20160805_test001_45_cc_{version}.h5"
    path = read_only_copy(os.path.join(parameters.cellpy_data_dir, name))
    c = cellpy.cellreader.CellpyCell()
    c.load(path, accept_old=True)
    assert len(c.data.raw) > 0


def test_read_meta_from_read_only_cellpy_file(parameters, read_only_copy):
    path = read_only_copy(parameters.cellpy_file_path_v8)
    assert cellpy.read_meta(path)["cell"]


def test_read_table_from_read_only_cellpy_file(parameters, read_only_copy):
    path = read_only_copy(parameters.cellpy_file_path_v8)
    assert len(read_table(path, prms._cellpyfile_step)) > 0


def test_read_fid_table_from_read_only_cellpy_file(parameters, read_only_copy):
    path = read_only_copy(parameters.cellpy_file_path_v8_with_fids)
    fids, _ = read_fid_table(path)
    assert fids
