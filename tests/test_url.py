from __future__ import annotations

import os
from inspect import isclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import (
    parse_qs,
    parse_qsl,
    quote,
    quote_plus,
    unquote_to_bytes,
    urlparse,
    urlsplit,
    urlunparse,
    urlunsplit,
)

import pytest
from hypothesis import example, given, strategies as st
from hypothesis.provisional import urls as hyp_urls

from w3lib import _url
from w3lib._infra import (
    _ASCII_ALPHA,
    _ASCII_ALPHANUMERIC,
    _ASCII_TAB_OR_NEWLINE,
    _C0_CONTROL_OR_SPACE,
)
from w3lib._url import (
    _SPECIAL_SCHEMES,
    _parse_qs,
    _parse_qsl,
    _quote,
    _quote_into,
    _split_params,
    _unquote,
    _unquote_plus,
    _urlencode,
    _urlparse,
    _urlsplit,
    _urlunparse,
    _urlunsplit,
)
from w3lib.url import (
    _normalize_ipv6_host,
    _remove_dot_segments,
    _urljoin,
    add_http_if_no_scheme,
    add_or_replace_parameter,
    add_or_replace_parameters,
    any_to_uri,
    canonicalize_url,
    file_uri_to_path,
    is_url,
    parse_data_uri,
    parse_qsl_to_bytes,
    parse_url,
    path_to_file_uri,
    safe_download_url,
    safe_url_string,
    url_query_cleaner,
    url_query_parameter,
)

if TYPE_CHECKING:
    from collections.abc import Callable

# Test cases for URL-to-safe-URL conversions with a URL and an encoding as
# input parameters.
#
# (encoding, input URL, output URL or exception)
SAFE_URL_ENCODING_CASES: list[tuple[str | None, str | bytes, str | type[Exception]]] = [
    (None, "", ValueError),
    (None, "https://example.com", "https://example.com/"),
    (None, "https://example.com/©", "https://example.com/%C2%A9"),
    # Paths are always UTF-8-encoded.
    ("iso-8859-1", "https://example.com/©", "https://example.com/%C2%A9"),
    # Queries are UTF-8-encoded if the scheme is not special, ws or wss.
    ("iso-8859-1", "a://example.com?©", "a://example.com?%C2%A9"),
    *(
        ("iso-8859-1", f"{scheme}://example.com?©", f"{scheme}://example.com/?%C2%A9")
        for scheme in ("ws", "wss")
    ),
    *(
        ("iso-8859-1", f"{scheme}://example.com?©", f"{scheme}://example.com/?%A9")
        for scheme in _SPECIAL_SCHEMES
        if scheme not in {"ws", "wss"}
    ),
    # Fragments are always UTF-8-encoded.
    ("iso-8859-1", "https://example.com#©", "https://example.com#%C2%A9"),
]

INVALID_SCHEME_FOLLOW_UPS = "".join(
    chr(value)
    for value in range(0x81)
    if (
        chr(value) not in _ASCII_ALPHANUMERIC
        and chr(value) not in "+-."
        and chr(value) not in _C0_CONTROL_OR_SPACE  # stripped
        and chr(value) != ":"  # separator
    )
)

SAFE_URL_URL_INVALID_SCHEME_CASES = tuple(
    (f"{scheme}://example.com", ValueError)
    for scheme in (
        # A scheme is required.
        "",
        # The first scheme letter must be an ASCII alpha.
        # Note: 0x80 is included below to also test non-ASCII example.
        *(
            chr(value)
            for value in range(0x81)
            if (
                chr(value) not in _ASCII_ALPHA
                and chr(value) not in _C0_CONTROL_OR_SPACE  # stripped
                and chr(value) != ":"  # separator
            )
        ),
        # The follow-up scheme letters can also be ASCII numbers, plus, hyphen,
        # or period.
        f"a{INVALID_SCHEME_FOLLOW_UPS}",
    )
)

SCHEME_NON_FIRST = _ASCII_ALPHANUMERIC + "+-."

# Username and password characters that do not need escaping.
# Removed for RFC 2396 and RFC 3986: %
# Removed for the URL living standard: :;=
USERINFO_SAFE = _ASCII_ALPHANUMERIC + "-_.!~*'()" + "&+$,"
USERNAME_TO_ENCODE = "".join(
    chr(value)
    for value in range(0x80)
    if (
        chr(value) not in _C0_CONTROL_OR_SPACE
        and chr(value) not in USERINFO_SAFE
        and chr(value) not in ":/?#\\[]"
    )
)
USERNAME_ENCODED = "".join(f"%{ord(char):02X}" for char in USERNAME_TO_ENCODE)
PASSWORD_TO_ENCODE = USERNAME_TO_ENCODE + ":"
PASSWORD_ENCODED = "".join(f"%{ord(char):02X}" for char in PASSWORD_TO_ENCODE)

# Path characters that do not need escaping.
# Removed for RFC 2396 and RFC 3986: %[\]^|
PATH_SAFE = _ASCII_ALPHANUMERIC + "-_.!~*'()" + ":@&=+$," + "/" + ";"
PATH_TO_ENCODE = "".join(
    chr(value)
    for value in range(0x80)
    if (
        chr(value) not in _C0_CONTROL_OR_SPACE
        and chr(value) not in PATH_SAFE
        and chr(value) not in "?#\\"
    )
)
PATH_ENCODED = "".join(f"%{ord(char):02X}" for char in PATH_TO_ENCODE)

# Query characters that do not need escaping.
# Removed for RFC 2396 and RFC 3986: %[\]^`{|}
# Removed for the URL living standard: ' (special)
QUERY_SAFE = _ASCII_ALPHANUMERIC + "-_.!~*'()" + ":@&=+$," + "/" + ";" + "?"
QUERY_TO_ENCODE = "".join(
    chr(value)
    for value in range(0x80)
    if (
        chr(value) not in _C0_CONTROL_OR_SPACE
        and chr(value) not in QUERY_SAFE
        and chr(value) != "#"
    )
)
QUERY_ENCODED = "".join(f"%{ord(char):02X}" for char in QUERY_TO_ENCODE)
SPECIAL_QUERY_SAFE = QUERY_SAFE.replace("'", "")
SPECIAL_QUERY_TO_ENCODE = "".join(
    chr(value)
    for value in range(0x80)
    if (
        chr(value) not in _C0_CONTROL_OR_SPACE
        and chr(value) not in SPECIAL_QUERY_SAFE
        and chr(value) != "#"
    )
)
SPECIAL_QUERY_ENCODED = "".join(f"%{ord(char):02X}" for char in SPECIAL_QUERY_TO_ENCODE)

# Fragment characters that do not need escaping.
# Removed for RFC 2396 and RFC 3986: #%[\\]^{|}
FRAGMENT_SAFE = _ASCII_ALPHANUMERIC + "-_.!~*'()" + ":@&=+$," + "/" + ";" + "?"
FRAGMENT_TO_ENCODE = "".join(
    chr(value)
    for value in range(0x80)
    if (chr(value) not in _C0_CONTROL_OR_SPACE and chr(value) not in FRAGMENT_SAFE)
)
FRAGMENT_ENCODED = "".join(f"%{ord(char):02X}" for char in FRAGMENT_TO_ENCODE)


