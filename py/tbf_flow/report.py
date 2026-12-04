"""Compact LLM text, mermaid sequence, and a single self-contained HTML page."""

from __future__ import annotations

import html

from .runner import FlowResult


def to_llm(results: list[FlowResult]) -> str:
    lines: list[str] = []
    for rec in results:
        bits = [f"flow={rec.name}", f"status={rec.status}"]
        if rec.active_step:
            bits.append(f"step={rec.active_step}")
        if rec.monitor:
            bits.append(f"monitor={rec.monitor}")
        if rec.fail_ns is not None:
            bits.append(f"fail_ns={rec.fail_ns}")
        if rec.profile:
            bits.append(f"profile={rec.profile}")
        if rec.seed is not None:
            bits.append(f"seed={rec.seed}")
        if rec.generics:
            gens = ",".join(f"{k}={v}" for k, v in rec.generics.items())
            bits.append(f"generics={gens}")
        if rec.reproducer:
            bits.append(f"repro={rec.reproducer}")
        if rec.compile_error and rec.compile_error.get("compile_log"):
            bits.append(f"compile_log={rec.compile_error['compile_log']}")
        if rec.fail_line:
            bits.append(f"line={rec.fail_line}")
        lines.append(" ".join(bits))
    return "\n".join(lines) + ("\n" if lines else "")


def to_mermaid(result: FlowResult) -> str:
    sources: list[str] = []
    for ev in result.events:
        if ev.src not in sources:
            sources.append(ev.src)
    if not sources:
        sources.append(result.monitor or "rig")
    lines = ["sequenceDiagram"]
    for src in sources:
        lines.append(f"    participant {src}")
    for ev in result.events:
        label = f"{ev.kind} val={ev.val} @{ev.t_ns}ns"
        lines.append(f"    {ev.src}->>{ev.src}: {label}")
        if result.fail_ns is not None and ev.t_ns == result.fail_ns:
            lines.append("    rect rgb(255, 0, 0)")
            lines.append(f"    Note over {ev.src}: FAIL")
            lines.append("    end")
    if result.fail_ns is not None and not any(ev.t_ns == result.fail_ns for ev in result.events):
        src = sources[0]
        lines.append("    rect rgb(255, 0, 0)")
        lines.append(f"    {src}->>{src}: FAIL @{result.fail_ns}ns")
        lines.append(f"    Note over {src}: FAIL")
        lines.append("    end")
    return "\n".join(lines) + "\n"


def _step_rows(rec: FlowResult) -> str:
    rows = []
    for step in rec.steps:
        rows.append(
            "<tr class=\"{}\"><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                html.escape(rec.status),
                html.escape(rec.name),
                html.escape(step.name),
                step.t_ns,
            )
        )
    return "\n".join(rows)


def _meas_rows(rec: FlowResult) -> str:
    rows = []
    for m in rec.measurements:
        cls = "FAIL" if m.status != "PASS" else ("GLITCH" if m.glitches > 0 else "PASS")
        rows.append(
            "<tr class=\"{}\"><td>{}</td><td>{}</td><td>{}</td><td>{}</td>"
            "<td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                cls,
                html.escape(rec.name),
                html.escape(m.op),
                html.escape(m.target),
                html.escape(m.expected),
                html.escape(m.actual),
                m.glitches,
                html.escape(m.status),
                m.t_ns,
            )
        )
    return "\n".join(rows)


