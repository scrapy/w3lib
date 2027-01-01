import time
from collections.abc import Callable

import pytest

from w3lib.html import (
    get_base_url,
    get_meta_refresh,
    has_entities,
    remove_comments,
    remove_tags,
    remove_tags_with_content,
    replace_entities,
    replace_escape_chars,
    replace_tags,
    unquote_markup,
)


class TestRemoveEntities:
    def test_returns_unicode(self):
        # make sure it always return unicode
        assert isinstance(replace_entities(b"no entities"), str)
        assert isinstance(replace_entities(b"Price: &pound;100!"), str)
        assert isinstance(replace_entities("no entities"), str)
        assert isinstance(replace_entities("Price: &pound;100!"), str)

    def test_regular(self):
        # regular conversions
        assert replace_entities("As low as &#163;100!") == "As low as \xa3100!"
        assert replace_entities(b"As low as &pound;100!") == "As low as \xa3100!"
        assert (
            replace_entities(
                "redirectTo=search&searchtext=MR0221Y&aff=buyat&affsrc=d_data&cm_mmc=buyat-_-ELECTRICAL & SEASONAL-_-MR0221Y-_-9-carat gold &frac12;oz solid crucifix pendant"
            )
            == "redirectTo=search&searchtext=MR0221Y&aff=buyat&affsrc=d_data&cm_mmc=buyat-_-ELECTRICAL & SEASONAL-_-MR0221Y-_-9-carat gold \xbdoz solid crucifix pendant"
        )

    def test_keep_entities(self):
        # keep some entities
        assert (
            replace_entities(
                b"<b>Low &lt; High &amp; Medium &pound; six</b>", keep=["lt", "amp"]
            )
            == "<b>Low &lt; High &amp; Medium \xa3 six</b>"
        )
        assert (
            replace_entities(
                "<b>Low &lt; High &amp; Medium &pound; six</b>", keep=["lt", "amp"]
            )
            == "<b>Low &lt; High &amp; Medium \xa3 six</b>"
        )

    def test_illegal_entities(self):
        assert (
            replace_entities(
                "a &lt; b &illegal; c &#12345678; six", remove_illegal=False
            )
            == "a < b &illegal; c &#12345678; six"
        )
        assert (
            replace_entities(
                "a &lt; b &illegal; c &#12345678; six", remove_illegal=True
            )
            == "a < b  c  six"
        )
        assert replace_entities("x&#x2264;y") == "x\u2264y"
        assert replace_entities("x&#157;y") == "xy"
        assert replace_entities("x&#157;y", remove_illegal=False) == "x&#157;y"
        assert replace_entities("&#82179209091;") == ""
        assert (
            replace_entities("&#82179209091;", remove_illegal=False) == "&#82179209091;"
        )

    def test_browser_hack(self):
        # check browser hack for numeric character references in the 80-9F range
        assert replace_entities("x&#153;y", encoding="cp1252") == "x\u2122y"
        assert replace_entities("x&#x99;y", encoding="cp1252") == "x\u2122y"

    def test_keep_entities_iterator(self):
        assert (
            replace_entities("&pound; &amp; &lt; &amp;", keep=iter(["lt", "amp"]))
            == "\u00a3 &amp; &lt; &amp;"
        )

    def test_non_ascii_digits(self):
        # character references are ASCII digits only, so these are plain text
        assert (
            replace_entities("&#\u0666\u0660;script&#\u0666\u0662;")
            == "&#\u0666\u0660;script&#\u0666\u0662;"
        )
        assert replace_entities("&#x\u0663C;") == "&#x\u0663C;"
        assert replace_entities("&#\u0660\u0666\u0660;") == "&#\u0660\u0666\u0660;"
        # the named reference still ends where the ASCII digits do
        assert replace_entities("&nbsp\u0664;") == "\xa0\u0664;"

    def test_null_and_surrogate_references(self):
        # the tokenizer resolves a null or surrogate reference to U+FFFD; chr()
        # would emit a NUL or a lone surrogate, which cannot be UTF-8 encoded
        assert replace_entities("a&#0;b") == "a\ufffdb"
        assert replace_entities("a&#x0;b", remove_illegal=False) == "a\ufffdb"
        assert replace_entities("&#xD800;") == "\ufffd"
        assert replace_entities("&#xdfff;") == "\ufffd"
        assert replace_entities("&#55296;", remove_illegal=False) == "\ufffd"
        assert replace_entities("&#xD800") == "\ufffd"
        # the neighbours of the surrogate range are ordinary code points
        assert replace_entities("&#xD7FF;&#xE000;") == "\ud7ff\ue000"
        assert replace_entities("&#xD800;").encode("utf-8") == b"\xef\xbf\xbd"

    def test_named_reference_table(self):
        # names are matched case-sensitively: "&Lt;" is U+226A, and a spelling
        # the named character reference table does not contain, such as
        # "&lT;", is not a reference
        assert replace_entities("&Lt;&Gt;") == "\u226a\u226b"
        assert replace_entities("&lT;img&gT;", remove_illegal=False) == "&lT;img&gT;"
        for entity in ("&Quot;", "&Amp;", "&Nbsp;", "&copY;"):
            assert replace_entities(entity, remove_illegal=False) == entity
        # every name in the named character reference table resolves,
        # including the ones HTML 4 does not define
        assert replace_entities("&apos;&excl;&grave;&lpar;&rpar;&sol;") == "'!`()/"
        assert replace_entities("&NotEqualTilde;") == "\u2242\u0338"

    def test_missing_semicolon(self):
        for entity, result in (
            ("&lt&lt!", "<<!"),
            ("&LT!", "<!"),
            ("&#X41 ", "A "),
            ("&#x41!", "A!"),
            ("&#x41h", "Ah"),
            ("&#65!", "A!"),
            ("&#65x", "Ax"),
            ("&sup3!", "\u00b3!"),
            ("&Aacute!", "\u00c1!"),
            ("&#9731!", "\u2603!"),
            ("&#153", "\u2122"),
            ("&#x99", "\u2122"),
        ):
            assert replace_entities(entity, encoding="cp1252") == result
            assert replace_entities(f"x{entity}y", encoding="cp1252") == f"x{result}y"

    def test_encoding(self):
        assert (
            replace_entities(b"x\x99&#153;&#8482;y", encoding="cp1252")
            == "x\u2122\u2122\u2122y"
        )


# A quote opens an attribute value only right after "=". Anywhere else in a
# tag it is part of an attribute name or of an unquoted value, so it pairs with
# no later quote and the tag still ends at the first ">", as html.parser and
# libxml2 read these. Each case is the text of such a tag up to its ">", and
# the text that follows the element, which holds the quote that would pair.
_QUOTE_OUTSIDE_VALUE_POSITION = [
    pytest.param('<b "a', 'b">', id="attribute-name"),
    pytest.param("<b x=y'a", "b'>", id="unquoted-value"),
    pytest.param('<b x="y""a', 'b">', id="after-quoted-value"),
    pytest.param('<b/"a', 'b">', id="after-slash"),
]

# A "<" in a tag name or an attribute is part of the tag, so a browser reads
# each of these as a single tag with an onerror attribute, ending at its ">".
_LT_IN_TAG = [
    pytest.param("<img src=x onerror=f() <b>", id="attribute-name"),
    pytest.param("<img src=x<b onerror=f()>", id="unquoted-value"),
    pytest.param("<img<b src=x onerror=f()>", id="tag-name"),
    # The end tag of a raw text element is text of the tag like any other
    # attribute, since the tag is not in the content of such an element.
    pytest.param("<img src=x onerror=f() <b </title>", id="raw-text-end-tag"),
]

# Elements whose content is text and not markup, so that a "<" in it opens no
# tag and the markup written after it is text as well. A <plaintext> has no end
# tag, so its content is the rest of the text.
_RAW_TEXT_ELEMENT = [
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
]
# Such a content with what is left of it once the start tag is removed, where
# it is markup again. The end tag bounds it, so the "<b c" of "a<b c" is a tag
# that the content ends inside and keeps its text; a <plaintext> has no end
# tag, so its content runs to the end of the text and "<b c</plaintext>" is a
# complete tag in it.
_LT_IN_RAW_TEXT_ELEMENT = [
    pytest.param("iframe", "a<b c", id="iframe"),
    pytest.param("noembed", "a<b c", id="noembed"),
    pytest.param("noframes", "a<b c", id="noframes"),
    pytest.param("noscript", "a<b c", id="noscript"),
    pytest.param("plaintext", "a", id="plaintext"),
    pytest.param("script", "a<b c", id="script"),
    pytest.param("style", "a<b c", id="style"),
    pytest.param("textarea", "a<b c", id="textarea"),
    pytest.param("title", "a<b c", id="title"),
    pytest.param("xmp", "a<b c", id="xmp"),
]
# Such a content, with the "<" in each position of the tag it would be read as.
_LT_IN_RAW_TEXT_POSITION = [
    pytest.param("for(;i<n;i++){}", id="tag-name"),
    pytest.param("a<b c", id="attribute-name"),
    pytest.param("a<b c=d", id="unquoted-value"),
    pytest.param('a<b c="d', id="quoted-value"),
    # a "<" that no tag can be read from
    pytest.param("a< b", id="no-tag"),
]

# A raw text element kept inside a removed one, whose content stays the text it
# is to a browser, so that "<b c</style>" is not a tag of that content.
_KEPT_RAW_TEXT_ELEMENT = [
    pytest.param("script", "<script>for(;i<n;i++){}</script>", id="script"),
    pytest.param("style", "<style>a<b c</style>", id="style"),
]

# Markup where a browser has no raw text element at all: the start tag of one
# is text in a comment, and the content of a <style> in an <svg> is markup.
_NO_RAW_TEXT_ELEMENT = [
    pytest.param("<!-- <script> --><img src=x onerror=f()>", "<!--  -->", id="comment"),
    pytest.param(
        "<svg><style><img src=x onerror=f()></style></svg>", "", id="foreign-content"
    ),
]


