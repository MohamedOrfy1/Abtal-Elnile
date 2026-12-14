"""JSON Schema support for sport payloads (ADR-002), and CSV rows into payloads.

Sport plug-ins own their schemas (draft 2020-12); these helpers check a schema, validate a payload
against it, and turn one row of an import CSV into a payload using the plug-in's ``CsvMapping``.
"""

from collections.abc import Iterable, Mapping
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from abtal.sports.contracts import CsvColumn, CsvMapping, CsvType, JsonObject, ValidationIssue

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
TRUE_WORDS = frozenset({"true", "yes", "1"})
FALSE_WORDS = frozenset({"false", "no", "0"})

_validators: dict[int, tuple[Mapping[str, Any], Draft202012Validator]] = {}

type CsvValue = int | float | bool | str | list[int]


def schema_problems(schema: Mapping[str, Any]) -> list[str]:
    """Why ``schema`` can't serve as a sport schema; empty when it can."""
    problems = []
    if schema.get("$schema") != JSON_SCHEMA_DIALECT:
        problems.append(f'must declare "$schema": "{JSON_SCHEMA_DIALECT}"')
    if schema.get("type") != "object":
        problems.append('must describe an object ("type": "object")')
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        problems.append(f"is not valid JSON Schema: {exc.message}")
    return problems


def validate_against(schema: Mapping[str, Any], payload: object) -> list[ValidationIssue]:
    """Every way ``payload`` breaks ``schema``, sorted by pointer. Empty means valid."""
    errors = _validator(schema).iter_errors(payload)
    issues = (
        ValidationIssue(pointer=pointer(error.absolute_path), message=error.message)
        for error in errors
    )
    return sorted(issues, key=lambda issue: (issue.pointer, issue.message))


def pointer(path: Iterable[str | int]) -> str:
    """A JSON pointer (RFC 6901) from path parts: ("fencing", "points") -> "/fencing/points"."""
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in path)


def payload_from_row(
    mapping: CsvMapping, row: Mapping[str, str]
) -> tuple[JsonObject, list[ValidationIssue]]:
    """Build a payload from one CSV row's sport columns. Other columns are ignored.

    Empty cells are left out of the payload; a required column left empty is an issue. The payload
    still has to be validated against the schema afterwards.
    """
    payload: JsonObject = {}
    issues: list[ValidationIssue] = []
    for column in mapping.columns:
        path = column.name.split(".")
        raw = (row.get(column.name) or "").strip()
        if not raw:
            if column.required:
                issues.append(ValidationIssue(pointer(path), f"{column.name} is required"))
            continue
        try:
            value = _convert(column, raw)
        except ValueError as exc:
            issues.append(ValidationIssue(pointer(path), f"{column.name}: {exc}"))
            continue
        _set_path(payload, path, value)
    return payload, issues


def example_row(mapping: CsvMapping) -> dict[str, str]:
    """The template's example row: each column's example value."""
    return {column.name: column.example for column in mapping.columns}


def row_from_payload(mapping: CsvMapping, payload: JsonObject) -> dict[str, str]:
    """The sport columns of a payload, as a CSV row would write them (``payload_from_row``'s
    reverse): what a form shows to edit. Missing values are empty strings."""
    row: dict[str, str] = {}
    for column in mapping.columns:
        value: object = payload
        for part in column.name.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        row[column.name] = _written(value)
    return row


def _written(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ";".join(str(v) for v in value)
    return str(value)


def _convert(column: CsvColumn, raw: str) -> CsvValue:
    match column.type:
        case CsvType.INT:
            return _int(raw)
        case CsvType.FLOAT:
            try:
                return float(raw)
            except ValueError:
                raise ValueError(f"{raw!r} is not a number") from None
        case CsvType.BOOL:
            word = raw.lower()
            if word in TRUE_WORDS:
                return True
            if word in FALSE_WORDS:
                return False
            raise ValueError(f"{raw!r} is not one of yes/no, true/false, 1/0")
        case CsvType.INT_LIST:
            return [_int(part.strip()) for part in raw.split(";") if part.strip()]
        case CsvType.STR:
            return raw


def _int(raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{raw!r} is not a whole number") from None


def _set_path(target: JsonObject, path: list[str], value: CsvValue) -> None:
    for part in path[:-1]:
        target = target.setdefault(part, {})
    target[path[-1]] = value


def _validator(schema: Mapping[str, Any]) -> Draft202012Validator:
    # Schemas are module-level constants in plug-ins; build each validator once.
    cached = _validators.get(id(schema))
    if cached is not None and cached[0] is schema:
        return cached[1]
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    _validators[id(schema)] = (schema, validator)
    return validator
