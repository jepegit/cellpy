"""Cellpy-owned metadata archive helpers.

``cellpycore.metadata.io.save_archive`` / ``load_archive`` stay deliberate
stubs — real persistence lives here. Use these helpers (or the v9 ``.cellpy``
path which embeds the same document as ``meta.json``).
"""

from __future__ import annotations

import enum
import json
import logging
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional, Union

from cellpycore.config import Cols

from cellpy.parameters.cell_schema import default_schema
from cellpycore.metadata.io import from_dict, to_dict
from cellpycore.metadata.models import CellMeta, TestMeta, TestMetaCollection
from cellpycore.units import CellpyUnits

from cellpy.exceptions import WrongFileVersion
from cellpy.parameters.internal_settings import CellpyLimits
from cellpy.readers import test_meta as test_meta_helpers
from cellpy.readers.cellpy_file.format import CELLPY_FILE_VERSION

if TYPE_CHECKING:
    from cellpy.readers.data_structures import Data

_module_logger = logging.getLogger(__name__)

PathLike = Union[str, Path]
MetaArchiveSource = Union["Data", TestMetaCollection, TestMeta]


def _json_default(obj: Any) -> Any:
    if isinstance(obj, enum.Enum):
        return obj.value
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, Path):
        return obj.as_posix()
    # OtherPath / path-like without being a pathlib.Path
    if hasattr(obj, "as_posix"):
        try:
            return obj.as_posix()
        except Exception:
            pass
    if hasattr(obj, "__fspath__"):
        return Path(obj).as_posix()
    if hasattr(obj, "item"):
        return obj.item()
    return str(obj)


def build_meta_document(
    data: "Data",
    *,
    cellpy_units: Optional[Mapping[str, Any]] = None,
    frames_had_test_id: Optional[Mapping[str, bool]] = None,
) -> dict:
    """Build the archive / v9 ``meta.json`` document from a ``Data`` object."""
    tests_doc: dict[str, dict] = {}
    cell_doc: Optional[dict] = None
    active_tester_id = test_meta_helpers._unwrap(
        getattr(data.meta_test_dependent, "test_ID", None)
    )
    for record in data.tests:
        payload = to_dict(record)
        if cell_doc is None and isinstance(payload.get("cell"), dict):
            cell_doc = payload["cell"]
        if int(record.test_id) == int(data.active_test_id):
            payload["tester_assigned_test_id"] = active_tester_id
        tests_doc[str(record.test_id)] = payload

    if cell_doc is None:
        cell_doc = to_dict(CellMeta())

    schema = default_schema()
    doc = {
        "cellpy_file_version": CELLPY_FILE_VERSION,
        "schema_version": Cols.__version__,
        "raw_schema_version": schema.raw.__version__,
        "step_schema_version": schema.step.__version__,
        "cycle_schema_version": schema.cycle.__version__,
        "cell": cell_doc,
        "tests": tests_doc,
        "raw_units": dict(data.raw_units),
        "cellpy_units": dict(cellpy_units) if cellpy_units else {},
        "limits": dict(data.raw_limits),
        "limits_recorded": bool(getattr(data, "raw_limits_recorded", False)),
        "active_test_id": int(data.active_test_id),
        "loaded_from": getattr(data, "loaded_from", None),
    }
    if frames_had_test_id is not None:
        doc["frames_had_test_id"] = dict(frames_had_test_id)
    links = getattr(data, "external_links", None) or {}
    if links:
        doc["external_links"] = {
            name: (link.to_dict() if hasattr(link, "to_dict") else dict(link))
            for name, link in links.items()
        }
    cycle_opening = getattr(data, "cycle_opening", None)
    if cycle_opening is not None:
        doc["cycle_opening"] = cycle_opening
    cccv_split = getattr(data, "cccv_split", False)
    if cccv_split:
        doc["cccv_split"] = cccv_split
    counter_resets = getattr(data, "counter_resets", None)
    if counter_resets:
        doc["counter_resets"] = [dict(record) for record in counter_resets]
    cleaning_steps = getattr(data, "cleaning_steps", None)
    if cleaning_steps:
        # raw.parquet holds the cleaned rows; the original is not in the file (#1436)
        doc["curation"] = {"only_processed": True, "recipe": [dict(record) for record in cleaning_steps]}
    return doc