class TestReplaceTags:
    def test_returns_unicode(self):
        # make sure it always return unicode
        assert isinstance(replace_tags(b"no entities"), str)
        assert isinstance(replace_tags("no entities"), str)

    def test_replace_tags(self):
        assert (
            replace_tags("This text contains <a>some tag</a>")
            == "This text contains some tag"
        )
        assert (
            replace_tags(b"This text is very im<b>port</b>ant", " ")
            == "This text is very im port ant"
        )

    def test_replace_tags_multiline(self):
        assert (
            replace_tags(b'Click <a class="one"\r\n href="url">here</a>')
            == "Click here"
        )

    @pytest.mark.parametrize("quote", ["<", ">"])
    def test_lt_gt_in_quoted_attribute_value(self, quote: str) -> None:
        assert replace_tags(f'x<img alt="a{quote}b" src=x>y') == "xy"

    @pytest.mark.parametrize(("tag", "text"), _QUOTE_OUTSIDE_VALUE_POSITION)
    def test_quote_outside_value_position(self, tag: str, text: str) -> None:
        assert replace_tags(f"{tag}><i>{text}") == text

    def test_non_ascii_whitespace_after_equals(self) -> None:
        # Only ASCII whitespace separates "=" from a quoted value, so U+00A0
        # leaves the value unquoted and the tag ends at the first ">", as in a
        # browser; treating the quote as opening a value would swallow the ">".
        assert replace_tags('a<img alt= "x>KEEP">b') == 'aKEEP">b'

    @pytest.mark.parametrize("space", ["\t", "\n", "\f", "\r"])
    def test_html_whitespace_after_tag_name(self, space: str) -> None:
        # Tab, LF, FF and CR end a tag name as a space does, so the quoted
        # value that follows is read whole.
        assert replace_tags(f'x<img{space}alt="a>b" src=x>y') == "xy"

    @pytest.mark.parametrize("token", ["\\", "\\1", "\\g<0>", "C:\\new"])
    def test_token_inserted_literally(self, token: str) -> None:
        assert replace_tags("a<b>c", token) == f"a{token}c"

    @pytest.mark.parametrize("tag", _LT_IN_TAG)
    def test_lt_in_tag(self, tag: str) -> None:
        assert replace_tags(f"a{tag}c") == "ac"

    def test_text_ends_inside_tag(self) -> None:
        # A tag that the text ends inside is left in place, and the tags after
        # its "<" are read as before.
        assert replace_tags('a<i x="<b>c</b>') == 'a<i x="c'

    def test_lt_that_opens_no_tag(self) -> None:
        assert replace_tags("a < b") == "a < b"

    @pytest.mark.parametrize(("tag", "text"), _LT_IN_RAW_TEXT_ELEMENT)
    def test_lt_in_raw_text_element(self, tag: str, text: str) -> None:
        assert replace_tags(f"<{tag}>a<b c</{tag}><p>Hi</p>") == f"{text}Hi"

    @pytest.mark.parametrize("content", _LT_IN_RAW_TEXT_POSITION)
    def test_lt_in_raw_text_position(self, content: str) -> None:
        assert replace_tags(f"<script>{content}</script><p>Hi</p>") == f"{content}Hi"

    def test_raw_text_without_lt(self) -> None:
        # Content with no "<" holds no tag and is not read again.
        assert replace_tags("<script>alert(1)</script><p>Hi</p>") == "alert(1)Hi"

    def test_lt_in_script_expression(self) -> None:
        # The content is markup once the start tag is gone, but only a tag
        # with the name of an HTML element is read there, so the "<" of "i<n"
        # keeps the script text around it and the one of "i<m&&m>" does not.
        html = "<script>for(i=0;i<n;i++){if(i<m&&m>0)f(i)}</script>"
        assert replace_tags(html) == "for(i=0;i<n;i++){if(i0)f(i)}"

    def test_tag_named_otherwise_in_raw_text_element(self) -> None:
        # A tag an element name does not name keeps the plain reading there, so
        # the "<" in it ends it and the <b> after it is read on its own.
        assert replace_tags("<script><x;y onclick=f() <b></script>") == (
            "<x;y onclick=f() "
        )

    def test_nested_raw_text_elements(self) -> None:
        # A start tag in the content opens no element, so "<b c</style>" is a
        # tag of the content and not the end tag of a <style>.
        assert replace_tags("<noscript><style>a<b c</style></noscript>") == "a"

    @pytest.mark.parametrize("tag", _RAW_TEXT_ELEMENT)
    def test_tag_in_raw_text_element(self, tag: str) -> None:
        assert replace_tags(f"<{tag}><img src=x onerror=f()></{tag}>") == ""

    @pytest.mark.parametrize("tag", _LT_IN_TAG)
    def test_lt_in_tag_in_raw_text_element(self, tag: str) -> None:
        # The content of the element is markup once its start tag is gone, so
        # a tag in it ends at its own ">" there as well.
        assert replace_tags(f"<script>{tag}x</script>") == "x"

    def test_tag_after_lt_in_raw_text_element(self) -> None:
        assert replace_tags("<title><img src=x onerror=f() <b>hi</b></title>") == "hi"

    @pytest.mark.parametrize(("html", "expected"), _NO_RAW_TEXT_ELEMENT)
    def test_no_raw_text_element(self, html: str, expected: str) -> None:
        assert replace_tags(html) == expected

    def test_raw_text_element_name_in_tag(self) -> None:
        # The name of a raw text element in an attribute opens no element, so
        # what follows the tag is markup.
        assert replace_tags("<b <script>x<i>y") == "xy"

    def test_replace_tags_no_catastrophic_backtracking(self):
        evil = "<a" * 50000
        start = time.process_time()
        assert replace_tags(evil) == evil  # incomplete tags (no ">") are untouched
        # every "<a" is an attribute name of the first one, up to the ">"
        assert replace_tags(evil + "<b>x</b>") == "x"
        assert replace_tags(evil + "</script>") == ""
        # the content of a raw text element is read in one pass as well, and a
        # start tag written in it opens no element to read again
        assert replace_tags(f"<script>{evil}</script>") == evil
        assert replace_tags("<script>" + "<script>" * 20000 + "</script>") == ""
        assert time.process_time() - start < 2


class TestRemoveComments:
    def test_returns_unicode(self):
        # make sure it always return unicode
        assert isinstance(remove_comments(b"without comments"), str)
        assert isinstance(remove_comments(b"<!-- with comments -->"), str)
        assert isinstance(remove_comments("without comments"), str)
        assert isinstance(remove_comments("<!-- with comments -->"), str)

    def test_no_comments(self):
        # text without comments
        assert remove_comments("text without comments") == "text without comments"

    def test_remove_comments(self):
        # text with comments
        assert remove_comments("<!--text with comments-->") == ""
        assert remove_comments("Hello<!--World-->") == "Hello"
        assert remove_comments("Hello<!--My\nWorld-->") == "Hello"

        assert remove_comments(b"test <!--textcoment--> whatever") == "test  whatever"
        assert (
            remove_comments(b"test <!--\ntextcoment\n--> whatever") == "test  whatever"
        )

        assert remove_comments(b"test <!--") == "test "

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("a<!-->b", "ab"),
            ("a<!--->b", "ab"),
            ("a<!---->b", "ab"),
            ("a<!-- x --!>b", "ab"),
            ("a<!----!>b", "ab"),
            ("a<!-- x --->b", "ab"),
            ("a<!-- x -- y --!x -->b", "ab"),
            # the dashes of "<!--" do not combine with a later "!>"
            ("a<!--!>b-->c", "ac"),
            ("a<!---!>b-->c", "ac"),
        ],
    )
    def test_comment_closers(self, text, expected):
        assert remove_comments(text) == expected


