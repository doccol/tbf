"""Non-intrusive Tier-0 runner support for plain/legacy VHDL testbenches.

Allows ``tbf run`` (plus ``--memo``, ``--affected-since``, ``verify bisect``,
``verify fault --campaign``, ``verify metamorphic``, and ``--netlist``) to run
unmodified VHDL-93/2002/2008 testbenches that use plain ``assert ... report ...
severity error|failure`` and finish via ``std.env.finish``, ``std.env.stop``,
clock quiescence (``wait;``), ``--stop-time``, or the classic VHDL-93
``assert false report "End of simulation" severity failure`` idiom.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import memo as _memo

__all__ = [
    "is_legacy_bench",
    "parse_legacy_transcript",
    "write_legacy_summary",
]

_TBF_CORE_TOKENS = frozenset(
    {
        "tbf_pkg",
        "tbf_ctrl_pkg",
        "tbf_rig_pkg",
        "tbf_vunit_pkg",
        "tbf_osvvm_pkg",
    }
)

# End-of-simulation banners commonly raised at ``severity failure`` in VHDL-93
# benches that predate ``std.env.finish``. The report must be the banner
# itself (optional trailing "." or "!"). A longer failure that merely
# contains one of these phrases is a real assertion failure.
_BENIGN_FINISH_RE = re.compile(
    r"^(?:"
    r"end\s+of\s+sim(?:ulation)?"
    r"|sim(?:ulation)?\s+(?:finished|complete|completed|done|ended)"
    r"|test(?:bench)?\s+(?:completed|finished|done|passed)"
    r"|all\s+tests?\s+passed"
    r")[.!]?\s*$",
    re.IGNORECASE,
)

# GHDL: path/file.vhd:42:5:@120ns:(assertion error): message
# On Windows the path starts with a drive letter (C:\\x\\tb.vhd:42:5:@...),
# so the location allows one optional "X:" prefix before the file name.
_GHDL_DIAG_RE = re.compile(
    r"^(?P<loc>(?:[A-Za-z]:)?[^:\n]+:\d+:\d+):@(?P<val>\d+)(?P<unit>fs|ps|ns|us|ms|sec|hr|min):"
    r"\((?P<kind>assertion|report)\s+(?P<sev>note|warning|error|failure)\):\s*(?P<msg>.*)$",
    re.IGNORECASE,
)

# NVC / fork NVC: ** Error: 120ns+0: message  (or ** Failure: ...)
_NVC_DIAG_RE = re.compile(
    r"^\*\*\s*(?P<sev>Note|Warning|Error|Failure):\s*"
    r"(?:(?P<val>\d+)\s*(?P<unit>fs|ps|ns|us|ms|sec)?(?:\+\d+)?:\s*)?(?P<msg>.*)$",
    re.IGNORECASE,
)

# Questa / NVC continuation lines: Time: 120 ns ... File: tb_q.vhd Line: 88
# or: 120 ns+1, Process :tb:p, File /tmp/tb.vhd, Line 44
_CONT_TIME_RE = re.compile(
    r"(?:\bTime:\s*|^)(\d+)\s*(fs|ps|ns|us|ms|sec)(?:\+\d+)?\b",
    re.IGNORECASE,
)
_CONT_LOC_RE = re.compile(
    r"\bFile:?\s*([^\s,]+)[,\s]+Line:?\s*(\d+)\b",
    re.IGNORECASE,
)
_NVC_AT_LOC_RE = re.compile(
    r"\bat\s+(\S+?):(\d+)\s*$",
    re.IGNORECASE,
)

# Generic GHDL / NVC runtime errors (bounds check, null access, etc.)
_RUNTIME_ERR_RE = re.compile(
    r"(?:\bghdl:error:|\bfatal:|\bERROR:|\bINTERNAL_ERROR\b|\bfatal\s+vhdl\s+abort\b)",
    re.IGNORECASE,
)
_GHDL_ASSERT_TRAILER_RE = re.compile(
    r"^(?:ghdl|\./\S+|[\w.-]+):error:\s*(?:assertion|report|simulation)\s+failed\b",
    re.IGNORECASE,
)

_UNIT_TO_NS = {
    "fs": 1e-6,
    "ps": 1e-3,
    "ns": 1.0,
    "us": 1e3,
    "ms": 1e6,
    "sec": 1e9,
    "min": 60e9,
    "hr": 3600e9,
}


def _to_ns(val_str: str | None, unit_str: str | None) -> int:
    if not val_str:
        return 0
    try:
        val = int(val_str)
    except ValueError:
        return 0
    scale = _UNIT_TO_NS.get((unit_str or "ns").lower(), 1.0)
    ns = int(val * scale)
    return max(0, min(ns, 2_147_483_647))


def is_legacy_bench(sources: list[str], *, explicit: bool = False) -> bool:
    """True when ``sources`` exist on disk and none reference ``tbf`` lifecycle packages."""
    if explicit:
        return True
    if not sources:
        return False
    paths = [Path(s) for s in sources]
    if not all(p.is_file() for p in paths):
        return False
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        info = _memo.scan_vhdl(text)
        if (info["tokens"] & _TBF_CORE_TOKENS) or "tbf_summary.json" in text:
            return False
    return True


def _strip_questa_prefix(line: str) -> str:
    if line.startswith("# "):
        return line[2:]
    if line.startswith("#"):
        return line[1:]
    return line


def parse_legacy_transcript(
    output: str,
    rc: int,
    tb: str = "legacy",
    *,
    seed: int = 1,
    strict_finish: bool = False,
    stop_time: str | None = None,
) -> tuple[int, dict]:
    """Parse simulator stdout/stderr from a plain VHDL testbench into schema-v2 JSON.

    Returns ``(normalized_rc, summary_dict)``.
    """
    failures: list[dict] = []
    events: list[dict] = []
    warnings = 0
    last_ns = 0
    benign_stop_seen = False
    saw_diag = False

    raw_lines = [_strip_questa_prefix(ln.rstrip("\r")) for ln in (output or "").splitlines()]

    for i, raw in enumerate(raw_lines):
        line = raw.strip()
        if not line:
            continue

        m_ghdl = _GHDL_DIAG_RE.match(line)
        if m_ghdl:
            saw_diag = True
            sev = m_ghdl.group("sev").lower()
            t_ns = _to_ns(m_ghdl.group("val"), m_ghdl.group("unit"))
            last_ns = max(last_ns, t_ns)
            msg = m_ghdl.group("msg").strip()
            # rsplit keeps a Windows drive colon inside the path part.
            path_part, line_no, _col = m_ghdl.group("loc").rsplit(":", 2)
            loc = Path(path_part.replace("\\", "/")).name
            what = f"{loc}:{line_no}"
            if sev == "warning":
                warnings += 1
                events.append({"t_ns": t_ns, "test": "legacy_run", "task": "", "msg": f"WARN {msg}"[:120]})
            elif sev == "note":
                events.append({"t_ns": t_ns, "test": "legacy_run", "task": "", "msg": f"NOTE {msg}"[:120]})
            elif sev in ("error", "failure"):
                if (
                    sev == "failure"
                    and not strict_finish
                    and msg
                    and _BENIGN_FINISH_RE.search(msg)
                ):
                    benign_stop_seen = True
                    events.append({"t_ns": t_ns, "test": "legacy_run", "task": "", "msg": f"STOP {msg}"[:120]})
                else:
                    failures.append(
                        {
                            "test": "legacy_run",
                            "task": "",
                            "t_ns": t_ns,
                            "what": what,
                            "expected": "",
                            "actual": msg or f"{m_ghdl.group('kind')} {sev}",
                            "msg": line[:160],
                        }
                    )
                    events.append({"t_ns": t_ns, "test": "legacy_run", "task": "", "msg": f"FAIL {what}: {msg}"[:120]})
            continue

        m_nvc = _NVC_DIAG_RE.match(line)
        if m_nvc:
            saw_diag = True
            sev = m_nvc.group("sev").lower()
            t_ns = _to_ns(m_nvc.group("val"), m_nvc.group("unit"))
            what = "assert"
            for look in (i + 1, i + 2):
                if look >= len(raw_lines):
                    break
                nxt = raw_lines[look].strip()
                if not nxt:
                    continue
                if t_ns == 0:
                    mt = _CONT_TIME_RE.search(nxt)
                    if mt:
                        t_ns = _to_ns(mt.group(1), mt.group(2))
                ml = _CONT_LOC_RE.search(nxt)
                if ml:
                    what = f"{Path(ml.group(1)).name}:{ml.group(2)}"
                    break
                at = _NVC_AT_LOC_RE.search(nxt)
                if at:
                    what = f"{Path(at.group(1).replace(chr(92), '/')).name}:{at.group(2)}"
                    break
            last_ns = max(last_ns, t_ns)
            msg = m_nvc.group("msg").strip()
            if sev == "warning":
                warnings += 1
                events.append({"t_ns": t_ns, "test": "legacy_run", "task": "", "msg": f"WARN {msg}"[:120]})
            elif sev == "note":
                events.append({"t_ns": t_ns, "test": "legacy_run", "task": "", "msg": f"NOTE {msg}"[:120]})
            elif sev in ("error", "failure"):
                if (
                    sev == "failure"
                    and not strict_finish
                    and msg
                    and _BENIGN_FINISH_RE.search(msg)
                ):
                    benign_stop_seen = True
                    events.append({"t_ns": t_ns, "test": "legacy_run", "task": "", "msg": f"STOP {msg}"[:120]})
                else:
                    failures.append(
                        {
                            "test": "legacy_run",
                            "task": "",
                            "t_ns": t_ns,
                            "what": what,
                            "expected": "",
                            "actual": msg or f"vhdl {sev}",
                            "msg": line[:160],
                        }
                    )
                    events.append({"t_ns": t_ns, "test": "legacy_run", "task": "", "msg": f"FAIL {msg}"[:120]})
            continue

        if _GHDL_ASSERT_TRAILER_RE.match(line) and (benign_stop_seen or failures):
            continue

        if _RUNTIME_ERR_RE.search(line):
            failures.append(
                {
                    "test": "legacy_run",
                    "task": "",
                    "t_ns": last_ns,
                    "what": "runtime",
                    "expected": "",
                    "actual": line[:160],
                    "msg": line[:160],
                }
            )

    # If the simulator exited non-zero without a benign VHDL-93 stop banner and
    # no structured diagnostic matched, record the non-zero exit as a failure.
    if rc == 2:
        norm_rc = 2
    elif failures:
        norm_rc = 1
    elif rc != 0 and not benign_stop_seen:
        tail = next((ln.strip() for ln in reversed(raw_lines) if ln.strip()), f"simulator exit {rc}")
        failures.append(
            {
                "test": "legacy_run",
                "task": "",
                "t_ns": last_ns,
                "what": "exit_code",
                "expected": "0",
                "actual": str(rc),
                "msg": tail[:160],
            }
        )
        norm_rc = 1
    else:
        norm_rc = 0

    fail_n = len(failures)
    status = "FAIL" if fail_n > 0 else "PASS"
    first_fail_ns = failures[0]["t_ns"] if failures else -1
    summary = {
        "suite": tb,
        "seed": seed,
        "schema_version": 2,
        "legacy": True,
        "tests": [
            {
                "name": "legacy_run",
                "test_seed": seed,
                "status": status,
                "checks": 1 if fail_n == 0 else fail_n,
                "failures": fail_n,
                "t_start_ns": 0,
                "t_end_ns": last_ns,
            }
        ],
        "failures": failures,
        "totals": {
            "tests": 1,
            "checks": 1 if fail_n == 0 else fail_n,
            "failures": fail_n,
            "passed_tests": 0 if fail_n > 0 else 1,
        },
        "first_fail_ns": first_fail_ns,
        "recent_events": events[-32:],
        "trace_total": len(events),
        "warnings": warnings,
    }
    if stop_time and fail_n == 0 and not benign_stop_seen and not saw_diag:
        summary["warning"] = (
            f"no_assert: legacy bench ran to stop time {stop_time} without any "
            "assert/report or end-of-simulation banner; PASS only means nothing failed"
        )
    return norm_rc, summary


def write_legacy_summary(
    workdir: Path,
    tb: str,
    output: str,
    rc: int,
    *,
    seed: int = 1,
    strict_finish: bool = False,
    stop_time: str | None = None,
) -> tuple[int, dict]:
    """Synthesize and atomically write ``tbf_summary.json`` for a legacy bench."""
    norm_rc, summary = parse_legacy_transcript(
        output, rc, tb, seed=seed, strict_finish=strict_finish, stop_time=stop_time
    )
    if rc == 2:
        return 2, summary
    dest = workdir / "tbf_summary.json"
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, dest)
    return norm_rc, summary
