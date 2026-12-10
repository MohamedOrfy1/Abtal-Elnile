"""The plug-in registry: finds plug-ins through Python entry points and checks them at start-up.

A plug-in package declares its plug-in object in its ``pyproject.toml``::

    [project.entry-points."abtal.sports"]
    squash = "abtal_sport_squash:plugin"

Every process loads the registry when it starts. If any plug-in fails a check, start-up fails with
the full list of problems, so a broken plug-in never reaches production half-working (ADR-001).
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from types import MappingProxyType
from typing import Any

import structlog

from abtal.sports.contracts import (
    SOURCE_CONTRACT_VERSION,
    SPORT_CONTRACT_VERSION,
    CategorySpec,
    DisciplineSpec,
    Gender,
    RateLimit,
    SourcePlugin,
    SportPlugin,
)
from abtal.sports.schemas import schema_problems

SPORTS_GROUP = "abtal.sports"
SOURCES_GROUP = "abtal.sources"
SUPPORTED_SPORT_CONTRACTS = frozenset({SPORT_CONTRACT_VERSION})
SUPPORTED_SOURCE_CONTRACTS = frozenset({SOURCE_CONTRACT_VERSION})
KEY = re.compile(r"^[a-z][a-z0-9_]*$")  # plug-in keys: squash, world_aquatics
SPEC_KEY = re.compile(r"^[a-z0-9][a-z0-9_]*$")  # discipline and category keys: 100_free_lcm
CSV_COLUMN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$")

SPORT_MEMBERS = (
    "key", "contract_version", "disciplines", "categories", "schemas", "current_schema_version",
    "match_schemas", "validate", "validate_match", "performance", "season_of", "rank", "is_record",
    "csv_mapping",
)  # fmt: skip
SOURCE_MEMBERS = ("key", "sport_key", "contract_version", "rate_limit", "plan", "fetch", "parse")

logger = structlog.get_logger(__name__)


class PluginLoadError(Exception):
    """One or more plug-ins failed their start-up checks; ``problems`` lists every one."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = tuple(problems)
        listing = "\n".join(f"- {problem}" for problem in self.problems)
        super().__init__(f"{len(self.problems)} plug-in problem(s):\n{listing}")


class UnknownPluginError(LookupError):
    pass


@dataclass(frozen=True)
class PluginRegistry:
    sports: Mapping[str, SportPlugin]
    sources: Mapping[str, SourcePlugin]
    versions: Mapping[str, str] = MappingProxyType({})  # package version by plug-in key

    def sport(self, key: str) -> SportPlugin:
        try:
            return self.sports[key]
        except KeyError:
            raise UnknownPluginError(
                f"no sport plug-in {key!r}; installed: {sorted(self.sports)}"
            ) from None

    def source(self, key: str) -> SourcePlugin:
        try:
            return self.sources[key]
        except KeyError:
            raise UnknownPluginError(
                f"no source plug-in {key!r}; installed: {sorted(self.sources)}"
            ) from None


def load_registry(
    sport_entry_points: Iterable[EntryPoint] | None = None,
    source_entry_points: Iterable[EntryPoint] | None = None,
) -> PluginRegistry:
    """Discover installed plug-ins and check them. Raises PluginLoadError listing every problem."""
    problems: list[str] = []
    versions: dict[str, str] = {}
    sports = _load_all(
        entry_points(group=SPORTS_GROUP) if sport_entry_points is None else sport_entry_points,
        "sport",
        problems,
        versions,
    )
    sources = _load_all(
        entry_points(group=SOURCES_GROUP) if source_entry_points is None else source_entry_points,
        "source",
        problems,
        versions,
    )
    registry = _build(sports, sources, problems, versions)
    logger.info("plugins.loaded", sports=sorted(registry.sports), sources=sorted(registry.sources))
    return registry


def build_registry(
    sports: Iterable[SportPlugin] = (), sources: Iterable[SourcePlugin] = ()
) -> PluginRegistry:
    """Check plug-in objects directly (tests and the contract suite); same checks as at start-up."""
    return _build(
        [(getattr(sport, "key", "?"), sport) for sport in sports],
        [(getattr(source, "key", "?"), source) for source in sources],
        [],
        {},
    )


def _load_all(
    eps: Iterable[EntryPoint], kind: str, problems: list[str], versions: dict[str, str]
) -> list[tuple[str, Any]]:
    loaded = []
    for ep in eps:
        try:
            obj = ep.load()
        except Exception as exc:  # any import failure is a start-up problem to report, not a crash
            problems.append(
                f"{kind} entry point {ep.name!r} ({ep.value}) failed to load: "
                f"{type(exc).__name__}: {exc}"
            )
            continue
        if isinstance(obj, type):
            problems.append(
                f"{kind} entry point {ep.name!r} names the class {obj.__name__}; "
                "point it at an instance"
            )
            continue
        loaded.append((ep.name, obj))
        if ep.dist is not None:
            versions[ep.name] = ep.dist.version
    return loaded


def _build(
    sports: Sequence[tuple[str, Any]],
    sources: Sequence[tuple[str, Any]],
    problems: list[str],
    versions: Mapping[str, str],
) -> PluginRegistry:
    checked_sports: dict[str, SportPlugin] = {}
    for name, plugin in sports:
        found = sport_problems(name, plugin)
        if not found and name in checked_sports:
            found = [f"sport {name!r}: registered twice"]
        problems.extend(found)
        if not found:
            checked_sports[name] = plugin
    checked_sources: dict[str, SourcePlugin] = {}
    for name, plugin in sources:
        found = source_problems(
            name, plugin, known_sports=checked_sports.keys() | {n for n, _ in sports}
        )
        if not found and name in checked_sources:
            found = [f"source {name!r}: registered twice"]
        problems.extend(found)
        if not found:
            checked_sources[name] = plugin
    if problems:
        raise PluginLoadError(problems)
    return PluginRegistry(
        MappingProxyType(checked_sports),
        MappingProxyType(checked_sources),
        MappingProxyType(
            {key: versions[key] for key in versions if key in checked_sports | checked_sources}
        ),
    )


