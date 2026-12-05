"""Bridge between `tbf` and an optional probe tool for zero-touch full-design logging and triage.

When `probe` is available (via PROBE_HOME, PATH, or sibling ../probe), delegates
`tree`, `changes`, `triage`, and `why` queries to `probe` (which emits JSON on
stdout natively). When `probe` is absent (or on GHDL), falls back to portable
summary and waveform metadata without failing.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


def find_probe() -> Path | None:
    """Locate the `probe` CLI executable, or return None if unavailable."""
    env_home = os.environ.get("PROBE_HOME", "").strip()
    if env_home:
        cand = Path(env_home) / "scripts" / "probe"
        if cand.is_file():
            return cand
    which = shutil.which("probe")
    if which:
        return Path(which)
    repo_root = Path(__file__).resolve().parents[2]
    sibling = repo_root.parent / "probe" / "scripts" / "probe"
    if sibling.is_file():
        return sibling
    return None


def _parse_probe_stdout(raw: str) -> Any:
    """Parse native `probe` JSON stdout, tolerant of preceding human/markdown lines."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        s = line.strip()
        if s.startswith("{") or s.startswith("["):
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                continue
    return {"raw_stdout": text}


def probe_argv(exe: Path, *, windows: bool | None = None) -> list[str]:
    """argv prefix to start ``exe``.

    Windows cannot start a shebang script directly (WinError 193), so a file
    that is not .exe/.com/.bat/.cmd is run through its interpreter: Python
    (``sys.executable``) for a python shebang or no shebang, otherwise the
    shebang program found on PATH.
    """
    import sys

    if windows is None:
        windows = os.name == "nt"
    if not windows or exe.suffix.lower() in (".exe", ".com", ".bat", ".cmd"):
        return [str(exe)]
    try:
        with open(exe, "rb") as fh:
            first = fh.readline(256).decode("utf-8", "replace").strip()
    except OSError:
        first = ""
    interp = ""
    if first.startswith("#!"):
        words = first[2:].split()
        if words:
            interp = Path(words[0]).name
            if interp == "env" and len(words) > 1:
                interp = words[1]
    if not interp or interp.startswith("python"):
        return [sys.executable, str(exe)]
    found = shutil.which(interp)
    return [found, str(exe)] if found else [str(exe)]


