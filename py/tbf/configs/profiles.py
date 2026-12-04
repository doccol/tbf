"""YAML profiles with ``extends`` and constrained ``sweep`` sections."""

from __future__ import annotations

import ast
from pathlib import Path

from .yaml_subset import load_yaml

__all__ = ["Profiles", "eval_constraint", "load_profiles"]

_META = ("extends", "expect_fail")
_CMP = (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn)
_ALLOWED = (
    ast.Expression,
    ast.BoolOp,
    ast.UnaryOp,
    ast.Compare,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.List,
    ast.Tuple,
    ast.And,
    ast.Or,
    ast.Not,
    *_CMP,
)


class Profiles:
    def __init__(self, data: dict) -> None:
        if not isinstance(data, dict):
            raise ValueError("profile file must be a mapping")
        self.data = data
        raw = data.get("profiles") or {}
        if not isinstance(raw, dict):
            raise ValueError("profiles must be a mapping")
        self.profiles: dict[str, dict] = {str(name): dict(body or {}) for name, body in raw.items()}

    def resolve(self, name: str) -> dict:
        if name not in self.profiles:
            known = ", ".join(sorted(self.profiles)) or "(none)"
            raise KeyError(f"unknown profile {name!r}; known: {known}")
        merged: dict = {}
        for layer in self._chain(name, []):
            for key, value in self.profiles[layer].items():
                if key in _META:
                    continue
                merged[key] = value
        return merged

    def expect_fail(self, name: str) -> bool:
        return bool(self.profiles.get(name, {}).get("expect_fail"))

    def _chain(self, name: str, stack: list[str]) -> list[str]:
        if name in stack:
            cycle = " -> ".join([*stack, name])
            raise ValueError(f"profile extends cycle: {cycle}")
        if name not in self.profiles:
            raise KeyError(f"unknown profile {name!r} in extends")
        parents = self.profiles[name].get("extends")
        if parents is None:
            names: list[str] = []
        elif isinstance(parents, str):
            names = [parents]
        elif isinstance(parents, list):
            names = [str(item) for item in parents]
        else:
            raise ValueError(f"profile {name!r} extends must be a name or a list")
        order: list[str] = []
        for parent in names:
            order.extend(self._chain(parent, [*stack, name]))
        order.append(name)
        return order

    def sweep(self) -> tuple[dict[str, list], list[str]]:
        section = self.data.get("matrix") if isinstance(self.data.get("matrix"), dict) else self.data
        params = section.get("sweep") or {}
        if not isinstance(params, dict) or not params:
            raise ValueError("sweep section is missing")
        cleaned: dict[str, list] = {}
        for key, values in params.items():
            if not isinstance(values, list) or not values:
                raise ValueError(f"sweep values for {key!r} must be a non-empty list")
            cleaned[str(key)] = list(values)
        constraints = section.get("constraints") or []
        if isinstance(constraints, str):
            constraints = [constraints]
        if not isinstance(constraints, list):
            raise ValueError("constraints must be a list of expressions")
        return cleaned, [str(item) for item in constraints]


def load_profiles(path_or_text: str | Path) -> Profiles:
    """Load a profile document from a filesystem path or from YAML text."""
    candidate = Path(path_or_text) if not isinstance(path_or_text, Path) else path_or_text
    if isinstance(path_or_text, (str, Path)) and candidate.is_file():
        text = candidate.read_text(encoding="utf-8")
    else:
        text = str(path_or_text)
    loaded = load_yaml(text)
    return Profiles(loaded if isinstance(loaded, dict) else {})


def eval_constraint(expr: str, env: dict) -> bool:
    """Evaluate a restricted boolean expression over generic names."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"invalid constraint {expr!r}: {exc}") from exc
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ValueError(f"rejected expression node {type(node).__name__} in {expr!r}")
        if isinstance(node, ast.Name) and node.id not in env and node.id not in ("true", "false", "True", "False"):
            raise ValueError(f"unknown name {node.id!r} in constraint")
    return bool(_eval(tree.body, env))


def _eval(node: ast.AST, env: dict):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in ("true", "True"):
            return True if node.id not in env else env[node.id]
        if node.id in ("false", "False"):
            return False if node.id not in env else env[node.id]
        return env[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _eval(node.operand, env)
    if isinstance(node, ast.BoolOp):
        values = [_eval(item, env) for item in node.values]
        if isinstance(node.op, ast.And):
            return all(values)
        if isinstance(node.op, ast.Or):
            return any(values)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, env)
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval(comparator, env)
            if not _compare(op, left, right):
                return False
            left = right
        return True
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval(item, env) for item in node.elts]
    raise ValueError(f"rejected expression node {type(node).__name__}")


def _compare(op: ast.cmpop, left, right) -> bool:
    if isinstance(op, ast.Eq):
        return left == right
    if isinstance(op, ast.NotEq):
        return left != right
    if isinstance(op, ast.Lt):
        return left < right
    if isinstance(op, ast.LtE):
        return left <= right
    if isinstance(op, ast.Gt):
        return left > right
    if isinstance(op, ast.GtE):
        return left >= right
    if isinstance(op, ast.In):
        return left in right
    if isinstance(op, ast.NotIn):
        return left not in right
    raise ValueError(f"rejected comparison {type(op).__name__}")
