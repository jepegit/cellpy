"""A closed SSH connection is replaced on the next use of a remote path."""

import types

import pytest

from cellpy.internals.connections import OtherPath


@pytest.fixture
def clients(monkeypatch):
    """Replace the SSH client of paramiko; returns the clients made."""
    paramiko = pytest.importorskip("paramiko")
    sftp = pytest.importorskip("fsspec.implementations.sftp")
    made = []

    class FakeClient:
        def __init__(self):
            self.active = True
            made.append(self)

        def set_missing_host_key_policy(self, policy):
            pass

        def connect(self, host, **kwargs):
            pass

        def open_sftp(self):
            return object()

        def get_transport(self):
            return types.SimpleNamespace(is_active=lambda: self.active)

    monkeypatch.setattr(paramiko, "SSHClient", FakeClient)
    monkeypatch.setenv("CELLPY_PASSWORD", "x")
    sftp.SFTPFileSystem.clear_instance_cache()
    yield made
    sftp.SFTPFileSystem.clear_instance_cache()


@pytest.mark.parametrize("same_path", [True, False])
def test_connects_again_after_the_connection_was_closed(clients, same_path):
    first = OtherPath("ssh://user@host/data/a.csv")
    first._upath_with_credentials().fs
    second = first if same_path else OtherPath("ssh://user@host/data/b.csv")

    assert second._upath_with_credentials().fs.client is clients[0]
    clients[0].active = False
    assert second._upath_with_credentials().fs.client is clients[1]
    assert len(clients) == 2
