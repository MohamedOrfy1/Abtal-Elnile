"""The subjects of the contract suite: every installed plug-in, plus the example ones.

Loading the registry here means a broken installed plug-in fails the suite at collection, with
the same messages it would print at start-up.
"""

from dataclasses import dataclass

from abtal.sports.contracts import SourcePlugin, SportPlugin
from abtal.sports.registry import load_registry
from abtal.sports.testkit import SourceFixtures, SportFixtures, load_fixtures
from tests.contract.plugins import example_plugins


@dataclass(frozen=True)
class SportCase:
    plugin: SportPlugin
    fixtures: SportFixtures | None


@dataclass(frozen=True)
class SourceCase:
    plugin: SourcePlugin
    fixtures: SourceFixtures | None
    sport: SportPlugin


def _cases() -> tuple[list[SportCase], list[SourceCase]]:
    registry = load_registry()
    fixtures = load_fixtures()
    sports = [SportCase(example_plugins.sport, example_plugins.SPORT_FIXTURES)]
    for key, plugin in sorted(registry.sports.items()):
        found = fixtures.get(key)
        sports.append(SportCase(plugin, found if isinstance(found, SportFixtures) else None))
    sources = [
        SourceCase(example_plugins.source, example_plugins.SOURCE_FIXTURES, example_plugins.sport)
    ]
    for key, source in sorted(registry.sources.items()):
        found = fixtures.get(key)
        fixture = found if isinstance(found, SourceFixtures) else None
        sources.append(SourceCase(source, fixture, registry.sport(source.sport_key)))
    return sports, sources


SPORT_CASES, SOURCE_CASES = _cases()