# Test cases for URL-to-safe-URL conversions with only a URL as input parameter
# (i.e. no encoding or base URL).
#
# (input URL, output URL or exception)
SAFE_URL_URL_CASES = (
    # Invalid input type
    (1, Exception),
    (object(), Exception),
    # Empty string
    ("", ValueError),
    # Remove any leading and trailing C0 control or space from input.
    *(
        (f"{char}https://example.com{char}", "https://example.com/")
        for char in _C0_CONTROL_OR_SPACE
        if char not in _ASCII_TAB_OR_NEWLINE
    ),
    # Remove all ASCII tab or newline from input.
    (
        (
            f"{_ASCII_TAB_OR_NEWLINE}h{_ASCII_TAB_OR_NEWLINE}ttps"
            f"{_ASCII_TAB_OR_NEWLINE}:{_ASCII_TAB_OR_NEWLINE}/"
            f"{_ASCII_TAB_OR_NEWLINE}/{_ASCII_TAB_OR_NEWLINE}a"
            f"{_ASCII_TAB_OR_NEWLINE}b{_ASCII_TAB_OR_NEWLINE}:"
            f"{_ASCII_TAB_OR_NEWLINE}a{_ASCII_TAB_OR_NEWLINE}b"
            f"{_ASCII_TAB_OR_NEWLINE}@{_ASCII_TAB_OR_NEWLINE}exam"
            f"{_ASCII_TAB_OR_NEWLINE}ple.com{_ASCII_TAB_OR_NEWLINE}:"
            f"{_ASCII_TAB_OR_NEWLINE}1{_ASCII_TAB_OR_NEWLINE}2"
            f"{_ASCII_TAB_OR_NEWLINE}/{_ASCII_TAB_OR_NEWLINE}a"
            f"{_ASCII_TAB_OR_NEWLINE}b{_ASCII_TAB_OR_NEWLINE}?"
            f"{_ASCII_TAB_OR_NEWLINE}a{_ASCII_TAB_OR_NEWLINE}b"
            f"{_ASCII_TAB_OR_NEWLINE}#{_ASCII_TAB_OR_NEWLINE}a"
            f"{_ASCII_TAB_OR_NEWLINE}b{_ASCII_TAB_OR_NEWLINE}"
        ),
        "https://ab:ab@example.com:12/ab?ab#ab",
    ),
    # Scheme
    (f"{_ASCII_ALPHA}://example.com", f"{_ASCII_ALPHA.lower()}://example.com"),
    (
        f"a{SCHEME_NON_FIRST}://example.com",
        f"a{SCHEME_NON_FIRST.lower()}://example.com",
    ),
    *SAFE_URL_URL_INVALID_SCHEME_CASES,
    # Authority
    ("https://a@example.com", "https://a@example.com/"),
    ("https://a:@example.com", "https://a:@example.com/"),
    ("https://:a@example.com", "https://:a@example.com/"),
    ("https://a:a@example.com", "https://a:a@example.com/"),
    ("https://a%3A@example.com", "https://a%3A@example.com/"),
    (
        f"https://{USERINFO_SAFE}:{USERINFO_SAFE}@example.com",
        f"https://{USERINFO_SAFE}:{USERINFO_SAFE}@example.com/",
    ),
    (
        f"https://{USERNAME_TO_ENCODE}:{PASSWORD_TO_ENCODE}@example.com",
        f"https://{USERNAME_ENCODED}:{PASSWORD_ENCODED}@example.com/",
    ),
    ("https://@\\example.com", ValueError),
    ("http://:/evil.example/", ValueError),
    ("https://:443/evil.example/", ValueError),
    ("ws://:80/evil.example/", ValueError),
    ("http://@/evil.example/", ValueError),
    ("http://user:pass@:8080/", ValueError),
    ("file://:/etc/passwd", ValueError),
    ("file:///etc/passwd", "file:///etc/passwd"),
    # "\" ends the authority of a special-scheme URL, so a "\" before "@" is
    # not a userinfo separator: the host is what precedes the "\".
    ("https://evil.com\\@good.com/", "https://evil.com/@good.com/"),
    ("https://good.com\\@evil.com/", "https://good.com/@evil.com/"),
    ("https://\x80:\x80@example.com", "https://%C2%80:%C2%80@example.com/"),
    # Host
    ("https://example.com", "https://example.com/"),
    ("https://.example", "https://.example/"),
    ("https://\x80.example", ValueError),
    ("https://%80.example", ValueError),
    # The 4 cases below test before and after crossing DNS length limits on
    # domain name labels (63 characters) and the domain name as a whole (253
    # characters). However, all cases are expected to pass because the URL
    # living standard does not require domain names to be within these limits.
    (f"https://{'a' * 63}.example", f"https://{'a' * 63}.example/"),
    (f"https://{'a' * 64}.example", f"https://{'a' * 64}.example/"),
    (
        f"https://{'a' * 63}.{'a' * 63}.{'a' * 63}.{'a' * 53}.example",
        f"https://{'a' * 63}.{'a' * 63}.{'a' * 63}.{'a' * 53}.example/",
    ),
    (
        f"https://{'a' * 63}.{'a' * 63}.{'a' * 63}.{'a' * 54}.example",
        f"https://{'a' * 63}.{'a' * 63}.{'a' * 63}.{'a' * 54}.example/",
    ),
    ("https://ñ.example", "https://xn--ida.example/"),
    # The deviation characters ß and ς are kept, as browsers do, instead of
    # being mapped to ss and σ, which would make a different domain.
    ("https://straße.de/", "https://xn--strae-oqa.de/"),
    ("https://STRASSE.de/", "https://strasse.de/"),
    ("https://STRAẞE.de/", "https://xn--strae-oqa.de/"),
    ("https://stra%C3%9Fe.de/", "https://xn--strae-oqa.de/"),
    ("https://user@straße.de:8080/", "https://user@xn--strae-oqa.de:8080/"),
    ("https://www.straße.de./", "https://www.xn--strae-oqa.de./"),
    ("https://www.straße\u3002de/", "https://www.xn--strae-oqa.de/"),
    ("http://ς.example/", "http://xn--3xa.example/"),
    ("http://ας.example/", "http://xn--mxa8a.example/"),
    ("http://ΑΣ.example/", "http://xn--mxa0b.example/"),
    ("http://192.168.0.0", "http://192.168.0.0/"),
    ("http://192.168.0.256", ValueError),
    ("http://192.168.0.0.0", ValueError),
    # A host that ends in a number is an IPv4 address, whose parts may be
    # hexadecimal, octal or fewer than four, as browsers and getaddrinfo()
    # read it.
    ("http://0x7f.1/", "http://127.0.0.1/"),
    ("http://0177.0.0.1/", "http://127.0.0.1/"),
    ("http://127.1/", "http://127.0.0.1/"),
    ("http://2130706433/", "http://127.0.0.1/"),
    ("https://0xc0.0250.01:8080/", "https://192.168.0.1:8080/"),
    ("http://1.2.3.4./", "http://1.2.3.4/"),
    ("http://\uff10\uff38\uff17\uff46.1/", "http://127.0.0.1/"),
    ("http://0x100000000/", ValueError),
    ("http://1.2.3.08/", ValueError),
    ("http://foo.0x4/", ValueError),
    ("http://www.0xyz.example/", "http://www.0xyz.example/"),
    # The host of a special URL is percent-decoded before IDNA and IPv4
    # parsing, and must not then contain a forbidden domain code point.
    ("http://%31%32%37%2e%30%2e%30%2e%31/", "http://127.0.0.1/"),
    ("http://%30x7f.1/", "http://127.0.0.1/"),
    ("http://ex%61mple.COM/", "http://example.com/"),
    ("http://EX%41MPLE.com/", "http://example.com/"),
    ("http://%E4%BE%8B%E3%81%88.jp/", "http://xn--r8jz45g.jp/"),
    ("http://good.example%2F.evil.example/", ValueError),
    ("http://evil.example%40good.example/", ValueError),
    # Also when the host is not ASCII, e.g. with a soft hyphen that IDNA maps
    # to nothing.
    ("http://evil.example%40good.example%C2%AD/", ValueError),
    ("http://127.0.0%3A.1%C2%AD/", ValueError),
    ("http://127.0.0.1%23%C2%AD/", ValueError),
    ("http://example.com%3F%E2%80%8B/", ValueError),
    ("http://ho%25st/", ValueError),
    ("http://a<b/", ValueError),
    ("http://[2a01:5cc0:1:2::4]", "http://[2a01:5cc0:1:2::4]/"),
    ("http://[2a01:5cc0:1:2:3:4]", ValueError),
    ("https://[2402:4e00:40:40::2:3b6]", "https://[2402:4e00:40:40::2:3b6]/"),
    ("https://[2402:4e00:40:40::2:3b6]:443", "https://[2402:4e00:40:40::2:3b6]/"),
    ("http://[::1]", "http://[::1]/"),
    ("http://[::1]:8080/path?q=1", "http://[::1]:8080/path?q=1"),
    # checknetloc, the most of the cases are copied from
    # https://github.com/python/cpython/blob/main/Lib/test/test_urlparse.py
    ("http://[v6a.ip]", ValueError),
    # IPvFuture is not in the URL living standard, and is not a domain name
    ("http://[v1.example.org]/", ValueError),
    ("https://user@[v1.example.org]:8080/", ValueError),
    ("http://[v1.a:b]/", ValueError),
    ("scheme://[v1.a:b]/", ValueError),
    ("http://v1.example.org/", "http://v1.example.org/"),
    ("http://user@v1.example.org:8080/", "http://user@v1.example.org:8080/"),
    ("http://[a]@v1.example.org/", "http://%5Ba%5D@v1.example.org/"),
    # IPv4-in-brackets / invalid host syntax
    ("Scheme://user@[192.0.2.146]/Path?Query", ValueError),
    ("Scheme://user@[important.com:8000]/Path?Query", ValueError),
    ("Scheme://user@[v123r.IP]/Path?Query", ValueError),
    ("Scheme://user@[v12ae]/Path?Query", ValueError),
    ("Scheme://user@[v.IP]/Path?Query", ValueError),
    ("Scheme://user@[v123.]/Path?Query", ValueError),
    ("Scheme://user@[v]/Path?Query", ValueError),
    # invalid IPv6-like malformed forms
    ("Scheme://user@[0439:23af::2309::fae7:1234]/Path?Query", ValueError),
    (
        "Scheme://user@[0439:23af:2309::fae7:1234:2342:438e:192.0.2.146]/Path?Query",
        ValueError,
    ),
    # stray bracket placement / malformed bracketed host
    ("Scheme://user@]v6a.ip[/Path", ValueError),
    ("scheme://prefix.[v6a.ip]", ValueError),
    ("scheme://[v6a.ip].suffix", ValueError),
    ("scheme://prefix.[v6a.ip]/", ValueError),
    ("scheme://[v6a.ip].suffix/", ValueError),
    ("scheme://prefix.[v6a.ip]?", ValueError),
    ("scheme://[v6a.ip].suffix?", ValueError),
    # IPv6 label misuse in DNS-like context
    ("scheme://prefix.[::1]", ValueError),
    ("scheme://[::1].suffix", ValueError),
    ("scheme://prefix.[::1]/", ValueError),
    ("scheme://[::1].suffix/", ValueError),
    ("scheme://prefix.[::1]?", ValueError),
    ("scheme://[::1].suffix?", ValueError),
    # invalid port-like suffixes on IPv6-ish host context
    ("scheme://prefix.[::1]:a", ValueError),
    ("scheme://[::1].suffix:a", ValueError),
    ("scheme://prefix.[::1]:a1", ValueError),
    ("scheme://[::1].suffix:a1", ValueError),
    ("scheme://prefix.[::1]:1a", ValueError),
    ("scheme://[::1].suffix:1a", ValueError),
    ("scheme://prefix.[::1]:", ValueError),
    ("scheme://[::1].suffix:/", ValueError),
    ("scheme://prefix.[::1]:?", ValueError),
    # userinfo with invalid host embedding
    ("scheme://user@prefix.[v6a.ip]", ValueError),
    ("scheme://user@[v6a.ip].suffix", ValueError),
    # brackets confined to the userinfo, leaving a plain host
    ("scheme://us[er]@example.com", "scheme://us%5Ber%5D@example.com"),
    ("scheme://us[er]@[::1]", "scheme://us%5Ber%5D@[::1]"),
    ("https://us[er]@example.com", "https://us%5Ber%5D@example.com/"),
    ("https://us[er]@example.com:8080/", "https://us%5Ber%5D@example.com:8080/"),
    ("https://us[er]:pa[ss]@example.com", "https://us%5Ber%5D:pa%5Bss%5D@example.com/"),
    ("https://[::1]@example.com", "https://%5B:%3A1%5D@example.com/"),
    ("https://us[er]@[::1]:8080", "https://us%5Ber%5D@[::1]:8080/"),
    ("//us[er]@example.com", "//us%5Ber%5D@example.com"),
    ("//u[s@ex]ample.com", ValueError),
    # unmatched / broken bracket structures
    ("scheme://[v6a.ip", ValueError),
    ("scheme://v6a.ip]", ValueError),
    ("scheme://]v6a.ip[", ValueError),
    ("scheme://]v6a.ip", ValueError),
    ("scheme://v6a.ip[", ValueError),
    # dot/bracket mixed malformed host patterns
    ("scheme://prefix.[v6a.ip", ValueError),
    ("scheme://v6a.ip].suffix", ValueError),
    ("scheme://prefix]v6a.ip[suffix", ValueError),
    ("scheme://prefix]v6a.ip", ValueError),
    ("scheme://v6a.ip[suffix", ValueError),
    # Port
    ("https://example.com:", "https://example.com/"),
    ("https://example.com:1", "https://example.com:1/"),
    ("https://example.com:443", "https://example.com/"),
    ("https://example.com:bad_port", ValueError),
    ("https://example.com:-1", ValueError),
    ("https://example.com:66000", ValueError),
    ("https://example.com:8_0", ValueError),
    ("https://example.com:+80", ValueError),
    ("https://example.com:٨٠", ValueError),
    # Path
    ("https://example.com/", "https://example.com/"),
    ("https://example.com/a", "https://example.com/a"),
    ("https://example.com\\a", "https://example.com/a"),
    ("https://example.com/a\\b", "https://example.com/a/b"),
    # "\" is only converted to "/" before the query/fragment; inside them it
    # is percent-encoded as usual.
    ("https://example.com\\a?b\\c", "https://example.com/a?b%5Cc"),
    ("https://example.com\\a#b\\c", "https://example.com/a#b%5Cc"),
    ("https://example.com\\a?b\\c#d\\e", "https://example.com/a?b%5Cc#d%5Ce"),
    ("https://example.com\\a#b?c\\d", "https://example.com/a#b?c%5Cd"),
    (
        f"https://example.com/{PATH_SAFE}",
        f"https://example.com/{PATH_SAFE}",
    ),
    (
        f"https://example.com/{PATH_TO_ENCODE}",
        f"https://example.com/{PATH_ENCODED}",
    ),
    ("https://example.com/ñ", "https://example.com/%C3%B1"),
    ("https://example.com/ñ%C3%B1", "https://example.com/%C3%B1%C3%B1"),
    # safe unquoted
    ("https://example.com/%3F", "https://example.com/%3F"),
    ("https://example.com/%23", "https://example.com/%23"),
    # Query
    ("https://example.com?", "https://example.com/?"),
    ("https://example.com/?", "https://example.com/?"),
    ("https://example.com?a", "https://example.com/?a"),
    ("https://example.com?a=", "https://example.com/?a="),
    ("https://example.com?a=b", "https://example.com/?a=b"),
    (
        f"a://example.com?{QUERY_SAFE}",
        f"a://example.com?{QUERY_SAFE}",
    ),
    (
        f"a://example.com?{QUERY_TO_ENCODE}",
        f"a://example.com?{QUERY_ENCODED}",
    ),
    *(
        (
            f"{scheme}://example.com?{SPECIAL_QUERY_SAFE}",
            f"{scheme}://example.com/?{SPECIAL_QUERY_SAFE}",
        )
        for scheme in _SPECIAL_SCHEMES
    ),
    *(
        (
            f"{scheme}://example.com?{SPECIAL_QUERY_TO_ENCODE}",
            f"{scheme}://example.com/?{SPECIAL_QUERY_ENCODED}",
        )
        for scheme in _SPECIAL_SCHEMES
    ),
    ("https://example.com?ñ", "https://example.com/?%C3%B1"),
    ("https://example.com?ñ%C3%B1", "https://example.com/?%C3%B1%C3%B1"),
    # Fragment
    ("https://example.com#", "https://example.com/#"),
    ("https://example.com/#", "https://example.com/#"),
    ("https://example.com?#", "https://example.com/?#"),
    ("https://example.com/?#", "https://example.com/?#"),
    ("https://example.com#a", "https://example.com/#a"),
    (
        f"a://example.com#{FRAGMENT_SAFE}",
        f"a://example.com#{FRAGMENT_SAFE}",
    ),
    (
        f"a://example.com#{FRAGMENT_TO_ENCODE}",
        f"a://example.com#{FRAGMENT_ENCODED}",
    ),
    ("https://example.com#ñ", "https://example.com/#%C3%B1"),
    ("https://example.com#ñ%C3%B1", "https://example.com/#%C3%B1%C3%B1"),
    # All fields, UTF-8 wherever possible.
    (
        "https://ñ:ñ@ñ.example:1/ñ?ñ#ñ",
        "https://%C3%B1:%C3%B1@xn--ida.example:1/%C3%B1?%C3%B1#%C3%B1",
    ),
    # invalid characters after NFKC normalisation
    ("https://example\uff1a80.com", ValueError),
    ("https://example\uff03.com", ValueError),
    ("https://example\uff1f.com", ValueError),
    ("https://example\uff20.com", ValueError),
    # "\" ends the authority of a special-scheme URL, and both of these
    # normalise to "\" under NFKC, so they must be rejected like the others.
    ("https://evil.com\uff3c.example.com", ValueError),
    ("https://evil.com\ufe68.example.com", ValueError),
    # changed after NFKC normalisation
    ("https://examplｅ.com", "https://example.com/"),
    # "[" and "]" outside the authority are ordinary characters and must not
    # be treated as IPv6 host delimiters.
    ("https://example.com/[x]", "https://example.com/%5Bx%5D"),
    ("https://example.com/a]b", "https://example.com/a%5Db"),
    ("http://example.com/search?tags[]=a", "http://example.com/search?tags%5B%5D=a"),
    ("https://example.com/a#f[1]", "https://example.com/a#f%5B1%5D"),
    ("http://[::1]:8080/p?q=[1]", "http://[::1]:8080/p?q=%5B1%5D"),
    # A non-special URL with an empty host keeps a path starting with "//".
    ("sc:///..//x", "sc:////x"),
    # Special schemes other than file skip any number of "/" and "\" before
    # the host.
    ("https:example.com/a", "https://example.com/a"),
    ("https:/example.com/a", "https://example.com/a"),
    ("https:///example.com/a", "https://example.com/a"),
    ("https:/\\/\\example.com/a", "https://example.com/a"),
    ("HTTPS:example.com?a#b", "https://example.com/?a#b"),
    ("http:user:pass@example.com:81/", "http://user:pass@example.com:81/"),
)


def _test_safe_url_func(
    url: str | bytes,
    *,
    encoding: str | None = None,
    output: str | type[Exception],
    func: Callable[..., str],
) -> None:
    kwargs = {}
    if encoding is not None:
        kwargs["encoding"] = encoding
    if isclass(output) and issubclass(output, Exception):
        with pytest.raises(output):
            func(url, **kwargs)
        return
    actual = func(url, **kwargs)
    assert actual == output
    assert func(actual, **kwargs) == output  # Idempotency


def _test_safe_url_string(
    url: str | bytes,
    *,
    encoding: str | None = None,
    output: str | type[Exception],
) -> None:
    return _test_safe_url_func(
        url,
        encoding=encoding,
        output=output,
        func=safe_url_string,
    )


KNOWN_SAFE_URL_STRING_ENCODING_ISSUES = {
    (None, ""),  # Invalid URL
    # UTF-8 encoding is not enforced in non-special URLs, or in URLs with the
    # ws or wss schemas.
    ("iso-8859-1", "a://example.com?\xa9"),
    ("iso-8859-1", "ws://example.com?\xa9"),
    ("iso-8859-1", "wss://example.com?\xa9"),
    # UTF-8 encoding is not enforced on the fragment.
    ("iso-8859-1", "https://example.com#\xa9"),
}


@pytest.mark.parametrize(
    ("encoding", "url", "output"),
    [
        (
            case
            if case[:2] not in KNOWN_SAFE_URL_STRING_ENCODING_ISSUES
            else pytest.param(*case, marks=pytest.mark.xfail(strict=True))
        )
        for case in SAFE_URL_ENCODING_CASES
    ],
)
def test_safe_url_string_encoding(
    encoding: str | None, url: str | bytes, output: str | type[Exception]
) -> None:
    _test_safe_url_string(url, encoding=encoding, output=output)


KNOWN_SAFE_URL_STRING_URL_ISSUES = {
    "",  # Invalid URL
    *(case[0] for case in SAFE_URL_URL_INVALID_SCHEME_CASES),
    # Userinfo characters that the URL living standard requires escaping (:;=)
    # are not escaped.
    "https://\x80.example",  # Invalid domain name (non-visible character)
    # Some path characters that RFC 2396 and RFC 3986 require escaping (%)
    # are not escaped.
    f"https://example.com/{PATH_TO_ENCODE}",
    # ? is removed
    "https://example.com?",
    "https://example.com/?",
    # Some query characters that RFC 2396 and RFC 3986 require escaping (%)
    # are not escaped.
    f"a://example.com?{QUERY_TO_ENCODE}",
    # Some special query characters that RFC 2396 and RFC 3986 require escaping
    # (%) are not escaped.
    *(
        f"{scheme}://example.com?{SPECIAL_QUERY_TO_ENCODE}"
        for scheme in _SPECIAL_SCHEMES
    ),
    # ? and # are removed
    "https://example.com#",
    "https://example.com/#",
    "https://example.com?#",
    "https://example.com/?#",
    # Some fragment characters that RFC 2396 and RFC 3986 require escaping
    # (%) are not escaped.
    f"a://example.com#{FRAGMENT_TO_ENCODE}",
}


