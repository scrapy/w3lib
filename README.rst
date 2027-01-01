=====
w3lib
=====

.. image:: https://github.com/scrapy/w3lib/actions/workflows/test.yml/badge.svg
   :target: https://github.com/scrapy/w3lib/actions/workflows/test.yml

.. image:: https://img.shields.io/codecov/c/github/scrapy/w3lib/master.svg
   :target: https://codecov.io/github/scrapy/w3lib?branch=master
   :alt: Coverage report


Overview
========

This is a Python library of web-related functions, such as:

* remove comments, or tags from HTML snippets
* extract base url from HTML snippets
* translate entities on HTML strings
* convert raw HTTP headers to dicts and vice-versa
* construct HTTP auth header
* converting HTML pages to unicode
* sanitize urls (like browsers do)
* extract arguments from urls

Requirements
============

Python 3.11+

Install
=======

``pip install w3lib``

Optional Cython extensions
--------------------------

For releases, cibuildwheel builds CPython wheels for Linux, macOS and
Windows on x86-64 and ARM64. For other platforms, pip can install the
pure Python wheel.

To compile w3lib from a checkout, install a C compiler and the Python
development headers, then run ``W3LIB_BUILD_CYTHON=1 pip install .``.
Use ``W3LIB_BUILD_CYTHON=1 pip install -e .`` to run the extensions from
the checkout. Rebuild them after changing the Python sources. Cython is
only needed in the isolated build environment.

Compiled wheels also include the Python sources. Set
``W3LIB_USE_COMPILED=0`` before importing w3lib to use those sources.
Run ``tox -e cython`` to test the extensions or ``tox -e benchmark``
to compare both implementations in CodSpeed. Run just one with
``tox -e benchmark-python`` or ``tox -e benchmark-cython``.

Documentation
=============

See https://w3lib.readthedocs.io/

License
=======

The w3lib library is licensed under the BSD license.
