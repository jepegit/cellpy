from typing import TYPE_CHECKING, Any

from cellpy.libs.apipkg import initpkg

if TYPE_CHECKING:
    externals: Any  # made by initpkg below: packages that load when they are first used

initpkg(
    __name__,
    {
        "externals": {
            "numpy": "numpy",
            "openpyxl": "openpyxl",
            "pandas": "pandas",
            "pint": "pint",
            # "pyodbc": "pyodbc",
            # "sqlalchemy": "sqlalchemy",
            # "tqdm": "tqdm",
            # "xlrd": "xlrd",
        },
    },
)