@pytest.mark.parametrize(
    ("url", "output"),
    [
        (
            case
            if case[0] not in KNOWN_SAFE_URL_STRING_URL_ISSUES
            else pytest.param(*case, marks=pytest.mark.xfail(strict=True))
        )
        for case in SAFE_URL_URL_CASES
    ],
)
def test_safe_url_string_url(url: str | bytes, output: str | type[Exception]) -> None:
    _test_safe_url_string(url, output=output)


class TestUrl:
    def test_safe_url_string(self):
        # Motoko Kusanagi (Cyborg from Ghost in the Shell)
        motoko = "\u8349\u8599 \u7d20\u5b50"
        # note the %20 for space
        assert safe_url_string(motoko) == "%E8%8D%89%E8%96%99%20%E7%B4%A0%E5%AD%90"
        assert safe_url_string(motoko) == safe_url_string(safe_url_string(motoko))
        # copyright symbol
        assert safe_url_string("©") == "%C2%A9"
        # page-encoding does not affect URL path
        assert safe_url_string("©", "iso-8859-1") == "%C2%A9"
        # path_encoding does
        assert safe_url_string("©", path_encoding="iso-8859-1") == "%A9"
        assert safe_url_string("http://www.example.org/") == "http://www.example.org/"

        alessi = "/ecommerce/oggetto/Te \xf2/tea-strainer/1273"

        assert (
            safe_url_string(alessi)
            == "/ecommerce/oggetto/Te%20%C3%B2/tea-strainer/1273"
        )

        assert (
            safe_url_string(
                "http://www.example.com/test?p(29)url(http://www.another.net/page)"
            )
            == "http://www.example.com/test?p(29)url(http://www.another.net/page)"
        )
        assert (
            safe_url_string(
                "http://www.example.com/Brochures_&_Paint_Cards&PageSize=200"
            )
            == "http://www.example.com/Brochures_&_Paint_Cards&PageSize=200"
        )

        # page-encoding does not affect URL path
        # we still end up UTF-8 encoding characters before percent-escaping
        safeurl = safe_url_string("http://www.example.com/£")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%A3"

        safeurl = safe_url_string("http://www.example.com/£", encoding="utf-8")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%A3"

        safeurl = safe_url_string("http://www.example.com/£", encoding="latin-1")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%A3"

        safeurl = safe_url_string("http://www.example.com/£", path_encoding="latin-1")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%A3"

        assert isinstance(safe_url_string(b"http://example.com/"), str)

    def test_safe_url_string_remove_ascii_tab_and_newlines(self):
        assert (
            safe_url_string("http://example.com/test\n.html")
            == "http://example.com/test.html"
        )
        assert (
            safe_url_string("http://example.com/test\t.html")
            == "http://example.com/test.html"
        )
        assert (
            safe_url_string("http://example.com/test\r.html")
            == "http://example.com/test.html"
        )
        assert (
            safe_url_string("http://example.com/test\r.html\n")
            == "http://example.com/test.html"
        )
        assert (
            safe_url_string("http://example.com/test\r\n.html\t")
            == "http://example.com/test.html"
        )
        assert (
            safe_url_string("http://example.com/test\a\n.html")
            == "http://example.com/test%07.html"
        )

    def test_safe_url_string_quote_path(self):
        safeurl = safe_url_string('http://google.com/"hello"', quote_path=True)
        assert safeurl == "http://google.com/%22hello%22"

        safeurl = safe_url_string('http://google.com/"hello"', quote_path=False)
        assert safeurl == 'http://google.com/"hello"'

        safeurl = safe_url_string('http://google.com/"hello"')
        assert safeurl == "http://google.com/%22hello%22"

    def test_safe_url_string_with_query(self):
        safeurl = safe_url_string("http://www.example.com/£?unit=µ")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%A3?unit=%C2%B5"

        safeurl = safe_url_string("http://www.example.com/£?unit=µ", encoding="utf-8")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%A3?unit=%C2%B5"

        safeurl = safe_url_string("http://www.example.com/£?unit=µ", encoding="latin-1")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%A3?unit=%B5"

        safeurl = safe_url_string(
            "http://www.example.com/£?unit=µ", path_encoding="latin-1"
        )
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%A3?unit=%C2%B5"

        safeurl = safe_url_string(
            "http://www.example.com/£?unit=µ",
            encoding="latin-1",
            path_encoding="latin-1",
        )
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%A3?unit=%B5"

    def test_safe_url_string_misc(self):
        # mixing Unicode and percent-escaped sequences
        safeurl = safe_url_string("http://www.example.com/£?unit=%C2%B5")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%A3?unit=%C2%B5"

        safeurl = safe_url_string("http://www.example.com/%C2%A3?unit=µ")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%A3?unit=%C2%B5"

    def test_safe_url_string_invalid_scheme(self):
        # A scheme must start with a letter (RFC 3986); a leading digit or
        # symbol, or an empty scheme, is not a scheme. In particular an empty
        # scheme must not promote the rest into a scheme-relative URL, which
        # would expose an attacker-controlled host.
        assert safe_url_string("://evil.com/path") == "://evil.com/path"
        assert safe_url_string("1x://evil.com/path") == "1x://evil.com/path"
        assert safe_url_string("+x://evil.com/path") == "+x://evil.com/path"

    def test_safe_url_string_unclosed_bracket(self):
        for url in (
            "http://[::1",
            "http://[::1/p]",
            "http://[::1?q=[a]",
            "http://[::1#f]",
        ):
            with pytest.raises(ValueError, match="Invalid IPv6 URL"):
                safe_url_string(url)

    def test_safe_url_string_bytes_input(self):
        safeurl = safe_url_string(b"http://www.example.com/")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/"

        # bytes input is assumed to be UTF-8
        safeurl = safe_url_string(b"http://www.example.com/\xc2\xb5")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%B5"

        # page-encoding encoded bytes still end up as UTF-8 sequences in path
        safeurl = safe_url_string(b"http://www.example.com/\xb5", encoding="latin1")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%B5"

        safeurl = safe_url_string(
            b"http://www.example.com/\xa3?unit=\xb5", encoding="latin1"
        )
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%C2%A3?unit=%B5"

    def test_safe_url_string_bytes_input_nonutf8(self):
        # latin1
        safeurl = safe_url_string(b"http://www.example.com/\xa3?unit=\xb5")
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/%A3?unit=%B5"

        # cp1251
        # >>> 'Россия'.encode('cp1251')
        # '\xd0\xee\xf1\xf1\xe8\xff'
        safeurl = safe_url_string(
            b"http://www.example.com/country/\xd0\xee\xf1\xf1\xe8\xff"
        )
        assert isinstance(safeurl, str)
        assert safeurl == "http://www.example.com/country/%D0%EE%F1%F1%E8%FF"

    def test_safe_url_idna(self):
        # adapted from:
        # https://ssl.icu-project.org/icu-bin/idnbrowser
        # http://unicode.org/faq/idn.html
        # + various others
        websites = (
            (
                "http://www.färgbolaget.nu/färgbolaget",
                "http://www.xn--frgbolaget-q5a.nu/f%C3%A4rgbolaget",
            ),
            (
                "http://www.räksmörgås.se/?räksmörgås=yes",
                "http://www.xn--rksmrgs-5wao1o.se/?r%C3%A4ksm%C3%B6rg%C3%A5s=yes",
            ),
            (
                "http://www.brændendekærlighed.com/brændende/kærlighed",
                "http://www.xn--brndendekrlighed-vobh.com/br%C3%A6ndende/k%C3%A6rlighed",
            ),
            ("http://www.예비교사.com", "http://www.xn--9d0bm53a3xbzui.com/"),
            ("http://理容ナカムラ.com", "http://xn--lck1c3crb1723bpq4a.com/"),
            ("http://あーるいん.com", "http://xn--l8je6s7a45b.com/"),
            # --- real websites ---
            # in practice, this redirect (301) to http://www.buecher.de/?q=b%C3%BCcher
            (
                "http://www.bücher.de/?q=bücher",
                "http://www.xn--bcher-kva.de/?q=b%C3%BCcher",
            ),
            # Japanese
            (
                "http://はじめよう.みんな/?query=サ&maxResults=5",
                "http://xn--p8j9a0d9c9a.xn--q9jyb4c/?query=%E3%82%B5&maxResults=5",
            ),
            # Russian
            ("http://кто.рф/", "http://xn--j1ail.xn--p1ai/"),
            (
                "http://кто.рф/index.php?domain=Что",
                "http://xn--j1ail.xn--p1ai/index.php?domain=%D0%A7%D1%82%D0%BE",
            ),
            # Korean
            ("http://내도메인.한국/", "http://xn--220b31d95hq8o.xn--3e0b707e/"),
            (
                "http://맨체스터시티축구단.한국/",
                "http://xn--2e0b17htvgtvj9haj53ccob62ni8d.xn--3e0b707e/",
            ),
            # Arabic
            ("http://nic.شبكة", "http://nic.xn--ngbc5azd/"),
            # Chinese
            ("https://www.贷款.在线", "https://www.xn--0kwr83e.xn--3ds443g/"),
            ("https://www2.xn--0kwr83e.在线", "https://www2.xn--0kwr83e.xn--3ds443g/"),
            ("https://www3.贷款.xn--3ds443g", "https://www3.xn--0kwr83e.xn--3ds443g/"),
        )
        for idn_input, safe_result in websites:
            safeurl = safe_url_string(idn_input)
            assert safeurl == safe_result

        # make sure the safe URL is unchanged when made safe a 2nd time
        for _, safe_result in websites:
            safeurl = safe_url_string(safe_result)
            assert safeurl == safe_result

    def test_safe_url_idna_encoding_failure(self):
        # missing DNS label
        assert (
            safe_url_string("http://.éxamplé.com/résumé?q=résumé")
            == "http://.éxamplé.com/r%C3%A9sum%C3%A9?q=r%C3%A9sum%C3%A9"
        )

        # DNS label too long
        assert (
            safe_url_string(f"http://www.{'éxamplé' * 11}.com/résumé?q=résumé")
            == f"http://www.{'éxamplé' * 11}.com/r%C3%A9sum%C3%A9?q=r%C3%A9sum%C3%A9"
        )
        assert safe_url_string(f"http://{'ß' * 64}.de/") == f"http://{'ß' * 64}.de/"
        assert safe_url_string("http://a..straße.de/") == "http://a..straße.de/"

        # the fallback works when a non-UTF-8 page encoding is given
        assert (
            safe_url_string("http://.éxamplé.com/", encoding="latin1")
            == "http://.éxamplé.com/"
        )
        assert (
            safe_url_string("http://.éxamplé.com:80/?q=a", encoding="utf-16-le")
            == "http://.éxamplé.com/?q%00=%00a%00"
        )

    def test_safe_url_port_number(self):
        assert (
            safe_url_string("http://www.example.com:80/résumé?q=résumé")
            == "http://www.example.com/r%C3%A9sum%C3%A9?q=r%C3%A9sum%C3%A9"
        )
        assert (
            safe_url_string("http://www.example.com:/résumé?q=résumé")
            == "http://www.example.com/r%C3%A9sum%C3%A9?q=r%C3%A9sum%C3%A9"
        )

    def test_safe_url_string_preserve_nonfragment_hash(self):
        # don't decode `%23` to `#`
        assert (
            safe_url_string("http://www.example.com/path/to/%23/foo/bar")
            == "http://www.example.com/path/to/%23/foo/bar"
        )
        assert (
            safe_url_string("http://www.example.com/path/to/%23/foo/bar#frag")
            == "http://www.example.com/path/to/%23/foo/bar#frag"
        )
        assert (
            safe_url_string(
                "http://www.example.com/path/to/%23/foo/bar?url=http%3A%2F%2Fwww.example.com%2Fpath%2Fto%2F%23%2Fbar%2Ffoo"
            )
            == "http://www.example.com/path/to/%23/foo/bar?url=http%3A%2F%2Fwww.example.com%2Fpath%2Fto%2F%23%2Fbar%2Ffoo"
        )
        assert (
            safe_url_string(
                "http://www.example.com/path/to/%23/foo/bar?url=http%3A%2F%2Fwww.example.com%2F%2Fpath%2Fto%2F%23%2Fbar%2Ffoo#frag"
            )
            == "http://www.example.com/path/to/%23/foo/bar?url=http%3A%2F%2Fwww.example.com%2F%2Fpath%2Fto%2F%23%2Fbar%2Ffoo#frag"
        )

    def test_safe_url_string_encode_idna_domain_with_port(self):
        assert (
            safe_url_string("http://新华网.中国:80")
            == "http://xn--xkrr14bows.xn--fiqs8s/"
        )

    def test_safe_url_string_encode_idna_domain_with_username_password_and_port_number(
        self,
    ):
        assert (
            safe_url_string("ftp://admin:admin@新华网.中国:21")
            == "ftp://admin:admin@xn--xkrr14bows.xn--fiqs8s/"
        )
        assert (
            safe_url_string("http://Åsa:abc123@➡.ws:81/admin")
            == "http://%C3%85sa:abc123@xn--hgi.ws:81/admin"
        )
        assert (
            safe_url_string("http://japão:não@️i❤️.ws:8000/")
            == "http://jap%C3%A3o:n%C3%A3o@xn--i-7iq.ws:8000/"
        )

    def test_safe_url_string_encode_idna_domain_with_username_and_empty_password_and_port_number(
        self,
    ):
        assert (
            safe_url_string("ftp://admin:@新华网.中国:21")
            == "ftp://admin:@xn--xkrr14bows.xn--fiqs8s/"
        )
        assert (
            safe_url_string("ftp://admin@新华网.中国:21")
            == "ftp://admin@xn--xkrr14bows.xn--fiqs8s/"
        )

    def test_safe_url_string_userinfo_unsafe_chars(
        self,
    ):
        assert (
            safe_url_string("ftp://admin:|%@example.com")
            == "ftp://admin:%7C%25@example.com/"
        )

    def test_safe_url_string_user_and_pass_percentage_encoded(self):
        assert (
            safe_url_string("http://%25user:%25pass@host")
            == "http://%25user:%25pass@host/"
        )

        assert (
            safe_url_string("http://%user:%pass@host") == "http://%25user:%25pass@host/"
        )

        assert (
            safe_url_string("http://%26user:%26pass@host") == "http://&user:&pass@host/"
        )

        assert (
            safe_url_string("http://%2525user:%2525pass@host")
            == "http://%2525user:%2525pass@host/"
        )

        assert (
            safe_url_string("http://%2526user:%2526pass@host")
            == "http://%2526user:%2526pass@host/"
        )

        assert (
            safe_url_string("http://%25%26user:%25%26pass@host")
            == "http://%25&user:%25&pass@host/"
        )

    def test_safe_download_url_deprecated(self):
        with pytest.warns(FutureWarning, match="safe_download_url"):
            safe_download_url("http://www.example.org")

    @pytest.mark.filterwarnings("ignore::FutureWarning")
    def test_safe_download_url(self):
        assert safe_download_url("http://www.example.org") == "http://www.example.org/"
        assert (
            safe_download_url("http://www.example.org/../") == "http://www.example.org/"
        )
        assert (
            safe_download_url("http://www.example.org/../../images/../image")
            == "http://www.example.org/image"
        )
        assert (
            safe_download_url("http://www.example.org/dir/")
            == "http://www.example.org/dir/"
        )
        assert (
            safe_download_url(b"http://www.example.org/dir/")
            == "http://www.example.org/dir/"
        )
        assert safe_download_url("foo://example.org") == "foo://example.org"
        assert safe_download_url("foo:?a=b") == "foo:?a=b"

        # trailing slash handling
        assert (
            safe_download_url("http://www.example.org/dir/?a=b")
            == "http://www.example.org/dir/?a=b"
        )
        assert (
            safe_download_url("http://www.example.org/dir?a=b/")
            == "http://www.example.org/dir?a=b/"
        )

        # Encoding related tests
        assert (
            safe_download_url(
                b"http://www.example.org?\xa3",
                encoding="latin-1",
                path_encoding="latin-1",
            )
            == "http://www.example.org/?%A3"
        )
        assert (
            safe_download_url(
                b"http://www.example.org?\xc2\xa3",
                encoding="utf-8",
                path_encoding="utf-8",
            )
            == "http://www.example.org/?%C2%A3"
        )
        assert (
            safe_download_url(
                b"http://www.example.org/\xc2\xa3?\xc2\xa3",
                encoding="utf-8",
                path_encoding="latin-1",
            )
            == "http://www.example.org/%A3?%C2%A3"
        )

    @pytest.mark.filterwarnings("ignore::FutureWarning")
    def test_safe_download_url_encoded_dot_segments(self):
        # "%2e", ".%2e", "%2e." and "%2e%2e" are the percent-encoded forms of
        # the single-dot and double-dot path segments of the URL living
        # standard, resolved by clients like "." and "..".
        assert (
            safe_download_url("http://www.example.org/dir/%2e%2e/secret")
            == "http://www.example.org/secret"
        )
        assert (
            safe_download_url(
                "http://www.example.org/%2E%2E/%2E%2E/images/%2e%2e/image"
            )
            == "http://www.example.org/image"
        )
        assert (
            safe_download_url("http://www.example.org/dir/.%2e/%2e./a/%2e/b")
            == "http://www.example.org/a/b"
        )
        # Segments that merely contain "%2e" are not dot segments.
        assert (
            safe_download_url("http://www.example.org/a%2eb/%2ec/")
            == "http://www.example.org/a%2eb/%2ec/"
        )

    def test_is_url(self):
        assert is_url("http://www.example.org")
        assert is_url("https://www.example.org")
        assert is_url("file:///some/path")
        assert not is_url("foo://bar")
        assert not is_url("foo--bar")

    def test_is_url_scheme_case_insensitive(self):
        assert is_url("HTTP://www.example.org")
        assert is_url("HTTPS://www.example.org")
        assert is_url("Https://www.example.org")
        assert is_url("FILE:///some/path")
        assert not is_url("FOO://bar")

    def test_is_url_requires_delimiter(self):
        assert not is_url("http")
        assert not is_url("https")
        assert not is_url("file")
        assert not is_url("HTTP")
        assert not is_url("HTTPS")
        assert not is_url("FILE")

    def test_add_http_if_no_scheme(self):
        assert add_http_if_no_scheme("www.example.com") == "http://www.example.com"
        assert add_http_if_no_scheme("//www.example.com") == "http://www.example.com"
        assert (
            add_http_if_no_scheme("https://www.example.com")
            == "https://www.example.com"
        )
        assert (
            add_http_if_no_scheme("HTTPS://www.example.com")
            == "HTTPS://www.example.com"
        )

    def test_url_query_parameter(self):
        assert url_query_parameter("product.html?id=200&foo=bar", "id") == "200"
        assert (
            url_query_parameter("product.html?id=200&foo=bar", "notthere", "mydefault")
            == "mydefault"
        )
        assert url_query_parameter("product.html?id=", "id") is None
        assert url_query_parameter("product.html?id=", "id", keep_blank_values=1) == ""
        # only the first one is returned
        assert url_query_parameter("product.html?id=200&id=201&id=202", "id") == "200"
        # query delimiter at index 1 of a short relative URL
        assert url_query_parameter("a?id=200", "id") == "200"
        assert (
            url_query_parameter("product.html?id=200;foo=bar", "id", separator=";")
            == "200"
        )
        # ASCII tab and newlines are removed, like urllib.parse does
        assert url_query_parameter("product.html?id=200\n", "id") == "200"
        assert url_query_parameter("product.html?id=2\t00", "id") == "200"

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            (b"product.html?id=200", "200"),
            (b"product.html?id=", ""),
            (b"product.html?id=caf%C3%A9", "café"),
            ("product.html?id=café".encode(), "café"),
            (b"product.html?other=1&id=200", "200"),
        ],
    )
    def test_url_query_parameter_bytes(self, url: bytes, expected: str) -> None:
        assert url_query_parameter(url, "id", keep_blank_values=True) == expected

    @pytest.mark.parametrize(
        "url",
        [
            "product.html?id=b%a3",
            b"product.html?id=b%a3",
        ],
    )
    def test_url_query_parameter_non_utf8_escape(self, url: str | bytes) -> None:
        # a percent-escape that is not valid UTF-8 decodes to U+FFFD, as with
        # urllib.parse.parse_qs(), instead of raising
        assert url_query_parameter(url, "id") == "b\ufffd"

    @pytest.mark.xfail
    def test_url_query_parameter_2(self):
        """
        This problem was seen several times in the feeds. Sometime affiliate URLs contains
        nested encoded affiliate URL with direct URL as parameters. For example:
        aff_url1 = 'http://www.tkqlhce.com/click-2590032-10294381?url=http%3A%2F%2Fwww.argos.co.uk%2Fwebapp%2Fwcs%2Fstores%2Fservlet%2FArgosCreateReferral%3FstoreId%3D10001%26langId%3D-1%26referrer%3DCOJUN%26params%3Dadref%253DGarden+and+DIY-%3EGarden+furniture-%3EChildren%26%2339%3Bs+garden+furniture%26referredURL%3Dhttp%3A%2F%2Fwww.argos.co.uk%2Fwebapp%2Fwcs%2Fstores%2Fservlet%2FProductDisplay%253FstoreId%253D10001%2526catalogId%253D1500001501%2526productId%253D1500357023%2526langId%253D-1'
        the typical code to extract needed URL from it is:
        aff_url2 = url_query_parameter(aff_url1, 'url')
        after this aff2_url is:
        'http://www.argos.co.uk/webapp/wcs/stores/servlet/ArgosCreateReferral?storeId=10001&langId=-1&referrer=COJUN&params=adref%3DGarden and DIY->Garden furniture->Children&#39;s gardenfurniture&referredURL=http://www.argos.co.uk/webapp/wcs/stores/servlet/ProductDisplay%3FstoreId%3D10001%26catalogId%3D1500001501%26productId%3D1500357023%26langId%3D-1'
        the direct URL extraction is
        url = url_query_parameter(aff_url2, 'referredURL')
        but this will not work, because aff_url2 contains &#39; (comma sign encoded in the feed)
        and the URL extraction will fail, current workaround was made in the spider,
        just a replace for &#39; to %27
        """
        # correct case
        aff_url1 = "http://www.anrdoezrs.net/click-2590032-10294381?url=http%3A%2F%2Fwww.argos.co.uk%2Fwebapp%2Fwcs%2Fstores%2Fservlet%2FArgosCreateReferral%3FstoreId%3D10001%26langId%3D-1%26referrer%3DCOJUN%26params%3Dadref%253DGarden+and+DIY-%3EGarden+furniture-%3EGarden+table+and+chair+sets%26referredURL%3Dhttp%3A%2F%2Fwww.argos.co.uk%2Fwebapp%2Fwcs%2Fstores%2Fservlet%2FProductDisplay%253FstoreId%253D10001%2526catalogId%253D1500001501%2526productId%253D1500357199%2526langId%253D-1"
        aff_url2 = url_query_parameter(aff_url1, "url")
        assert (
            aff_url2
            == "http://www.argos.co.uk/webapp/wcs/stores/servlet/ArgosCreateReferral?storeId=10001&langId=-1&referrer=COJUN&params=adref%3DGarden and DIY->Garden furniture->Garden table and chair sets&referredURL=http://www.argos.co.uk/webapp/wcs/stores/servlet/ProductDisplay%3FstoreId%3D10001%26catalogId%3D1500001501%26productId%3D1500357199%26langId%3D-1"
        )
        assert aff_url2 is not None
        prod_url = url_query_parameter(aff_url2, "referredURL")
        assert (
            prod_url
            == "http://www.argos.co.uk/webapp/wcs/stores/servlet/ProductDisplay?storeId=10001&catalogId=1500001501&productId=1500357199&langId=-1"
        )
        # weird case
        aff_url1 = "http://www.tkqlhce.com/click-2590032-10294381?url=http%3A%2F%2Fwww.argos.co.uk%2Fwebapp%2Fwcs%2Fstores%2Fservlet%2FArgosCreateReferral%3FstoreId%3D10001%26langId%3D-1%26referrer%3DCOJUN%26params%3Dadref%253DGarden+and+DIY-%3EGarden+furniture-%3EChildren%26%2339%3Bs+garden+furniture%26referredURL%3Dhttp%3A%2F%2Fwww.argos.co.uk%2Fwebapp%2Fwcs%2Fstores%2Fservlet%2FProductDisplay%253FstoreId%253D10001%2526catalogId%253D1500001501%2526productId%253D1500357023%2526langId%253D-1"
        aff_url2 = url_query_parameter(aff_url1, "url")
        assert (
            aff_url2
            == "http://www.argos.co.uk/webapp/wcs/stores/servlet/ArgosCreateReferral?storeId=10001&langId=-1&referrer=COJUN&params=adref%3DGarden and DIY->Garden furniture->Children&#39;s garden furniture&referredURL=http://www.argos.co.uk/webapp/wcs/stores/servlet/ProductDisplay%3FstoreId%3D10001%26catalogId%3D1500001501%26productId%3D1500357023%26langId%3D-1"
        )
        assert aff_url2 is not None
        prod_url = url_query_parameter(aff_url2, "referredURL")
        # fails, prod_url is None now
        assert (
            prod_url
            == "http://www.argos.co.uk/webapp/wcs/stores/servlet/ProductDisplay?storeId=10001&catalogId=1500001501&productId=1500357023&langId=-1"
        )

    def test_add_or_replace_parameter(self):
        url = "http://domain/test"
        assert add_or_replace_parameter(url, "arg", "v") == "http://domain/test?arg=v"
        url = "http://domain/test?arg1=v1&arg2=v2&arg3=v3"
        assert (
            add_or_replace_parameter(url, "arg4", "v4")
            == "http://domain/test?arg1=v1&arg2=v2&arg3=v3&arg4=v4"
        )
        assert (
            add_or_replace_parameter(url, "arg3", "nv3")
            == "http://domain/test?arg1=v1&arg2=v2&arg3=nv3"
        )

        assert (
            add_or_replace_parameter(
                "http://domain/moreInfo.asp?prodID=", "prodID", "20"
            )
            == "http://domain/moreInfo.asp?prodID=20"
        )
        url = "http://rmc-offers.co.uk/productlist.asp?BCat=2%2C60&CatID=60"
        assert (
            add_or_replace_parameter(url, "BCat", "newvalue")
            == "http://rmc-offers.co.uk/productlist.asp?BCat=newvalue&CatID=60"
        )
        url = "http://rmc-offers.co.uk/productlist.asp?BCat=2,60&CatID=60"
        assert (
            add_or_replace_parameter(url, "BCat", "newvalue")
            == "http://rmc-offers.co.uk/productlist.asp?BCat=newvalue&CatID=60"
        )
        url = "http://rmc-offers.co.uk/productlist.asp?"
        assert (
            add_or_replace_parameter(url, "BCat", "newvalue")
            == "http://rmc-offers.co.uk/productlist.asp?BCat=newvalue"
        )

        url = "http://example.com/?version=1&pageurl=http%3A%2F%2Fwww.example.com%2Ftest%2F%23fragment%3Dy&param2=value2"
        assert (
            add_or_replace_parameter(url, "version", "2")
            == "http://example.com/?version=2&pageurl=http%3A%2F%2Fwww.example.com%2Ftest%2F%23fragment%3Dy&param2=value2"
        )
        assert (
            add_or_replace_parameter(url, "pageurl", "test")
            == "http://example.com/?version=1&pageurl=test&param2=value2"
        )

        url = "http://domain/test?arg1=v1&arg2=v2&arg1=v3"
        assert (
            add_or_replace_parameter(url, "arg4", "v4")
            == "http://domain/test?arg1=v1&arg2=v2&arg1=v3&arg4=v4"
        )
        assert (
            add_or_replace_parameter(url, "arg1", "v3")
            == "http://domain/test?arg1=v3&arg2=v2"
        )

        # ASCII tab and newlines are removed, like urllib.parse does
        assert (
            add_or_replace_parameter("http://example.com/?a=1\n", "b", "2")
            == "http://example.com/?a=1&b=2"
        )

    @pytest.mark.xfail(reason="https://github.com/scrapy/w3lib/issues/164")
    def test_add_or_replace_parameter_fail(self):
        assert (
            add_or_replace_parameter("http://domain/test?arg1=v1;arg2=v2", "arg1", "v3")
            == "http://domain/test?arg1=v3&arg2=v2"
        )

    def test_add_or_replace_parameter_semicolon(self):
        url = "http://domain/test?arg1=v1;arg2=v2;arg3=v3"
        assert (
            add_or_replace_parameter(url, "arg4", "v4", separator=";")
            == "http://domain/test?arg1=v1;arg2=v2;arg3=v3;arg4=v4"
        )
        assert (
            add_or_replace_parameter(url, "arg3", "nv3", separator=";")
            == "http://domain/test?arg1=v1;arg2=v2;arg3=nv3"
        )

    def test_add_or_replace_parameters(self):
        url = "http://domain/test"
        assert (
            add_or_replace_parameters(url, {"arg": "v"}) == "http://domain/test?arg=v"
        )
        url = "http://domain/test?arg1=v1&arg2=v2&arg3=v3"
        assert (
            add_or_replace_parameters(url, {"arg4": "v4"})
            == "http://domain/test?arg1=v1&arg2=v2&arg3=v3&arg4=v4"
        )
        assert (
            add_or_replace_parameters(url, {"arg4": "v4", "arg3": "v3new"})
            == "http://domain/test?arg1=v1&arg2=v2&arg3=v3new&arg4=v4"
        )
        url = "http://domain/test?arg1=v1&arg2=v2&arg1=v3"
        assert (
            add_or_replace_parameters(url, {"arg4": "v4"})
            == "http://domain/test?arg1=v1&arg2=v2&arg1=v3&arg4=v4"
        )
        assert (
            add_or_replace_parameters(url, {"arg1": "v3"})
            == "http://domain/test?arg1=v3&arg2=v2"
        )

    def test_add_or_replace_parameters_does_not_change_input_param(self):
        url = "http://domain/test?arg=original"
        input_param = {"arg": "value"}
        add_or_replace_parameters(url, input_param)
        assert input_param == {"arg": "value"}

    def test_url_query_cleaner(self):
        assert url_query_cleaner("product.html?") == "product.html"
        assert url_query_cleaner(b"product.html?") == "product.html"
        assert url_query_cleaner("product.html?&") == "product.html"
        assert (
            url_query_cleaner("product.html?id=200&foo=bar&name=wired", ["id"])
            == "product.html?id=200"
        )
        # bytes URLs are decoded
        assert (
            url_query_cleaner(b"product.html?id=200&foo=bar&name=wired", ["id"])
            == "product.html?id=200"
        )
        assert (
            url_query_cleaner("product.html?&id=200&&foo=bar&name=wired", ["id"])
            == "product.html?id=200"
        )
        assert (
            url_query_cleaner("product.html?foo=bar&name=wired", ["id"])
            == "product.html"
        )
        assert (
            url_query_cleaner("product.html?id=200&foo=bar&name=wired", ["id", "name"])
            == "product.html?id=200&name=wired"
        )
        assert (
            url_query_cleaner("product.html?id&other=3&novalue=", ["id"])
            == "product.html?id"
        )
        # default is to remove duplicate keys
        assert (
            url_query_cleaner("product.html?d=1&e=b&d=2&d=3&other=other", ["d"])
            == "product.html?d=1"
        )
        # unique=False disables duplicate keys filtering
        assert (
            url_query_cleaner(
                "product.html?d=1&e=b&d=2&d=3&other=other", ["d"], unique=False
            )
            == "product.html?d=1&d=2&d=3"
        )
        assert (
            url_query_cleaner(
                "product.html?id=200&foo=bar&name=wired#id20", ["id", "foo"]
            )
            == "product.html?id=200&foo=bar"
        )
        assert (
            url_query_cleaner(
                "product.html?id=200&foo=bar&name=wired", ["id"], remove=True
            )
            == "product.html?foo=bar&name=wired"
        )
        assert (
            url_query_cleaner(
                "product.html?id=2&foo=bar&name=wired", ["id", "foo"], remove=True
            )
            == "product.html?name=wired"
        )
        assert (
            url_query_cleaner(
                "product.html?id=2&foo=bar&name=wired", ["id", "footo"], remove=True
            )
            == "product.html?foo=bar&name=wired"
        )
        assert url_query_cleaner("product.html", ["id"], remove=True) == "product.html"
        assert (
            url_query_cleaner("product.html?&", ["id"], remove=True) == "product.html"
        )
        assert (
            url_query_cleaner("product.html?foo=bar&name=wired", "foo")
            == "product.html?foo=bar"
        )
        assert (
            url_query_cleaner("product.html?foo=bar&foobar=wired", "foobar")
            == "product.html?foobar=wired"
        )

    def test_url_query_cleaner_keep_fragments(self):
        assert (
            url_query_cleaner(
                "product.html?id=200&foo=bar&name=wired#foo",
                ["id"],
                keep_fragments=True,
            )
            == "product.html?id=200#foo"
        )
        assert (
            url_query_cleaner(
                "product.html?id=200&foo=bar&name=wired", ["id"], keep_fragments=True
            )
            == "product.html?id=200"
        )
        # no stray "#" when there is no fragment
        assert (
            url_query_cleaner("product.html", ["id"], keep_fragments=True)
            == "product.html"
        )
        assert (
            url_query_cleaner("product.html?", ["id"], keep_fragments=True)
            == "product.html"
        )

    def test_path_to_file_uri(self):
        if os.name == "nt":
            assert (
                path_to_file_uri(r"C:\windows\clock.avi")
                == "file:///C:/windows/clock.avi"
            )
        else:
            assert path_to_file_uri("/some/path.txt") == "file:///some/path.txt"

        fn = "test.txt"
        x = path_to_file_uri(fn)
        assert x.startswith("file:///")
        assert file_uri_to_path(x).lower() == str(Path(fn).absolute()).lower()

    @pytest.mark.skipif(os.name != "nt", reason="Windows UNC paths")
    @pytest.mark.parametrize(
        ("path", "uri"),
        [
            (r"\\server\share\file.txt", "file://server/share/file.txt"),
            (
                r"\\server\shared folder\café #1.txt",
                "file://server/shared%20folder/caf%C3%A9%20%231.txt",
            ),
        ],
    )
    def test_path_to_file_uri_unc(self, path, uri):
        assert path_to_file_uri(path) == uri
        assert path_to_file_uri(Path(path)) == uri
        assert file_uri_to_path(path_to_file_uri(path)) == path

    @pytest.mark.skipif(os.name != "nt", reason="Windows UNC paths")
    @pytest.mark.parametrize(
        ("uri", "path"),
        [
            ("file://server/share/file.txt", r"\\server\share\file.txt"),
            (
                "file://server/shared%20folder/caf%C3%A9%20%231.txt",
                r"\\server\shared folder\café #1.txt",
            ),
            ("//server/share/file.txt", r"\\server\share\file.txt"),
        ],
    )
    def test_file_uri_to_path_unc(self, uri, path):
        assert file_uri_to_path(uri) == path

    @pytest.mark.parametrize("host", ["localhost", "LOCALHOST"])
    def test_file_uri_to_path_localhost(self, host):
        assert file_uri_to_path(f"file://{host}/foo/bar") == f"{os.sep}foo{os.sep}bar"

    @pytest.mark.skipif(os.name == "nt", reason="Windows UNC paths")
    @pytest.mark.parametrize(
        "uri",
        [
            "file://example.com/etc/passwd",
            "file://localhost.example.com/etc/passwd",
            "//example.com/etc/passwd",
        ],
    )
    def test_file_uri_to_path_non_local_host(self, uri):
        with pytest.raises(OSError, match="non-local host"):
            file_uri_to_path(uri)

    def test_file_uri_to_path(self):
        if os.name == "nt":
            assert (
                file_uri_to_path("file:///C:/windows/clock.avi")
                == r"C:\windows\clock.avi"
            )
            uri = "file:///C:/windows/clock.avi"
            uri2 = path_to_file_uri(file_uri_to_path(uri))
            assert uri == uri2
            assert file_uri_to_path("///path/to/test.txt") == r"\path\to\test.txt"
            assert (
                file_uri_to_path("/path/to/test%20file.txt?bar=baz")
                == r"\path\to\test file.txt"
            )
            assert file_uri_to_path("file:///C:/temp/50%25.txt") == r"C:\temp\50%.txt"
        else:
            assert file_uri_to_path("file:///path/to/test.txt") == "/path/to/test.txt"
            assert file_uri_to_path("/path/to/test.txt") == "/path/to/test.txt"
            uri = "file:///path/to/test.txt"
            uri2 = path_to_file_uri(file_uri_to_path(uri))
            assert uri == uri2
            assert (
                file_uri_to_path("//localhost/path/to/test.txt") == "/path/to/test.txt"
            )
            assert file_uri_to_path("///path/to/test.txt") == "/path/to/test.txt"
            assert (
                file_uri_to_path("/path/to/test%20file.txt?bar=baz")
                == "/path/to/test file.txt"
            )
            assert file_uri_to_path("file:///dir/50%25.txt") == "/dir/50%.txt"
            assert file_uri_to_path("file:///dir/%41bc") == "/dir/Abc"
            assert file_uri_to_path(path_to_file_uri("/dir/50%.txt")) == "/dir/50%.txt"

        assert file_uri_to_path("test.txt") == "test.txt"
        assert file_uri_to_path("") == ""

        assert file_uri_to_path("/") == os.sep
        assert file_uri_to_path("///") == os.sep
        assert file_uri_to_path("////") == os.sep * 2

        assert file_uri_to_path("//localhost/foo/bar") == f"{os.sep}foo{os.sep}bar"

        assert file_uri_to_path("///foo/bar") == f"{os.sep}foo{os.sep}bar"
        assert file_uri_to_path("////foo/bar") == f"{os.sep * 2}foo{os.sep}bar"

    @pytest.mark.parametrize(
        ("uri", "path"),
        [
            ("file:///C:/a", r"C:\a"),
            # a leading slash run is shortened twice: once for the URI
            # authority, once for the drive-less path
            ("file:///////a/b", r"\\a\b"),
        ],
    )
    def test_file_uri_to_path_windows(self, monkeypatch, uri, path):
        monkeypatch.setattr("w3lib._url._IS_WINDOWS", True)
        assert file_uri_to_path(uri) == path

    def test_file_uri_to_path_windows_bad_drive(self, monkeypatch):
        monkeypatch.setattr("w3lib._url._IS_WINDOWS", True)
        with pytest.raises(OSError, match="Bad URL"):
            file_uri_to_path("file:///C:/a:b")

    def test_any_to_uri(self):
        if os.name == "nt":
            assert any_to_uri(r"C:\windows\clock.avi") == "file:///C:/windows/clock.avi"
        else:
            assert any_to_uri("/some/path.txt") == "file:///some/path.txt"
        assert any_to_uri("file:///some/path.txt") == "file:///some/path.txt"
        assert (
            any_to_uri("http://www.example.com/some/path.txt")
            == "http://www.example.com/some/path.txt"
        )


