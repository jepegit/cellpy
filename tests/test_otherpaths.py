import logging
import os
import pathlib
import shutil

import dotenv
import pytest

import cellpy.internals.connections
from cellpy.readers import data_structures as core
from cellpy import log, prms

log.setup_logging(default_level=logging.DEBUG, testing=True)


@pytest.mark.parametrize(
    "test_input,expected",
    [
        (r"C:\scripting\cellpy\testdata\data\20160805_test001_45_cc_01.res", False),
        (
            r"ssh://jepe@server.ife.no/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            True,
        ),
        (
            r"ssh://jepe@server.ife.no/~/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            True,
        ),
        (
            r"sftp://jepe@server.ife.no/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            True,
        ),
        (r"", False),
        (r".", False),
        (r"..\data\20160805_test001_45_cc_01.res", False),
        (None, False),
    ],
)
def test_is_external(test_input, expected):
    p1 = cellpy.internals.connections.OtherPath(test_input)
    assert p1.is_external == expected
    p1 = cellpy.internals.connections.OtherPath(p1)
    assert p1.is_external == expected
    if test_input is not None:
        p2 = pathlib.Path(test_input)
        p3 = cellpy.internals.connections.OtherPath(p2)
        assert p3.is_external == expected
        p4 = cellpy.internals.connections.OtherPath(p3)
        assert p4.is_external == expected


@pytest.mark.parametrize(
    "test_input,expected",
    [
        (r"C:\scripting\cellpy\testdata\data\20160805_test001_45_cc_01.res", ""),
        (
            r"ssh://jepe@server.ife.no/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            "ssh://",
        ),
        (
            r"ssh://jepe@server.ife.no/~/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            "ssh://",
        ),
        (
            r"sftp://jepe@server.ife.no/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            "sftp://",
        ),
        (r"", ""),
        (r".", ""),
        (r"..\data\20160805_test001_45_cc_01.res", ""),
        (None, ""),
    ],
)
def test_url_prefix(test_input, expected):
    p1 = cellpy.internals.connections.OtherPath(test_input)
    assert p1.uri_prefix == expected
    p1 = cellpy.internals.connections.OtherPath(p1)
    assert p1.uri_prefix == expected
    if test_input is not None:
        p2 = pathlib.Path(test_input)
        p3 = cellpy.internals.connections.OtherPath(p2)
        assert p3.uri_prefix == expected
        p4 = cellpy.internals.connections.OtherPath(p3)
        assert p4.uri_prefix == expected


@pytest.mark.parametrize(
    "test_input,expected",
    [
        (r"C:\scripting\cellpy\testdata\data\20160805_test001_45_cc_01.res", ""),
        (
            r"ssh://jepe@server.ife.no/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            "jepe@server.ife.no",
        ),
        (
            r"ssh://jepe@server.ife.no/~/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            "jepe@server.ife.no",
        ),
        (
            r"sftp://jepe@server.ife.no/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            "jepe@server.ife.no",
        ),
        (r"", ""),
        (r".", ""),
        (r"..\data\20160805_test001_45_cc_01.res", ""),
        (None, ""),
    ],
)
def test_location(test_input, expected):
    p1 = cellpy.internals.connections.OtherPath(test_input)
    assert p1.location == expected
    p1 = cellpy.internals.connections.OtherPath(p1)
    assert p1.location == expected
    if test_input is not None:
        p2 = pathlib.Path(test_input)
        p3 = cellpy.internals.connections.OtherPath(p2)
        assert p3.location == expected
        p4 = cellpy.internals.connections.OtherPath(p3)
        assert p4.location == expected


