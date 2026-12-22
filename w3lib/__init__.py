import os
from pathlib import Path

__version__ = "2.6.0"
version_info = tuple(int(v) if v.isdigit() else v for v in __version__.split("."))

# Leave the source modules on the package search path as the fallback.
if os.environ.get("W3LIB_USE_COMPILED", "1").strip() != "0":
    __path__.insert(0, str(Path(__file__).with_name("_compiled")))