class TestRemoveTags:
    def test_returns_unicode(self):
        # make sure it always return unicode
        assert isinstance(remove_tags(b"no tags"), str)
        assert isinstance(remove_tags(b"no tags", which_ones=("p",)), str)
        assert isinstance(remove_tags(b"<p>one tag</p>"), str)
        assert isinstance(remove_tags(b"<p>one tag</p>", which_ones=("p",)), str)
        assert isinstance(remove_tags(b"<a>link</a>", which_ones=("b",)), str)
        assert isinstance(remove_tags("no tags"), str)
        assert isinstance(remove_tags("no tags", which_ones=("p",)), str)
        assert isinstance(remove_tags("<p>one tag</p>"), str)
        assert isinstance(remove_tags("<p>one tag</p>", which_ones=("p",)), str)
        assert isinstance(remove_tags("<a>link</a>", which_ones=("b",)), str)

    def test_iterator_arguments(self):
        doc = "<p>x</p><b>y</b>"
        assert remove_tags(doc, which_ones=iter(["p"])) == "x<b>y</b>"
        assert remove_tags(doc, keep=iter(["p"])) == "<p>x</p>y"
        assert remove_tags(doc, which_ones=iter([]), keep=iter([])) == "xy"
        with pytest.raises(ValueError, match="Cannot use both"):
            remove_tags(doc, which_ones=iter(["p"]), keep=iter(["b"]))

    def test_remove_tags_without_tags(self):
        # text without tags
        assert remove_tags("no tags") == "no tags"
        assert remove_tags("no tags", which_ones=("p", "b")) == "no tags"

    def test_remove_tags(self):
        # text with tags
        assert remove_tags("<p>one p tag</p>") == "one p tag"
        assert remove_tags("<p>one p tag</p>", which_ones=("b",)) == "<p>one p tag</p>"

        assert (
            remove_tags(
                "<b>not will removed</b><i>i will removed</i>", which_ones=("i",)
            )
            == "<b>not will removed</b>i will removed"
        )

    def test_remove_tags_with_attributes(self):
        # text with tags and attributes
        assert remove_tags('<p align="center" class="one">texty</p>') == "texty"
        assert (
            remove_tags('<p align="center" class="one">texty</p>', which_ones=("b",))
            == '<p align="center" class="one">texty</p>'
        )

    def test_remove_empty_tags(self):
        # text with empty tags
        assert remove_tags("a<br />b<br/>c") == "abc"
        assert remove_tags("a<br />b<br/>c", which_ones=("br",)) == "abc"

    def test_keep_argument(self):
        assert remove_tags("<p>a<br />b<br/>c</p>", keep=("br",)) == "a<br />b<br/>c"
        assert remove_tags("<p>a<br />b<br/>c</p>", keep=("p",)) == "<p>abc</p>"
        assert (
            remove_tags("<p>a<br />b<br/>c</p>", keep=("p", "br", "div"))
            == "<p>a<br />b<br/>c</p>"
        )

    def test_uppercase_tags(self):
        assert (
            remove_tags(
                "<foo></foo><bar></bar><baz/>", which_ones=("Foo", "BAR", "baZ")
            )
            == ""
        )
        assert (
            remove_tags(
                "<FOO></foO><BaR></bAr><BAZ/>", which_ones=("foo", "bar", "baz")
            )
            == ""
        )

    @pytest.mark.parametrize("quote", ["<", ">"])
    def test_lt_gt_in_quoted_attribute_value(self, quote: str) -> None:
        assert remove_tags(f'<p class="a{quote}b">txt</p>', which_ones=("p",)) == "txt"

    def test_non_ascii_whitespace_after_equals(self) -> None:
        # U+00A0 does not separate "=" from a quoted value, so the tag ends at
        # the first ">", as in a browser, rather than swallowing it.
        assert remove_tags('a<img alt= "x>KEEP">b') == 'aKEEP">b'

    @pytest.mark.parametrize("space", ["\t", "\n", "\f", "\r"])
    def test_html_whitespace_after_tag_name(self, space: str) -> None:
        # Tab, LF, FF and CR end a tag name as a space does, so the name is
        # matched against which_ones and keep, and a quoted value is read whole.
        assert (
            remove_tags(f'<script{space}src="x.js"></script>', which_ones=("script",))
            == ""
        )
        assert remove_tags(f'<p{space}class="a>b">txt</p>', which_ones=("p",)) == "txt"
        assert remove_tags(f"<x-y{space}z>t</x-y>", which_ones=("x-y",)) == "t"
        assert remove_tags(f"<b{space}z>t</b>", keep=("b",)) == f"<b{space}z>t</b>"
        # "</" followed by whitespace is a bogus comment, removed as before.
        assert remove_tags(f"a</{space}b>c") == "ac"

    @pytest.mark.parametrize(("tag", "text"), _QUOTE_OUTSIDE_VALUE_POSITION)
    def test_quote_outside_value_position(self, tag: str, text: str) -> None:
        # The kept tag ends at its ">", so the <i> that follows is removed
        # instead of being swallowed into it.
        assert remove_tags(f"{tag}><i>{text}", keep=("b",)) == f"{tag}>{text}"

    @pytest.mark.parametrize("tag", _LT_IN_TAG)
    def test_lt_in_tag(self, tag: str) -> None:
        # The tag ends at its own ">", not at the "<", so it is removed whole
        # instead of leaving the <img> and its onerror attribute in the text.
        assert remove_tags(f"a{tag}c</b>", keep=("b",)) == "ac</b>"
        assert remove_tags(f"a{tag}c") == "ac"

    def test_text_ends_inside_tag(self) -> None:
        assert remove_tags('a<i x="<b>c</b>') == 'a<i x="c'
        assert remove_tags('a<i x="<b>c</b>', keep=("b",)) == 'a<i x="<b>c</b>'

    @pytest.mark.parametrize(("tag", "text"), _LT_IN_RAW_TEXT_ELEMENT)
    def test_lt_in_raw_text_element(self, tag: str, text: str) -> None:
        html = f"<{tag}>a<b c</{tag}><p>Hi</p>"
        assert remove_tags(html, keep=(tag,)) == f"<{tag}>a<b c</{tag}>Hi"
        assert remove_tags(html) == f"{text}Hi"

    @pytest.mark.parametrize("tag", _RAW_TEXT_ELEMENT)
    def test_tag_in_raw_text_element(self, tag: str) -> None:
        # The content of the element is markup again once its start tag is
        # gone, so the tags written in it are removed as well.
        html = f"<{tag}><img src=x onerror=f()></{tag}>"
        assert remove_tags(html) == ""
        assert remove_tags(html, keep=("b",)) == ""
        assert remove_tags(html, keep=(tag,)) == f"<{tag}></{tag}>"

    @pytest.mark.parametrize("tag", _LT_IN_TAG)
    def test_lt_in_tag_in_raw_text_element(self, tag: str) -> None:
        # The content of the element is markup once its start tag is gone, so
        # a tag in it ends at its own ">" there as well, instead of leaving the
        # <img> and its onerror attribute in the text.
        assert remove_tags(f"<script>{tag}x</script>") == "x"
        assert remove_tags(f"<script>{tag}x</script>", keep=("b",)) == "x"

    def test_tag_after_lt_in_raw_text_element(self) -> None:
        # The tag after it in the content is read from its own "<", and kept.
        html = "<title><img src=x onerror=f() <b>hi</b></title>"
        assert remove_tags(html, keep=("b",)) == "hi</b>"

    @pytest.mark.parametrize(("html", "expected"), _NO_RAW_TEXT_ELEMENT)
    def test_no_raw_text_element(self, html: str, expected: str) -> None:
        assert remove_tags(html) == expected
        assert remove_tags(html, keep=("b",)) == expected

    def test_style_in_foreign_content(self) -> None:
        html = "<svg><style><img src=x onerror=f()></style></svg>"
        assert remove_tags(html, keep=("svg", "style")) == "<svg><style></style></svg>"

    def test_raw_text_element_name_in_tag(self) -> None:
        # The name of a raw text element in an attribute opens no element, so
        # what follows the tag is markup.
        assert remove_tags("<b <script>x<i>y", keep=("b",)) == "<b <script>xy"

    @pytest.mark.parametrize("content", _LT_IN_RAW_TEXT_POSITION)
    def test_lt_in_raw_text_position(self, content: str) -> None:
        # The "<" is text, so the tag read from it stops at the end tag of the
        # element instead of swallowing it and the markup after it.
        html = f"<script>{content}</script><p>Hi</p>"
        assert remove_tags(html, keep=("script",)) == f"<script>{content}</script>Hi"
        assert remove_tags(html) == f"{content}Hi"

    def test_raw_text_without_lt(self) -> None:
        # Content with no "<" holds no tag and is not read again.
        html = "<script>alert(1)</script><p>Hi</p>"
        assert remove_tags(html, keep=("script",)) == "<script>alert(1)</script>Hi"
        assert remove_tags(html) == "alert(1)Hi"

    def test_lt_in_script_expression(self) -> None:
        # Whether the start tag is kept or removed, only a tag with the name
        # of an HTML element is read in the content, so the "<" of "i<n" is
        # left with the script text around it and the one of "i<m&&m>" is not.
        html = "<script>for(i=0;i<n;i++){if(i<m&&m>0)f(i)}</script>"
        expected = "for(i=0;i<n;i++){if(i0)f(i)}"
        assert remove_tags(html, keep=("script",)) == f"<script>{expected}</script>"
        assert remove_tags(html) == expected

    def test_tag_named_otherwise_in_raw_text_element(self) -> None:
        # A tag an element name does not name keeps the plain reading there, so
        # the "<" in it ends it and the <b> after it is read on its own.
        assert remove_tags("<script><x;y onclick=f() <b></script>") == (
            "<x;y onclick=f() "
        )

    @pytest.mark.parametrize(("tag", "content"), _KEPT_RAW_TEXT_ELEMENT)
    def test_kept_raw_text_element_in_removed_one(self, tag: str, content: str) -> None:
        # The content of the kept element is still the text a browser reads it
        # as, up to its end tag, which no tag of that content swallows.
        html = f"<noscript>{content}</noscript><p>Hi</p>"
        assert remove_tags(html, keep=(tag,)) == f"{content}Hi"
        assert remove_tags(html, which_ones=("noscript", "p")) == f"{content}Hi"

    def test_nested_raw_text_elements(self) -> None:
        # A start tag in the content opens no element, so "<b c</style>" is a
        # tag of the content and not the end tag of a <style>.
        html = "<noscript><style>a<b c</style></noscript>"
        assert remove_tags(html, keep=("noscript", "style")) == html
        assert remove_tags(html) == "a"

    @pytest.mark.parametrize(
        "evil",
        [
            pytest.param("<a" * 30000, id="repeated-with-bracket"),
            pytest.param("<" + "a" * 400000, id="repeated-without-bracket"),
        ],
    )
    def test_remove_tags_no_catastrophic_backtracking(self, evil: str) -> None:
        start = time.process_time()
        assert remove_tags(evil) == evil
        assert remove_tags(evil + "<b>x</b>") == "x"
        assert remove_tags(evil + "</script>") == ""
        # the content of a raw text element is read in one pass as well, and a
        # start tag written in it opens no element to read again
        assert remove_tags(f"<script>{evil}</script>") == evil
        assert remove_tags("<script>" + "<script>" * 20000 + "</script>") == ""
        # the content of a kept element in a removed one is read in one pass too
        kept = "<script>" * 20000 + "</script>"
        assert remove_tags(f"<noscript>{kept}", keep=("script",)) == kept
        assert time.process_time() - start < 2


class TestRemoveTagsWithContent:
    def test_returns_unicode(self):
        # make sure it always return unicode
        assert isinstance(remove_tags_with_content(b"no tags"), str)
        assert isinstance(remove_tags_with_content(b"no tags", which_ones=("p",)), str)
        assert isinstance(
            remove_tags_with_content(b"<p>one tag</p>", which_ones=("p",)), str
        )
        assert isinstance(
            remove_tags_with_content(b"<a>link</a>", which_ones=("b",)), str
        )
        assert isinstance(remove_tags_with_content("no tags"), str)
        assert isinstance(remove_tags_with_content("no tags", which_ones=("p",)), str)
        assert isinstance(
            remove_tags_with_content("<p>one tag</p>", which_ones=("p",)), str
        )
        assert isinstance(
            remove_tags_with_content("<a>link</a>", which_ones=("b",)), str
        )

    def test_without_tags(self):
        # text without tags
        assert remove_tags_with_content("no tags") == "no tags"
        assert remove_tags_with_content("no tags", which_ones=("p", "b")) == "no tags"

    def test_with_tags(self):
        # text with tags
        assert remove_tags_with_content("<p>one p tag</p>") == "<p>one p tag</p>"
        assert remove_tags_with_content("<p>one p tag</p>", which_ones=("p",)) == ""

        assert (
            remove_tags_with_content(
                "<b>not will removed</b><i>i will removed</i>", which_ones=("i",)
            )
            == "<b>not will removed</b>"
        )

    def test_empty_tags(self):
        # text with empty tags
        assert remove_tags_with_content("<br/>a<br />", which_ones=("br",)) == "a"

    def test_tags_with_shared_prefix(self):
        # https://github.com/scrapy/w3lib/issues/114
        assert (
            remove_tags_with_content("<span></span><s></s>", which_ones=("s",))
            == "<span></span>"
        )

    def test_lt_in_quoted_attribute_value(self) -> None:
        assert (
            remove_tags_with_content(
                'head<div data-x="a<b">c</div>tail', which_ones=("div",)
            )
            == "headtail"
        )

    def test_gt_in_quoted_attribute_value(self) -> None:
        assert (
            remove_tags_with_content(
                'head<div data-x="a>b">c</div>tail', which_ones=("div",)
            )
            == "headtail"
        )

    def test_gt_in_quoted_attribute_value_self_closing(self) -> None:
        assert (
            remove_tags_with_content('<div data-x="a>b"/>tail', which_ones=("div",))
            == "tail"
        )

    @pytest.mark.parametrize(("tag", "text"), _QUOTE_OUTSIDE_VALUE_POSITION)
    def test_quote_outside_value_position(self, tag: str, text: str) -> None:
        # The element ends at the first </script>, and the second one, which a
        # tag read past its ">" would pair with the first, is left in place.
        tag = tag.replace("<b", "<script", 1)
        assert (
            remove_tags_with_content(
                f"{tag}><b>x</script>{text}<i>y</script>", which_ones=("script",)
            )
            == f"{text}<i>y</script>"
        )

    def test_no_catastrophic_backtracking(self) -> None:
        # "<script " has no ">", so it never completes an opening tag and the
        # close-tag scan is never entered
        evil = "<script " * 50000
        start = time.process_time()
        assert remove_tags_with_content(evil, which_ones=("script",)) == evil
        assert (
            remove_tags_with_content(
                evil + "<script>x</script>", which_ones=("script",)
            )
            == evil
        )
        assert time.process_time() - start < 2

    def test_no_catastrophic_backtracking_unclosed_tags(self) -> None:
        # Many *complete* opening tags with no closing tag: the close-tag scan
        # must not run to end-of-input from every one of them.
        evil = "<script>" * 20000
        start = time.process_time()
        assert remove_tags_with_content(evil, which_ones=("script",)) == evil
        # a self-closing tag after them is still removed, and so is the
        # element that the first opening tag forms with a closing tag
        assert (
            remove_tags_with_content(evil + "<script/>x", which_ones=("script",))
            == evil + "x"
        )
        assert (
            remove_tags_with_content(
                evil + "<script>x</script>y", which_ones=("script",)
            )
            == "y"
        )
        # the same with a "<" in a quoted attribute value, which the plain
        # reading of the opening tag cannot take in
        evil = '<script a="<">' * 20000
        assert remove_tags_with_content(evil, which_ones=("script",)) == evil
        # self-closing tags with no closing tag after them
        evil = "<script/>" * 20000
        assert remove_tags_with_content(evil, which_ones=("script",)) == ""
        assert time.process_time() - start < 2

    def test_end_tag_with_whitespace_or_attrs(self):
        # Browsers end an element on the tag name followed by whitespace, "/"
        # or ">", so these all close <script> and its content must be removed.
        for body in (
            "<script>x</script >",
            "<script>x</script\n>",
            "<script>x</script\t>",
            "<script>x</script/>",
            '<script>x</script foo="bar">',
            "<SCRIPT>x</SCRIPT >",
        ):
            assert remove_tags_with_content(body, which_ones=("script",)) == ""
        # A different tag name must not close it.
        assert (
            remove_tags_with_content(
                "<script>a</scriptx>b</script>", which_ones=("script",)
            )
            == ""
        )

    def test_end_tag_non_ascii_whitespace(self):
        # Only ASCII whitespace ends an element after its tag name, so U+00A0
        # after "</script" does not close it, as in a browser; closing there
        # would end the element early and leak the rest of its content.
        assert (
            remove_tags_with_content(
                "<script>keep</script >alert(1)</script>tail",
                which_ones=("script",),
            )
            == "tail"
        )

    def test_start_tag_name_boundary(self):
        # The tag name in the start tag must be followed by ASCII whitespace,
        # "/" or ">", so "<scriptä>" is a different element and is not removed,
        # as a browser keeps its content. A word boundary would end the name at
        # "t" and treat it as <script>.
        assert (
            remove_tags_with_content("<scriptä>x</script>y", which_ones=("script",))
            == "<scriptä>x</script>y"
        )