class TestSafeDownloadUrlProperties:
    @pytest.mark.filterwarnings("ignore::FutureWarning")
    @given(hyp_urls())
    def test_no_exception(self, url: str) -> None:
        safe_download_url(url)


class TestAddHttpIfNoSchemeProperties:
    @given(st.text() | hyp_urls())
    def test_no_exception(self, url: str) -> None:
        add_http_if_no_scheme(url)


class TestIsUrlProperties:
    @given(st.text() | hyp_urls())
    def test_no_exception(self, url: str) -> None:
        is_url(url)


class TestUrlQueryParameterProperties:
    @given(hyp_urls())
    def test_no_exception(self, url: str) -> None:
        url_query_parameter(url, "foo")


class TestUrlQueryCleanerProperties:
    @given(hyp_urls())
    def test_no_exception(self, url: str) -> None:
        url_query_cleaner(url)


class TestAddOrReplaceParameterProperties:
    @given(hyp_urls())
    def test_no_exception(self, url: str) -> None:
        add_or_replace_parameter(url, "foo", "bar")


class TestAddOrReplaceParametersProperties:
    @given(hyp_urls())
    def test_no_exception(self, url: str) -> None:
        add_or_replace_parameters(url, {"foo": "bar"})


class TestSafeUrlStringProperties:
    @given(hyp_urls())
    def test_no_exception(self, url: str) -> None:
        safe_url_string(url)

    @given(hyp_urls())
    def test_idempotent(self, url: str) -> None:
        try:
            once = safe_url_string(url)
        except ValueError:
            return
        assert safe_url_string(once) == once


