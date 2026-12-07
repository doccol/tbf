"""Human-friendly visual failure card renderer (`--format card`).

Strips internal `tbf` / `std.env` stack frames, extracts the user's VHDL
source snippet, aligns hex/binary bit-diffs with `^` carets, and tailors
the diagnostic body to the failure class (vector mismatch, protocol monitor,
timeout/stall, scoreboard drain, or legacy assert).
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

_HEX_PAIR_RE = re.compile(
    r"expected\s+0x([0-9a-fA-FxXuUzZ]+).*?got\s+0x([0-9a-fA-FxXuUzZ]+)",
    re.IGNORECASE,
)
_STACK_LOC_RE = re.compile(r"at\s+((?:[A-Za-z]:)?[^\s:]+\.vhdl?):(\d+)", re.IGNORECASE)
_GHDL_LOC_RE = re.compile(r"^((?:[A-Za-z]:)?[^\s:]+\.vhdl?):(\d+):\d+:", re.MULTILINE | re.IGNORECASE)

_FRAMEWORK_MARKERS = (
    "/src/tbf_",
    "\\src\\tbf_",
    "lib/std.",
    "lib/ieee.",
    "vunit_compat/",
    "vunit_compat\\",
)


def _is_framework_path(path: str) -> bool:
    norm = path.replace("\\", "/")
    return any(m in norm for m in _FRAMEWORK_MARKERS)


def _find_user_source(raw_log: str) -> tuple[str, int] | None:
    """Return the first non-framework (path, line) from simulator output."""
    for rx in (_STACK_LOC_RE, _GHDL_LOC_RE):
        for m in rx.finditer(raw_log):
            fpath, lineno = m.group(1), int(m.group(2))
            if not _is_framework_path(fpath) and Path(fpath).is_file():
                return fpath, lineno
    return None


def _read_snippet(fpath: str, lineno: int, radius: int = 1) -> list[str]:
    try:
        lines = Path(fpath).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    lo = max(1, lineno - radius)
    hi = min(len(lines), lineno + radius)
    out: list[str] = []
    for n in range(lo, hi + 1):
        mark = ">" if n == lineno else " "
        out.append(f"    {mark} {n:4d} | {lines[n - 1]}")
    return out


def _hex_to_bin_nibbles(hex_str: str) -> str:
    bits: list[str] = []
    for ch in hex_str.upper():
        if ch in "0123456789ABCDEF":
            bits.append(f"{int(ch, 16):04b}")
        else:
            bits.append(ch * 4)
    return "_".join(bits)


def _diff_carets(a_bin: str, b_bin: str) -> tuple[str, int]:
    n = min(len(a_bin), len(b_bin))
    chars: list[str] = []
    ndiff = 0
    for i in range(n):
        if a_bin[i] == "_":
            chars.append("_")
        elif a_bin[i] != b_bin[i]:
            chars.append("^")
            ndiff += 1
        else:
            chars.append(".")
    return "".join(chars), ndiff


def _ansi(code: str, text: str, use_color: bool) -> str:
    if not use_color:
        return text
    return f"\x1b[{code}m{text}\x1b[0m"


def should_use_color() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    if not sys.stdout.isatty():
        return False
    if os.name == "nt":
        if os.environ.get("WT_SESSION") or os.environ.get("ANSICON") or os.environ.get("TERM_PROGRAM"):
            return True
        if os.environ.get("ConEmuANSI", "").strip().upper() == "ON":
            return True
        term = os.environ.get("TERM", "").strip().lower()
        if term.startswith(("xterm", "vt", "screen", "tmux", "cygwin", "ansi")):
            return True
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                if mode.value & 0x0004:
                    return True
                return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
        except (OSError, AttributeError, ValueError):
            return False
        return False
    return True


_CARET_ONLY_RE = re.compile(r"^\s*\|?\s*[\^~]+\s*$")
_MISSING_UNIT_RE = re.compile(
    r"(?:cannot find(?:\s+design)?\s+unit|cannot find|no declaration for|design unit|unit)\s+['\"]?([a-zA-Z_][a-zA-Z0-9_]*)['\"]?",
    re.IGNORECASE,
)


def _clean_error_msg(err_msg: str, raw_log: str) -> str:
    """Prefer the real simulator error line over a caret-underline fragment."""
    for src in (err_msg, raw_log):
        for line in src.splitlines():
            s = line.strip()
            if not s or _CARET_ONLY_RE.match(s):
                continue
            if "** Error:" in s or ":error:" in s.lower() or "Fatal:" in s:
                return s
    for line in err_msg.splitlines():
        s = line.strip()
        if s and not _CARET_ONLY_RE.match(s):
            return s
    return err_msg.strip() or "compile/elaboration failed"


def _missing_unit_hint(text: str, search_root: Path | None = None) -> str | None:
    """If an error names a missing VHDL unit, search workspace for <unit>.vhd."""
    m = _MISSING_UNIT_RE.search(text)
    if not m:
        return None
    unit = m.group(1).lower()
    if unit in ("work", "std", "ieee", "tbf", "vunit_lib"):
        return None
    root = search_root or Path.cwd()
    try:
        for p in root.rglob("*.vhd"):
            if p.stem.lower() == unit:
                try:
                    rel = p.relative_to(root)
                except ValueError:
                    rel = p
                rel = Path(rel).as_posix()
                return f"found {rel} — pass --src {rel} or add it to .tbf.yaml"
    except OSError:
        return None
    return None


def _read_snippet_caret(
    fpath: str,
    lineno: int,
    *,
    col: int | None = None,
    span: int = 1,
    radius: int = 1,
    color: bool = False,
) -> list[str]:
    try:
        lines = Path(fpath).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    if lineno < 1 or lineno > len(lines):
        return []
    lo = max(1, lineno - radius)
    hi = min(len(lines), lineno + radius)
    out: list[str] = []
    for n in range(lo, hi + 1):
        mark = ">" if n == lineno else " "
        out.append(f"    {mark} {n:4d} | {lines[n - 1]}")
        if n == lineno and col is not None and col >= 1:
            caret = "^" * max(1, min(span, 60))
            out.append(f"           | {' ' * (col - 1)}{_ansi('1;31', caret, color)}")
    return out


def _display_path(fpath: str | None) -> str:
    if not fpath:
        return ""
    try:
        return str(Path(fpath).resolve().relative_to(Path.cwd().resolve()))
    except (OSError, ValueError):
        return fpath


def format_compile_block(
    report_or_dict: Any,
    *,
    color: bool = False,
    max_errors: int = 5,
) -> list[str]:
    """Format parsed compile/elaboration diagnostics with snippets, decls, and hints."""
    from .compile_diag import CompileReport

    if isinstance(report_or_dict, CompileReport):
        report = report_or_dict
    elif isinstance(report_or_dict, dict):
        report = CompileReport.from_dict(report_or_dict)
    else:
        return []

    diags = report.primary_errors(max_errors)
    if not diags:
        return []
    out: list[str] = []
    for idx, diag in enumerate(diags, start=1):
        loc = ""
        if diag.file and diag.line:
            rel = _display_path(diag.file)
            loc = f"{rel}:{diag.line}:{diag.col}" if diag.col else f"{rel}:{diag.line}"
        elif diag.file:
            loc = _display_path(diag.file)
        prefix = f"  [{idx}] "
        if loc:
            out.append(f"{prefix}{_ansi('36', loc, color)}  {diag.message}")
        else:
            out.append(f"{prefix}{diag.message}")
        if diag.file and diag.line and Path(diag.file).is_file():
            out.extend(
                _read_snippet_caret(
                    diag.file,
                    diag.line,
                    col=diag.col,
                    span=diag.span,
                    radius=1 if idx == 1 else 0,
                    color=color,
                )
            )
        for note in diag.notes[:3]:
            out.append(f"    note : {note}")
        if diag.related_decl:
            out.append(f"    decl : {diag.related_decl[0]}")
            for decl_ln in diag.related_decl[1:11]:
                out.append(f"      {decl_ln}")
        for hint in diag.hints[:3]:
            out.append(f"    {_ansi('33', 'hint ', color)}: {hint}")
    remaining = max(0, report.total_errors - len(diags))
    if remaining > 0:
        if report.cascade_count > 0:
            out.append(
                f"  ... +{remaining} more error(s) (including {report.cascade_count} cascade error(s))"
            )
        else:
            out.append(f"  ... +{remaining} more error(s)")
    if report.compile_log:
        out.append(f"  log  : {_display_path(report.compile_log)}")
    return out


def format_card(
    summary: dict[str, Any] | None,
    *,
    raw_log: str = "",
    tb: str = "",
    sim: str = "",
    wall_ms: int = 0,
    cache: str = "",
    wave_file: str | None = None,
    color: bool = False,
) -> str:
    """Render a compact, structured human failure (or pass) card."""
    sdata = summary or {}
    raw_suite = sdata.get("suite") or ""
    suite = tb if (raw_suite in ("", "vunit_compat") and tb) else (raw_suite or tb or "tb")
    totals = sdata.get("totals")
    err_msg = sdata.get("error")
    meta_parts = [p for p in (sim, f"{wall_ms} ms" if wall_ms else "", f"cache={cache}" if cache else "") if p]
    meta = ", ".join(meta_parts)

    if err_msg or totals is None:
        from .compile_diag import parse_compile_output

        tag = _ansi("1;31", "ERROR", color)
        artifacts = sdata.get("artifacts") if isinstance(sdata.get("artifacts"), dict) else {}
        compile_log = artifacts.get("compile_log")
        cd_raw = sdata.get("compile_diagnostics")
        if isinstance(cd_raw, dict) and cd_raw.get("diagnostics"):
            report = None
            block = format_compile_block(cd_raw, color=color)
            stage_label = str(cd_raw.get("stage") or "compile")
            hdr_meta = ", ".join([stage_label, *meta_parts])
            diag_text = " ".join(str(d.get("message") or "") for d in (cd_raw.get("diagnostics") or []) if isinstance(d, dict))
            err_lines = [f"{tag}  {suite}  ({hdr_meta})", *block]
            err_lines = _append_try_next(
                err_lines,
                _next_commands_for_error(suite, sim, f"{diag_text}\n{raw_log}", stage_label),
                color,
            )
            return "\n".join(err_lines)

        log_src = raw_log or (str(err_msg) if err_msg else "")
        if log_src.strip():
            report = parse_compile_output(log_src, sim=sim, compile_log=compile_log)
            if report.diagnostics and (
                raw_log.strip()
                or any(
                    d.file or d.hints or d.notes or d.related_decl
                    for d in report.diagnostics
                )
            ):
                block = format_compile_block(report, color=color)
                stage_label = report.stage or "compile"
                hdr_meta = ", ".join([stage_label, *meta_parts])
                diag_text = " ".join(str(d.message or "") for d in report.diagnostics)
                err_lines = [f"{tag}  {suite}  ({hdr_meta})", *block]
                err_lines = _append_try_next(
                    err_lines,
                    _next_commands_for_error(suite, sim, f"{diag_text}\n{log_src}", stage_label),
                    color,
                )
                return "\n".join(err_lines)

        msg = _clean_error_msg(str(err_msg or sdata.get("status") or "compile/elaboration failed"), raw_log)
        out_lines = [f"{tag}  {suite}  ({meta})", f"  cause: {msg}"]
        hint = _missing_unit_hint(msg + "\n" + raw_log)
        if hint:
            out_lines.append(f"  {_ansi('33', 'hint ', color)}: {hint}")
        if compile_log:
            out_lines.append(f"  log  : {_display_path(compile_log)}")
        out_lines = _append_try_next(
            out_lines,
            _next_commands_for_error(suite, sim, f"{msg}\n{raw_log}", "compile"),
            color,
        )
        return "\n".join(out_lines)

    checks = int(totals.get("checks", 0))
    failures = int(totals.get("failures", 0))
    tests = len(sdata.get("tests") or [])
    seed = sdata.get("seed", 1)
    result = str(sdata.get("result") or ("PASS" if failures == 0 else "FAIL")).upper()

    if result == "PASS" and failures == 0:
        tag = _ansi("1;32", "PASS", color)
        return f"{tag}  {suite}  ({tests} tests, {checks} checks, {meta})"

    f_list = sdata.get("failures") or []
    f0 = f_list[0] if f_list else {}
    test_name = f0.get("test") or ""
    t_ns = f0.get("t_ns") if f0.get("t_ns") is not None else sdata.get("first_fail_ns")
    what = str(f0.get("what") or "failure")
    task = str(f0.get("task") or "")

    title = f"{suite}.{test_name}" if test_name else suite
    t_str = f"  @ {t_ns} ns" if t_ns is not None else ""
    tag = _ansi("1;31", "FAIL", color)
    lines: list[str] = [
        f"{tag}  {title}{t_str}  ({meta}, seed={seed})"
    ]

    loc = _find_user_source(raw_log)
    if loc is not None:
        fpath, lineno = loc
        try:
            rel = str(Path(fpath).resolve().relative_to(Path.cwd().resolve()))
        except ValueError:
            rel = fpath
        lines.append(f"  at  {_ansi('36', f'{rel}:{lineno}', color)}")
        lines.extend(_read_snippet(fpath, lineno))

    lines.append("")

    # Tailor body to failure class
    exp_raw = str(f0.get("expected") or "")
    got_raw = str(f0.get("actual") or "")
    m_exp = re.search(r"0x([0-9a-fA-FxXuUzZ]+)", exp_raw)
    m_got = re.search(r"0x([0-9a-fA-FxXuUzZ]+)", got_raw)
    m_hex = _HEX_PAIR_RE.search(what)
    if (m_exp and m_got) or m_hex:
        if m_exp and m_got:
            exp_h, got_h = m_exp.group(1).upper(), m_got.group(1).upper()
        else:
            assert m_hex is not None
            exp_h, got_h = m_hex.group(1).upper(), m_hex.group(2).upper()
        width = max(len(exp_h), len(got_h))
        exp_h = exp_h.zfill(width)
        got_h = got_h.zfill(width)
        exp_b = _hex_to_bin_nibbles(exp_h)
        got_b = _hex_to_bin_nibbles(got_h)
        diff_b, ndiff = _diff_carets(exp_b, got_b)
        label = what.split(":", 1)[0].strip()
        lines.append(f"  {label} ({ndiff} bits differ):")
        lines.append(f"    expected : 0x{exp_h}  {exp_b}")
        lines.append(f"    got      : 0x{got_h}  {got_b}")
        pad = " " * (len(exp_h) + 4)
        lines.append(f"    diff     : {pad}{_ansi('1;31', diff_b, color)}")
    elif "glitch" in what.lower() or "delta-cycle" in what.lower():
        if task:
            lines.append(f"  task : {task}")
        lines.append(f"  {_ansi('1;31', '[GLITCH]', color)}  {what}")
    elif what.startswith("mon "):
        lines.append(f"  {_ansi('1;33', '[PROTOCOL VIOLATION]', color)}  {what}")
    elif "timeout" in what.lower():
        if task:
            lines.append(f"  task : {task}")
        lines.append(f"  {_ansi('1;33', '[TIMEOUT]', color)}  {what}")
    elif "scoreboard" in what.lower():
        lines.append(f"  {_ansi('1;33', '[SCOREBOARD]', color)}  {what}")
    elif any(k in what.lower() for k in ("hold", "pulse", "early", "late", "transition", "window")):
        if task:
            lines.append(f"  task : {task}")
        lines.append(f"  {_ansi('1;33', '[TIMING]', color)}  {what}")
    else:
        if task:
            lines.append(f"  task : {task}")
        lines.append(f"  cause: {what}")

    recent = sdata.get("recent_events") or []
    if recent:
        lines.append("")
        lines.append("  recent events:")
        for ev in recent[-4:]:
            ev_t = ev.get("t_ns", "")
            ev_k = ev.get("kind", "")
            ev_m = ev.get("msg", "")
            lines.append(f"    {str(ev_t):>6} ns  {ev_k:<5}  {ev_m}")

    probe_info = sdata.get("probe")
    if isinstance(probe_info, dict):
        from .probe_bridge import format_probe_lines

        plines = format_probe_lines(probe_info, max_lines=3)
        if plines:
            lines.append("")
            lines.append(f"  {_ansi('1;36', 'triage:', color)}")
            for pl in plines:
                lines.append(f"    {pl}")

    wf = wave_file or (sdata.get("artifacts") or {}).get("wave_file")
    if wf:
        lines.append("")
        lines.append(f"  wave : {wf}  (--gui to open)")

    next_cmds = _next_commands_for_fail(suite, sim, sdata, str(test_name), what)
    lines = _append_try_next(lines, next_cmds, color)

    return "\n".join(lines)


def _forkline_available() -> bool:
    return bool(os.environ.get("FORKLINE", "").strip() or shutil.which("forkline"))


def _append_try_next(lines: list[str], cmds: list[str], color: bool) -> list[str]:
    if not cmds:
        return lines
    out = list(lines)
    out.append("")
    out.append(f"  {_ansi('36', 'try next:', color)}")
    for cmd_s in cmds:
        out.append(f"    {cmd_s}")
    return out


def _next_commands_for_error(suite: str, sim: str, text: str, stage: str) -> list[str]:
    name = str(suite or "").strip()
    valid_tb = bool(name and name != "tb")
    low = text.lower()
    st_low = str(stage or "").lower()
    cmds: list[str] = []

    if st_low == "sim_crash":
        if valid_tb:
            if sim == "forkline":
                cmds.append(f"tbf run {name} --sim nvc")
            elif sim == "nvc":
                cmds.append(f"tbf run {name} --sim ghdl")
            elif sim:
                cmds.append(f"tbf run {name} --sim nvc")
        cmds.append("tbf env doctor")
    elif any(
        k in low
        for k in (
            "not found",
            "cannot find library",
            "not declared",
            "unknown identifier",
            "unrecognized library",
            "missing unit",
            "has no primary unit",
            "no entity",
        )
    ):
        if valid_tb:
            cmds.append(f"tbf env sources {name}")
        cmds.append("tbf gen init")
    else:
        if valid_tb:
            cmds.append(f"tbf env sources {name}")
            cmds.append(f"tbf run {name} --watch")
        else:
            cmds.append("tbf env doctor")

    dedup: list[str] = []
    for c in cmds:
        if c not in dedup:
            dedup.append(c)
    return dedup[:2]


def _next_commands_for_fail(
    suite: str,
    sim: str,
    sdata: dict[str, Any],
    test_name: str,
    what: str,
) -> list[str]:
    name = str(suite or "").strip()
    if not name or name == "tb":
        return []
    cmds: list[str] = []
    tests = sdata.get("tests") or []
    if isinstance(tests, list) and len(tests) > 1:
        cmds.append(f"tbf run {name} --failed")
    elif test_name and test_name != "legacy_run":
        cmds.append(f"tbf run {name}::{test_name}")
    probe_info = sdata.get("probe")
    cf = sdata.get("counterfactual")
    has_triage = isinstance(probe_info, dict) or (isinstance(cf, dict) and bool(cf.get("proven")))
    has_fl = _forkline_available()
    if not has_triage:
        if has_fl:
            cmds.append(f"tbf run {name} --sim forkline --triage")
        else:
            sim_part = f"--sim {sim} " if sim else ""
            cmds.append(f"tbf run {name} {sim_part}--triage".strip())
    if has_fl and len(cmds) < 3:
        if "timeout" not in what.lower():
            cmds.append(f"tbf verify fix {name}")
        if len(cmds) < 3:
            cmds.append(f"tbf signoff {name}")
    return cmds[:3]