class TestReplaceEscapeChars:
    def test_returns_unicode(self):
        # make sure it always return unicode
        assert isinstance(replace_escape_chars(b"no ec"), str)
        assert isinstance(replace_escape_chars(b"no ec", replace_by="str"), str)
        assert isinstance(replace_escape_chars(b"no ec", replace_by="str"), str)
        assert isinstance(replace_escape_chars(b"no ec", which_ones=("\n", "\t")), str)
        assert isinstance(replace_escape_chars("no ec"), str)
        assert isinstance(replace_escape_chars("no ec", replace_by="str"), str)
        assert isinstance(replace_escape_chars("no ec", which_ones=("\n", "\t")), str)

    def test_without_escape_chars(self):
        # text without escape chars
        assert replace_escape_chars("no ec") == "no ec"
        assert replace_escape_chars("no ec", which_ones=("\n",)) == "no ec"

    def test_with_escape_chars(self):
        # text with escape chars
        assert replace_escape_chars("escape\n\n") == "escape"
        assert replace_escape_chars("escape\n", which_ones=("\t",)) == "escape\n"
        assert (
            replace_escape_chars("escape\tchars\n", which_ones=("\t",))
            == "escapechars\n"
        )
        assert (
            replace_escape_chars("escape\tchars\n", replace_by=" ") == "escape chars "
        )
        assert (
            replace_escape_chars("escape\tchars\n", replace_by="\xa3")
            == "escape\xa3chars\xa3"
        )
        assert (
            replace_escape_chars("escape\tchars\n", replace_by=b"\xc2\xa3")
            == "escape\xa3chars\xa3"
        )


class TestUnquoteMarkup:
    sample_txt1 = """<node1>hi, this is sample text with entities: &amp; &copy;
<![CDATA[although this is inside a cdata! &amp; &quot;]]></node1>"""
    sample_txt2 = (
        "<node2>blah&amp;blah<![CDATA[blahblahblah!&pound;]]>moreblah&lt;&gt;</node2>"
    )
    sample_txt3 = "something&pound;&amp;more<node3><![CDATA[things, stuff, and such]]>what&quot;ever</node3><node4"

    def test_returns_unicode(self):
        # make sure it always return unicode
        assert isinstance(unquote_markup(self.sample_txt1.encode("latin-1")), str)
        assert isinstance(unquote_markup(self.sample_txt2), str)

    def test_unquote_markup(self):
        assert (
            unquote_markup(self.sample_txt1)
            == """<node1>hi, this is sample text with entities: & \xa9
although this is inside a cdata! &amp; &quot;</node1>"""
        )

        assert (
            unquote_markup(self.sample_txt2)
            == "<node2>blah&blahblahblahblah!&pound;moreblah<></node2>"
        )

        assert (
            unquote_markup(self.sample_txt1 + self.sample_txt2)
            == """<node1>hi, this is sample text with entities: & \xa9
although this is inside a cdata! &amp; &quot;</node1><node2>blah&blahblahblahblah!&pound;moreblah<></node2>"""
        )

        assert (
            unquote_markup(self.sample_txt3)
            == 'something\xa3&more<node3>things, stuff, and suchwhat"ever</node3><node4'
        )

    def test_keep_entities_iterator(self):
        assert (
            unquote_markup("a&amp;b<![CDATA[x]]>c&amp;d", keep=iter(["amp"]))
            == "a&amp;bxc&amp;d"
        )

    def test_cdata_at_start(self):
        assert unquote_markup("<![CDATA[foo]]>bar") == "foobar"

    def test_adjacent_cdata(self):
        assert unquote_markup("<![CDATA[a]]><![CDATA[b]]>") == "ab"

    def test_cdata_at_end(self):
        assert unquote_markup("foo<![CDATA[bar]]>") == "foobar"

    def test_unterminated_cdata(self) -> None:
        assert unquote_markup("foo<![CDATA[bar") == "foo<![CDATA[bar"

    def test_no_cdata_catastrophic_backtracking(self) -> None:
        evil = "<![CDATA[x" * 200000
        start = time.process_time()
        assert unquote_markup(evil) == evil
        assert time.process_time() - start < 2


