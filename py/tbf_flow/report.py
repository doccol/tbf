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


def _summary_rows(summary) -> list[dict]:
    """Normalize a recorded sim or peer summary into named check rows.

    Accepts a list of checks, an object with ``checks`` / ``flows`` /
    ``results``, a single ``{name, status}`` object, or a lockstep
    ``report.as_dict()`` (optionally carrying one of those lists).
    """
    if isinstance(summary, list):
        return [_check_row(item) for item in summary]
    if not isinstance(summary, dict):
        raise ValueError("summary must be a list or an object")
    for key in ("checks", "flows", "results"):
        rows = summary.get(key)
        if isinstance(rows, list):
            return [_check_row(item) for item in rows]
    if "name" in summary and "status" in summary:
        return [_check_row(summary)]
    if "match" in summary and any(
        key in summary for key in ("beats_ref", "beats_board", "localization", "total_ref")
    ):
        row: dict = {
            "name": "lockstep",
            "status": "PASS" if summary.get("match") else "FAIL",
        }
        if summary.get("beat_t_ns") is not None:
            row["t_ns"] = int(summary["beat_t_ns"])
        loc = summary.get("localization")
        if isinstance(loc, dict) and loc.get("reason"):
            row["detail"] = str(loc["reason"])
        return [row]
    raise ValueError("summary has no checks, flows, or results")


def _check_row(item) -> dict:
    if not isinstance(item, dict):
        raise ValueError("check row must be an object")
    name = item.get("name")
    if not name:
        raise ValueError("check row missing name")
    row: dict = {"name": str(name), "status": str(item.get("status") or "").upper()}
    if item.get("fail_ns") is not None:
        row["fail_ns"] = int(item["fail_ns"])
    if item.get("t_ns") is not None:
        row["t_ns"] = int(item["t_ns"])
    for key in ("detail", "fail_line"):
        if item.get(key):
            row["detail"] = str(item[key])
            break
    return row


def _row_time(row: dict | None) -> int | None:
    if not row:
        return None
    if row.get("fail_ns") is not None:
        return int(row["fail_ns"])
    if row.get("t_ns") is not None:
        return int(row["t_ns"])
    return None


def _row_reason(row: dict | None) -> str:
    if not row:
        return ""
    return str(row.get("detail") or "")


def _classify(sim: dict | None, peer: dict | None) -> str:
    if sim is None or peer is None:
        return "mismatch"
    if sim.get("status") != peer.get("status"):
        return "mismatch"
    status = sim.get("status")
    same_reason = _row_reason(sim) == _row_reason(peer)
    if status == "FAIL" and not same_reason:
        return "mismatch"
    if _row_time(sim) != _row_time(peer):
        if status == "PASS" or (status == "FAIL" and same_reason):
            return "timing"
        return "mismatch"
    return "match"


def _index_rows(rows: list[dict]) -> dict[str, dict]:
    indexed: dict[str, dict] = {}
    for row in rows:
        indexed.setdefault(row["name"], row)
    return indexed


def peer_card(sim, peer) -> dict:
    """Align a recorded simulation summary with a recorded peer summary.

    Rows are keyed by ``name``. A name present on only one side is
    ``mismatch``. ``timing`` is both PASS, or both FAIL with the same
    detail, when ``fail_ns`` / ``t_ns`` differ. The card is the JSON
    document printed by ``--format json``.
    """
    sim_rows = _index_rows(_summary_rows(sim))
    peer_rows = _index_rows(_summary_rows(peer))
    names = list(sim_rows)
    names.extend(name for name in peer_rows if name not in sim_rows)
    rows = []
    for name in names:
        left = sim_rows.get(name)
        right = peer_rows.get(name)
        rows.append({
            "name": name,
            "result": _classify(left, right),
            "sim": left,
            "peer": right,
        })
    counts = {kind: sum(1 for row in rows if row["result"] == kind) for kind in ("match", "timing", "mismatch")}
    return {
        "rows": rows,
        "match": counts["match"],
        "timing": counts["timing"],
        "mismatch": counts["mismatch"],
    }


def _side_status(row: dict | None) -> str:
    if row is None:
        return "missing"
    return str(row.get("status") or "?")


def peer_llm(card: dict) -> str:
    """Mismatch lines plus a one-line match summary. No mismatch lines when clean."""
    lines: list[str] = []
    for row in card.get("rows") or []:
        if row.get("result") == "mismatch":
            lines.append(
                f"mismatch {row.get('name')} sim={_side_status(row.get('sim'))} "
                f"peer={_side_status(row.get('peer'))}"
            )
        elif row.get("result") == "timing":
            lines.append(
                f"timing {row.get('name')} sim_t_ns={_row_time(row.get('sim'))} "
                f"peer_t_ns={_row_time(row.get('peer'))}"
            )
    n_match = int(card.get("match") or 0)
    n_timing = int(card.get("timing") or 0)
    n_mismatch = int(card.get("mismatch") or 0)
    if n_mismatch == 0:
        lines.append(f"PASS match={n_match} timing={n_timing}")
    elif n_match:
        lines.append(f"match {n_match}")
    return "\n".join(lines) + ("\n" if lines else "")


def peer_human(card: dict) -> str:
    lines: list[str] = []
    for row in card.get("rows") or []:
        lines.append(
            f"{row.get('result')}  {row.get('name')}  "
            f"sim={_side_status(row.get('sim'))} peer={_side_status(row.get('peer'))}"
        )
    lines.append(
        f"match={int(card.get('match') or 0)} "
        f"timing={int(card.get('timing') or 0)} "
        f"mismatch={int(card.get('mismatch') or 0)}"
    )
    return "\n".join(lines) + ("\n" if lines else "")
