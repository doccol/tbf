"""Environment inspection commands (`tbf env sims|cache|sources|doctor`)."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from tbf_cosim.defsim import default_sim, resolve_sim
from tbf_cosim.sims import available_sims, default_tbf_sources, get_sim, probe_tbf_abi

from .._common import emit_format, repo_root as _common_repo_root
from ..cache import lib_key


def _repo_root() -> Path:
    cli_mod = sys.modules.get("tbf.cli")
    fn = getattr(cli_mod, "repo_root", None) if cli_mod is not None else None
    if callable(fn):
        return fn()
    return _common_repo_root()


def _sim_rows() -> list[tuple[str, dict, str]]:
    """Reference simulators, then the forkline candidate."""
    found = available_sims()
    rows: list[tuple[str, dict, str]] = []
    for name in ("ghdl", "nvc", "fork", "questa"):
        sim = get_sim(name)
        binary = getattr(sim, "binary", "") or ""
        rec = {"available": name in found, "binary": binary}
        shown = binary or "(not configured)"
        if name == "fork" and not binary:
            shown = "(not configured; set TBF_FORK_NVC)"
        elif name == "questa" and not binary:
            shown = "(not configured; set QUESTA_DIR or put vsim on PATH)"
        rows.append((name, rec, f"{name}\t{'yes' if rec['available'] else 'no'}\t{shown}"))
    sim = get_sim("forkline")
    binary = getattr(sim, "binary", "") or ""
    rec = {"available": sim.available(), "binary": binary, "candidate": True}
    rows.append(("forkline", rec, f"forkline\t{'yes' if rec['available'] else 'no'}\t{binary}\tcandidate"))
    return rows


def _cmd_sims(args: argparse.Namespace) -> int:
    data = {}
    lines = []
    for name, rec, line in _sim_rows():
        data[name] = rec
        lines.append(line)
    requested, source = default_sim()
    resolved = resolve_sim(None, note=False)
    info = {"sim": resolved, "source": source}
    text = f"default\t{resolved}\t{source}"
    if resolved != requested:
        info["requested"] = requested
        text += f"\t(requested {requested}, not installed)"
    data["default"] = info
    lines.append(text)
    emit_format(getattr(args, "format", "human"), lines, data)
    return 0


def _cmd_cache(args: argparse.Namespace) -> int:
    root = _repo_root()
    if getattr(args, "memo", False):
        from .. import memo as _memo

        data = _memo.memo_stats(root)
        lines = [data["dir"]] + [
            f"{sim}\tkeys={info['keys']}\trecords={info['records']}\tbytes={info['bytes']}"
            for sim, info in sorted(data["sims"].items())
        ]
        emit_format(args.format, lines, data)
        return 0
    base = root / "build" / "tbf-cache"
    printed = False
    lines: list[str] = []
    entries: list[dict] = []
    if base.is_dir():
        for path in sorted(p for p in base.glob("*/*") if p.is_dir() and not p.name.startswith(".")):
            state = "ok" if (path / ".ok").is_file() else "partial"
            lines.append(f"{path}\t{state}")
            entries.append({"path": str(path), "status": state})
            printed = True
    for name in ("ghdl", "nvc", "fork", "questa"):
        try:
            sim = get_sim(name)
            if not sim.available():
                continue
            path = base / name / lib_key(sim)[:16]
        except (OSError, RuntimeError, KeyError):
            continue
        if not printed or not path.is_dir():
            state = "ok" if (path / ".ok").is_file() else "absent"
            lines.append(f"{path}\t{state}")
            entries.append({"path": str(path), "status": state})
    if not printed and not base.exists():
        lines.append(str(base))
    data = {"root": str(base), "entries": entries}
    emit_format(getattr(args, "format", "human"), lines, data)
    return 0


def _cmd_env_sources(args: argparse.Namespace) -> int:
    sources = default_tbf_sources(hal=getattr(args, "hal", None))
    root = _repo_root()
    rels: list[str] = []
    for item in sources:
        path = Path(item)
        try:
            rels.append(str(path.resolve().relative_to(root)))
        except ValueError:
            rels.append(str(path))
    data = {"hal": getattr(args, "hal", None) or "portable", "sources": rels}
    emit_format(getattr(args, "format", "human"), rels, data)
    return 0


def _cmd_env_doctor(args: argparse.Namespace) -> int:
    from ..netlist import find_ghdl, find_quartus_tools, ghdl_synth_available, quartus_available
    from ..probe_bridge import find_probe

    sims: dict[str, dict] = {}
    lines: list[str] = []
    for name, rec, line in _sim_rows():
        if name == "fork" and rec["available"] and rec.get("binary"):
            rec = dict(rec)
            rec["tbf_abi_v1"] = bool(probe_tbf_abi(rec["binary"]))
            line = f"{line}\ttbf_abi_v1={'yes' if rec['tbf_abi_v1'] else 'no'}"
        sims[name] = rec
        lines.append(line)
    fork_env = os.environ.get("TBF_FORK_NVC") or os.environ.get("TBF_NVC") or ""

    netlist = {
        "ghdl": {"available": ghdl_synth_available(), "binary": find_ghdl() or ""},
        "quartus": {"available": quartus_available(), "tools": find_quartus_tools()},
    }
    lines.append(
        f"netlist.ghdl\t{'yes' if netlist['ghdl']['available'] else 'no'}\t{netlist['ghdl']['binary']}"
    )
    qtools = netlist["quartus"]["tools"]
    qbin = qtools.get("quartus_eda") or qtools.get("quartus_syn") or qtools.get("quartus_map") or ""
    lines.append(
        f"netlist.quartus\t{'yes' if netlist['quartus']['available'] else 'no'}\t{qbin}"
    )

    probe_bin = find_probe()
    probe_info = {"available": probe_bin is not None, "binary": str(probe_bin) if probe_bin else ""}
    lines.append(f"probe\t{'yes' if probe_info['available'] else 'no'}\t{probe_info['binary']}")

    surfer_bin = shutil.which("surfer") or ""
    gtkwave_bin = shutil.which("gtkwave") or ""
    viewers = {"surfer": surfer_bin, "gtkwave": gtkwave_bin}
    viewer_summary = surfer_bin or gtkwave_bin or "-"
    lines.append(f"viewers\t{'yes' if (surfer_bin or gtkwave_bin) else 'no'}\t{viewer_summary}")

    nvc_lib_path = os.environ.get("NVC_LIBPATH") or str(Path.home() / ".nvc" / "lib")
    nvc_lib_ok = Path(nvc_lib_path).is_dir() or Path("/usr/local/lib/nvc").is_dir() or Path("/usr/lib/nvc").is_dir()
    nvc_lib = {"ok": nvc_lib_ok, "path": nvc_lib_path}

    hints: list[str] = []
    if not sims.get("nvc", {}).get("available") and not sims.get("ghdl", {}).get("available"):
        hints.append("Install a VHDL simulator: sudo apt-get install ghdl  (or build/install nvc)")
    if sims.get("nvc", {}).get("available") and not nvc_lib_ok:
        hints.append("NVC std/ieee libraries missing at ~/.nvc/lib: symlink build/lib or set NVC_LIBPATH")
    if not probe_info["available"]:
        hints.append("Optional zero-touch debug: clone doccol/probe next to tbf or set PROBE_HOME")
    if not (surfer_bin or gtkwave_bin):
        hints.append("Optional waveform GUI (--gui): install surfer or gtkwave")
    for h in hints:
        lines.append(f"hint\t{h}")

    data = {
        "sims": sims,
        "repo": str(_repo_root()),
        "TBF_FORK_NVC": fork_env,
        "netlist": netlist,
        "probe": probe_info,
        "viewers": viewers,
        "nvc_lib": nvc_lib,
        "hints": hints,
    }
    emit_format(getattr(args, "format", "human"), lines, data)
    return 0
