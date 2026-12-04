"""Entity generics parsed from VHDL, plus value checks before any simulator starts."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path

from tbf.scaffold import parse_entity

__all__ = ["GenericInfo", "parse_entity_generics", "validate"]

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_INT = re.compile(r"^[+-]?\d+$")
_REAL = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$")
_TIME = re.compile(
    r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?\s*"
    r"(fs|ps|ns|us|ms|sec|min|hr)$",
    re.IGNORECASE,
)
_STD_LOGIC = set("UX01ZWLH-")
_KNOWN = ("integer", "natural", "positive", "boolean", "std_logic", "string", "time", "real")


@dataclass(frozen=True)
class GenericInfo:
    type: str
    default: str | None


def parse_entity_generics(vhd_path: str | Path, entity: str | None = None) -> dict[str, GenericInfo]:
    """Return declared generics keyed by their spelling in the source."""
    text = Path(vhd_path).read_text(encoding="utf-8")
    parsed = parse_entity(text, entity)
    return {item.name: GenericInfo(item.type, item.default) for item in parsed.generics}


def _base_type(declared: str) -> str | None:
    match = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)", declared or "")
    if not match:
        return None
    name = match.group(1).lower()
    if name in _KNOWN:
        return name
    return None


def _text(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip()


def _parseable(kind: str, value: object) -> bool:
    if kind == "boolean":
        return _text(value).lower() in ("true", "false")
    if kind == "string":
        return isinstance(value, str) or not isinstance(value, (list, dict))
    text = _text(value)
    if kind == "integer":
        return bool(_INT.match(text))
    if kind in ("natural", "positive"):
        if not _INT.match(text):
            return False
        number = int(text, 10)
        return number >= 0 if kind == "natural" else number >= 1
    if kind == "real":
        return bool(_REAL.match(text))
    if kind == "time":
        return bool(_TIME.match(text.replace(" ", ""))) or bool(_TIME.match(text))
    if kind == "std_logic":
        raw = text
        if len(raw) == 3 and raw[0] == raw[-1] and raw[0] in "'\"":
            raw = raw[1]
        return len(raw) == 1 and raw.upper() in _STD_LOGIC
    return True


def validate(generics: dict, declared: dict[str, GenericInfo]) -> list[str]:
    """Errors for unknown names or values that do not match the declared type."""
    by_lower = {name.lower(): name for name in declared}
    errors: list[str] = []
    for name, value in generics.items():
        if name in ("extends", "expect_fail"):
            continue
        canonical = by_lower.get(str(name).lower())
        if canonical is None:
            suggestion = difflib.get_close_matches(str(name), list(declared), n=1, cutoff=0.6)
            if not suggestion:
                suggestion = difflib.get_close_matches(str(name).lower(), list(by_lower), n=1, cutoff=0.6)
                suggestion = [by_lower[item] for item in suggestion]
            hint = f"; did you mean {suggestion[0]!r}?" if suggestion else ""
            errors.append(f"unknown generic {name!r}{hint}")
            continue
        kind = _base_type(declared[canonical].type)
        if kind is None:
            continue
        if not _parseable(kind, value):
            errors.append(
                f"generic {canonical!r} value {value!r} is not a valid {kind}"
            )
    return errors
