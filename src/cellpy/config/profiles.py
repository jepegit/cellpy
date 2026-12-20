"""Defaults profiles: what is usually known about a cell (#1248).

cellpy started with silicon anode half-cells on an Arbin, where the active
mass is the thing you know. Electrode work knows the area and areal capacity,
and commercial-cell testing knows the nominal capacity in Ah. A profile bundles
the defaults that follow from that:

========== ============ ==================== ==========================
profile    cycle_mode   nom_cap_specifics    nominal capacity unit
========== ============ ==================== ==========================
material   anode        gravimetric          mAh/g
electrode  full_cell    areal                mAh/cm**2
cell       full_cell    absolute             mAh
========== ============ ==================== ==========================

(The unit follows from ``nom_cap_specifics``; see
``CellpyCell.nom_cap_specifics``.)

Which profile a raw load uses, first match wins:

1. ``config.defaults.profile`` when it is set;
2. the instrument's own (`INSTRUMENT_PROFILES`: PEC, Neware and Maccor
   testers are mostly used for full cells);
3. ``"material"``.

Each value a profile gives can still be set on its own and then wins:
``config.reader.cycle_mode`` / ``config.defaults.materials.default_nom_cap_specifics``
for every load, or ``cycle_mode=`` / ``nom_cap_specifics=`` for one
``cellpy.get``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    """The defaults that follow from what is known about a cell."""

    name: str
    cycle_mode: str
    nom_cap_specifics: str
    #: the metadata the summary's specific columns need, beyond the nominal capacity
    needs: tuple[str, ...]


PROFILES: dict[str, Profile] = {
    "material": Profile("material", cycle_mode="anode", nom_cap_specifics="gravimetric", needs=("mass",)),
    "electrode": Profile(
        "electrode", cycle_mode="full_cell", nom_cap_specifics="areal", needs=("active_electrode_area",)
    ),
    "cell": Profile("cell", cycle_mode="full_cell", nom_cap_specifics="absolute", needs=()),
}

#: the profile used when neither the config nor the instrument names one
FALLBACK_PROFILE = "material"

#: instrument (loader name) prefix -> profile
INSTRUMENT_PROFILES: dict[str, str] = {
    "pec": "cell",
    "neware": "cell",
    "maccor": "cell",
}

#: spellings accepted for ``cycle_mode`` -> the one cellpy stores
CYCLE_MODE_SPELLINGS: dict[str, str] = {
    "anode": "anode",
    "inverted": "anode",
    "i": "anode",
    "full_cell": "full_cell",
    "fullcell": "full_cell",
    "full cell": "full_cell",
    "full": "full_cell",
    "normal": "full_cell",
    "n": "full_cell",
    "standard": "full_cell",
    "cathode": "cathode",
}


def normalize_cycle_mode(cycle_mode):
    """The canonical spelling of ``cycle_mode`` (``anode``, ``full_cell`` or ``cathode``).

    Unknown values and non-strings are returned unchanged, so the summary
    engine can still warn about them.
    """
    if not isinstance(cycle_mode, str):
        return cycle_mode
    return CYCLE_MODE_SPELLINGS.get(cycle_mode.strip().lower(), cycle_mode)


def profile_name_for(instrument: str | None = None) -> str:
    """Name of the profile a raw load with ``instrument`` uses."""
    from cellpy import config

    configured = getattr(config.defaults, "profile", None)
    if configured:
        if configured not in PROFILES:
            raise ValueError(f"config.defaults.profile must be one of {sorted(PROFILES)}, got {configured!r}")
        return configured
    if instrument:
        name = str(instrument).lower()
        for prefix, profile in INSTRUMENT_PROFILES.items():
            if name.startswith(prefix):
                return profile
    return FALLBACK_PROFILE


def profile_for(instrument: str | None = None) -> Profile:
    """The `Profile` a raw load with ``instrument`` uses."""
    return PROFILES[profile_name_for(instrument)]


def default_cycle_mode(instrument: str | None = None) -> str:
    """``config.reader.cycle_mode`` when set, else the profile's."""
    from cellpy import config

    return normalize_cycle_mode(config.reader.cycle_mode or profile_for(instrument).cycle_mode)


def default_nom_cap_specifics(instrument: str | None = None) -> str:
    """``config.defaults.materials.default_nom_cap_specifics`` when set, else the profile's."""
    from cellpy import config

    return config.defaults.materials.default_nom_cap_specifics or profile_for(instrument).nom_cap_specifics