class TestParseUrlProperties:
    @given(hyp_urls())
    def test_no_exception(self, url: str) -> None:
        parse_url(url)

    @given(hyp_urls())
    def test_idempotent(self, url: str) -> None:
        try:
            once = parse_url(url)
        except ValueError:
            return
        assert parse_url(once) == once


class TestCanonicalizeUrl:
    def test_canonicalize_url(self):
        # simplest case
        assert canonicalize_url("http://www.example.com/") == "http://www.example.com/"

    def test_return_str(self):
        assert isinstance(canonicalize_url("http://www.example.com"), str)
        assert isinstance(canonicalize_url(b"http://www.example.com"), str)

    def test_append_missing_path(self):
        assert canonicalize_url("http://www.example.com") == "http://www.example.com/"

    def test_typical_usage(self):
        assert (
            canonicalize_url("http://www.example.com/do?a=1&b=2&c=3")
            == "http://www.example.com/do?a=1&b=2&c=3"
        )
        assert (
            canonicalize_url("http://www.example.com/do?c=1&b=2&a=3")
            == "http://www.example.com/do?a=3&b=2&c=1"
        )
        assert (
            canonicalize_url("http://www.example.com/do?&a=1")
            == "http://www.example.com/do?a=1"
        )

    def test_typical_usage_semicolon(self):
        assert (
            canonicalize_url(
                "http://www.example.com/do?c=1;b=2;a=3", query_separator=";"
            )
            == "http://www.example.com/do?a=3;b=2;c=1"
        )

    def test_port_number(self):
        assert (
            canonicalize_url("http://www.example.com:8888/do?a=1&b=2&c=3")
            == "http://www.example.com:8888/do?a=1&b=2&c=3"
        )
        # trailing empty ports are removed
        assert (
            canonicalize_url("http://www.example.com:/do?a=1&b=2&c=3")
            == "http://www.example.com/do?a=1&b=2&c=3"
        )

    def test_sorting(self):
        assert (
            canonicalize_url("http://www.example.com/do?c=3&b=5&b=2&a=50")
            == "http://www.example.com/do?a=50&b=2&b=5&c=3"
        )

    def test_keep_blank_values(self):
        assert (
            canonicalize_url(
                "http://www.example.com/do?b=&a=2", keep_blank_values=False
            )
            == "http://www.example.com/do?a=2"
        )
        assert (
            canonicalize_url("http://www.example.com/do?b=&a=2")
            == "http://www.example.com/do?a=2&b="
        )
        assert (
            canonicalize_url(
                "http://www.example.com/do?b=&c&a=2", keep_blank_values=False
            )
            == "http://www.example.com/do?a=2"
        )
        assert (
            canonicalize_url("http://www.example.com/do?b=&c&a=2")
            == "http://www.example.com/do?a=2&b=&c="
        )

        assert (
            canonicalize_url("http://www.example.com/do?1750,4")
            == "http://www.example.com/do?1750%2C4="
        )

    def test_spaces(self):
        assert (
            canonicalize_url("http://www.example.com/do?q=a space&a=1")
            == "http://www.example.com/do?a=1&q=a+space"
        )
        assert (
            canonicalize_url("http://www.example.com/do?q=a+space&a=1")
            == "http://www.example.com/do?a=1&q=a+space"
        )
        assert (
            canonicalize_url("http://www.example.com/do?q=a%20space&a=1")
            == "http://www.example.com/do?a=1&q=a+space"
        )

    def test_canonicalize_url_unicode_path(self):
        assert (
            canonicalize_url("http://www.example.com/résumé")
            == "http://www.example.com/r%C3%A9sum%C3%A9"
        )

    def test_canonicalize_url_unicode_query_string(self):
        # default encoding for path and query is UTF-8
        assert (
            canonicalize_url("http://www.example.com/résumé?q=résumé")
            == "http://www.example.com/r%C3%A9sum%C3%A9?q=r%C3%A9sum%C3%A9"
        )

        # passed encoding will affect query string
        assert (
            canonicalize_url(
                "http://www.example.com/résumé?q=résumé", encoding="latin1"
            )
            == "http://www.example.com/r%C3%A9sum%C3%A9?q=r%E9sum%E9"
        )

        assert (
            canonicalize_url(
                "http://www.example.com/résumé?country=Россия", encoding="cp1251"
            )
            == "http://www.example.com/r%C3%A9sum%C3%A9?country=%D0%EE%F1%F1%E8%FF"
        )

    def test_canonicalize_url_unicode_query_string_wrong_encoding(self):
        # trying to encode with wrong encoding
        # fallback to UTF-8
        assert (
            canonicalize_url(
                "http://www.example.com/résumé?currency=€", encoding="latin1"
            )
            == "http://www.example.com/r%C3%A9sum%C3%A9?currency=%E2%82%AC"
        )

        assert (
            canonicalize_url(
                "http://www.example.com/résumé?country=Россия", encoding="latin1"
            )
            == "http://www.example.com/r%C3%A9sum%C3%A9?country=%D0%A0%D0%BE%D1%81%D1%81%D0%B8%D1%8F"
        )

    @pytest.mark.parametrize(
        "url",
        [
            pytest.param("http://exa\tmple.com/a\r\nb?q=a\tb", id="str"),
            pytest.param(b"http://exa\tmple.com/a\r\nb?q=a\tb", id="bytes"),
        ],
    )
    def test_canonicalize_url_remove_ascii_tab_and_newlines(self, url):
        # ASCII tab and newline are removed from anywhere in the URL, matching
        # safe_url_string() and the WHATWG/urlsplit behavior. This must not
        # depend on whether the input is str or bytes: a tab in the host of a
        # bytes URL was previously left in place, so the canonical form kept a
        # host a browser would connect to differently.
        assert canonicalize_url(url) == "http://example.com/ab?q=ab"

    def test_normalize_percent_encoding_in_paths(self):
        assert (
            canonicalize_url("http://www.example.com/r%c3%a9sum%c3%a9")
            == "http://www.example.com/r%C3%A9sum%C3%A9"
        )

        # non-UTF8 encoded sequences: they should be kept untouched, only upper-cased
        # 'latin1'-encoded sequence in path
        assert (
            canonicalize_url("http://www.example.com/a%a3do")
            == "http://www.example.com/a%A3do"
        )

        # 'latin1'-encoded path, UTF-8 encoded query string
        assert (
            canonicalize_url("http://www.example.com/a%a3do?q=r%c3%a9sum%c3%a9")
            == "http://www.example.com/a%A3do?q=r%C3%A9sum%C3%A9"
        )

        # 'latin1'-encoded path and query string
        assert (
            canonicalize_url("http://www.example.com/a%a3do?q=r%e9sum%e9")
            == "http://www.example.com/a%A3do?q=r%E9sum%E9"
        )

        url = "https://example.com/a%23b%2cc#bash"
        canonical = canonicalize_url(url)
        # %23 is not accidentally interpreted as a URL fragment separator
        assert canonical == "https://example.com/a%23b,c"
        assert canonical == canonicalize_url(canonical)

    def test_normalize_percent_encoding_in_query_arguments(self):
        assert (
            canonicalize_url("http://www.example.com/do?k=b%a3")
            == "http://www.example.com/do?k=b%A3"
        )

        assert (
            canonicalize_url("http://www.example.com/do?k=r%c3%a9sum%c3%a9")
            == "http://www.example.com/do?k=r%C3%A9sum%C3%A9"
        )

    def test_non_ascii_percent_encoding_in_paths(self):
        assert (
            canonicalize_url("http://www.example.com/a do?a=1")
            == "http://www.example.com/a%20do?a=1"
        )

        assert (
            canonicalize_url("http://www.example.com/a %20do?a=1")
            == "http://www.example.com/a%20%20do?a=1"
        )

        assert (
            canonicalize_url("http://www.example.com/a do£.html?a=1")
            == "http://www.example.com/a%20do%C2%A3.html?a=1"
        )

        assert (
            canonicalize_url(b"http://www.example.com/a do\xc2\xa3.html?a=1")
            == "http://www.example.com/a%20do%C2%A3.html?a=1"
        )

    def test_non_ascii_percent_encoding_in_query_arguments(self):
        assert (
            canonicalize_url("http://www.example.com/do?price=£500&a=5&z=3")
            == "http://www.example.com/do?a=5&price=%C2%A3500&z=3"
        )
        assert (
            canonicalize_url(b"http://www.example.com/do?price=\xc2\xa3500&a=5&z=3")
            == "http://www.example.com/do?a=5&price=%C2%A3500&z=3"
        )
        assert (
            canonicalize_url(b"http://www.example.com/do?price(\xc2\xa3)=500&a=1")
            == "http://www.example.com/do?a=1&price%28%C2%A3%29=500"
        )

    def test_urls_with_auth_and_ports(self):
        assert (
            canonicalize_url("http://user:pass@www.example.com:81/do?now=1")
            == "http://user:pass@www.example.com:81/do?now=1"
        )

    def test_remove_fragments(self):
        assert (
            canonicalize_url("http://user:pass@www.example.com/do?a=1#frag")
            == "http://user:pass@www.example.com/do?a=1"
        )
        assert (
            canonicalize_url(
                "http://user:pass@www.example.com/do?a=1#frag", keep_fragments=True
            )
            == "http://user:pass@www.example.com/do?a=1#frag"
        )

    def test_remove_fragments_ipv6_host(self):
        # The fragment delimiter must still be detected when the netloc is a
        # bracketed IPv6 literal and the URL also has a query string.
        assert canonicalize_url("http://[::1]/do?a=1#frag") == "http://[::1]/do?a=1"
        assert (
            canonicalize_url("http://[::1]/do?a=1#frag", keep_fragments=True)
            == "http://[::1]/do?a=1#frag"
        )

    def test_remove_fragments_relative_url(self):
        # The fragment/query delimiter must be detected even when it sits at
        # index 0 or 1 of a relative URL (no authority to skip over).
        assert canonicalize_url("a#frag") == "a"
        assert canonicalize_url("a#frag", keep_fragments=True) == "a#frag"
        assert canonicalize_url("a?b=1#frag") == "a?b=1"
        assert canonicalize_url("?b=1") == "/?b=1"

    def test_dont_convert_safe_characters(self):
        # dont convert safe characters to percent encoding representation
        assert (
            canonicalize_url(
                "http://www.simplybedrooms.com/White-Bedroom-Furniture/Bedroom-Mirror:-Josephine-Cheval-Mirror.html"
            )
            == "http://www.simplybedrooms.com/White-Bedroom-Furniture/Bedroom-Mirror:-Josephine-Cheval-Mirror.html"
        )

    def test_safe_characters_unicode(self):
        # urllib.quote uses a mapping cache of encoded characters. when parsing
        # an already percent-encoded url, it will fail if that url was not
        # percent-encoded as utf-8, that's why canonicalize_url must always
        # convert the urls to string. the following test asserts that
        # functionality.
        assert (
            canonicalize_url("http://www.example.com/caf%E9-con-leche.htm")
            == "http://www.example.com/caf%E9-con-leche.htm"
        )

    def test_domains_are_case_insensitive(self):
        assert canonicalize_url("http://www.EXAMPLE.com/") == "http://www.example.com/"

    def test_idna_deviation_characters(self):
        assert canonicalize_url("http://straße.de/") == "http://xn--strae-oqa.de/"
        assert canonicalize_url("http://strasse.de/") == "http://strasse.de/"

    def test_userinfo_is_case_sensitive(self):
        assert (
            canonicalize_url("sftp://UsEr:PaSsWoRd@www.EXAMPLE.com/")
            == "sftp://UsEr:PaSsWoRd@www.example.com/"
        )

    def test_resolve_dot_segments(self):
        assert (
            canonicalize_url("http://www.example.com/a/b/../../c")
            == "http://www.example.com/c"
        )
        assert (
            canonicalize_url("http://www.example.com/a/./b")
            == "http://www.example.com/a/b"
        )
        # a trailing ".." leaves a directory reference, regardless of
        # whether it is followed by a literal trailing slash
        assert (
            canonicalize_url("http://www.example.com/a/b/..")
            == "http://www.example.com/a/"
        )
        assert (
            canonicalize_url("http://www.example.com/a/b/../")
            == "http://www.example.com/a/"
        )
        # dot segments beyond the root are dropped, not turned into "../"
        assert (
            canonicalize_url("http://www.example.com/../a")
            == "http://www.example.com/a"
        )
        # percent-encoded dots are decoded before dot segments are resolved
        assert (
            canonicalize_url("http://www.example.com/%2E%2E/a")
            == "http://www.example.com/a"
        )

    def test_resolve_dot_segments_preserves_empty_segments(self):
        # An empty path segment is significant (RFC 3986): "/a//b" identifies a
        # different resource than "/a/b", so resolving dot segments must not
        # collapse consecutive slashes.
        assert (
            canonicalize_url("http://www.example.com/a//b")
            == "http://www.example.com/a//b"
        )
        assert (
            canonicalize_url("http://www.example.com/a///b")
            == "http://www.example.com/a///b"
        )
        # trailing empty segments are preserved too
        assert (
            canonicalize_url("http://www.example.com/a/b//")
            == "http://www.example.com/a/b//"
        )
        # a ".." still removes a preceding empty segment
        assert (
            canonicalize_url("http://www.example.com/a//../b")
            == "http://www.example.com/a/b"
        )

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("/a/%2e%2E/b", "/b"),
            ("/a/%2E%2e", "/"),
            ("/a/.%2E/b/%2E.", "/"),
            ("/a/%2Efoo/%2e", "/a/%2Efoo/"),
        ],
    )
    def test_remove_encoded_dot_segments(self, path: str, expected: str) -> None:
        assert _remove_dot_segments(path) == expected

    def test_remove_dot_segments_rfc_examples(self):
        # RFC 3986, section 5.2.4 on absolute paths (canonicalize_url resolves
        # dot segments only for a path that starts with "/").
        assert _remove_dot_segments("/a/b/c/./../../g") == "/a/g"
        # a trailing "/." or "/.." leaves a directory reference
        assert _remove_dot_segments("/a/.") == "/a/"
        assert _remove_dot_segments("/a/..") == "/"
        # a "/.." with nothing above the root cannot pop past it
        assert _remove_dot_segments("/..") == "/"
        # empty segments are preserved
        assert _remove_dot_segments("/a//b") == "/a//b"

    def test_opaque_path_dot_segments_are_left_untouched(self):
        # A path that does not start with "/" is opaque (URL Standard); its
        # dot segments are not resolved, matching browsers.
        assert canonicalize_url("mailto:a/../b") == "mailto:a/../b"
        # a hierarchical path (starts with "/") is still resolved
        assert canonicalize_url("foo:/a/../b") == "foo:/b"

    def test_normalize_ipv6_host(self):
        assert canonicalize_url("http://[::0:1]/") == "http://[::1]/"
        assert (
            canonicalize_url("http://[2001:0DB8:0000:0000:0000:0000:0000:0001]:8080/a")
            == "http://[2001:db8::1]:8080/a"
        )
        assert (
            canonicalize_url("http://user:pass@[::1]/a") == "http://user:pass@[::1]/a"
        )

    def test_normalize_ipv4_host(self):
        # every spelling of 127.0.0.1 that a browser connects to it with
        for url in (
            "http://127.0.0.1/a",
            "http://0x7f.1/a",
            "http://0177.0.0.1/a",
            "http://127.1/a",
            "http://2130706433/a",
            "http://0X7F000001/a",
            "http://%31%32%37.0.0.1/a",
        ):
            assert canonicalize_url(url) == "http://127.0.0.1/a"

    def test_canonicalize_idns(self):
        assert (
            canonicalize_url("http://www.bücher.de?q=bücher")
            == "http://www.xn--bcher-kva.de/?q=b%C3%BCcher"
        )
        # Japanese (+ reordering query parameters)
        assert (
            canonicalize_url("http://はじめよう.みんな/?query=サ&maxResults=5")
            == "http://xn--p8j9a0d9c9a.xn--q9jyb4c/?maxResults=5&query=%E3%82%B5"
        )
        # non-ASCII domain with an explicit port: IDNA encoding must only
        # apply to the host, not swallow the port separator
        assert (
            canonicalize_url("http://www.bücher.de:8080/?q=bücher")
            == "http://www.xn--bcher-kva.de:8080/?q=b%C3%BCcher"
        )

    def test_canonicalize_idns_with_userinfo(self):
        # userinfo must survive with its "@" delimiter instead of being
        # folded into the IDNA host label
        assert (
            canonicalize_url("http://user@例え.jp/path")
            == "http://user@xn--r8jz45g.jp/path"
        )
        assert (
            canonicalize_url("http://user:pass@例え.jp:8080/p")
            == "http://user:pass@xn--r8jz45g.jp:8080/p"
        )

    def test_quoted_slash_and_question_sign(self):
        assert (
            canonicalize_url("http://foo.com/AC%2FDC+rocks%3f/?yeah=1")
            == "http://foo.com/AC%2FDC+rocks%3F/?yeah=1"
        )
        assert canonicalize_url("http://foo.com/AC%2FDC/") == "http://foo.com/AC%2FDC/"

    def test_quoted_percent_sign(self):
        # a quoted percent sign (%25) must stay encoded, not decode to a bare %
        assert (
            canonicalize_url("http://foo.com/cmp/Supermercados-Dia%25")
            == "http://foo.com/cmp/Supermercados-Dia%25"
        )
        assert (
            canonicalize_url("http://foo.com/100%25/path")
            == "http://foo.com/100%25/path"
        )
        # idempotency: second canonicalization must be stable
        url = "http://foo.com/cmp/Supermercados-Dia%25"
        assert canonicalize_url(canonicalize_url(url)) == canonicalize_url(url)
        # double-encoded percent must stay double-encoded
        assert canonicalize_url("http://foo.com/%2525") == "http://foo.com/%2525"

    def test_quoted_semicolon(self):
        # a quoted semicolon (%3B) must stay encoded
        assert canonicalize_url("http://foo.com/x%3B") == "http://foo.com/x%3B"
        assert canonicalize_url("http://foo.com/%3b") == "http://foo.com/%3B"
        # idempotency: second canonicalization must be stable
        for url in (
            "http://foo.com/x%3B",
            "http://foo.com/%0A%3BpE%7C",
        ):
            once = canonicalize_url(url)
            assert canonicalize_url(once) == once
        # an unencoded semicolon still marks a params component
        assert canonicalize_url("http://foo.com/x;b") == "http://foo.com/x;b"
        # double-encoded semicolon must stay double-encoded
        assert canonicalize_url("http://foo.com/%253B") == "http://foo.com/%253B"

    def test_canonicalize_urlparsed(self):
        # canonicalize_url() can be passed an already urlparse'd URL
        assert (
            canonicalize_url(urlparse("http://www.example.com/résumé?q=résumé"))
            == "http://www.example.com/r%C3%A9sum%C3%A9?q=r%C3%A9sum%C3%A9"
        )
        assert (
            canonicalize_url(urlparse("http://www.example.com/caf%e9-con-leche.htm"))
            == "http://www.example.com/caf%E9-con-leche.htm"
        )
        assert (
            canonicalize_url(
                urlparse("http://www.example.com/a%a3do?q=r%c3%a9sum%c3%a9")
            )
            == "http://www.example.com/a%A3do?q=r%C3%A9sum%C3%A9"
        )

    def test_canonicalize_parse_url(self):
        # parse_url() wraps urlparse and is used in link extractors
        assert (
            canonicalize_url(parse_url("http://www.example.com/résumé?q=résumé"))
            == "http://www.example.com/r%C3%A9sum%C3%A9?q=r%C3%A9sum%C3%A9"
        )
        assert (
            canonicalize_url(parse_url("http://www.example.com/caf%e9-con-leche.htm"))
            == "http://www.example.com/caf%E9-con-leche.htm"
        )
        assert (
            canonicalize_url(
                parse_url("http://www.example.com/a%a3do?q=r%c3%a9sum%c3%a9")
            )
            == "http://www.example.com/a%A3do?q=r%C3%A9sum%C3%A9"
        )

        assert (
            canonicalize_url(
                parse_url(
                    b"http://www.example.com/r\xe9sum\xe9?q=r\xe9sum\xe9",
                    encoding="latin1",
                )
            )
            == "http://www.example.com/r%C3%A9sum%C3%A9?q=r%C3%A9sum%C3%A9"
        )

        assert (
            canonicalize_url(parse_url("http://www.example.com/path;params?x=1#frag"))
            == "http://www.example.com/path;params?x=1"
        )

        assert (
            canonicalize_url(parse_url("http://www.example.com/a;b/c;params?x=1"))
            == "http://www.example.com/a;b/c;params?x=1"
        )

        assert (
            canonicalize_url(parse_url("http://www.example.com/a;b/c"))
            == "http://www.example.com/a;b/c"
        )

        assert (
            canonicalize_url(parse_url("http://www.example.com/abc/def?x=1"))
            == "http://www.example.com/abc/def?x=1"
        )

    def test_parse_url_parse_result(self):
        # an already parsed url is returned as is
        parts = parse_url("http://www.example.com/path;params?x=1#frag")
        assert parse_url(parts) is parts

    @pytest.mark.parametrize(
        "url",
        [
            "http://www.example.com/public;/../admin/secret",
            "http://www.example.com/dir;x/file",
            "http://www.example.com/a;b/c",
            "http://www.example.com/a;b/c;d",
        ],
    )
    def test_parse_url_non_final_segment_semicolon(self, url):
        # a ";" outside the last path segment is not a params delimiter
        assert parse_url(url).path == urlparse(url).path
        assert parse_url(url).params == urlparse(url).params

    @pytest.mark.parametrize(
        "url",
        [
            "http://exa\tmple.com/p",
            "http://exa\nmple.com/p",
            "http://exa\rmple.com/p",
            "https://good.com\t.evil.com/a\r\nb?q=a\tb#f\tr",
            "http://example.com:8\t0/",
        ],
    )
    def test_parse_url_remove_ascii_tab_and_newlines(self, url):
        # urlsplit drops every ASCII tab and newline from the URL, so a tab in
        # the host cannot survive into parse_url()'s netloc and report a host a
        # browser would not connect to.
        assert parse_url(url).netloc == urlparse(url).netloc
        assert parse_url(url).hostname == urlparse(url).hostname
        assert "\t" not in parse_url(url).netloc

    def test_urlsplit_remove_ascii_tab_and_newlines_from_scheme(self):
        # the default-scheme argument gets the same tab/newline removal as the
        # URL itself, matching urllib.parse.urlsplit
        assert _urlsplit("//example.com/p", "ht\ttp").scheme == "http"
        assert _urlsplit("//example.com/p", "ht\ntt\rp").scheme == "htttp"

    def test_canonicalize_url_non_final_segment_semicolon(self):
        # the path after such a ";" still gets percent-encoding normalization
        assert (
            canonicalize_url("http://www.example.com/dir;x/a%7Eb")
            == "http://www.example.com/dir;x/a~b"
        )

    def test_canonicalize_url_idempotence(self):
        for url, enc in [
            ("http://www.bücher.de/résumé?q=résumé", "utf8"),
            ("http://www.example.com/résumé?q=résumé", "latin1"),
            ("http://www.example.com/résumé?country=Россия", "cp1251"),
            ("http://はじめよう.みんな/?query=サ&maxResults=5", "iso2022jp"),
        ]:
            canonicalized = canonicalize_url(url, encoding=enc)

            # if we canonicalize again, we ge the same result
            assert canonicalize_url(canonicalized, encoding=enc) == canonicalized

            # without encoding, already canonicalized URL is canonicalized identically
            assert canonicalize_url(canonicalized) == canonicalized

    def test_canonicalize_url_idna_exceptions(self):
        # missing DNS label
        assert (
            canonicalize_url("http://.éxamplé.com/résumé?q=résumé")
            == "http://.éxamplé.com/r%C3%A9sum%C3%A9?q=r%C3%A9sum%C3%A9"
        )

        # DNS label too long
        assert (
            canonicalize_url(f"http://www.{'éxamplé' * 11}.com/résumé?q=résumé")
            == f"http://www.{'éxamplé' * 11}.com/r%C3%A9sum%C3%A9?q=r%C3%A9sum%C3%A9"
        )

    def test_preserve_nonfragment_hash(self):
        # don't decode `%23` to `#`
        assert (
            canonicalize_url("http://www.example.com/path/to/%23/foo/bar")
            == "http://www.example.com/path/to/%23/foo/bar"
        )
        assert (
            canonicalize_url("http://www.example.com/path/to/%23/foo/bar#frag")
            == "http://www.example.com/path/to/%23/foo/bar"
        )
        assert (
            canonicalize_url(
                "http://www.example.com/path/to/%23/foo/bar#frag", keep_fragments=True
            )
            == "http://www.example.com/path/to/%23/foo/bar#frag"
        )
        assert (
            canonicalize_url(
                "http://www.example.com/path/to/%23/foo/bar?url=http%3A%2F%2Fwww.example.com%2Fpath%2Fto%2F%23%2Fbar%2Ffoo"
            )
            == "http://www.example.com/path/to/%23/foo/bar?url=http%3A%2F%2Fwww.example.com%2Fpath%2Fto%2F%23%2Fbar%2Ffoo"
        )
        assert (
            canonicalize_url(
                "http://www.example.com/path/to/%23/foo/bar?url=http%3A%2F%2Fwww.example.com%2F%2Fpath%2Fto%2F%23%2Fbar%2Ffoo#frag"
            )
            == "http://www.example.com/path/to/%23/foo/bar?url=http%3A%2F%2Fwww.example.com%2F%2Fpath%2Fto%2F%23%2Fbar%2Ffoo"
        )
        assert (
            canonicalize_url(
                "http://www.example.com/path/to/%23/foo/bar?url=http%3A%2F%2Fwww.example.com%2F%2Fpath%2Fto%2F%23%2Fbar%2Ffoo#frag",
                keep_fragments=True,
            )
            == "http://www.example.com/path/to/%23/foo/bar?url=http%3A%2F%2Fwww.example.com%2F%2Fpath%2Fto%2F%23%2Fbar%2Ffoo#frag"
        )

    def test_strip_spaces(self):
        assert canonicalize_url(" https://example.com") == "https://example.com/"
        assert canonicalize_url("https://example.com ") == "https://example.com/"
        assert canonicalize_url(" https://example.com ") == "https://example.com/"

    def test_unclosed_bracket(self):
        for url in (
            "http://[::1",
            "http://[::1/p]",
            "http://[::1?q=[a]",
            "http://[::1#f]",
        ):
            with pytest.raises(ValueError, match="Invalid IPv6 URL"):
                canonicalize_url(url)


