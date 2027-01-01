"""Cellpy-file format v9 — zip-of-parquet + sidecar ``meta.json``.

On-disk frames use **native** column names (``cellpycore`` schema). The current
runtime still speaks legacy names, so ``save`` translates legacy → native before
writing and ``load`` translates native → legacy after reading (I/O boundary
adapter).

Metadata document shape is owned by ``meta_archive`` (cellpy policy; core
``save_archive`` / ``load_archive`` stubs stay stubs).
"""

from __future__ import annotations

import io
import json
import logging
import shutil
import zipfile
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Callable, Mapping, Optional, Union

from cellpy import legacy
from cellpy.exceptions import CorruptCellpyFile, WrongFileVersion
from cellpy.readers import data_structures as ds
from cellpy.readers import externals
from cellpy.readers.cellpy_file import fids as cellpy_file_fids
from cellpy.readers.cellpy_file import meta_archive
from cellpy.readers.cellpy_file import translate as cellpy_file_translate
from cellpy.readers.cellpy_file.atomic import atomic_write
from cellpy.readers.cellpy_file.format import (
    CELLPY_FILE_VERSION,
    META_JSON_NAME,
    V9_EXTENSION,
    V9_FID_PARQUET,
    V9_RAW_PARQUET,
    V9_STEPS_PARQUET,
    V9_SUMMARY_PARQUET,
    ZIP_LOCAL_HEADER_MAGIC,
)
from cellpy.readers.cellpy_file.selectors import CellpyManifest, LoadLimits, LoadResult

if TYPE_CHECKING:
    from cellpy.readers.data_structures import Data

_module_logger = logging.getLogger(__name__)

PathLike = Union[str, Path]
_TEST_ID = "test_id"
_CYCLE_NUM = "cycle_num"
_FRAME_MEMBERS = {
    "raw": V9_RAW_PARQUET,
    "steps": V9_STEPS_PARQUET,
    "summary": V9_SUMMARY_PARQUET,
    "fid": V9_FID_PARQUET,
}
# Accept common aliases when projecting / filtering cycles.
_CYCLE_ALIASES = frozenset({"cycle", "cycle_index", "cycle_num"})
_VALID_FRAMES = frozenset(_FRAME_MEMBERS)


def _read_zip(path: Path) -> zipfile.ZipFile:
    """Open a cellpy-file zip for reading; a damaged zip is `CorruptCellpyFile`."""
    try:
        return zipfile.ZipFile(path, mode="r")
    except zipfile.BadZipFile as e:
        raise CorruptCellpyFile(
            f"{path} is not a readable cellpy-file (damaged or truncated zip: {e})"
        ) from e


def is_zip_cellpy(path: PathLike) -> bool:
    """True if ``path`` looks like a zip archive (PK\\x03\\x04 local header)."""
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == ZIP_LOCAL_HEADER_MAGIC
    except OSError:
        return False


def _frames_had_test_id(data: "Data") -> dict[str, bool]:
    """Record which frames already carried ``test_id`` before native inject."""
    return {
        "raw": bool(
            getattr(data, "raw", None) is not None
            and len(data.raw.columns)
            and _TEST_ID in data.raw.columns
        ),
        "steps": bool(
            getattr(data, "steps", None) is not None
            and len(data.steps.columns)
            and _TEST_ID in data.steps.columns
        ),
        "summary": bool(
            getattr(data, "summary", None) is not None
            and len(data.summary.columns)
            and _TEST_ID in data.summary.columns
        ),
    }


def _strip_injected_test_id(data: "Data", had: Mapping[str, bool]) -> None:
    """Drop ``test_id`` from steps/summary when it was only injected at save."""
    if not had.get("steps") and getattr(data, "steps", None) is not None:
        if _TEST_ID in data.steps.columns:
            data.steps = data.steps.drop(columns=[_TEST_ID])
    if not had.get("summary") and getattr(data, "summary", None) is not None:
        if _TEST_ID in data.summary.columns:
            data.summary = data.summary.drop(columns=[_TEST_ID])


def _normalize_frame_nulls(frame):
    """Align parquet nulls with pandas float-NaN convention used by HDF5 loads."""
    return frame.replace({None: externals.numpy.nan})


