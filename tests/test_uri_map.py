"""Stored file URIs → local paths for metadata sources (#1222).

A lab database records ``smb://lab-share/pec/T1.csv``; each machine maps that
prefix to where the share is mounted (``CELLPY_URI_MAP`` or
``config.paths.uri_map``). cellpy opens the mapped name and keeps the stored
URI as provenance.
"""

from __future__ import annotations

import logging
import pathlib

import pytest

import cellpy
from cellpy import log
from cellpy.batch.source import pages_from_records
from cellpy.config import get_config
from cellpy.parameters.internal_settings import get_headers_journal
from cellpy.readers import metadata_sources as ms
from cellpy.readers.cellreader import _uri_is_path
from cellpy.readers.metadata_sources import URI_MAP_ENV, FileRef, MetaRecord, local_path, parse_uri_map
from cellpy.readers.metadata_sources import registry as registry_module
from cellpy.readers.metadata_sources.testing import DictMetadataSource
from tests import fdv

log.setup_logging(default_level=logging.DEBUG, testing=True)

RAW = pathlib.Path(fdv.pec_file_path)
SHARE = "smb://lab-share/raw"
SMB_URI = f"{SHARE}/{RAW.name}"
LOCAL_MAP = f"{SHARE}={RAW.parent.as_posix()}"


@pytest.fixture
def no_map(monkeypatch):
    monkeypatch.delenv(URI_MAP_ENV, raising=False)
    monkeypatch.setattr(get_config().paths, "uri_map", "")


@pytest.fixture
def mapped(no_map, monkeypatch):
    monkeypatch.setenv(URI_MAP_ENV, LOCAL_MAP)


@pytest.fixture
def labdb(monkeypatch):
    monkeypatch.setattr(registry_module, "_iter_entry_points", lambda: ())
    ms.clear_registry()
    record = MetaRecord(
        "labdb",
        external_id="42",
        cell={"mass": 1.23},
        test={"cell_name": fdv.run_name},
        files=(FileRef("raw", SMB_URI, loader="pec_csv", size=RAW.stat().st_size),),
    )
    ms.register(DictMetadataSource({("tag", "SMB"): record}, name="labdb"))
    yield
    ms.clear_registry()


# -- parsing and mapping -------------------------------------------------------


@pytest.mark.essential
def test_parse_uri_map_orders_longest_prefix_first():
    pairs = parse_uri_map(" smb://s=/mnt/s ; smb://s/pec=/mnt/pec ;; ")
    assert pairs == [("smb://s/pec", "/mnt/pec"), ("smb://s", "/mnt/s")]
    assert parse_uri_map(None) == []
    assert parse_uri_map("") == []


@pytest.mark.parametrize("text", ["smb://s", "=/mnt/s", "smb://s="])
def test_parse_uri_map_rejects_bad_entries(text):
    with pytest.raises(ValueError, match=URI_MAP_ENV):
        parse_uri_map(text)


@pytest.mark.essential
@pytest.mark.parametrize(
    "uri, expected",
    [
        ("smb://s/pec/T1.csv", "/mnt/pec/T1.csv"),
        ("smb://s/pec/sub%20dir/T1.csv", "/mnt/pec/sub dir/T1.csv"),
        ("smb://s/other/T1.csv", "D:/share/other/T1.csv"),
        ("\\\\server\\share\\pec\\T1.csv", "/mnt/unc/pec/T1.csv"),
        ("smb://s/pec2/T1.csv", "D:/share/pec2/T1.csv"),  # whole segments only
        ("/data/T1.csv", "/data/T1.csv"),
        ("C:/data/T1.csv", "C:/data/T1.csv"),
        ("ssh://host/data/T1.csv", "ssh://host/data/T1.csv"),
    ],
)
def test_local_path(uri, expected):
    pairs = parse_uri_map("smb://s=D:/share;smb://s/pec=/mnt/pec/;\\\\server\\share=/mnt/unc")
    assert local_path(uri, pairs) == expected


