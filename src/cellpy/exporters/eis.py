"""Hand impedance spectra (EIS) over to other libraries.

cellpy does not fit impedance data. Every EIS library takes the same input: an
array of frequencies (Hz) and an array of complex impedances (Ohm).

```python
from cellpy.exporters import to_eis_arrays, to_eis_csv

frequencies, z = to_eis_arrays(c, spectrum=1)

# impedance.py
circuit.fit(frequencies, z)

# pyimpspec (and DearEIS)
data = pyimpspec.DataSet(frequencies=frequencies, impedances=z)

paths = to_eis_csv(c, "spectra")   # one file per sweep
```
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Optional, Union

import numpy as np

from cellpy import eis

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell


def to_eis_arrays(cell: "CellpyCell", spectrum: int) -> tuple[np.ndarray, np.ndarray]:
    """Frequencies and complex impedances of one sweep.

    Args:
        cell: a cell with impedance points in its raw data.
        spectrum: the sweep number (the index of ``cellpy.eis.get_eis_spectra``).

    Returns:
        ``(frequencies, z)`` in the order they were measured: frequencies in
        Hz as float64, impedances in Ohm as complex128 with a signed imaginary
        part (negative for a capacitive response).
    """
    points = eis.get_eis(cell)
    sweep = points.loc[points["spectrum"] == spectrum]
    if sweep.empty:
        known = sorted(points["spectrum"].unique().tolist())
        raise ValueError(f"the cell has no spectrum {spectrum!r}; it has {known}")
    # float64 and complex128 on purpose: impedance.py 1.7.1 refuses float32.
    frequencies = sweep["frequency"].to_numpy(dtype=np.float64)
    z = sweep["z_real"].to_numpy(dtype=np.float64) + 1j * sweep["z_imag"].to_numpy(dtype=np.float64)
    return frequencies, z


def to_eis_csv(
    cell: "CellpyCell",
    folder: Union[str, Path],
    spectra: Optional[Iterable[int]] = None,
    header: bool = False,
) -> list[Path]:
    """Write one csv-file per sweep: frequency, real part, imaginary part.

    Without a header the files are what ``impedance.preprocessing.readCSV``
    reads. With ``header=True`` the columns are named ``frequency``, ``z_real``
    and ``z_imag``, which pyimpspec and DearEIS recognise.

    Args:
        cell: a cell with impedance points in its raw data.
        folder: where to put the files (made if missing).
        spectra: sweep numbers to write (all if None).
        header: write the column names as the first line.

    Returns:
        The files written, named ``<cell name>_eis_<spectrum>.csv``.
    """
    points = eis.get_eis(cell)
    wanted = sorted(points["spectrum"].unique()) if spectra is None else list(spectra)
    missing = set(wanted) - set(points["spectrum"].unique())
    if missing:
        raise ValueError(f"the cell has no spectrum {sorted(missing)}")

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    name = cell.cell_name or "cell"
    paths = []
    for spectrum in wanted:
        path = folder / f"{name}_eis_{int(spectrum):03d}.csv"
        sweep = points.loc[points["spectrum"] == spectrum, ["frequency", "z_real", "z_imag"]]
        sweep.to_csv(path, header=header, index=False)
        paths.append(path)
    return paths
