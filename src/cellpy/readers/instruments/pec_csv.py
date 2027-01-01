"""PEC csv-type data files.

Ported to the loader contract in Stage 6 (P3, #1368): `PecCsvReader` reads
one export into a canonical, unit-normalised frame and `PecCsvLoader` (the
module's ``LOADER``) is the `InstrumentLoader` over it. They are separate
classes because the reader keeps the file it reads in ``name`` (the chunk
readers and their messages use it), while the contract's ``name`` is the
loader name.

Multi-cell exports (#827): PEC can write the cells of one test side by side
in one file, each cell with its own copy of the column headers (``Test, Cell,
..., Station Temperature``), padded with empty fields where a cell has fewer
rows. `PecCsvReader` finds these column blocks; `PecCsvLoader.load` gives one
`LoaderResult` per cell, or the one picked with ``cell=``. ``cellpy.get`` makes
one cell, so it needs ``cell=`` for such a file; `load_pec_csv_cells` loads
them all, one ``CellpyCell`` per cell.
"""

import csv
import dataclasses
import logging
import pathlib
import re
import warnings

import numpy as np
import pandas as pd
from dateutil.parser import parse
from pandas.tseries.api import guess_datetime_format

from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.hooks import cycle_number_not_zero

logger = logging.getLogger(__name__)

# Strings pandas skips, like NaN, when it picks the value to guess a date format from.
_NAT_STRINGS = frozenset({"NaT", "nat", "NAT", "nan", "NaN", "NAN"})


def inspect_pec_csv_metadata(file_name):
    """Inspect PEC CSV preamble metadata without loading the full dataset."""

    reader = PecCsvReader()
    reader.open(file_name)
    metadata = reader._parse_metadata()
    metadata["file_name"] = pathlib.Path(file_name)
    metadata["test_number"] = _extract_test_number_from_pec_path(file_name)
    return metadata


def group_pec_csv_files_by_lot(file_names):
    """Group PEC CSV files by LotID and sort each group by numeric test id."""

    grouped = {}
    for file_name in file_names:
        metadata = inspect_pec_csv_metadata(file_name)
        lot_id = metadata.get("lot_id") or "<missing>"
        grouped.setdefault(lot_id, []).append(metadata)

    grouped_files = {}
    for lot_id, entries in grouped.items():
        ordered_entries = sorted(
            entries,
            key=lambda entry: (
                entry["test_number"] is None,
                (
                    entry["test_number"]
                    if entry["test_number"] is not None
                    else float("inf")
                ),
                pathlib.Path(entry["file_name"]).name,
            ),
        )
        grouped_files[lot_id] = [entry["file_name"] for entry in ordered_entries]
    return grouped_files


def load_pec_csv_groups_by_lot(file_names, **kwargs):
    """Load PEC CSV files into one CellpyCell per LotID."""

    from cellpy.readers.cellreader import CellpyCell

    cells = {}
    grouped_files = group_pec_csv_files_by_lot(file_names)
    for lot_id, files in grouped_files.items():
        cell = CellpyCell()
        cell.from_raw(files, instrument="pec_csv", **kwargs)
        _update_pec_group_metadata(cell, lot_id, files)
        cells[lot_id] = cell
    return cells


def list_pec_csv_cells(file_name):
    """The cells in a PEC csv export, in file order (#827).

    Returns:
        One name per cell: its ``Cell ID`` value (``cell_<position>`` when the
        block has none). A single-cell export gives one name. Pass a name, or
        its position from 0, as ``cell=`` to ``cellpy.get``.
    """
    reader = PecCsvReader()
    reader.open(file_name)
    return reader.cell_names()


def load_pec_csv_cells(file_name, **kwargs):
    """Load each cell of a (multi-cell) PEC csv export into its own CellpyCell.

    Args:
        file_name: the PEC csv export.
        **kwargs: passed to ``cellpy.get`` for every cell (``mass=``,
            ``passthrough_columns=``, ...). ``cell`` and ``instrument`` are set
            here.

    Returns:
        dict of cell name (see `list_pec_csv_cells`) -> ``CellpyCell``, in file
        order. Each cell's ``cell_name`` is that name unless ``cell_name`` is
        given.
    """
    import cellpy

    for key in ("cell", "instrument"):
        if key in kwargs:
            raise TypeError(f"load_pec_csv_cells sets {key!r} itself")
    names = list_pec_csv_cells(file_name)
    return {
        name: cellpy.get(file_name, instrument="pec_csv", cell=position, **kwargs)
        for position, name in enumerate(names)
    }


def _unique_cell_names(cell_ids):
    """One name per cell: its id, else ``cell_<position>``; repeats get ``_<position>``."""
    names = []
    for position, cell_id in enumerate(cell_ids):
        name = f"cell_{position}" if cell_id is None or pd.isna(cell_id) else str(cell_id)
        if name in names:
            name = f"{name}_{position}"
        names.append(name)
    return names


def _extract_test_number_from_pec_path(file_name):
    match = re.search(r"Test(\d+)\.csv$", pathlib.Path(file_name).name)
    if match is None:
        return None
    return int(match.group(1))


def _update_pec_group_metadata(cell, lot_id, files):
    metadata_entries = [inspect_pec_csv_metadata(file_name) for file_name in files]

    if cell.data.custom_info is None:
        cell.data.custom_info = {}

    pec_metadata = dict(cell.data.custom_info.get("pec_metadata", {}))
    pec_metadata["lot_id"] = None if lot_id == "<missing>" else lot_id

    group_metadata = {
        "grouped_by": "lot_id",
        "lot_ids": sorted(
            {
                entry["lot_id"]
                for entry in metadata_entries
                if entry.get("lot_id") not in [None, ""]
            }
        ),
        "source_test_ids": [
            entry["test_number"]
            for entry in metadata_entries
            if entry["test_number"] is not None
        ],
        "source_files": [pathlib.Path(file_name) for file_name in files],
    }

    cell.data.custom_info["pec_metadata"] = pec_metadata
    cell.data.custom_info["pec_group_metadata"] = group_metadata


