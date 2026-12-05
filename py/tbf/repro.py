"""Fail-list parsing for ``tbf run --failed`` and ``tbf run --repro``.

The CLI hook lives in ``cli.py``. This module only reads a recorded fail list
and fills the existing ``-k`` / simulator / generic arguments. It does not
parse the command line and it does not start a simulator.

Detection order for one file:

1. ``isolated_tests.json`` — a top-level ``tests`` list whose rows carry
   ``verdict`` (an empty list with ``status`` and no summary keys counts too).
2. ``tbf_summary.json`` — ``failures`` and/or ``totals`` / ``repro_cmd``.
3. JUnit XML — a ``.xml`` file, or a document that starts with ``<testsuite``
   or ``<testsuites``.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from ._common import repo_root

__all__ = [
    "FailList",
    "FailListError",
    "apply_failed_rerun",
    "load_fail_list",
]


class FailListError(ValueError):
    """The fail list is missing or not a document this rerun can use."""


@dataclass(frozen=True)
class FailList:
    """Failed-test names and the simulator inputs recorded with them.

    ``names`` is unique and in first-seen order. ``nothing`` means the file
    recorded a pass (or an empty isolated list): there is nothing to rerun.
    ``rerun_all`` means the file recorded failures but no test names, so the
    whole bench runs again and ``names`` stays empty.
    """

    tb: str | None
    sim: str | None
    generics: tuple[str, ...]
    seed: int | None
    names: tuple[str, ...]
    repro_cmd: str | None
    nothing: bool
    rerun_all: bool


def load_fail_list(path: str | Path) -> FailList:
    """Parse ``path`` into a :class:`FailList`.

    Raises :class:`FailListError` when the file is not a known fail list.
    ``OSError`` propagates when the file cannot be read.
    """
    src = Path(path)
    text = src.read_text(encoding="utf-8").lstrip("\ufeff")
    stripped = text.lstrip()
    data: object = None
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise FailListError(f"tbf: {src} is not valid JSON ({exc})") from exc
    if isinstance(data, dict) and _is_isolated(data):
        return _from_isolated(data)
    if isinstance(data, dict) and _is_summary(data):
        return _from_summary(data)
    if src.suffix.lower() == ".xml" or _looks_like_junit(stripped):
        return _from_junit(text, src)
    raise FailListError(f"tbf: {src} is not a tbf fail list")


def apply_failed_rerun(args: object) -> int | None:
    """Apply ``--failed`` / ``--repro`` onto ``args``.

    Returns an exit code when the command should stop (nothing to rerun,
    ``--list-tests``, or an error). Returns ``None`` when the normal ``tbf run``
    path should continue with ``args.filter`` (and simulator / generics / seed)
    filled in.
    """
    failed = bool(getattr(args, "failed", False))
    repro = getattr(args, "repro", None)
    if not failed and not repro:
        return None
    if getattr(args, "filter", None):
        print("tbf: do not combine --failed/--repro with -k", file=sys.stderr)
        return 2
    try:
        path = _resolve_fail_path(args)
        info = load_fail_list(path)
    except FailListError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"tbf: --failed: {exc}", file=sys.stderr)
        return 2

    explicit = getattr(args, "_sim_explicit", None)
    if info.sim and explicit and explicit != info.sim:
        print(
            f"tbf: simulator {explicit} does not match recorded {info.sim}",
            file=sys.stderr,
        )
        return 2
    if info.sim and not explicit:
        setattr(args, "sim", info.sim)

    recorded_tb = info.tb
    user_tb = getattr(args, "tb", None)
    if recorded_tb and user_tb and user_tb != recorded_tb:
        print(
            f"tbf: testbench {user_tb} does not match recorded {recorded_tb}",
            file=sys.stderr,
        )
        return 2
    if recorded_tb and not user_tb:
        setattr(args, "tb", recorded_tb)

    if info.generics and not list(getattr(args, "generic", None) or []):
        setattr(args, "generic", list(info.generics))
    if (
        info.seed is not None
        and not getattr(args, "seeds", None)
        and _repro_has_flag(info.repro_cmd, "--seeds")
    ):
        setattr(args, "seeds", [info.seed])

    if info.nothing:
        print("tbf: --failed: nothing to rerun", file=sys.stderr)
        return 0

    if info.names:
        setattr(args, "filter", ",".join(info.names))
    _print_rerun(info)
    if getattr(args, "list_tests", False):
        for name in info.names:
            print(name)
        if info.rerun_all and info.tb:
            print(info.tb)
        return 0
    return None


def _resolve_fail_path(args: object) -> Path:
    repro = getattr(args, "repro", None)
    if repro:
        path = Path(str(repro))
        if not path.is_absolute():
            start = getattr(args, "_start_cwd", None) or Path.cwd()
            path = Path(start) / path
        if not path.is_file():
            raise FailListError(f"tbf: --repro: {path} not found")
        return path
    workdir = getattr(args, "workdir", None)
    if workdir:
        base = Path(str(workdir))
    else:
        tb = getattr(args, "tb", None)
        sim = getattr(args, "sim", None)
        if not tb or not sim:
            raise FailListError("tbf: --failed: no summary to rerun")
        base = repo_root() / "build" / "tbf-run" / str(sim) / str(tb)
    isolated = base / "isolated_tests.json"
    if isolated.is_file():
        return isolated
    summary = base / "tbf_summary.json"
    if summary.is_file():
        return summary
    raise FailListError("tbf: --failed: no summary to rerun")


def _print_rerun(info: FailList) -> None:
    sim = f" sim={info.sim}" if info.sim else ""
    if info.names:
        shown = ", ".join(info.names)
        print(
            f"tbf: --failed rerunning {len(info.names)} test(s): {shown}{sim}",
            file=sys.stderr,
        )
    else:
        target = info.tb or "bench"
        print(f"tbf: --failed rerunning {target}{sim}", file=sys.stderr)
    if info.repro_cmd:
        print(f"repro: {info.repro_cmd}", file=sys.stderr)


def _is_isolated(data: dict) -> bool:
    tests = data.get("tests")
    if not isinstance(tests, list):
        return False
    rows = [item for item in tests if isinstance(item, dict)]
    if any("verdict" in item for item in rows):
        return True
    if rows:
        return False
    return "status" in data and "failures" not in data and "totals" not in data


def _is_summary(data: dict) -> bool:
    return "failures" in data or "totals" in data or "repro_cmd" in data


def _looks_like_junit(stripped: str) -> bool:
    head = stripped
    if head.startswith("<?xml"):
        end = head.find("?>")
        if end != -1:
            head = head[end + 2 :].lstrip()
    return head.startswith("<testsuite") or head.startswith("<testsuites")


def _from_isolated(data: dict) -> FailList:
    names: list[str] = []
    seen: set[str] = set()
    repro: str | None = _text(data.get("repro_cmd"))
    unnamed = False
    tests = data.get("tests")
    rows = tests if isinstance(tests, list) else []
    for row in rows:
        if not isinstance(row, dict):
            continue
        verdict = (_text(row.get("verdict")) or "").upper()
        if not verdict or verdict == "PASS":
            continue
        label = _text(row.get("test"))
        if label:
            _add(names, seen, label)
        else:
            unnamed = True
        if repro is None:
            repro = _text(row.get("repro_cmd"))
    if repro is None:
        for row in rows:
            if isinstance(row, dict):
                repro = _text(row.get("repro_cmd"))
                if repro:
                    break
    generics, seed, repro_sim, repro_tb = _from_repro(repro)
    if not generics:
        generics = _explicit_generics(data)
    if seed is None:
        seed = _seed_field(data.get("seed"))
    tb = _text(data.get("tb")) or repro_tb
    sim = _text(data.get("sim")) or repro_sim
    if names:
        return _listed(tb, sim, generics, seed, names, repro, rerun_all=False)
    if unnamed:
        return _listed(tb, sim, generics, seed, [], repro, rerun_all=True)
    return _listed(tb, sim, generics, seed, [], repro, nothing=True)


def _from_summary(data: dict) -> FailList:
    names: list[str] = []
    seen: set[str] = set()
    saw_item = False
    failures = data.get("failures")
    if isinstance(failures, list):
        for item in failures:
            if not isinstance(item, dict):
                saw_item = True
                continue
            saw_item = True
            _add(names, seen, _text(item.get("test")))
    repro = _text(data.get("repro_cmd"))
    generics, cmd_seed, repro_sim, repro_tb = _from_repro(repro)
    if not generics:
        generics = _explicit_generics(data)
    seed = cmd_seed if cmd_seed is not None else _seed_field(data.get("seed"))
    tb = _text(data.get("tb")) or _text(data.get("suite")) or repro_tb
    sim = _text(data.get("sim")) or repro_sim
    if names:
        return _listed(tb, sim, generics, seed, names, repro, rerun_all=False)
    if saw_item or _summary_failed(data):
        return _listed(tb, sim, generics, seed, [], repro, rerun_all=True)
    return _listed(tb, sim, generics, seed, [], repro, nothing=True)


def _summary_failed(data: dict) -> bool:
    totals = data.get("totals")
    if isinstance(totals, dict):
        try:
            if int(totals.get("failures") or 0) > 0:
                return True
        except (TypeError, ValueError):
            return True
    status = (_text(data.get("status")) or "").upper()
    if status in {"FAIL", "FAILED", "ERROR", "FLAKY"}:
        return True
    return bool(_text(data.get("error")))


def _from_junit(text: str, src: Path) -> FailList:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise FailListError(f"tbf: {src} is not valid JUnit XML ({exc})") from exc
    suites = list(_iter_suites(root))
    if not suites and _local(root.tag) not in {"testsuite", "testsuites"}:
        raise FailListError(f"tbf: {src} is not a tbf fail list")
    suite_names = [_text(suite.get("name")) for suite in suites]
    suite_names = [name for name in suite_names if name]
    tb = _tb_from_suites(suite_names)
    sim: str | None = None
    seed: int | None = None
    repro: str | None = None
    names: list[str] = []
    seen: set[str] = set()
    unnamed = False
    for suite in suites:
        for child in list(suite):
            kind = _local(child.tag)
            if kind == "properties":
                found_sim, found_seed = _properties(list(child))
                sim = sim or found_sim
                if seed is None:
                    seed = found_seed
            elif kind == "property":
                found_sim, found_seed = _properties([child])
                sim = sim or found_sim
                if seed is None:
                    seed = found_seed
            elif kind == "system-out" and repro is None:
                repro = _text(child.text)
            elif kind == "testcase":
                if not _case_failed(child):
                    continue
                label = _junit_name(_text(child.get("name")), tb)
                if label:
                    _add(names, seen, label)
                else:
                    unnamed = True
    generics, cmd_seed, repro_sim, repro_tb = _from_repro(repro)
    if seed is None:
        seed = cmd_seed
    tb = tb or repro_tb
    sim = sim or repro_sim
    if names:
        return _listed(tb, sim, generics, seed, names, repro, rerun_all=False)
    if unnamed:
        return _listed(tb, sim, generics, seed, [], repro, rerun_all=True)
    return _listed(tb, sim, generics, seed, [], repro, nothing=True)


def _listed(
    tb: str | None,
    sim: str | None,
    generics: tuple[str, ...],
    seed: int | None,
    names: list[str],
    repro: str | None,
    *,
    nothing: bool = False,
    rerun_all: bool = False,
) -> FailList:
    return FailList(
        tb=tb,
        sim=sim,
        generics=generics,
        seed=seed,
        names=tuple(names),
        repro_cmd=repro,
        nothing=nothing,
        rerun_all=rerun_all and not names and not nothing,
    )


def _iter_suites(node: ET.Element):
    if _local(node.tag) == "testsuite":
        yield node
    for child in list(node):
        if _local(child.tag) in {"testsuite", "testsuites"}:
            yield from _iter_suites(child)


def _case_failed(case: ET.Element) -> bool:
    return any(_local(child.tag) in {"failure", "error"} for child in list(case))


def _properties(nodes: list[ET.Element]) -> tuple[str | None, int | None]:
    sim: str | None = None
    seed: int | None = None
    for node in nodes:
        if _local(node.tag) != "property":
            continue
        key = _text(node.get("name"))
        value = _text(node.get("value"))
        if key == "sim" and value and sim is None:
            sim = value
        elif key == "seed" and seed is None:
            seed = _seed_field(value)
    return sim, seed


def _tb_from_suites(names: list[str]) -> str | None:
    plain = [name for name in names if "." not in name]
    if plain:
        return plain[0]
    prefixes: list[str] = []
    for name in names:
        if "." in name:
            prefixes.append(name.rsplit(".", 1)[0])
    if prefixes and len(set(prefixes)) == 1:
        return prefixes[0]
    return names[0] if names else None


def _junit_name(name: str, tb: str | None) -> str:
    if not name:
        return ""
    if tb and name == tb:
        return ""
    prefix = f"{tb}." if tb else ""
    if prefix and name.startswith(prefix):
        return name[len(prefix) :]
    return name


def _explicit_generics(data: dict) -> tuple[str, ...]:
    raw = data.get("generics")
    if raw is None:
        raw = data.get("generic")
    found: list[str] = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            name = _text(key)
            if name:
                found.append(f"{name}={value}")
    elif isinstance(raw, list):
        for item in raw:
            text = _text(item)
            if text and "=" in text:
                found.append(text)
    return tuple(found)


def _from_repro(repro: str | None) -> tuple[tuple[str, ...], int | None, str | None, str | None]:
    if not repro:
        return (), None, None, None
    tokens = _tokens(repro)
    generics: list[str] = []
    seed: int | None = None
    sim: str | None = None
    tb: str | None = None
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in {"-g", "--generic"} and index + 1 < len(tokens):
            generics.append(tokens[index + 1])
            index += 2
            continue
        if token == "--sim" and index + 1 < len(tokens):
            sim = tokens[index + 1]
            index += 2
            continue
        if token == "--seeds" and index + 1 < len(tokens):
            seed = _first_int(tokens[index + 1])
            index += 2
            continue
        if token == "run" and index + 1 < len(tokens) and not tokens[index + 1].startswith("-"):
            tb = tokens[index + 1].split("::", 1)[0]
        index += 1
    return tuple(generics), seed, sim, tb


def _repro_has_flag(repro: str | None, flag: str) -> bool:
    if not repro:
        return False
    return flag in _tokens(repro)


def _tokens(repro: str) -> list[str]:
    try:
        return shlex.split(repro, posix=(os.name != "nt"))
    except ValueError:
        return repro.split()


def _first_int(text: str) -> int | None:
    piece = ""
    for char in text:
        if char.isdigit() or (char == "-" and not piece):
            piece += char
            continue
        break
    if piece in {"", "-"}:
        return None
    try:
        return int(piece, 10)
    except ValueError:
        return None


def _seed_field(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            try:
                return int(text, 10)
            except ValueError:
                return None
    return None


def _add(names: list[str], seen: set[str], name: str) -> None:
    if name and name not in seen:
        seen.add(name)
        names.append(name)


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _local(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag
