from __future__ import annotations

import dataclasses
import encodings.idna
import functools
import ipaddress
import os
import re
import string
import sys
import unicodedata
from typing import TYPE_CHECKING
from urllib.parse import ParseResult, scheme_chars, uses_netloc, uses_params

from w3lib._infra import _ASCII_TAB_OR_NEWLINE, _C0_CONTROL_OR_SPACE

if TYPE_CHECKING:
    from collections.abc import Generator
    from urllib.parse import _QueryType

    from w3lib import _cython as cython
    from w3lib._cython import (
        PY_SSIZE_T_MAX,
        PyBytes_AS_STRING,
        PyBytes_CheckExact,
        PyBytes_FromStringAndSize,
    )
else:
    try:
        import cython
    except ModuleNotFoundError:
        from w3lib import _cython as cython

    if cython.compiled:  # pragma: no cover
        from cython.cimports.cpython.bytes import (
            PyBytes_AS_STRING,
            PyBytes_CheckExact,
            PyBytes_FromStringAndSize,
        )
        from cython.cimports.cpython.pyport import PY_SSIZE_T_MAX

IS_COMPILED = cython.compiled
_IS_WINDOWS = os.name == "nt"


_FS_ENCODING = sys.getfilesystemencoding()
_FS_ERRORS = sys.getfilesystemencodeerrors()

# https://url.spec.whatwg.org/
# https://url.spec.whatwg.org/commit-snapshots/a46cb9188a48c2c9d80ba32a9b1891652d6b4900/#default-port
_DEFAULT_PORTS = {
    "ftp": 21,
    "file": None,
    "http": 80,
    "https": 443,
    "ws": 80,
    "wss": 443,
}
_SPECIAL_SCHEMES = set(_DEFAULT_PORTS.keys())

# constants from RFC 3986, Section 2.2 and 2.3
RFC3986_GEN_DELIMS = b":/?#[]@"
RFC3986_SUB_DELIMS = b"!$&'()*+,;="
RFC3986_RESERVED = RFC3986_GEN_DELIMS + RFC3986_SUB_DELIMS
RFC3986_UNRESERVED = (string.ascii_letters + string.digits + "-._~").encode("ascii")
EXTRA_SAFE_CHARS = b"|"  # see https://github.com/scrapy/w3lib/pull/25

RFC3986_USERINFO_SAFE_CHARS = RFC3986_UNRESERVED + RFC3986_SUB_DELIMS + b":"
_SAFE_CHARS = RFC3986_RESERVED + RFC3986_UNRESERVED + EXTRA_SAFE_CHARS + b"%"
_PATH_SAFE_CHARS = _SAFE_CHARS.replace(b"#", b"")
_PATH_SAFE_CHARS_STR = _PATH_SAFE_CHARS.decode()
_USES_NETLOC = frozenset(uses_netloc)
_SCHEME_CHARS = frozenset(scheme_chars)
_USES_PARAMS = frozenset(uses_params)
_ASCII_TAB_OR_NEWLINE_TRANSLATION_TABLE = str.maketrans("", "", _ASCII_TAB_OR_NEWLINE)
_C0_CONTROL_OR_SPACE_RE = re.compile(rf"[{_C0_CONTROL_OR_SPACE}]")
_SCHEME_RE = re.compile(rf"^([a-zA-Z][{re.escape(scheme_chars)}]*):")

_IPV_FUTURE_RE = re.compile(r"\Av[a-fA-F0-9]+\..+\Z")
# "\" terminates the authority of a special-scheme URL just like "/" under the
# URL living standard, so it belongs with the other authority delimiters here.
_NETLOC_DELIMS_RE = re.compile(r"[/?#@:\\]")
_NETLOC_STRIP_CHARS = str.maketrans("", "", "@:#?")
# https://url.spec.whatwg.org/#forbidden-host-code-point
_FORBIDDEN_HOST_CODE_POINT_RE = re.compile(r"[\x00\t\n\r #/:<>?@[\\\]^|]")
# https://url.spec.whatwg.org/#forbidden-domain-code-point
_FORBIDDEN_DOMAIN_CODE_POINT_RE = re.compile(r"[\x00-\x20#%/:<>?@[\\\]^|\x7f]")
_OPAQUE_HOST_SAFE_CHARS = RFC3986_SUB_DELIMS + b"%"


def _strip(input_string: str) -> str:
    if not input_string:
        return input_string

    if not _C0_CONTROL_OR_SPACE_RE.search(input_string):
        return input_string

    return input_string.strip(_C0_CONTROL_OR_SPACE).translate(
        _ASCII_TAB_OR_NEWLINE_TRANSLATION_TABLE
    )