def to_card(results: list[FlowResult], *, color: bool = False) -> str:
    """Render concise human-readable timing, glitch, and compile failure cards for flows."""
    from tbf.human_fmt import format_compile_block

    def _ansi(code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if color else text

    cards: list[str] = []
    shown_compile_sigs: set[str] = set()
    for rec in results:
        if rec.status in ("PASS", "SKIP"):
            tag = _ansi("1;32" if rec.status == "PASS" else "1;36", rec.status)
            meta = f"{len(rec.steps)} steps, {len(rec.measurements)} timing checks"
            line = f"{tag}  {rec.name}  ({meta})"
            gl_warn = sum(m.glitches for m in rec.measurements)
            if gl_warn > 0:
                line += f"  [warnings: {gl_warn} delta-cycle glitches ignored/warned]"
            cards.append(line)
            continue

        if rec.status == "ERROR" or rec.compile_error is not None:
            tag = _ansi("1;31", rec.status or "ERROR")
            sig = str(
                (rec.compile_error or {}).get("compile_log")
                or rec.fail_line
                or "compile_error"
            )
            if sig in shown_compile_sigs:
                cards.append(f"{tag}  {rec.name}  (compile/elaboration failed — see above)")
                continue
            shown_compile_sigs.add(sig)
            stage = str((rec.compile_error or {}).get("stage") or "compile")
            lines = [f"{tag}  {rec.name}  ({stage} failed)"]
            if isinstance(rec.compile_error, dict):
                lines.extend(format_compile_block(rec.compile_error, color=color))
            elif rec.fail_line:
                lines.append(f"  cause: {rec.fail_line}")
            if rec.reproducer:
                lines.append(f"  repro: {rec.reproducer}")
            cards.append("\n".join(lines))
            continue

        tag = _ansi("1;31", rec.status)
        step_info = f" (step={rec.active_step})" if rec.active_step else ""
        t_info = f"  @ {rec.fail_ns} ns" if rec.fail_ns is not None else ""
        mon_info = f"  mon={rec.monitor}" if rec.monitor else ""
        lines = [f"{tag}  {rec.name}{step_info}{t_info}{mon_info}"]

        fail_low = (rec.fail_line or "").lower()
        has_glitch = (
            "glitch" in fail_low
            or "delta-cycle" in fail_low
            or any(m.glitches > 0 and m.status != "PASS" for m in rec.measurements)
        )
        has_timing = any(
            k in fail_low for k in ("hold", "pulse", "early", "late", "transition", "window", "timeout")
        ) or any(m.status != "PASS" for m in rec.measurements)

        badge = ""
        if has_glitch:
            badge = _ansi("1;31", "[GLITCH]") + "  "
        elif has_timing:
            badge = _ansi("1;33", "[TIMING]") + "  "

        if rec.fail_line:
            lines.append(f"  {badge}{rec.fail_line}")
        failed_meas = [m for m in rec.measurements if m.status != "PASS" or m.glitches > 0]
        for m in failed_meas[-4:]:
            lines.append(
                f"  meas : op={m.op} target={m.target} expected={m.expected} "
                f"actual={m.actual} glitches={m.glitches} status={m.status} @ {m.t_ns} ns"
            )
        if rec.reproducer:
            lines.append(f"  repro: {rec.reproducer}")
        cards.append("\n".join(lines))
    return "\n".join(cards) + ("\n" if cards else "")


def to_html(results: list[FlowResult]) -> str:
    verdicts = []
    steps = []
    meas = []
    mermaids = []
    compile_blocks = []
    seen_compile: set[str] = set()
    for rec in results:
        verdicts.append(
            "<tr class=\"{}\"><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                html.escape(rec.status),
                html.escape(rec.name),
                html.escape(rec.status),
                html.escape(rec.active_step or ""),
                html.escape(rec.monitor or ""),
                "" if rec.fail_ns is None else rec.fail_ns,
            )
        )
        steps.append(_step_rows(rec))
        meas.append(_meas_rows(rec))
        mermaids.append(
            f"<h3>{html.escape(rec.name)}</h3>\n<pre class=\"mermaid\">{html.escape(to_mermaid(rec))}</pre>"
        )
        if rec.compile_error is not None:
            from tbf.human_fmt import format_compile_block

            sig = str(rec.compile_error.get("compile_log") or rec.fail_line or "")
            if sig not in seen_compile:
                seen_compile.add(sig)
                txt = "\n".join(format_compile_block(rec.compile_error, color=False))
                if txt:
                    compile_blocks.append(f"<pre>{html.escape(txt)}</pre>")
    compile_html = ""
    if compile_blocks:
        compile_html = "<h1>compile errors</h1>\n" + "\n".join(compile_blocks) + "\n"
    return """<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>tbf flow</title>
<style>
body { font-family: sans-serif; }
table { border-collapse: collapse; margin-bottom: 16px; }
td, th { border: 1px solid #888; padding: 4px 8px; }
.FAIL, .LEAK, .ERROR { background: #fdd; }
.GLITCH { background: #ffe5b4; }
</style>
</head>
<body>
""" + compile_html + """<h1>verdicts</h1>
<table>
<tr><th>flow</th><th>status</th><th>step</th><th>monitor</th><th>fail_ns</th></tr>
""" + "\n".join(verdicts) + """
</table>
<h1>steps</h1>
<table>
<tr><th>flow</th><th>step</th><th>t_ns</th></tr>
""" + "\n".join(steps) + """
</table>
<h1>timing &amp; signal checks</h1>
<table>
<tr><th>flow</th><th>op</th><th>target</th><th>expected</th><th>actual</th><th>glitches</th><th>status</th><th>t_ns</th></tr>
""" + "\n".join(m for m in meas if m) + """
</table>
""" + "\n".join(mermaids) + """
</body>
</html>
"""
