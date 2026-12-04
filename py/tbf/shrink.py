"""Delta-debug a failing rig script down to a 1-minimal op list.

Pure Python. A candidate is interesting when a one-flow script of those ops
still fails under ``tbf run``. Nothing here forks a simulator itself; the
caller supplies a ``RunnerFn`` (the default shells out through ``tbf_flow``).
"""

from __future__ import annotations

import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

from tbf_flow.flow import Flow
from tbf_flow.runner import RunnerFn, _default_runner, parse_run
from tbf_flow.script import compile_flows

from tbf_cosim.sims import tbf_relpath
from tbf._common import emit_format, move_aside as _move_aside, parse_generics, repo_root


def _tokens(line: str) -> list[str]:
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i].isspace():
            i += 1
        if i >= n:
            break
        if line[i] == '"':
            i += 1
            buf: list[str] = []
            while i < n and line[i] != '"':
                buf.append(line[i])
                i += 1
            if i >= n:
                raise ValueError("unterminated quote in script")
            i += 1
            out.append("".join(buf))
            continue
        j = i
        while j < n and not line[j].isspace():
            j += 1
        out.append(line[i:j])
        i = j
    return out


def _parse_op(toks: list[str]) -> tuple:
    if not toks:
        raise ValueError("empty script command")
    kind = toks[0]
    if kind == "step":
        if len(toks) != 2:
            raise ValueError(f"step needs a name, got {toks!r}")
        return ("step", toks[1])
    if kind == "cmd":
        if len(toks) < 3:
            raise ValueError(f"cmd needs ep and op, got {toks!r}")
        return ("cmd", toks[1], toks[2], tuple(toks[3:]))
    if kind == "run":
        if len(toks) != 2:
            raise ValueError(f"run needs ns, got {toks!r}")
        return ("run", int(toks[1]))
    if kind == "wait":
        if len(toks) != 3:
            raise ValueError(f"wait needs target and timeout, got {toks!r}")
        return ("wait", toks[1], int(toks[2]))
    if kind == "arm":
        if len(toks) != 2:
            raise ValueError(f"arm needs a monitor, got {toks!r}")
        return ("arm", toks[1])
    if kind == "disarm":
        if len(toks) != 2:
            raise ValueError(f"disarm needs a monitor, got {toks!r}")
        return ("disarm", toks[1])
    if kind == "expect_seq":
        if len(toks) < 2 or len(toks) > 3:
            raise ValueError(f"expect_seq needs a list, got {toks!r}")
        items = tuple(part.strip() for part in toks[1].split(","))
        within = int(toks[2]) if len(toks) == 3 else None
        return ("expect_seq", items, within)
    if kind == "blob":
        if len(toks) < 4:
            raise ValueError(f"blob needs an op, id, and path, got {toks!r}")
        return ("blob", toks[1], toks[2], toks[3])
    if kind == "checkpoint":
        if len(toks) < 2:
            raise ValueError(f"checkpoint needs a tag, got {toks!r}")
        return ("checkpoint", toks[1], tuple(toks[2:]))
    if kind == "capture":
        return ("capture", toks[1] if len(toks) > 1 else None)
    if kind == "py_hook":
        if len(toks) < 2:
            raise ValueError(f"py_hook needs a name, got {toks!r}")
        return ("py_hook", toks[1], tuple(toks[2:]))
    if kind == "if":
        if len(toks) < 3:
            raise ValueError(f"if needs pass|fail and a command, got {toks!r}")
        cond = toks[1]
        if cond not in ("pass", "fail"):
            raise ValueError(f"if condition must be pass or fail, got {cond!r}")
        return ("if", cond, _parse_op(toks[2:]))
    if kind == "quit":
        return ("quit",)
    # Preserve unrecognised ops verbatim so shrink still works on newer rig
    # commands, and so a later _render_op can emit the same line.
    return ("raw", tuple(toks))


