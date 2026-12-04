"""OpenSSH Host-alias resolution for remote OtherPath (#687).

No network. A temp SSH config stands in for ``~/.ssh/config``.
"""

from __future__ import annotations

import pytest

from cellpy.config.loader import LoadOptions
from cellpy.exceptions import UnderDefined
from cellpy.internals import otherpath
from cellpy.internals.connections import OtherPath, check_connection


@pytest.fixture
def hermetic_session():
    from cellpy.config import session

    session.reset_session()
    session.reload(options=LoadOptions(skip_env=True, skip_files=True))
    try:
        yield session
    finally:
        session.reset_session()


@pytest.fixture
def ssh_home(tmp_path, monkeypatch, hermetic_session):
    """Point SSH-config lookup at ``tmp_path`` and clear credential env vars."""
    for key in ("CELLPY_USER", "CELLPY_HOST", "CELLPY_PASSWORD", "CELLPY_KEY_FILENAME"):
        monkeypatch.delenv(key, raising=False)
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    config_path = ssh_dir / "config"
    monkeypatch.setattr(otherpath, "_ssh_config_path", lambda: config_path)
    monkeypatch.setattr(otherpath.pathlib.Path, "home", staticmethod(lambda: tmp_path))
    return ssh_dir


def _write_alias(ssh_home, key_path, *, include: bool) -> None:
    block = "\n".join(
        [
            "Host odin",
            "  HostName d1-odin-01.example.org",
            "  User jepe",
            f"  IdentityFile {key_path}",
            "  Port 2222",
            "",
        ]
    )
    if include:
        extra = ssh_home / "odin.conf"
        extra.write_text(block, encoding="utf-8")
        (ssh_home / "config").write_text(f"Include {extra}\n", encoding="utf-8")
    else:
        (ssh_home / "config").write_text(block, encoding="utf-8")


@pytest.mark.essential
def test_host_alias_rewrites_endpoint_and_uses_identity_file(ssh_home):
    key = ssh_home / "id_odin"
    key.write_text("not-a-real-key\n", encoding="utf-8")
    _write_alias(ssh_home, key, include=True)

    path = OtherPath("scp://odin/home/jepe/projects")
    assert path.location == "odin"
    assert path.full_path == "scp://odin/home/jepe/projects"

    remote = path._upath_with_credentials(testing=True)
    options = remote.storage_options
    assert options["host"] == "d1-odin-01.example.org"
    assert options["username"] == "jepe"
    assert options["port"] == 2222
    assert options["key_filename"] == str(key.resolve())


@pytest.mark.essential
def test_relative_include_is_read_from_ssh_dir(ssh_home):
    key = ssh_home / "id_odin"
    key.write_text("not-a-real-key\n", encoding="utf-8")
    (ssh_home / "extra.conf").write_text(
        "\n".join(
            [
                "Host odin",
                "  HostName included.example.org",
                f"  IdentityFile {key}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (ssh_home / "config").write_text("Include extra.conf\n", encoding="utf-8")

    remote = OtherPath("scp://odin/data")._upath_with_credentials(testing=True)
    assert remote.storage_options["host"] == "included.example.org"


@pytest.mark.essential
def test_uri_user_and_port_win_over_ssh_config(ssh_home):
    key = ssh_home / "id_odin"
    key.write_text("not-a-real-key\n", encoding="utf-8")
    _write_alias(ssh_home, key, include=False)

    remote = OtherPath("sftp://someone@odin:22/data/a.res")._upath_with_credentials(testing=True)
    options = remote.storage_options
    assert options["host"] == "d1-odin-01.example.org"
    assert options["username"] == "someone"
    assert options["port"] == 22


@pytest.mark.essential
def test_env_key_wins_over_identity_file(ssh_home, monkeypatch):
    config_key = ssh_home / "id_odin"
    env_key = ssh_home / "id_env"
    config_key.write_text("config\n", encoding="utf-8")
    env_key.write_text("env\n", encoding="utf-8")
    _write_alias(ssh_home, config_key, include=False)
    monkeypatch.setenv("CELLPY_KEY_FILENAME", str(env_key))

    remote = OtherPath("scp://odin/data")._upath_with_credentials(testing=True)
    assert remote.storage_options["key_filename"] == str(env_key.resolve())
    assert remote.storage_options["host"] == "d1-odin-01.example.org"


@pytest.mark.essential
def test_env_password_wins_over_identity_file(ssh_home, monkeypatch):
    key = ssh_home / "id_odin"
    key.write_text("config\n", encoding="utf-8")
    _write_alias(ssh_home, key, include=False)
    monkeypatch.setenv("CELLPY_PASSWORD", "secret")

    remote = OtherPath("scp://odin/data")._upath_with_credentials(testing=True)
    assert remote.storage_options["password"] == "secret"
    assert "key_filename" not in remote.storage_options


@pytest.mark.essential
def test_plain_hostname_is_not_rewritten(ssh_home, monkeypatch):
    (ssh_home / "config").write_text("Host odin\n  HostName d1-odin-01.example.org\n", encoding="utf-8")
    monkeypatch.setenv("CELLPY_PASSWORD", "secret")

    remote = OtherPath("sftp://lab.example.org/data/a.res")._upath_with_credentials(testing=True)
    assert remote.storage_options["host"] == "lab.example.org"
    assert "username" not in remote.storage_options
    assert remote.storage_options["password"] == "secret"


@pytest.mark.essential
def test_other_host_does_not_pick_up_the_alias_key(ssh_home):
    key = ssh_home / "id_odin"
    key.write_text("config\n", encoding="utf-8")
    _write_alias(ssh_home, key, include=False)

    with pytest.raises(UnderDefined, match="IdentityFile"):
        OtherPath("scp://other.example/data")._upath_with_credentials(testing=True)


@pytest.mark.essential
def test_missing_identity_file_names_the_ssh_config(ssh_home):
    missing = ssh_home / "missing-key"
    _write_alias(ssh_home, missing, include=False)

    with pytest.raises(FileNotFoundError, match="IdentityFile"):
        OtherPath("scp://odin/data")._upath_with_credentials(testing=False)


@pytest.mark.essential
def test_check_connection_reports_the_short_name_rewrite(ssh_home, monkeypatch, capsys):
    key = ssh_home / "id_odin"
    key.write_text("not-a-real-key\n", encoding="utf-8")
    _write_alias(ssh_home, key, include=False)
    monkeypatch.setattr(OtherPath, "exists", lambda self, *args, **kwargs: False)

    info = check_connection("scp://odin/home/jepe/projects")
    printed = capsys.readouterr().out

    assert info["location"] == "odin"
    assert info["ssh_hostname"] == "d1-odin-01.example.org"
    assert info["resolved_location"] == "jepe@d1-odin-01.example.org:2222"
    assert info["exists"] is False
    assert "odin -> jepe@d1-odin-01.example.org:2222" in printed
    assert "IdentityFile" in printed