def run_probe_json(
    args: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Run `probe <args>` and return parsed JSON or an error payload."""
    exe = find_probe()
    if exe is None:
        return {"ok": False, "backend": "none", "error": "probe CLI not found"}

    cmd = [*probe_argv(exe), *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "backend": "probe", "error": str(exc)}

    parsed = _parse_probe_stdout(proc.stdout or "")
    ok = proc.returncode == 0
    if isinstance(parsed, dict) and "ok" in parsed:
        ok = ok and bool(parsed.get("ok"))

    return {
        "ok": ok,
        "backend": "probe",
        "returncode": proc.returncode,
        "command": cmd,
        "data": parsed,
        "stderr": proc.stderr.strip() if proc.stderr else "",
    }


def portable_inspect(workdir: Path, tb: str) -> dict[str, Any]:
    """Portable fallback when `probe` is absent: inspect tbf_summary.json and wave files."""
    summary_path = workdir / "tbf_summary.json"
    summary: dict[str, Any] | None = None
    if summary_path.is_file():
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            summary = None

    waves = [
        str(p)
        for p in sorted(workdir.glob("*.fst"))
        + sorted(workdir.glob("*.ghw"))
        + sorted(workdir.glob("*.vcd"))
    ]
    res_label = (summary or {}).get("result")
    if not res_label and isinstance((summary or {}).get("totals"), dict):
        fails = (summary or {})["totals"].get("failures") or 0
        res_label = "FAIL" if int(fails) > 0 else "PASS"
    return {
        "ok": True,
        "backend": "portable",
        "tb": tb,
        "workdir": str(workdir),
        "summary_present": summary is not None,
        "result": res_label,
        "first_fail_ns": (summary or {}).get("first_fail_ns") if summary else None,
        "wave_files": waves,
        "note": "probe CLI unavailable for this simulator; using portable summary/wave metadata",
    }


def _merge_probe_summary(workdir: Path, probe_entry: dict[str, Any]) -> None:
    summary_path = workdir / "tbf_summary.json"
    if not summary_path.is_file():
        return
    try:
        sdata = json.loads(summary_path.read_text(encoding="utf-8"))
        if not isinstance(sdata, dict):
            return
        sdata["probe"] = probe_entry
        tmp = summary_path.with_name(summary_path.name + ".tmp")
        tmp.write_text(json.dumps(sdata, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, summary_path)
    except Exception:
        pass


def _infer_why_target(workdir: Path, sig: str | None, time_spec: str | None) -> tuple[str | None, str | None]:
    """Fill missing sig/time from `tbf_summary.json` (`causal_cone` + `first_fail_ns`)."""
    summary_path = workdir / "tbf_summary.json"
    if not summary_path.is_file():
        return sig, time_spec
    try:
        sdata = json.loads(summary_path.read_text(encoding="utf-8"))
    except Exception:
        return sig, time_spec
    if not isinstance(sdata, dict):
        return sig, time_spec
    if not sig:
        cone = sdata.get("causal_cone")
        if isinstance(cone, dict) and isinstance(cone.get("signal"), str) and cone["signal"].strip():
            sig = cone["signal"].strip()
    if not time_spec:
        t_ns = sdata.get("first_fail_ns")
        if t_ns is None or (isinstance(t_ns, (int, float)) and t_ns < 0):
            fails = sdata.get("failures") or []
            if fails and isinstance(fails[0], dict):
                t_ns = fails[0].get("t_ns")
        if t_ns is not None and not (isinstance(t_ns, (int, float)) and t_ns < 0):
            time_spec = f"{t_ns}ns"
    return sig, time_spec


def run_probe_action(
    *,
    tb: str,
    action: str,
    workdir: Path,
    srcs: list[str] | None = None,
    sim: str = "nvc",
    sig: str | None = None,
    time_spec: str | None = None,
    log_file: Path | None = None,
    fail_wave: Path | None = None,
    pass_wave: Path | None = None,
    verify: bool = False,
    project_root: Path | None = None,
    merge_summary: bool = True,
) -> dict[str, Any]:
    """Run a `probe` action (tree|changes|triage|why) with portable fallback."""
    exe = find_probe()
    if exe is None or sim == "ghdl":
        res = portable_inspect(workdir, tb)
        if merge_summary:
            _merge_probe_summary(
                workdir,
                {"action": action, "backend": "portable", "ok": True, "data": res},
            )
        return res

    wave = Path(fail_wave) if fail_wave else (workdir / "fail.fst")
    lp = Path(log_file) if log_file else (workdir / "sim.log")

    cmd: list[str]
    if action == "why":
        inf_sig, inf_time = _infer_why_target(workdir, sig, time_spec)
        target = f"{inf_sig}@{inf_time}" if (inf_sig and inf_time) else (inf_sig or "auto")
        cmd = ["why", target, "--top", tb]
        if project_root is not None:
            cmd.extend(["-C", str(project_root)])
        if wave.is_file():
            cmd.extend(["--fail-wave", str(wave)])
        if pass_wave and Path(pass_wave).is_file():
            cmd.extend(["--pass-wave", str(pass_wave)])
        if lp.is_file():
            cmd.extend(["--log", str(lp)])
        if not verify:
            cmd.append("--no-verify")
        for s in srcs or []:
            cmd.extend(["--src", s])
    elif action in ("tree", "triage"):
        cmd = [action, "--top", tb]
        if project_root is not None:
            cmd.extend(["-C", str(project_root)])
        for s in srcs or []:
            cmd.extend(["--src", s])
    elif action == "changes":
        cmd = ["changes", "--top", tb]
        if project_root is not None:
            cmd.extend(["-C", str(project_root)])
        for s in srcs or []:
            cmd.extend(["--src", s])
        if wave.is_file():
            cmd.extend(["--wave", str(wave)])
    else:
        cmd = [action, "--top", tb]
        if project_root is not None:
            cmd.extend(["-C", str(project_root)])

    res = run_probe_json(cmd, cwd=workdir if workdir.is_dir() else None)

    # When `probe why auto` had no assert sidecar/log signal, enrich with portable
    # metadata (and `probe tree` when sources are known) so --triage remains helpful.
    if action == "why" and not sig and not res.get("ok"):
        portable = portable_inspect(workdir, tb)
        extra: dict[str, Any] = dict(portable)
        if srcs:
            tree_cmd = ["tree", "--top", tb]
            if project_root is not None:
                tree_cmd.extend(["-C", str(project_root)])
            for s in srcs:
                tree_cmd.extend(["--src", s])
            tree_res = run_probe_json(tree_cmd, cwd=workdir if workdir.is_dir() else None)
            if tree_res.get("ok") and isinstance(tree_res.get("data"), dict):
                extra["tree"] = tree_res["data"]
        if isinstance(res.get("data"), dict) and res["data"].get("err"):
            extra["why_hint"] = f"pass --sig <SIG> to `tbf verify probe {tb} --action why` for backward slice"
        res["portable"] = extra
        res["data"] = extra
        res["backend"] = "portable"
        res["ok"] = True

    if merge_summary:
        _merge_probe_summary(
            workdir,
            {
                "action": action,
                "backend": res.get("backend", "probe"),
                "ok": res.get("ok", False),
                "data": res.get("data"),
            },
        )
    return res


def format_probe_lines(probe_block: dict[str, Any], *, max_lines: int = 3) -> list[str]:
    """Render concise diagnostic lines from `summary['probe']` for card/LLM output."""
    if not isinstance(probe_block, dict) or max_lines <= 0:
        return []
    data = probe_block.get("data")
    if not isinstance(data, dict):
        err = probe_block.get("error")
        return [f"probe: {err}"][:max_lines] if err else []

    lines: list[str] = []
    verdict = data.get("verdict")
    root = data.get("root")
    if isinstance(root, dict):
        rpath = str(root.get("path") or "")
        rsrc = str(root.get("src") or "")
        rexpr = str(root.get("expr") or "").strip()
        loc = f" ({Path(rsrc).name}:{rsrc.rsplit(':', 1)[-1]})" if ":" in rsrc else (f" ({rsrc})" if rsrc else "")
        head = f"root ({verdict or 'sliced'}): {rpath}{loc}" if rpath else f"root ({verdict or 'sliced'})"
        if rexpr:
            head += f"  [{rexpr[:80]}]"
        lines.append(head)

    cands = data.get("candidates")
    if isinstance(cands, list) and cands:
        for cand in cands:
            if len(lines) >= max_lines:
                break
            if not isinstance(cand, dict):
                continue
            cpath = str(cand.get("path") or "")
            if root and cpath == str(root.get("path") or ""):
                continue
            ct = cand.get("t_ns")
            csrc = str(cand.get("src") or "")
            cval = cand.get("fail") if cand.get("fail") is not None else cand.get("value")
            part = f"cand: {cpath}"
            if ct is not None:
                part += f" @{ct}ns"
            if cval is not None:
                part += f"={cval}"
            if csrc:
                part += f" ({csrc})"
            lines.append(part[:140])

    if not lines and isinstance(data.get("signals"), list) and data["signals"]:
        sigs = ", ".join(str(s) for s in data["signals"][:4])
        lines.append(f"signals: {sigs}")

    if not lines:
        waves = data.get("wave_files")
        if isinstance(waves, list) and waves:
            wname = Path(str(waves[0])).name
            res_txt = data.get("result") or "FAIL"
            lines.append(f"wave captured: {wname} (result={res_txt})")
        tree = data.get("tree")
        if isinstance(tree, dict) and len(lines) < max_lines:
            nodes = tree.get("tree") or tree.get("instances") or tree.get("signals")
            if isinstance(nodes, list) and nodes:
                lines.append(f"hierarchy indexed: {len(nodes)} item(s)")
        hint = data.get("why_hint") or data.get("note") or data.get("err")
        if hint and len(lines) < max_lines:
            lines.append(str(hint)[:140])

    return lines[:max_lines]