@pytest.mark.essential
@pytest.mark.parametrize(
    "uri",
    [
        "smb://s/pec/../../etc/passwd",
        "smb://s/pec/sub/../../x",
        "smb://s/pec/%2e%2e/%2e%2e/etc/passwd",
        "smb://s/pec/%2E%2E/x",
        "smb://s/pec/%252e%252e/x",  # double-encoded
        "smb://s/pec\\..\\..\\x",
        "smb://s/pec/..",
    ],
)
def test_traversal_out_of_the_mapped_folder_is_refused(uri):
    pairs = parse_uri_map("smb://s/pec=/mnt/pec")
    with pytest.raises(ValueError, match="mapped folder"):
        local_path(uri, pairs)


@pytest.mark.essential
@pytest.mark.parametrize(
    "root, expected",
    [
        ("/", "/pec/T1.csv"),
        (".", "./pec/T1.csv"),
        ("./", "./pec/T1.csv"),
        ("C:/", "C:/pec/T1.csv"),
        ("../data", "../data/pec/T1.csv"),
        ("ssh://host/data", "ssh://host/data/pec/T1.csv"),
    ],
)
def test_root_like_mapped_folders_work(root, expected):
    pairs = parse_uri_map(f"smb://s={root}")
    assert local_path("smb://s/pec/T1.csv", pairs) == expected
    with pytest.raises(ValueError, match="mapped folder"):
        local_path("smb://s/%2e%2e/etc/passwd", pairs)


def test_dot_segments_and_dotted_names_stay_inside():
    pairs = parse_uri_map("smb://s/pec=/mnt/pec")
    assert local_path("smb://s/pec/./a//T1.csv", pairs) == "/mnt/pec/a/T1.csv"
    assert local_path("smb://s/pec/..hidden/T1..csv", pairs) == "/mnt/pec/..hidden/T1..csv"


def test_file_uri_becomes_its_path():
    assert pathlib.Path(local_path("file:///tmp/data/T1.csv", [])) == pathlib.Path("/tmp/data/T1.csv")


@pytest.mark.essential
def test_unmapped_unsupported_scheme_names_the_setting():
    with pytest.raises(ValueError, match=f"{URI_MAP_ENV}.*config.paths.uri_map"):
        local_path("smb://lab-share/pec/T1.csv", [])


@pytest.mark.essential
def test_env_wins_over_config(no_map, monkeypatch):
    monkeypatch.setattr(get_config().paths, "uri_map", "smb://s=/from/config")
    assert local_path("smb://s/a.res") == "/from/config/a.res"
    monkeypatch.setenv(URI_MAP_ENV, "smb://s=/from/env")
    assert local_path("smb://s/a.res") == "/from/env/a.res"


# -- metadata-source loads (a PEC export: no system tools needed) -----------------------------------------------------


@pytest.mark.essential
def test_get_from_source_opens_the_mapped_path_and_keeps_the_stored_uri(labdb, mapped):
    c = cellpy.get(source="labdb", key="SMB", kind="tag", testing=True)

    assert c.data.raw_data_files[0].full_name == local_path(SMB_URI)
    link = c.external_links["labdb"]
    assert link.files == (SMB_URI,)
    # the stat hint survives: the stored URI is matched through the map
    assert [ref.uri for ref in link.file_refs] == [SMB_URI]
    assert _uri_is_path(SMB_URI, c.data.raw_data_files[0].full_name)
    assert c.update() is False


def test_get_from_source_without_a_map_says_what_to_set(labdb, no_map):
    with pytest.raises(ValueError, match=URI_MAP_ENV):
        cellpy.get(source="labdb", key="SMB", kind="tag", testing=True)


@pytest.mark.essential
def test_batch_pages_get_local_names_and_links_keep_stored_uris(mapped):
    hdr = get_headers_journal()
    record = MetaRecord(
        "labdb",
        external_id="1",
        test={"cell_name": "cell_a"},
        files=(FileRef("raw", SMB_URI), FileRef("cellpy", f"{SHARE}/cell_a.cellpy")),
    )
    pages, links = pages_from_records([record], source_name="labdb", file_search=False)

    assert pages[hdr["raw_file_names"]][0].to_list() == [local_path(SMB_URI)]
    assert pages[hdr["cellpy_file_name"]][0] == f"{RAW.parent.as_posix()}/cell_a.cellpy"
    assert links["cell_a"]["files"] == [SMB_URI, f"{SHARE}/cell_a.cellpy"]
