"""Smoke test: the package imports and exposes a version."""

import pytest

import abtal


@pytest.mark.unit
def test_package_exposes_version() -> None:
    assert abtal.__version__ == "0.1.0"
