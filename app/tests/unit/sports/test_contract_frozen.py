"""Plug-in contract version 1 is frozen (build step 15): the module must match the recorded file."""

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import ModuleType
from typing import Protocol

import pytest

from abtal.sports.contracts import SOURCE_CONTRACT_VERSION, SPORT_CONTRACT_VERSION
from abtal.sports.surface import describe

pytestmark = pytest.mark.unit

FROZEN = Path(__file__).resolve().parents[4] / "contracts" / "plugins" / "contract.v1.json"


def test_contract_v1_matches_the_frozen_record() -> None:
    frozen = json.loads(FROZEN.read_text(encoding="utf-8"))
    live = describe()
    changed = sorted(
        name
        for name in frozen["names"].keys() | live["names"].keys()
        if frozen["names"].get(name) != live["names"].get(name)
    )
    assert not changed, (
        f"plug-in contract v1 is frozen, but these changed: {', '.join(changed)}. A breaking "
        "change is contract v2. A change every v1 plug-in survives is regenerated with "
        "`just contracts` and explained in the commit."
    )


def test_both_plugin_kinds_are_on_version_1() -> None:
    assert (SPORT_CONTRACT_VERSION, SOURCE_CONTRACT_VERSION) == (1, 1)


def _module(**names: object) -> ModuleType:
    module = ModuleType("fake_contracts")
    for name, value in names.items():
        if isinstance(value, type):
            value.__module__ = module.__name__
        setattr(module, name, value)
    return module


class _Colour(StrEnum):
    RED = "red"


@dataclass(frozen=True)
class _Before:
    a: int
    b: str = "x"


@dataclass(frozen=True)
class _After:
    a: int
    b: str = "y"


class _Plugin(Protocol):
    def go(self, n: int) -> str: ...


class _RenamedParameter(Protocol):
    def go(self, count: int) -> str: ...


def test_describe_records_enums_dataclasses_protocols_and_constants() -> None:
    names = describe(_module(VERSION=1, Colour=_Colour, Thing=_Before, Plugin=_Plugin))["names"]
    assert names["VERSION"] == {"kind": "constant", "value": 1}
    assert names["Colour"] == {"kind": "enum", "values": {"RED": "red"}}
    assert names["Thing"]["fields"] == {"a": "int", "b": "str = 'x'"}
    assert names["Plugin"]["members"] == {"go": "(self, n: int) -> str"}


@pytest.mark.parametrize(
    ("before", "after"), [(_Before, _After), (_Plugin, _RenamedParameter)], ids=["default", "param"]
)
def test_describe_notices_a_change_that_breaks_plugins(before: type, after: type) -> None:
    assert describe(_module(Thing=before)) != describe(_module(Thing=after))


def test_describe_leaves_out_names_imported_from_elsewhere() -> None:
    module = _module()
    setattr(module, "Path", Path)  # imported, not defined here  # noqa: B010
    assert describe(module)["names"] == {}
