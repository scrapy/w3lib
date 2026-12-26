import time

import pytest

from w3lib.encoding import html_encoding, html_to_unicode, http_content_type_encoding


@pytest.mark.parametrize(
    "header",
    [
        r'text/html; charset="utf\-8"',
        r'text/html; charset="\u\t\f-8"',
        r'text/html; foo="opaque"; charset="utf\-8"',
        r'text/html; foo="ignored; charset=windows-1252"; charset="utf\-8"',
        r'text/html; charset="utf\-8"; charset=windows-1252',
    ],
    ids=["hyphen", "letters", "preceding-quote", "opaque-parameter", "first-charset"],
)
def test_quoted_charset_pairs(header: str) -> None:
    body = b"<meta charset=windows-1252><p>caf\xc3\xa9</p>"
    assert http_content_type_encoding(header) == "utf-8"
    assert html_encoding(header, body) == "utf-8"
    assert html_to_unicode(header, body) == (
        "utf-8",
        "<meta charset=windows-1252><p>caf\u00e9</p>",
    )


@pytest.mark.parametrize(
    "header",
    [
        r'text/html; foo="ignored; charset=\u\t\f-8"',
        r'text/html; charset="utf\\-8"',
        r'text/html; charset="utf\"-8"',
        r'text/html; charset="utf\-8',
        r'text/html; charset="utf\-8"extra',
        r"text/html; charset=utf\-8",
    ],
    ids=[
        "opaque",
        "literal-backslash",
        "literal-quote",
        "unclosed",
        "suffix",
        "unquoted",
    ],
)
def test_quoted_charset_pair_controls(header: str) -> None:
    assert http_content_type_encoding(header) is None


@pytest.mark.parametrize(
    "header",
    [
        'text/html; charset="' + r"\u" * 50000 + '"',
        'text/html; charset="' + r"\u" * 50000,
        (';foo="' + "\\") * 50000,
    ],
    ids=["long-label", "unclosed-value", "unclosed-parameters"],
)
def test_quoted_charset_no_catastrophic_backtracking(header: str) -> None:
    start = time.process_time()
    assert http_content_type_encoding(header) is None
    assert time.process_time() - start < 2