@pytest.mark.parametrize(
    "test_input,expected",
    [
        (
            r"C:\scripting\cellpy-workspace\cellpy\testdata\data\20160805_test001_45_cc_01.res",
            "C:/scripting/cellpy-workspace/cellpy/testdata/data/20160805_test001_45_cc_01.res",
        ),
        (
            r"ssh://jepe@server.ife.no/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            "/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res",
        ),
        (
            r"ssh://jepe@server.ife.no/~/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            "/~/cellpy/testdata/data/20160805_test001_45_cc_01.res",
        ),
        (
            r"sftp://jepe@server.ife.no/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res",
            "/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res",
        ),
        (r"", "."),
        (r".", "."),
        (
            r"..\data\20160805_test001_45_cc_01.res",
            "../data/20160805_test001_45_cc_01.res",
        ),
        (None, "."),
    ],
)
def test_raw_path(test_input, expected):
    p1 = cellpy.internals.connections.OtherPath(test_input)
    assert p1.raw_path == expected
    p1 = cellpy.internals.connections.OtherPath(p1)
    assert p1.raw_path == expected
    if test_input is not None:
        p2 = pathlib.Path(test_input)
        p3 = cellpy.internals.connections.OtherPath(p2)
        assert p3.raw_path == expected
        p4 = cellpy.internals.connections.OtherPath(p3)
        assert p4.raw_path == expected
        print("--------------------------")
        print(p4._original)


def test_wrap(parameters):
    p = cellpy.internals.connections.OtherPath(parameters.res_file_path)
    p.is_file()
    p.home()


def test_stat(parameters):
    import os

    p_local = cellpy.internals.connections.OtherPath(parameters.res_file_path)
    print(f"{p_local.stat()=}")
    print(f"{p_local.stat().st_size=}")
    print(f"{p_local.parent=}")
    print(f"{type(p_local.parent)=}")
    print(f"{type(str(p_local.parent))=}")


# @pytest.mark.onlylocal
# def test_methods(parameters):
#     p = core.OtherPath(parameters.res_file_path)
#     for m in sorted(dir(pathlib.Path)):
#         if m.startswith("_"):
#             continue
#         if m in [
#             "chmod",
#             "group",
#             "rmdir",
#             "symlink_to",
#             "touch",
#             "unlink",
#             "write_bytes",
#             "write_text",
#             "read_bytes",
#             "read_text",
#             "lchmod",
#             "mkdir",
#             "link_to",
#             "replace",
#         ]:
#             continue
#         attr = getattr(p, m)
#
#         print(f"{m}".center(80, "-"))
#         if callable(attr):
#             try:
#                 print("1")
#                 print(f"{m=}: {attr()}")
#             except (TypeError, ValueError, NotImplementedError):
#                 try:
#                     print("2")
#                     print(f"{m=}: {attr('test')}")
#                 except (
#                     TypeError,
#                     ValueError,
#                     NotImplementedError,
#                     FileExistsError,
#                 ) as e:
#                     print("3")
#                     print(f"{e=}")
#
#         else:
#             print("not callable")
#             print(f"{m=}: {attr}")


# def test_check_strange_name():
#     p = r"/home/jepe/cellpy/testdata/data/20160805_test001_45_cc_01.res"
#     p1 = core.OtherPath(p)
#     for t in sorted(dir(p1)):
#         print("1--->")
#         print(t)
#         print(f"{t=}: {getattr(p1, t, 'MISSING!!!')}")
#         print("2<---")


def test_check_env_host(parameters, mock_env_cellpy_host):
    assert os.getenv("CELLPY_HOST") == parameters.env_cellpy_host


def test_check_env_user(parameters, mock_env_cellpy_user):
    assert os.getenv("CELLPY_USER") == parameters.env_cellpy_user


def test_check_env_key_filename(parameters, mock_env_cellpy_key_filename):
    assert os.getenv("CELLPY_KEY_FILENAME") == parameters.env_cellpy_key_filename


def test_check_env_password(parameters, mock_env_cellpy_password):
    assert os.getenv("CELLPY_PASSWORD") == parameters.env_cellpy_password


def test_load_environment(parameters):
    env_file = parameters.env_file
    config = dotenv.dotenv_values(env_file)
    assert config.get("CELLPY_USER") == parameters.env_cellpy_user
    assert config.get("CELLPY_PASSWORD") == parameters.env_cellpy_password
    assert config.get("CELLPY_KEY_FILENAME") == parameters.env_cellpy_key_filename
    assert config.get("CELLPY_HOST") == parameters.env_cellpy_host


