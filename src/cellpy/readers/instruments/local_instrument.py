"""This module is used for loading data using the corresponding local
yaml file with definitions on how the data should be loaded. It can only be
used to load csv-type files.
As a "short-cut", this loader will be used if you set the ``instrument``
to the name of the instrument file (with the ``.yml`` extension) e.g.
``c = cellpy.get(rawfile, instrument="instrumentfile.yml")``.
The default instrument file is defined in the cellpy configuration file
(available through ``config.instruments.custom_instrument_definitions_file``).

Ported to the loader contract (Stage 6, P3, #1368): `LocalInstrumentLoader`
is a `ConfigTxtLoader` whose configuration comes from the YAML file
(``LOADER`` below).
"""

from pathlib import Path
from typing import Any

import cellpy.config as config
from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.config_txt import ConfigTxtLoader


class LocalInstrumentLoader(ConfigTxtLoader):
    """Loader for csv-type files described by a local YAML instrument file.

    Args:
        keep_passthrough: see `ConfigTxtLoader`.
        instrument_config: what ``set_instrument`` passed; ``instrument_file``
            names the YAML file (default:
            ``config.instruments.custom_instrument_definitions_file``).
    """

    name = "local_instrument"
    instrument = "local"
    #: Any suffix: the YAML file says how to read it, so the loader is never
    #: picked by suffix (``can_load`` is False).
    supported_suffixes = ()
    supported_models: dict = {}  # type: ignore[misc]
    default_model = None  # type: ignore[assignment]

    def can_load(self, source) -> bool:
        return False

    def instrument_file(self, options: dict) -> Path:
        """The YAML file for ``options`` (``instrument_file`` or the configured default)."""
        instrument_file = options.get("instrument_file") or config.instruments.custom_instrument_definitions_file
        if not instrument_file:
            raise LoaderError(
                f"{self.name}: missing instrument definition file (not given and not defined in config)"
            )
        return Path(instrument_file)

    def _registered_configuration(self, options: dict):
        from cellpy.readers.instruments.configurations import register_local_configuration_from_yaml_file

        return register_local_configuration_from_yaml_file(self.instrument_file(options))

    @property
    def model(self) -> str:
        """The YAML file name (there are no models)."""
        return self.instrument_file(self.instrument_config).name

    #: No incremental read (the cellpy 1 loader never offered one).
    load_since: Any = None


LOADER = LocalInstrumentLoader