@functools.cache
def _hex_encode_table() -> bytes:
    """Build a lookup table for percent-encoded byte values.

    | byte | encoding |
    |------|----------|
    | 0    | %00      |
    | 1    | %01      |
    | ...  | ...      |
    | 255  | %FF      |

    Each entry is exactly 3 bytes: b"%HH".

    Returns:
        A bytes object of length 256 * 3 containing all percent encodings.
    """
    return b"".join(f"%{i:02X}".encode() for i in range(256))


@functools.cache
def _hex_decode_table() -> bytes:
    """Build a lookup table for decoding hex ASCII characters.

    | ASCII  | value        |
    |--------|--------------|
    | '0'-'9'| 0-9          |
    | 'A'-'F'| 10-15        |
    | 'a'-'f'| 10-15        |
    | other  | 255 (invalid)|

    Returns:
        A bytes object of length 256 containing nibble values.
    """
    table = bytearray([255]) * 256
    table[48:58] = bytes(range(10))  # '0'-'9'
    table[65:71] = bytes(range(10, 16))  # 'A'-'F'
    table[97:103] = bytes(range(10, 16))  # 'a'-'f'
    return bytes(table)


@functools.cache
def _safe_table(safe: bytes = RFC3986_UNRESERVED) -> bytes:
    """Build a lookup table marking safe (non-encoded) bytes.

    | byte | is allowed? |
    |------|-------------|
    | 0    | 0           |
    | 32   | 1 (if safe) |
    | 65   | 1           |
    | 255  | 0           |

    Returns:
        A bytes object of length 256 acting as a boolean mask (0/1).
    """
    table = bytearray(256)
    for b in safe:
        table[b] = 1
    return bytes(table)


def _build_quote_table(
    safe: bytes = b"", quote_plus: bool = False
) -> tuple[bytes, ...]:
    """Precompute encoding rules for all 256 byte values.

    Decision table:
    | condition                     | output |
    |-------------------------------|--------|
    | byte in safe                  | as-is  |
    | byte == 32 and quote_plus     | "+"    |
    | otherwise                     | "%HH"  |

    Example mapping:
    | byte | char | output |
    |------|------|--------|
    | 65   | A    | b"A"   |
    | 32   | space| b"+"   |
    | 255  | N/A  | b"%FF" |

    Returns:
        A 256-entry tuple mapping byte value (index) -> encoded bytes.
    """
    hex_table = _hex_encode_table()
    allowed = _safe_table(RFC3986_UNRESERVED + safe) if safe else _safe_table()
    output: list[bytes] = [b""] * 256

    for idx, byte in enumerate(range(256)):
        if allowed[byte]:
            output[idx] = chr(byte).encode()
        elif quote_plus and byte == 32:  # ord(' ')
            output[idx] = b"+"
        else:
            offset = byte * 3
            output[idx] = hex_table[offset : offset + 3]

    return tuple(output)


if cython.compiled:  # pragma: no cover
    _HEX_DECODE = _hex_decode_table()

    @functools.cache
    def _compiled_quote_table(safe: bytes, quote_plus: bool) -> bytes:
        # Each entry holds a length and up to three output bytes.
        return b"".join(
            bytes((len(item),)) + item.ljust(3, b"\0")
            for item in _build_quote_table(safe, quote_plus)
        )

    _QUOTE_PLUS_TABLE = _compiled_quote_table(b"", True)

    @cython.cfunc
    @cython.annotation_typing(True)
    @cython.boundscheck(False)
    @cython.wraparound(False)
    def _encode(data: bytes, table: bytes) -> bytes:
        byte: cython.uchar
        size: cython.Py_ssize_t = 0
        for byte in data:
            size += table[4 * byte]

        # A space becoming "+" is the only substitution that preserves length.
        if size == len(data) and ord(" ") not in data:
            return data

        result = PyBytes_FromStringAndSize(cython.NULL, size)
        dest: cython.p_char = PyBytes_AS_STRING(result)
        offset: cython.Py_ssize_t = 0
        entry: cython.int
        width: cython.uchar
        for byte in data:
            entry = 4 * byte
            width = table[entry]
            dest[offset] = table[entry + 1]
            if width > 1:
                dest[offset + 1] = table[entry + 2]
                if width == 3:
                    dest[offset + 2] = table[entry + 3]
            offset += width
        return result

    @cython.cfunc
    @cython.inline
    @cython.annotation_typing(True)
    @cython.boundscheck(False)
    @cython.wraparound(False)
    def _decode(data: bytes, plus: cython.bint) -> bytes:
        size: cython.Py_ssize_t = len(data)
        if ord("%") not in data and (not plus or ord("+") not in data):
            return data

        table: bytes = _HEX_DECODE
        result = PyBytes_FromStringAndSize(cython.NULL, size)
        dest: cython.p_char = PyBytes_AS_STRING(result)
        i: cython.Py_ssize_t = 0
        j: cython.Py_ssize_t = 0
        byte: cython.uchar
        high: cython.uchar
        low: cython.uchar
        while i < size:
            byte = data[i]
            if plus and byte == ord("+"):
                byte = ord(" ")
            elif byte == ord("%") and i < size - 2:
                high = table[data[i + 1]]
                low = table[data[i + 2]]
                if (high | low) != 255:
                    byte = (high << 4) | low
                    i += 2
            dest[j] = byte
            i += 1
            j += 1
        return result[:j]

