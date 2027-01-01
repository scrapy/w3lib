from __future__ import annotations

from importlib.machinery import PathFinder
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import w3lib
from w3lib import _cython

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.mark.parametrize(
    "decorator",
    [
        pytest.param(_cython.ccall, id="ccall"),
        pytest.param(_cython.cfunc, id="cfunc"),
        pytest.param(_cython.inline, id="inline"),
        pytest.param(_cython.locals(value=int), id="locals"),
    ],
)
def test_python_decorators_are_noops(
    decorator: Callable[[Callable[[int], int]], Callable[[int], int]],
) -> None:
    def function(value: int) -> int:
        return value

    assert decorator(function) is function


def test_force_python(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("W3LIB_USE_COMPILED", " 0 ")
    spec = spec_from_file_location("w3lib", w3lib.__file__)
    assert spec is not None
    assert spec.loader is not None
    package = module_from_spec(spec)
    spec.loader.exec_module(package)
    source = PathFinder.find_spec("w3lib._url", package.__path__)
    assert source is not None
    assert source.origin == str(Path(w3lib.__file__).with_name("_url.py"))
