"""Stand-ins for the Cython types and decorators used in pure Python mode."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

_T = TypeVar("_T")

compiled = False
Py_ssize_t = int
bint = bool


def _identity(function: _T) -> _T:
    return function


ccall = cfunc = inline = _identity


def locals(**types: type) -> Callable[[_T], _T]:  # noqa: A001
    return _identity
