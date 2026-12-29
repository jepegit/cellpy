"""Sending metadata to an external source, only on request (#1438).

The first content is the list of files a cell was loaded from.
"""

from __future__ import annotations

import datetime
import pathlib
import shutil

import pytest
from cellpycore.metadata.models import TestMeta

import cellpy
from cellpy import batch as batch_api
from cellpy.exceptions import NoDataFound
from cellpy.readers import metadata_sources as ms
from cellpy.readers.metadata_sources import (
    ExternalLink,
    FileRef,
    MetadataPushNotSupported,
    MetadataSourceAuthError,
    MetadataSourceError,
    MetaRecord,
    UnknownMetadataSource,
)
from cellpy.readers.metadata_sources import registry as registry_module
from cellpy.readers.metadata_sources.testing import DictMetadataSource
from tests import fdv

pytestmark = pytest.mark.essential

PEC_FILE = pathlib.Path(fdv.raw_data_dir) / "pec.csv"
SMB_URI = "smb://lab-share/pec/T1.csv"


class PushSource(DictMetadataSource):
    """A source that keeps what it is sent and answers with ``answer``."""

    def __init__(self, rows=None, name="labdb", answer="77"):
        super().__init__(rows or {}, name=name)
        self.answer = answer
        self.pushed = []

    def register(self, record):
        if isinstance(self.answer, Exception):
            raise self.answer
        self.pushed.append(record)
        return self.answer


@pytest.fixture
def clean_registry(monkeypatch):
    monkeypatch.setattr(registry_module, "_iter_entry_points", lambda: ())
    ms.clear_registry()
    yield
    ms.clear_registry()


@pytest.fixture
def labdb(clean_registry):
    source = PushSource()
    ms.register(source)
    return source


@pytest.fixture
def raw_file(tmp_path):
    return pathlib.Path(shutil.copy(PEC_FILE, tmp_path / "T1.csv"))


@pytest.fixture
def pec_cell(raw_file):
    return cellpy.get(raw_file, instrument="pec_csv", mass=1.0, testing=True)


# -- what is sent --------------------------------------------------------------


def test_push_sends_the_raw_file_and_the_cell_name(pec_cell, raw_file, labdb):
    record = pec_cell.push_meta("labdb")

    (sent,) = labdb.pushed
    (ref,) = sent.files
    assert (ref.kind, ref.uri, ref.order, ref.loader) == ("raw", str(raw_file), 0, "pec_csv")
    assert ref.size == raw_file.stat().st_size
    assert datetime.datetime.fromisoformat(ref.mtime).timestamp() == pytest.approx(raw_file.stat().st_mtime)
    assert sent.cell == {} and sent.test == {"cell_name": "T1"}
    assert sent.external_id is None
    assert record.files == sent.files and record.external_id == "77"


def test_a_reopened_cell_also_sends_its_cellpy_file(pec_cell, raw_file, labdb, tmp_path):
    pec_cell.save(tmp_path / "T1.cellpy")
    reopened = cellpy.get(tmp_path / "T1.cellpy")
    before = pec_cell.push_meta("labdb", dry_run=True)
    record = reopened.push_meta("labdb", dry_run=True)

    assert record.raw_files() == before.raw_files()
    assert type(record.files[0].size) is int  # numpy numbers cannot be sent as JSON
    assert record.cellpy_file().uri == str(tmp_path / "T1.cellpy")


def test_files_are_sent_in_load_order_and_once(pec_cell, labdb):
    first = pec_cell.data.raw_data_files[0]
    second = cellpy.cellreader.ds.FileID(PEC_FILE)
    pec_cell.data.raw_data_files = [first, second, first]

    refs = pec_cell.push_meta("labdb", dry_run=True).files

    assert [(ref.uri, ref.order) for ref in refs] == [(first.full_name, 0), (second.full_name, 1)]


@pytest.fixture
def other_folder(raw_file):
    """A folder with another, bigger file with the same name as the raw file."""
    folder = raw_file.parent / "other"
    folder.mkdir()
    (folder / raw_file.name).write_bytes(raw_file.read_bytes() * 2)
    return folder