class TestCanonicalizeUrlProperties:
    @given(hyp_urls())
    def test_no_exception(self, url: str) -> None:
        canonicalize_url(url)

    @given(hyp_urls())
    def test_idempotent(self, url: str) -> None:
        try:
            once = canonicalize_url(url)
        except ValueError:
            return
        assert canonicalize_url(once) == once


class TestDataURI:
    def test_default_mediatype_charset(self):
        result = parse_data_uri("data:,A%20brief%20note")
        assert result.media_type == "text/plain"
        assert result.media_type_parameters == {"charset": "US-ASCII"}
        assert result.data == b"A brief note"

    def test_text_uri(self):
        result = parse_data_uri("data:,A%20brief%20note")
        assert result.data == b"A brief note"

    def test_bytes_uri(self):
        result = parse_data_uri(b"data:,A%20brief%20note")
        assert result.data == b"A brief note"

    def test_unicode_uri(self):
        result = parse_data_uri("data:,é")
        assert result.data == "é".encode()

    def test_default_mediatype(self):
        result = parse_data_uri("data:;charset=iso-8859-7,%be%d3%be")
        assert result.media_type == "text/plain"
        assert result.media_type_parameters == {"charset": "iso-8859-7"}
        assert result.data == b"\xbe\xd3\xbe"

    def test_text_charset(self):
        result = parse_data_uri("data:text/plain;charset=iso-8859-7,%be%d3%be")
        assert result.media_type == "text/plain"
        assert result.media_type_parameters == {"charset": "iso-8859-7"}
        assert result.data == b"\xbe\xd3\xbe"

    def test_mediatype_parameters(self):
        result = parse_data_uri(
            "data:text/plain;"
            "foo=%22foo;bar%5C%22%22;"
            "charset=utf-8;"
            "bar=%22foo;%5C%22foo%20;/%20,%22,"
            "%CE%8E%CE%A3%CE%8E"
        )

        assert result.media_type == "text/plain"
        assert result.media_type_parameters == {
            "charset": "utf-8",
            "foo": 'foo;bar"',
            "bar": 'foo;"foo ;/ ,',
        }
        assert result.data == b"\xce\x8e\xce\xa3\xce\x8e"

    def test_mediatype_parameter_empty_quoted_value(self):
        result = parse_data_uri('data:text/plain;foo="",AAA')
        assert result.media_type == "text/plain"
        assert result.media_type_parameters == {"foo": ""}
        assert result.data == b"AAA"

    def test_base64(self):
        result = parse_data_uri("data:text/plain;base64,SGVsbG8sIHdvcmxkLg%3D%3D")
        assert result.media_type == "text/plain"
        assert result.data == b"Hello, world."

    def test_base64_spaces(self):
        result = parse_data_uri(
            "data:text/plain;base64,SGVsb%20G8sIH%0A%20%20dvcm%20%20%20xk%20Lg%3D%0A%3D"
        )
        assert result.media_type == "text/plain"
        assert result.data == b"Hello, world."

        result = parse_data_uri(
            "data:text/plain;base64,SGVsb G8sIH\n  dvcm   xk Lg%3D\n%3D"
        )
        assert result.media_type == "text/plain"
        assert result.data == b"Hello, world."

    @pytest.mark.parametrize(
        "uri",
        [
            "data:;base64,SGVsbG8=",
            "data:;base64,SGVs bG8=",
            "data:;base64,SGVsbG8",
        ],
    )
    def test_base64_forgiving(self, uri):
        assert parse_data_uri(uri).data == b"Hello"

    @pytest.mark.parametrize(
        "uri",
        [
            "data:;base64,S!G@V$b G8=",
            "data:;base64,!!!! ",
            "data:;base64,SGVsbG8==",
            "data:;base64,SGV=bG8",
            "data:;base64,SGVsb",
        ],
    )
    def test_invalid_base64(self, uri):
        with pytest.raises(ValueError, match="invalid data URI"):
            parse_data_uri(uri)

    def test_wrong_base64_param(self):
        with pytest.raises(ValueError, match="invalid data URI"):
            parse_data_uri("data:text/plain;baes64,SGVsbG8sIHdvcmxkLg%3D%3D")

    def test_missing_comma(self):
        with pytest.raises(ValueError, match="invalid data URI"):
            parse_data_uri("data:A%20brief%20note")
        with pytest.raises(ValueError, match="invalid data URI"):
            parse_data_uri("data:text/plain")

    def test_missing_scheme(self):
        with pytest.raises(ValueError, match="invalid URI"):
            parse_data_uri("text/plain,A%20brief%20note")

    def test_wrong_scheme(self):
        with pytest.raises(ValueError, match="not a data URI"):
            parse_data_uri("http://example.com/")

    def test_data_prefixed_scheme(self):
        for uri in ("datax:,A%20brief%20note", "database:,A%20brief%20note"):
            with pytest.raises(ValueError, match="not a data URI"):
                parse_data_uri(uri)

    def test_scheme_case_insensitive(self):
        result = parse_data_uri("DATA:,A%20brief%20note")
        assert result.data == b"A brief note"
        result = parse_data_uri("DaTa:,A%20brief%20note")
        assert result.data == b"A brief note"