def build_meta_document_from_collection(
    collection: TestMetaCollection,
    *,
    cell: Optional[CellMeta] = None,
    active_test_id: Optional[int] = None,
) -> dict:
    """Build an archive document from a standalone ``TestMetaCollection``."""
    tests_doc = {str(record.test_id): to_dict(record) for record in collection}
    cell_doc = to_dict(cell) if cell is not None else to_dict(CellMeta())
    if active_test_id is None:
        active_test_id = (
            collection.test_ids[0] if collection.test_ids else 0
        )
    schema = default_schema()
    return {
        "cellpy_file_version": CELLPY_FILE_VERSION,
        "schema_version": Cols.__version__,
        "raw_schema_version": schema.raw.__version__,
        "step_schema_version": schema.step.__version__,
        "cycle_schema_version": schema.cycle.__version__,
        "cell": cell_doc,
        "tests": tests_doc,
        "raw_units": {},
        "cellpy_units": {},
        "limits": {},
        "active_test_id": int(active_test_id),
        "loaded_from": None,
    }


def collection_from_meta_document(meta_doc: Mapping[str, Any]) -> TestMetaCollection:
    """Rebuild a ``TestMetaCollection`` from an archive document."""
    collection = TestMetaCollection()
    cell_fallback = meta_doc.get("cell") or {}
    for payload in (meta_doc.get("tests") or {}).values():
        if not isinstance(payload, dict):
            continue
        record = from_dict(TestMeta, payload)
        # Only fill shared cell when the record omitted ``cell`` entirely —
        # explicit ``null`` means no linked CellMeta.
        if record.cell is None and cell_fallback and "cell" not in payload:
            record.cell = from_dict(CellMeta, cell_fallback)
        collection.add(record)
    return collection


def apply_meta_document(data: "Data", meta_doc: Mapping[str, Any]) -> None:
    """Apply an archive / v9 ``meta.json`` document onto a ``Data`` object."""
    version = int(meta_doc.get("cellpy_file_version", CELLPY_FILE_VERSION))
    if version != CELLPY_FILE_VERSION:
        raise WrongFileVersion(
            f"meta archive expected cellpy_file_version={CELLPY_FILE_VERSION}, "
            f"got {version}"
        )

    units_payload = dict(meta_doc.get("raw_units") or {})
    limits_payload = dict(meta_doc.get("limits") or {})
    data.raw_units = CellpyUnits(
        **{k: v for k, v in units_payload.items() if k in CellpyUnits()}
    )
    limits = CellpyLimits()
    for key, value in limits_payload.items():
        if key in limits:
            limits[key] = value
    data.raw_limits = limits
    data.raw_limits_recorded = bool(meta_doc.get("limits_recorded", False))
    if meta_doc.get("loaded_from") is not None:
        data.loaded_from = meta_doc["loaded_from"]
    data.meta_common.cellpy_file_version = version

    active_id = int(meta_doc.get("active_test_id", 0))
    data._active_test_id = active_id

    links_doc = meta_doc.get("external_links") or {}
    if isinstance(links_doc, Mapping):
        from cellpy.readers.metadata_sources.contract import ExternalLink

        data.external_links = {
            str(name): ExternalLink.from_dict(payload)
            for name, payload in links_doc.items()
            if isinstance(payload, Mapping)
        }
    data.cycle_opening = meta_doc.get("cycle_opening")
    data.cccv_split = meta_doc.get("cccv_split") or False
    data.counter_resets = [dict(record) for record in meta_doc.get("counter_resets") or []]
    data.cleaning_steps = [dict(record) for record in (meta_doc.get("curation") or {}).get("recipe") or []]

    tests_doc = meta_doc.get("tests") or {}
    cell_fallback = meta_doc.get("cell") or {}

    records: dict[int, TestMeta] = {}
    tester_assigned: dict[int, Any] = {}
    for payload in tests_doc.values():
        if not isinstance(payload, dict):
            continue
        tid_key = int(payload.get("test_id", 0))
        if "tester_assigned_test_id" in payload:
            tester_assigned[tid_key] = payload.get("tester_assigned_test_id")
        record = from_dict(TestMeta, payload)
        if record.cell is None and cell_fallback and "cell" not in payload:
            record.cell = from_dict(CellMeta, cell_fallback)
        records[int(record.test_id)] = record

    if active_id not in records and records:
        active_id = next(iter(records))
        data._active_test_id = active_id

    active_record = records.get(active_id)
    data._extra_tests = {tid: rec for tid, rec in records.items() if tid != active_id}

    if active_record is not None:
        test_meta_helpers.apply_test_meta_to_legacy(
            active_record, data.meta_common, data.meta_test_dependent
        )
        if active_id in tester_assigned:
            data.meta_test_dependent.test_ID = tester_assigned[active_id]
        provenance = {}
        for key in test_meta_helpers._CORE_ONLY_TEST_FIELDS - {"cell", "comment"}:
            value = getattr(active_record, key, None)
            if value is not None:
                provenance[key] = value
        data._provenance = provenance