class TestGetBaseUrl:
    def test_get_base_url(self):
        baseurl = "https://example.org"

        text = """\
            <html>\
            <head><title>Dummy</title><base href='http://example.org/something' /></head>\
            <body>blahablsdfsal&amp;</body>\
            </html>"""
        assert get_base_url(text, baseurl) == "http://example.org/something"
        assert (
            get_base_url(text, baseurl.encode("ascii"))
            == "http://example.org/something"
        )

    def test_get_base_url_uppercase(self):
        assert (
            get_base_url("""<BASE HREF="http://example.org/">""", "https://example.org")
            == "http://example.org/"
        )

    def test_get_base_url_missing(self):
        assert (
            get_base_url(
                "<html><head></head><body></body></html>", "https://example.org"
            )
            == "https://example.org/"
        )

    @pytest.mark.parametrize("quote", ["<", ">"])
    def test_lt_gt_in_quoted_attribute_value(self, quote: str) -> None:
        assert (
            get_base_url(
                f'<base data-x="a{quote}b" href="http://example.org/">',
                "https://example.org/",
            )
            == "http://example.org/"
        )

    def test_get_base_url_href_attribute(self):
        baseurl = "https://example.org/"
        # Only an attribute named href sets the base URL: an attribute whose
        # name merely ends in "href" is not one, and the first href is the one
        # a browser reads.
        assert (
            get_base_url('<base data-href="http://evil.example/">', baseurl) == baseurl
        )
        assert (
            get_base_url(
                '<base href="http://example.org/found/" data-href="http://evil.example/">',
                baseurl,
            )
            == "http://example.org/found/"
        )
        assert (
            get_base_url(
                '<base href="http://example.org/found/" href="http://evil.example/">',
                baseurl,
            )
            == "http://example.org/found/"
        )
        assert (
            get_base_url("<base href=http://example.org/found/>", baseurl)
            == "http://example.org/found/"
        )

    def test_get_base_url_relative_href(self):
        baseurl = "https://example.org/a/b"
        assert get_base_url(r'<base href="\c\d">', baseurl) == "https://example.org/c/d"
        assert get_base_url('<base href="///example.com">', baseurl) == (
            "https://example.com/"
        )

    @pytest.mark.parametrize(
        ("href", "baseurl"),
        [
            # only a fragment can be resolved against an opaque path
            ("/a", "data:text/html,x"),
            ("a", "mailto:user@example.org"),
            # forbidden host code points in a non-special URL
            ("foo://a b/", "https://example.org/"),
            ("foo://a|b/", "https://example.org/"),
            # a host-less non-special URL with userinfo or a port
            ("foo://user@/a", "https://example.org/"),
            ("foo://:80/a", "https://example.org/"),
            ("https://example.com:80x/", "https://example.org/"),
            # an IPvFuture host, which is not a domain name without its brackets
            ("https://[v1.example.com]/", "https://example.org/"),
            ("http://[v1.example.com]/", "https://example.org/"),
        ],
    )
    def test_get_base_url_unparsable_href(self, href: str, baseurl: str) -> None:
        # A <base> whose URL cannot be parsed leaves the fallback in place, as
        # an empty one does, and a later <base> is not read either.
        assert get_base_url(f'<base href="{href}">', baseurl) == baseurl
        assert (
            get_base_url(
                f'<base href="{href}"><base href="https://evil.example/">', baseurl
            )
            == baseurl
        )

    @pytest.mark.parametrize(
        "href",
        [
            "javascript:alert(1)//",
            "JavaScript:/a/-alert(1)///",
            "java\tscript:alert(1)",
            "data:text/html,x",
            " DATA:,x",
        ],
    )
    def test_get_base_url_data_or_javascript_href(self, href: str) -> None:
        # A data: or javascript: base URL leaves the fallback in place, and a
        # later <base> is not read either.
        baseurl = "https://example.org/a/b"
        assert get_base_url(f'<base href="{href}">', baseurl) == baseurl
        assert (
            get_base_url(
                f'<base href="{href}"><base href="https://evil.example/">', baseurl
            )
            == baseurl
        )

    def test_get_base_url_fragment_against_opaque_path(self) -> None:
        assert (
            get_base_url('<base href="#a">', "mailto:user@example.org")
            == "mailto:user@example.org#a"
        )

    def test_get_base_url_empty_href(self):
        baseurl = "https://example.org/"
        # The first <base> with an href attribute sets the base URL, and an
        # empty one leaves the fallback in place, even if a later <base> has a
        # value; a <base> without href does not count.
        assert get_base_url('<base href="">', baseurl) == baseurl
        assert get_base_url('<base href=" \t\n">', baseurl) == baseurl
        assert get_base_url("<base href>", baseurl) == baseurl
        assert (
            get_base_url('<base href=""><base href="http://evil.example/">', baseurl)
            == baseurl
        )
        # A valueless href counts as an empty one, so it too freezes the base
        # URL and a later <base> is not read.
        assert (
            get_base_url('<base href><base href="http://evil.example/">', baseurl)
            == baseurl
        )
        assert (
            get_base_url(
                '<base target="_blank"><base href="http://example.org/found/">',
                baseurl,
            )
            == "http://example.org/found/"
        )

    def test_get_base_url_no_catastrophic_backtracking(self):
        prefix = "<base " * 30000
        start = time.process_time()
        assert get_base_url(prefix, "http://example.com/") == "http://example.com/"
        assert (
            get_base_url(
                prefix + '<base href="http://example.org/found/">',
                "http://example.com/",
            )
            == "http://example.org/found/"
        )
        assert time.process_time() - start < 2

    def test_base_url_in_comment(self):
        baseurl = "https://example.org/"
        for text in (
            """<!-- <base href="http://example.com/"/> -->""",
            """<!-- <base href="http://example.com/"/>""",
            """<!-- <base href="http://example.com/"/> --""",
        ):
            assert get_base_url(text, baseurl) == baseurl
        assert (
            get_base_url(
                """<!-- <!--  <base href="http://example.com/"/> -- -->  <base href="http://example_2.com/"/> """,
                baseurl,
            )
            == "http://example_2.com/"
        )

        assert (
            get_base_url(
                """<!-- <base href="http://example.com/"/> --> <!-- <base href="http://example_2.com/"/> --> <base href="http://example_3.com/"/>""",
                baseurl,
            )
            == "http://example_3.com/"
        )

    @pytest.mark.parametrize("comment", ["<!-->", "<!--->", "<!-- x --!>"])
    def test_base_url_after_comment(self, comment):
        html = f'{comment}<base href="http://example.com/">'
        assert get_base_url(html, "https://example.org") == "http://example.com/"

    def test_base_url_in_script(self):
        baseurl = "https://example.org"
        # A browser does not parse tags inside <script>/<noscript>, so a <base>
        # written there is ignored and relative URLs resolve against baseurl.
        assert (
            get_base_url(
                """<script>var t = "<base href='http://evil.example/'>";</script>""",
                baseurl,
            )
            == "https://example.org/"
        )
        assert (
            get_base_url(
                """<noscript><base href="http://evil.example/"></noscript>""",
                baseurl,
            )
            == "https://example.org/"
        )
        # a real <base> after the ignored one is still picked up
        assert (
            get_base_url(
                """<script><base href="http://evil.example/"></script>"""
                """<base href="http://example.org/found/">""",
                baseurl,
            )
            == "http://example.org/found/"
        )
        # an unterminated <script> swallows the rest of the document, as in a
        # browser
        assert (
            get_base_url(
                """<script><base href="http://evil.example/">""",
                baseurl,
            )
            == "https://example.org/"
        )
        assert (
            get_base_url(
                """<noscript foo="bar"><base href="http://evil.example/">""",
                baseurl,
            )
            == "https://example.org/"
        )

    def test_base_url_split_by_comment(self):
        # A comment inside the <base> tag is not stripped: browsers do not
        # parse comments within a tag, so the tag is broken and ignored.
        assert (
            get_base_url(
                """<base h<!--c-->ref="http://example.com/">""",
                "https://example.org",
            )
            == "https://example.org/"
        )

    def test_relative_url_with_absolute_path(self):
        baseurl = "https://example.org"
        text = """\
            <html>\
            <head><title>Dummy</title><base href='/absolutepath' /></head>\
            <body>blahablsdfsal&amp;</body>\
            </html>"""
        assert get_base_url(text, baseurl) == "https://example.org/absolutepath"

    def test_no_scheme_url(self):
        baseurl = "https://example.org"
        text = b"""\
            <html>\
            <head><title>Dummy</title><base href='//noscheme.com/path' /></head>\
            <body>blahablsdfsal&amp;</body>\
            </html>"""
        assert get_base_url(text, baseurl) == "https://noscheme.com/path"

    def test_attributes_before_href(self):
        baseurl = "https://example.org"

        text = """\
            <html>\
            <head><title>Dummy</title><base id='my_base_tag' href='http://example.org/something' /></head>\
            <body>blahablsdfsal&amp;</body>\
            </html>"""
        assert get_base_url(text, baseurl) == "http://example.org/something"

    def test_tag_name(self):
        baseurl = "https://example.org"

        text = """\
            <html>\
            <head><title>Dummy</title><basefoo href='http://example.org/something' /></head>\
            <body>blahablsdfsal&amp;</body>\
            </html>"""
        assert get_base_url(text, baseurl) == "https://example.org/"

    def test_get_base_url_utf8(self):
        baseurl = "https://example.org"

        text = """
            <html>
            <head><title>Dummy</title><base href='http://example.org/snowman\u2368' /></head>
            <body>blahablsdfsal&amp;</body>
            </html>"""
        assert get_base_url(text, baseurl) == "http://example.org/snowman%E2%8D%A8"

    def test_get_base_url_latin1(self):
        # page encoding does not affect URL path encoding before percent-escaping
        # we should still use UTF-8 by default
        baseurl = "https://example.org"

        text = """
            <html>
            <head><title>Dummy</title><base href='http://example.org/sterling\u00a3' /></head>
            <body>blahablsdfsal&amp;</body>
            </html>"""
        assert (
            get_base_url(text, baseurl, encoding="latin-1")
            == "http://example.org/sterling%C2%A3"
        )

    def test_get_base_url_latin1_percent(self):
        # non-UTF-8 percent-encoded characters sequence are left untouched
        baseurl = "https://example.org"

        text = """
            <html>
            <head><title>Dummy</title><base href='http://example.org/sterling%a3' /></head>
            <body>blahablsdfsal&amp;</body>
            </html>"""
        assert get_base_url(text, baseurl) == "http://example.org/sterling%a3"

    @pytest.mark.parametrize(
        ("encoding", "char"),
        [
            ("utf-8", "\u793e"),
            ("latin-1", "\u00e9"),
            ("shift_jis", "\u793e"),
            ("gb18030", "\u793e"),
            ("iso2022_jp", "\u793e"),
        ],
    )
    def test_get_base_url_bytes(self, encoding: str, char: str) -> None:
        baseurl = "https://example.org/"
        with_base = f"<html><head>{char}<base href='/path'></head></html>"
        without_base = f"<html><head>{char}</head></html>"
        assert (
            get_base_url(with_base.encode(encoding), baseurl, encoding)
            == get_base_url(with_base, baseurl, encoding)
            == "https://example.org/path"
        )
        assert (
            get_base_url(without_base.encode(encoding), baseurl, encoding)
            == get_base_url(without_base, baseurl, encoding)
            == baseurl
        )

    def test_get_base_url_spelled_by_characters(self) -> None:
        # These kanji encode to bytes that spell a <base> tag, which neither a
        # browser nor the scan of the decoded document sees.
        text = "<p>\u932b\u7648\u7dc7</p>"
        assert text.encode("iso2022_jp") == b"<p>\x1b$B<base>\x1b(B</p>"
        assert (
            get_base_url(text.encode("iso2022_jp"), "https://example.org", "iso2022_jp")
            == "https://example.org/"
        )

    def test_get_base_url_non_ascii_compatible(self) -> None:
        # UTF-16 writes ASCII characters as something else than their ASCII
        # bytes, so the document is decoded before it is scanned.
        text = "<base href='/path'>"
        assert (
            get_base_url(text.encode("utf-16"), "https://example.org", "utf-16")
            == "https://example.org/path"
        )

    def test_get_base_url_unknown_encoding(self) -> None:
        # The encoding is detected instead, as browsers do.
        assert (
            get_base_url(
                b"<base href='/path'>", "https://example.org", "not-an-encoding"
            )
            == "https://example.org/path"
        )

    def test_get_base_url_split_by_a_dropped_escape(self) -> None:
        # ESC ( B redesignates ASCII where ASCII is already in use, so it
        # divides the tag in the bytes but not in the document.
        raw = b'<ba\x1b(Bse href="/path">'
        assert raw.decode("iso2022_jp") == '<base href="/path">'
        assert (
            get_base_url(raw, "https://example.org", "iso2022_jp")
            == "https://example.org/path"
        )

    def test_get_base_url_non_ascii_whitespace(self) -> None:
        # U+3000 does not separate a tag name from its attributes.
        text = "<base\u3000href='/path'>"
        assert get_base_url(text, "https://example.org") == "https://example.org/"
        assert (
            get_base_url(text.encode(), "https://example.org") == "https://example.org/"
        )

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            # "/" and HTML whitespace end the tag name.
            ("<base/href='/path'>", "https://example.org/path"),
            ("<base\fhref='/path'>", "https://example.org/path"),
            # "\v" is no HTML whitespace, so it continues the tag name.
            ("<base\vhref='/path'>", "https://example.org/"),
        ],
    )
    def test_get_base_url_tag_name_end(self, text: str, expected: str) -> None:
        assert get_base_url(text, "https://example.org") == expected
        assert get_base_url(text.encode(), "https://example.org") == expected

    def test_get_base_url_attribute_non_html_whitespace(self) -> None:
        # Only HTML whitespace separates attributes, so after "\v" or U+00A0
        # the href is part of the data-x value, and U+00A0 before "=" is part
        # of the attribute name; a browser sees no href attribute in either.
        for text in (
            "<base data-x=a\x0bhref='https://other.example/'>",
            "<base data-x=a\xa0href='https://other.example/'>",
            "<base href\xa0='https://other.example/'>",
        ):
            assert get_base_url(text, "https://example.org") == "https://example.org/"
            assert (
                get_base_url(text.encode(), "https://example.org")
                == "https://example.org/"
            )

    def test_get_base_url_non_ascii_case_folding(self) -> None:
        # U+017F uppercases to "S", but it is no "s" in a tag name.
        text = "<ba\u017fe href='/path'>"
        assert get_base_url(text, "https://example.org") == "https://example.org/"
        assert (
            get_base_url(text.encode(), "https://example.org") == "https://example.org/"
        )

    def test_get_base_url_template(self) -> None:
        text = "<template><base href='/t/'></template><base href='/a/'>"
        assert get_base_url(text, "https://example.org") == "https://example.org/a/"


