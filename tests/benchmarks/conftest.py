"""Run each backend in a fresh interpreter, including its imports and caches."""

import os

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--w3lib-backend", choices=("python", "cython"))


def pytest_configure(config: pytest.Config) -> None:
    if backend := config.getoption("w3lib_backend"):
        os.environ["W3LIB_USE_COMPILED"] = "1" if backend == "cython" else "0"


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if metafunc.config.getoption("w3lib_backend") == "cython":
        metafunc.parametrize("backend", ["cython"], indirect=True)


@pytest.fixture(scope="session", autouse=True)
def backend(request: pytest.FixtureRequest) -> None:
    selected = request.config.getoption("w3lib_backend")
    if selected is None:
        return
    from w3lib import _url  # noqa: PLC0415

    assert _url.IS_COMPILED is (selected == "cython"), _url.__file__
