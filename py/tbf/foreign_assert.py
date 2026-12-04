"""Fail a tbf bench when the transcript has a VHDL assert/report at error/failure
that did not come from the tbf check library.

A bare ``assert ... severity error`` (or ``failure``, or ``report ... severity
error``) is not a ``check_*``, so the VHDL summary can still say PASS. The
runner reads the transcript after the run and, unless ``--allow-assert`` /
``TBF_ALLOW_ASSERT`` / ``allow_assert:`` in ``.tbf.yaml`` is set, adds a
``foreign_assert`` failure and returns exit code 1.

Legacy (Tier-0) benches are left to ``legacy.py``, which already treats a
severity-error assert as a failure and recognises the benign
``End of simulation`` banner.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .legacy import (
    _BENIGN_FINISH_RE,
    _CONT_LOC_RE,
    _CONT_TIME_RE,
    _GHDL_DIAG_RE,
    _NVC_DIAG_RE,
    _to_ns,
    _strip_questa_prefix,
)

__all__ = [
    "allow_assert_requested",
    "apply_foreign_asserts",
    "find_foreign_asserts",
]

# tbf's own report/assert lines (check failures, info, summary, file errors).
_TBF_OWNED_RE = re.compile(r"^TBF\b")

# Simulator/tool diagnostics, not a VHDL assert in the bench or DUT.
_NVC_AT_LOC_RE = re.compile(
    r"\bat\s+(\S+?):(\d+)\s*$",
    re.IGNORECASE,
)

_TOOL_MSG_RE = re.compile(
    r"^\((?:vsim|vcom|vopt|vmap|vlib|vlog)-\d+\)"
    r"|^License checkout\b"
    r"|^Failed to (?:open|load)\b",
    re.IGNORECASE,
)

_ENV_TRUE = {"1", "true", "yes", "on"}


def allow_assert_requested(
    *,
    flag: bool = False,
    yaml_value: bool = False,
    env: dict[str, str] | None = None,
) -> bool:
    """True when the user opted out of failing on a foreign VHDL assert."""
    if flag or yaml_value:
        return True
    raw = (env if env is not None else os.environ).get("TBF_ALLOW_ASSERT", "")
    return raw.strip().lower() in _ENV_TRUE


def find_foreign_asserts(output: str) -> list[dict]:
    """Return foreign severity-error/failure events in simulator output."""
    found: list[dict] = []
    raw_lines = [_strip_questa_prefix(ln.rstrip("\r")) for ln in (output or "").splitlines()]

    for i, raw in enumerate(raw_lines):
        line = raw.strip()
        if not line:
            continue

        m_ghdl = _GHDL_DIAG_RE.match(line)
        if m_ghdl:
            sev = m_ghdl.group("sev").lower()
            if sev not in ("error", "failure"):
                continue
            msg = m_ghdl.group("msg").strip()
            if _TBF_OWNED_RE.match(msg) or _TOOL_MSG_RE.match(msg):
                continue
            path_part, line_no, _col = m_ghdl.group("loc").rsplit(":", 2)
            loc = Path(path_part.replace("\\", "/")).name
            # A TBF report lives in tbf_* packages; skip even if the message
            # prefix was missed.
            if loc.lower().startswith("tbf_") and loc.lower().endswith(".vhd"):
                if "TBF " in msg or msg.startswith("TBF"):
                    continue
            found.append(
                {
                    "t_ns": _to_ns(m_ghdl.group("val"), m_ghdl.group("unit")),
                    "what": f"{loc}:{line_no}",
                    "actual": msg or f"{m_ghdl.group('kind')} {sev}",
                    "msg": line[:160],
                }
            )
            continue

        m_nvc = _NVC_DIAG_RE.match(line)
        if m_nvc:
            sev = m_nvc.group("sev").lower()
            if sev not in ("error", "failure"):
                continue
            msg = m_nvc.group("msg").strip()
            if _TBF_OWNED_RE.match(msg) or _TOOL_MSG_RE.match(msg):
                continue
            t_ns = _to_ns(m_nvc.group("val"), m_nvc.group("unit"))
            what = "foreign_assert"
            if i + 1 < len(raw_lines):
                nxt = raw_lines[i + 1].strip()
                if t_ns == 0:
                    mt = _CONT_TIME_RE.search(nxt)
                    if mt:
                        t_ns = _to_ns(mt.group(1), mt.group(2))
                ml = _CONT_LOC_RE.search(nxt)
                if ml:
                    what = f"{Path(ml.group(1)).name}:{ml.group(2)}"
                else:
                    at = _NVC_AT_LOC_RE.search(nxt)
                    if at:
                        what = f"{Path(at.group(1).replace(chr(92), '/')).name}:{at.group(2)}"
            found.append(
                {
                    "t_ns": t_ns,
                    "what": what,
                    "actual": msg or f"vhdl {sev}",
                    "msg": line[:160],
                }
            )
    return found


def _write_summary(workdir: Path, data: dict) -> None:
    dest = workdir / "tbf_summary.json"
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, dest)


def apply_foreign_asserts(
    workdir: Path,
    output: str,
    rc: int,
    *,
    legacy: bool = False,
    allow_assert: bool = False,
) -> tuple[int, str]:
    """If a non-legacy tbf bench logged a foreign assert, fail the run.

    Returns ``(rc, output)``. ``rc`` 2 (tool/compile error) is left alone.
    When the summary said PASS, it is rewritten with a ``foreign_assert``
    failure so ``tbf_summary.json`` matches the exit code.
    """
    if legacy or allow_assert or rc == 2:
        return rc, output
    events = find_foreign_asserts(output)
    if not events:
        return rc, output

    first = events[0]
    dest = workdir / "tbf_summary.json"
    data: dict
    if dest.is_file():
        try:
            data = json.loads(dest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
    else:
        data = {"suite": workdir.name, "schema_version": 2}

    failures = list(data.get("failures") or [])
    # Do not add a second entry if a check_* already recorded the same line.
    already = {((f.get("msg") or ""), (f.get("actual") or "")) for f in failures}
    added = 0
    for ev in events:
        rec = {
            "test": "",
            "task": "",
            "t_ns": ev["t_ns"],
            "what": "foreign_assert",
            "expected": "",
            "actual": ev["actual"],
            "msg": ev["msg"],
        }
        if ev["what"] and ev["what"] != "foreign_assert":
            rec["what"] = f"foreign_assert:{ev['what']}"
        key = (rec["msg"], rec["actual"])
        if key in already:
            continue
        already.add(key)
        failures.append(rec)
        added += 1
    if added == 0 and failures:
        # Already represented in the VHDL summary (e.g. TBF FAIL). Keep rc.
        return (1 if failures else rc), output

    data["failures"] = failures
    fail_n = len(failures)
    totals = dict(data.get("totals") or {})
    totals["failures"] = fail_n
    totals.setdefault("tests", max(int(totals.get("tests") or 0), 1))
    totals.setdefault("checks", int(totals.get("checks") or 0))
    totals["passed_tests"] = 0
    data["totals"] = totals
    if "first_fail_ns" not in data or int(data.get("first_fail_ns") or -1) < 0:
        data["first_fail_ns"] = first["t_ns"]
    tests = list(data.get("tests") or [])
    if tests:
        # Mark the test that was running, else the last test, as failed.
        t_ns = first["t_ns"]
        chosen = None
        for t in tests:
            start = int(t.get("t_start_ns") or 0)
            end = int(t.get("t_end_ns") or start)
            if start <= t_ns <= max(end, start):
                chosen = t
                break
        if chosen is None:
            chosen = tests[-1]
        chosen["status"] = "FAIL"
        chosen["failures"] = max(int(chosen.get("failures") or 0), 1)
    else:
        data["tests"] = [
            {
                "name": "foreign_assert",
                "test_seed": int(data.get("seed") or 1),
                "status": "FAIL",
                "checks": 0,
                "failures": fail_n,
                "t_start_ns": first["t_ns"],
                "t_end_ns": first["t_ns"],
            }
        ]
        totals["tests"] = 1

    _write_summary(workdir, data)

    notice = (
        f"TBF FAIL {data.get('suite', workdir.name)}.foreign_assert @ {first['t_ns']} ns  "
        f"foreign_assert:  {first['actual']}"
    )
    if notice not in output:
        output = output.rstrip() + "\n" + notice + "\nTBF RESULT FAIL\n"
    return 1, output
