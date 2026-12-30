"""Advisory inspection of local cycling exports. Never selects or runs a loader."""

from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass, replace
from itertools import islice
from pathlib import Path
from typing import Literal

from cellpy.readers.instruments import batmo_bdf, maccor_txt, neware_txt
from cellpy.readers.instruments.config_declarations import substitute_unit_templates
from cellpy.readers.instruments.configurations import register_configuration_from_module
from cellpy.readers.instruments.pec_csv import PecCsvReader

_MAX_BYTES = 65536
_MAX_LINES = 100


@dataclass(frozen=True)
class CsvInspection:
    """Evidence from a prefix. Only a match identifies a single candidate configuration.

    Model names on a match are aliases for the same configuration. Header lines
    count physical lines from one, including blank lines before preprocessing.
    """

    status: Literal["match", "choose_cell", "ambiguous", "incomplete", "header_only", "unknown"]
    reason: str
    instrument: str | None = None
    models: tuple[str, ...] = ()
    header_line: int | None = None
    delimiter: str | None = None
    cell_count: int | None = None


def _profiles():
    # Group aliases by configuration, not by field names. Two different
    # configurations can legitimately accept the very same header.
    for loader in (neware_txt, maccor_txt, batmo_bdf):
        for module in dict.fromkeys(loader.SUPPORTED_MODELS.values()):
            if module == "maccor_txt_zero":  # legacy template without processing defaults
                continue
            aliases = tuple(k for k, v in loader.SUPPORTED_MODELS.items() if v == module)
            config = register_configuration_from_module(name=aliases[0], module=module)
            labels = substitute_unit_templates(config.normal_headers_renaming_dict, config)
            anchor = {labels[k + "_txt"] for k in ("cycle_index", "step_index", "current", "voltage")}
            fields = anchor | {labels["test_time_txt"], labels["charge_capacity_txt"], config.states["column_name"]}
            if loader is not batmo_bdf:
                fields.update(labels[k + "_txt"] for k in ("step_time", "datetime", "data_point"))
            if loader is not maccor_txt:
                fields.add(labels["discharge_capacity_txt"])
            mapped = fields.union(labels.values())
            yield loader.LOADER.name, aliases, anchor, fields, mapped, config


def _pec_missing_conversion(reader, field, column):
    # Alias matching ignores punctuation. The converter only sees units in
    # parentheses, so e.g. [mAh] would silently fall back to unscaled Ah.
    token = reader._normalize_header_token(column)
    unit = reader._normalize_header_token(reader._extract_unit_label(column))
    factors = reader._UNIT_FACTORS.get(field, {})
    if field in {"test_time", "step_time"}:
        # Clock strings require parsing even though they have no numeric factor.
        factors = {**reader._TIME_FACTORS, "hoursinhhmmssxxx": None}
    return any(factor != 1 and token.endswith(suffix) and unit != suffix for suffix, factor in factors.items())


def _pec(row, sep):
    # Ignore ordinary measurement rows without constructing a PEC reader.
    if not any(PecCsvReader._normalize_header_token(field) == "test" for field in row):
        return None
    reader = PecCsvReader()
    hits = reader._header_matches(row)
    if not reader._REQUIRED_HEADER_FIELDS <= hits or len(hits) < reader._MIN_HEADER_MATCHES:
        return None
    if sep != reader.pec_file_delimiter:
        return CsvInspection("incomplete", "PEC expects a comma-separated table.", "pec_csv")
    reader._header = row
    blocks = reader._find_cell_blocks()
    # Two aliases inside one cell map to the same destination column. The
    # same aliases in different complete cell blocks are expected.
    for start, stop in blocks or [(0, len(row))]:
        labels = Counter(reader._normalize_header_token(c) for c in row[start:stop])
        for field, keys in reader._HEADER_ALIASES.items():
            if sum(labels[key] for key in keys) > 1:
                return CsvInspection("ambiguous", f"Several PEC columns supply {field} in one cell.", "pec_csv")
        for field, column in reader._find_pec_columns(row[start:stop]).items():
            if _pec_missing_conversion(reader, field, column):
                return CsvInspection("incomplete", f"PEC expects the {field} unit in parentheses.", "pec_csv")
    if blocks:
        return CsvInspection(
            "choose_cell", "Select a cell before loading this PEC table.", "pec_csv", cell_count=len(blocks)
        )
    return CsvInspection("match", "One PEC header block.", "pec_csv", cell_count=1)