def parse_script(text: str) -> list[tuple[str, list[tuple]]]:
    """Parse a rig script into ``(flow_name, ops)`` pairs.

    Blank lines and comment-only lines are dropped. Ops use the same tuples
    as ``Flow.ops`` / ``tbf_flow.script._render_op``. L1+ commands
    (``blob``, ``checkpoint``, ``capture``, ``py_hook``, ``if``, ``quit``)
    are first-class. Any other verb is kept as a ``raw`` tuple so shrink
    can still drop or keep the line.
    """
    flows: list[tuple[str, list[tuple]]] = []
    current: list[tuple] | None = None
    name = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        toks = _tokens(line)
        if not toks:
            continue
        if toks[0] == "flow":
            if current is not None:
                raise ValueError("nested flow")
            if len(toks) != 2:
                raise ValueError(f"flow needs a name, got {toks!r}")
            name = toks[1]
            current = []
            continue
        if toks[0] == "endflow":
            if current is None:
                raise ValueError("endflow outside a flow")
            flows.append((name, current))
            current = None
            continue
        if current is None:
            raise ValueError(f"command outside a flow: {line}")
        current.append(_parse_op(toks))
    if current is not None:
        raise ValueError("flow was not closed with endflow")
    return flows


def _spans(length: int, n: int) -> list[tuple[int, int]]:
    """Index ranges that partition ``length`` into ``n`` contiguous chunks."""
    n = max(1, min(n, length))
    base, extra = divmod(length, n)
    spans: list[tuple[int, int]] = []
    start = 0
    for i in range(n):
        take = base + (1 if i < extra else 0)
        if take <= 0:
            continue
        spans.append((start, start + take))
        start += take
    return spans


def ddmin(items: list, interesting) -> list:
    """Classic ddmin. ``interesting`` is true when the candidate still fails.

    The original list is checked once up front. An empty list, or one that is
    not interesting, raises ``ValueError`` before any subset is tried. The
    result is 1-minimal: dropping any single remaining item is not interesting.
    """
    if not items:
        raise ValueError("ddmin input is empty")
    current = list(items)
    if not interesting(current):
        raise ValueError("ddmin input is not interesting")
    n = 2
    while len(current) >= 2:
        n = min(n, len(current))
        spans = _spans(len(current), n)
        reduced = False
        for start, end in spans:
            subset = current[start:end]
            if interesting(subset):
                current = subset
                n = 2
                reduced = True
                break
        if reduced:
            continue
        for start, end in spans:
            complement = current[:start] + current[end:]
            if complement and interesting(complement):
                current = complement
                n = max(n - 1, 2)
                reduced = True
                break
        if reduced:
            continue
        if n >= len(current):
            break
        n = min(n * 2, len(current))
    return current


@dataclass
class ShrinkResult:
    original_ops: list
    shrunk_ops: list
    original_script: str
    shrunk_script: str
    flow_name: str
    trials: int
    fail_line: str | None
    status: str
    reproducer: str


def _claim_dir(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _move_aside(path)
    path.mkdir(parents=True, exist_ok=False)
    return path


def _run_text(
    text: str,
    flows: list[Flow],
    tb: str,
    sim: str,
    try_dir: Path,
    generics: dict[str, str],
    src: list[str] | None,
    runner: RunnerFn,
) -> tuple[list, str]:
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
        "--workdir",
        str(try_dir),
        "-g",
        f"g_SCRIPT={script_path}",
    ]
    for key, val in generics.items():
        cmd.extend(["-g", f"{key}={val}"])
    for item in src or []:
        cmd.extend(["--src", str(item)])
    _rc, out = runner(cmd)
    return parse_run(out, flows), " ".join(shlex.quote(part) for part in cmd)


