"""Deterministic greedy all-pairs (AETG-style) and full cartesian product."""

from __future__ import annotations

import itertools
import random
from typing import Iterable

from .profiles import eval_constraint

__all__ = ["pairwise", "pairwise_report", "product"]


def product(params: dict[str, list], constraints: Iterable[str] | None = None) -> list[dict]:
    """Full factorial, dropping rows rejected by ``constraints``."""
    rules = list(constraints or [])
    names = list(params)
    rows: list[dict] = []
    domains = [list(params[name]) for name in names]
    for combo in itertools.product(*domains):
        row = dict(zip(names, combo))
        if _holds(row, rules):
            rows.append(row)
    return rows


def pairwise(
    params: dict[str, list],
    constraints: Iterable[str] | None = None,
    seed: int = 0,
) -> list[dict]:
    rows, _uncovered = pairwise_report(params, constraints, seed)
    return rows


def pairwise_report(
    params: dict[str, list],
    constraints: Iterable[str] | None = None,
    seed: int = 0,
) -> tuple[list[dict], list[dict]]:
    """Greedy all-pairs. Impossible pairs are omitted from the target and returned."""
    rules = list(constraints or [])
    names = list(params)
    if not names:
        return [], []
    if len(names) == 1:
        rows = [{names[0]: value} for value in params[names[0]] if _feasible({names[0]: value}, params, rules)]
        return rows, []
    target, impossible = _pairs(params, rules)
    uncovered = set(target)
    rng = random.Random(seed)
    rows: list[dict] = []
    attempts = max(8, len(names) * 4)
    while uncovered:
        best: dict | None = None
        best_score = -1
        for _ in range(attempts):
            candidate = _candidate(names, params, uncovered, rules, rng)
            if candidate is None:
                continue
            score = _score(candidate, names, uncovered)
            if score > best_score:
                best = candidate
                best_score = score
        if best is None or best_score <= 0:
            pair = min(uncovered)
            best = _complete_pair(pair, names, params, rules, rng)
            if best is None:
                uncovered.remove(pair)
                continue
        rows.append(best)
        uncovered -= _covered_by(best, names, uncovered)
    return rows, [_pair_dict(item) for item in impossible]


def _pairs(params: dict[str, list], rules: list[str]) -> tuple[set[tuple], list[tuple]]:
    names = list(params)
    feasible: set[tuple] = set()
    impossible: list[tuple] = []
    for i, j in itertools.combinations(range(len(names)), 2):
        for left in params[names[i]]:
            for right in params[names[j]]:
                pair = ((names[i], _freeze(left)), (names[j], _freeze(right)))
                if _pair_possible(names, params, names[i], left, names[j], right, rules):
                    feasible.add(pair)
                else:
                    impossible.append(pair)
    return feasible, impossible


def _pair_possible(names, params, ni, vi, nj, vj, rules) -> bool:
    domains = []
    for name in names:
        if name == ni:
            domains.append([vi])
        elif name == nj:
            domains.append([vj])
        else:
            domains.append(list(params[name]))
    for combo in itertools.product(*domains):
        row = dict(zip(names, combo))
        if _holds(row, rules):
            return True
    return False


def _feasible(row: dict, params: dict[str, list], rules: list[str]) -> bool:
    names = list(params)
    domains = []
    for name in names:
        if name in row:
            domains.append([row[name]])
        else:
            domains.append(list(params[name]))
    for combo in itertools.product(*domains):
        full = dict(zip(names, combo))
        if _holds(full, rules):
            return True
    return False


def _candidate(names, params, uncovered, rules, rng: random.Random) -> dict | None:
    order = list(names)
    rng.shuffle(order)
    chosen: dict = {}
    for name in order:
        best_value = None
        best_score = -1
        values = list(params[name])
        rng.shuffle(values)
        for value in values:
            trial = dict(chosen)
            trial[name] = value
            if not _feasible(trial, params, rules):
                continue
            score = _score(trial, names, uncovered)
            if score > best_score:
                best_value = value
                best_score = score
        if best_value is None:
            return None
        chosen[name] = best_value
    return {name: chosen[name] for name in names}


def _complete_pair(pair, names, params, rules, rng: random.Random) -> dict | None:
    (n1, v1), (n2, v2) = pair
    seed_row = {n1: _thaw(v1, params[n1]), n2: _thaw(v2, params[n2])}
    order = [name for name in names if name not in seed_row]
    rng.shuffle(order)
    chosen = dict(seed_row)
    for name in order:
        placed = False
        values = list(params[name])
        rng.shuffle(values)
        for value in values:
            trial = dict(chosen)
            trial[name] = value
            if _feasible(trial, params, rules):
                chosen[name] = value
                placed = True
                break
        if not placed:
            return None
    if not _holds(chosen, rules):
        return None
    return {name: chosen[name] for name in names}


def _score(row: dict, names: list[str], uncovered: set[tuple]) -> int:
    return sum(1 for pair in _pairs_in(row, names) if pair in uncovered)


def _covered_by(row: dict, names: list[str], uncovered: set[tuple]) -> set[tuple]:
    return {pair for pair in _pairs_in(row, names) if pair in uncovered}


def _pairs_in(row: dict, names: list[str]) -> list[tuple]:
    found = []
    present = [name for name in names if name in row]
    for i, j in itertools.combinations(range(len(present)), 2):
        a, b = present[i], present[j]
        found.append(((a, _freeze(row[a])), (b, _freeze(row[b]))))
    return found


def _holds(row: dict, rules: list[str]) -> bool:
    return all(eval_constraint(rule, row) for rule in rules)


def _freeze(value):
    if isinstance(value, (list, dict)):
        return repr(value)
    return value


def _thaw(frozen, domain: list):
    for value in domain:
        if _freeze(value) == frozen or value == frozen:
            return value
    return frozen


def _pair_dict(pair: tuple) -> dict:
    (n1, v1), (n2, v2) = pair
    return {n1: v1, n2: v2}
