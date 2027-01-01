"""Run the installed wheel's tests in a fresh interpreter for each backend."""

import os
import sys

import pytest


def main() -> int:
    compiled = sys.argv[1] == "compiled"
    if not compiled:
        os.environ["W3LIB_USE_COMPILED"] = "0"

    from w3lib import _url  # noqa: PLC0415

    assert _url.IS_COMPILED is compiled, _url.__file__
    return pytest.main(
        ["--import-mode=importlib", "--ignore=tests/benchmarks", "tests"]
    )


if __name__ == "__main__":
    sys.exit(main())
