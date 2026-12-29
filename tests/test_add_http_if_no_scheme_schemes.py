import pytest

from w3lib.url import add_http_if_no_scheme


@pytest.mark.parametrize(
    "url",
    [
        "git+ssh://www.example.com/repo",
        "chrome-extension://abcdef/page.html",
        "web.foo://www.example.com",
        "foo-bar://www.example.com",
    ],
)
def test_add_http_if_no_scheme_keeps_rfc3986_schemes(url):
    assert add_http_if_no_scheme(url) == url