def test_posix_path_coercion_keeps_single_leading_slash():
    """Path('/foo') must not become '//foo' via OtherPath (inventory / prms)."""
    abs_path = pathlib.Path("/cellpy_inventory_root")
    op = cellpy.internals.connections.OtherPath(abs_path)
    assert op.original == "/cellpy_inventory_root"
    # str() uses the platform separator (Windows gives "\\cellpy_inventory_root");
    # the guarded regression is slash-doubling, so compare against plain pathlib
    assert str(op) == str(abs_path)
    assert op.as_posix() == "/cellpy_inventory_root"
    assert not str(op).startswith("//")
    assert not str(op).startswith("\\\\")


def test_copy_local(parameters, tmp_path):
    p1 = cellpy.internals.connections.OtherPath(parameters.res_file_path)
    p2 = p1.copy()
    assert p2.is_file()
    assert p1 is not p2
    assert p2.name == p1.name
    assert p2.parent != p1.parent


def test_copy_remote_simple(
    parameters,
    tmp_path,
    monkeypatch,
    mock_env_cellpy_host,
    mock_env_cellpy_user,
    mock_env_cellpy_key_filename,
):
    class _FakeFS:
        def get(self, remote_path, local_path):
            # FakeUPath.path is a posix-style absolute path of the local fixture.
            # Keep the leading slash on POSIX; only strip/normalize for Windows.
            src = remote_path
            if os.name == "nt":
                src = remote_path.lstrip("/")
                if not pathlib.Path(src).is_file():
                    # Windows: URI raw_path may keep a drive letter under /
                    src = remote_path.split("/", 1)[-1] if ":" in remote_path else src
            shutil.copy2(src, local_path)

        def info(self, path):
            return {"size": 1, "mtime": 0, "atime": 0}

    class _FakeUPath:
        def __init__(self, *args, **kwargs):
            self._url = str(args[0])
            # path after host: ssh://user@host/<raw>
            after_scheme = self._url.split("://", 1)[-1]
            self.path = "/" + after_scheme.split("/", 1)[-1]
            self.storage_options = kwargs
            self.fs = _FakeFS()
            self.protocol = "ssh"
            self.name = pathlib.PurePosixPath(self.path).name

        def __str__(self):
            return self._url

        def exists(self):
            return True

        def is_file(self):
            return True

        def is_dir(self):
            return False

    monkeypatch.setattr("cellpy.internals.otherpath.UPath", _FakeUPath)

    p1 = str(parameters.res_file_path).replace("\\", "/")
    host = os.getenv("CELLPY_HOST")
    user = os.getenv("CELLPY_USER")
    p2 = f"ssh://{user}@{host}/{p1}"
    remote_file_path = cellpy.internals.connections.OtherPath(p2)
    local_file_path = remote_file_path.copy(testing=True)
    assert local_file_path.is_file()
    assert remote_file_path is not local_file_path
    assert isinstance(local_file_path, pathlib.Path)
    # Remote copy always returns a local pathlib.Path (never OtherPath).
    assert not isinstance(local_file_path, cellpy.internals.connections.OtherPath)


def test_unsupported_scheme_raises():
    with pytest.raises(ValueError, match="not supported"):
        cellpy.internals.connections.OtherPath("http://example.com/file.res")


def test_save_rejects_remote_path(parameters):
    from cellpy import cellreader

    c = cellreader.CellpyCell()
    c.from_raw(parameters.res_file_path)
    c.make_step_table()
    c.make_summary()
    with pytest.raises(ValueError, match="remote path"):
        c.save("sftp://user@host/tmp/out.cellpy", force=True)


def test_scp_alias_parses_as_external():
    p = cellpy.internals.connections.OtherPath(
        "scp://jepe@server.ife.no/home/jepe/file.res"
    )
    assert p.is_external
    assert p.uri_prefix == "scp://"
    assert p.location == "jepe@server.ife.no"


def test_remote_exists_uses_upath(monkeypatch, mock_env_cellpy_key_filename):
    class _FakeUPath:
        def __init__(self, *args, **kwargs):
            self._url = str(args[0])
            self.path = "/home/jepe/file.res"
            self.storage_options = kwargs
            self.fs = type("FS", (), {"info": lambda self, p: {"size": 3}})()
            self.name = "file.res"
            self.protocol = "sftp"

        def __str__(self):
            return self._url

        def exists(self):
            return True

        def is_file(self):
            return True

        def is_dir(self):
            return False

    monkeypatch.setattr("cellpy.internals.otherpath.UPath", _FakeUPath)
    p = cellpy.internals.connections.OtherPath(
        "sftp://jepe@server.ife.no/home/jepe/file.res"
    )
    assert p.exists(testing=True) is True
    assert p.is_file(testing=True) is True


