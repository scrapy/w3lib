from __future__ import annotations

import re
from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


def to_unicode(
    text: str | bytes, encoding: str | None = None, errors: str = "strict"
) -> str:
    """Return the unicode representation of a bytes object `text`. If `text`
    is already an unicode object, return it as-is."""
    if isinstance(text, str):
        return text
    if not isinstance(text, (bytes, str)):
        raise TypeError(
            f"to_unicode must receive bytes or str, got {type(text).__name__}"
        )
    if encoding is None:
        encoding = "utf-8"
    return text.decode(encoding, errors)


# An HTML comment, up to where it ends or the text does. As in the HTML
# tokenizer, it ends at the first "-->" or "--!>" after its "<!--", or right
# away at "<!-->" or "<!--->". Dashes are consumed one at a time only where no
# closer starts, so there is a single way to match and nothing to backtrack
# into.
_COMMENT = r"<!--(?:-?>|[^-]*(?:-(?!-!?>)[^-]*)*(?:--!?>|$))"

# The text of a tag after its name, up to where it ends or the text does, read
# attribute by attribute as the HTML tokenizer reads it. Unlike _TAG_BODY in
# w3lib.html, it consumes "<" as attribute text. Quoted values also consume
# ">", and an unfinished value runs to the end of input.
_TAG_SPACE = r"[\t\n\f\r ]"
_TAG_ATTRIBUTE = (
    rf"[^\t\n\f\r />][^\t\n\f\r />=]*+{_TAG_SPACE}*+"
    rf"(?:={_TAG_SPACE}*+(?:\"[^\"]*(?:\"|$)|'[^']*(?:'|$)|[^\t\n\f\r >]*+))?+"
)
# Possessive repeats keep attribute names and unquoted values from being split
# or read again as the scanner advances through a long tag.
_TAG_ATTRIBUTES = rf"(?:{_TAG_SPACE}|/|{_TAG_ATTRIBUTE})*+"
_TAG_REST = rf"{_TAG_ATTRIBUTES}(?:>|$)"
# The name of an element as a tag spells it, up to where it ends: at HTML
# whitespace, "/" or ">". A "<" is part of it, as in "<img<b", one tag named
# "img<b".
_ELEMENT_NAME = r"[a-zA-Z][^\t\n\f\r />]*+"
_TAG_START = rf"/?{_ELEMENT_NAME}"
# Any start or end tag, whole. A scanner that consumes the tags it does not
# look for does not read markup written inside them, e.g. the <base> in
# <a title="<base href=...>">, which is an attribute value to a browser.
_OTHER_TAG = rf"<{_TAG_START}{_TAG_REST}"

# The elements whose content the HTML tokenizer reads as text and not as
# markup.
_RAW_TEXT_ELEMENTS = (
    "iframe",
    "noembed",
    "noframes",
    "noscript",
    "plaintext",
    "script",
    "style",
    "textarea",
    "title",
    "xmp",
)


def _raw_text_start(names: tuple[str, ...]) -> str:
    """Return the pattern of the start tag of one of the elements in *names*,
    with the name captured. The first letter, as a class, keeps the names from
    being tried one by one at every other tag."""
    initials = "".join(sorted({name[0] for name in names}))
    return (
        rf"(?=(?i:[{initials}]))(?P<raw>(?i:{'|'.join(names)}))"
        rf"(?=[\t\n\f\r />]){_TAG_ATTRIBUTES}>"
    )


_RAW_TEXT_START = _raw_text_start(_RAW_TEXT_ELEMENTS)
# The content of the element whose start tag matched above, and nothing after
# any other tag. It ends at the end tag of the element, which only "</", the
# name of the element and a tab, newline, form feed, carriage return, "/" or
# ">" spells; every other "<" in it opens no tag, as in "<script>i<n</script>".
# A scan which matches this with the start tag bounds there what it reads out
# of the content, so that no tag swallows the end tag. A <plaintext> has no end
# tag, and the lookbehind takes its content to the end of the text.
_RAW_TEXT_CONTENT = (
    r"[^<]*+(?:<(?!(?i:/(?P=raw))(?<!(?i:plaintext))[\t\n\f\r />])[^<]*+)*+"
)


_ASCII = bytes(range(128))
_ASCII_TEXT = _ASCII.decode()


@lru_cache(maxsize=64)
def _ascii_compatible(encoding: str | None) -> bool:
    """Return whether ASCII bytes decode to the same ASCII characters under
    *encoding*.

    Unknown encodings are reported as not compatible.
    """
    try:
        return _ASCII.decode(encoding or "utf-8", "replace") == _ASCII_TEXT
    except LookupError:
        return False


# Bytes that an encoding can drop when decoding, dividing a character
# sequence without leaving a trace in the text: ESC ( B redesignates ASCII
# while ASCII is already in use, and SO and SI shift between character sets.
_DROPPED = (b"\x1b(B", b"\x0e", b"\x0f")


@lru_cache(maxsize=64)
def _scannable(encoding: str | None) -> bool:
    r"""Return whether every character sequence of a document written in
    *encoding* is a byte sequence of its undecoded bytes, so that markup that
    the bytes do not contain is markup that the document does not contain.

    It takes ASCII compatibility, which makes ASCII characters their own
    bytes, and an encoding that cannot write those bytes apart, e.g.
    ``b"<ba\x1b(Bse"`` decodes to ``"<base"`` under ISO-2022-JP.
    """
    if not _ascii_compatible(encoding):
        return False
    return all(
        (b"a" + dropped + b"b").decode(encoding or "utf-8", "replace") != "ab"
        for dropped in _DROPPED
    )


# One attribute: a name and, optionally, a value, quoted or not. Each quoting
# style captures its own group, so a matched value needs no quote stripping.
# Only HTML whitespace separates attributes; "\s" would also match "\v" and
# non-ASCII spaces such as U+00A0, which are part of a name or value to a
# browser.
_attr_re = re.compile(
    rf"""(?P<name>[^\t\n\f\r <>/=]+)  # name
    (?:{_TAG_SPACE}*={_TAG_SPACE}*
    (?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^\t\n\f\r "'>]*)))?""",
    re.VERBOSE,
)


def iter_tag_attributes(attrs: str) -> Iterable[tuple[str, str]]:
    """Yield ``(name, value)`` for every attribute with a value in ``attrs``,
    the text of one tag after its name, in order.

    ``name`` is lowercased, and ``value`` has its quotes removed, if any.
    """
    # finditer() matches one attribute at a time, from where the previous one
    # ended, so a crafted tag cannot make it backtrack across attributes.
    for attr in _attr_re.finditer(attrs):
        # A valueless attribute matches the name group and nothing after it.
        if attr.lastindex == 1:
            continue
        name, double, single, bare = attr.groups()
        # Exactly one value group matched; the last "" covers all three being
        # empty, which an empty value in any quoting style produces.
        yield name.lower(), double or single or bare or ""