class ChunkedRead:
    """Read one PEC export ``chunk_rows`` rows at a time.

    ``cellpy.get(..., chunk_rows=n)`` and ``build_cellpy_file(..., chunk_rows=n)``
    use this. Pass it as the ``chunked`` loader keyword only when folding the
    chunks yourself::

        chunks = ChunkedRead(500_000)
        c = cellpy.get(path, instrument="pec_csv", chunked=chunks)
        while (raw := chunks.next_frame()) is not None:
            ...  # fold the harmonized rows into c
        chunks.finish(c.data)

    The load holds the first chunk only, and `next_frame` returns the others
    as harmonized native frames. A chunk ends wherever its last row is, also
    inside a cycle or a step, so no chunk is longer than ``chunk_rows`` however
    long the cycles are; the fold joins the steps up again (see
    ``cellpy.readers.streaming``). A pre-pass over the cycle and
    capacity/energy columns gives each chunk what harmonizing needs from the
    whole file (the zero-based cycle shift and the forgotten-reset threshold),
    so the chunks together equal a whole-file read.
    """

    def __init__(self, chunk_rows):
        if isinstance(chunk_rows, bool) or not isinstance(chunk_rows, int) or chunk_rows < 1:
            raise ValueError(f"chunk_rows must be a positive integer, got {chunk_rows!r}")
        self.chunk_rows = chunk_rows
        self.loader = None
        self.shift_cycles = False
        self.scales = {}
        #: rows read so far
        self.rows = 0
        self.cell_id = None
        #: datetime column → format pinned from the first chunk with a value
        self.formats = {}
        #: the file's record on the loaded cell (set by ``PecCsvLoader.finish_legacy_data``)
        self.fid = None
        self.pec_metadata = None
        #: why ``parse`` failed (the load swallows parse errors)
        self.error = None
        self._dtypes = {}
        self._reader = None
        self._declarations = None
        self._last_cycle = None
        self._reset_state = None
        self._last_valid = None
        self._last_row = None

    def start(self, loader):
        """Scan the whole file and return its first chunk (called by ``parse``)."""
        self.loader = loader
        self.shift_cycles, self.scales, missing = loader._scan_whole_file(self.chunk_rows)
        if missing:
            raise LoaderError(
                f"{loader.name}: {missing} row(s) have no cycle number; a chunked read "
                "cannot group them as a whole-file read does - read the file without chunk_rows"
            )
        self._reader = loader._read_csv(chunksize=self.chunk_rows)
        try:
            first = self._next_vendor()
        except Exception:
            self.close()
            raise
        if first is None:
            return loader._vendor_frame(loader._read_csv(nrows=0), self)
        self._last_cycle = first.get_column("cycle").max()
        return first

    def close(self):
        """Close the file (`next_frame` closes it at the end of the file)."""
        if self._reader is not None:
            self._reader.close()
            self._reader = None

    def _next_vendor(self):
        """The vendor frame of the next rows of the file (``None`` at the end)."""
        while (frame := self._read_frame()) is not None:
            if frame.height:
                return frame
        return None

    def _read_frame(self):
        """The vendor frame of the next ``chunk_rows`` rows (``None`` at the end, closing the file)."""
        if self._reader is None:
            return None
        df = next(self._reader, None)
        if df is None:
            self.close()
            return None
        return self.loader._vendor_frame(df, self)

    def reset_state(self, column_map):
        """The ``harmonize.ResetState`` shared by all chunks of the file."""
        from cellpy.readers.instruments.harmonize import ResetState

        if self._reset_state is None:
            scales = {column_map[name]: value for name, value in self.scales.items() if name in column_map}
            self._reset_state = ResetState(scales=scales)
        return self._reset_state

    def track(self, df, cell_id, valid):
        """Note what the whole-file record needs from a chunk (canonical names)."""
        if self.cell_id is None:
            self.cell_id = cell_id
        if len(valid):
            self._last_valid = df.iloc[[valid[-1]]]
        if len(df):
            self._last_row = df.iloc[[-1]]
        self.rows += len(df)

    def conform(self, vendor):
        """Keep each column's dtype from chunk to chunk.

        pandas infers dtypes per chunk: a column with no value in a chunk is
        cast to the dtype the column has where it holds values. Numeric types
        that differ are left for the fold to widen; any other difference
        raises.
        """
        import polars as pl

        casts = []
        for name, dtype in vendor.schema.items():
            empty = vendor.get_column(name).null_count() == vendor.height
            known, has_values = self._dtypes.get(name, (None, False))
            if known is None or (not has_values and not empty):
                if known is not None and not _compatible(dtype, known):
                    self._dtype_conflict(name, known, dtype)
                self._dtypes[name] = (dtype, not empty)
                continue
            if dtype == known:
                continue
            if empty:
                casts.append(pl.col(name).cast(known))
            elif not _compatible(dtype, known):
                self._dtype_conflict(name, known, dtype)
        return vendor.with_columns(casts) if casts else vendor

    def _dtype_conflict(self, name, known, dtype):
        raise LoaderError(
            f"{self.loader.name}: column {name!r} reads as {known} in one chunk and "
            f"{dtype} in another; leave it out with passthrough_columns, or read "
            "the file without chunking"
        )

    def next_frame(self):
        """The harmonized native frame of the next chunk after the first (``None`` at the end)."""
        from cellpy.readers.instruments.harmonize import harmonize

        if self.loader is None:
            return None
        vendor = self._next_vendor()
        if vendor is None:
            return None
        cycles = vendor.get_column("cycle")
        if cycles.min() < self._last_cycle:
            self.close()
            raise LoaderError(
                f"{self.loader.name}: cycle {cycles.min()} comes back after cycle {self._last_cycle}; "
                "a chunked read needs cycle numbers that do not decrease - read the file without chunk_rows"
            )
        self._last_cycle = cycles.max()
        if self._declarations is None:
            if self._reset_state is not None:
                # the warnings of these chunks are not shown, so skip that check
                # (``replace`` keeps the shared ``starts``)
                self._reset_state = dataclasses.replace(self._reset_state, check_inside_cycles=False)
            self._declarations = self.loader.declarations()
        from cellpy.readers.thread_warnings import capture

        with capture():
            return harmonize(vendor, self._declarations, strict=False)

    def finish(self, data):
        """Make ``data``'s record of the file cover all its rows, not just the first chunk."""
        rows = [frame for frame in (self._last_valid, self._last_row) if frame is not None]
        last = 0
        if rows:
            shell = pd.concat(rows)
            last = shell["data_point"].max()
        self.fid.last_data_point = last if last > 0 else 0
        for index, fid in enumerate(data.raw_data_files):
            if fid is self.fid:
                data.raw_data_files_length[index] = self.rows
        if self.pec_metadata is not None and self.pec_metadata.get("cell_id") is None:
            self.pec_metadata["cell_id"] = self.cell_id


