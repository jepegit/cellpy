"""Shared steps for loaders ported to the loader contract (Stage 6, P2).

A ported loader reads its vendor frame and knows its declarations; turning
that into a `LoaderResult` is the same for all of them, so it lives here.
"""

from __future__ import annotations

from typing import Any

from cellpy.exceptions import EmptyRawFile, LoaderError
from cellpy.readers.instruments.contract import LoaderResult


def native_only(raw):
    """``raw`` (polars) with only the columns the native raw schema knows."""
    from cellpy.parameters.cell_schema import default_schema

    known = set(default_schema().raw.ordered_names())
    return raw.select([column for column in raw.columns if column in known])


def harmonized_result(
    name: str,
    source: Any,
    vendor,
    declarations,
    *,
    test_meta,
    cell_meta=None,
    keep_passthrough: bool = False,
) -> LoaderResult:
    """Harmonize a vendor frame into one `LoaderResult`.

    Args:
        name: the loader's name (for error messages).
        source: the file (for error messages).
        vendor: the vendor frame (polars), vendor column names.
        declarations: the loader's `LoaderDeclarations`.
        test_meta: the draft `TestMeta`.
        cell_meta: file-known `CellMeta`, if any.
        keep_passthrough: keep columns without a native name (``from_raw``
            passes ``True`` so the legacy frame keeps them).

    Raises:
        EmptyRawFile: the frame has no rows.
        LoaderError: ``harmonize`` fails.
    """
    from cellpy.readers.instruments.harmonize import harmonize

    if vendor.height == 0:
        raise EmptyRawFile(f"{name}: no data rows in {source}")
    try:
        raw = harmonize(vendor, declarations, strict=False)
    except LoaderError:
        raise
    except Exception as exc:  # noqa: BLE001 - the contract wraps vendor failures
        raise LoaderError(f"{name}: could not harmonize {source}: {exc}") from exc
    if not keep_passthrough:
        raw = native_only(raw)
    return LoaderResult(
        raw=raw,
        raw_units=declarations.raw_units,
        test_meta=test_meta,
        cell_meta=cell_meta,
    )