# --- credentialed fs reuse / no pre-copy STAT (#901) -----------------------


def _credentialed_upath_spy(monkeypatch, tmp_path):
    """Fake UPath that records every construction; returns the credentialed ones."""
    constructed = []

    class _FakeFS:
        def __init__(self):
            self.get_calls = 0

        def get(self, remote_path, local_path):
            self.get_calls += 1
            pathlib.Path(local_path).write_text("data")

        def info(self, path):
            return {"size": 4, "mtime": 0, "atime": 0}

    class _FakeUPath:
        def __init__(self, *args, **kwargs):
            self._url = str(args[0])
            self.path = "/home/jepe/file.res"
            self.storage_options = kwargs
            self.fs = _FakeFS()
            self.name = "file.res"
            self.protocol = "sftp"
            constructed.append(kwargs)

        def __str__(self):
            return self._url

        def exists(self):
            return True

        def is_file(self):
            return True

        def is_dir(self):
            return False

    monkeypatch.setattr("cellpy.internals.otherpath.UPath", _FakeUPath)
    return constructed


def test_remote_instance_reuses_one_credentialed_upath(
    monkeypatch, tmp_path, mock_env_cellpy_key_filename
):
    """is_file + stat + copy on one instance build the credentialed fs once (#901)."""
    constructed = _credentialed_upath_spy(monkeypatch, tmp_path)

    p = cellpy.internals.connections.OtherPath(
        "sftp://jepe@server.ife.no/home/jepe/file.res"
    )
    p.is_file(testing=True)
    p.is_file(testing=True)
    p.stat(testing=True)
    p.copy(destination=tmp_path, testing=True)

    with_credentials = [kw for kw in constructed if "key_filename" in kw]
    assert len(with_credentials) == 1, constructed


def test_credentialed_upath_is_not_carried_into_a_pickle(
    monkeypatch, tmp_path, mock_env_cellpy_key_filename
):
    """A live fs/SSH client must not travel to a worker process (#901)."""
    _credentialed_upath_spy(monkeypatch, tmp_path)

    p = cellpy.internals.connections.OtherPath(
        "sftp://jepe@server.ife.no/home/jepe/file.res"
    )
    p.is_file(testing=True)
    assert p._credentialed_upath is not None
    assert p.__getstate__()["_credentialed_upath"] is None


def test_from_raw_missing_local_file_still_raises(tmp_path):
    """Skipping the pre-copy STAT must not silence a missing local file (#901)."""
    from cellpy import cellreader
    from cellpy.exceptions import NoDataFound

    c = cellreader.CellpyCell()
    with pytest.raises(NoDataFound, match="Could not find the file"):
        c.from_raw(tmp_path / "does_not_exist.res")


def test_from_raw_does_not_stat_a_remote_file_before_copying(monkeypatch, tmp_path):
    """from_raw leaves the existence check to the copy/loader for remote paths."""
    from cellpy import cellreader
    from cellpy.internals.connections import OtherPath

    calls = {"is_file": 0}
    original = OtherPath.is_file

    def _counting_is_file(self, *args, **kwargs):
        if self.is_external:
            calls["is_file"] += 1
        return original(self, *args, **kwargs)

    monkeypatch.setattr(OtherPath, "is_file", _counting_is_file)

    def _boom(*args, **kwargs):
        raise RuntimeError("loader reached")

    from cellpy.readers.instruments import legacy_adapter
    from cellpy.readers.instruments.binding import ContractLoaderBinding

    c = cellreader.CellpyCell()
    # Every entry point: the legacy loader(), since #1366 read_legacy, and
    # since #1367 a ported loader's binding.
    monkeypatch.setattr(c, "loader", _boom, raising=False)
    monkeypatch.setattr(legacy_adapter, "read_legacy", _boom)
    monkeypatch.setattr(ContractLoaderBinding, "read", _boom)
    with pytest.raises(RuntimeError, match="loader reached"):
        c.from_raw("sftp://jepe@server.ife.no/home/jepe/file.res")

    assert calls["is_file"] == 0
