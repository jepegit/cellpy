"""Advisory inspection reads local headers, never builds cells."""

import io
from pathlib import Path

import pytest

from cellpy.readers.csv_inspection import inspect_csv

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
PEC = "Test,Step,Cycle,Real Time,Voltage (V),Current (A),Total Time (Seconds),Step Time (Seconds)"
ROW = '1,1,2,"Jan 1, 2026",3,4,5,6'


@pytest.mark.essential
@pytest.mark.parametrize(
    "name, instrument, models, line, delimiter",
    [
        ("pec.csv", "pec_csv", (), 33, ","),
        ("pec_multiple_tests/Test25195.csv", "pec_csv", (), 46, ","),
        ("maccor_001.txt", "maccor_txt", ("ONE", "S4000-UBHAM"), 4, "\t"),
        ("maccor_002.txt", "maccor_txt", ("TWO", "S4000-KIT"), 14, "\t"),
        ("neware_uio.csv", "neware_txt", ("ONE", "UIO"), 1, ","),
        ("batmo_bdf.csv", "batmo_bdf", ("BDF",), 1, ","),
    ],
)
def test_shipped_formats(name, instrument, models, line, delimiter):
    result = inspect_csv(DATA / name)
    assert result.status == "match"
    assert (result.instrument, result.models) == (instrument, models)
    assert (result.header_line, result.delimiter) == (line, delimiter)


@pytest.mark.essential
def test_select_cell_before_reading():
    result = inspect_csv(DATA / "pec_multi_cell.csv")
    assert (result.status, result.cell_count, result.header_line) == ("choose_cell", 5, 49)


@pytest.mark.essential
def test_pec_capacity_alias_requires_readable_scale(tmp_path):
    source = DATA / "pec_multiple_tests/Test25205.csv"
    text = source.read_text(encoding="utf-8-sig")
    assert inspect_text(tmp_path, text).status == "match"
    # The reader recognizes both column names but only scales the first to Ah.
    result = inspect_text(tmp_path, text.replace("Charge Capacity (mAh)", "Charge Capacity [mAh]"))
    assert (result.status, result.instrument, result.header_line) == ("incomplete", "pec_csv", 46)
    assert "charge_capacity" in result.reason


@pytest.mark.parametrize(
    "original,alternate,status",
    [
        ("Voltage (V)", "Voltage [mV]", "incomplete"),
        ("Current (A)", "Current mA", "incomplete"),
        ("Total Time (Seconds)", "Total Time [Minutes]", "incomplete"),
        ("Step Time (Seconds)", "Step Time [Hours in hh:mm:ss.xxx]", "incomplete"),
        ("Step Time (Seconds)", "Step Time (Minutes)", "match"),
        ("Total Time (Seconds)", "Total Time [Seconds]", "match"),
        ("Current (A)", "Current A", "match"),
    ],
)
def test_pec_unit_syntax(tmp_path, original, alternate, status):
    assert inspect_text(tmp_path, PEC.replace(original, alternate) + "\n" + ROW).status == status


def test_do_not_join_headers_from_a_hierarchical_export():
    assert inspect_csv(DATA / "nw_regular_export_ife_example.csv").status == "unknown"


def inspect_text(tmp_path, text):
    source = tmp_path / "private-name.txt"
    source.write_text(text, encoding="utf-8")
    result = inspect_csv(source)
    assert source.read_text(encoding="utf-8") == text
    assert "private" not in repr(result)
    return result


@pytest.mark.parametrize(
    "text,status",
    [
        ("", "unknown"),
        ("\ufeffprivate metadata\n\n" + PEC + "\n" + ROW, "match"),
        (PEC + "\n", "header_only"),
        (PEC + "\n1,2,3", "incomplete"),
        (PEC + "\n" + ",,,,,,,", "incomplete"),
        (PEC + '\n1,2,3,"unfinished', "incomplete"),
        (PEC.replace(",", ";") + "\n" + ROW.replace(",", ";"), "incomplete"),
        (PEC + ",Total Time (Minutes)\n" + ROW + ",1", "ambiguous"),
        (PEC + ",Charge Capacity (Ah),Charge Capacity (mAh)\n" + ROW + ",1,2", "ambiguous"),
        (PEC + "," + PEC + ",Step Time (Minutes)\n" + ROW + "," + ROW + ",1", "ambiguous"),
        (PEC + ",Test,Cell\n" + ROW + ",1,2", "ambiguous"),
        (PEC + "\n" + ROW + "\n" + PEC + "\n" + ROW, "ambiguous"),
        ("\n" * 99 + PEC + "\n" + ROW, "incomplete"),
        ("\n" * 100 + PEC + "\n" + ROW, "unknown"),
        (PEC + "\n" + ROW + "0" * 65536, "incomplete"),
    ],
)
def test_boundaries(tmp_path, text, status):
    assert inspect_text(tmp_path, text).status == status


