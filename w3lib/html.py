"""
Functions for dealing with markup text
"""

from __future__ import annotations

import functools
import re
import warnings
from html.entities import html5
from typing import TYPE_CHECKING, Any, AnyStr

from frostwork import navigation

from w3lib._url import _SCHEME_RE
from w3lib._util import (
    _COMMENT,
    _OTHER_TAG,
    _TAG_REST,
    _attr_re,
    _scannable,
    iter_tag_attributes,
    to_unicode,
)
from w3lib.url import _urljoin, safe_url_string

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from w3lib import _cython as cython
    from w3lib._cython import (
        PyUnicode_CheckExact,
        PyUnicode_FindChar,
        PyUnicode_READ_CHAR,
    )
else:
    try:
        import cython
    except ModuleNotFoundError:
        from w3lib import _cython as cython

    if cython.compiled:  # pragma: no cover
        from cython.cimports.cpython.unicode import (
            PyUnicode_CheckExact,
            PyUnicode_FindChar,
            PyUnicode_READ_CHAR,
        )


# Character references are ASCII digits only; \d would also match the Unicode
# decimal digits, which int() accepts but no HTML parser decodes.
_ent_re = re.compile(
    r"&((?P<named>[a-z0-9]+)|#(?P<dec>[0-9]+)|#x(?P<hex>[a-f0-9]+))(?P<semicolon>;?)",
    re.IGNORECASE,
)
# The text of a tag after its name, up to the angle bracket that ends the tag.
# A quoted attribute value is consumed whole, so that an angle bracket in it
# does not end the tag. A quote opens a value only right after the "=" of an
# attribute; anywhere else in a tag, HTML parsers take it as part of a name or
# of an unquoted value, and the tag still ends at the first ">". The runs of
# other characters stop at every "=", and what follows one is a double-quoted
# value, a single-quoted value or neither, which gives a tag body a single
# parse and hence nothing to backtrack into.
_TAG_BODY = r"""[^<>=]*(?:(?:=\s*"[^"]*"|=\s*'[^']*'|=(?!\s*["']))[^<>=]*)*"""
# Only a tag named the way an HTML element is gets its body read that way.
# Pairing quotes across a "<" that opens no tag, e.g. the one in "i<n" inside a
# script, would take the tag to the far side of the next quote, and past every
# tag in between. A name is pinned to its full length, as below, so that the
# "<" of "n<arguments.length" is left to the plain reading. As in the HTML
# tokenizer, a tab, newline, form feed or carriage return ends a name just as a
# space does.
_TAG_NAME = r"""[a-zA-Z][a-zA-Z0-9]*(?![^\t\n\f\r <>/])"""
# Anything else, a markup declaration or a tag named otherwise, keeps the plain
# reading: an apostrophe in a comment is text, and pairing it with a later
# quote would swallow the markup in between. A tag with no "=" before its
# first ">" has no quoted value that could hold one, so both readings agree on
# it, and the plain one comes first because it is the cheaper of the two and
# the case of most tags.
_tag_re = re.compile(
    rf"""<[a-zA-Z/!][^<>=]*>|</?{_TAG_NAME}{_TAG_BODY}>|<[a-zA-Z/!][^<>]*>""",
    re.ASCII,
)
# Tag syntax is ASCII, and re.ASCII holds the scan patterns of this module to
# it: "\s" matches the whitespace that separates markup and not, say, U+3000,
# and case-insensitive matching pairs no "s" with "\u017f" nor "k" with
# "\u212a". It is also what makes a pattern and its byte counterpart match the
# same markup.


# The content of a script element, up to its end tag. The tokenizer reads it in
# the script data states: "<!--" makes it escaped and "-->" plain again, and an
# escaped "<script" makes it double escaped, where "</script" only goes back to
# escaped and does not end the element.
# https://html.spec.whatwg.org/commit-snapshots/3e7b72c44ce144cee7db859cd0647af6646b6793/#script-data-escaped-state
# The "--" of "<!--" counts towards its "-->", so "<!-->" escapes nothing.
# Every token below starts on a different character or lookahead, and the
# repeats are possessive, so a script has a single parse and nothing to
# backtrack into.
_SCRIPT_END = r"script(?=[\t\n\f\r />])"
_SCRIPT_DASHES = r"-(?!-)|--++(?!>)"
_SCRIPT_DOUBLE_ESCAPED = (
    rf"<{_SCRIPT_END}(?:[^<-]++|{_SCRIPT_DASHES}|<(?!/{_SCRIPT_END}))*+"
    rf"(?:</{_SCRIPT_END}|(?=-)|$)"
)
_SCRIPT_ESCAPED = (
    rf"<!--(?:-*+>|(?:[^<-]++|{_SCRIPT_DASHES}|<(?!/?{_SCRIPT_END})"
    rf"|{_SCRIPT_DOUBLE_ESCAPED})*+(?:--++>|(?=<)|$))"
)
_SCRIPT_PLAIN = rf"(?:[^<]++|<(?!/{_SCRIPT_END}|!--))*+"
_SCRIPT_DATA = rf"{_SCRIPT_PLAIN}(?:{_SCRIPT_ESCAPED}{_SCRIPT_PLAIN})*+"


