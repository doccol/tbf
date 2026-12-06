"""Verdict, LLM digest, and short-reason formatters extracted from `tbf.cli`."""

from __future__ import annotations

from pathlib import Path

from ..cone import cone_section, xguard_section


def _clip(value: object, limit: int = 160) -> str:
    text = "" if value is None else str(value)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit]


def _int_field(totals: object, key: str) -> int:
    if not isinstance(totals, dict):
        return 0
    try:
        return int(totals.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _failure_line(item: dict) -> str:
    test = _clip(item.get("test") or "")
    task = _clip(item.get("task") or "")
    head = f"{test}/{task}" if task else test
    t_ns = item.get("t_ns")
    line = f"- {head} @{t_ns}ns"
    what = _clip(item.get("what") or "")
    if what:
        line += f" {what}"
    tail: list[str] = []
    expected = _clip(item.get("expected") or "")
    actual = _clip(item.get("actual") or "")
    if expected:
        tail.append(f"expected {expected}")
    if actual:
        tail.append(f"got {actual}")
    if tail:
        line += ": " + ", ".join(tail)
    msg = _clip(item.get("msg") or "")
    if msg:
        line += f" {msg}"
    return _clip(line, 400)


def _diag_lines(data: dict) -> list[str]:
    """Cone chain (first 3 events), one x_guard line, counterfactual, and probe triage."""
    from ..whatif import counterfactual_section

    lines = [*cone_section(data, 3), *xguard_section(data), *counterfactual_section(data)]
    probe_info = data.get("probe")
    if isinstance(probe_info, dict):
        from ..probe_bridge import format_probe_lines

        for item in format_probe_lines(probe_info, max_lines=2):
            lines.append(f"probe: {item}")
    return lines


def _protocol_evt_lines(data: dict) -> list[str]:
    """Up to five ``evt:`` lines from ``evt`` or ``events`` (``t_ns``, ``src``, ``kind``)."""
    raw = data.get("evt")
    if not isinstance(raw, list):
        raw = data.get("events")
    if not isinstance(raw, list):
        return []
    lines: list[str] = []
    for item in raw:
        if len(lines) >= 5:
            break
        if not isinstance(item, dict):
            continue
        src = _clip(item.get("src") or "")
        kind = _clip(item.get("kind") or "")
        bits = [f"evt: {item.get('t_ns')}ns"]
        if src:
            bits.append(src)
        if kind:
            bits.append(kind)
        lines.append(" ".join(bits))
    return lines


def format_llm(data: dict, tb: str) -> str:
    """One PASS line, or a FAIL block of 8 to 15 lines.

    A cone, a tripped x_guard, or a counterfactual block adds a short section
    and skips the padding lines. With any of those present the block may use
    18 lines. A PASS with none of them stays one line. An empty counterfactual
    section adds no lines. A failing summary may add ``wave:`` and up to five
    ``evt:`` lines; ``repro:`` and ``summary:`` stay inside the cap.
    """
    totals = data.get("totals")
    sim = data.get("sim") or ""
    wall = data.get("wall_ms")
    try:
        wall_ms = int(wall if wall is not None else 0)
    except (TypeError, ValueError):
        wall_ms = 0
    failures = data.get("failures") if isinstance(data.get("failures"), list) else []
    failed = (
        totals is None
        or bool(data.get("error"))
        or _int_field(totals, "failures") > 0
        or bool(failures)
    )
    diag = _diag_lines(data)
    if not failed:
        head = (
            f"PASS {tb} sim={sim} tests={_int_field(totals, 'tests')} "
            f"checks={_int_field(totals, 'checks')} wall_ms={wall_ms}"
        )
        if not diag:
            return head + "\n"
        return "\n".join([head, *diag]) + "\n"
    header = (
        f"FAIL {tb} sim={sim} failures={_int_field(totals, 'failures') or len(failures)} "
        f"checks={_int_field(totals, 'checks')}"
    )
    shown = [_failure_line(item) for item in failures[:3] if isinstance(item, dict)]
    if not shown:
        cd = data.get("compile_diagnostics")
        if isinstance(cd, dict) and isinstance(cd.get("diagnostics"), list):
            cd_diags = [d for d in cd["diagnostics"] if isinstance(d, dict) and not d.get("is_cascade")] or [
                d for d in cd["diagnostics"] if isinstance(d, dict)
            ]
            for d in cd_diags[:3]:
                fpath = d.get("file")
                lineno = d.get("line")
                col = d.get("col")
                disp_f = ""
                if fpath:
                    p_f = Path(str(fpath))
                    try:
                        disp_f = p_f.resolve().relative_to(Path.cwd().resolve()).as_posix()
                    except (OSError, ValueError):
                        disp_f = p_f.name if not p_f.parent.name else f"{p_f.parent.name}/{p_f.name}"
                loc = f"{disp_f}:{lineno}:{col}" if (disp_f and lineno and col) else (f"{disp_f}:{lineno}" if (disp_f and lineno) else (d.get("stage") or "compile"))
                code = d.get("code")
                msg = str(d.get("message") or "")
                code_pfx = f"[{code}] " if (code and f"[{code}]" not in msg and f"({code})" not in msg) else ""
                entry = f"- {loc}: {code_pfx}{msg}"
                hints = d.get("hints") or []
                if hints:
                    entry += f" [hint: {hints[0]}]"
                shown.append(_clip(entry, 240))
            if cd_diags:
                snip = cd_diags[0].get("snippet") or []
                if isinstance(snip, list) and snip:
                    target_no = str(cd_diags[0].get("line") or "")
                    picked = next(
                        (
                            str(s)
                            for s in snip
                            if target_no and str(s).lstrip().startswith(f"{target_no} |")
                        ),
                        str(snip[0]),
                    )
                    shown.append(f"  src: {_clip(picked, 120)}")
    fail_rows = shown or ["- (none)"]
    events = data.get("recent_events") if isinstance(data.get("recent_events"), list) else []
    recent: list[str] = []
    for item in events[-5:]:
        if not isinstance(item, dict):
            continue
        recent.append(
            f"  {item.get('t_ns')}ns {_clip(item.get('test') or '')} {_clip(item.get('msg') or '')}"
        )
    recent_body = recent or ["  (none)"]
    evt_rows = _protocol_evt_lines(data)
    artifacts = data.get("artifacts") if isinstance(data.get("artifacts"), dict) else {}
    wave = artifacts.get("wave_file")
    wave_line = f"wave: {wave}" if wave else None
    compile_log = artifacts.get("compile_log")
    compile_line = f"compile_log: {compile_log}" if compile_log else None
    summary = artifacts.get("workdir")
    summary_path = str(Path(summary) / "tbf_summary.json") if summary else "tbf_summary.json"
    repro_line = f"repro: {_clip(data.get('repro_cmd') or '')}"
    summary_line = f"summary: {summary_path}"
    cap = 18 if diag else 15

    def pack(n_fail: int, n_recent: int, n_evt: int, with_compile: bool, pad: list[str]) -> list[str]:
        body = [header]
        body.extend(fail_rows[: max(n_fail, 0)])
        body.append("recent:")
        body.extend(recent_body[: max(n_recent, 0)])
        body.extend(evt_rows[: max(n_evt, 0)])
        body.extend(diag)
        body.append(repro_line)
        if wave_line:
            body.append(wave_line)
        if with_compile and compile_line:
            body.append(compile_line)
        body.append(summary_line)
        body.extend(pad)
        return body

    n_fail = len(fail_rows)
    n_recent = len(recent_body)
    n_evt = len(evt_rows)
    with_compile = True
    pad: list[str] = []
    lines = pack(n_fail, n_recent, n_evt, with_compile, pad)
    if not diag:
        padding: list[str] = []
        if "seed" in data:
            padding.append(f"seed: {data.get('seed')}")
        if "first_fail_ns" in data:
            padding.append(f"first_fail_ns: {data.get('first_fail_ns')}")
        if data.get("error"):
            padding.append(f"error: {_clip(data.get('error'))}")
        padding.append("runner: tbf-cli")
        for extra in padding:
            if len(lines) >= 8:
                break
            pad.append(extra)
            lines = pack(n_fail, n_recent, n_evt, with_compile, pad)
            if len(lines) > cap:
                pad.pop()
                lines = pack(n_fail, n_recent, n_evt, with_compile, pad)
                break
    while len(lines) > cap:
        if pad:
            pad.pop()
        elif with_compile and compile_line:
            with_compile = False
        elif recent and n_recent > 0:
            n_recent -= 1
        elif n_fail > 1:
            n_fail -= 1
        elif n_evt > 1:
            n_evt -= 1
        elif n_evt > 0:
            n_evt -= 1
        elif n_recent > 0:
            n_recent -= 1
        else:
            break
        lines = pack(n_fail, n_recent, n_evt, with_compile, pad)
    return "\n".join(lines) + "\n"


def _verdict(tb: str, sim: str, wall_ms: int, cache: str, status: str) -> None:
    print(f"tbf: {status} {tb} sim={sim} wall_ms={wall_ms} cache={cache}")


def _short_reason(rc: int, output: str) -> str:
    """One-line reason from simulator output.

    Uses the unified NVC/GHDL/Questa/Forkline compile parser when compiler
    diagnostics exist (ignoring lone caret lines and collapsing cascades).
    """
    from ..compile_diag import parse_compile_output

    report = parse_compile_output(output, enrich=False)
    if report.diagnostics:
        return _clip(report.summary_line())

    lines: list[str] = []
    errors: list[str] = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line or line in {"^", "~~", "~"}:
            continue
        lines.append(line)
        lower = line.lower()
        if ":error:" in lower or lower.startswith("error:"):
            errors.append(line)
    if errors:
        return _clip(errors[0])
    if lines:
        return _clip(lines[-1])
    return f"simulator exit {rc}, no tbf_summary.json"