def test_a_relative_path_is_sent_as_an_absolute_path(raw_file, other_folder, labdb, monkeypatch):
    monkeypatch.chdir(raw_file.parent)
    c = cellpy.get(raw_file.name, instrument="pec_csv", mass=1.0, testing=True)
    with raw_file.open("a") as fh:  # the test is still running
        fh.write("\n")
    assert c.push_meta("labdb", dry_run=True).files[0].uri == str(raw_file)

    monkeypatch.chdir(other_folder)
    assert c.push_meta("labdb", dry_run=True).files[0].uri == str(raw_file)


def test_a_relative_path_in_a_cellpy_file(raw_file, other_folder, labdb, monkeypatch, caplog):
    monkeypatch.chdir(raw_file.parent)
    cellpy.get(raw_file.name, instrument="pec_csv", mass=1.0, testing=True).save("T1.cellpy")
    reopened = cellpy.get("T1.cellpy")
    cellpy_file = str(raw_file.parent / "T1.cellpy")
    assert [ref.uri for ref in reopened.push_meta("labdb", dry_run=True).files] == [str(raw_file), cellpy_file]
    assert "relative path" not in caplog.text

    monkeypatch.chdir(other_folder)  # the raw file cannot be told from the other one any more
    assert [ref.uri for ref in reopened.push_meta("labdb", dry_run=True).files] == [raw_file.name, cellpy_file]
    assert "relative path" in caplog.text


def test_a_remote_cellpy_file_is_sent_without_a_connection(pec_cell, labdb, monkeypatch):
    remote = "ssh://user@nowhere.invalid/data/T1.cellpy"
    pec_cell.last_uploaded_from = remote
    monkeypatch.setattr(cellpy.internals.otherpath.OtherPath, "is_file", lambda self: pytest.fail("no lookup"))
    assert pec_cell.push_meta("labdb", dry_run=True).cellpy_file() == FileRef("cellpy", remote)


def test_the_loader_is_left_out_when_two_tests_have_files_with_the_same_name(pec_cell, labdb):
    pec_cell.data._extra_tests[1] = TestMeta(
        test_id=1, source_type="other", source_kind="db", raw_file_names=["T1.csv"]
    )
    assert [ref.loader for ref in pec_cell.push_meta("labdb", dry_run=True).files] == [None]


def test_a_file_the_source_pointed_at_keeps_the_uri_of_the_source(raw_file, clean_registry, monkeypatch):
    monkeypatch.setenv(ms.URI_MAP_ENV, f"smb://lab-share/pec={raw_file.parent}")
    record = MetaRecord(
        "labdb", external_id="42", cell={"mass": 1.0}, files=(FileRef("raw", SMB_URI, loader="pec_csv"),)
    )
    source = PushSource({("tag", "T"): record})
    ms.register(source)
    c = cellpy.get(source="labdb", key="T", kind="tag", testing=True)

    c.push_meta("labdb")

    assert source.pushed[0].external_id == "42"
    assert [ref.uri for ref in source.pushed[0].files] == [SMB_URI]


def test_a_cell_without_recorded_files_is_refused(pec_cell, labdb):
    pec_cell.data.raw_data_files = []
    with pytest.raises(NoDataFound, match="nothing to send"):
        pec_cell.push_meta("labdb")
    assert labdb.pushed == []


# -- only on an explicit call --------------------------------------------------


def test_dry_run_sends_and_changes_nothing(pec_cell, labdb):
    record = pec_cell.push_meta("labdb", dry_run=True)

    assert labdb.pushed == [] and pec_cell.external_links == {}
    pec_cell.push_meta("labdb")
    assert labdb.pushed == [record]


def test_loading_saving_and_updating_never_push(raw_file, clean_registry, tmp_path):
    record = MetaRecord("labdb", external_id="42", cell={"mass": 1.0})
    source = PushSource({"T1": record})
    ms.register(source)

    c = cellpy.get(raw_file, source="labdb", instrument="pec_csv", testing=True)
    c.save(tmp_path / "T1.cellpy")
    c.update(force=True)
    cellpy.get(tmp_path / "T1.cellpy").fetch_meta("labdb", "T1")

    assert source.queries and source.pushed == []


# -- the id of the source ------------------------------------------------------


