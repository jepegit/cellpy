"""Maccor txt data.

Ported to the loader contract (Stage 6, P2, #1367): `MaccorTxtLoader` is a
configuration-driven `ConfigTxtLoader` (``LOADER`` below). The models in
``SUPPORTED_MODELS`` name modules in
``cellpy.readers.instruments.configurations``.
"""

import cellpy.config as config
from cellpy.readers.instruments.config_txt import ConfigTxtLoader

SUPPORTED_MODELS = {
    "ZERO": "maccor_txt_zero",  # needs to be updated (does no postprocessing at the moment)
    "ONE": "maccor_txt_one",
    "TWO": "maccor_txt_two",
    "THREE": "maccor_txt_three",
    "S4000-UBHAM": "maccor_txt_one",
    "S4000-KIT": "maccor_txt_two",
    "S4000-WMG": "maccor_txt_three",
}


class MaccorTxtLoader(ConfigTxtLoader):
    """Loader for Maccor txt exports."""

    name = "maccor_txt"
    instrument = "maccor"
    supported_suffixes = (".txt",)
    supported_models = SUPPORTED_MODELS
    default_model = config.instruments.Maccor.default_model


LOADER = MaccorTxtLoader