def shrink_script(
    script_text: str,
    runner: RunnerFn | None = None,
    *,
    tb: str,
    sim: str,
    workdir: str | Path,
    generics: dict[str, str] | None = None,
    src: list[str] | None = None,
) -> ShrinkResult:
    """Reduce ``script_text`` to a 1-minimal failing flow.

    The full script must FAIL. With more than one flow, only the first flow
    whose result is FAIL is reduced. Each candidate is a one-flow script under
    ``workdir/shrink_try_<n>/``.
    """
    parsed = parse_script(script_text)
    if not parsed:
        raise ValueError("script has no flow")
    invoke = runner or _default_runner
    gens = {str(k): str(v) for k, v in (generics or {}).items()}
    flows = [Flow(name=name, ops=list(ops), steps=[]) for name, ops in parsed]
    root = Path(workdir)
    root.mkdir(parents=True, exist_ok=True)
    trials = 0

    def run_text(text: str, selected: list[Flow]) -> tuple[list, str]:
        nonlocal trials
        trials += 1
        return _run_text(text, selected, tb, sim, root / f"shrink_try_{trials}", gens, src, invoke)

    initial, _repro = run_text(script_text, flows)
    failed = [rec for rec in initial if rec.status == "FAIL"]
    if not failed:
        raise ValueError("original script did not FAIL")
    target_name = failed[0].name
    target_ops = next(ops for name, ops in parsed if name == target_name)
    one = Flow(name=target_name, ops=[], steps=[])
    seen: dict[tuple[int, ...], tuple[bool, str | None, str]] = {}

    def interesting(candidate: list) -> bool:
        key = tuple(id(op) for op in candidate)
        cached = seen.get(key)
        if cached is not None:
            return cached[0]
        one.ops = list(candidate)
        text = compile_flows([one])
        results, repro = run_text(text, [one])
        rec = results[0]
        failed = rec.status == "FAIL"
        seen[key] = (failed, rec.fail_line if failed else None, repro if failed else "")
        return failed

    shrunk = ddmin(list(target_ops), interesting)
    key = tuple(id(op) for op in shrunk)
    _failed, fail_line, repro = seen[key]
    one.ops = list(shrunk)
    shrunk_script = compile_flows([one])
    return ShrinkResult(
        original_ops=list(target_ops),
        shrunk_ops=list(shrunk),
        original_script=script_text,
        shrunk_script=shrunk_script,
        flow_name=target_name,
        trials=trials,
        fail_line=fail_line,
        status="FAIL",
        reproducer=repro,
    )


def _repro_line(tb: str, sim: str, script: Path, generics: dict[str, str], src: list[str]) -> str:
    parts = ["run", tb, "--sim", sim]
    parts.extend(["-g", f"g_SCRIPT={script}"])
    for key, val in generics.items():
        parts.extend(["-g", f"{key}={val}"])
    for item in src:
        parts.extend(["--src", item])
    from ._common import format_repro

    return format_repro(parts, pythonpath=tbf_relpath("py"))


def cmd_shrink(args) -> int:
    """CLI entry for ``tbf shrink``. Returns 0, or 2 when the script does not FAIL."""
    script_path = Path(args.script)
    text = script_path.read_text(encoding="utf-8")
    workdir = Path(args.workdir) if getattr(args, "workdir", None) else (
        repo_root() / "build" / "tbf-shrink" / args.sim / args.tb
    )
    outdir = Path(args.outdir) if getattr(args, "outdir", None) else workdir / "shrunk"
    try:
        generics = parse_generics(list(getattr(args, "generic", None) or []))
    except SystemExit as exc:
        print(f"tbf: shrink: {exc}", file=sys.stderr)
        return 2
    src = list(getattr(args, "src", None) or [])
    try:
        result = shrink_script(
            text,
            None,
            tb=args.tb,
            sim=args.sim,
            workdir=workdir,
            generics=generics,
            src=src,
        )
    except ValueError as exc:
        print(f"tbf: shrink: {exc}", file=sys.stderr)
        return 2
    outdir.mkdir(parents=True, exist_ok=True)
    dest = outdir / "shrunk.script"
    _move_aside(dest)
    dest.write_text(result.shrunk_script, encoding="utf-8")
    n = len(result.original_ops)
    m = len(result.shrunk_ops)
    line = f"tbf: shrink {n} -> {m} steps FAIL {args.tb} sim={args.sim} trials={result.trials}"
    repro = "repro: " + _repro_line(args.tb, args.sim, dest.resolve(), generics, src)
    data = {
        "status": "FAIL",
        "tb": args.tb,
        "sim": args.sim,
        "from_steps": n,
        "to_steps": m,
        "trials": result.trials,
        "script": str(dest),
        "repro": repro[len("repro: "):],
    }
    emit_format(getattr(args, "format", "human"), [line, repro], data)
    return 0