def test_large_cr_only_export(tmp_path):
    source = tmp_path / "cycling.csv"
    source.write_bytes((PEC + "\r" + (ROW + "\r") * 3000).encode())
    assert source.stat().st_size > 65536
    assert inspect_csv(source).status == "match"


def test_pec_header_must_be_one_physical_line(tmp_path):
    header = PEC.replace("Real Time", '"Real\nTime"')
    # A logical CSV record can span two lines. The PEC header finder
    # checks each physical line separately and cannot use this header.
    assert inspect_text(tmp_path, header + "\n" + ROW).status == "unknown"
    assert inspect_text(tmp_path, PEC + "\n" + ROW.replace("Jan 1", "Jan\n1")).status == "match"


def test_models_with_same_columns_are_not_aliases(tmp_path):
    header = (
        "Cycle Index;Step Index;Step Type;DataPoint;Time;Total Time;Date;Current(mA);"
        "Voltage(V);Chg. Cap.(mAh);DChg. Cap.(mAh)"
    )
    result = inspect_text(tmp_path, header + "\n1;1;Rest;1;1;1;1;0;3;0;0")
    assert result.status == "ambiguous"
    assert result.models == ("UIO_AGA", "TIOTECH")
    assert result.delimiter == ";"


@pytest.mark.essential
def test_duplicate_optional_maccor_energy_column(tmp_path):
    with (DATA / "maccor_001.txt").open(encoding="utf-8") as source:
        lines = [next(source).rstrip("\n") for _ in range(5)]
    # Repeated vendor " Units" columns are fine, but only one Watt-hr
    # column can supply the configured charge energy.
    lines[3] += "\tWatt-hr"
    lines[4] += "\t99"
    result = inspect_text(tmp_path, "\n".join(lines))
    assert (result.status, result.instrument) == ("ambiguous", "maccor_txt")
    assert not result.models


def test_physical_limit_even_without_newlines(monkeypatch):
    class Probe(io.BytesIO):
        def read(self, n=-1):
            assert 0 < n <= 65537 and self.tell() == 0
            return super().read(n)

    sample = Probe(b"x" * 100000)
    monkeypatch.setattr(Path, "open", lambda *a, **kw: sample)
    assert inspect_csv(DATA / "pec.csv").status == "unknown"


def test_missing_path_raises(tmp_path):
    with pytest.raises(OSError):
        inspect_csv(tmp_path / "missing.csv")


@pytest.mark.parametrize(
    "name,model,header",
    [
        ("maccor_one.txt", "ONE", 4),
        ("maccor_two.txt", "TWO", 14),
        ("maccor_three.txt", "THREE", 5),
    ],
)
def test_example_files(name, model, header):
    # ONE keeps vendor extras, TWO strips surplus tabs, THREE has an empty
    # last column whose corresponding header is still present.
    result = inspect_csv(DATA.parents[1] / "examples/data" / name)
    assert result.status == "match"
    assert result.header_line == header
    assert result.models[0] == model


def test_incomplete_neware_does_not_suggest_a_model(tmp_path):
    header = "Cycle Index,Step Index,Step Type,DataPoint,Current(A),Voltage(V),Time(s),Total Time(s)"
    result = inspect_text(tmp_path, header + "\n1,1,Rest,1,0,3,0,0")
    assert result.status == "incomplete"
    assert result.instrument == "neware_txt"
    assert not result.models
    assert "Cumulative Time" in result.reason


def test_does_not_accept_unsupported_units_or_run_a_loader(tmp_path, monkeypatch):
    from cellpy.readers.instruments.pec_csv import PecCsvReader

    monkeypatch.setattr(PecCsvReader, "open", lambda *args: pytest.fail("called reader.open()"))
    assert inspect_text(tmp_path, PEC + "\n" + ROW).status == "match"
    assert inspect_text(tmp_path, PEC.replace("Voltage (V)", "Voltage (kV)") + "\n" + ROW).status == "unknown"


def test_neware_with_unexpected_preamble(tmp_path):
    lines = (DATA / "neware_uio.csv").read_text(encoding="utf-8-sig").splitlines()[:4]
    result = inspect_text(tmp_path, "Neware export\n" + "\n".join(lines))
    assert (result.status, result.instrument, result.header_line) == ("incomplete", "neware_txt", 2)
    assert not result.models
