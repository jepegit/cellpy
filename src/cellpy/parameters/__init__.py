from typing import TYPE_CHECKING, Any

from cellpy.libs.apipkg import initpkg

if TYPE_CHECKING:
    externals: Any  # made by initpkg below: packages that load when they are first used

initpkg(
    __name__,
    {
        "externals": {
            "pandas": "pandas",
            "numpy": "numpy",
        },
    },
)
