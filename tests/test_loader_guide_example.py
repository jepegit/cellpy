"""The short loader from docs/guides/writing_a_loader_plugin.md (Stage 6 P5, #1370).

Kept in sync with the guide by hand: if this test changes, change the guide.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest
from cellpycore.metadata.models import TestMeta
from cellpycore.units import CellpyUnits

from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.declarations import LoaderDeclarations
from cellpy.readers.instruments.porting import harmonized_result

# --- the guide's loader, verbatim ---------------------------------------------
DECLARATIONS = LoaderDeclarations(
    column_map={
        "Rec": "datapoint_num",
        "Time_s": "test_time",
        "Cycle": "cycle_num",
        "Voltage_V": "potential",
        "Current_A": "current",
    },
    passthrough={"Timestamp": "date_time"},  # parsed into epoch_time_utc
    datetime_kind="string",
    raw_units=CellpyUnits(current="A", voltage="V", time="sec"),
)


class AwesomeCyclerLoader:
    name = "awesomecycler"
    instrument = "awesomecycler"
    supported_suffixes = (".awe",)

    def can_load(self, source: Path) -> bool:
        return Path(source).suffix.lower() in self.supported_suffixes

    def load(self, source: Path, *, instrument_config=None, **kwargs):
        try:
            vendor = pl.read_csv(source, separator=";")
        except Exception as exc:
            raise LoaderError(f"could not parse {source}: {exc}") from exc
        meta = TestMeta(start_datetime=vendor["Timestamp"][0])
        result = harmonized_result(self.name, source, vendor, DECLARATIONS, test_meta=meta)
        return (result,)
# -------------------------------------------------------------------------------

SAMPLE = """Rec;Time_s;Timestamp;Voltage_V;Current_A;Cycle
1;0.0;2024-01-01 10:00:00;3.400;0.500;1
2;5.0;2024-01-01 10:00:05;3.412;0.500;1
3;10.0;2024-01-01 10:00:10;3.424;0.500;1
4;15.0;2024-01-01 10:00:15;3.436;-0.500;2
"""


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "sample.awe"
    path.write_text(SAMPLE)
    return path


@pytest.mark.essential
def test_the_guide_loader_passes_the_conformance_kit(sample):
    from cellpy.readers.instruments.testing import check_loader

    check_loader(AwesomeCyclerLoader, sample)


@pytest.mark.essential
def test_the_guide_loader_gives_native_columns(sample):
    (result,) = AwesomeCyclerLoader().load(sample)
    assert result.raw.height == 4
    for column in ("datapoint_num", "test_time", "cycle_num", "potential", "current", "epoch_time_utc"):
        assert column in result.raw.columns
    assert "Timestamp" not in result.raw.columns