def _ignored_tags_source(ignore_tags: tuple[str, ...]) -> str:
    # Only HTML whitespace, "/" or ">" after the name can open or close the
    # element; anything else continues the name, as in "<script-loader>". The
    # start tag is read with the attribute grammar of the end tag and of the
    # other tags, in which a "<" in an attribute name or unquoted value is
    # attribute text, e.g. "<script a<b>". _TAG_BODY ends a tag there, and the
    # start tag would then be consumed as some other tag, with the content of
    # the element read as markup.
    alternatives = []
    if "script" in ignore_tags:
        alternatives.append(
            rf"<{_SCRIPT_END}{_TAG_REST}{_SCRIPT_DATA}(?:</script{_TAG_REST}|$)"
        )
    if other_tags := [tag for tag in ignore_tags if tag != "script"]:
        tags = "|".join(re.escape(tag) for tag in other_tags)
        alternatives.append(
            rf"<(?P<t>{tags})(?=[\t\n\f\r />]){_TAG_REST}[^<]*"
            r"(?:<(?!/(?P=t)[\t\n\f\r />])[^<]*)*"
            rf"(?:</(?P=t){_TAG_REST}|$)"
        )
    return "|".join(alternatives)


_tag_body_re = re.compile(_TAG_BODY, re.ASCII)
_tag_body_bytes_re = re.compile(_TAG_BODY.encode())


def _tag_text_has(
    text: AnyStr, tag: re.Pattern[AnyStr], word: re.Pattern[AnyStr]
) -> bool:
    """Return whether the text after the name of some *tag* in *text*, read as
    the scans below read a <base> or <meta>, has a match of *word*.

    The scans walk the attributes of every tag, so that a <base> or <meta>
    written inside one is not read, which costs several times a search for the
    tag name. They only act on a tag whose own text spells *word*, wherever the
    tag sits, so a document with none can skip them at the cost of that search.
    """
    body: re.Pattern[Any] = (
        _tag_body_re if isinstance(text, str) else _tag_body_bytes_re
    )
    # The body pattern matches the empty string, so match() always succeeds.
    return any(
        word.search(body.match(text, m.end()).group())  # type: ignore[union-attr]
        for m in tag.finditer(text)
    )


_base_bytes_re = re.compile(rb"<base", re.IGNORECASE)
_base_start_re = re.compile(r"<base[\t\n\f\r /]", re.IGNORECASE | re.ASCII)
_href_re = re.compile("href", re.IGNORECASE | re.ASCII)
# Scan for <base> tags, consuming comments and <script>/<noscript> content
# (where a browser never parses tags) along the way. Ignorable regions come
# first in the alternation, so a <base> inside one is consumed before it can
# match; unterminated regions swallow the rest of the document, as a browser
# does. Their content is consumed in runs of characters that cannot start the
# closing delimiter, so that the large inline scripts of real pages cost a
# tight loop per run rather than a match attempt per character. The start and
# end tags need the tag name followed by HTML whitespace, "/" or ">".
#
# The text of a <base> tag after its name is captured whole and its attributes
# are then read one by one, as for <meta>. The name ends at HTML whitespace or
# "/", e.g. <base/href="...">; "\s" would also take "\v", which continues the
# name instead. Any other tag is consumed whole, so that a <base> written
# inside one of its quoted attribute values is not read.
_base_scan_re = re.compile(
    rf"""
      {_COMMENT}
    | {_ignored_tags_source(("script", "noscript"))}
    | <base[\t\n\f\r /](?P<attrs>{_TAG_BODY})
    | {_OTHER_TAG}
    """,
    re.IGNORECASE | re.DOTALL | re.VERBOSE | re.ASCII,
)


# The refresh payload: ``3; url=...``. The url= part is required.
# The interval is ASCII digits only, and the separator after it is ";", ","
# or ASCII whitespace, as in the HTML refresh steps. The two separator
# alternatives keep their whitespace runs from overlapping, so that matching
# stays linear.
_meta_refresh_content_re = re.compile(
    r"\s*(?P<int>([0-9]*\.)?[0-9]+)(?:\s*[;,]\s*|\s+)url=\s*(?P<url>.*)",
    re.DOTALL | re.IGNORECASE | re.ASCII,
)

_CDATA_START = "<![CDATA["
_CDATA_END = "]]>"
_tags_re = re.compile(
    rf"""
      </?(?P<named>{_TAG_NAME})
                    # a tag named the way an HTML element is, whose quoted
      {_TAG_BODY}>  # attribute values are read whole
    |
    </?             # opening angle bracket, optional slash for a closing tag
    (?P<name>[^ <>/][^\t\n\f\r <>/]*+)
                    # tag name (captured): a run of non-space, non-bracket chars,
                    # ended by any HTML whitespace after its first char,
                    # possessive so that it can't give characters back to the
                    # run below and backtrack quadratically on an unterminated
                    # tag (a "<" with a long run and no ">")
    [^<>]*          # the rest of the tag: attributes, whitespace, etc.
    >               # closing angle bracket
    """,
    re.IGNORECASE | re.VERBOSE | re.ASCII,
)
_meta_start_re = re.compile(r"<meta[\t\n\f\r /]", re.IGNORECASE | re.ASCII)
_meta_start_bytes_re = re.compile(rb"<meta[\t\n\f\r /]", re.IGNORECASE)
_refresh_re = re.compile("refresh", re.IGNORECASE | re.ASCII)
_refresh_bytes_re = re.compile(b"refresh", re.IGNORECASE)