else:
    _MAX_QUOTE_SIZE = sys.maxsize // 3
    _quote_table = functools.cache(_build_quote_table)


@cython.ccall
@cython.locals(raw=bytes, limit=cython.Py_ssize_t)
def _quote(
    data: bytes | bytearray, safe: bytes = b"", quote_plus: bool = False
) -> bytes:
    """Fast URL-style quoting using a precomputed table.

    Args:
        data: Input bytes.
        safe: Additional unescaped bytes.
        quote_plus: Encode space as '+' if True.

    Returns:
        Percent-encoded bytes.
    """
    if not data:  # pragma: no cover
        return b""

    # Cython requires exact bytes, including for bytes subclass inputs.
    # pylint: disable-next=unidiomatic-typecheck
    raw = data if type(data) is bytes else bytes(data)
    limit = PY_SSIZE_T_MAX // 3 if cython.compiled else _MAX_QUOTE_SIZE
    if len(raw) > limit:
        raise OverflowError("URL is too long to quote")

    if cython.compiled:  # pragma: no cover
        if quote_plus is True and PyBytes_CheckExact(safe) and not safe:
            return _encode(raw, _QUOTE_PLUS_TABLE)
        return _encode(raw, _compiled_quote_table(safe, quote_plus))

    transform_table = _quote_table(safe, quote_plus)
    return b"".join([transform_table[byte] for byte in raw])


@cython.ccall
@cython.inline
def _quote_into(
    data: bytes | bytearray,
    output: bytearray,
    safe: bytes = b"",
    quote_plus: bool = False,
) -> None:
    output += _quote(data, safe, quote_plus)


@cython.ccall
def _unquote(data: bytes | bytearray | str) -> bytes:
    if not data:
        return b""

    if isinstance(data, str):
        data = data.encode()

    if cython.compiled:  # pragma: no cover
        return _decode(data if PyBytes_CheckExact(data) else bytes(data), False)

    first_percent = data.find(b"%")

    if first_percent < 0:
        return bytes(data)

    hex_decode_table = _hex_decode_table()

    data_length = len(data)
    # stop at len - 2 because "%HH" decoding reads 2 extra bytes after '%'
    decode_limit = data_length - 2

    output = bytearray(data_length)
    output[:first_percent] = data[:first_percent]

    input_index = first_percent
    output_index = first_percent

    while input_index < decode_limit:
        current_byte = data[input_index]

        if current_byte == 37:  # ord('%')
            # Decoding "%HH" sequence
            # Step 1: read two hex characters after '%'
            # Example: "%4F" -> '4' and 'F'
            high_nibble = hex_decode_table[data[input_index + 1]]
            low_nibble = hex_decode_table[data[input_index + 2]]

            # Step 2: validate both characters are valid hex digits
            # hex_decode_table returns 255 for invalid input
            # bitwise OR catches any invalid nibble quickly
            if (high_nibble | low_nibble) != 255:
                # Step 3: combine two 4-bit nibbles into one byte
                # (high_nibble << 4) + low_nibble
                # Example: 0x4 and 0xF -> 0x4F
                output[output_index] = (high_nibble << 4) | low_nibble
                input_index += 3  # skip past "%HH" in input
                output_index += 1  # advance output position by one decoded byte
                continue

        output[output_index] = current_byte
        input_index += 1
        output_index += 1

    while input_index < data_length:  # tail
        output[output_index] = data[input_index]
        input_index += 1
        output_index += 1

    return bytes(output[:output_index])


