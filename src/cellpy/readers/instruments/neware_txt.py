"""Neware txt data.

Ported to the loader contract (Stage 6, P2, #1367): `NewareTxtLoader` is a
configuration-driven `ConfigTxtLoader` (``LOADER`` below). The notes below
describe the cellpy 1 recipe for adding a configuration.

1. Update SUPPORTED_MODELS, raw_ext and default_model
2. Add instrument to prms.py
    a. create the settings item:

        Neware = {"default_model": "UIO"}
        Neware = AttrDict(Neware)

        ...
    b. add it to Instruments:
        Instruments = InstrumentsClass(
        ...
        Neware=Neware
        )

    c. Update the dataclass in prms.py:

        @dataclass
        class InstrumentsClass(CellPyConfig):
            tester: str
            custom_instrument_definitions_file: Union[str, None]
            Arbin: AttrDict
            Maccor: AttrDict
            Neware: AttrDict

3. (optionally) add Neware defaults to .cellpy_prms_default.conf

4. Create instrument configuration file in readers/instruments/configurations

    formatters
    states
    normal_headers_renaming_dict
    file_info
    raw_units
    post_processors

5. Put a file in test_data and create at least one test.
"""
import cellpy.config as config
from cellpy.readers.instruments.config_txt import ConfigTxtLoader

SUPPORTED_MODELS = {
    "ONE": "neware_txt_zero",
    "UIO": "neware_txt_zero",
    "UIO_AGA": "neware_txt_one",
    "TIOTECH": "neware_txt_two",
}


class NewareTxtLoader(ConfigTxtLoader):
    """Loader for Neware txt / csv exports."""

    name = "neware_txt"
    instrument = "neware"
    supported_suffixes = (".csv",)
    supported_models = SUPPORTED_MODELS
    default_model = config.instruments.Neware.default_model


LOADER = NewareTxtLoader
