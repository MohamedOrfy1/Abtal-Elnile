"""Every test that takes ``sport_case`` or ``source_case`` runs once per plug-in."""

import pytest

from tests.contract.plugins.cases import SOURCE_CASES, SPORT_CASES


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "sport_case" in metafunc.fixturenames:
        metafunc.parametrize(
            "sport_case", SPORT_CASES, ids=[case.plugin.key for case in SPORT_CASES]
        )
    if "source_case" in metafunc.fixturenames:
        metafunc.parametrize(
            "source_case", SOURCE_CASES, ids=[case.plugin.key for case in SOURCE_CASES]
        )