@cython.ccall
def _unquote_plus(
    data: bytes | bytearray | str,
) -> bytes:
    # This function is intentionally duplicated from `_unquote` for performance.
    # The duplication avoids extra branching for '+' handling in hot loop.
    if not data:
        return b""

    if isinstance(data, str):  # pragma: no cover
        data = data.encode()

    if cython.compiled:  # pragma: no cover
        return _decode(data if PyBytes_CheckExact(data) else bytes(data), True)

    first_percent = data.find(b"%")
    first_plus = data.find(b"+")

    first_special = min(first_plus, first_percent)

    if first_special < 0:
        first_special = max(first_percent, first_plus)

    if first_special < 0:
        return bytes(data)

    hex_decode_table = _hex_decode_table()

    data_length = len(data)
    decode_limit = data_length - 2

    output = bytearray(data_length)
    output[:first_special] = data[:first_special]

    input_index = first_special
    output_index = first_special

    while input_index < decode_limit:
        current_byte = data[input_index]

        if current_byte == 43:  # ord('+')
            output[output_index] = 32  # ord(' ')
            input_index += 1
            output_index += 1
            continue

        if current_byte == 37:  # ord('%')
            high_nibble = hex_decode_table[data[input_index + 1]]
            low_nibble = hex_decode_table[data[input_index + 2]]

            if (high_nibble | low_nibble) != 255:
                output[output_index] = (high_nibble << 4) | low_nibble
                input_index += 3
                output_index += 1
                continue

        output[output_index] = current_byte
        input_index += 1
        output_index += 1

    while input_index < data_length:  # tail
        current_byte = data[input_index]

        if current_byte == 43:  # ord('+')
            output[output_index] = 32  # ord(' ')
        else:
            output[output_index] = current_byte

        input_index += 1
        output_index += 1

    return bytes(output[:output_index])


@cython.locals(result=dict, keep_blank_values=cython.bint)
def _parse_qs(
    qs: str | bytes,
    keep_blank_values: bool = False,
    separator: bytes = b"&",
) -> dict[bytes, list[bytes]]:
    """Reimplementation of urllib.parse.parse_qs which:
    - Doesn't use _coerce_args or _coerce_result
    - Works directly on bytes internally (no type coercion layer)
    - Returns bytes keys/values only"""
    if not qs:  # pragma: no cover
        return {}

    if isinstance(qs, str):  # pragma: no cover
        qs = qs.encode()

    result: dict[bytes, list[bytes]] = {}

    for field in qs.split(separator):
        if not field:
            continue

        key, sep, value = field.partition(b"=")

        if not keep_blank_values and (not sep or not value):
            continue

        key = _unquote_plus(key)
        value = _unquote_plus(value)

        if key in result:
            result[key].append(value)
        else:
            result[key] = [value]

    return result


@cython.locals(result=list, keep_blank_values=cython.bint)
def _parse_qsl(
    qs: str | bytes,
    keep_blank_values: bool = False,
    separator: bytes = b"&",
) -> list[tuple[bytes, bytes]]:
    """Reimplementation of urllib.parse.parse_qsl which:
    - Doesn't use _coerce_args or _coerce_result
    - Works directly on bytes internally (no type coercion layer)
    - Returns only bytes tuples"""
    # This function is intentionally duplicated from `_parse_qs` for performance.
    if not qs:
        return []

    if isinstance(qs, str):
        qs = qs.encode()

    result: list[tuple[bytes, bytes]] = []

    for field in qs.split(separator):
        if not field:
            continue

        key, sep, value = field.partition(b"=")

        if not keep_blank_values and (not sep or not value):
            continue

        result.append((_unquote_plus(key), _unquote_plus(value)))

    return result


@cython.locals(result=list, encoded_key=bytes, encoded_value=bytes)
def _urlencode(query: _QueryType, separator: bytes = b"&") -> bytes:
    if hasattr(query, "items"):  # pragma: no cover
        query = query.items()  # type: ignore[assignment]

    if not query:  # pragma: no cover
        return b""

    result: list[bytes] = []
    for key, value in query:  # type: ignore[str-unpack]
        encoded_key = _quote(
            key if isinstance(key, bytes) else str(key).encode(), b"", True
        )
        encoded_value = _quote(
            value if isinstance(value, bytes) else str(value).encode(), b"", True
        )
        result.append(encoded_key + b"=" + encoded_value)

    return separator.join(result)


@cython.ccall
def _split_params(scheme: str, url: str) -> tuple[str, str]:
    """Split the params from the path, as urlib.parse.urlparse does."""
    if scheme in _USES_PARAMS:
        # Only a ";" in the last segment starts the params; one in an earlier
        # segment is an ordinary path character.
        semi_idx = url.find(";", url.rfind("/") + 1)

        if semi_idx != -1:
            return url[:semi_idx], url[semi_idx + 1 :]

    return url, ""


def _urlparse(
    url: str,
    scheme: str = "",
    allow_fragments: bool = True,
) -> ParseResult:
    """Reimplementation of urlib.parse.urlparse but without _coerce_args/_coerce_result."""
    if not url:  # pragma: no cover
        return ParseResult(scheme, "", "", "", "", "")

    scheme, netloc, url, query, fragment = _urlsplit(url, scheme, allow_fragments)
    url, params = _split_params(scheme, url)

    return ParseResult(scheme, netloc, url, params, query, fragment)