def sport_problems(name: str, plugin: Any) -> list[str]:
    """Every reason ``plugin`` can't be the sport plug-in registered as ``name``."""
    prefix = f"sport {name!r}"
    missing = [member for member in SPORT_MEMBERS if not hasattr(plugin, member)]
    if missing:
        return [f"{prefix}: missing {', '.join(missing)}"]
    problems = [
        f"{prefix}: {problem}"
        for problem in _identity_problems(name, plugin, SUPPORTED_SPORT_CONTRACTS)
    ]
    problems += [
        f"{prefix}: {p}" for p in _spec_problems("discipline", plugin.disciplines, DisciplineSpec)
    ]
    problems += [
        f"{prefix}: {p}" for p in _spec_problems("category", plugin.categories, CategorySpec)
    ]
    problems += [f"{prefix}: {p}" for p in _category_problems(plugin.categories)]
    problems += [
        f"{prefix}: {p}" for p in _schema_set_problems("schemas", plugin.schemas, required=True)
    ]
    if plugin.current_schema_version not in (plugin.schemas or {}):
        problems.append(
            f"{prefix}: current_schema_version {plugin.current_schema_version!r} has no schema"
        )
    if plugin.match_schemas is not None:
        problems += [
            f"{prefix}: {p}"
            for p in _schema_set_problems("match_schemas", plugin.match_schemas, required=True)
        ]
    problems += [f"{prefix}: {p}" for p in _csv_problems(plugin)]
    return problems


def source_problems(name: str, plugin: Any, *, known_sports: Iterable[str]) -> list[str]:
    """Every reason ``plugin`` can't be the source plug-in registered as ``name``."""
    prefix = f"source {name!r}"
    missing = [member for member in SOURCE_MEMBERS if not hasattr(plugin, member)]
    if missing:
        return [f"{prefix}: missing {', '.join(missing)}"]
    problems = [
        f"{prefix}: {problem}"
        for problem in _identity_problems(name, plugin, SUPPORTED_SOURCE_CONTRACTS)
    ]
    if plugin.sport_key not in set(known_sports):
        problems.append(f"{prefix}: its sport {plugin.sport_key!r} is not installed")
    limit = plugin.rate_limit
    if not isinstance(limit, RateLimit) or limit.requests < 1 or limit.per_seconds <= 0:
        problems.append(
            f"{prefix}: rate_limit must be a RateLimit of at least 1 request per positive interval"
        )
    return problems


def _identity_problems(name: str, plugin: Any, supported: frozenset[int]) -> list[str]:
    problems = []
    if not isinstance(plugin.key, str) or not KEY.fullmatch(plugin.key):
        problems.append(f"key {plugin.key!r} must match {KEY.pattern}")
    elif plugin.key != name:
        problems.append(f"key {plugin.key!r} differs from its entry point name")
    if plugin.contract_version not in supported:
        problems.append(
            f"contract_version {plugin.contract_version!r} is not supported "
            f"(supported: {sorted(supported)})"
        )
    return problems


def _spec_problems(
    kind: str, specs: Any, spec_type: type[DisciplineSpec] | type[CategorySpec]
) -> list[str]:
    if not specs:
        return [f"declares no {kind}s"]
    problems, seen = [], set()
    for spec in specs:
        if not isinstance(spec, spec_type):
            problems.append(f"{kind} {spec!r} is not a {spec_type.__name__}")
            continue
        if not SPEC_KEY.fullmatch(spec.key):
            problems.append(f"{kind} key {spec.key!r} must match {SPEC_KEY.pattern}")
        if spec.key in seen:
            problems.append(f"{kind} key {spec.key!r} is declared twice")
        if not spec.name_ar.strip() or not spec.name_en.strip():
            problems.append(f"{kind} {spec.key!r} needs both an Arabic and an English name")
        seen.add(spec.key)
    return problems


def _category_problems(categories: Any) -> list[str]:
    return [
        f"category {category.key!r} has unknown gender {category.gender!r}"
        for category in categories or ()
        if isinstance(category, CategorySpec) and category.gender not in set(Gender)
    ]


def _schema_set_problems(label: str, schemas: Any, *, required: bool) -> list[str]:
    if not schemas:
        return [f"{label} is empty"] if required else []
    problems = []
    for version, schema in schemas.items():
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            problems.append(f"{label} version {version!r} must be a positive integer")
            continue
        problems += [f"{label}[{version}] {problem}" for problem in schema_problems(schema)]
    return problems


def _csv_problems(plugin: Any) -> list[str]:
    try:
        mapping = plugin.csv_mapping()
    except Exception as exc:  # a broken plug-in method is reported, not raised
        return [f"csv_mapping() raised {type(exc).__name__}: {exc}"]
    problems = []
    if mapping.schema_version != plugin.current_schema_version:
        problems.append(
            f"csv_mapping targets schema {mapping.schema_version}, "
            f"not the current {plugin.current_schema_version}"
        )
    names = [column.name for column in mapping.columns]
    problems += [
        f"CSV column {name!r} must look like field or field.sub_field"
        for name in names
        if not CSV_COLUMN.fullmatch(name)
    ]
    problems += [
        f"CSV column {name!r} is declared twice"
        for name in sorted({n for n in names if names.count(n) > 1})
    ]
    return problems
