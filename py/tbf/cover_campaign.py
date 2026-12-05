"""Run seeds against coverage v2 until goals are met.

Each seed is a fresh ``tbf run`` (``--no-memo``). Hit counts are not summed:
a bin is closed when any seed hits it, so merged ``missed`` is the
intersection of the per-seed ``lo``/``hi`` pairs. A truncated ``missed``
list (``missed_more``) is not treated as fully closed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tbf._common import emit_format, format_repro, move_aside, repo_root

_SEED_GENERIC = "g_SEED"
_RUN_TIMEOUT_S = 180


def pct_of(hit: int, bins: int) -> float:
    """One decimal place, truncated, matching ``p_write_pct`` in ``tbf_rand_pkg``."""
    if bins <= 0:
        return 100.0
    tenths = (int(hit) * 1000) // int(bins)
    return (tenths // 10) + (tenths % 10) / 10.0


def _norm_pair(item: object) -> tuple[int, int] | None:
    if not isinstance(item, dict):
        return None
    try:
        lo = int(item["lo"])
        hi = int(item["hi"])
    except (KeyError, TypeError, ValueError):
        return None
    if lo > hi:
        lo, hi = hi, lo
    return lo, hi


def merge_coverage(runs: list[list[dict]]) -> list[dict]:
    """Intersect missed bins across runs. ``hit`` is ``bins - len(missed)``.

    ``goal`` is the max goal reported for that name. ``pct`` follows
    :func:`pct_of`. Any ``missed_more`` flag is kept: the listed intersection
    can be empty while a truncated bin is still open.
    """
    present = [rows for rows in runs if isinstance(rows, list)]
    n_runs = len(present)
    order: list[str] = []
    grouped: dict[str, list[dict]] = {}
    for rows in present:
        for row in rows:
            if not isinstance(row, dict) or "name" not in row:
                continue
            name = str(row["name"])
            if name not in grouped:
                order.append(name)
                grouped[name] = []
            grouped[name].append(row)
    merged: list[dict] = []
    for name in order:
        group = grouped[name]
        sets: list[set[tuple[int, int]]] = []
        missed_more = len(group) < n_runs
        goals: list[int] = []
        bin_counts: list[int] = []
        kind = str(group[0].get("kind") or "point")
        for row in group:
            pairs: set[tuple[int, int]] = set()
            for item in row.get("missed") or []:
                pair = _norm_pair(item)
                if pair is not None:
                    pairs.add(pair)
            sets.append(pairs)
            if row.get("missed_more"):
                missed_more = True
            try:
                goals.append(int(row.get("goal") or 0))
            except (TypeError, ValueError):
                goals.append(0)
            try:
                bin_counts.append(int(row.get("bins") or 0))
            except (TypeError, ValueError):
                bin_counts.append(0)
        inter = set.intersection(*sets) if sets else set()
        missed: list[dict] = []
        seen: set[tuple[int, int]] = set()
        for row in group:
            for item in row.get("missed") or []:
                pair = _norm_pair(item)
                if pair is None or pair not in inter or pair in seen:
                    continue
                seen.add(pair)
                missed.append({"lo": pair[0], "hi": pair[1]})
        bins = max(bin_counts) if bin_counts else 0
        hit = bins - len(missed)
        if hit < 0:
            hit = 0
        out = {
            "name": name,
            "kind": kind,
            "bins": bins,
            "hit": hit,
            "pct": pct_of(hit, bins),
            "goal": max(goals) if goals else 0,
            "missed": missed,
        }
        if missed_more:
            out["missed_more"] = True
        merged.append(out)
    return merged


def goal_met(hit: int, bins: int, goal: int) -> bool:
    """Same predicate as ``tbf_cov_check``: ``hit * 100 >= goal * bins``."""
    if bins <= 0:
        return True
    return int(hit) * 100 >= int(goal) * int(bins)


def coverage_closed(rows: list[dict]) -> bool:
    """True when every row meets its goal and closure is not uncertain.

    A goal of 0 does not require an empty ``missed`` list. ``missed_more``
    never counts as fully closed, even when the listed intersection is empty.
    """
    if not rows:
        return False
    for row in rows:
        if row.get("missed_more"):
            return False
        try:
            bins = int(row.get("bins") or 0)
            hit = int(row.get("hit") or 0)
            goal = int(row.get("goal") or 0)
        except (TypeError, ValueError):
            return False
        if not goal_met(hit, bins, goal):
            return False
        missed = row.get("missed") or []
        if goal != 0 and missed:
            return False
    return True


def llm_lines(tb: str, rows: list[dict], *, passed: bool, seeds: list[int]) -> list[str]:
    """One PASS line, or a short FAIL block with ``to hit:`` hints."""
    if passed:
        return [f"PASS {tb} cover seeds={len(seeds)}"]
    lines = [f"FAIL {tb} cover seeds={len(seeds)}"]
    for row in rows:
        lines.extend(_open_lines(row))
    return lines


def _open_lines(row: dict) -> list[str]:
    name = str(row.get("name") or "coverage")
    try:
        bins = int(row.get("bins") or 0)
        hit = int(row.get("hit") or 0)
        goal = int(row.get("goal") or 0)
    except (TypeError, ValueError):
        bins, hit, goal = 0, 0, 0
    missed = []
    for item in row.get("missed") or []:
        pair = _norm_pair(item)
        if pair is not None:
            missed.append(pair)
    unmet = not goal_met(hit, bins, goal)
    truncated = bool(row.get("missed_more"))
    if not unmet and not missed and not truncated:
        return []
    lines = [name]
    if unmet:
        lines.append(f"to hit: {name} goal {goal} unmet (hit {hit}/{bins})")
    for lo, hi in missed:
        lines.append(f"to hit: {name} {lo}..{hi}")
    if truncated:
        lines.append(f"to hit: {name} missed list truncated")
    return lines


def resolve_seeds(spec: object, max_seeds: int) -> list[int]:
    """Default ``1..max_seeds``. An explicit spec is still capped at ``max_seeds``."""
    cap = max(0, int(max_seeds))
    if spec is None:
        seeds = list(range(1, cap + 1))
    elif isinstance(spec, str):
        from tbf.cli import parse_seeds

        seeds = parse_seeds(spec)
    else:
        seeds = [int(item) for item in spec]  # type: ignore[union-attr]
    return seeds[:cap]


def generics_for_seed(items: list[str] | None, seed: int, name: str = _SEED_GENERIC) -> list[str]:
    """User ``-g`` values, with ``name`` replaced by this seed."""
    kept: list[str] = []
    for item in items or []:
        key = item.split("=", 1)[0].strip()
        if key == name:
            continue
        kept.append(item)
    kept.append(f"{name}={int(seed)}")
    return kept


def cover_run_argv(
    tb: str,
    sim: str,
    workdir: str | Path,
    seed: int,
    generics: list[str] | None,
    src: list[str] | None,
    extra: list[str] | None = None,
) -> list[str]:
    """``tbf run`` for one seed. Memo is off."""
    cmd = [
        sys.executable,
        "-m",
        "tbf",
        "run",
        str(tb),
        "--sim",
        str(sim),
        "--workdir",
        str(workdir),
        "--no-memo",
        "--format",
        "json",
    ]
    for item in generics_for_seed(generics, seed):
        cmd.extend(["-g", item])
    for item in src or []:
        cmd.extend(["--src", str(item)])
    for item in extra or []:
        cmd.append(str(item))
    if "--memo" in cmd:
        raise RuntimeError("cover campaign must not pass --memo")
    return cmd


def load_coverage(workdir: str | Path) -> list[dict] | None:
    """Coverage array from ``<workdir>/tbf_summary.json``, or None when absent."""
    path = Path(workdir) / "tbf_summary.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    rows = data.get("coverage")
    if not isinstance(rows, list):
        return None
    return [row for row in rows if isinstance(row, dict)]


def _extra_run_flags(args: object) -> list[str]:
    flags: list[str] = []
    accel = getattr(args, "accel", None)
    if accel:
        flags.extend(["--accel", str(accel)])
    if getattr(args, "no_cache", False):
        flags.append("--no-cache")
    if getattr(args, "keep_going", False):
        flags.append("--keep-going")
    if getattr(args, "legacy", False):
        flags.append("--legacy")
    if getattr(args, "allow_assert", False):
        flags.append("--allow-assert")
    filt = getattr(args, "filter", None)
    if filt:
        flags.extend(["-k", str(filt)])
    stop = getattr(args, "stop_time", None)
    if stop:
        flags.extend(["--stop-time", str(stop)])
    for handler in getattr(args, "handlers", None) or []:
        flags.extend(["--handlers", str(handler)])
    return flags


def _repro(tb: str, sim: str, seed: int, generics: list[str], src: list[str]) -> str:
    from tbf_cosim.sims import tbf_relpath

    parts = ["run", tb, "--sim", sim, "--no-memo"]
    for item in generics_for_seed(generics, seed):
        parts.extend(["-g", item])
    for item in src:
        parts.extend(["--src", item])
    return format_repro(parts, pythonpath=tbf_relpath("py"))


def _write_summary(root: Path, summary: dict) -> None:
    text = json.dumps(summary, indent=2) + "\n"
    root.mkdir(parents=True, exist_ok=True)
    for name in ("tbf_summary.json", "cover_summary.json"):
        path = root / name
        move_aside(path)
        path.write_text(text, encoding="utf-8")


def _run_seed(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd,
            cwd=os.getcwd(),
            env=os.environ.copy(),
            text=True,
            capture_output=True,
            check=False,
            timeout=_RUN_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        return subprocess.CompletedProcess(cmd, 124, out, err or "tbf: cover: seed timed out")


def cmd_cover(args: object) -> int:
    """CLI entry for ``tbf verify cover``. 0 when goals are met, else 1."""
    tb = str(getattr(args, "tb", "") or "")
    sim = str(getattr(args, "sim", "") or "")
    if not tb or not sim:
        print("tbf: cover: a testbench and --sim are required", file=sys.stderr)
        return 2
    try:
        cap = int(getattr(args, "max_seeds", 8) if getattr(args, "max_seeds", None) is not None else 8)
    except (TypeError, ValueError):
        cap = 8
    try:
        seeds = resolve_seeds(getattr(args, "seeds", None), cap)
    except ValueError as exc:
        print(f"tbf: cover: {exc}", file=sys.stderr)
        return 2
    generics = [str(item) for item in (getattr(args, "generic", None) or [])]
    src = [str(item) for item in (getattr(args, "src", None) or [])]
    extra = _extra_run_flags(args)
    work = getattr(args, "workdir", None)
    root = Path(work) if work else repo_root() / "build" / "tbf-cover" / sim / tb
    root.mkdir(parents=True, exist_ok=True)

    collected: list[list[dict]] = []
    ran: list[int] = []
    complete = True
    last_seed = seeds[0] if seeds else 1
    for seed in seeds:
        last_seed = seed
        ran.append(seed)
        seed_dir = root / f"cover_{seed}"
        cmd = cover_run_argv(tb, sim, seed_dir, seed, generics, src, extra)
        proc = _run_seed(cmd)
        rows = load_coverage(seed_dir)
        if rows is None:
            complete = False
            tail = ((proc.stdout or "") + (proc.stderr or "")).strip()
            if len(tail) > 2000:
                tail = tail[-2000:]
            print(f"tbf: cover: seed {seed} produced no coverage", file=sys.stderr)
            if tail:
                print(tail, file=sys.stderr)
            continue
        collected.append(rows)
        merged_now = merge_coverage(collected)
        if complete and coverage_closed(merged_now):
            break

    merged = merge_coverage(collected)
    passed = complete and coverage_closed(merged)
    summary = {
        "tb": tb,
        "sim": sim,
        "status": "PASS" if passed else "FAIL",
        "seeds": ran,
        "coverage": merged,
        "repro_cmd": _repro(tb, sim, last_seed, generics, src),
    }
    _write_summary(root, summary)
    lines = llm_lines(tb, merged, passed=passed, seeds=ran)
    if not complete and not passed:
        lines.append("to hit: a seed produced no coverage")
    emit_format(getattr(args, "format", "human"), lines, summary)
    return 0 if passed else 1