def _urlunparse(
    scheme: str,
    netloc: str,
    url: str,
    params: str,
    query: str,
    fragment: str,
) -> str:
    """Reimplementation of urlib.parse.urlunparse but without _coerce_args/_coerce_result."""
    if params:
        url = f"{url};{params}"
    return _urlunsplit(scheme, netloc, url, query, fragment)


@cython.ccall
def _urlunsplit(scheme: str, netloc: str, url: str, query: str, fragment: str) -> str:
    """Reimplementation of urlib.parse.urlunsplit but without _coerce_args/_coerce_result."""

    if netloc:
        if url and url[:1] != "/":
            url = f"/{url}"
        url = f"//{netloc}{url}"
    elif url[:2] == "//" or (
        scheme and scheme in _USES_NETLOC and (not url or url[:1] == "/")
    ):
        url = f"//{url}"

    if scheme:
        scheme = f"{scheme}:"

    if query:
        query = f"?{query}"

    if fragment:
        fragment = f"#{fragment}"

    return f"{scheme}{url}{query}{fragment}"


@dataclasses.dataclass(slots=True, eq=False, repr=False)
class _SplitResult:  # pylint: disable=too-many-instance-attributes
    scheme: str
    netloc: str
    path: str
    query: str
    fragment: str

    username: str | None = None
    password: str | None = None
    hostname: str | None = None
    port: str | int | None = None

    def __post_init__(self) -> None:
        if self.hostname is not None:
            hostname, delim, zone = self.hostname.partition("%")
            self.hostname = f"{hostname.lower()}{delim}{zone}"

        if self.port is not None:
            if isinstance(self.port, str) and not (
                self.port.isascii() and self.port.isdigit()
            ):
                raise ValueError(
                    f"Port could not be cast to integer value as {self.port}"
                )
            self.port = int(self.port)

            if self.port not in range(65535 + 1):
                raise ValueError("Port out of range 0-65535")

    def __iter__(self) -> Generator[str]:
        yield self.scheme
        yield self.netloc
        yield self.path
        yield self.query
        yield self.fragment

    def __len__(self) -> int:
        return 5  # pragma: no cover

    def __getitem__(self, index: int) -> str:  # pragma: no cover
        match index:
            case 0:
                return self.scheme
            case 1:
                return self.netloc
            case 2:
                return self.path
            case 3:
                return self.query
            case 4:
                return self.fragment
        raise IndexError


@cython.ccall
def _checknetloc(netloc: str) -> None:
    """
    Validate that NFKC normalization does not introduce reserved URL characters.

    Raises:
        ValueError: If normalization introduces reserved delimiters.
    """
    if not netloc or netloc.isascii():
        return

    # IDNA uses NFKC equivalence. Remove already-valid delimiters before
    # normalization so we only detect newly introduced ones.
    cleaned, normalized = _nfkc_netloc(netloc)

    if cleaned == normalized:
        return

    if _NETLOC_DELIMS_RE.search(normalized):
        raise ValueError(
            f"netloc {netloc!r} contains invalid characters under NFKC normalization"
        )


def _check_bracketed_netloc(netloc: str) -> None:
    """
    Validate bracket usage in a URL netloc.

    Raises:
        ValueError: If bracket placement or host syntax is invalid.

    This is basically a backport of https://github.com/python/cpython/issues/105704
    """
    hostname_and_port = netloc.rpartition("@")[2]

    before_bracket, has_open_bracket, bracketed = hostname_and_port.partition("[")

    if not has_open_bracket:
        # Brackets confined to the userinfo leave a regular host.
        if "]" in hostname_and_port:
            raise ValueError("Invalid IPv6 URL")
        return

    # No data is allowed before '['.
    if before_bracket:
        raise ValueError("Invalid IPv6 URL")

    hostname, _, port = bracketed.partition("]")

    # Only ':<port>' may follow ']'.
    if port and not port.startswith(":"):
        raise ValueError("Invalid IPv6 URL")
    # port validation done after, in `_SplitResult.__post_init__`

    _check_bracketed_host(hostname)


def _check_bracketed_host(hostname: str) -> None:
    """
    Validate a bracketed host according to RFC 3986 / WHATWG URL rules.

    Raises:
        ValueError: If the host is invalid.
    """
    # IPvFuture: v<HEXDIG>.<address>
    if hostname.startswith(("v", "V")):
        if not _IPV_FUTURE_RE.fullmatch(hostname):
            raise ValueError("IPvFuture address is invalid")
        return

    # ip_address() raises ValueError if invalid.
    ip = ipaddress.ip_address(hostname)

    # Bracketed IPv4 literals are forbidden.
    if isinstance(ip, ipaddress.IPv4Address):
        raise ValueError("An IPv4 address cannot be in brackets")  # noqa: TRY004