class TestParseQsl:
    """Cases are copied from https://github.com/python/cpython/blob/main/Lib/test/test_urlparse.py"""

    @pytest.mark.parametrize(
        ("qs", "output"),
        [
            ("", []),
            ("&", []),
            ("&&", []),
            ("=", [(b"", b"")]),
            ("=a", [(b"", b"a")]),
            ("a", [(b"a", b"")]),
            ("a=", [(b"a", b"")]),
            ("&a=b", [(b"a", b"b")]),
            ("a=a+b&b=b+c", [(b"a", b"a b"), (b"b", b"b c")]),
            ("a=1&a=2", [(b"a", b"1"), (b"a", b"2")]),
            (b"", []),
            (b"&", []),
            (b"&&", []),
            (b"=", [(b"", b"")]),
            (b"=a", [(b"", b"a")]),
            (b"a", [(b"a", b"")]),
            (b"a=", [(b"a", b"")]),
            (b"&a=b", [(b"a", b"b")]),
            (b"a=a+b&b=b+c", [(b"a", b"a b"), (b"b", b"b c")]),
            (b"a=1&a=2", [(b"a", b"1"), (b"a", b"2")]),
            (";a=b", [(b";a", b"b")]),
            ("a=a+b;b=b+c", [(b"a", b"a b;b=b c")]),
            (b";a=b", [(b";a", b"b")]),
            (b"a=a+b;b=b+c", [(b"a", b"a b;b=b c")]),
            ("\u0141=\xe9", [(b"\xc5\x81", b"\xc3\xa9")]),
            ("%C5%81=%C3%A9", [(b"\xc5\x81", b"\xc3\xa9")]),
            ("%81=%A9", [(b"\x81", b"\xa9")]),
            (b"\xc5\x81=\xc3\xa9", [(b"\xc5\x81", b"\xc3\xa9")]),
            (b"%C5%81=%C3%A9", [(b"\xc5\x81", b"\xc3\xa9")]),
            (b"\x81=\xa9", [(b"\x81", b"\xa9")]),
            (b"%81=%A9", [(b"\x81", b"\xa9")]),
            ("%41%42%43=%61%62%63", [(b"ABC", b"abc")]),
            ("%2D%2E%5F%7E=%30%39", [(b"-._~", b"09")]),
            (b"%41%42%43=%61%62%63", [(b"ABC", b"abc")]),
            (b"%2D%2E%5F%7E=%30%39", [(b"-._~", b"09")]),
        ],
    )
    def test_parse_qsl(self, qs, output):
        assert parse_qsl_to_bytes(qs, keep_blank_values=True) == output
        output_without_blanks = [v for v in output if len(v[1])]
        assert parse_qsl_to_bytes(qs, keep_blank_values=False) == output_without_blanks


