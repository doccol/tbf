"""Run plans grouped by simulator and hashed generic elaboration."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from .generics import validate
from .pairwise import pairwise, product

__all__ = ["RunSpec", "configs_run", "execute_run", "group_by_elab", "plan"]


@dataclass(frozen=True)
class RunSpec:
    sim: str
    generics: dict
    key: str
    tb: str = ""
    expect_fail: bool = field(default=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "generics", _stable(self.generics))


def plan(tb: str, sims: list[str], configs: list[dict]) -> list[RunSpec]:
    """One ``RunSpec`` per simulator and config, generics in sorted key order."""
    specs: list[RunSpec] = []
    for sim in sims:
        for config in configs:
            generics = _stable(_generic_items(config))
            expect = bool(config.get("expect_fail"))
            specs.append(
                RunSpec(sim=sim, generics=generics, key=_key(sim, generics), tb=tb, expect_fail=expect)
            )
    return specs


def group_by_elab(runs: list[RunSpec]) -> dict[tuple[str, str], list[RunSpec]]:
    """Group runs that share a simulator and the same hashed generics."""
    groups: dict[tuple[str, str], list[RunSpec]] = {}
    for run in runs:
        groups.setdefault((run.sim, run.key), []).append(run)
    return groups


def execute_run(tb: str, sim: str, generics: dict, workdir: str) -> int:
    """Launch ``tbf run``. Tests monkeypatch this so a bad generic never starts a sim."""
    from tbf.cli import main

    argv = ["run", tb, "--sim", sim, "--format", "llm", "--workdir", workdir]
    for name, value in _stable(generics).items():
        argv.extend(["-g", f"{name}={_vhdl(value)}"])
    return int(main(argv))


def configs_show(profile_source: str, name: str) -> int:
    import sys

    from .profiles import load_profiles

    try:
        resolved = load_profiles(profile_source).resolve(name)
    except (OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    for key, value in _stable(resolved).items():
        print(f"{key}: {_vhdl(value)}")
    return 0


def configs_sweep(
    profile_source: str,
    *,
    entity: str | None = None,
    pairwise_mode: bool = True,
    fmt: str = "table",
    seed: int = 0,
) -> int:
    import json
    import sys

    from .profiles import load_profiles

    try:
        loaded = load_profiles(profile_source)
        rows = _expand(loaded, pairwise_mode, seed)
    except (OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if entity is not None:
        from .generics import parse_entity_generics

        declared = parse_entity_generics(entity)
        problems: list[str] = []
        for row in rows:
            problems.extend(validate(_generic_items(row), declared))
        if problems:
            for item in problems:
                print(item, file=sys.stderr)
            return 2
    printable = [_stable(_generic_items(row)) for row in rows]
    if fmt == "json":
        print(json.dumps(printable, indent=2, default=_vhdl))
        return 0
    print(f"{'#':<4} generics")
    for index, row in enumerate(printable):
        gens = " ".join(f"{name}={_vhdl(value)}" for name, value in row.items())
        print(f"{index:<4} {gens}")
    return 0


def configs_run(
    tb: str,
    profile_source: str,
    sim: str,
    *,
    pairwise_mode: bool = True,
    jobs: int | None = None,
    entity: str | None = None,
    seed: int = 0,
) -> int:
    """Validate, then run each config. Exit 0 only when every row meets its expectation."""
    import os
    import sys
    from concurrent.futures import ThreadPoolExecutor

    from .profiles import load_profiles

    try:
        loaded = load_profiles(profile_source)
        configs = _expand(loaded, pairwise_mode, seed)
    except (OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if entity is not None:
        from .generics import parse_entity_generics

        declared = parse_entity_generics(entity)
        problems: list[str] = []
        for config in configs:
            problems.extend(validate(_generic_items(config), declared))
        if problems:
            for item in problems:
                print(item, file=sys.stderr)
            return 2
    specs = plan(tb, [sim], configs)
    grouped = group_by_elab(specs)
    count = os.cpu_count() or 1
    workers = jobs if jobs is not None else max(1, min(8, count))
    if workers < 1:
        print("-j must be >= 1", file=sys.stderr)
        return 2
    from tbf_cosim.defsim import cap_jobs

    workers = cap_jobs(sim, workers)

    def _one(spec: RunSpec) -> tuple[RunSpec, int]:
        workdir = _workdir(spec)
        rc = execute_run(spec.tb, spec.sim, spec.generics, workdir)
        return spec, rc

    ordered = [group[0] for group in grouped.values()]
    with ThreadPoolExecutor(max_workers=min(workers, max(1, len(ordered)))) as pool:
        results = list(pool.map(_one, ordered))
    ok = True
    print(f"{'key':<12} {'sim':<6} {'verdict':<6} generics")
    for spec, rc in results:
        passed = rc == 0
        good = (not passed) if spec.expect_fail else passed
        verdict = "PASS" if good else "FAIL"
        if spec.expect_fail:
            verdict = "XPASS" if passed else "XFAIL"
            good = not passed
        if not good:
            ok = False
        gens = " ".join(f"{name}={_vhdl(value)}" for name, value in spec.generics.items())
        print(f"{spec.key:<12} {spec.sim:<6} {verdict:<6} {gens}")
    return 0 if ok else 1


def _expand(loaded, pairwise_mode: bool, seed: int) -> list[dict]:
    data = loaded.data
    has_sweep = isinstance(data.get("sweep"), dict) or (
        isinstance(data.get("matrix"), dict) and isinstance(data["matrix"].get("sweep"), dict)
    )
    if has_sweep:
        params, rules = loaded.sweep()
        rows = pairwise(params, rules, seed) if pairwise_mode else product(params, rules)
        base = data.get("base")
        if isinstance(base, str):
            common = loaded.resolve(base)
            rows = [{**common, **row} for row in rows]
        return rows
    if not loaded.profiles:
        raise ValueError("nothing to run: add profiles or a sweep")
    configs = []
    for name in loaded.profiles:
        row = loaded.resolve(name)
        if loaded.expect_fail(name):
            row = dict(row)
            row["expect_fail"] = True
        configs.append(row)
    return configs


def _generic_items(config: dict) -> dict:
    return {key: value for key, value in config.items() if key not in ("extends", "expect_fail")}


def _stable(generics: dict) -> dict:
    return {str(key): value for key, value in sorted(generics.items(), key=lambda item: str(item[0]))}


def _vhdl(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _key(sim: str, generics: dict) -> str:
    body = sim + "\n" + "\n".join(f"{name}={_vhdl(value)}" for name, value in generics.items())
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]


def _workdir(spec: RunSpec) -> str:
    from pathlib import Path

    from tbf.cli import repo_root

    path = repo_root() / "build" / "tbf-run" / spec.sim / spec.tb / f"cfg_{spec.key}"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)