def save_meta_archive(
    source: MetaArchiveSource,
    path: PathLike,
    *,
    cellpy_units: Optional[Mapping[str, Any]] = None,
    cell: Optional[CellMeta] = None,
    active_test_id: Optional[int] = None,
) -> None:
    """Save a metadata archive JSON file (cellpy-owned; core stubs stay stubs).

    Args:
        source: A ``Data`` object, ``TestMetaCollection``, or single ``TestMeta``.
        path: Destination path (typically ``*.meta.json``).
        cellpy_units: Optional units mapping when ``source`` is ``Data``.
        cell: Optional shared ``CellMeta`` when saving a collection alone.
        active_test_id: Active test when saving a collection alone.
    """
    if isinstance(source, TestMeta):
        collection = TestMetaCollection()
        collection.add(source)
        doc = build_meta_document_from_collection(
            collection, cell=cell, active_test_id=active_test_id
        )
    elif isinstance(source, TestMetaCollection):
        doc = build_meta_document_from_collection(
            source, cell=cell, active_test_id=active_test_id
        )
    else:
        doc = build_meta_document(source, cellpy_units=cellpy_units)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, default=_json_default), encoding="utf-8")
    _module_logger.debug("wrote meta archive %s", path)


def load_meta_archive(path: PathLike) -> dict:
    """Load a metadata archive JSON document.

    Returns:
        The archive document (same shape as v9 ``meta.json``).
    """
    path = Path(path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    version = int(doc.get("cellpy_file_version", 0))
    if version != CELLPY_FILE_VERSION:
        raise WrongFileVersion(
            f"Unsupported meta archive version {version} in {path}"
        )
    return doc


def _scalarize_hdf5_meta_row(meta_dict: Mapping[str, Any]) -> dict[str, Any]:
    """Collapse single-row HDF5 meta columns (list-of-one) to scalars."""
    out: dict[str, Any] = {}
    for key, value in meta_dict.items():
        if isinstance(value, list):
            out[key] = value[0] if len(value) == 1 else value
        else:
            out[key] = value
    return out


def _read_meta_hdf5(path: Path) -> dict:
    """Read HDF5 ``/info`` metadata without loading raw/steps/summary."""
    from cellpy.parameters import prms
    from cellpy.readers import externals
    from cellpy.readers.cellpy_file.format import require_hdf5_support

    require_hdf5_support(f"reading metadata from the HDF5 cellpy-file {path}")
    parent = prms._cellpyfile_root
    common_dir = prms._cellpyfile_common_meta
    test_dir = prms._cellpyfile_test_dependent_meta

    with externals.pandas.HDFStore(path, mode="r") as store:
        try:
            meta_table = store.select(parent + common_dir)
        except KeyError as e:
            raise WrongFileVersion(
                f"No common metadata table in HDF5 cellpy-file {path}"
            ) from e
        cell = _scalarize_hdf5_meta_row(meta_table.to_dict(orient="list"))
        tests: dict[str, Any] = {}
        try:
            test_table = store.select(parent + test_dir)
        except KeyError:
            test_table = None
        if test_table is not None and not test_table.empty:
            # One row per test in typical files; expose row 0 under "0".
            row = test_table.iloc[0].to_dict()
            tests["0"] = row

    return {
        "cellpy_file_version": cell.get("cellpy_file_version", 0),
        "cell": cell,
        "tests": tests,
        "loaded_from": str(path),
    }


def read_meta(path: PathLike) -> dict:
    """Read cellpy-file metadata without materialising raw/steps/summary.

    Supports v9 ``.cellpy`` zips (``meta.json`` member), standalone
    ``*.meta.json`` archives, and legacy HDF5 cellpy files (``/info`` only).

    Cycle counts are **not** in the metadata document — use a full
    ``cellpy.get`` (or a summary peek) when a browser needs ``#cycles``.

    Args:
        path: Path to a ``.cellpy`` / ``.h5`` / ``.hdf5`` file or a
            ``*.meta.json`` archive.

    Returns:
        A metadata document. For v9 / ``*.meta.json`` this is the archive
        shape (``cell``, ``tests``, units, …). For HDF5 it is a reduced
        dict with at least ``cellpy_file_version``, ``cell``, and ``tests``.

    Raises:
        IOError: If ``path`` does not exist.
        WrongFileVersion: If the file is an unsupported cellpy version.
        CorruptCellpyFile: If a v9 zip is missing ``meta.json``.
    """
    path = Path(path)
    if not path.is_file():
        raise IOError(f"File does not exist: {path}")

    name = path.name.lower()
    if name.endswith(".meta.json"):
        return load_meta_archive(path)

    from cellpy.readers.cellpy_file import v9 as cellpy_file_v9

    if cellpy_file_v9.is_zip_cellpy(path):
        return cellpy_file_v9.read_meta(path)

    from cellpy import legacy

    meta = _read_meta_hdf5(path)
    legacy.warn_v8_format()
    return meta