def _compatible(dtype, other):
    return dtype.base_type() == other.base_type() or (dtype.is_numeric() and other.is_numeric())


class PecCsvReader:
    """Reads one PEC csv export into a canonical, unit-normalised frame.

    The file is read where it lies (``temp_file_path`` is the file itself; the
    name stays for the chunk readers). ``name`` is the file being read.
    """

    _HEADER_ALIASES = {
        "test": {"test"},
        "step": {"step"},
        "cycle": {"cycle"},
        "test_time": {
            "totaltimeseconds",
            "totaltimeminutes",
            "totaltimedecimalhours",
            "totaltimehoursinhhmmssxxx",
        },
        "step_time": {
            "steptimeseconds",
            "steptimeminutes",
            "steptimedecimalhours",
            "steptimehoursinhhmmssxxx",
        },
        "date_time": {"realtime"},
        "voltage": {"voltagev", "voltagemv", "voltageuv", "voltageµv"},
        "current": {"currenta", "currentma", "currentua", "currentµa"},
        "charge_capacity": {"chargecapacityah", "chargecapacitymah"},
        "discharge_capacity": {"dischargecapacityah", "dischargecapacitymah"},
        "charge_energy": {"chargeenergymwh", "chargeenergywh", "chargecapacitymwh"},
        "discharge_energy": {
            "dischargeenergymwh",
            "dischargeenergywh",
            "dischargecapacitymwh",
        },
        "internal_resistance": {
            "internalresistance1mohm",
            "internalresistance1ohm",
        },
    }
    _ALL_ALIASES = frozenset().union(*_HEADER_ALIASES.values())
    _REQUIRED_HEADER_FIELDS = {
        "test",
        "step",
        "cycle",
        "date_time",
        "voltage",
        "current",
    }
    _MIN_HEADER_MATCHES = 8
    _TIME_FACTORS = {
        "seconds": 1.0,
        "minutes": 60.0,
        "decimalhours": 3600.0,
    }
    _UNIT_FACTORS = {
        "voltage": {"v": 1.0, "mv": 1e-3, "uv": 1e-6, "µv": 1e-6},
        "current": {"a": 1.0, "ma": 1e-3, "ua": 1e-6, "µa": 1e-6},
        "charge_capacity": {"ah": 1.0, "mah": 1e-3},
        "discharge_capacity": {"ah": 1.0, "mah": 1e-3},
        "charge_energy": {"wh": 1.0, "mwh": 1e-3},
        "discharge_energy": {"wh": 1.0, "mwh": 1e-3},
        "internal_resistance": {"ohm": 1.0, "mohm": 1e-3},
    }
    _COLUMN_KEY_TO_CELLPY_HEADER = {
        "test": "test_id_txt",
        "step": "step_index_txt",
        "cycle": "cycle_index_txt",
        "test_time": "test_time_txt",
        "step_time": "step_time_txt",
        "date_time": "datetime_txt",
        "voltage": "voltage_txt",
        "current": "current_txt",
        "charge_capacity": "charge_capacity_txt",
        "discharge_capacity": "discharge_capacity_txt",
        "charge_energy": "charge_energy_txt",
        "discharge_energy": "discharge_energy_txt",
        "internal_resistance": "internal_resistance_txt",
    }
    _MUST_HAVE_RAW_COLUMNS = [
        "test_time_txt",
        "step_time_txt",
        "current_txt",
        "voltage_txt",
        "step_index_txt",
        "cycle_index_txt",
        "charge_capacity_txt",
        "discharge_capacity_txt",
    ]

    def __init__(self, passthrough_columns=None):
        self.name = None
        self.temp_file_path = None
        self.pec_settings = {}
        self.pec_file_delimiter = ","
        self.number_of_header_lines = None
        self.passthrough_columns = self._check_passthrough_columns(passthrough_columns)
        self._cell_id = None
        self._chunked = None
        self._parsed = False
        self._parsed_columns = []
        #: the data table's header row (as split by ``csv``)
        self._header = []
        #: ``(start, stop)`` column range of each cell in a multi-cell export,
        #: ``None`` for a single-cell export (#827)
        self.cell_blocks = None
        #: the block this reader reads (``None``: the whole table)
        self._block = None

    def open(self, source):
        """Point the reader at ``source`` (a local file) and find its data table."""
        self.name = pathlib.Path(source)
        self.temp_file_path = self.name
        self.number_of_header_lines = self._find_header_length()
        self.cell_blocks = self._find_cell_blocks()
        self._block = None

    def _find_cell_blocks(self):
        """The column ranges of the cells of a multi-cell export, else ``None``.

        A multi-cell export repeats the whole header for each cell, starting
        with ``Test``. Each block must look like a PEC table on its own (the
        same test as for the header row), so a file that merely repeats some
        other column name stays a single-cell export.
        """
        header = self._header
        starts = [i for i, cell in enumerate(header) if self._normalize_header_token(cell) == "test"]
        if len(starts) < 2 or starts[0] != 0:
            return None
        blocks = list(zip(starts, starts[1:] + [len(header)], strict=True))
        for start, stop in blocks:
            matched = self._header_matches(header[start:stop])
            if len(matched) < self._MIN_HEADER_MATCHES or not self._REQUIRED_HEADER_FIELDS <= matched:
                return None
        return blocks

    def cell_names(self):
        """One name per cell (see `list_pec_csv_cells`), in file order."""
        blocks = self.cell_blocks or [(0, len(self._header))]
        positions = []
        for start, stop in blocks:
            found = [i for i in range(start, stop) if self._sanitize_column_name(self._header[i]) == "cell_id"]
            positions.append(found[0] if found else None)
        ids = [None] * len(blocks)
        columns = sorted(p for p in positions if p is not None)
        if columns:
            df = pd.read_csv(
                self.temp_file_path,
                skiprows=self.number_of_header_lines + 1,
                header=None,
                usecols=columns,
                encoding="utf-8-sig",
                dtype=str,
            )
            for index, position in enumerate(positions):
                if position is None:
                    continue
                values = df[position].dropna()
                ids[index] = values.iloc[0] if len(values) else None
        return _unique_cell_names(ids)

    def select_cell(self, cell):
        """Read only ``cell``: its name (see `cell_names`) or position from 0.

        Returns:
            The cell's position.

        Raises:
            LoaderError: no such cell in the file.
        """
        names = self.cell_names()
        if isinstance(cell, (int, np.integer)) and not isinstance(cell, bool):
            position = int(cell)
            if not 0 <= position < len(names):
                raise LoaderError(
                    f"pec_csv: cell={cell!r} is out of range; {self.name} holds {len(names)} cell(s): {names}"
                )
        elif isinstance(cell, str) and cell in names:
            position = names.index(cell)
        else:
            raise LoaderError(
                f"pec_csv: no cell {cell!r} in {self.name}; pass one of {names} or a position from 0"
            )
        if self.cell_blocks is not None:
            self._block = self.cell_blocks[position]
        return position

    @staticmethod
    def _check_passthrough_columns(value):
        if value is None:
            return None
        if isinstance(value, str) or not all(isinstance(v, str) for v in value):
            raise TypeError(
                "passthrough_columns must be None (keep every column) or a list of "
                f"column names to keep besides the core columns, got {value!r}"
            )
        return list(value)

    def _set_passthrough_columns(self, kwargs):
        if "passthrough_columns" in kwargs:
            self.passthrough_columns = self._check_passthrough_columns(
                kwargs["passthrough_columns"]
            )

    @staticmethod
    def _normalize_header_token(token):
        return "".join(ch for ch in token.lower() if ch.isalnum())

    @staticmethod
    def _sanitize_column_name(token):
        token = token.strip()
        token = token.replace("%", "pct")
        token = token.replace("°", "deg")
        token = re.sub(r"[()/\-]+", " ", token)
        token = re.sub(r"\s+", "_", token.strip())
        return token.lower()

    def _header_matches(self, cells):
        normalized_cells = {
            self._normalize_header_token(cell) for cell in cells if cell.strip()
        }
        matched = set()
        for semantic_name, aliases in self._HEADER_ALIASES.items():
            if normalized_cells.intersection(aliases):
                matched.add(semantic_name)
        return matched

    @staticmethod
    def get_raw_units():
        raw_units = dict()
        raw_units["current"] = "A"
        raw_units["charge"] = "Ah"
        raw_units["mass"] = "mg"
        raw_units["voltage"] = "V"
        raw_units["energy"] = "Wh"
        raw_units["time"] = "s"
        raw_units["capacity"] = "Ah"
        raw_units["resistance"] = "ohm"
        return raw_units

    @staticmethod
    def get_raw_limits():
        """Not tested against real PEC data yet."""
        raw_limits = dict()
        raw_limits["current_hard"] = 0.1
        raw_limits["current_soft"] = 1.0
        raw_limits["stable_current_hard"] = 2.0
        raw_limits["stable_current_soft"] = 4.0
        raw_limits["stable_voltage_hard"] = 2.0
        raw_limits["stable_voltage_soft"] = 4.0
        raw_limits["stable_charge_hard"] = 2.0
        raw_limits["stable_charge_soft"] = 5.0
        raw_limits["ir_change"] = 0.00001
        return raw_limits

    #: Canonical, vendor-neutral names ``parse()`` renames matched columns to.
    #: Keyed the same as ``_HEADER_ALIASES`` so the two stay in step. These are
    #: the "vendor" side ``declarations()`` maps to native — see there.
    _CANONICAL = {semantic: semantic for semantic in _COLUMN_KEY_TO_CELLPY_HEADER}

    def parse(self, source, **kwargs):
        """Vendor stage: read PEC csv into a canonical, unit-normalised frame.

        Unlike the configuration-driven loaders, PEC identifies columns by *alias set* and
        carries a **different unit per column** in the header
        (``Voltage (V)`` vs ``(mV)``). ``harmonize()`` has no per-column unit
        scaling, so that scaling happens here: every matched column is renamed
        to its canonical name and converted to the canonical unit, leaving a
        frame ``harmonize()`` can treat like any other (decision, plan §2.6a).

        Args:
            source: the PEC csv export (a local file, read in place).
            passthrough_columns: ``None`` (default) keeps every column of the
                export. A list keeps only the core columns plus the listed
                ones (original header or sanitised name); ``[]`` keeps only
                the core columns. The other columns are never parsed, which
                is most of the memory for wide commercial exports.
            chunked: a reader from `PecCsvLoader.chunked_reader`; only its first chunk of
                rows is parsed here, and it yields the rest.
            cell: the cell to read from a multi-cell export (#827): its name
                (see `cell_names`) or its position from 0. Required for a
                multi-cell export; a single-cell export takes its own name or 0.

        Returns:
            A polars frame whose recognised columns carry canonical names in
            canonical units, plus the file's other columns under sanitised
            names (passthroughs).
        """
        self._set_passthrough_columns(kwargs)
        chunked = kwargs.get("chunked")
        cell = kwargs.get("cell")
        self._chunked = chunked
        self.open(source)
        if self.cell_blocks is not None:
            if chunked is not None:
                raise LoaderError(
                    f"pec_csv: {self.name} holds {len(self.cell_blocks)} cells side by side; "
                    "a chunked read (chunk_rows) does not support multi-cell exports yet"
                )
            if cell is None:
                raise LoaderError(
                    f"pec_csv: {self.name} holds {len(self.cell_blocks)} cells ({self.cell_names()}); "
                    "pick one with cell=<name or position>"
                )
        if cell is not None:
            self.select_cell(cell)

        if chunked is None:
            vendor = self._vendor_frame(self._read_csv())
        else:
            try:
                vendor = chunked.start(self)
            except Exception as exc:
                chunked.error = exc
                raise
        self._parsed = True
        return vendor

    def _vendor_frame(self, df, chunked=None):
        """The canonical, unit-normalised polars frame of ``df`` (consumed).

        ``df`` is the whole data table, or the next chunk of rows of a
        ``chunked`` read; the chunks then together give the whole-table frame.
        """
        import polars as pl

        cell_id = self._take_cell_id(df)
        pec_columns = self._find_pec_columns(df.columns)
        self._rename_to_canonical(df, pec_columns)
        self._sanitize_non_canonical_columns(df)
        self._convert_units_canonical(df, pec_columns, formats=None if chunked is None else chunked.formats)
        self._add_missing_canonical_columns(df, start=0 if chunked is None else chunked.rows)
        first = chunked is None or chunked.rows == 0
        if chunked is not None:
            chunked.track(df, cell_id, self._valid_rows(df))
            cell_id = chunked.cell_id
        if first:
            self._cell_id = cell_id
            self._parsed_columns = list(df.columns)

        # Column by column, so each pandas column is freed once it is copied
        # (a whole-frame from_pandas holds both copies at once).
        vendor = pl.DataFrame(
            [pl.from_pandas(df.pop(name)).alias(name) for name in list(df.columns)]
        )
        del df
        if chunked is not None:
            vendor = chunked.conform(vendor)
        if "cycle" in vendor.columns:
            if chunked is None:
                vendor = cycle_number_not_zero(cycle_column="cycle")(vendor)
            elif chunked.shift_cycles:
                vendor = vendor.with_columns(pl.col("cycle") + 1)
        return vendor

    def _wanted_columns(self):
        """``usecols`` callable: the columns this load keeps."""
        keep = self.passthrough_columns
        extra = None if keep is None else set(keep)

        def wanted(column):
            if not column.strip() or column.startswith("Unnamed"):
                return False
            if extra is None:
                return True
            sanitized = self._sanitize_column_name(column)
            return (
                self._normalize_header_token(column) in self._ALL_ALIASES
                or sanitized == "cell_id"
                or column in extra
                or sanitized in extra
            )

        return wanted

    def _read_csv(self, **read_kwargs):
        """Read the data table, skipping the columns this load does not keep.

        ``read_kwargs`` go to ``pandas.read_csv`` (``chunksize`` gives a
        reader of row chunks).

        With a cell selected in a multi-cell export, only that cell's columns
        are read, under their own header names, and only down to the cell's
        last row with a value: the empty padding below a shorter cell is not
        read, so the columns get the dtypes a single-cell export gives them.
        """
        if self._block is not None:
            start, stop = self._block
            wanted = self._wanted_columns()
            columns = [i for i in range(start, stop) if wanted(self._header[i])]
            block_kwargs = dict(
                skiprows=self.number_of_header_lines + 1,
                header=None,
                usecols=columns,
                encoding="utf-8-sig",
            )
            rows = self._block_rows(block_kwargs)
            nrows = min(read_kwargs.pop("nrows", rows), rows)
            df = pd.read_csv(self.temp_file_path, nrows=nrows, **block_kwargs, **read_kwargs)
            df.columns = [self._header[i] for i in columns]
            return df
        return pd.read_csv(
            self.temp_file_path,
            skiprows=self.number_of_header_lines,
            encoding="utf-8-sig",
            usecols=self._wanted_columns(),
            **read_kwargs,
        )

    def _block_rows(self, block_kwargs):
        """The number of data rows of the selected cell, down to its last row with a value."""
        filled = pd.read_csv(self.temp_file_path, dtype=str, **block_kwargs).notna().any(axis=1).to_numpy()
        found = np.flatnonzero(filled)
        return int(found[-1]) + 1 if len(found) else 0

    def _take_cell_id(self, df):
        """The export's cell id: the first value of its cell id column.

        With ``passthrough_columns`` set, the cell id column itself is dropped
        from ``df`` unless it is listed.
        """
        extra = None if self.passthrough_columns is None else set(self.passthrough_columns)
        cell_id = None
        for column in df.columns:
            if self._sanitize_column_name(column) != "cell_id":
                continue
            first = df[column].first_valid_index()
            if first is not None:
                cell_id = df[column].loc[first]
            if extra is not None and not {column, "cell_id"} & extra:
                df.drop(columns=column, inplace=True)
            break
        return cell_id

    def _scan_whole_file(self, chunk_rows):
        """What harmonizing a chunk needs from the whole data table.

        Reads only the cycle and capacity/energy columns, ``chunk_rows`` rows at
        a time, converted as `parse` converts them.

        Returns:
            ``(shift_cycles, scales, missing)``: whether the cycle numbers
            start at 0 (and are shifted by one, see ``cycle_number_not_zero``),
            the largest magnitude of each capacity/energy column (canonical
            name → value, ``None`` when the column has no value), and how many
            rows have no cycle number.
        """
        wanted = self._wanted_columns()
        header = self._read_csv(nrows=0).columns
        pec_columns = self._find_pec_columns(header)
        scanned = ("cycle", "charge_capacity", "discharge_capacity", "charge_energy", "discharge_energy")
        columns = {semantic: pec_columns[semantic] for semantic in scanned if semantic in pec_columns}
        headers = set(columns.values())
        cycle_min = None
        missing = 0
        scales = {semantic: None for semantic in columns if semantic != "cycle"}
        with pd.read_csv(
            self.temp_file_path,
            skiprows=self.number_of_header_lines,
            encoding="utf-8-sig",
            usecols=lambda column: column in headers and wanted(column),
            chunksize=chunk_rows,
        ) as reader:
            for df in reader:
                for semantic, column in columns.items():
                    values = pd.to_numeric(df[column], errors="coerce")
                    if semantic == "cycle":
                        missing += int(values.isna().sum())
                        low = values.min()
                        if not pd.isna(low) and (cycle_min is None or low < cycle_min):
                            cycle_min = low
                        continue
                    factor = self._get_unit_factor(semantic, column)
                    if factor != 1.0:
                        values = values * factor
                    high = values.abs().max()
                    if not pd.isna(high) and (scales[semantic] is None or high > scales[semantic]):
                        scales[semantic] = high
        return cycle_min == 0, scales, missing

    def _valid_rows(self, df):
        """Positions of the rows whose must-have columns are all set."""
        must_have = [
            canonical
            for canonical, attr in self._COLUMN_KEY_TO_CELLPY_HEADER.items()
            if attr in self._MUST_HAVE_RAW_COLUMNS and canonical in df.columns
        ]
        return np.flatnonzero(df[must_have].notna().all(axis=1).to_numpy())

    def declarations(self):
        """The declarations for the file most recently parsed.

        Static where it can be, discovered where it must be. The canonical →
        native mapping is derived exactly as the configuration loaders' is — by
        composing ``_COLUMN_KEY_TO_CELLPY_HEADER`` (canonical → legacy attr)
        with cellpy-core's legacy → native map — so PEC gets the same treatment
        of provenance (``test`` is dropped, not mapped onto the framework's
        ``test_id``) and the same energy handling for free. The **passthrough**
        set is per file: whatever non-canonical columns the export carried are
        preserved under their sanitised names.
        """
        from cellpycore.units import CellpyUnits

        from cellpy.readers.instruments.config_declarations import derive_column_maps
        from cellpy.readers.instruments.declarations import LoaderDeclarations

        if not self._parsed:
            raise LoaderError(
                "pec_csv.declarations() was called before parse(); the "
                "passthrough columns are discovered while parsing."
            )

        # legacy attr -> canonical name, the shape derive_column_maps wants.
        # _CANONICAL maps each semantic to itself, so the canonical name is the
        # semantic key of _COLUMN_KEY_TO_CELLPY_HEADER.
        renaming = {
            attr: semantic
            for semantic, attr in self._COLUMN_KEY_TO_CELLPY_HEADER.items()
        }
        renaming.update(
            {
                "data_point_txt": "data_point",
                "sub_step_index_txt": "sub_step_index",
                "sub_step_time_txt": "sub_step_time",
            }
        )
        column_map, passthrough, _ = derive_column_maps(renaming)

        # Non-canonical columns the file carried: keep them, as loader() does.
        known = set(column_map) | set(passthrough)
        for column in self._parsed_columns:
            if column not in known:
                passthrough[column] = column

        # get_raw_units() carries convenience keys (capacity, time) that
        # CellpyUnits does not model; keep only the fields it accepts.
        raw_units = {
            key: value
            for key, value in self.get_raw_units().items()
            if hasattr(CellpyUnits(), key)
        }

        chunked = self._chunked
        return LoaderDeclarations(
            column_map=column_map,
            raw_units=CellpyUnits(**raw_units),
            passthrough=passthrough,
            # parse() already converts the vendor date_time to a datetime, so
            # harmonize() only has to derive epoch_time_utc from it.
            datetime_kind="datetime",
            reset_state=None if chunked is None else chunked.reset_state(column_map),
            keep_restarted_counters=False,
        )

    def _rename_to_canonical(self, df, pec_columns):
        renaming = {
            column: self._CANONICAL[semantic]
            for semantic, column in pec_columns.items()
            if semantic in self._CANONICAL
        }
        if renaming:
            df.rename(columns=renaming, inplace=True)

    def _sanitize_non_canonical_columns(self, df):
        canonical = set(self._CANONICAL.values())
        renaming = {}
        for column in df.columns:
            if column in canonical:
                continue
            sanitized = self._sanitize_column_name(column)
            if sanitized and sanitized != column:
                renaming[column] = sanitized
        if renaming:
            df.rename(columns=renaming, inplace=True)

    def _convert_units_canonical(self, df, pec_columns, formats=None):
        for column in ("date_time", "position_start_time"):
            if column in df.columns:
                df[column] = self._to_datetime(df[column], formats)

        for semantic, original_header in pec_columns.items():
            canonical = self._CANONICAL.get(semantic)
            if canonical is None or canonical not in df.columns:
                continue
            if semantic in {"test_time", "step_time"}:
                df[canonical] = self._convert_time_column(df[canonical], original_header)
                continue
            if semantic == "date_time":
                continue
            df[canonical] = pd.to_numeric(df[canonical], errors="coerce")
            factor = self._get_unit_factor(semantic, original_header)
            if factor != 1.0:
                df[canonical] = df[canonical] * factor

    @staticmethod
    def _to_datetime(series, formats=None):
        """``pd.to_datetime(series, errors="coerce")``.

        pandas guesses the format from the first value, so a chunk would get
        its own guess. With ``formats`` (column → format, filled in here) the
        guess from the first chunk with a value is used for every chunk; a
        value pandas makes no guess for is parsed per element (``"mixed"``),
        as a whole-table read would. The first value is picked as pandas
        picks it, so a leading ``"NaT"`` or empty string does not decide.
        """
        if formats is None:
            return pd.to_datetime(series, errors="coerce")
        if not (pd.api.types.is_string_dtype(series) or series.dtype == object):
            return pd.to_datetime(series, errors="coerce")
        if series.name not in formats:
            value = PecCsvReader._first_date_value(series)
            if value is None:
                return pd.to_datetime(series, errors="coerce")
            guess = guess_datetime_format(value) if type(value) is str else None
            formats[series.name] = guess or "mixed"
        return pd.to_datetime(series, errors="coerce", format=formats[series.name])

    @staticmethod
    def _first_date_value(series):
        for value in series:
            if isinstance(value, str) and (not value or value in _NAT_STRINGS):
                continue
            if not pd.isna(value):
                return value
        return None

    def _add_missing_canonical_columns(self, df, start=0):
        if "data_point" not in df.columns:
            df.insert(0, "data_point", range(start + 1, start + len(df) + 1))
        if "sub_step_index" not in df.columns:
            df["sub_step_index"] = 0
        if "sub_step_time" not in df.columns:
            df["sub_step_time"] = 0.0

    def _find_pec_columns(self, columns):
        matches = {}
        for column in columns:
            normalized = self._normalize_header_token(column)
            for semantic_name, aliases in self._HEADER_ALIASES.items():
                if normalized in aliases:
                    matches[semantic_name] = column
        return matches

    def _convert_time_column(self, series, original_header):
        unit = self._extract_unit_label(original_header)
        normalized = self._normalize_header_token(unit)
        if normalized in self._TIME_FACTORS:
            values = pd.to_numeric(series, errors="coerce")
            return values * self._TIME_FACTORS[normalized]
        if normalized == "hoursinhhmmssxxx":
            return self._clock_to_seconds(series)
        return pd.to_numeric(series, errors="coerce")

    @staticmethod
    def _clock_to_seconds(series):
        """Vectorised `timestamp_to_seconds` (unparseable values become NaN)."""
        import polars as pl

        if not (pd.api.types.is_string_dtype(series) or series.dtype == object):
            return pd.to_numeric(series, errors="coerce")
        parts = pl.from_pandas(series).cast(pl.String).str.split_exact(":", 2).struct
        h, m, s = (
            parts.field(f"field_{i}").cast(pl.Float64, strict=False) for i in range(3)
        )
        seconds = (h * 3600 + m * 60 + s).to_numpy()
        return pd.Series(seconds, index=series.index, name=series.name)

    def _get_unit_factor(self, semantic_name, header):
        unit = self._normalize_header_token(self._extract_unit_label(header))
        if not unit:
            return 1.0
        quantity_units = self._UNIT_FACTORS.get(semantic_name, {})
        return quantity_units.get(unit, 1.0)

    @staticmethod
    def _extract_unit_label(header):
        match = re.search(r"\((.*?)\)", header)
        if match is None:
            return ""
        return match.group(1).strip()

    def _parse_metadata(self):
        with open(
            self.temp_file_path, "r", encoding="utf-8-sig", errors="replace"
        ) as handle:
            header_lines = [next(handle) for _ in range(self.number_of_header_lines)]

        metadata = {}
        inside_comment_block = False
        for line in header_lines:
            stripped = line.strip()
            if stripped.startswith("#"):
                inside_comment_block = not inside_comment_block
                continue

            if inside_comment_block or "," not in line:
                continue

            key, value = line.split(",", 1)
            key = self._sanitize_column_name(key.strip(": "))
            value = value.strip().strip(",")
            metadata[key] = value or None

        self.pec_settings = metadata

        parsed_metadata = {
            "test_id": metadata.get("test"),
            "test_regime_name": metadata.get("testregime_name"),
            "start_time": self._parse_datetime_or_none(metadata.get("start_time")),
            "end_time": self._parse_datetime_or_none(metadata.get("end_time")),
            "lot_id": metadata.get("lotid"),
        }
        return parsed_metadata

    @staticmethod
    def _parse_datetime_or_none(value):
        if not value:
            return None
        try:
            return parse(value)
        except (TypeError, ValueError):
            logger.debug("could not parse datetime metadata: %s", value)
            return None

    def _find_header_length(self):
        with open(
            self.temp_file_path, "r", encoding="utf-8-sig", errors="replace", newline=""
        ) as handle:
            for line_number, line in enumerate(handle, 1):
                cells = next(csv.reader([line], delimiter=self.pec_file_delimiter))
                matched = self._header_matches(cells)
                if len(matched) >= self._MIN_HEADER_MATCHES and (
                    self._REQUIRED_HEADER_FIELDS <= matched
                ):
                    self._header = cells
                    return line_number - 1

        raise IOError(
            f"Could not detect PEC header row in {self.temp_file_path}. "
            "Expected a CSV table header containing the core PEC columns."
        )

    @staticmethod
    def timestamp_to_seconds(timestamp):
        """Convert `hh:mm:ss.xxx` values to seconds.

        PEC can export elapsed time in clock-format, and the hour field can exceed 24
        (or even 99, which breaks strptime's %H directive).
        """

        if pd.isna(timestamp):
            return pd.NA

        h, m, s = str(timestamp).split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)