def _meta_scan_source(ignore_tags: tuple[str, ...]) -> str:
    # Scan for <meta> tags, consuming comments and the content of the ignored
    # tags along the way. Ignorable regions come first in the alternation, so a
    # <meta> inside one is consumed before it can match; unterminated regions
    # swallow the rest of the document, as a browser does. Their content is
    # consumed in runs of characters that cannot start the closing delimiter,
    # so that the large inline scripts of real pages cost a tight loop per run
    # rather than a match attempt per character. The start and end tags need the
    # tag name followed by HTML whitespace, "/" or ">".
    #
    # The <meta> body is matched without the closing angle bracket, which is
    # not required: a tag left unterminated by the next "<" or by the end of
    # the text is still parsed, as browsers do. As for <base>, the name ends at
    # HTML whitespace or "/". Any other tag is consumed whole, so that a <meta>
    # written inside one of its quoted attribute values is not read.
    alternatives = [_COMMENT]
    if ignore_tags:
        alternatives.append(_ignored_tags_source(ignore_tags))
    alternatives.append(rf"<meta[\t\n\f\r /](?P<attrs>{_TAG_BODY})")
    alternatives.append(_OTHER_TAG)
    return "|".join(alternatives)


@functools.lru_cache(maxsize=256)
def _build_meta_scan_pattern(ignore_tags: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(_meta_scan_source(ignore_tags), re.IGNORECASE | re.ASCII)


HTML5_WHITESPACE = " \t\n\r\x0c"


if cython.compiled:  # pragma: no cover
    # For short inputs the built-in substitutions avoid setting up a scan.
    _SHORT_TEXT = 256

    @cython.cfunc
    @cython.inline
    @cython.annotation_typing(True)
    def _dense(count: cython.Py_ssize_t, pos: cython.Py_ssize_t) -> cython.bint:
        """Switch to bulk substitution for frequent matches."""
        # Sample 64 candidates so a short cluster at the start has less weight.
        # Below 32 characters per candidate, processing small slices adds up.
        return count >= 64 and count > pos // 32

    @cython.cfunc
    @cython.annotation_typing(True)
    def _sub_markup(
        text: str,
        prefix: str,
        pattern: re.Pattern[str],
        replace: Callable[[re.Match[str]], str] | None,
    ) -> str:
        """Skip plain text and match only at the next literal prefix."""
        size: cython.Py_ssize_t = len(text)
        pos: cython.Py_ssize_t = 0
        last: cython.Py_ssize_t = 0
        start: cython.Py_ssize_t
        parts: list[str] = []
        first: cython.int = PyUnicode_READ_CHAR(prefix, 0)
        candidates: cython.Py_ssize_t = 0
        while (start := PyUnicode_FindChar(text, first, pos, size, 1)) >= 0:
            candidates += 1
            if _dense(candidates, start):
                parts.append(pattern.sub(replace or "", text[last:]))
                return "".join(parts)
            if len(prefix) > 1 and not text.startswith(prefix, start):
                pos = start + 1
                continue
            match = pattern.match(text, start)
            if match is None:
                pos = start + 1
                continue
            if last < start:
                parts.append(text[last:start])
            if replace is not None:
                parts.append(replace(match))
            last = pos = match.end()
        if not last:
            return text
        parts.append(text[last:])
        return "".join(parts)


def replace_entities(
    text: str | bytes,
    keep: Iterable[str] = (),
    remove_illegal: bool = True,
    encoding: str = "utf-8",
) -> str:
    r"""Remove entities from the given `text` by converting them to their
    corresponding unicode character.

    `text` can be a unicode string or a byte string encoded in the given
    `encoding` (which defaults to 'utf-8').

    If `keep` is passed (with a list of entity names) those entities will
    be kept (they won't be removed).

    It supports both numeric entities (``&#nnnn;`` and ``&#hhhh;``)
    and named entities (such as ``&nbsp;`` or ``&gt;``).

    If `remove_illegal` is ``True``, entities that can't be converted are removed.
    If `remove_illegal` is ``False``, entities that can't be converted are kept "as
    is". For more information see the tests.

    Always returns a unicode string (with the entities removed).

    >>> import w3lib.html
    >>> w3lib.html.replace_entities(b'Price: &pound;100')
    'Price: \xa3100'
    >>> print(w3lib.html.replace_entities(b'Price: &pound;100'))
    Price: £100
    >>>

    """

    keep = frozenset(keep)

    def convert_entity(m: re.Match[str]) -> str:
        if entity_name := m["named"]:
            if keep and entity_name.lower() in keep:
                return m[0]
            # The named character reference table is looked up as written: it
            # is case-sensitive, and only its legacy entries resolve without
            # the semicolon.
            # https://html.spec.whatwg.org/commit-snapshots/3e7b72c44ce144cee7db859cd0647af6646b6793/#named-character-reference-state
            replacement = html5.get(entity_name + m["semicolon"])
            if replacement is not None:
                return replacement
        else:
            number = int(dec, 10) if (dec := m["dec"]) else int(m["hex"], 16)
            # A null or surrogate reference is a parse error that the tokenizer
            # resolves to U+FFFD; chr() would instead emit a NUL or a lone
            # surrogate, which is not a Unicode scalar value and fails to
            # encode. Out-of-range references keep the remove_illegal handling.
            # https://html.spec.whatwg.org/commit-snapshots/3e7b72c44ce144cee7db859cd0647af6646b6793/#numeric-character-reference-end-state
            if number == 0 or 0xD800 <= number <= 0xDFFF:
                return "\ufffd"
            # Numeric character references in the 80-9F range are typically
            # interpreted by browsers as representing the characters mapped
            # to bytes 80-9F in the Windows-1252 encoding. For more info
            # see: http://en.wikipedia.org/wiki/Character_encodings_in_HTML
            try:
                if 0x80 <= number <= 0x9F:
                    return bytes((number,)).decode("cp1252")
                return chr(number)
            except (ValueError, OverflowError):
                pass

        return "" if remove_illegal and m["semicolon"] else m[0]

    utext = to_unicode(text, encoding)
    if (
        cython.compiled and PyUnicode_CheckExact(utext) and len(utext) > _SHORT_TEXT
    ):  # pragma: no cover
        return _sub_markup(utext, "&", _ent_re, convert_entity)
    return _ent_re.sub(convert_entity, utext)


def has_entities(text: str | bytes, encoding: str | None = None) -> bool:
    return bool(_ent_re.search(to_unicode(text, encoding)))


if cython.compiled:  # pragma: no cover

    @cython.cfunc
    @cython.inline
    @cython.annotation_typing(True)
    def _simple_tag_end(
        text: str, pos: cython.Py_ssize_t, size: cython.Py_ssize_t
    ) -> cython.Py_ssize_t:
        """Return the end of a simple tag, or -1 to use the full grammar."""
        char: cython.int
        quote: cython.int = 0
        after_equals: cython.bint = False
        while pos < size:
            char = PyUnicode_READ_CHAR(text, pos)
            pos += 1
            if char == ord(">"):
                return -1 if quote else pos
            if char == ord("<"):
                return -1
            if quote:
                if char == quote:
                    quote = 0
                continue
            if after_equals:
                if char == 32 or 9 <= char <= 13:
                    continue
                if char == ord('"') or char == ord("'"):
                    quote = char
            after_equals = char == ord("=")
        return -1

    @cython.cfunc
    @cython.annotation_typing(True)
    def _replace_tags(text: str, token: str, pattern: re.Pattern[str]) -> str:
        """Both tag patterns agree on simple tags starting with an ASCII letter."""
        size: cython.Py_ssize_t = len(text)
        pos: cython.Py_ssize_t = 0
        last: cython.Py_ssize_t = 0
        start: cython.Py_ssize_t
        end: cython.Py_ssize_t
        char: cython.int
        parts: list[str] = []
        fallbacks: cython.Py_ssize_t = 0
        while (start := PyUnicode_FindChar(text, ord("<"), pos, size, 1)) >= 0:
            pos = start + 1
            if pos == size:
                break
            if PyUnicode_READ_CHAR(text, pos) == ord("/"):
                pos += 1
                if pos == size:
                    break
            char = PyUnicode_READ_CHAR(text, pos)
            end = -1
            if ord("A") <= char <= ord("Z") or ord("a") <= char <= ord("z"):
                end = _simple_tag_end(text, pos + 1, size)
            if end < 0:
                fallbacks += 1
                if _dense(fallbacks, start):
                    return pattern.sub(token.replace("\\", r"\\"), text)
                match = pattern.match(text, start)
                if match is None:
                    continue
                end = match.end()
            if last < start:
                parts.append(text[last:start])
            if token:
                parts.append(token)
            last = pos = end
        if not last:
            return text
        parts.append(text[last:])
        return "".join(parts)


def replace_tags(
    text: str | bytes, token: str = "", encoding: str | None = None
) -> str:
    r"""Replace all markup tags found in the given `text` by the given token.
    By default `token` is an empty string so it just removes all tags.
    `token` is inserted literally.

    `text` can be a unicode string or a regular string encoded as `encoding`
    (or ``'utf-8'`` if `encoding` is not given.)

    Always returns a unicode string.

    Examples:

    >>> import w3lib.html
    >>> w3lib.html.replace_tags('This text contains <a>some tag</a>')
    'This text contains some tag'
    >>> w3lib.html.replace_tags('<p>Je ne parle pas <b>fran\xe7ais</b></p>', ' -- ', 'latin-1')
    ' -- Je ne parle pas  -- fran\xe7ais --  -- '
    >>>

    """

    utext = to_unicode(text, encoding)
    if (
        cython.compiled and PyUnicode_CheckExact(token) and PyUnicode_CheckExact(utext)
    ):  # pragma: no cover
        return _replace_tags(utext, token, _tag_re)

    # re.sub() processes backslash escapes in a string replacement, so double
    # them to insert the token literally.
    return _tag_re.sub(token.replace("\\", r"\\"), utext)


_REMOVECOMMENTS_RE = re.compile(_COMMENT)


def remove_comments(text: str | bytes, encoding: str | None = None) -> str:
    """Remove HTML Comments.

    >>> import w3lib.html
    >>> w3lib.html.remove_comments(b"test <!--textcoment--> whatever")
    'test  whatever'
    >>>

    """

    utext = to_unicode(text, encoding)
    if (
        cython.compiled and PyUnicode_CheckExact(utext) and len(utext) > _SHORT_TEXT
    ):  # pragma: no cover
        return _sub_markup(utext, "<!--", _REMOVECOMMENTS_RE, None)
    return _REMOVECOMMENTS_RE.sub("", utext)


def remove_tags(
    text: str | bytes,
    which_ones: Iterable[str] = (),
    keep: Iterable[str] = (),
    encoding: str | None = None,
) -> str:
    """Remove HTML Tags only.

    `which_ones` and `keep` are both tuples, there are four cases:

    ==============  ============= ==========================================
    ``which_ones``  ``keep``      what it does
    ==============  ============= ==========================================
    **not empty**   empty         remove all tags in ``which_ones``
    empty           **not empty** remove all tags except the ones in ``keep``
    empty           empty         remove all tags
    **not empty**   **not empty** not allowed
    ==============  ============= ==========================================


    Remove all tags:

    >>> import w3lib.html
    >>> doc = '<div><p><b>This is a link:</b> <a href="http://www.example.com">example</a></p></div>'
    >>> w3lib.html.remove_tags(doc)
    'This is a link: example'
    >>>

    Keep only some tags:

    >>> w3lib.html.remove_tags(doc, keep=('div',))
    '<div>This is a link: example</div>'
    >>>

    Remove only specific tags:

    >>> w3lib.html.remove_tags(doc, which_ones=('a','b'))
    '<div><p>This is a link: example</p></div>'
    >>>

    You can't remove some and keep some:

    >>> w3lib.html.remove_tags(doc, which_ones=('a',), keep=('p',))
    Traceback (most recent call last):
        ...
    ValueError: Cannot use both which_ones and keep
    >>>

    """
    tags = {tag.lower() for tag in which_ones} if which_ones else ()
    kept = {tag.lower() for tag in keep} if keep else ()

    if tags and kept:
        raise ValueError("Cannot use both which_ones and keep")

    utext = to_unicode(text, encoding)
    if not tags and not kept:
        if cython.compiled and PyUnicode_CheckExact(utext):  # pragma: no cover
            return _replace_tags(utext, "", _tags_re)
        return _tags_re.sub("", utext)

    def remove_tag(m: re.Match[str]) -> str:
        tag = (m["named"] or m["name"]).lower()
        should_remove = tag in tags if tags else tag not in kept
        return "" if should_remove else m[0]

    return _tags_re.sub(remove_tag, utext)


@functools.lru_cache(maxsize=256)
def _build_remove_tags_patterns(
    tags_tuple: tuple[str, ...],
) -> tuple[
    re.Pattern[str], re.Pattern[str], re.Pattern[str], dict[str, re.Pattern[str]]
]:
    """Return the patterns of an element, of a start tag, of a self-closing
    tag and, by lowercase tag name, of an end tag, for the tags in
    *tags_tuple*."""
    tags = "|".join(re.escape(tag) for tag in tags_tuple)
    # The end tag closes on the tag name followed by whitespace, "/" or ">",
    # so `</script >`, `</script\n>`, `</script/>` and `</script foo>` all end
    # the element, as browsers treat them. Requiring a bare `</tag>` left the
    # content (and anything it hides, e.g. a <meta refresh>) in place. The
    # trailing run stays [^<>]* so it can't cross into the next tag and match
    # super-linearly.
    pattern = rf"""
        <(?P<tag>{tags})(?=[\s/>])(?:{_TAG_BODY}>|[^<>]*>)
        .*?</(?P=tag)(?=[\s/>])[^<>]*>
        |
        <(?P<tag2>{tags})(?=[\s/>])(?:{_TAG_BODY}/>|[^<>]*/>)
    """
    element = re.compile(pattern, re.IGNORECASE | re.DOTALL | re.VERBOSE | re.ASCII)
    flags = re.IGNORECASE | re.ASCII
    start_tag = re.compile(rf"<(?P<tag>{tags})(?=[\s/>])", flags)
    self_closing_tag = re.compile(
        rf"<(?:{tags})(?=[\s/>])(?:{_TAG_BODY}/>|[^<>]*/>)", flags
    )
    end_tags = {
        tag.lower(): re.compile(rf"</{re.escape(tag)}(?=[\s/>])[^<>]*>", flags)
        for tag in tags_tuple
    }
    return element, start_tag, self_closing_tag, end_tags


if cython.compiled:  # pragma: no cover

    @cython.cfunc
    @cython.annotation_typing(True)
    def _closing_tag(
        text: str, pos: cython.Py_ssize_t, pattern: re.Pattern[str]
    ) -> re.Match[str] | None:
        end: cython.Py_ssize_t = _simple_tag_end(text, pos, len(text))
        return pattern.search(text, end) if end > 0 else None


@cython.locals(last=cython.Py_ssize_t, pos=cython.Py_ssize_t, output=list)
def _remove_elements(utext: str, tags_tuple: tuple[str, ...]) -> str:
    """Return *utext* without the elements of the tags in *tags_tuple*."""
    element, start_tag, self_closing_tag, end_tags = _build_remove_tags_patterns(
        tags_tuple
    )
    # The element pattern scans a text at most once from each start tag, so
    # on a short text it can run on its own at a bounded cost, without the
    # overhead of the loop below. Checking the length, unlike counting the
    # start tags, does not scan the text.
    if len(utext) <= 256:
        return element.sub("", utext)
    # The element pattern scans for an end tag from every start tag, to the
    # end of the text when there is none, so a text of many unclosed tags
    # would cost a scan of the rest of the text per tag. Once that scan has
    # failed from a start tag (whether or not its self-closing form matched
    # after it) and no end tag of its name follows, no later start tag of
    # that name has one either, so from then on only their self-closing
    # form, all that the element pattern could still match, is tried. The
    # end tag found after a start tag that formed no element with one is
    # kept, so that the start tags before it do not search for it again.
    output: list[str] = []
    last = pos = 0
    next_end_tag: dict[str, re.Match[str] | None] = {}
    if cython.compiled:  # pragma: no cover
        simple = PyUnicode_CheckExact(utext) and all(t.isascii() for t in tags_tuple)
    while (start := start_tag.search(utext, pos)) is not None:
        pos = start.start()
        tag = start.group("tag").lower()
        if tag in next_end_tag and next_end_tag[tag] is None:
            match = self_closing_tag.match(utext, pos)
        elif (
            cython.compiled
            and simple
            and tag not in next_end_tag
            and (end_tag := _closing_tag(utext, start.end(), end_tags[tag]))
        ):  # pragma: no cover
            match = end_tag
        else:
            match = element.match(utext, pos)
            if match is None or match.group("tag2") is not None:
                end_tag = next_end_tag.get(tag)
                if end_tag is None or end_tag.start() < pos:
                    next_end_tag[tag] = end_tags[tag].search(utext, pos)
        if match is None:
            pos += 1
            continue
        output.append(utext[last:pos])
        last = pos = match.end()
    output.append(utext[last:])
    return "".join(output)


def remove_tags_with_content(
    text: str | bytes, which_ones: Iterable[str] = (), encoding: str | None = None
) -> str:
    """Remove tags and their content.

    `which_ones` is a tuple of which tags to remove including their content.
    If is empty, returns the string unmodified.

    >>> import w3lib.html
    >>> doc = '<div><p><b>This is a link:</b> <a href="http://www.example.com">example</a></p></div>'
    >>> w3lib.html.remove_tags_with_content(doc, which_ones=('b',))
    '<div><p> <a href="http://www.example.com">example</a></p></div>'
    >>>

    """

    utext = to_unicode(text, encoding)

    if not which_ones:
        return utext

    return _remove_elements(utext, tuple(sorted(set(which_ones))))


_DEFAULT_ESCAPE_CHARS = ("\n", "\t", "\r")


if cython.compiled:  # pragma: no cover

    @cython.cfunc
    @cython.inline
    @cython.annotation_typing(True)
    def _find_or_end(
        text: str, char: cython.int, pos: cython.Py_ssize_t, size: cython.Py_ssize_t
    ) -> cython.Py_ssize_t:
        index: cython.Py_ssize_t = PyUnicode_FindChar(text, char, pos, size, 1)
        return index if index >= 0 else size

    @cython.cfunc
    @cython.annotation_typing(True)
    def _strip_escapes(text: str) -> str | None:
        """Track the next occurrence of each escape and copy each run once."""
        size: cython.Py_ssize_t = len(text)
        lf: cython.Py_ssize_t = _find_or_end(text, 10, 0, size)
        tab: cython.Py_ssize_t = _find_or_end(text, 9, 0, size)
        cr: cython.Py_ssize_t = _find_or_end(text, 13, 0, size)
        pos: cython.Py_ssize_t = 0
        start: cython.Py_ssize_t
        parts: list[str] = []
        escapes: cython.Py_ssize_t = 0
        while (start := min(lf, tab, cr)) < size:
            escapes += 1
            if _dense(escapes, start):
                return None
            if pos < start:
                parts.append(text[pos:start])
            pos = start + 1
            if start == lf:
                lf = _find_or_end(text, 10, pos, size)
            elif start == tab:
                tab = _find_or_end(text, 9, pos, size)
            else:
                cr = _find_or_end(text, 13, pos, size)
        if not pos:
            return text
        parts.append(text[pos:])
        return "".join(parts)


def replace_escape_chars(
    text: str | bytes,
    which_ones: Iterable[str] = _DEFAULT_ESCAPE_CHARS,
    replace_by: str | bytes = "",
    encoding: str | None = None,
) -> str:
    r"""Remove escape characters.

    `which_ones` is a tuple of which escape characters we want to remove.
    By default removes ``\n``, ``\t``, ``\r``.

    `replace_by` is the string to replace the escape characters by.
    It defaults to ``''``, meaning the escape characters are removed.

    """

    utext = to_unicode(text, encoding)
    if cython.compiled:  # pragma: no cover
        strip_defaults = (
            which_ones is _DEFAULT_ESCAPE_CHARS
            and PyUnicode_CheckExact(replace_by)
            and not replace_by
        )
        if strip_defaults and PyUnicode_CheckExact(utext) and len(utext) > _SHORT_TEXT:
            stripped = _strip_escapes(utext)
            if stripped is not None:
                return stripped
    for ec in which_ones:
        utext = utext.replace(ec, to_unicode(replace_by, encoding))
    return utext


def unquote_markup(
    text: str | bytes,
    keep: Iterable[str] = (),
    remove_illegal: bool = True,
    encoding: str | None = None,
) -> str:
    """
    This function receives markup as a text (always a unicode string or
    a UTF-8 encoded string) and does the following:

    1. removes entities (except the ones in `keep`) from any part of it
        that is not inside a CDATA
    2. searches for CDATAs and extracts their text (if any) without modifying it.
    3. removes the found CDATAs

    """

    keep = frozenset(keep)

    utext = to_unicode(text, encoding)
    ret = []
    offset = 0

    # Scan for CDATA sections linearly.
    while True:
        start = utext.find(_CDATA_START, offset)
        if start == -1:
            break
        data_start = start + len(_CDATA_START)
        end = utext.find(_CDATA_END, data_start)
        if end == -1:
            # Unterminated CDATA
            break

        if offset < start:
            ret.append(
                replace_entities(
                    utext[offset:start],
                    keep=keep,
                    remove_illegal=remove_illegal,
                )
            )

        ret.append(utext[data_start:end])
        offset = end + len(_CDATA_END)

    if offset < len(utext):
        ret.append(
            replace_entities(
                utext[offset:],
                keep=keep,
                remove_illegal=remove_illegal,
            )
        )

    return "".join(ret)


def _warn_relative_baseurl(function: str) -> None:
    warnings.warn(
        f"Passing a relative or empty baseurl to w3lib.html.{function}() is "
        "deprecated, pass the absolute URL of the document instead. In a "
        "future version, baseurl will be required, and a relative one will "
        "raise ValueError.",
        DeprecationWarning,
        stacklevel=1 if cython.compiled else 3,
    )


def get_base_url(
    text: str | bytes,
    baseurl: str | bytes = "",
    encoding: str = "utf-8",
    *,
    max_scan: int | None = None,
) -> str:
    """Return the base URL of the HTML *text*, as a web browser finds it.

    *baseurl* is the absolute URL of the document, which is also the result
    when *text* declares no usable base URL.
    """
    if max_scan is not None:
        warnings.warn(
            "The max_scan parameter of w3lib.html.get_base_url() is deprecated "
            "and ignored.",
            DeprecationWarning,
            stacklevel=1 if cython.compiled else 2,
        )
    url = to_unicode(baseurl, errors="percentencode")
    if _SCHEME_RE.match(url):
        nav = navigation(
            text,
            url,
            encoding if isinstance(text, bytes) else None,
            meta_refresh=False,
        )
        assert nav.base_url is not None
        return nav.base_url
    _warn_relative_baseurl("get_base_url")
    document_url = safe_url_string(baseurl)

    # Most documents declare no base url, so ruling one out in the bytes saves
    # decoding them. A hit falls through to the scan below, which decides: a
    # byte sequence that spells "<base" is not necessarily a tag, e.g. in a
    # multi-byte encoding it can be part of a character.
    if (
        isinstance(text, bytes)
        and _scannable(encoding)
        and not _base_bytes_re.search(text)
    ):
        return document_url

    utext = to_unicode(text, encoding)
    if _tag_text_has(utext, _base_start_re, _href_re):
        for m in _base_scan_re.finditer(utext):
            if (attrs := m.group("attrs")) is None:
                continue
            # iter_tag_attributes drops valueless attributes, but a valueless
            # href counts as one, so read the attributes here to see it.
            for attr in _attr_re.finditer(attrs):
                if attr["name"].lower() != "href":
                    continue
                # The first <base> with an href attribute sets the base URL,
                # and the first href of that tag is the one read; an empty or
                # valueless one leaves the fallback in place, so a later <base>
                # is not read either way.
                # https://html.spec.whatwg.org/commit-snapshots/3e7b72c44ce144cee7db859cd0647af6646b6793/#set-the-frozen-base-url
                value = attr["double"] or attr["single"] or attr["bare"] or ""
                if url := value.strip(HTML5_WHITESPACE):
                    # A URL that cannot be parsed also leaves the fallback in
                    # place, e.g. a relative URL against an opaque path such as
                    # "data:…", or a host with a forbidden code point.
                    try:
                        url = safe_url_string(
                            _urljoin(document_url, url), encoding=encoding
                        )
                    except ValueError:
                        return document_url
                    # So does a data: or javascript: URL.
                    if not url.startswith(("data:", "javascript:")):
                        return url
                return document_url
    return document_url


def _refresh(attrs: str, baseurl: str, encoding: str) -> tuple[float, str] | None:
    """Return the interval and absolute url of the refresh that *attrs*, the
    text of a <meta> tag after its name, declares, if it declares one."""
    has_refresh_pragma = False
    interval: float | None = None
    url: str | None = None
    for name, raw_value in iter_tag_attributes(attrs):
        # a reference is decoded into the value of its own attribute, so a
        # decoded quote or "=" is data, and a name is not decoded at all
        # https://html.spec.whatwg.org/commit-snapshots/3e7b72c44ce144cee7db859cd0647af6646b6793/#flush-code-points-consumed-as-a-character-reference
        value = replace_entities(raw_value) if "&" in raw_value else raw_value
        match name:
            case "http-equiv":
                if "refresh" in value.lower():
                    has_refresh_pragma = True
            case "content":
                if interval is None and (m := _meta_refresh_content_re.match(value)):
                    interval = float(m.group("int"))
                    url = m.group("url")

    if not has_refresh_pragma or interval is None:
        return None
    assert url is not None
    # A URL that cannot be parsed declares no refresh, so a later <meta> can.
    # https://html.spec.whatwg.org/commit-snapshots/3e7b72c44ce144cee7db859cd0647af6646b6793/#shared-declarative-refresh-steps
    try:
        return interval, safe_url_string(_urljoin(baseurl, url.strip(" \"'")), encoding)
    except ValueError:
        return None


_BROWSER_IGNORED_TAGS = frozenset(("script", "noscript", "template"))


def get_meta_refresh(
    text: str | bytes,
    baseurl: str = "",
    encoding: str = "utf-8",
    ignore_tags: Iterable[str] = ("script", "noscript"),
    *,
    max_scan: int | None = None,
) -> tuple[None, None] | tuple[float, str]:
    """Return ``(interval, url)`` for the meta refresh of the HTML *text*
    that a web browser follows, or ``(None, None)`` if there is none.

    *interval* is the delay in seconds, and *url* is the absolute URL to load,
    resolved against *baseurl*, the absolute URL of the document, and against
    a ``<base>`` element of *text*.

    ``<noscript>`` content counts only if *ignore_tags* does not contain
    ``"noscript"``, as in a browser with JavaScript disabled.
    """
    if max_scan is not None:
        warnings.warn(
            "The max_scan parameter of w3lib.html.get_meta_refresh() is "
            "deprecated and ignored.",
            DeprecationWarning,
            stacklevel=1 if cython.compiled else 2,
        )
    ignored = tuple(sorted({tag.lower() for tag in ignore_tags}))
    browser_tags = _BROWSER_IGNORED_TAGS.issuperset(ignored)
    if not browser_tags:
        warnings.warn(
            "Passing ignore_tags with tags other than 'script', 'noscript' and "
            "'template' to w3lib.html.get_meta_refresh() is deprecated, and "
            "will raise ValueError in a future version.",
            DeprecationWarning,
            stacklevel=1 if cython.compiled else 2,
        )
    absolute = _SCHEME_RE.match(baseurl)
    if not absolute:
        _warn_relative_baseurl("get_meta_refresh")
    if browser_tags and absolute:
        nav = navigation(
            text,
            baseurl,
            encoding if isinstance(text, bytes) else None,
            base_url=False,
            scripting="noscript" in ignored,
        )
        if nav.meta_refresh is None:
            return None, None
        return nav.meta_refresh.delay, nav.meta_refresh.url

    # Most documents declare no refresh, so ruling one out in the bytes saves
    # decoding them. A hit falls through to the scan of the decoded document,
    # which decides: a byte sequence that spells a tag is not necessarily one,
    # e.g. in a multi-byte encoding it can be part of a character.
    if (
        isinstance(text, bytes)
        and _scannable(encoding)
        and not _tag_text_has(text, _meta_start_bytes_re, _refresh_bytes_re)
    ):
        return None, None

    utext = to_unicode(text, encoding)
    if not _tag_text_has(utext, _meta_start_re, _refresh_re):
        return None, None

    for tag in _build_meta_scan_pattern(ignored).finditer(utext):
        attrs = tag.group("attrs")
        if attrs is None or "refresh" not in attrs.lower():
            continue
        if refresh := _refresh(attrs, baseurl, encoding):
            return refresh

    return None, None


def strip_html5_whitespace(text: str) -> str:
    r"""
    Strip all leading and trailing space characters (as defined in
    https://www.w3.org/TR/html5/infrastructure.html#space-character).

    Such stripping is useful e.g. for processing HTML element attributes which
    contain URLs, like ``href``, ``src`` or form ``action`` - HTML5 standard
    defines them as "valid URL potentially surrounded by spaces"
    or "valid non-empty URL potentially surrounded by spaces".

    >>> strip_html5_whitespace(' hello\n')
    'hello'
    """
    return text.strip(HTML5_WHITESPACE)