# Parquet already compresses columns. zstd:3 matches old zip-DEFLATE size
# without a second zip compressor (#912). Readers still accept snappy (#898).
PARQUET_COMPRESSION = "zstd"
PARQUET_COMPRESSION_LEVEL = 3


def _frame_to_parquet_bytes(frame) -> bytes:
    buf = io.BytesIO()
    to_write = frame
    if getattr(frame, "index", None) is not None and frame.index.name is not None:
        name = frame.index.name
        if name in frame.columns:
            to_write = frame.reset_index(drop=True)
        else:
            to_write = frame.reset_index()
    to_write.to_parquet(
        buf,
        index=False,
        engine="pyarrow",
        compression=PARQUET_COMPRESSION,
        compression_level=PARQUET_COMPRESSION_LEVEL,
    )
    return buf.getvalue()


def _verify_members(path: Path, required: list[str]) -> None:
    """Reject a staged v9 zip that does not hold every expected member.

    Only the central directory is read, so this stays cheap even for a large
    ``raw.parquet``.
    """
    with zipfile.ZipFile(path, mode="r") as zf:
        names = set(zf.namelist())
    missing = [name for name in required if name not in names]
    if missing:
        raise CorruptCellpyFile(
            f"staged cellpy-file {path} is incomplete - missing zip member(s) {missing}"
        )


def _read_parquet_member(
    zf: zipfile.ZipFile,
    name: str,
    *,
    columns: list[str] | None = None,
    cycles: list[int] | None = None,
):
    """Read one parquet zip member into a pandas frame.

    ``columns`` is an on-disk (native) name list for pyarrow projection.
    ``cycles`` filters rows where ``cycle_num`` is in the list (v9 native).
    """
    import pyarrow.parquet as pq

    try:
        raw = zf.read(name)
    except KeyError as e:
        raise CorruptCellpyFile(f"missing zip member {name!r}") from e
    buffer = io.BytesIO(raw)
    if columns is None and cycles is None:
        frame = externals.pandas.read_parquet(buffer, engine="pyarrow")
        return _normalize_frame_nulls(frame)

    parquet = pq.ParquetFile(buffer)
    schema_names = list(parquet.schema_arrow.names)
    read_columns = columns
    if read_columns is not None:
        missing = [col for col in read_columns if col not in schema_names]
        if missing:
            raise ValueError(
                f"{name} has no column(s) {missing}; available: {schema_names}"
            )
        if cycles is not None and _CYCLE_NUM in schema_names and _CYCLE_NUM not in read_columns:
            read_columns = [*read_columns, _CYCLE_NUM]

    filters = None
    if cycles is not None:
        if _CYCLE_NUM not in schema_names:
            raise ValueError(
                f"cycles= requires a {_CYCLE_NUM!r} column on {name}; "
                f"columns are {schema_names}"
            )
        filters = [(_CYCLE_NUM, "in", list(cycles))]

    # ``pq.read_table`` supports filters across pyarrow versions; ParquetFile.read
    # does not always accept the keyword.
    buffer.seek(0)
    table = pq.read_table(buffer, columns=read_columns, filters=filters)
    if (
        columns is not None
        and cycles is not None
        and _CYCLE_NUM in table.column_names
        and _CYCLE_NUM not in columns
    ):
        table = table.drop([_CYCLE_NUM])
    frame = table.to_pandas()
    return _normalize_frame_nulls(frame)


def _copy_raw_member(source: Path) -> Callable[[IO[bytes]], None]:
    """``raw_writer`` that copies ``raw.parquet`` byte for byte from ``source``."""

    def write(fh: IO[bytes]) -> None:
        with zipfile.ZipFile(source, mode="r") as zf, zf.open(V9_RAW_PARQUET) as src:
            shutil.copyfileobj(src, fh, 1 << 20)

    return write