def test_the_new_id_is_kept_and_used_next_time(pec_cell, labdb, tmp_path):
    pec_cell.push_meta("labdb")
    assert pec_cell.external_links["labdb"] == ExternalLink("labdb", external_id="77")

    pec_cell.save(tmp_path / "T1.cellpy")
    cellpy.get(tmp_path / "T1.cellpy").push_meta("labdb")
    assert labdb.pushed[1].external_id == "77"


def test_an_id_from_the_caller_wins_and_leaves_the_link_alone(pec_cell, labdb):
    link = ExternalLink("labdb", external_id="42", fields=("mass",))
    pec_cell.data.external_links["labdb"] = link
    pec_cell.push_meta("labdb", external_id="5")

    assert labdb.pushed[0].external_id == "5"
    assert pec_cell.external_links["labdb"] == link


def test_an_answer_without_an_id_is_only_a_warning(pec_cell, labdb, caplog):
    labdb.answer = None
    assert pec_cell.push_meta("labdb").external_id is None
    assert "gave no id" in caplog.text and pec_cell.external_links == {}


# -- errors --------------------------------------------------------------------


@pytest.mark.parametrize("dry_run", [True, False])
def test_a_source_without_push_support_gives_a_clear_error(pec_cell, clean_registry, dry_run):
    ms.register(DictMetadataSource({}, name="readonly"))
    with pytest.raises(MetadataPushNotSupported, match="'readonly' cannot receive metadata"):
        pec_cell.push_meta("readonly", dry_run=dry_run)


def test_an_unknown_source_raises(pec_cell, clean_registry):
    with pytest.raises(UnknownMetadataSource, match="ghost"):
        pec_cell.push_meta("ghost")


@pytest.mark.parametrize(
    "error, expected",
    [
        (ConnectionError("no route"), MetadataSourceError),
        (MetadataSourceAuthError("read only token"), MetadataSourceAuthError),
    ],
)
def test_a_failed_push_raises(pec_cell, labdb, error, expected):
    labdb.answer = error
    with pytest.raises(expected, match=str(error)):
        pec_cell.push_meta("labdb")
    assert pec_cell.external_links == {}


# -- batch ---------------------------------------------------------------------


@pytest.fixture
def two_cells(pec_cell, tmp_path):
    other = cellpy.get(shutil.copy(PEC_FILE, tmp_path / "T2.csv"), instrument="pec_csv", mass=1.0, testing=True)
    return batch_api.from_cells({"a": pec_cell, "b": other})


def test_batch_push_sends_one_record_per_cell(two_cells, labdb):
    dry = two_cells.push_meta("labdb", dry_run=True)
    assert labdb.pushed == [] and list(dry) == ["a", "b"]

    sent = two_cells.push_meta("labdb")
    assert [record.test["cell_name"] for record in labdb.pushed] == ["T1", "T2"]
    assert {label: record.external_id for label, record in sent.items()} == {"a": "77", "b": "77"}


def test_batch_push_of_some_cells(two_cells, labdb):
    assert list(two_cells.push_meta("labdb", ["b"])) == ["b"]
    assert list(two_cells.push_meta("labdb", "b")) == ["b"]
    with pytest.raises(ValueError, match="nope.*Known cells: 'a', 'b'"):
        two_cells.push_meta("labdb", ["a", "nope"])
    assert len(labdb.pushed) == 2


def test_batch_push_reports_a_failing_cell_and_goes_on(two_cells, labdb):
    two_cells.cells["a"].data.raw_data_files = []
    outcome = two_cells.push_meta("labdb")
    assert isinstance(outcome["a"], NoDataFound)
    assert outcome["b"].external_id == "77"


def test_batch_push_names_the_cells_that_are_not_loaded(two_cells, labdb, caplog):
    two_cells._store.remove("a")
    assert list(two_cells.push_meta("labdb")) == ["b"]
    assert "not loaded: a" in caplog.text


def test_batch_push_stops_at_once_when_no_cell_can_be_sent(two_cells, labdb):
    ms.register(DictMetadataSource({}, name="readonly"))
    with pytest.raises(MetadataPushNotSupported):
        two_cells.push_meta("readonly")

    labdb.answer = MetadataSourceAuthError("read only token")
    with pytest.raises(MetadataSourceAuthError):
        two_cells.push_meta("labdb")