class TestGetMetaRefresh:
    def test_get_meta_refresh(self):
        baseurl = "http://example.org"
        body = """
            <html>
            <head><title>Dummy</title><meta http-equiv="refresh" content="5;url=http://example.org/newpage" /></head>
            <body>blahablsdfsal&amp;</body>
            </html>"""
        assert get_meta_refresh(body, baseurl) == (5, "http://example.org/newpage")

    def test_get_meta_refresh_relative_url(self):
        body = r"""<meta http-equiv="refresh" content="5;url=\\example.com\a">"""
        assert get_meta_refresh(body, "https://example.org/b") == (
            5,
            "https://example.com/a",
        )

    @pytest.mark.parametrize("url", ["https:example.com/a", "https:/example.com/a"])
    def test_get_meta_refresh_other_scheme_without_slashes(self, url):
        # A browser follows these to https://example.com/a; the base URL is
        # not used because the scheme differs from that of the base URL.
        body = f'<meta http-equiv="refresh" content="5;url={url}">'
        assert get_meta_refresh(body, "http://example.org/b") == (
            5,
            "https://example.com/a",
        )

    @pytest.mark.parametrize(
        ("url", "baseurl"),
        [
            # only a fragment can be resolved against an opaque path
            ("/a", "data:text/html,x"),
            ("a", "about:blank"),
            # forbidden host code points in a non-special URL
            ("foo://a b/", "https://example.org/"),
            ("foo://a|b/", "https://example.org/"),
            # a host-less non-special URL with userinfo or a port
            ("foo://user@/a", "https://example.org/"),
            ("foo://:80/a", "https://example.org/"),
            ("https://example.com:80x/", "https://example.org/"),
            # an IPvFuture host, which is not a domain name without its brackets
            ("https://[v1.example.com]/", "https://example.org/"),
            ("http://[v1.example.com]/", "https://example.org/"),
        ],
    )
    def test_get_meta_refresh_unparsable_url(self, url: str, baseurl: str) -> None:
        # A refresh whose URL cannot be parsed is not followed, but a later
        # one is.
        body = f'<meta http-equiv="refresh" content="5;url={url}">'
        assert get_meta_refresh(body, baseurl) == (None, None)
        body += '<meta http-equiv="refresh" content="3;url=https://example.com/">'
        assert get_meta_refresh(body, baseurl) == (3, "https://example.com/")

    def test_no_meta(self):
        assert get_meta_refresh(
            "<html><body>no meta here</body></html>", "http://example.org"
        ) == (None, None)

    def test_get_meta_refresh_unterminated_tag(self):
        baseurl = "http://example.org"
        body = """<meta http-equiv="refresh" content="5;url=newpage"</head>"""
        assert get_meta_refresh(body, baseurl) == (5, "http://example.org/newpage")
        # a tag cut by the end of the document is dropped, as in a browser
        assert get_meta_refresh(body[:-7], baseurl) == (None, None)

    def test_get_meta_refresh_meta_hidden_in_script(self):
        # A <meta refresh> that only exists as text inside a <script> closed
        # with a trailing-space end tag must be dropped with the script, the
        # same way a browser never acts on it.
        baseurl = "http://good.example/"
        body = (
            "<script>var x = "
            '\'<meta http-equiv="refresh" content="0;url=http://evil.example/">\';'
            "</script >"
        )
        assert get_meta_refresh(body, baseurl) == (None, None)

    def test_unterminated_ignored_tag(self):
        # an unterminated <script> swallows the rest of the document, as in a
        # browser
        body = """<script><meta http-equiv="refresh" content="0;url=http://evil.example/">"""
        assert get_meta_refresh(body, "http://good.example/") == (None, None)

    @pytest.mark.filterwarnings("ignore:Passing a relative:DeprecationWarning")
    @pytest.mark.parametrize(
        ("ignore_tags", "body", "expected"),
        [
            (("script",), "<script><!--<script></script>{meta}</script>", (None, None)),
            (("script",), "<noscript>{meta}</noscript>", (0.0, "http://evil.example/")),
            (("noscript",), "<noscript>{meta}</noscript>", (None, None)),
            (("noscript",), "<script>{meta}</script>", (0.0, "http://evil.example/")),
        ],
        ids=["script-only", "script-only-noscript", "no-script", "no-script-script"],
    )
    def test_ignore_tags_with_or_without_script(self, ignore_tags, body, expected):
        # Only "script" gets the script data states, so the ignored tags
        # pattern has one alternative for it and one for the other tags, and
        # either one stands on its own.
        body = body.format(
            meta='<meta http-equiv="refresh" content="0;url=http://evil.example/">'
        )
        kwargs = {"ignore_tags": ignore_tags}
        assert get_meta_refresh(body, "/a/", **kwargs) == expected
        assert get_meta_refresh(body.encode(), "/a/", **kwargs) == expected

    @pytest.mark.parametrize("quote", ["<", ">"])
    def test_lt_gt_in_quoted_attribute_value(self, quote: str) -> None:
        body = f'<meta data-x="a{quote}b" http-equiv="refresh" content="3;url=/next">'
        assert get_meta_refresh(body, "http://example.org") == (
            3.0,
            "http://example.org/next",
        )

    @pytest.mark.filterwarnings("ignore:Passing a relative:DeprecationWarning")
    @pytest.mark.parametrize("baseurl", ["", "http://example.org"])
    def test_get_meta_refresh_no_catastrophic_backtracking(self, baseurl):
        prefix = "<meta " * 80000
        start = time.process_time()
        assert get_meta_refresh(prefix, baseurl) == (None, None)
        assert get_meta_refresh(
            prefix
            + '<meta http-equiv="refresh" content="3; url=http://example.org/next/">',
            baseurl,
        ) == (3.0, "http://example.org/next/")
        assert time.process_time() - start < 2

    @pytest.mark.filterwarnings("ignore:Passing a relative:DeprecationWarning")
    # In a browser, the first http-equiv attribute, which is empty, wins.
    @pytest.mark.parametrize(
        ("baseurl", "found"),
        [("", (3.0, "http://example.org/next/")), ("http://example.org", (None, None))],
    )
    def test_get_meta_refresh_no_catastrophic_backtracking_single_tag(
        self, baseurl, found
    ):
        evil = "<meta " + "http-equiv refresh " * 50000 + ">"
        start = time.process_time()
        assert get_meta_refresh(evil, baseurl, ignore_tags=()) == (None, None)
        good = (
            "<meta "
            + "http-equiv refresh " * 50000
            + 'http-equiv="refresh" content="3;url=http://example.org/next/">'
        )
        assert get_meta_refresh(good, baseurl, ignore_tags=()) == found
        assert time.process_time() - start < 2

    def test_without_url(self):
        # a refresh without url reloads the document
        baseurl = "http://example.org"
        body = """<meta http-equiv="refresh" content="5" />"""
        assert get_meta_refresh(body, baseurl) == (5, "http://example.org/")

        body = """<meta http-equiv="refresh" content="5;
            url=http://example.org/newpage" /></head>"""
        assert get_meta_refresh(body, baseurl) == (5, "http://example.org/newpage")

    def test_separator_comma_or_whitespace(self):
        # The HTML shared declarative refresh steps accept ";", "," or ASCII
        # whitespace as the separator after the interval, so a browser follows
        # all of these.
        baseurl = "http://example.org"
        for content in (
            "0,url=http://example.org/newpage",
            "0 url=http://example.org/newpage",
            "0, url=http://example.org/newpage",
            "5 ; url=http://example.org/newpage",
        ):
            body = f'<meta http-equiv="refresh" content="{content}">'
            _, url = get_meta_refresh(body, baseurl)
            assert url == "http://example.org/newpage", content
        # Without any separator a browser does not refresh, so neither do we.
        body = '<meta http-equiv="refresh" content="0url=http://example.org/x">'
        assert get_meta_refresh(body, baseurl) == (None, None)

    def test_multiline(self):
        # meta refresh in multiple lines
        baseurl = "http://example.org"
        body = """<html><head>
               <META
               HTTP-EQUIV="Refresh"
               CONTENT="1; URL=http://example.org/newpage">"""
        assert get_meta_refresh(body, baseurl) == (1, "http://example.org/newpage")

    def test_entities_in_redirect_url(self):
        # entities in the redirect url
        baseurl = "http://example.org"
        body = """<meta http-equiv="refresh" content="3; url=&#39;http://www.example.com/other&#39;">"""
        assert get_meta_refresh(body, baseurl) == (3, "http://www.example.com/other")

    def test_entities_do_not_spell_out_attributes(self) -> None:
        # a reference is decoded into the value of its own attribute, so
        # neither of these tags carries an http-equiv attribute
        baseurl = "http://example.org"
        body = (
            '<meta data-x="&#34; http-equiv=&#34;refresh&#34;" '
            'content="0;url=http://evil.example/">'
        )
        assert get_meta_refresh(body, baseurl) == (None, None)
        body = '<meta http&#45;equiv="refresh" content="0;url=http://evil.example/">'
        assert get_meta_refresh(body, baseurl) == (None, None)
        # the real content attribute is read, not one a reference spells out
        body = (
            '<meta data-x="&#34; content=&#34;0;url=http://evil.example/&#34;" '
            'http-equiv="refresh" content="5;url=/next">'
        )
        assert get_meta_refresh(body, baseurl) == (5.0, "http://example.org/next")

    def test_non_ascii_digit_interval(self):
        # the interval is ASCII digits only, so this is not a refresh
        baseurl = "http://example.org"
        body = """<meta http-equiv="refresh" content="٥; url=http://example.org/x">"""
        assert get_meta_refresh(body, baseurl) == (None, None)

    def test_surrogate_reference_in_url(self):
        # a surrogate reference in the URL resolves to U+FFFD, as in a browser,
        # instead of a lone surrogate that safe_url_string cannot encode
        baseurl = "http://example.org"
        body = """<meta http-equiv="refresh" content="0;url=/a&#xD800;b">"""
        assert get_meta_refresh(body, baseurl) == (0, "http://example.org/a%EF%BF%BDb")

    def test_html5_named_reference_in_url(self):
        # "&sol;" decodes to "/" in the URL, so this is a scheme-relative
        # redirect to another host, as in a browser
        baseurl = "https://example.com/dir/page"
        body = """<meta http-equiv="refresh" content="0;url=&sol;&sol;other.example&sol;">"""
        assert get_meta_refresh(body, baseurl) == (0, "https://other.example/")

    def test_relative_redirects(self):
        # relative redirects
        baseurl = "http://example.com/page/this.html"
        body = """<meta http-equiv="refresh" content="3; url=other.html">"""
        assert get_meta_refresh(body, baseurl) == (
            3,
            "http://example.com/page/other.html",
        )

    def test_nonascii_url_utf8(self):
        # non-ascii chars in the url (utf8 - default)
        baseurl = "http://example.com"
        body = b"""<meta http-equiv="refresh" content="3; url=http://example.com/to\xc2\xa3">"""
        assert get_meta_refresh(body, baseurl) == (3, "http://example.com/to%C2%A3")

    def test_nonascii_url_latin1(self):
        # non-ascii chars in the url path (latin1)
        # should end up UTF-8 encoded anyway
        baseurl = "http://example.com"
        body = b"""<meta http-equiv="refresh" content="3; url=http://example.com/to\xa3">"""
        assert get_meta_refresh(body, baseurl, "latin1") == (
            3,
            "http://example.com/to%C2%A3",
        )

    def test_nonascii_url_latin1_query(self):
        # non-ascii chars in the url path and query (latin1)
        # the query is UTF-8 encoded, as in Firefox
        baseurl = "http://example.com"
        body = b"""<meta http-equiv="refresh" content="3; url=http://example.com/to\xa3?unit=\xb5">"""
        assert get_meta_refresh(body, baseurl, "latin1") == (
            3,
            "http://example.com/to%C2%A3?unit=%C2%B5",
        )

    def test_commented_meta_refresh(self):
        # html commented meta refresh header must not directed
        baseurl = "http://example.com"
        body = """<!--<meta http-equiv="refresh" content="3; url=http://example.com/">-->"""
        assert get_meta_refresh(body, baseurl) == (None, None)

    def test_html_comments_with_uncommented_meta_refresh(self):
        # html comments must not interfere with uncommented meta refresh header
        baseurl = "http://example.com"
        body = """<!-- commented --><meta http-equiv="refresh" content="3; url=http://example.com/">-->"""
        assert get_meta_refresh(body, baseurl) == (3, "http://example.com/")

    @pytest.mark.parametrize("comment", ["<!-->", "<!--->", "<!-- x --!>"])
    def test_meta_refresh_after_comment(self, comment):
        body = (
            f'{comment}<meta http-equiv="refresh" content="3; url=http://example.com/">'
        )
        assert get_meta_refresh(body, "http://example.com") == (
            3,
            "http://example.com/",
        )

    def test_float_refresh_intervals(self):
        # browsers drop the fraction of a refresh interval
        baseurl = "http://example.com"
        body = """<meta http-equiv="refresh" content=".1;URL=index.html" />"""
        assert get_meta_refresh(body, baseurl) == (0.0, "http://example.com/index.html")

        body = """<meta http-equiv="refresh" content="3.1;URL=index.html" />"""
        assert get_meta_refresh(body, baseurl) == (3.0, "http://example.com/index.html")

    def test_tag_name(self):
        baseurl = "http://example.org"
        body = """
            <html>
            <head><title>Dummy</title><metafoo http-equiv="refresh" content="5;url=http://example.org/newpage" /></head>
            <body>blahablsdfsal&amp;</body>
            </html>"""
        assert get_meta_refresh(body, baseurl) == (None, None)

    def test_leading_newline_in_url(self):
        baseurl = "http://example.org"
        body = """
        <html>
        <head><title>Dummy</title><meta http-equiv="refresh" content="0; URL=
http://www.example.org/index.php" />
        </head>
        </html>"""
        assert get_meta_refresh(body, baseurl) == (
            0.0,
            "http://www.example.org/index.php",
        )

    def test_inside_noscript(self):
        baseurl = "http://example.org"
        body = """
            <html>
            <head><noscript><meta http-equiv="refresh" content="0;url=http://example.org/javascript_required" /></noscript></head>
            </html>"""
        assert get_meta_refresh(body, baseurl) == (None, None)
        assert get_meta_refresh(body, baseurl, ignore_tags=()) == (
            0.0,
            "http://example.org/javascript_required",
        )

    def test_inside_script(self):
        baseurl = "http://example.org"
        body = """
            <html>
            <head><script>if(!foobar()){ $('<meta http-equiv="refresh" content="0;url=http://example.org/foobar_required" />').appendTo('body'); }</script></head>
            </html>"""
        assert get_meta_refresh(body, baseurl) == (None, None)
        assert get_meta_refresh(body, baseurl, ignore_tags=()) == (None, None)

    def test_redirections_in_different_ordering__in_meta_tag(self):
        baseurl = "http://localhost:8000"
        url1 = '<html><head><meta http-equiv="refresh" content="0;url=dummy.html"></head></html>'
        url2 = '<html><head><meta content="0;url=dummy.html" http-equiv="refresh"></head></html>'
        assert get_meta_refresh(url1, baseurl) == (
            0.0,
            "http://localhost:8000/dummy.html",
        )
        assert get_meta_refresh(url2, baseurl) == (
            0.0,
            "http://localhost:8000/dummy.html",
        )

    @pytest.mark.parametrize(
        "body",
        [
            '<meta http-equiv="refresh" class="content-meta" content="3; url=/next">',
            '<meta http-equiv="refresh" id="content1" content="3; url=/next">',
            '<meta http-equiv="refresh" name="content" content="3; url=/next">',
            '<meta name="content" content="3; url=/next" http-equiv="refresh">',
            '<meta data-refresh-content content="3; url=/next" http-equiv="refresh">',
            "<meta http-equiv=refresh content=3;url=/next>",
        ],
    )
    def test_attribute_containing_the_substring_content(self, body: str) -> None:
        assert get_meta_refresh(body, "http://example.org") == (
            3.0,
            "http://example.org/next",
        )

    def test_first_content_attribute_wins(self) -> None:
        baseurl = "http://example.org"
        body = '<meta http-equiv="refresh" content="junk" content="3; url=/next">'
        assert get_meta_refresh(body, baseurl) == (None, None)

    def test_http_equiv_without_refresh(self) -> None:
        # "refresh" elsewhere in the tag gets it scanned, but the pragma is
        # only the http-equiv attribute with refresh in its value
        baseurl = "http://example.org"
        body = '<meta http-equiv="content-type" content="3; url=/refresh">'
        assert get_meta_refresh(body, baseurl) == (None, None)
        body = '<meta http-equiv="content-type" http-equiv="refresh" content="3; url=/next">'
        assert get_meta_refresh(body, baseurl) == (None, None)

    def test_unquoted_whitespace(self) -> None:
        # content is "3;", a reload of the document
        body = "<meta http-equiv=refresh content=3; url=/next>"
        assert get_meta_refresh(body, "http://example.org") == (
            3.0,
            "http://example.org/",
        )

    def test_no_catastrophic_backtracking(self) -> None:
        # a long run of whitespace inside a refresh tag must be skipped in
        # one step, not retried from every position
        evil = '<meta http-equiv="refresh" ' + " " * 200000
        start = time.process_time()
        assert get_meta_refresh(evil + ">", "http://example.org") == (None, None)
        assert get_meta_refresh(
            evil + 'content="3; url=/next">', "http://example.org"
        ) == (3.0, "http://example.org/next")
        assert time.process_time() - start < 2

    def test_non_refresh_meta_is_skipped(self):
        baseurl = "http://example.org"
        body = """
            <html>
            <head>
                <meta name="viewport" content="width=device-width">
                <meta charset="utf-8">
                <meta http-equiv="refresh" content="2; url=/next">
            </head>
            </html>
        """
        assert get_meta_refresh(body, baseurl) == (
            2.0,
            "http://example.org/next",
        )

    @pytest.mark.parametrize(
        ("encoding", "char"),
        [
            ("utf-8", "\u793e"),
            ("latin-1", "\u00e9"),
            ("shift_jis", "\u793e"),
            ("gb18030", "\u793e"),
            ("iso2022_jp", "\u793e"),
        ],
    )
    def test_get_meta_refresh_bytes(self, encoding: str, char: str) -> None:
        baseurl = "http://example.org"
        with_refresh = (
            f"<html><head>{char}"
            "<meta http-equiv='refresh' content='3;url=/next'></head></html>"
        )
        without_refresh = f"<html><head>{char}</head></html>"
        assert (
            get_meta_refresh(with_refresh.encode(encoding), baseurl, encoding)
            == get_meta_refresh(with_refresh, baseurl, encoding)
            == (3.0, "http://example.org/next")
        )
        assert (
            get_meta_refresh(without_refresh.encode(encoding), baseurl, encoding)
            == get_meta_refresh(without_refresh, baseurl, encoding)
            == (None, None)
        )

    def test_get_meta_refresh_spelled_by_characters(self) -> None:
        # These kanji encode to bytes that spell "refresh", which neither a
        # browser nor the scan of the decoded document sees.
        text = "<p>\u9c5a\u80d9\u7e89\u8515</p>"
        assert text.encode("iso2022_jp") == b"<p>\x1b$Brefreshx\x1b(B</p>"
        assert get_meta_refresh(
            text.encode("iso2022_jp"), "http://example.org", "iso2022_jp"
        ) == (None, None)

    def test_get_meta_refresh_non_ascii_compatible(self) -> None:
        # UTF-16 writes ASCII characters as something else than their ASCII
        # bytes, so the document is decoded before it is scanned.
        body = "<meta http-equiv='refresh' content='3;url=/next'>"
        assert get_meta_refresh(
            body.encode("utf-16"), "http://example.org", "utf-16"
        ) == (3.0, "http://example.org/next")

    def test_get_meta_refresh_split_by_a_dropped_escape(self) -> None:
        # ESC ( B redesignates ASCII where ASCII is already in use, so it
        # divides the tag in the bytes but not in the document.
        raw = b'<me\x1b(Bta http-equiv="refresh" content="3;url=/next">'
        assert (
            raw.decode("iso2022_jp")
            == '<meta http-equiv="refresh" content="3;url=/next">'
        )
        assert get_meta_refresh(raw, "http://example.org", "iso2022_jp") == (
            3.0,
            "http://example.org/next",
        )

    def test_get_meta_refresh_non_ascii_whitespace(self) -> None:
        # U+3000 does not separate a tag name from its attributes.
        body = "<meta\u3000http-equiv='refresh' content='3;url=/next'>"
        assert get_meta_refresh(body, "http://example.org") == (None, None)
        assert get_meta_refresh(body.encode(), "http://example.org") == (None, None)

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            # "/" and HTML whitespace end the tag name.
            (
                "<meta/http-equiv='refresh'/content='3;url=/next'>",
                (3.0, "http://example.org/next"),
            ),
            (
                "<meta\fhttp-equiv='refresh' content='3;url=/next'>",
                (3.0, "http://example.org/next"),
            ),
            # "\v" is no HTML whitespace, so it continues the tag name.
            ("<meta\vhttp-equiv='refresh' content='3;url=/next'>", (None, None)),
        ],
    )
    def test_get_meta_refresh_tag_name_end(
        self, body: str, expected: tuple[float, str] | tuple[None, None]
    ) -> None:
        assert get_meta_refresh(body, "http://example.org") == expected
        assert get_meta_refresh(body.encode(), "http://example.org") == expected

    def test_get_meta_refresh_content_non_ascii_whitespace(self) -> None:
        # The refresh content is parsed with ASCII whitespace only, so U+00A0
        # around the interval leaves it unparsed, and after the ";" it starts
        # the URL.
        for content in (" 0;url=/next", "0 ;url=/next"):
            body = f"<meta http-equiv='refresh' content='{content}'>"
            assert get_meta_refresh(body, "http://example.org") == (None, None)
        body = "<meta http-equiv='refresh' content='0; url=/next'>"
        assert get_meta_refresh(body, "http://example.org") == (
            0.0,
            "http://example.org/%C2%A0url=/next",
        )
        # An ASCII-whitespace variant is still parsed.
        assert get_meta_refresh(
            "<meta http-equiv='refresh' content='0; url=/next'>", "http://example.org"
        ) == (0.0, "http://example.org/next")

    def test_get_meta_refresh_attribute_non_html_whitespace(self) -> None:
        # Only HTML whitespace separates attributes, so the content attribute
        # is part of the http-equiv value and the tag declares no refresh.
        for sep in ("\x0b", "\xa0", "\u3000"):
            body = f"<meta http-equiv=refresh{sep}content='0;url=/next'>"
            assert get_meta_refresh(body, "http://example.org") == (None, None)
            assert get_meta_refresh(body.encode(), "http://example.org") == (
                None,
                None,
            )

    def test_get_meta_refresh_non_ascii_case_folding(self) -> None:
        # U+017F uppercases to "S", but it is no "s" in a tag name, so this is
        # no <script> element and the browser parses the <meta> inside it.
        body = (
            "<\u017fcript>"
            "<meta http-equiv='refresh' content='3;url=/next'>"
            "</\u017fcript>"
        )
        assert get_meta_refresh(body, "http://example.org") == (
            3.0,
            "http://example.org/next",
        )

    def test_get_meta_refresh_like_a_browser(self) -> None:
        body = (
            b"<base href='/dir/'>"
            b"<meta http-equiv='refresh' content='2;url=a'>"
            b"<template><meta http-equiv='refresh' content='0;url=b'></template>"
            b"<noscript><meta http-equiv='refresh' content='0.5;url=c'></noscript>"
            b"<meta http-equiv='refresh' content='1;url=d'>"
        )
        baseurl = "http://example.org"
        assert get_meta_refresh(body, baseurl) == (1.0, "http://example.org/dir/d")
        assert get_meta_refresh(body, baseurl, ignore_tags=()) == (
            0.0,
            "http://example.org/dir/c",
        )

    def test_get_meta_refresh_deprecated_ignore_tags(self) -> None:
        body = (
            "<style><meta http-equiv='refresh' content='0;url=/a'></style>"
            "<meta http-equiv='refresh' content='3;url=/b'>"
        )
        with pytest.warns(DeprecationWarning, match="ignore_tags"):
            assert get_meta_refresh(
                body, "http://example.org", ignore_tags=["style"]
            ) == (
                3.0,
                "http://example.org/b",
            )

    def test_relative_baseurl_deprecated(self) -> None:
        with pytest.warns(DeprecationWarning, match="baseurl"):
            assert get_base_url("<base href='/a'>") == "/a"
        with pytest.warns(DeprecationWarning, match="baseurl"):
            assert get_meta_refresh(
                "<meta http-equiv='refresh' content='3;url=b'>", "/a/"
            ) == (3.0, "/a/b")


