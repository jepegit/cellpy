import tempfile
import shutil
import logging

import pytest

from cellpy import log

log.setup_logging(default_level=logging.DEBUG, testing=True)


@pytest.fixture
def mpr_cell(cellpy_data_instance, parameters):
    return cellpy_data_instance.load(parameters.mpr_cellpy_file_path)


def test_load_mpr(cellpy_data_instance, parameters):
    instrument = "biologics_mpr"
    cellpy_data_instance.set_instrument(instrument=instrument)
    cellpy_data_instance.from_raw(parameters.mpr_file_path)
    cellpy_data_instance.make_step_table()
    cellpy_data_instance.make_summary()
    temp_dir = tempfile.mkdtemp()
    cellpy_data_instance.to_csv(datadir=temp_dir)
    shutil.rmtree(temp_dir)


def test_get_mpr(parameters):
    import cellpy

    instrument = "biologics_mpr"
    cellpy.get(parameters.mpr_file_path, instrument=instrument)


def test_mpr_start_time_from_log(parameters):
    # The acquisition start is read from the VMP LOG module; the settings
    # date alone would put the first point at midnight.
    import cellpy

    c = cellpy.get(parameters.mpr_file_path, instrument="biologics_mpr")
    first = c.data.raw["date_time"].iloc[0]
    assert str(first) == "2017-03-15 10:22:54"


# galvani tests/testdata/Rapp_Error.mpr (CC-BY-4.0, Danzi Federico).
# Data-module version 3: same record layout as version 2, plus one 0x01
# byte before the array (offset 406, not 405).
MPR_V3 = "testdata/data/biologic_mpr_v3.mpr"


def _walk_modules(data):
    pos = data.find(b"MODULE")
    while 0 <= pos < len(data) and data[pos : pos + 6] == b"MODULE":
        name = data[pos + 6 : pos + 16].decode("latin1").strip("\x00 ")
        length = int.from_bytes(data[pos + 41 : pos + 45], "little")
        version = int.from_bytes(data[pos + 45 : pos + 49], "little")
        yield pos, name, version, length
        pos = pos + 6 + 51 + length


def _data_module_version(path):
    data = open(path, "rb").read()
    for _pos, name, version, _length in _walk_modules(data):
        if name == "VMP data":
            return version
    raise AssertionError(f"no VMP data module in {path}")


@pytest.mark.essential
def test_mpr_data_version_3_loads():
    # #270. Offset 405 (the version-2 start) is not a whole number of
    # records for this file, so a "treat 3 as 2" read cannot return these
    # values.
    import cellpy

    assert _data_module_version(MPR_V3) == 3
    c = cellpy.get(MPR_V3, instrument="biologics_mpr", mass=1.0)
    raw = c.data.raw
    assert len(raw) == 1204
    assert raw[c.schema.raw.test_time].iloc[0] == pytest.approx(0.0)
    assert raw[c.schema.raw.potential].iloc[0] == pytest.approx(2.0254548, rel=1e-6)
    assert raw[c.schema.raw.current].iloc[0] == pytest.approx(0.8212073, rel=1e-6)
    assert raw[c.schema.raw.test_time].iloc[-1] == pytest.approx(12146.19, rel=1e-6)
    assert raw[c.schema.raw.potential].iloc[-1] == pytest.approx(0.935838, rel=1e-5)
    assert str(raw["date_time"].iloc[0]) == "2010-12-02 04:26:45"
    c.make_step_table()
    c.make_summary()
    assert len(c.data.steps) >= 1
    assert len(c.data.summary) >= 1


@pytest.mark.essential
def test_mpr_data_version_other_than_0_2_3_raises(tmp_path):
    data = bytearray(open(MPR_V3, "rb").read())
    patched = False
    for pos, name, _version, _length in _walk_modules(data):
        if name == "VMP data":
            data[pos + 45 : pos + 49] = (1).to_bytes(4, "little")
            patched = True
            break
    assert patched
    bad = tmp_path / "version1.mpr"
    bad.write_bytes(data)

    import cellpy
    from cellpy.exceptions import LoaderError

    # A ported loader (#1368) wraps vendor failures in LoaderError.
    with pytest.raises(LoaderError, match="Unrecognised version for data module: 1"):
        cellpy.get(bad, instrument="biologics_mpr")


@pytest.mark.essential
def test_capacity_from_positive_current_is_charge(parameters):
    import cellpy

    c = cellpy.get(parameters.mpr_file_path, instrument="biologics_mpr")
    raw, steps = c.data.raw, c.data.steps

    assert raw["cumulative_charge_capacity"].iloc[-1] == pytest.approx(4.976893, rel=1e-6)
    assert (raw["cumulative_discharge_capacity"] == 0).all()
    # Step 5 is a constant positive current. It had no step type before.
    assert steps.loc[steps["step_num"] == 5, "step_type"].tolist() == ["charge"]


def test_signed_capacity_is_split_by_sign():
    import pandas as pd

    from cellpy.readers.instruments.biologics_mpr import MprReader

    reader = MprReader()
    reader.mpr_data = pd.DataFrame({"QChargeDischarge": [0.0, 1.0, 2.0, 0.0, -1.5]})
    reader._generate_capacities()

    headers = reader.cellpy_headers
    assert reader.mpr_data[headers["charge_capacity_txt"]].tolist() == [0, 1, 2, 0, 0]
    assert reader.mpr_data[headers["discharge_capacity_txt"]].tolist() == [0, 0, 0, 0, 1.5]


@pytest.mark.parametrize("sign", [1, -1])
def test_separate_charge_and_discharge_columns_are_both_read(sign):
    import pandas as pd

    from cellpy.readers.instruments.biologics_mpr import MprReader

    reader = MprReader()
    reader.mpr_data = pd.DataFrame({"Q_charge": [0.0, 1.0, 1.0], "Q_discharge": [0.0, 0.0, sign * 0.5]})
    reader._generate_capacities("charge_capacity_txt", "Q_charge")

    headers = reader.cellpy_headers
    assert reader.mpr_data[headers["charge_capacity_txt"]].tolist() == [0, 1, 1]
    assert reader.mpr_data[headers["discharge_capacity_txt"]].tolist() == [0, 0, 0.5]


def test_the_signed_column_wins_over_one_without_direction():
    import pandas as pd

    from cellpy.readers.instruments.biologics_mpr import MprReader

    reader = MprReader()
    reader.mpr_data = pd.DataFrame({"QChargeDischarge": [1.0, -0.5], "Capacity": [1.0, 0.5]})
    reader._generate_capacities("charge_capacity_txt", "Capacity")

    assert reader.mpr_data[reader.cellpy_headers["discharge_capacity_txt"]].tolist() == [0, 0.5]
