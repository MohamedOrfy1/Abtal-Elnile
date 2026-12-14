"""The public surface of the plug-in contracts, as plain data, so the frozen version can be kept.

Contract version 1 is frozen (build step 15): ``contracts/plugins/contract.v1.json`` records
what ``abtal.sports.contracts`` offers a plug-in (constants, enums and their values, dataclasses
and their fields, protocols and their members), and a unit test fails when the live module no
longer matches it. A breaking change is contract version 2, never an edit of version 1.

Docstrings and comments are left out: they may improve without changing the contract.
"""

import dataclasses
import enum
import inspect
import re
from collections.abc import Callable
from types import ModuleType
from typing import Any, Protocol, TypeAliasType

from abtal.sports import contracts

type Surface = dict[str, Any]

_PREFIXES = re.compile(r"\b(?:abtal\.sports\.contracts|typing|collections\.abc|datetime|uuid)\.")


def _type(annotation: Any) -> str:  # noqa: ANN401 - any annotation at all
    if isinstance(annotation, str):
        return annotation
    text = inspect.formatannotation(annotation)
    return _PREFIXES.sub("", text)


def _default(value: Any) -> str:  # noqa: ANN401 - any default at all
    if isinstance(value, enum.Enum):
        return f"{type(value).__name__}.{value.name}"
    return repr(value)


def _signature(function: Callable[..., Any]) -> str:
    signature = inspect.signature(function)
    parameters = []
    for parameter in signature.parameters.values():
        text = parameter.name
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            text = f"*{text}"
        elif parameter.kind is inspect.Parameter.VAR_KEYWORD:
            text = f"**{text}"
        if parameter.annotation is not inspect.Parameter.empty:
            text += f": {_type(parameter.annotation)}"
        if parameter.default is not inspect.Parameter.empty:
            text += f" = {_default(parameter.default)}"
        parameters.append(text)
    returns = ""
    if signature.return_annotation is not inspect.Signature.empty:
        returns = f" -> {_type(signature.return_annotation)}"
    return f"({', '.join(parameters)}){returns}"


def _methods(cls: type) -> dict[str, str]:
    """Public methods and properties defined on the class itself (not inherited ones)."""
    found: dict[str, str] = {}
    for name, member in vars(cls).items():
        if name.startswith("_"):
            continue
        if isinstance(member, property) and member.fget is not None:
            found[name] = f"property -> {_type(inspect.signature(member.fget).return_annotation)}"
        elif inspect.isfunction(member):
            found[name] = _signature(member)
    return found


def _dataclass(cls: type) -> Surface:
    fields = {}
    for item in dataclasses.fields(cls):
        text = _type(item.type)
        if item.default is not dataclasses.MISSING:
            text += f" = {_default(item.default)}"
        elif item.default_factory is not dataclasses.MISSING:
            text += f" = {getattr(item.default_factory, '__name__', 'factory')}()"
        fields[item.name] = text
    params = cls.__dataclass_params__  # type: ignore[attr-defined]
    described: Surface = {"kind": "dataclass", "frozen": params.frozen, "fields": fields}
    if methods := _methods(cls):
        described["methods"] = methods
    return described


def _describe(value: Any) -> Surface | None:  # noqa: ANN401, PLR0911 - one case per kind
    if isinstance(value, TypeAliasType):
        return {"kind": "type_alias", "value": _type(value.__value__)}
    if isinstance(value, int) and not isinstance(value, bool):
        return {"kind": "constant", "value": value}
    if not isinstance(value, type):
        return None
    if issubclass(value, enum.Enum):
        return {"kind": "enum", "values": {member.name: member.value for member in value}}
    if dataclasses.is_dataclass(value):
        return _dataclass(value)
    if Protocol in getattr(value, "__mro__", ()) or getattr(value, "_is_protocol", False):
        return {
            "kind": "protocol",
            "runtime_checkable": getattr(value, "_is_runtime_protocol", False),
            "members": _methods(value),
        }
    return None


def describe(module: ModuleType = contracts) -> Surface:
    """Everything ``module`` defines for plug-ins, in definition order."""
    names: Surface = {}
    for name, value in vars(module).items():
        if name.startswith("_"):
            continue
        defined_here = getattr(value, "__module__", module.__name__) == module.__name__
        if not defined_here:
            continue
        if (described := _describe(value)) is not None:
            names[name] = described
    return {"module": module.__name__, "names": names}