@pytest.mark.filterwarnings("ignore:Passing a relative:DeprecationWarning")
class TestRelativeBaseurl:
    @pytest.mark.parametrize(
        ("text", "encoding", "expected"),
        [
            (b"<p>", "utf-8", "/a/"),
            ("<p>".encode("utf-16"), "utf-16", "/a/"),
            ("<!-- <base href=/c> -->", "utf-8", "/a/"),
            ("<base><base target=x><base href=/c>", "utf-8", "/c"),
            ("<base href=javascript:x>", "utf-8", "/a/"),
            ('<base href="https://example.com:80x/">', "utf-8", "/a/"),
            ("<base href=' '><base href=/c>", "utf-8", "/a/"),
        ],
    )
    def test_get_base_url(
        self, text: str | bytes, encoding: str, expected: str
    ) -> None:
        assert get_base_url(text, "/a/", encoding) == expected

    @pytest.mark.parametrize(
        ("text", "encoding", "expected"),
        [
            (b"<p>", "utf-8", (None, None)),
            ("<p>".encode("utf-16"), "utf-16", (None, None)),
            (
                "<meta http-equiv=content-type content='3;url=/refresh'>",
                "utf-8",
                (None, None),
            ),
            ("<meta name=x http-equiv=refresh content=junk>", "utf-8", (None, None)),
            (
                "<meta http-equiv=refresh content='3;url=https://example.com:80x/'>",
                "utf-8",
                (None, None),
            ),
            (
                "<meta name=x http-equiv=refresh content='3;url=b'>",
                "utf-8",
                (3.0, "/a/b"),
            ),
        ],
    )
    def test_get_meta_refresh(
        self,
        text: str | bytes,
        encoding: str,
        expected: tuple[float, str] | tuple[None, None],
    ) -> None:
        assert get_meta_refresh(text, "/a/", encoding) == expected

    def test_unknown_encoding(self) -> None:
        with pytest.raises(LookupError):
            get_base_url(b"<base href=/c>", "/a/", "not-an-encoding")
        with pytest.raises(LookupError):
            get_meta_refresh(b"<meta>", "/a/", "not-an-encoding")


