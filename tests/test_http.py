from collections import OrderedDict

import pytest

from w3lib.http import (
    HeadersDictInput,
    basic_auth_header,
    headers_dict_to_raw,
    headers_raw_to_dict,
)


class TestHttp:
    def test_basic_auth_header(self):
        assert (
            basic_auth_header("someuser", "somepass")
            == b"Basic c29tZXVzZXI6c29tZXBhc3M="
        )
        # Check url unsafe encoded header
        assert (
            basic_auth_header("someuser", "@<yu9>&o?Q")
            == b"Basic c29tZXVzZXI6QDx5dTk+Jm8/UQ=="
        )

    def test_basic_auth_header_encoding(self):
        assert (
            basic_auth_header("somæusèr", "sømepäss", encoding="utf8")
            == b"Basic c29tw6Z1c8Oocjpzw7htZXDDpHNz"
        )
        # default encoding (ISO-8859-1)
        assert (
            basic_auth_header("somæusèr", "sømepäss")
            == b"Basic c29t5nVz6HI6c/htZXDkc3M="
        )

    def test_headers_raw_dict_none(self):
        assert headers_raw_to_dict(None) is None
        assert headers_dict_to_raw(None) is None

    def test_headers_raw_dict_empty(self):
        assert headers_raw_to_dict(b"") == {}
        assert headers_dict_to_raw({}) == b""

    def test_headers_raw_to_dict(self):
        raw = b"Content-type: text/html\n\rAccept: gzip\n\r\
                Cache-Control: no-cache\n\rCache-Control: no-store\n\n"
        dct = {
            b"Content-type": [b"text/html"],
            b"Accept": [b"gzip"],
            b"Cache-Control": [b"no-cache", b"no-store"],
        }
        assert headers_raw_to_dict(raw) == dct

    def test_headers_dict_to_raw(self):
        dct = OrderedDict([(b"Content-type", b"text/html"), (b"Accept", b"gzip")])
        assert headers_dict_to_raw(dct) == b"Content-type: text/html\r\nAccept: gzip"

    def test_headers_dict_to_raw_listtuple(self):
        dct: HeadersDictInput = OrderedDict(
            [(b"Content-type", [b"text/html"]), (b"Accept", [b"gzip"])]
        )
        assert headers_dict_to_raw(dct) == b"Content-type: text/html\r\nAccept: gzip"

        dct = OrderedDict([(b"Content-type", (b"text/html",)), (b"Accept", (b"gzip",))])
        assert headers_dict_to_raw(dct) == b"Content-type: text/html\r\nAccept: gzip"

        dct = OrderedDict([(b"Cookie", (b"val001", b"val002")), (b"Accept", b"gzip")])
        assert (
            headers_dict_to_raw(dct)
            == b"Cookie: val001\r\nCookie: val002\r\nAccept: gzip"
        )

        dct = OrderedDict([(b"Cookie", [b"val001", b"val002"]), (b"Accept", b"gzip")])
        assert (
            headers_dict_to_raw(dct)
            == b"Cookie: val001\r\nCookie: val002\r\nAccept: gzip"
        )

    @pytest.mark.parametrize(
        "dct",
        [
            {b"X-Test": b"ok\r\nInjected: yes"},
            {b"X-Test": b"ok\nInjected: yes"},
            {b"X-Test": b"ok\rInjected: yes"},
            {b"X-Test": b"a\x00b"},
            {b"X-Test": b"a\x01b"},
            {b"X-Test": b"a\x7fb"},
            {b"Bad\r\nName": b"v"},
            {b"Bad Name": b"v"},
            {b"Bad:Name": b"v"},
            {b"": b"v"},
            {b"caf\xc3\xa9": b"v"},
            {b"X-Test": [b"ok", b"bad\r\nInjected: yes"]},
            {b"X-Test": (b"bad\nInjected: yes",)},
        ],
        ids=[
            "crlf-value",
            "lf-value",
            "cr-value",
            "nul-value",
            "ctl-value",
            "del-value",
            "crlf-name",
            "space-name",
            "colon-name",
            "empty-name",
            "non-ascii-name",
            "crlf-list-value",
            "lf-tuple-value",
        ],
    )
    def test_headers_dict_to_raw_invalid(self, dct):
        with pytest.raises(ValueError, match="Invalid header"):
            headers_dict_to_raw(dct)

    @pytest.mark.parametrize(
        ("dct", "expected"),
        [
            ({b"X-Test": b"a\tb"}, b"X-Test: a\tb"),
            ({b"X-Test": b"caf\xc3\xa9 \xe9"}, b"X-Test: caf\xc3\xa9 \xe9"),
            ({b"X-Test": b""}, b"X-Test: "),
            ({b"!#$%&'*+-.^_`|~": b"v"}, b"!#$%&'*+-.^_`|~: v"),
            ({b"X-Test": [b"a\tb", b""]}, b"X-Test: a\tb\r\nX-Test: "),
        ],
        ids=["htab", "obs-text", "empty-value", "token-name", "list-values"],
    )
    def test_headers_dict_to_raw_valid(self, dct, expected):
        assert headers_dict_to_raw(dct) == expected

    def test_headers_dict_to_raw_wrong_values(self):
        dct: HeadersDictInput = OrderedDict(
            [
                (b"Content-type", 0),
            ]
        )
        assert headers_dict_to_raw(dct) == b""

        dct = OrderedDict([(b"Content-type", 1), (b"Accept", [b"gzip"])])
        assert headers_dict_to_raw(dct) == b"Accept: gzip"