def save(
    data: "Data",
    path: PathLike,
    *,
    cellpy_units: Optional[Mapping[str, Any]] = None,
    raw_writer: Optional[Callable[[IO[bytes]], None]] = None,
) -> None:
    """Write ``Data`` as a v9 ``.cellpy`` zip (parquet tables + ``meta.json``).

    Frames are translated to native column names for storage. The in-memory
    ``data`` object is **not** mutated (work is done on copies).

    ``raw_writer`` streams the ``raw.parquet`` member itself (native names)
    instead of serializing ``data.raw``; the bounded-memory builder uses it
    (#1226). A cell loaded with ``load_raw=False`` copies the raw member from
    the file it was loaded from, so saving it keeps the raw data.
    """
    path = Path(path)
    had_test_id = _frames_had_test_id(data)
    raw_source = getattr(data, "_raw_source", None)
    if raw_writer is None and raw_source is not None and not data.has_data:
        raw_writer = _copy_raw_member(Path(raw_source))
    if raw_writer is not None:
        had_test_id["raw"] = True

    scratch = ds.Data()
    if raw_writer is not None or data.raw is None:
        scratch.raw = externals.pandas.DataFrame()
    else:
        scratch.raw = data.raw.copy()
    scratch.steps = (
        data.steps.copy() if data.steps is not None else externals.pandas.DataFrame()
    )
    scratch.summary = (
        data.summary.copy()
        if data.summary is not None
        else externals.pandas.DataFrame()
    )
    scratch.meta_common = data.meta_common
    scratch.meta_test_dependent = data.meta_test_dependent
    scratch._extra_tests = dict(getattr(data, "_extra_tests", {}) or {})
    scratch._active_test_id = data.active_test_id
    scratch._provenance = dict(getattr(data, "_provenance", {}) or {})
    scratch.external_links = dict(getattr(data, "external_links", {}) or {})
    scratch.raw_units = dict(data.raw_units)  # type: ignore[assignment]
    scratch.raw_limits = dict(data.raw_limits)  # type: ignore[assignment]
    scratch.raw_data_files = list(data.raw_data_files or [])
    scratch.raw_data_files_length = list(data.raw_data_files_length or [])
    scratch.loaded_from = getattr(data, "loaded_from", None)

    cellpy_file_translate.to_native(scratch)

    meta_doc = meta_archive.build_meta_document(
        data,
        cellpy_units=cellpy_units,
        frames_had_test_id=had_test_id,
    )
    meta_doc["active_test_id"] = int(data.active_test_id)

    fid_table = cellpy_file_fids.convert2fid_table(data)
    fid_df = externals.pandas.DataFrame(fid_table)

    required = [META_JSON_NAME, V9_RAW_PARQUET, V9_STEPS_PARQUET, V9_SUMMARY_PARQUET]
    if not fid_df.empty:
        required.append(V9_FID_PARQUET)

    def verify(staged: Path) -> None:
        _verify_members(staged, required)

    # Parquet members are already compressed; DEFLATE-ing them again costs
    # seconds per save and buys almost nothing (#898). meta.json is tiny text
    # and stays deflated. ZIP_STORED is plain zip - old readers handle it.
    with atomic_write(path, verify=verify) as staged:
        with zipfile.ZipFile(staged, mode="w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr(
                META_JSON_NAME,
                json.dumps(meta_doc, indent=2, default=meta_archive._json_default),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            if raw_writer is None:
                zf.writestr(V9_RAW_PARQUET, _frame_to_parquet_bytes(scratch.raw))
            else:
                with zf.open(V9_RAW_PARQUET, mode="w", force_zip64=True) as fh:
                    raw_writer(fh)
            zf.writestr(V9_STEPS_PARQUET, _frame_to_parquet_bytes(scratch.steps))
            zf.writestr(V9_SUMMARY_PARQUET, _frame_to_parquet_bytes(scratch.summary))
            if not fid_df.empty:
                zf.writestr(V9_FID_PARQUET, _frame_to_parquet_bytes(fid_df))

    _module_logger.debug("wrote v9 cellpy-file %s", path)


def _empty_raw_member(zf: zipfile.ZipFile):
    """Zero-row raw frame with the stored columns and dtypes (footer read only)."""
    import pyarrow.parquet as pq

    try:
        with zf.open(V9_RAW_PARQUET) as fh:
            schema = pq.read_schema(fh)
    except KeyError as e:
        raise CorruptCellpyFile(f"missing zip member {V9_RAW_PARQUET!r}") from e
    return schema.empty_table().to_pandas()


def load(filename: PathLike, *, selector=None, load_raw: bool = True) -> LoadResult:
    """Load a v9 ``.cellpy`` zip into a legacy-named ``Data`` object.

    With ``load_raw=False`` the raw frame is left empty (zero rows, stored
    columns) and only steps / summary / metadata are read, so a large cell opens
    in bounded memory. ``data._raw_source`` remembers the file so a later
    ``save`` copies its raw member.
    """
    del selector  # max_cycle selection not implemented for v9 yet
    path = Path(filename)
    if not path.is_file():
        raise IOError(f"File does not exist: {filename}")

    with _read_zip(path) as zf:
        try:
            meta_raw = zf.read(META_JSON_NAME)
        except KeyError as e:
            raise CorruptCellpyFile(
                f"{path} is a zip but missing {META_JSON_NAME}"
            ) from e
        meta_doc = json.loads(meta_raw.decode("utf-8"))
        version = int(meta_doc.get("cellpy_file_version", 0))
        if version != CELLPY_FILE_VERSION:
            raise WrongFileVersion(
                f"Unsupported zip cellpy version {version} in {path}"
            )

        data = ds.Data()
        if load_raw:
            data.raw = _read_parquet_member(zf, V9_RAW_PARQUET)
        else:
            data.raw = _empty_raw_member(zf)
            data._raw_source = str(path)  # type: ignore[attr-defined]
        data.steps = _read_parquet_member(zf, V9_STEPS_PARQUET)
        data.summary = _read_parquet_member(zf, V9_SUMMARY_PARQUET)

        if V9_FID_PARQUET in zf.namelist():
            fid_table = _read_parquet_member(zf, V9_FID_PARQUET)
            data.raw_data_files, data.raw_data_files_length = (
                cellpy_file_fids.convert2fid_list(fid_table)
            )
        else:
            data.raw_data_files = []
            data.raw_data_files_length = []

    meta_archive.apply_meta_document(data, meta_doc)
    # Keep real campaign test_id columns; strip only injected ones.
    legacy.to_legacy(data, injected_test_id=False)
    had = meta_doc.get("frames_had_test_id") or {
        "raw": True,
        "steps": False,
        "summary": False,
    }
    _strip_injected_test_id(data, had)
    data.loaded_from = str(path)

    units_payload = meta_doc.get("cellpy_units")
    stored_units = dict(units_payload) if isinstance(units_payload, Mapping) else None

    limits = LoadLimits()
    return LoadResult.from_limits(
        data, CELLPY_FILE_VERSION, limits, cellpy_units=stored_units
    )


def read_meta(path: PathLike) -> dict:
    """Read the v9 ``meta.json`` document without loading parquet frames.

    Args:
        path: Path to a v9 ``.cellpy`` zip archive.

    Returns:
        The metadata archive document (same shape as written by ``save``).

    Raises:
        IOError: If ``path`` is missing.
        CorruptCellpyFile: If the zip has no ``meta.json`` member.
        WrongFileVersion: If ``cellpy_file_version`` is not the current v9.
    """
    path = Path(path)
    if not path.is_file():
        raise IOError(f"File does not exist: {path}")

    with _read_zip(path) as zf:
        try:
            meta_raw = zf.read(META_JSON_NAME)
        except KeyError as e:
            raise CorruptCellpyFile(
                f"{path} is a zip but missing {META_JSON_NAME}"
            ) from e
        meta_doc = json.loads(meta_raw.decode("utf-8"))

    version = int(meta_doc.get("cellpy_file_version", 0))
    if version != CELLPY_FILE_VERSION:
        raise WrongFileVersion(
            f"Unsupported zip cellpy version {version} in {path}"
        )
    return meta_doc


def _open_v9_zip(path: Path) -> tuple[zipfile.ZipFile, dict]:
    """Open a v9 zip and return ``(ZipFile, meta_doc)``. Caller closes the zip."""
    if not path.is_file():
        raise IOError(f"File does not exist: {path}")
    zf = _read_zip(path)
    try:
        meta_raw = zf.read(META_JSON_NAME)
    except KeyError:
        zf.close()
        raise CorruptCellpyFile(f"{path} is a zip but missing {META_JSON_NAME}") from None
    meta_doc = json.loads(meta_raw.decode("utf-8"))
    version = int(meta_doc.get("cellpy_file_version", 0))
    if version != CELLPY_FILE_VERSION:
        zf.close()
        raise WrongFileVersion(
            f"Unsupported zip cellpy version {version} in {path}"
        )
    return zf, meta_doc


def _parquet_footer(zf: zipfile.ZipFile, member: str) -> tuple[tuple[str, ...], int]:
    """Schema names and row count from a parquet member footer only."""
    import pyarrow.parquet as pq

    try:
        with zf.open(member) as handle:
            parquet = pq.ParquetFile(handle)
            names = tuple(parquet.schema_arrow.names)
            rows = int(parquet.metadata.num_rows)
    except KeyError as e:
        raise CorruptCellpyFile(f"missing zip member {member!r}") from e
    return names, rows


def peek(path: PathLike) -> CellpyManifest:
    """Cheap v9 manifest: ``meta.json`` + parquet footers, no table bodies.

    Does not decompress or materialise raw/steps/summary row data. ``cycle_count``
    is the summary member's row count when present.
    """
    path = Path(path)
    zf, meta_doc = _open_v9_zip(path)
    try:
        infos = {info.filename: info for info in zf.infolist()}
        frames: list[str] = []
        columns: dict[str, tuple[str, ...]] = {}
        num_rows: dict[str, int] = {}
        member_sizes: dict[str, int] = {META_JSON_NAME: infos[META_JSON_NAME].file_size}
        for frame, member in _FRAME_MEMBERS.items():
            if member not in infos:
                continue
            names, rows = _parquet_footer(zf, member)
            frames.append(frame)
            columns[frame] = names
            num_rows[frame] = rows
            member_sizes[member] = infos[member].file_size
        cycle_count = num_rows.get("summary")
        cell = dict(meta_doc.get("cell") or {})
        tests = dict(meta_doc.get("tests") or {})
        raw_files = num_rows.get("fid", 0)
        return CellpyManifest(
            path=str(path),
            cellpy_file_version=int(meta_doc.get("cellpy_file_version", 0)),
            cell=cell,
            tests=tests,
            frames=tuple(frames),
            columns=columns,
            num_rows=num_rows,
            member_sizes=member_sizes,
            cycle_count=cycle_count,
            raw_data_files=raw_files,
            meta=meta_doc,
        )
    finally:
        zf.close()


def _normalize_cycles(cycles: Any) -> list[int] | None:
    if cycles is None:
        return None
    if isinstance(cycles, range):
        return list(cycles)
    values = [int(value) for value in cycles]
    if not values:
        return []
    return values


def _legacy_to_native_for_frame(frame: str) -> dict[str, str]:
    """Legacy header → on-disk native name for one frame family."""
    from cellpycore.legacy import mapping

    if frame == "summary":
        return {
            legacy: native
            for native, legacy in cellpy_file_translate._summary_native_to_legacy_rename().items()
        }
    if frame == "steps":
        return {legacy: native for native, legacy in mapping.native_to_legacy_step().items()}
    if frame == "raw":
        return {legacy: native for native, legacy in mapping.RAW_PAIRS}
    return {}


def _resolve_on_disk_columns(
    requested: Any,
    *,
    frame: str,
    schema_names: list[str],
) -> list[str] | None:
    """Map a columns= argument to on-disk native names for one frame."""
    if requested is None:
        return None
    if isinstance(requested, Mapping):
        if frame not in requested or requested[frame] is None:
            return None
        names = list(requested[frame])
    else:
        names = list(requested)
    resolved: list[str] = []
    legacy_to_native = _legacy_to_native_for_frame(frame)
    for name in names:
        if name in schema_names:
            resolved.append(name)
            continue
        if name in _CYCLE_ALIASES and _CYCLE_NUM in schema_names:
            if _CYCLE_NUM not in resolved:
                resolved.append(_CYCLE_NUM)
            continue
        native = legacy_to_native.get(name)
        if native and native in schema_names:
            resolved.append(native)
            continue
        raise ValueError(
            f"unknown column {name!r} for frame {frame!r}; available: {schema_names}"
        )
    return resolved


def _columns_for_frame(columns: Any, frame: str) -> Any:
    if columns is None:
        return None
    if isinstance(columns, Mapping):
        return columns
    return columns


def read_frames(
    path: PathLike,
    *,
    frames: tuple[str, ...] | list[str] = ("summary",),
    columns: Mapping[str, list[str]] | list[str] | tuple[str, ...] | None = None,
    cycles: Any = None,
) -> LoadResult:
    """Load only the requested v9 frames (default: summary only).

    Unrequested parquet members are not read. ``columns`` projects with
    pyarrow (native on-disk names; ``cycle`` / ``cycle_index`` alias
    ``cycle_num``). ``cycles`` keeps rows whose ``cycle_num`` is in the list
    or range. Always applies ``meta.json``. Returns the same ``LoadResult``
    shape as ``load`` (legacy-named frames, then ``CellpyCell`` may re-native).
    """
    wanted = tuple(frames)
    unknown = [name for name in wanted if name not in _VALID_FRAMES]
    if unknown:
        raise ValueError(
            f"unknown frame(s) {unknown}; expected one of {sorted(_VALID_FRAMES)}"
        )
    if not wanted:
        raise ValueError("frames must list at least one of raw, steps, summary, fid")

    path = Path(path)
    cycle_values = _normalize_cycles(cycles)
    zf, meta_doc = _open_v9_zip(path)
    try:
        data = ds.Data()
        data.raw = externals.pandas.DataFrame()
        data.steps = externals.pandas.DataFrame()
        data.summary = externals.pandas.DataFrame()
        data.raw_data_files = []
        data.raw_data_files_length = []

        for frame in wanted:
            member = _FRAME_MEMBERS[frame]
            if member not in zf.namelist():
                if frame == "fid":
                    continue
                raise CorruptCellpyFile(f"missing zip member {member!r}")
            import pyarrow.parquet as pq

            # Resolve projection against the footer without a full decode first.
            with zf.open(member) as handle:
                schema_names = list(pq.ParquetFile(handle).schema_arrow.names)
            on_disk = _resolve_on_disk_columns(
                _columns_for_frame(columns, frame),
                frame=frame,
                schema_names=schema_names,
            )
            use_cycles = cycle_values if _CYCLE_NUM in schema_names else None
            if cycle_values is not None and use_cycles is None and frame in {
                "summary",
                "steps",
                "raw",
            }:
                raise ValueError(
                    f"cycles= needs {_CYCLE_NUM!r} on {frame}; columns are {schema_names}"
                )
            table = _read_parquet_member(
                zf, member, columns=on_disk, cycles=use_cycles
            )
            if frame == "raw":
                data.raw = table
            elif frame == "steps":
                data.steps = table
            elif frame == "summary":
                data.summary = table
            elif frame == "fid":
                data.raw_data_files, data.raw_data_files_length = (
                    cellpy_file_fids.convert2fid_list(table)
                )

        # Summary-only (and other partial) loads must not open raw/steps members
        # that were not requested — including the schema-only raw peek that
        # ``load_raw=False`` performs. Leave raw as an empty frame with no
        # ``_raw_source``; callers that need a later raw-preserving save should
        # use ``load(..., load_raw=False)`` instead.

        meta_archive.apply_meta_document(data, meta_doc)
        legacy.to_legacy(data, injected_test_id=False)
        had = meta_doc.get("frames_had_test_id") or {
            "raw": True,
            "steps": False,
            "summary": False,
        }
        _strip_injected_test_id(data, had)
        data.loaded_from = str(path)

        units_payload = meta_doc.get("cellpy_units")
        stored_units = dict(units_payload) if isinstance(units_payload, Mapping) else None
        return LoadResult.from_limits(
            data, CELLPY_FILE_VERSION, LoadLimits(), cellpy_units=stored_units
        )
    finally:
        zf.close()


def get_version_from_zip(path: PathLike) -> int:
    """Read ``cellpy_file_version`` from a v9 zip's ``meta.json``."""
    return int(read_meta(path).get("cellpy_file_version", 0))


def suggest_extension() -> str:
    """Default filename extension for v9 (without the leading dot)."""
    return V9_EXTENSION.lstrip(".")


# Re-export for callers that imported these from v9 during Milestone A.
build_meta_document = meta_archive.build_meta_document
apply_meta_document = meta_archive.apply_meta_document