class TestPrivateHelpers:
    @pytest.mark.parametrize(
        ("base", "reference", "expected"),
        [
            ("", "../x", "../x"),
            ("a/b?q#f", "", "a/b?q#f"),
            ("a/b", "c.html", "a/c.html"),
            ("a/b", "https://example.org/a/../b", "https://example.org/a/../b"),
            ("a/b", "//host:bad/a/../b?q#f", "//host:bad/a/../b?q#f"),
            ("a/b", "//[::1]:80/a", "//[::1]:80/a"),
            ("a/b", "/a//b/../c", "/a//c"),
            ("a//b/c", "../d//e/", "a/d/e/"),
            ("a/b", "../../../d", "d"),
            ("a/b", "./c/..", "a/"),
            ("a/b", "%2e/%2E%2e/c", "a/%2e/%2E%2e/c"),
            ("a/b", "c\\d", "a/c\\d"),
            ("a/b", "////a", "////a"),
            ("//host", "a", "//host/a"),
            ("//host/a", "/../b", "//host/b"),
            ("//host", "//other", "//other"),
            ("a/b;p?q#f", "?x#f", "a/b;p?x#f"),
            ("a/b;p?q#f", "#x", "a/b;p?q#x"),
            ("a/b;p?q#f", "?", "a/b;p?"),
            ("a/b;p?q#f", "#", "a/b;p?q#"),
            ("a/b;p?q#f", "//", "a/b;p?q#f"),
            ("a/b", "..;p", "a/..;p"),
            (";params", "a", "a"),
            ("///a", "b", "///b"),
            ("a/b", "//host?", "//host?"),
            ("a/b", "c;", "a/c;"),
            ("a/b?q#f", "?#", "a/b?#"),
            ("a/b?q#f", "?new#", "a/b?new#"),
            ("a/b?q#f", "//#", "a/b?q#"),
        ],
    )
    def test_schemeless_join(self, base: str, reference: str, expected: str) -> None:
        assert _urljoin(base, reference) == expected

    @pytest.mark.parametrize(
        ("reference", "message"),
        [
            ("//[", "Invalid IPv6 URL"),
            ("//h]", "Invalid IPv6 URL"),
            ("http://[bad]", "IPv4 or IPv6"),
            ("//[a]@host", "IPv4 or IPv6"),
            ("//example.org／", "NFKC"),
        ],
    )
    def test_invalid_join_authority(self, reference: str, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            _urljoin("a/b", reference)

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("http://example.com/path", ("http", "example.com", "/path", "", "")),
            (
                "http://example.com/path?query",
                ("http", "example.com", "/path", "query", ""),
            ),
            (
                "http://example.com/path#fragment",
                ("http", "example.com", "/path", "", "fragment"),
            ),
            (
                "http://example.com/path?query#fragment",
                ("http", "example.com", "/path", "query", "fragment"),
            ),
            (
                "a,b://example.com/path?query#fragment",
                ("", "", "a,b://example.com/path", "query", "fragment"),
            ),
        ],
    )
    def test_urlsplit(self, url: str, expected: tuple[str, str, str, str, str]) -> None:
        assert tuple(_urlsplit(url)) == expected

    @pytest.mark.parametrize(
        ("components", "expected"),
        [
            (("http", "example.com", "path", "", ""), "http://example.com/path"),
            (("http", "example.com", "/path", "", ""), "http://example.com/path"),
            (("http", "", "path", "", ""), "http:path"),
            (("http", "", "/path", "", ""), "http:///path"),
            (("mailto", "", "user@example.com", "", ""), "mailto:user@example.com"),
            (("", "", "//foo", "", ""), "////foo"),
            (("", "", "", "q", ""), "?q"),
            (("", "", "", "", "frag"), "#frag"),
            (("", "", "", "q", "frag"), "?q#frag"),
            (("http", "example.com", "", "q", "frag"), "http://example.com?q#frag"),
        ],
    )
    def test_urlunsplit(self, components, expected):
        assert _urlunsplit(*components) == expected

    @pytest.mark.parametrize(
        ("components", "expected"),
        [
            (("http", "example.com", "path", "", "", ""), "http://example.com/path"),
            (
                ("http", "example.com", "/path", "a=1", "b=2", "frag"),
                "http://example.com/path;a=1?b=2#frag",
            ),
            (("http", "", "path", "", "", ""), "http:path"),
            (("http", "", "/path", "", "q=1", "frag"), "http:///path?q=1#frag"),
            (("mailto", "", "user@example.com", "", "", ""), "mailto:user@example.com"),
        ],
    )
    def test_urlunparse(self, components, expected):
        assert _urlunparse(*components) == expected

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            # a ";" in the last segment starts the params
            ("/a;b", ("/a", "b")),
            ("/a/b;c", ("/a/b", "c")),
            ("/a;b/c;d", ("/a;b/c", "d")),
            ("/a;b/c;", ("/a;b/c", "")),
            # a ";" in an earlier segment is an ordinary path character
            ("/a;b/c", ("/a;b/c", "")),
            ("/dir;x/file", ("/dir;x/file", "")),
            ("/public;/../admin/secret", ("/public;/../admin/secret", "")),
            # without a "/" the first ";" starts the params
            ("a;b", ("a", "b")),
            (";a", ("", "a")),
            # no ";" at all
            ("/a/b", ("/a/b", "")),
            ("", ("", "")),
        ],
    )
    def test_split_params(self, path, expected):
        assert _split_params("http", path) == expected
        # schemes that do not use params keep the path intact
        assert _split_params("data", path) == (path, "")

    @pytest.mark.parametrize(
        ("netloc", "expected"),
        [
            # no brackets at all
            ("example.com", "example.com"),
            # unclosed bracket
            ("[::1", "[::1"),
            # content between brackets is not a valid IP address
            ("[not-an-address]", "[not-an-address]"),
            # an IPv4 address in brackets is left untouched
            ("[127.0.0.1]", "[127.0.0.1]"),
            # a valid IPv6 address is normalized
            ("[::0:1]", "[::1]"),
        ],
    )
    def test_normalize_ipv6_host(self, netloc, expected):
        assert _normalize_ipv6_host(netloc) == expected


class TestPrivateHelpersProperties:
    @pytest.mark.parametrize(
        ("data", "safe", "plus", "expected"),
        [
            (b"", b"", False, b""),
            (b"\x00 +/\xff", b"/", True, b"%00+%2B/%FF"),
            (b" +", b" ", True, b" %2B"),
            (bytearray(b"a b"), b"", True, b"a+b"),
            (b"\xff", b"\xff", False, b"\xc3\xbf"),
        ],
    )
    def test_quote_into(self, data, safe, plus, expected):
        output = bytearray(b"prefix:")
        _quote_into(data, output, safe, plus)
        assert output == b"prefix:" + expected
        assert _quote(data, safe, plus) == expected

    @pytest.mark.skipif(_url.IS_COMPILED, reason="C constant cannot be patched")
    def test_quote_size_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(_url, "_MAX_QUOTE_SIZE", 2)
        assert _quote(b"//") == b"%2F%2F"
        output = bytearray(b"prefix:")
        with pytest.raises(OverflowError, match="URL is too long to quote"):
            _quote_into(b"///", output)
        assert output == b"prefix:"

    @example(bytes(range(256)))
    @given(st.binary())
    def test_binary_round_trip(self, data: bytes) -> None:
        assert _unquote(_quote(data)) == data
        assert _unquote_plus(_quote(data, quote_plus=True)) == data

    @pytest.mark.parametrize(
        "data",
        [b"%", b"%a", b"+%", b"%+2", b"%%2b+", b"%zz%fF%00+", b"%\xff\x00"],
    )
    def test_unquote_bytearray(self, data: bytes) -> None:
        buffer = bytearray(data)
        assert _unquote(buffer) == unquote_to_bytes(data)
        assert _unquote_plus(buffer) == unquote_to_bytes(data.replace(b"+", b" "))
        assert buffer == data

    def test_bytes_subclass(self) -> None:
        class Component(bytes):
            __slots__ = ()

        data = Component(b"a+b%20c")
        assert _unquote(data) == b"a+b c"
        assert _unquote_plus(data) == b"a b c"
        assert _urlencode([(data, Component(b" "))]) == b"a%2Bb%2520c=+"

    def test_parse_query_bytes(self) -> None:
        assert _parse_qs(b"a=b::a=%00+%2B", separator=b"::") == {
            b"a": [b"b", b"\x00 +"]
        }

    def test_encode_mapping(self) -> None:
        assert _urlencode({"x": "a b", "y": 2}, b"::") == b"x=a+b::y=2"
        assert _urlencode([(b"", b""), (b"+", b"\xff")]) == b"=&%2B=%FF"

    def test_string_subclass(self) -> None:
        class URL(str):
            __slots__ = ()

        assert (
            safe_url_string(URL("https://example.com/a b"))
            == "https://example.com/a%20b"
        )

    @example("/")
    @given(st.text())
    def test_quote_matches_stdlib(self, data: str) -> None:
        result = _quote(data.encode("utf-8"), safe=b"/").decode("utf-8")
        expected = quote(data)
        assert result == expected

    @given(st.text())
    def test_quote_plus_matches_stdlib(self, data: str) -> None:
        result = _quote(data.encode("utf-8"), quote_plus=True).decode("utf-8")
        expected = quote_plus(data)
        assert result == expected

    @given(st.text())
    def test_unquote_matches_stdlib(self, data: str) -> None:
        result = _unquote(data)
        expected = unquote_to_bytes(data)
        assert result == expected

    @given(st.text())
    def test_unquote_plus_matches_stdlib(self, data: str) -> None:
        result = _unquote_plus(data)
        expected = unquote_to_bytes(data.replace("+", " "))
        assert result == expected

    @given(st.text())
    def test_parse_qs_matches_stdlib(self, data: str) -> None:
        result = _parse_qs(data)
        expected = parse_qs(data.encode("utf-8"))
        assert result == expected

    @given(st.text())
    def test_parse_qsl_matches_stdlib(self, data: str) -> None:
        result = _parse_qsl(data)
        expected = parse_qsl(data.encode("utf-8"))
        assert result == expected

    @given(hyp_urls())
    def test_urlparse_matches_stdlib(self, url: str) -> None:
        result = _urlparse(url)
        expected = urlparse(url)
        assert result.scheme == expected.scheme
        assert result.netloc == expected.netloc
        assert result.path == expected.path
        assert result.query == expected.query
        assert result.fragment == expected.fragment

    @given(hyp_urls())
    def test_urlsplit_matches_stdlib(self, url: str) -> None:
        result = _urlsplit(url)
        expected = urlsplit(url)
        assert result.scheme == expected.scheme
        assert result.netloc == expected.netloc
        assert result.path == expected.path
        assert result.query == expected.query
        assert result.fragment == expected.fragment

    @given(st.text() | hyp_urls())
    def test_urlunparse_matches_stdlib(self, url: str) -> None:
        parsed = urlparse(url)
        result = _urlunparse(*parsed)
        expected = urlunparse(parsed)
        assert result == expected

    @given(st.text() | hyp_urls())
    def test_urlunsplit_matches_stdlib(self, url: str) -> None:
        split = urlsplit(url)
        result = _urlunsplit(*split)
        expected = urlunsplit(split)
        assert result == expected