class PecCsvLoader:
    """Loader for PEC csv exports (Stage 6, P3, #1368).

    One `LoaderResult` per cell: one for a single-cell export, one per cell
    for a multi-cell export (#827), or only the cell picked with ``cell=``.
    With ``chunked`` (a reader from `chunked_reader`) the result holds the
    first chunk of rows only, and the reader gives the others (see
    `ChunkedRead`); multi-cell exports cannot be chunked.
    """

    name = "pec_csv"
    instrument = "pec"
    supported_suffixes = (".csv",)
    #: Framework-facing extras (not part of the contract).
    raw_units = PecCsvReader.get_raw_units()
    raw_limits = PecCsvReader.get_raw_limits()

    def __init__(self, *, keep_passthrough: bool = False) -> None:
        """
        Args:
            keep_passthrough: keep columns ``harmonize`` passes through
                without a native name (``date_time``, ``test``, vendor
                extras). ``False`` gives native columns only; ``from_raw``
                passes ``True``.
        """
        self.keep_passthrough = keep_passthrough
        #: the last ``passthrough_columns`` given to `load`; a later load
        #: without it keeps it, so ``append_raw`` (which reuses the loader)
        #: reads every file of a cell alike, as the legacy loader did
        self.passthrough_columns = None
        #: the last ``cell`` given to `load`; kept like ``passthrough_columns``
        #: so ``update`` and ``append_raw`` read the same cell of a
        #: multi-cell export (a single-cell export ignores it)
        self.cell = None
        self._reader = None
        self._chunked = None
        self._legacy = []

    @classmethod
    def chunked_reader(cls, chunk_rows):
        """A chunk reader for ``config.reader.chunk_engine`` (`SupportsChunkedRead`).

        ``"stream"`` (default) gives a `StreamRead`, ``"polars"`` a
        `SpooledRead` and ``"pandas"`` a `ChunkedRead`; all give the same chunks.
        """
        from cellpy import config

        engine = getattr(config.reader, "chunk_engine", "stream")
        if engine == "pandas":
            return ChunkedRead(chunk_rows)
        if engine == "stream":
            from cellpy.readers.instruments.pec_csv_stream import StreamRead

            return StreamRead(chunk_rows)
        if engine != "polars":
            raise ValueError(f"config.reader.chunk_engine must be 'polars', 'stream' or 'pandas', got {engine!r}")
        from cellpy.readers.instruments.pec_csv_spool import SpooledRead

        return SpooledRead(chunk_rows)

    def can_load(self, source) -> bool:
        """Suffix check only. Never opens the file."""
        return pathlib.Path(source).suffix.lower() in self.supported_suffixes

    def parse(self, source, **kwargs):
        """Vendor stage (see `PecCsvReader.parse`); ``declarations`` describes its frame."""
        if "passthrough_columns" in kwargs:
            self.passthrough_columns = PecCsvReader._check_passthrough_columns(kwargs["passthrough_columns"])
        self._reader = PecCsvReader(self.passthrough_columns)
        return self._reader.parse(source, chunked=kwargs.get("chunked"), cell=kwargs.get("cell"))

    def declarations(self):
        """Declarations for the frame `parse` made (see `PecCsvReader.declarations`)."""
        if self._reader is None:
            raise LoaderError("pec_csv.declarations() was called before parse().")
        return self._reader.declarations()

    def load(self, source, *, instrument_config=None, bad_steps=None, **kwargs):
        """One `LoaderResult` per cell in ``source`` (see the class).

        Args:
            source: the PEC csv export (a local file).
            instrument_config: not used.
            bad_steps: not supported by this instrument (a warning is given).
            passthrough_columns: see `PecCsvReader.parse`; kept for later
                loads with this instance that do not give it.
            chunked: a reader from `chunked_reader`; the result then holds
                the first chunk of rows only.
            cell: load only this cell of a multi-cell export: its name (see
                `list_pec_csv_cells`) or its position from 0. ``None``
                (default) loads every cell. Kept for later loads with this
                instance that do not give it.
        """
        if bad_steps is not None:
            warnings.warn("bad_steps is not implemented yet for this instrument", stacklevel=2)
        self._chunked = kwargs.get("chunked")
        # a wrong argument is the caller's error, not a vendor failure
        if "passthrough_columns" in kwargs:
            self.passthrough_columns = PecCsvReader._check_passthrough_columns(kwargs.pop("passthrough_columns"))
        explicit = "cell" in kwargs
        if explicit:
            self.cell = kwargs.pop("cell")
        cell = self.cell
        try:
            probe = PecCsvReader(self.passthrough_columns)
            probe.open(source)
            names = probe.cell_names() if probe.cell_blocks is not None else None
        except Exception as exc:  # noqa: BLE001 - the contract wraps vendor failures
            raise LoaderError(f"{self.name}: could not read {source}: {exc}") from exc
        if names is None:  # single-cell export: only an explicit cell is checked
            cells = [cell if explicit else None]
        elif cell is None:
            cells = list(range(len(names)))
        else:
            cells = [probe.select_cell(cell)]

        self._legacy = []
        results = []
        for position in cells:
            results.append(self._load_one(source, position, names, kwargs))
        return tuple(results)

    def _load_one(self, source, cell, names, kwargs):
        """The `LoaderResult` of one cell (``names``: the cells of a multi-cell export, else ``None``)."""
        from cellpycore.metadata.models import TestMeta

        from cellpy.readers.instruments.porting import harmonized_result

        chunked = self._chunked
        try:
            vendor = self.parse(source, cell=cell, **kwargs)
        except LoaderError:
            raise
        except Exception as exc:  # noqa: BLE001 - the contract wraps vendor failures
            raise LoaderError(f"{self.name}: could not read {source}: {exc}") from exc
        reader = self._reader
        metadata = reader._parse_metadata()
        start = metadata.get("start_time")
        cell_id = reader._cell_id if chunked is None else chunked.cell_id
        pec_metadata = {
            "test_id": metadata.get("test_id"),
            "test_regime_name": metadata.get("test_regime_name"),
            "start_time": start,
            "end_time": metadata.get("end_time"),
            "lot_id": metadata.get("lot_id"),
            "cell_id": cell_id,
        }
        cell_name = None
        if names is not None:
            # which cell of the file this is; the name also tells cellreader
            # not to join the cells of one file as one test
            cell_name = names[cell]
            pec_metadata["cell"] = cell
            pec_metadata["cells_in_file"] = list(names)
        self._legacy.append(
            {
                "test_ID": metadata.get("test_id"),
                "test_name": metadata.get("test_regime_name"),
                "custom_info": {"pec_metadata": pec_metadata},
            }
        )
        return harmonized_result(
            self.name,
            source,
            vendor,
            self.declarations(),
            # a datetime, as the legacy loader gave it (from_raw stores that)
            test_meta=TestMeta(start_datetime=start, cell_name=cell_name),
            keep_passthrough=self.keep_passthrough,
        )

    def finish_legacy_data(self, data, index: int) -> None:
        """Put what the contract does not carry on the ``Data`` of result ``index``.

        Called by `ContractLoaderBinding` after the last `load`; goes with the
        binding (P4b). The tester's test id and the ``pec_metadata`` custom
        info are kept as the legacy loader kept them, and a chunked read gets
        the file record it completes in `ChunkedRead.finish`.
        """
        extras = self._legacy[index]
        data.test_ID = extras["test_ID"]
        data.meta_test_dependent.test_ID = extras["test_ID"]
        data.test_name = extras["test_name"]
        data.custom_info = extras["custom_info"]
        if self._chunked is not None:
            self._chunked.fid = data.raw_data_files[0]
            self._chunked.pec_metadata = data.custom_info["pec_metadata"]


LOADER = PecCsvLoader
