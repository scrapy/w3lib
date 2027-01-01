"""Stand-ins for the Cython types and decorators used in pure Python mode."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import TypeGuard

_T = TypeVar("_T")

compiled: bool = False
Py_ssize_t = int
bint = bool


def _identity(function: _T) -> _T:
    return function


ccall = cfunc = inline = _identity


def locals(**types: type) -> Callable[[_T], _T]:  # noqa: A001
    return _identity


if TYPE_CHECKING:
    import builtins

    int = builtins.int  # noqa: A001
    uchar = builtins.int
    p_char = bytearray
    NULL: None
    PY_SSIZE_T_MAX: int

    def annotation_typing(enabled: bool) -> Callable[[_T], _T]: ...
    def boundscheck(enabled: bool) -> Callable[[_T], _T]: ...
    def wraparound(enabled: bool) -> Callable[[_T], _T]: ...

    def PyBytes_CheckExact(value: object) -> TypeGuard[bytes]: ...
    def PyBytes_AS_STRING(value: bytes) -> p_char: ...
    def PyBytes_FromStringAndSize(data: p_char | None, size: int) -> bytes: ...
    def PyUnicode_CheckExact(value: object) -> bool: ...
    def PyUnicode_READ_CHAR(value: str, index: int) -> int: ...
    def PyUnicode_FindChar(
        value: str, char: int, start: int, end: int, direction: int
    ) -> int: ...