@functools.lru_cache
@cython.locals(
    scan_start=cython.Py_ssize_t,
    slash_pos=cython.Py_ssize_t,
    question_pos=cython.Py_ssize_t,
    hash_pos=cython.Py_ssize_t,
    open_br_pos=cython.Py_ssize_t,
    closing_br_pos=cython.Py_ssize_t,
    delim=cython.Py_ssize_t,
)
def _urlsplit(  # pylint: disable=too-many-locals,too-many-statements
    url: str,
    scheme: str = "",
    allow_fragments: bool = True,
) -> _SplitResult:
    """Reimplementation of urllib.parse.urlsplit which:
    - Doesn't use _coerce_args or _coerce_result
    - Does manual single-pass scanning instead of repeated .find/.split calls
      (where it's beneficial)
    - Have reduced string allocations by slicing once using computed indices
    - Avoids extra computations as much as possible
    """
    if not url:
        return _SplitResult(scheme, "", "", "", "")

    # urllib.parse.urlsplit removes every ASCII tab and newline from anywhere in
    # the URL before parsing (the WHATWG "remove all ASCII tab or newline"
    # step). This reimplementation only stripped leading C0/space, so a tab or
    # newline embedded in the authority survived: parse_url("http://exa\tmple.com")
    # reported host "exa\tmple.com" while urlsplit and browsers drop the tab and
    # resolve "example.com". The membership checks keep the common tab-free path
    # free of translate calls and string allocations.
    if "\t" in url or "\n" in url or "\r" in url:
        url = url.translate(_ASCII_TAB_OR_NEWLINE_TRANSLATION_TABLE)
    if "\t" in scheme or "\n" in scheme or "\r" in scheme:
        scheme = scheme.translate(_ASCII_TAB_OR_NEWLINE_TRANSLATION_TABLE)
    url, scheme = url.lstrip(_C0_CONTROL_OR_SPACE), scheme.strip(_C0_CONTROL_OR_SPACE)

    netloc = query = fragment = ""

    if m := _SCHEME_RE.match(url):
        scheme = m.group(1).lower()
        url = url[m.end() :]

    # The URL living standard treats "\" like "/" for special-scheme URLs, but
    # only in the authority and path; a "\" in the query or fragment is left
    # alone. Without this, "http://evil.com\@good.com/" is read as userinfo
    # "evil.com\" plus host "good.com", while a browser ends the authority at
    # the "\" and connects to "evil.com".
    if scheme in _SPECIAL_SCHEMES and "\\" in url:
        cut = len(url)
        question_idx = url.find("?")
        if question_idx != -1:
            cut = question_idx
        hash_idx = url.find("#")
        if hash_idx != -1 and hash_idx < cut:
            cut = hash_idx
        url = url[:cut].replace("\\", "/") + url[cut:]

    # The scan skips the leading "//" of an authority; for URLs without an
    # authority it must start at 0, otherwise a "?" or "#" at index 0 or 1
    # (e.g. relative URLs like "a?b" or "a#f") is never recorded.
    scan_start = 2 if url[:2] == "//" else 0
    # Multiple str.find() are faster than a single manual loop.
    slash_pos = url.find("/", scan_start)
    question_pos = url.find("?", scan_start)
    hash_pos = url.find("#", scan_start)
    open_br_pos = url.find("[", scan_start)
    closing_br_pos = url.find("]", scan_start)

    if url[:2] == "//":
        delim = len(url)

        if 0 < slash_pos < delim:
            delim = slash_pos
        if 0 < question_pos < delim:
            delim = question_pos
        if 0 < hash_pos < delim:
            delim = hash_pos

        # Brackets only delimit an IPv6 host when they fall inside the
        # authority. A "[" or "]" in the path, query or fragment is an
        # ordinary character and must not drive IPv6 host parsing.
        if not 2 <= open_br_pos < delim:
            open_br_pos = -1
        if not 2 <= closing_br_pos < delim:
            closing_br_pos = -1

        if (open_br_pos != -1) != (closing_br_pos != -1):
            raise ValueError("Invalid IPv6 URL")

        netloc = url[2:delim]
        if open_br_pos != -1 and closing_br_pos != -1:
            _check_bracketed_netloc(netloc)

        url = url[delim:]

        if question_pos != -1:
            question_pos -= delim
        if hash_pos != -1:
            hash_pos -= delim
    _checknetloc(netloc)

    if allow_fragments and hash_pos != -1:
        url, fragment = url[:hash_pos], url[hash_pos + 1 :]

    if question_pos != -1:
        url, query = url[:question_pos], url[question_pos + 1 :]

    username = password = hostname = port = None
    userinfo, have_info, hostinfo = netloc.rpartition("@")

    if have_info:
        username, _, password = userinfo.partition(":")
        password = password if _ else None

    if "[" in hostinfo:
        hostname, _, port = hostinfo.partition("[")[2].partition("]")
        port = port.partition(":")[2]
    else:
        hostname, _, port = hostinfo.partition(":")

    return _SplitResult(
        scheme,
        netloc,
        url,
        query,
        fragment,
        username,
        password,
        hostname,
        port or None,
    )