class TestHasEntities:
    def test_no_entities(self):
        assert not has_entities("plain text")
        assert not has_entities("")
        assert not has_entities("just <tags> & stuff without semicolon")

    def test_named_entities(self):
        assert has_entities("&amp;")
        assert has_entities("foo &copy; bar")
        assert has_entities("&nbsp;")

    def test_numeric_entities_decimal(self):
        assert has_entities("&#169;")
        assert has_entities("foo &#1234; bar")

    def test_numeric_entities_hex(self):
        assert has_entities("&#xA9;")
        assert has_entities("foo &#x1F600; bar")

    def test_mixed_content(self):
        assert has_entities("text &amp; more &#169; stuff")
        assert not has_entities("text & amp; ")

    def test_bytes_input(self):
        assert has_entities(b"&amp;")
        assert has_entities(b"&#169;")

    def test_incomplete_or_invalid_entities(self):
        # TODO: should we address this?
        assert has_entities("&amp")
        assert has_entities("&#123")

        assert not has_entities("&#xZZ;")

    def test_entities_inside_markup(self):
        assert has_entities("<div>&amp;</div>")
        assert has_entities("<a href='?q=1&amp;x=2'>link</a>")


BASE_TAG = '<base href="http://example.org/found">'
META_TAG = '<meta http-equiv="refresh" content="5;url=http://example.org/found">'


def base(text: str | bytes, **kwargs: object) -> object:
    return get_base_url(text, "https://example.org", **kwargs)  # type: ignore[arg-type]


def meta(text: str | bytes, **kwargs: object) -> object:
    return get_meta_refresh(text, "https://example.org", **kwargs)  # type: ignore[arg-type]


# A relative baseurl keeps these functions on the scans of this module instead
# of frostwork.
def base_scan(text: str | bytes, **kwargs: object) -> object:
    return get_base_url(text, "/a/", **kwargs)  # type: ignore[arg-type]


def meta_scan(text: str | bytes, **kwargs: object) -> object:
    return get_meta_refresh(text, "/a/", **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("func", "tag", "found", "missing"),
    [
        (base, BASE_TAG, "http://example.org/found", "https://example.org/"),
        (meta, META_TAG, (5, "http://example.org/found"), (None, None)),
    ],
    ids=["base", "meta"],
)
@pytest.mark.parametrize("ignored", ["script", "noscript"])
class TestIgnoredTagEnd:
    @pytest.mark.parametrize("end", ["x>", "\vx>"])
    def test_false_end_tag(self, func, tag, found, missing, ignored, end):
        text = f"<{ignored}></{ignored}{end}{tag}"
        assert func(text) == missing
        assert func(text.encode()) == missing
        text += f"</{ignored}>{tag}"
        assert func(text) == found
        assert func(text.encode()) == found

    @pytest.mark.parametrize(
        "end", [" <", "/<", " data-x=<", ' data-x="<', " data-x='<"]
    )
    def test_markup_inside_end_tag(self, func, tag, found, missing, ignored, end):
        text = f"<{ignored}></{ignored}{end}{tag[1:]}"
        assert func(text) == missing
        assert func(text.encode()) == missing

    @pytest.mark.parametrize(
        "end", [" >", "/>", " data-x='>'>", ' data-x=a=b=">', ' =">', ' data-x=\v">']
    )
    def test_after_end_tag(self, func, tag, found, missing, ignored, end):
        text = f"<{ignored}>{tag}</{ignored}{end}{tag}"
        assert func(text) == found
        assert func(text.encode()) == found

    @pytest.mark.parametrize(
        "end",
        [" a=unquoted" * 20000, " a='" + "<" * 20000],
        ids=["unquoted", "unterminated-quoted"],
    )
    def test_long_end_tag(self, func, tag, found, missing, ignored, end):
        text = f"<{ignored}></{ignored}{end}{tag}"
        start = time.process_time()
        assert func(text) == missing
        assert func(text.encode()) == missing
        assert time.process_time() - start < 2


@pytest.mark.parametrize(
    ("func", "tag", "found", "missing"),
    [
        (base, BASE_TAG, "http://example.org/found", "https://example.org/"),
        (meta, META_TAG, (5, "http://example.org/found"), (None, None)),
    ],
    ids=["base", "meta"],
)
@pytest.mark.parametrize("ignored", ["script", "noscript"])
class TestIgnoredTagStart:
    @pytest.mark.parametrize(
        "start", [">", " >", "\t>", "\n>", "\f>", "\r>", "/>", ' data-x="a">']
    )
    def test_start_tag(self, func, tag, found, missing, ignored, start):
        text = f"<{ignored}{start}{tag}"
        assert func(text) == missing
        assert func(text.encode()) == missing

    @pytest.mark.parametrize(
        "start", [" <>", "/<>", " a<b>", " data-x=<>", ' "<">', " data-x='<'<>"]
    )
    def test_markup_inside_start_tag(self, func, tag, found, missing, ignored, start):
        # A "<" in an attribute name or unquoted value is attribute text, so
        # the tag still starts the element and its content is not parsed.
        text = f"<{ignored}{start}{tag}</{ignored}>"
        assert func(text) == missing
        assert func(text.encode()) == missing
        text += tag
        assert func(text) == found
        assert func(text.encode()) == found

    @pytest.mark.parametrize(
        "start", [" a<b" * 20000, " <" * 20000], ids=["unquoted", "name"]
    )
    def test_long_start_tag(self, func, tag, found, missing, ignored, start):
        text = f"<{ignored}{start}>{tag}</{ignored}>"
        start_time = time.process_time()
        assert func(text) == missing
        assert func(text.encode()) == missing
        assert time.process_time() - start_time < 2

    @pytest.mark.parametrize("rest", ["-x", ".x", "x", "ä", "\v"])
    def test_longer_name(self, func, tag, found, missing, ignored, rest):
        # Only HTML whitespace, "/" or ">" ends the tag name, so this is a
        # different element, such as a custom one, and its content is parsed.
        text = f"<{ignored}{rest}></{ignored}{rest}>{tag}"
        assert func(text) == found
        assert func(text.encode()) == found
        text = f"<{ignored}{rest}>{tag}</{ignored}{rest}>"
        assert func(text) == found
        assert func(text.encode()) == found


@pytest.mark.filterwarnings("ignore:Passing a relative:DeprecationWarning")
@pytest.mark.parametrize(
    ("func", "tag", "found", "missing"),
    [
        (base_scan, BASE_TAG, "http://example.org/found", "/a/"),
        (meta_scan, META_TAG, (5, "http://example.org/found"), (None, None)),
    ],
    ids=["base", "meta"],
)
class TestScriptEscapes:
    @pytest.mark.parametrize(
        "content",
        [
            "<!--<script></script>",
            "<!--<SCRIPT\t></script ><script></script\n>",
            "<!--<script/>x</script>-<script>--</script>",
            "<!---<script>-->x<!--<script></script>",
        ],
    )
    def test_double_escaped(self, func, tag, found, missing, content):
        # Inside "<!--", a "<script" makes the script double escaped, where
        # "</script>" does not end the element, so the tag is script text.
        text = f"<script>{content}{tag}"
        assert func(text) == missing
        assert func(text.encode()) == missing
        text += f"</script>{tag}"
        assert func(text) == found
        assert func(text.encode()) == found

    @pytest.mark.parametrize(
        "content",
        [
            "<!--",
            "<!--<scriptx>",
            "<!--><script>",
            "<!--->",
            "<!--<script>-->",
            "<!--<script>--->",
            "<!--<script></script>-->",
        ],
    )
    def test_not_double_escaped(self, func, tag, found, missing, content):
        text = f"<script>{content}</script>{tag}"
        assert func(text) == found
        assert func(text.encode()) == found

    @pytest.mark.parametrize(
        "content",
        ["<!--<script>" * 50000, "<!--" + "-" * 100000, "<!--<script>" + "<" * 100000],
        ids=["double-escapes", "dashes", "less-thans"],
    )
    def test_linear(self, func, tag, found, missing, content):
        start = time.process_time()
        assert func(f"<script>{content}{tag}") == missing
        assert time.process_time() - start < 2


@pytest.mark.parametrize(
    ("func", "tag", "found", "missing"),
    [
        (base, BASE_TAG, "http://example.org/found", "https://example.org/"),
        (meta, META_TAG, (5, "http://example.org/found"), (None, None)),
    ],
    ids=["base", "meta"],
)
class TestTagInsideOtherTag:
    @pytest.mark.parametrize(
        ("start", "end"),
        [
            ("<p title='", "'>"),
            ('<p title="', '">'),
            ("<p title = '", "'>"),
            ("</p title='", "'>"),
            ("<custom-element data-x='", "'>"),
        ],
    )
    def test_quoted_attribute_value(self, func, tag, found, missing, start, end):
        # A tag written inside a quoted attribute value of another tag is text.
        tag = tag.replace('"', "'") if start[-1] == '"' else tag
        text = f"{start}{tag}{end}"
        assert func(text) == missing
        assert func(text.encode()) == missing
        text += tag
        assert func(text) == found
        assert func(text.encode()) == found

    @pytest.mark.parametrize("start", ["<p title=", "<p ", "<p/", "<p title='"])
    def test_rest_of_other_tag(self, func, tag, found, missing, start):
        # An unquoted value or an attribute name runs past a "<", and a quoted
        # value left open runs to the end of the input.
        text = f"{start}{tag}"
        assert func(text) == missing
        assert func(text.encode()) == missing

    @pytest.mark.parametrize("before", ["<p title='>'>", "a < b", "<p>", "</p>"])
    def test_after_other_tag(self, func, tag, found, missing, before):
        text = f"{before}{tag}"
        assert func(text) == found
        assert func(text.encode()) == found


@pytest.mark.parametrize("func", [base, meta])
def test_max_scan_deprecated(func: Callable[..., object]) -> None:
    with pytest.warns(DeprecationWarning, match="max_scan"):
        assert func("a" * 10 + BASE_TAG + META_TAG, max_scan=5) == func(
            BASE_TAG + META_TAG
        )
