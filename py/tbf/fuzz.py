"""Coverage-guided mutation of rig-script flows.

Pure Python. A seed script is run once under ``tbf run --cover``. Later
iterations mutate one seed flow and keep the mutant when it hits a coverage
bin the corpus has not hit yet. A failing mutant still counts: error-path
bins are coverage. Stock NVC writes ``<top>.ncdb``; fork NVC may also drop
``TBF_COV_DUMP`` when ``TBF_CAP_COV_SHM`` is present. The dump wins when it
is non-empty.
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from tbf_flow.flow import Flow, materialize
from tbf_flow.runner import RunnerFn, _default_runner
from tbf_flow.script import compile_flows

from tbf._common import emit_format, move_aside as _move_aside, parse_generics, repo_root

from .shrink import parse_script

# Pools the integer mutator draws from. Register writes, frame IDs, DLC, and
# data bytes all show up as numeric cmd arguments.
_IDS = (0x20, 0x51, 0x123, 0x7FF)
_DLC = tuple(range(9))
_BYTES = (0x00, 0x11, 0xFF)
# TX0 mailbox on can_ctrl. A duplicate write is retuned into TX1 (+0x20).
_TX0 = {0x40, 0x44, 0x48, 0x4C, 0x50}
# Second mailbox. A duplicated peer write lands here so the case arms that
# the seed flows never touch (TX0 only) become live.
_TX1 = (0x60, 0x64, 0x68, 0x6C, 0x70)

BinId = tuple


@dataclass
class Coverage:
    """Hit counts keyed by a stable bin identity."""

    bins: dict[BinId, int] = field(default_factory=dict)

    @property
    def hit_count(self) -> int:
        return sum(1 for hits in self.bins.values() if hits > 0)

    @property
    def total(self) -> int:
        return len(self.bins)

    def filter(self, substr: str) -> Coverage:
        """Keep bins whose identity text contains ``substr`` (case-insensitive)."""
        needle = substr.lower()
        kept: dict[BinId, int] = {}
        for ident, hits in self.bins.items():
            text = " ".join(str(part) for part in ident).lower()
            if needle in text:
                kept[ident] = hits
        return Coverage(kept)

    def hit_ids(self) -> set[BinId]:
        return {ident for ident, hits in self.bins.items() if hits > 0}


def _local(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


def parse_cov_dump(text: str) -> Coverage:
    """Parse ``TBF_COV_DUMP`` lines ``hier\\tkind\\ttag\\tcount``.

    A bin is hit when ``int(count) > 0``. Identity is ``(hier, kind, tag)``.
    """
    bins: dict[BinId, int] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        hier, kind, tag, count = parts[0], parts[1], parts[2], parts[3]
        try:
            hits = int(count, 10)
        except ValueError:
            continue
        bins[(hier, kind, tag)] = hits
    return Coverage(bins)


def parse_cover_xml(text: str) -> Coverage:
    """Parse nvc ``--cover-export --format=xml``.

    ``statement``, ``branch``, and ``toggle`` elements carry ``hier`` plus
    ``data`` or ``count``. Identity is ``(hier, kind, tag)`` where tag is a
    non-count attribute when one is present, otherwise empty. The hit count
    is ``data`` when it is an integer, else ``count``.
    """
    bins: dict[BinId, int] = {}
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return Coverage()
    kinds = {"statement", "branch", "toggle", "expression"}

    def walk(el: ET.Element, source: str) -> None:
        source = el.get("file") or source
        kind = _local(el.tag).lower()
        if kind in kinds:
            hier = el.get("hier") or el.get("hierarchy") or ""
            extra = ""
            for key, value in el.attrib.items():
                if key in ("hier", "hierarchy", "data", "count"):
                    continue
                extra = value
                break
            # Source file is part of the identity so ``can_ctrl`` matches
            # ``can_ctrl.vhd`` even when the hier path names an instance.
            tag = source if not extra else f"{extra} {source}"
            bins[(hier, kind, tag)] = _xml_hits(el)
        for child in list(el):
            walk(child, source)

    walk(root, "")
    return Coverage(bins)


def _xml_hits(el: ET.Element) -> int:
    data = el.get("data")
    if data is not None:
        try:
            return int(data, 10)
        except ValueError:
            pass
    count = el.get("count")
    if count is not None:
        try:
            return int(count, 10)
        except ValueError:
            pass
    for child in list(el):
        if _local(child.tag).lower() in ("count", "data") and child.text:
            try:
                return int(child.text.strip(), 10)
            except ValueError:
                return 0
    return 0


def parse_cobertura(text: str) -> Coverage:
    """Parse Cobertura XML. Identity is ``(filename, line)``."""
    bins: dict[BinId, int] = {}
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return Coverage()
    for cls in root.iter():
        if _local(cls.tag) != "class":
            continue
        filename = cls.get("filename") or ""
        for line in cls.iter():
            if _local(line.tag) != "line":
                continue
            number = line.get("number")
            if number is None:
                continue
            try:
                hits = int(line.get("hits") or "0", 10)
            except ValueError:
                hits = 0
            bins[(filename, number)] = hits
    return Coverage(bins)


def _claim_dir(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _move_aside(path)
    path.mkdir(parents=True, exist_ok=False)
    return path


def _parse_export(text: str) -> Coverage:
    stripped = text.lstrip()
    if stripped.startswith("<coverage") or "cobertura" in stripped[:400].lower():
        parsed = parse_cobertura(text)
        if parsed.total:
            return parsed
    parsed = parse_cover_xml(text)
    if parsed.total:
        return parsed
    return parse_cobertura(text)


def export_ncdb(ncdb: Path, nvc_bin: str, dest_xml: Path) -> Coverage:
    """Export ``ncdb`` to XML. Try ``--format=xml``, then Cobertura.

    A file already at ``dest_xml`` is moved aside, never deleted.
    """
    dest_xml.parent.mkdir(parents=True, exist_ok=True)
    _move_aside(dest_xml)

    def _run(fmt: str) -> int:
        cmd = [
            nvc_bin,
            "--cover-export",
            f"--format={fmt}",
            f"--output={dest_xml}",
            str(ncdb),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not dest_xml.is_file() or dest_xml.stat().st_size == 0:
            return proc.returncode if proc.returncode != 0 else 1
        return 0

    last_rc = 1
    for attempt in range(3):
        if attempt:
            time.sleep(0.2)
            _move_aside(dest_xml)
        last_rc = _run("xml")
        if last_rc == 0:
            break
        _move_aside(dest_xml)
        last_rc = _run("cobertura")
        if last_rc == 0 and dest_xml.is_file():
            break
    if last_rc != 0 or not dest_xml.is_file():
        raise RuntimeError(f"nvc --cover-export failed for {ncdb}")
    return _parse_export(dest_xml.read_text(encoding="utf-8", errors="replace"))


def _dump_candidates(workdir: Path, dump_path: Path | None) -> list[Path]:
    found: list[Path] = []
    if dump_path is not None:
        found.append(dump_path)
    env_dump = os.environ.get("TBF_COV_DUMP", "").strip()
    if env_dump:
        found.append(Path(env_dump))
    found.append(workdir / "tbf_cov.dump")
    found.extend(sorted(workdir.glob("*.dump")))
    return found


def _find_ncdb(workdir: Path) -> Path | None:
    matches = sorted(workdir.glob("*.ncdb"))
    work = workdir / "work"
    if work.is_dir():
        matches.extend(sorted(work.glob("*.ncdb")))
    for path in matches:
        if path.is_file() and path.stat().st_size > 0:
            return path
    return None


def load_run_coverage(
    workdir: Path,
    nvc_bin: str,
    unit: str,
    dump_path: Path | None = None,
) -> Coverage:
    """Load coverage for one run and filter to ``unit``.

    A non-empty ``TBF_COV_DUMP`` file wins. Otherwise the first ``*.ncdb``
    under ``workdir`` or ``workdir/work`` is exported. ``nvc`` is not invoked
    when a dump is present.
    """
    workdir = Path(workdir)
    for candidate in _dump_candidates(workdir, dump_path):
        if candidate.is_file() and candidate.stat().st_size > 0:
            text = candidate.read_text(encoding="utf-8", errors="replace")
            if text.strip():
                return parse_cov_dump(text).filter(unit)
    ncdb = _find_ncdb(workdir)
    if ncdb is None:
        return Coverage()
    dest = workdir / f"{ncdb.stem}.cover.xml"
    return export_ncdb(ncdb, nvc_bin, dest).filter(unit)


def _parse_int(token: object) -> int | None:
    if isinstance(token, bool) or token is None:
        return None
    if isinstance(token, int):
        return token
    text = str(token).strip()
    if not text:
        return None
    try:
        return int(text, 0)
    except ValueError:
        return None


def _render_num(old: object, value: int) -> object:
    if isinstance(old, int):
        return value
    text = str(old).strip()
    if text.lower().startswith("0x"):
        return hex(value)
    return str(value)


def _pool_for(value: int) -> tuple[int, ...]:
    if value in _TX0 or value in {item + 0x20 for item in _TX0} or value in {item + 0x40 for item in _TX0}:
        # Address of a mailbox register: nudge data-like values below, but
        # the address itself is retuned by the duplicate mutator.
        if value in (0x44, 0x64, 0x84):
            return _IDS
        if value in (0x48, 0x68, 0x88):
            return _DLC
        if value in (0x4C, 0x50, 0x6C, 0x70, 0x8C, 0x90):
            return _BYTES
        return (0, 1)
    if 0 <= value <= 8:
        return _DLC
    if 0 <= value <= 0xFF:
        return _BYTES
    return _IDS


def _other(rng: random.Random, value: int) -> int:
    pool = _pool_for(value)
    choices = [item for item in pool if item != value]
    if not choices:
        choices = list(pool) or [value]
    return rng.choice(choices)


def _copy_op(op: tuple) -> tuple:
    parts: list[object] = []
    for item in op:
        if isinstance(item, tuple):
            parts.append(tuple(item))
        else:
            parts.append(item)
    return tuple(parts)


def _copy_ops(ops: list) -> list:
    return [_copy_op(op) if isinstance(op, tuple) else op for op in ops]


def _replace_arg(op: tuple, index: int, value: object) -> tuple:
    args = list(op[3])
    args[index] = value
    return (op[0], op[1], op[2], tuple(args))


def _mutate_int(ops: list, rng: random.Random) -> list | None:
    slots: list[tuple[int, int, int]] = []
    for i, op in enumerate(ops):
        if not isinstance(op, tuple) or len(op) < 4 or op[0] != "cmd":
            continue
        args = op[3]
        if not isinstance(args, tuple):
            continue
        for j, arg in enumerate(args):
            parsed = _parse_int(arg)
            if parsed is None:
                continue
            slots.append((i, j, parsed))
    if not slots:
        return None
    i, j, parsed = rng.choice(slots)
    updated = _other(rng, parsed)
    out = _copy_ops(ops)
    out[i] = _replace_arg(out[i], j, _render_num(ops[i][3][j], updated))
    return out


def _tx1_value(addr: int, rng: random.Random) -> int:
    if addr == 0x60:
        return 1
    if addr == 0x64:
        return rng.choice(_IDS)
    if addr == 0x68:
        return rng.choice(_DLC)
    return rng.choice(_BYTES)


def _mutate_dup(ops: list, rng: random.Random) -> list | None:
    peers: list[int] = []
    pulses: list[int] = []
    for i, op in enumerate(ops):
        if not isinstance(op, tuple) or len(op) < 3 or op[0] != "cmd":
            continue
        ep = str(op[1])
        name = str(op[2])
        if ep == "peer" and name == "write":
            peers.append(i)
        elif ep == "key" and name == "pulse":
            pulses.append(i)
    if not peers and not pulses:
        return None
    out = _copy_ops(ops)
    # A peer write becomes a second mailbox access (ID, DLC, or data).
    # Key pulses are the fallback for flows that never touch the peer.
    if peers:
        i = rng.choice(peers)
        op = out[i]
        addr = rng.choice(_TX1)
        val = _tx1_value(addr, rng)
        old_args = tuple(op[3]) if len(op) > 3 else ()
        sample_addr = old_args[0] if old_args else addr
        sample_val = old_args[1] if len(old_args) > 1 else val
        new_args = (_render_num(sample_addr, addr), _render_num(sample_val, val))
        if len(old_args) > 2:
            new_args = new_args + old_args[2:]
        out.insert(i + 1, (op[0], op[1], op[2], tuple(new_args)))
        return out
    i = rng.choice(pulses)
    op = out[i]
    args = list(op[3]) if len(op) > 3 else []
    if len(args) >= 2:
        width = _parse_int(args[1])
        if width is not None:
            args[1] = _render_num(op[3][1], max(1, width + rng.choice((20, 200, 400))))
    out.insert(i + 1, (op[0], op[1], op[2], tuple(args)))
    return out


def _mutate_stretch(ops: list, rng: random.Random) -> list | None:
    """One extra ``key pulse`` after an existing one (bus-off / extra error)."""
    pulses = [
        i
        for i, op in enumerate(ops)
        if isinstance(op, tuple) and len(op) >= 3 and op[0] == "cmd" and str(op[1]) == "key" and str(op[2]) == "pulse"
    ]
    if not pulses:
        return None
    i = pulses[-1]
    op = ops[i]
    args = list(op[3]) if len(op) > 3 else [0, 200, 2]
    while len(args) < 3:
        args.append(0)
    width = _parse_int(args[1]) or 200
    args[1] = _render_num(args[1], width + rng.choice((200, 400, 1000)))
    out = _copy_ops(ops)
    out.insert(i + 1, ("cmd", "key", "pulse", tuple(args)))
    return out


def mutate_ops(ops: list, rng: random.Random) -> list:
    """Return a new op list. ``ops`` is not modified.

    Deterministic for a given ``rng`` stream. Tries an integer overwrite, a
    duplicated peer write or key pulse, and an extra key pulse, in an order
    chosen by ``rng``, and keeps the first variant that differs.
    """
    original = _copy_ops(ops)
    # Second-frame duplication first: that is what reaches mailbox and
    # error-state bins the seed flows leave dark. Integer overwrite is the
    # fallback when the flow has neither a peer write nor a key pulse.
    start = rng.randrange(3)
    makers = (_mutate_dup, _mutate_stretch, _mutate_int)
    # Rotate the start so the seed still picks among the three, but try the
    # duplicate mutator before a pure integer tweak when both could apply.
    # Seed 1 on a list that contains a peer write must change the list.
    order = [makers[i % 3] for i in range(start, start + 3)]
    if any(isinstance(op, tuple) and len(op) >= 3 and op[0] == "cmd" and op[1] == "peer" and op[2] == "write" for op in original):
        order = [_mutate_dup] + [fn for fn in order if fn is not _mutate_dup]
    for maker in order:
        mutated = maker(original, rng)
        if mutated is not None and mutated != original:
            return mutated
    return original


@dataclass
class FuzzResult:
    baseline_hits: int
    fuzz_hits: int
    baseline_total: int
    fuzz_total: int
    iterations: int
    kept: int
    unit: str
    corpus_scripts: list
    seed: int
    notes: list[str] = field(default_factory=list)


def _nvc_bin(sim: str) -> str:
    from tbf_cosim.sims import get_sim

    return get_sim(sim).binary


def _call_runner(runner: RunnerFn | None, cmd: list[str], env: dict[str, str]) -> tuple[int, str]:
    if runner is None:
        saved = {key: os.environ.get(key) for key in env}
        os.environ.update(env)
        try:
            return _default_runner(cmd)
        finally:
            for key, previous in saved.items():
                if previous is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = previous
    try:
        return runner(cmd, env)  # type: ignore[call-arg]
    except TypeError:
        return runner(cmd)


def _run_script(
    text: str,
    tb: str,
    sim: str,
    try_dir: Path,
    generics: dict[str, str],
    src: list[str] | None,
    runner: RunnerFn | None,
) -> None:
    try_dir = _claim_dir(try_dir)
    script_path = (try_dir / "try.script").resolve()
    script_path.write_text(text, encoding="utf-8")
    cmd = [
        sys.executable,
        "-m",
        "tbf",
        "run",
        tb,
        "--sim",
        sim,
        "--cover",
        "--workdir",
        str(try_dir),
        "-g",
        f"g_SCRIPT={script_path}",
    ]
    for key, val in generics.items():
        cmd.extend(["-g", f"{key}={val}"])
    for item in src or []:
        cmd.extend(["--src", str(item)])
    extra: dict[str, str] = {}
    if sim == "fork":
        extra["TBF_COV_DUMP"] = str(try_dir / "tbf_cov.dump")
    _call_runner(runner, cmd, extra)


def _flows_of(flows) -> list[Flow]:
    out: list[Flow] = []
    for item in flows:
        if isinstance(item, Flow):
            out.append(Flow(name=item.name, ops=_copy_ops(item.ops), steps=list(item.steps), post_checks=list(item.post_checks), step_timeout_ns=item.step_timeout_ns))
        elif isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], list):
            name, ops = item
            out.append(Flow(name=str(name), ops=_copy_ops(ops), steps=[]))
        else:
            fl = materialize(item)
            out.append(Flow(name=fl.name, ops=_copy_ops(fl.ops), steps=list(fl.steps), post_checks=list(fl.post_checks), step_timeout_ns=fl.step_timeout_ns))
    return out


def fuzz_flows(
    flows,
    *,
    tb: str,
    sim: str,
    workdir: str | Path,
    generics: dict[str, str] | None = None,
    src: list[str] | None = None,
    iterations: int = 12,
    seed: int = 1,
    unit: str = "can_ctrl",
    runner: RunnerFn | None = None,
) -> FuzzResult:
    """Run ``flows`` once, then mutate for ``iterations`` tries.

    ``fuzz_hits`` is the size of the union of hit bin identities and is at
    least ``baseline_hits``. A try is kept when it adds a hit identity, and
    that mutant is appended to the seed pool so later iterations can chain
    off it (not only 1-hop mutations of the original seeds).
    """
    seeds = _flows_of(flows)
    if not seeds:
        raise ValueError("fuzz needs at least one seed flow")
    root = Path(workdir)
    root.mkdir(parents=True, exist_ok=True)
    gens = {str(k): str(v) for k, v in (generics or {}).items()}
    nvc_bin = _nvc_bin(sim if sim in ("nvc", "fork") else "nvc")
    rng = random.Random(seed)
    notes: list[str] = []

    base_dir = root / "fuzz_base"
    _run_script(compile_flows(seeds), tb, sim, base_dir, gens, src, runner)
    try:
        baseline = load_run_coverage(base_dir, nvc_bin, unit)
    except (OSError, RuntimeError) as exc:
        notes.append(f"baseline coverage: {exc}")
        baseline = Coverage()
    hit_ids = set(baseline.hit_ids())
    merged: dict[BinId, int] = dict(baseline.bins)
    kept_scripts: list[str] = []

    for i in range(1, iterations + 1):
        parent = seeds[(i - 1) % len(seeds)]
        # Mix the scheduled parent with a random pick so the seed stream
        # still changes which flow is mutated.
        if len(seeds) > 1 and rng.randrange(2) == 0:
            parent = seeds[rng.randrange(len(seeds))]
        mutant_ops = mutate_ops(parent.ops, rng)
        mutant = Flow(
            name=f"{parent.name}_m{i}",
            ops=mutant_ops,
            steps=list(parent.steps),
            step_timeout_ns=parent.step_timeout_ns,
        )
        text = compile_flows([mutant])
        try_dir = root / f"fuzz_try_{i}"
        _run_script(text, tb, sim, try_dir, gens, src, runner)
        try:
            cov = load_run_coverage(try_dir, nvc_bin, unit)
        except (OSError, RuntimeError) as exc:
            notes.append(f"try {i}: {exc}")
            continue
        fresh = cov.hit_ids() - hit_ids
        for ident, hits in cov.bins.items():
            merged[ident] = max(merged.get(ident, 0), hits)
        if fresh:
            hit_ids |= cov.hit_ids()
            kept_scripts.append(text)
            # Feed the mutant back so later tries can chain off it, not only
            # one hop from the original seeds.
            seeds.append(mutant)
            notes.append(f"kept try {i} {mutant.name} new={len(fresh)}")

    return FuzzResult(
        baseline_hits=baseline.hit_count,
        fuzz_hits=len(hit_ids),
        baseline_total=baseline.total,
        fuzz_total=len(merged),
        iterations=iterations,
        kept=len(kept_scripts),
        unit=unit,
        corpus_scripts=kept_scripts,
        seed=seed,
        notes=notes,
    )


def cmd_fuzz(args) -> int:
    """CLI entry for ``tbf fuzz``. 0 when fuzz coverage grew, else 1.

    Exit 2 when no seed ``--script`` was given.
    """
    if getattr(args, "sim", None) == "forkline":
        from .commands.forkline_cmds import cmd_forkline_fuzz

        return cmd_forkline_fuzz(args)

    script = getattr(args, "script", None)
    if not script:
        print("tbf: fuzz: a seed --script is required", file=sys.stderr)
        return 2
    script_path = Path(script)
    try:
        parsed = parse_script(script_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"tbf: fuzz: {exc}", file=sys.stderr)
        return 2
    if not parsed:
        print("tbf: fuzz: script has no flow", file=sys.stderr)
        return 2
    workdir = Path(args.workdir) if getattr(args, "workdir", None) else (
        repo_root() / "build" / "tbf-fuzz" / args.sim / args.tb
    )
    outdir = Path(args.outdir) if getattr(args, "outdir", None) else workdir / "fuzz"
    try:
        generics = parse_generics(list(getattr(args, "generic", None) or []))
    except SystemExit as exc:
        print(f"tbf: fuzz: {exc}", file=sys.stderr)
        return 2
    src = list(getattr(args, "src", None) or [])
    try:
        result = fuzz_flows(
            parsed,
            tb=args.tb,
            sim=args.sim,
            workdir=workdir,
            generics=generics,
            src=src,
            iterations=int(getattr(args, "iterations", 12) or 12),
            seed=int(getattr(args, "seed", 1) or 1),
            unit=str(getattr(args, "unit", "can_ctrl") or "can_ctrl"),
        )
    except ValueError as exc:
        print(f"tbf: fuzz: {exc}", file=sys.stderr)
        return 2
    outdir.mkdir(parents=True, exist_ok=True)
    for index, text in enumerate(result.corpus_scripts, start=1):
        dest = outdir / f"kept_{index}.script"
        _move_aside(dest)
        dest.write_text(text if isinstance(text, str) else Path(text).read_text(encoding="utf-8"), encoding="utf-8")
    summary = {
        "unit": result.unit,
        "baseline_hits": result.baseline_hits,
        "baseline_total": result.baseline_total,
        "fuzz_hits": result.fuzz_hits,
        "fuzz_total": result.fuzz_total,
        "kept": result.kept,
        "iterations": result.iterations,
        "seed": result.seed,
        "sim": args.sim,
        "notes": result.notes,
    }
    summary_path = outdir / "fuzz_summary.json"
    _move_aside(summary_path)
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    line = (
        f"tbf: fuzz unit={result.unit} baseline={result.baseline_hits}/{result.baseline_total} "
        f"fuzz={result.fuzz_hits}/{result.fuzz_total} kept={result.kept} "
        f"iterations={result.iterations} sim={args.sim}"
    )
    emit_format(getattr(args, "format", "human"), [line], summary)
    if result.fuzz_hits > result.baseline_hits:
        return 0
    return 1