@cython.ccall
@cython.locals(resolved=list, segments=list, index=cython.Py_ssize_t)
def _join_paths(base_path: str, path: str) -> str:
    """Resolve literal dot segments, retaining repeated slashes in rooted paths."""
    rooted = path.startswith("/")
    if not rooted:
        directory = base_path[: base_path.rfind("/") + 1] if base_path else "/"
        path = directory + path
    if not path.startswith(".") and "/." not in path and (rooted or "//" not in path):
        return path or "/"

    resolved: list[str] = []
    segments = path.split("/")
    for index, segment in enumerate(segments):
        if segment == "..":
            if resolved:
                resolved.pop()
        elif segment != "." and (
            segment or rooted or index == 0 or index == len(segments) - 1
        ):
            resolved.append(segment)
    if segments[-1] in (".", ".."):
        resolved.append("")
    return "/".join(resolved) or "/"


def _join_schemeless(base: str, url: str, parts: _SplitResult) -> str:
    """Resolve a reference against a base without a scheme."""
    if not base or not url:
        return url or base

    scheme = _SCHEME_RE.match(url) if ":" in url else None
    reference = url[scheme.end() :] if scheme else url
    path, hash_mark, fragment = reference.partition("#")
    path, question_mark, query = path.partition("?")
    authority = ""
    if path.startswith("//"):
        authority, slash, rest = path[2:].partition("/")
        if ("[" in authority) != ("]" in authority):
            raise ValueError("Invalid IPv6 URL")
        if "[" in authority:
            hostinfo = authority.rpartition("@")[2]
            if "[" in hostinfo:
                _check_bracketed_netloc(authority)
            else:
                _check_bracketed_host(hostinfo.partition(":")[0])
        _checknetloc(authority)
        path = slash + rest
    if scheme:
        return url

    tail = f"{question_mark}{query}{hash_mark}{fragment}"
    if not authority:
        if not path:
            if question_mark:
                base = base.partition("#")[0].partition("?")[0]
            elif hash_mark:
                base = base.partition("#")[0]
            return base + tail
        path = _join_paths(parts.path, path)
        authority = parts.netloc

    if authority or base.startswith("//"):
        if path and not path.startswith("/"):
            path = "/" + path
        path = f"//{authority}{path}"
    elif path.startswith("//"):
        path = "//" + path
    return path + tail


def _url2pathname(url: str) -> str:
    """Reimplementation of urllib.request.url2pathname but with faster _unquote"""
    if not url:
        return ""

    # These branches are handled by `_urlparse`
    if url[:3] == "///":  # pragma: no cover
        url = url[2:]
    elif url[:12] == "//localhost/":  # pragma: no cover
        url = url[11:]

    if not _IS_WINDOWS:
        if "%" not in url:
            return url

        return _unquote(url).decode(_FS_ENCODING, _FS_ERRORS)

    if url[:3] == "///":
        url = url[1:]
    url = url.replace(":", "|")
    if "|" not in url:
        return _unquote(url.replace("/", "\\").encode()).decode(
            _FS_ENCODING, _FS_ERRORS
        )
    comp = url.split("|")
    if len(comp) != 2 or comp[0][-1] not in string.ascii_letters:
        raise OSError(f"Bad URL: {url}")
    drive = comp[0][-1].upper()
    tail = _unquote(comp[1].replace("/", "\\")).decode(_FS_ENCODING, _FS_ERRORS)
    return f"{drive}:{tail}"


@functools.lru_cache
def _idna(input_string: str) -> bytes:
    """Cached IDNA encoding, preserving URL-standard deviation characters."""
    if input_string.isascii():
        return input_string.encode()

    normalized = unicodedata.normalize("NFKC", input_string)

    labels = encodings.idna.dots.split(normalized)
    trailing_dot = len(labels) > 1 and not labels[-1]
    if trailing_dot:
        labels.pop()
    encoded = b".".join(_idna_label(label) for label in labels)
    if trailing_dot:
        encoded += b"."
    return encoded


# The deviation characters "ß" and "ς" are mapped to "ss" and "σ" by IDNA 2003,
# i.e. by Python's idna codec, but kept by the nontransitional UTS #46
# processing of the URL living standard, so "faß.example" is "xn--fa-hia.example"
# in browsers, not the different domain "fass.example".
# https://www.unicode.org/reports/tr46/#Deviations
_IDNA_DEVIATION_RE = re.compile("([ßς])")


def _idna_label(label: str) -> bytes:
    if "ß" not in label and "ς" not in label:
        return encodings.idna.ToASCII(label)
    label = "".join(
        piece if piece in {"ß", "ς"} else encodings.idna.nameprep(piece)
        for piece in _IDNA_DEVIATION_RE.split(label)
    )
    encoded = b"xn--" + label.encode("punycode")
    if len(encoded) > 63:
        raise UnicodeError("label too long")
    return encoded


@functools.lru_cache
def _opaque_host(host: str) -> bytes:
    """Return *host*, the host of a non-special URL, percent-encoded."""
    if _FORBIDDEN_HOST_CODE_POINT_RE.search(host):
        raise ValueError(f"{host!r} contains a forbidden host code point")
    return _quote(host.encode(), _OPAQUE_HOST_SAFE_CHARS)


def _domain(host: str) -> str:
    """Return *host*, the host of a special URL, percent-decoded and
    lowercased, as the URL living standard does before IDNA and IPv4 parsing,
    e.g. "%31%32%37.0.0.1" as "127.0.0.1"."""
    if "%" in host:
        host = _unquote(host).decode("utf-8", "replace")
    if host.isascii():
        return host.lower()
    # str.lower() turns a final "Σ" into "ς", which _idna() keeps, while
    # UTS #46 maps "Σ" to "σ".
    return host.replace("Σ", "σ").lower()


def _check_domain(host: str) -> None:
    """Raise ValueError if *host*, the IDNA-encoded host of a special URL,
    contains a forbidden domain code point.

    A percent-decoded host can contain delimiters such as "/" or "@" that would
    change where the authority ends if serialized as is.
    """
    if _FORBIDDEN_DOMAIN_CODE_POINT_RE.search(host):
        raise ValueError(f"{host!r} contains a forbidden domain code point")


# https://url.spec.whatwg.org/#ipv4-number-parser
# A number is hexadecimal after "0x", octal after any other leading "0", and
# decimal otherwise. The radix is matched by hand because int() also takes
# signs, underscores, whitespace and non-ASCII digits.
_IPV4_NUMBER_RE = re.compile(r"(0[xX])([0-9a-fA-F]*)|(0[0-7]*)|([1-9][0-9]*)")
_IPV4_HEX_LAST_PART_RE = re.compile(r"0[xX][0-9a-fA-F]*")
_IPV4_LAST_CHARS = frozenset("0123456789abcdefxABCDEFX.")


def _ipv4_number(part: str) -> int | None:
    match = _IPV4_NUMBER_RE.fullmatch(part)
    if match is None:
        return None
    _, hex_digits, octal, decimal = match.groups()
    if hex_digits is not None:
        return int(hex_digits or "0", 16)
    if octal is not None:
        return int(octal, 8)
    return int(decimal)


@functools.lru_cache
def _ipv4_host(host: str) -> str:
    """Return *host*, the ASCII host of a special URL, serialized as an IPv4
    address if it ends in a number, e.g. "0x7f.1" as "127.0.0.1".

    Browsers and getaddrinfo() read such a host as an address, so leaving it
    as written would report a host other than the one connected to. Raises
    ValueError if it ends in a number but is not a valid IPv4 address.
    """
    # Most hosts end in a letter that no number ends in.
    if host[-1:] not in _IPV4_LAST_CHARS:
        return host
    # https://url.spec.whatwg.org/#ends-in-a-number-checker
    parts = host.split(".")
    if parts[-1] == "" and len(parts) > 1:
        parts.pop()
    last = parts[-1]
    if not (
        (last.isascii() and last.isdigit()) or _IPV4_HEX_LAST_PART_RE.fullmatch(last)
    ):
        return host
    # https://url.spec.whatwg.org/#concept-ipv4-parser
    if len(parts) > 4:
        raise ValueError(f"{host!r} is not a valid IPv4 address")
    numbers = []
    for part in parts:
        number = _ipv4_number(part)
        if number is None:
            raise ValueError(f"{host!r} is not a valid IPv4 address")
        numbers.append(number)
    if any(number > 255 for number in numbers[:-1]) or numbers[-1] >= 256 ** (
        5 - len(numbers)
    ):
        raise ValueError(f"{host!r} is not a valid IPv4 address")
    address = numbers[-1]
    for i, number in enumerate(numbers[:-1]):
        address += number * 256 ** (3 - i)
    return str(ipaddress.IPv4Address(address))


@functools.lru_cache
def _nfkc_netloc(netloc: str) -> tuple[str, str]:
    cleaned = netloc.translate(_NETLOC_STRIP_CHARS)
    normalized = unicodedata.normalize("NFKC", cleaned)
    return cleaned, normalized