def _candidates(row, sep, prior, profiles):
    if len(row) < 4:
        return
    pec = _pec(row, sep)
    if pec:
        yield pec, False
    counts = Counter(row)
    for name, aliases, anchor, fields, mapped, config in profiles:
        if not anchor <= counts.keys():
            continue
        missing = sorted(fields - counts.keys())
        if missing:
            yield CsvInspection("incomplete", "Missing expected columns: " + ", ".join(missing), name), False
            continue
        if any(counts[field] > 1 for field in mapped):
            yield CsvInspection("ambiguous", "Several columns could supply the same measurement.", name), False
            continue
        # The Neware delimiter finder can select the preamble as the header.
        if name == neware_txt.LOADER.name and any(line.strip() for line in prior):
            yield CsvInspection("incomplete", "Confirm the Neware preamble before loading.", name), False
            continue
        fmt = config.formatters
        if fmt.get("sep") is not None:
            skip = len(prior)
            if config.pre_processors.get("remove_empty_lines"):
                skip = sum(bool(line.strip()) for line in prior)
            if sep != fmt["sep"] or skip != fmt.get("skiprows", 0):
                yield CsvInspection(
                    "incomplete", "The separator or preamble differs from the configured reader.", name
                ), False
                continue
        yield CsvInspection("match", "The configured cycling columns match.", name, aliases), config.pre_processors.get(
            "remove_empty_lines", False
        )


def _sample(path):
    source = Path(path)
    if not source.is_file():
        raise OSError(f"Expected a regular file: {source}")
    with source.open("rb", buffering=0) as stream:
        prefix = stream.read(_MAX_BYTES + 1)
    cut = len(prefix) > _MAX_BYTES
    if cut:
        prefix = prefix[:_MAX_BYTES]
        end = max(prefix.rfind(b"\n"), prefix.rfind(b"\r"))
        prefix = prefix[: end + 1]
    text = io.StringIO(prefix.decode("utf-8-sig", errors="replace"), newline="")
    lines = list(islice(text, _MAX_LINES + 1))
    return lines[:_MAX_LINES], cut or len(lines) > _MAX_LINES


def _check_first(result, lines, cut, width, strip):
    if result.status not in ("match", "choose_cell"):
        return result
    try:
        records = csv.reader(lines, delimiter=result.delimiter, strict=True)
        first = next((row for row in records if row and not (strip and len(row) == 1 and not row[0].strip())), None)
    except csv.Error:
        first = []
    if first is None and not cut:
        return replace(result, status="header_only", reason="No data record follows the header.")
    # remove_empty_lines strips trailing tabs in two Maccor layouts. Discount
    # surplus empty fields only, preserving a genuine empty last column.
    if strip and first and len(first) > width and not any(first[width:]):
        first = first[:width]
    if first is None or len(first) != width or not any(field.strip() for field in first):
        return replace(result, status="incomplete", reason="Cannot confirm a complete first record.")
    return result


def inspect_csv(path: str | Path) -> CsvInspection:
    """Compare a local export with built-in PEC, Neware, Maccor and BatMo layouts.

    Inspect at most 100 physical lines from the first 64 KiB plus one lookahead
    byte. The first nonblank record after a candidate header must have its width.
    This does not check values or later rows. No path, preamble or sample data
    is returned. File access errors propagate to the caller.
    """
    lines, cut = _sample(path)
    profiles = tuple(_profiles())
    found = []
    # PEC looks for a header on one physical line. Only data records
    # may span lines, so a quoted preamble cannot consume the header.
    for start, line in enumerate(lines):
        for sep in (",", "\t", ";", "|"):
            if sep not in line:
                continue
            try:
                row = next(csv.reader([line], delimiter=sep, strict=True))
            except csv.Error:
                continue
            for candidate, strip in _candidates(row, sep, lines[:start], profiles):
                result = replace(candidate, delimiter=sep, header_line=start + 1)
                found.append(_check_first(result, lines[start + 1 :], cut, len(row), strip))

    matches = [r for r in found if r.status != "incomplete" or r.models or r.cell_count]
    choices = matches or found
    if not choices:
        return CsvInspection("unknown", "No supported cycling header in the inspected prefix.")
    first = choices[0]
    if len(choices) > 1:
        models = tuple(name for result in choices for name in result.models)
        if any(
            (r.header_line, r.instrument, r.delimiter) != (first.header_line, first.instrument, first.delimiter)
            for r in choices
        ):
            return CsvInspection("ambiguous", "Multiple possible cycling headers.")
        if len(set(choices)) > 1:
            return replace(first, status="ambiguous", models=models, reason="Several configurations fit this header.")
    return first
