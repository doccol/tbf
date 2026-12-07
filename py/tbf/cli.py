"""``python -m tbf`` command line."""

from __future__ import annotations

import argparse
import contextvars
import re
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tbf_cosim.registry import Registry, load_handlers
from tbf_cosim.session import Session
from tbf_cosim.defsim import apply_default_sim, cap_jobs, default_sim, resolve_sim
from tbf_cosim.sims import (
    FORKLINE_MISSING,
    Sim,
    available_sims,
    default_tbf_sources,
    get_sim,
    tbf_lib_dir,
    tbf_relpath,
    resolve_hal_kind,
    set_hal_kind,
    hal_body_rel,
)
from tbf_cosim.stdlib_handlers import register_all

from tbf._common import (
    add_out_args,
    add_run_args,
    emit_format,
    move_aside as _move_aside,
    parse_generics,
    read_verdict,
    repo_root as _repo_root,
    resolve_out,
    resolve_tb,
    warn_deprecated,
)

from . import flake
from .cache import CompileCacheError, clear_local_tbf_lib, ensure_elab, ensure_ext_lib, ensure_lib, install_elab, lib_key, sim_version
from .compile_diag import is_sim_crash_output
from .cone import attach_sidecars, cone_section, parse_xguard_trip, xguard_section
from .legacy import is_legacy_bench, write_legacy_summary
from .foreign_assert import allow_assert_requested, apply_foreign_asserts
from .osvvm import find_osvvm_dir, osvvm_sources, uses_osvvm
from .sources import tb_dag, tb_sources
from .workspace import discover_benches, entity_in_file, interpolate_vars, load_workspace_config
from .commands import (
    _GUI_MARGIN_NS,
    _WAVE_FAIL_ONLY,
    _WAVE_REQUEST,
    _WAVE_SETTLED,
    ViewerCommand,
    _alias,
    _arm_wave_request,
    attach_fail_events,
    _clip,
    _cmd_cache,
    _cmd_configs_run,
    _cmd_configs_show,
    _cmd_configs_sweep,
    _cmd_cosim_serve,
    _cmd_daemon,
    _cmd_env_doctor,
    _cmd_env_sources,
    _cmd_flow,
    _cmd_sims,
    _default_wave_name,
    _deliver_junit,
    _diag_lines,
    _emit_junit,
    _emit_junit_dirs,
    _failure_line,
    _focus_window,
    _gui_headless,
    _inject_wave_flags,
    _int_field,
    _junit_exit,
    _junit_wanted,
    _load_junit_summary,
    _maybe_open_gui,
    _need_tb,
    _pick_viewer,
    _prepare_wave_dir,
    _questa_tcl_path,
    _require_tb,
    _safe_signal,
    _short_reason,
    _sim_rows,
    _verdict,
    _wave_arg,
    _wave_artifact,
    build_viewer_command,
    cmd_cdc,
    cmd_chaos,
    cmd_close,
    cmd_diff,
    cmd_eq,
    cmd_fix,
    cmd_gate,
    cmd_hw_replay,
    cmd_mine,
    cmd_probe,
    cmd_signoff,
    cmd_slice,
    cmd_xsim,
    clip_events_for_fail,
    cone_signals,
    format_llm,
    gui_focus,
    open_wave_gui,
    wave_path_for,
)
from .ux import (
    TbfArgumentParser,
    cmd_env_completion,
    cmd_internal_complete,
    format_group_guide,
    format_project_guide,
)

_MEMO_TRACER = None
_PROBE_PARSER = threading.local()

__all__ = [
    "build_parser",
    "main",
    "run",
    "format_llm",
    "merge_runner_keys",
    "parse_seeds",
    "parse_xguard_trip",
    "repro_cmd",
]


def repo_root() -> Path:
    return _repo_root()


def _resolve_user_path(value: str, start_cwd: Path) -> str:
    path = Path(value)
    if not path.is_absolute():
        path = start_cwd / path
    return str(path.resolve())


def _looks_like_path(value: str, start_cwd: Path) -> bool:
    """True when ``value`` is a filesystem path rather than a bare entity name."""
    if not value:
        return False
    path = Path(value)
    if path.is_absolute() or len(path.parts) > 1:
        return True
    lowered = path.name.lower()
    if lowered.endswith(".vhd") or lowered.endswith(".vhdl"):
        return True
    return (start_cwd / path).exists()


def _resolve_run_paths(args: argparse.Namespace, start_cwd: Path) -> None:
    """Resolve user path flags against the caller's cwd."""
    args._start_cwd = start_cwd
    if getattr(args, "src", None):
        args.src = [_resolve_user_path(item, start_cwd) for item in args.src]
    tb_val = getattr(args, "tb", None)
    if isinstance(tb_val, str) and tb_val and "*" not in tb_val and "?" not in tb_val and _looks_like_path(tb_val, start_cwd):
        args.tb = _resolve_user_path(tb_val, start_cwd)
    workdir = getattr(args, "workdir", None)
    if workdir:
        args.workdir = _resolve_user_path(workdir, start_cwd)
    if getattr(args, "handlers", None):
        args.handlers = [_resolve_user_path(item, start_cwd) for item in args.handlers]
    script = getattr(args, "script", None)
    if script:
        args.script = _resolve_user_path(script, start_cwd)
    outdir = getattr(args, "outdir", None)
    if outdir:
        args.outdir = _resolve_user_path(outdir, start_cwd)
    dut = getattr(args, "dut", None)
    if dut:
        args.dut = _resolve_user_path(dut, start_cwd)
    out = getattr(args, "out", None)
    if out:
        args.out = _resolve_user_path(out, start_cwd)
    out_o = getattr(args, "o", None)
    if out_o:
        args.o = _resolve_user_path(out_o, start_cwd)
    junit_xml = getattr(args, "junit_xml", None)
    if isinstance(junit_xml, str) and junit_xml:
        args.junit_xml = _resolve_user_path(junit_xml, start_cwd)
    yaml = getattr(args, "yaml", None)
    if isinstance(yaml, str) and yaml:
        args.yaml = _resolve_user_path(yaml, start_cwd)
    profile = getattr(args, "profile_yaml", None)
    if profile:
        args.profile_yaml = _resolve_user_path(profile, start_cwd)
    spec = getattr(args, "spec", None)
    if isinstance(spec, str) and spec:
        args.spec = _resolve_user_path(spec, start_cwd)
    for key in ("rig", "flows", "path", "export_sim", "formal_vhd", "cobertura", "cover_spec", "html", "exclude_file", "relative", "summary", "sdc", "emit_tb", "emit_wave", "cov", "capture", "emit_hw_monitor", "btor2", "out_dir"):
        value = getattr(args, key, None)
        if isinstance(value, str) and value:
            setattr(args, key, _resolve_user_path(value, start_cwd))
    for list_key in ("merge", "ncdb"):
        items = getattr(args, list_key, None)
        if items:
            setattr(args, list_key, [_resolve_user_path(item, start_cwd) for item in items if item])
    if getattr(args, "dut_files", None):
        args.dut_files = [_resolve_user_path(item, start_cwd) for item in args.dut_files]
    entity = getattr(args, "entity", None)
    if isinstance(entity, str) and entity and _looks_like_path(entity, start_cwd):
        args.entity = _resolve_user_path(entity, start_cwd)
    if getattr(args, "cmd", None) == "meta":
        for key in ("vhdl", "python"):
            value = getattr(args, key, None)
            if isinstance(value, str) and value:
                setattr(args, key, _resolve_user_path(value, start_cwd))


def parse_seeds(spec: str) -> list[int]:
    """Parse ``A..B`` (inclusive), a comma list, or a mix such as ``1..10,42``."""
    text = spec.strip()
    if not text:
        raise ValueError(f"invalid seed spec {spec!r}")
    seeds: list[int] = []
    for part in text.split(","):
        piece = part.strip()
        if not piece:
            raise ValueError(f"invalid seed spec {spec!r}")
        if ".." in piece:
            ends = piece.split("..")
            if len(ends) != 2 or not ends[0].strip() or not ends[1].strip():
                raise ValueError(f"invalid seed range {piece!r}")
            try:
                start = int(ends[0].strip(), 10)
                stop = int(ends[1].strip(), 10)
            except ValueError as exc:
                raise ValueError(f"invalid seed range {piece!r}") from exc
            if stop < start:
                raise ValueError(f"invalid seed range {piece!r}")
            seeds.extend(range(start, stop + 1))
        else:
            try:
                seeds.append(int(piece, 10))
            except ValueError as exc:
                raise ValueError(f"invalid seed {piece!r}") from exc
    if not seeds:
        raise ValueError(f"invalid seed spec {spec!r}")
    return seeds


def _default_jobs() -> int:
    count = os.cpu_count() or 1
    return max(1, min(8, count))


def _generics(items: list[str]) -> dict[str, str]:
    return parse_generics(items)


def _generic_args(generics: dict[str, object] | None) -> list[str]:
    if not generics:
        return []
    return [f"-g{name}={value}" for name, value in generics.items()]


def _quartus_vendor_steps(
    sim: Sim, sources: list[str], workdir: str | Path | None
) -> tuple[list[list[str]], list[str]]:
    """Compile Altera/MAX 10 vendor models when a Quartus .vho is in the sources."""
    from tbf.netlist import (
        NetlistError,
        quartus_vendor_compile_cmds,
        quartus_vendor_link_args,
        sources_need_quartus_vendor_libs,
    )

    if not sources_need_quartus_vendor_libs(sources):
        return [], []
    try:
        cmds = quartus_vendor_compile_cmds(
            sim.name, sim.binary, workdir or "."
        )
    except NetlistError as exc:
        raise SystemExit(str(exc)) from exc
    return cmds, quartus_vendor_link_args(sim.name)


def _quartus_sdf_path(sources: list[str]) -> str | None:
    for src in sources:
        path = Path(src)
        if path.suffix.lower() == ".vho":
            sdo = path.with_suffix(".sdo")
            if sdo.is_file():
                return str(sdo)
    return None


def _adjust_run_argv(
    sim_name: str,
    run: list[str],
    *,
    legacy: bool = False,
    stop_time: str | None = None,
    wave: str | None = None,
) -> list[str]:
    """Apply legacy assertion-level, ``--stop-time``, and an explicit wave dump."""
    out = list(run)
    if sim_name == "ghdl":
        if legacy:
            out = ["--assert-level=error" if a == "--assert-level=failure" else a for a in out]
            if not any(a.startswith("--assert-level=") for a in out):
                out.append("--assert-level=error")
        if stop_time and not any(a.startswith("--stop-time=") for a in out):
            out.append(f"--stop-time={stop_time}")
    elif sim_name in ("nvc", "fork"):
        if legacy and not any(a.startswith("--exit-severity=") for a in out):
            out.append("--exit-severity=error")
        if stop_time and not any(a.startswith("--stop-time=") for a in out):
            out.append(f"--stop-time={stop_time}")
    elif sim_name == "questa":
        if stop_time:
            for idx, arg in enumerate(out):
                if arg == "-do" and idx + 1 < len(out):
                    out[idx + 1] = f"run {stop_time}; quit -f"
                    break
    elif sim_name == "forkline":
        if stop_time:
            replaced = False
            for idx, arg in enumerate(out):
                if arg == "--stop" and idx + 1 < len(out):
                    out[idx + 1] = stop_time
                    replaced = True
                    break
                if arg.startswith("--stop="):
                    out[idx] = f"--stop={stop_time}"
                    replaced = True
                    break
            if not replaced:
                if "sim" in out:
                    idx = out.index("sim") + 1
                    out[idx:idx] = ["--stop", stop_time]
                else:
                    out.extend(["--stop", stop_time])
    if wave:
        out = _inject_wave_flags(sim_name, out, wave)
    return out


def _work_commands(
    sim: Sim,
    sources: list[str],
    top: str,
    generics: dict[str, object] | None,
    lib_dir: Path | None,
    workdir: str | Path | None = None,
    *,
    extra_libs: list[tuple[str, str]] | None = None,
    extra_lib_dirs: list[tuple[str, Path]] | None = None,
    legacy: bool = False,
    stop_time: str | None = None,
) -> tuple[list[list[str]], list[str]]:
    """Analyse/elaborate work units (and any custom libraries), then the run argv.

    ``lib_dir`` is the cache directory that contains the ``tbf`` library.
    ``None`` selects the in-workdir library (``-P.`` / ``-L .``).
    """
    binary = sim.binary
    wave = _wave_arg(sim.name, workdir)
    vendor_cmds, vendor_link = _quartus_vendor_steps(sim, sources, workdir)
    if sim.name == "ghdl":
        pflags = [f"-P{lib_dir}"] if lib_dir is not None else ["-P."]
        if extra_libs and "-P." not in pflags:
            pflags.append("-P.")
        for _ext_lib, ext_dir in extra_lib_dirs or []:
            pflag = f"-P{ext_dir}"
            if pflag not in pflags:
                pflags.append(pflag)
        cmds = list(vendor_cmds)
        for lib_name, src in extra_libs or []:
            cmds.append(
                [binary, "-a", "--std=08", "-frelaxed", f"--work={lib_name}", *pflags, *vendor_link, src]
            )
        cmds += [
            [binary, "-a", "--std=08", "-frelaxed", "--work=work", *pflags, *vendor_link, src]
            for src in sources
        ]
        cmds.append(
            [binary, "-e", "--std=08", "-frelaxed", "--work=work", *pflags, *vendor_link, *_generic_args(generics), top]
        )
        run = [
            binary,
            "-r",
            "--std=08",
            "--work=work",
            *pflags,
            *vendor_link,
            top,
            "--max-stack-alloc=0",
            "--assert-level=failure",
            *_generic_args(generics),
        ]
        return cmds, _adjust_run_argv(sim.name, run, legacy=legacy, stop_time=stop_time, wave=wave)
    if sim.name in ("nvc", "fork"):
        lib_path = str(lib_dir) if lib_dir is not None else "."
        lflags = ["-L", lib_path, "-L", "tbf"]
        if (extra_libs or extra_lib_dirs) and lib_path != ".":
            lflags = ["-L", ".", *lflags]
        for _ext_lib, ext_dir in extra_lib_dirs or []:
            lflags.extend(["-L", str(ext_dir)])
        base = [binary, "--std=2008"]
        cmds = list(vendor_cmds)
        for lib_name, src in extra_libs or []:
            cmds.append(
                base + [f"--work={lib_name}:{lib_name}", *lflags, *vendor_link, "-a", "--relaxed", src]
            )
        cmds += [
            base + ["--work=work:work", *lflags, *vendor_link, "-a", "--relaxed", src]
            for src in sources
        ]
        elab = base + ["--work=work:work", *lflags, *vendor_link, "-e"]
        cover = str(getattr(sim, "cover", "") or "")
        if cover:
            elab.append(f"--cover={cover}")
            cover_spec = str(getattr(sim, "cover_spec", "") or "")
            if cover_spec:
                elab.append(f"--cover-spec={cover_spec}")
            elab.append(f"--cover-file={top}.ncdb")
        elab.extend(_generic_args(generics))
        elab.append(top)
        cmds.append(elab)
        run = base + ["--work=work:work", *lflags, *vendor_link, "-r"]
        if sim.name == "fork":
            from .rewind import waves_requested

            if waves_requested():
                run.extend(["--wave=fail.fst", "--wave-on-error=20us"])
        run.append(top)
        return cmds, _adjust_run_argv(sim.name, run, legacy=legacy, stop_time=stop_time, wave=wave)
    if sim.name == "questa":
        vlib, vmap, vcom = sim._tool("vlib"), sim._tool("vmap"), sim._tool("vcom")
        vsim = sim.binary or "vsim"
        cmds: list[list[str]] = []
        wd = str(workdir or ".")
        if not os.path.isfile(os.path.join(wd, "modelsim.ini")):
            cmds.append([vmap, "-c"])
        if lib_dir is not None:
            cmds += [
                [vlib, "work"],
                [vmap, "work", "work"],
                [vmap, "tbf", str(Path(lib_dir) / "tbf")],
            ]
        else:
            cmds += [
                [vlib, "tbf"],
                [vmap, "tbf", "tbf"],
                [vlib, "work"],
                [vmap, "work", "work"],
            ]
        seen_libs: set[str] = set()
        for lib_name, ext_dir in extra_lib_dirs or []:
            if lib_name not in seen_libs:
                seen_libs.add(lib_name)
                cmds.append([vmap, lib_name, str(Path(ext_dir) / lib_name)])
        for lib_name, _src in extra_libs or []:
            if lib_name not in seen_libs:
                seen_libs.add(lib_name)
                cmds += [[vlib, lib_name], [vmap, lib_name, lib_name]]
        for raw in vendor_cmds:
            if raw[:1] == ["__vlib__"]:
                cmds.append([vlib, raw[1]])
            elif raw[:1] == ["__vmap__"]:
                cmds.append([vmap, raw[1], raw[2]])
            elif raw[:1] == ["__vcom__"]:
                cmds.append([vcom, *raw[1:]])
            else:
                cmds.append(raw)
        for lib_name, src in extra_libs or []:
            cmds.append([vcom, "-2008", "-work", lib_name, src])
        for src in sources:
            cmds.append([vcom, "-2008", "-work", "work", src])
        run = [vsim, "-c", "-t", "1ps", "-onfinish", "exit", "-l", "transcript.log", *vendor_link]
        sdf = _quartus_sdf_path(sources)
        if sdf:
            run.extend(["-sdfmax", f"{sdf}"])
        for name, value in (generics or {}).items():
            run.append(f"-g{name}={value}")
        run.extend([f"work.{top}", "-do", "run -all; quit -f"])
        return cmds, _adjust_run_argv(sim.name, run, legacy=legacy, stop_time=stop_time, wave=wave)
    raise ValueError(f"unsupported simulator {sim.name!r}")


class _CachedSim(Sim):
    """Session adapter that analyses work units against a cached ``tbf`` library."""

    def __init__(
        self,
        inner: Sim,
        lib_dir: Path,
        *,
        skip_compile: bool = False,
        extra_libs: list[tuple[str, str]] | None = None,
        extra_lib_dirs: list[tuple[str, Path]] | None = None,
        legacy: bool = False,
        stop_time: str | None = None,
    ) -> None:
        self._inner = inner
        self._lib_dir = lib_dir
        self._skip_compile = skip_compile
        self._extra_libs = extra_libs
        self._extra_lib_dirs = extra_lib_dirs
        self._legacy = legacy
        self._stop_time = stop_time
        self.name = inner.name
        self.binary = inner.binary
        self.cover = getattr(inner, "cover", None)
        self.cover_spec = getattr(inner, "cover_spec", None)

    def available(self) -> bool:
        return self._inner.available()

    def env(self, workdir: str | None = None) -> dict[str, str]:
        return self._inner.env(workdir)

    def compile(self, workdir, tbf_sources, extra_sources, top, generics=None):
        if self._skip_compile:
            return []
        cmds, _run = _work_commands(
            self._inner,
            extra_sources,
            top,
            generics,
            self._lib_dir,
            workdir=workdir,
            extra_libs=self._extra_libs,
            extra_lib_dirs=self._extra_lib_dirs,
            legacy=self._legacy,
            stop_time=self._stop_time,
        )
        return cmds

    def run_cmd(self, workdir, top, generics=None):
        _cmds, run = _work_commands(
            self._inner,
            [],
            top,
            generics,
            self._lib_dir,
            workdir=workdir,
            extra_libs=self._extra_libs,
            extra_lib_dirs=self._extra_lib_dirs,
            legacy=self._legacy,
            stop_time=self._stop_time,
        )
        return run


class _DirectForklineSim(Sim):
    """Session adapter that stages tbf sources and lets ``forkline sim`` run directly."""

    def __init__(
        self,
        inner: Sim,
        *,
        stop_time: str | None = None,
        extra_libs: list[tuple[str, str]] | None = None,
    ) -> None:
        self._inner = inner
        self._stop_time = stop_time
        self._extra_libs = extra_libs
        self.name = inner.name
        self.binary = inner.binary

    def available(self) -> bool:
        return self._inner.available()

    def env(self, workdir: str | None = None) -> dict[str, str]:
        return self._inner.env(workdir)

    def compile(self, workdir, tbf_sources, extra_sources, top, generics=None):
        self._inner.stage_sources(workdir, tbf_sources, extra_sources, extra_libs=self._extra_libs)
        return []

    def run_cmd(self, workdir, top, generics=None):
        return _adjust_run_argv(
            "forkline",
            self._inner.run_cmd(workdir, top, generics),
            stop_time=self._stop_time,
            wave=_wave_arg("forkline", workdir),
        )


_G_DATA_DIR_GENERIC = re.compile(r"\bg_DATA_DIR\s*:\s*string\b", re.IGNORECASE)
_RUNNER_CFG_GENERIC = re.compile(r"\brunner_cfg\s*:\s*string\b(?![^;)]*:=)", re.IGNORECASE)
_RUNNER_CFG_DEFAULT_GENERIC = re.compile(r"\brunner_cfg\s*:\s*string\s*:=\s*runner_cfg_default\b", re.IGNORECASE)
_TB_PATH_GENERIC = re.compile(r"\btb_path\s*:\s*string\b(?![^;)]*:=)", re.IGNORECASE)


def _find_tb_source_file(sources: list[str], top: str = "") -> Path | None:
    """Locate the VHDL file declaring ``entity <top>`` (else None)."""
    top_name = str(top or "").strip()
    if top_name:
        ent_re = re.compile(rf"\bentity\s+{re.escape(top_name)}\s+is\b", re.IGNORECASE)
        for src in sources:
            path = Path(src)
            if not path.is_file():
                continue
            cleaned = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8", errors="replace"))
            if ent_re.search(cleaned):
                return path
    return None


def _entity_blocks(cleaned_vhdl: str) -> list[str]:
    """Return lowercase/raw entity declaration slices up to their closing ``end``."""
    blocks: list[str] = []
    for m in re.finditer(r"\bentity\s+([A-Za-z_]\w*)\s+is\b", cleaned_vhdl, re.IGNORECASE):
        ent = m.group(1)
        end_m = re.search(rf"\bend\s+(?:entity\s+)?(?:{re.escape(ent)}\b)?\s*;", cleaned_vhdl[m.end():], re.IGNORECASE)
        end_pos = (m.end() + end_m.end()) if end_m else (m.end() + 800)
        blocks.append(cleaned_vhdl[m.start():end_pos])
    return blocks


def _vunit_cfg_escape(value: str) -> str:
    """Escape commas and colons per VUnit runner_cfg string convention."""
    return str(value).replace(",", ",,").replace(":", "::")


def _tb_declares_generic(sources: list[str], generic_name: str) -> bool:
    """True when any resolved source file declares generic ``generic_name``."""
    pat = re.compile(rf"\b{re.escape(generic_name)}\s*:\s*[A-Za-z_]", re.IGNORECASE)
    for src in sources:
        path = Path(src)
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if pat.search(text):
            return True
    return False


def _tb_declares_data_dir(sources: list[str]) -> bool:
    """True when a resolved source file declares the ``g_DATA_DIR`` string generic."""
    for src in sources:
        path = Path(src)
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if _G_DATA_DIR_GENERIC.search(text):
            return True
    return False


def _apply_data_dir(sources: list[str], generics: dict[str, str]) -> dict[str, str]:
    """Inject repo ``lib/tbf/data/`` when the bench declares ``g_DATA_DIR``."""
    if any(k.lower() == "g_data_dir" for k in generics):
        return generics
    if not _tb_declares_data_dir(sources):
        return generics
    data = tbf_lib_dir() / "data"
    updated = dict(generics)
    updated["g_DATA_DIR"] = data.as_posix().rstrip("/") + "/"
    return updated


def _apply_tb_path(
    sources: list[str],
    generics: dict[str, str],
    *,
    top: str = "",
) -> dict[str, str]:
    """Inject ``tb_path`` pointing to the testbench directory when declared without default."""
    if any(k.lower() == "tb_path" for k in generics):
        return generics
    ordered_srcs: list[str] = list(sources)
    tb_file = _find_tb_source_file(sources, top)
    if tb_file is not None:
        ordered_srcs = [str(tb_file), *[s for s in sources if Path(s) != tb_file]]
    for src in ordered_srcs:
        path = Path(src)
        if not path.is_file():
            continue
        cleaned = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8", errors="replace"))
        if any(_TB_PATH_GENERIC.search(blk) for blk in _entity_blocks(cleaned)):
            return {**generics, "tb_path": path.parent.resolve().as_posix().rstrip("/") + "/"}
    return generics


def _apply_runner_cfg(
    sources: list[str],
    generics: dict[str, str],
    *,
    top: str = "",
    workdir: Path | None = None,
) -> dict[str, str]:
    """Inject VUnit ``runner_cfg`` with ``output path`` and ``tb path`` when appropriate."""
    if any(k.lower() == "runner_cfg" for k in generics):
        return generics
    ordered_srcs: list[str] = list(sources)
    tb_file = _find_tb_source_file(sources, top)
    if tb_file is not None:
        ordered_srcs = [str(tb_file), *[s for s in sources if Path(s) != tb_file]]
    for src in ordered_srcs:
        path = Path(src)
        if not path.is_file():
            continue
        text = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8", errors="replace"))
        needs_cfg = bool(_RUNNER_CFG_GENERIC.search(text)) or (
            bool(_RUNNER_CFG_DEFAULT_GENERIC.search(text))
            and bool(re.search(r"\b(?:tb_path|output_path)\s*\(", text, re.IGNORECASE))
        )
        if needs_cfg:
            tb_dir = path.parent.resolve().as_posix().rstrip("/") + "/"
            out_dir = workdir.resolve().as_posix().rstrip("/") + "/" if workdir is not None else "./"
            cfg_val = (
                "active python runner : false"
                f",output path : {_vunit_cfg_escape(out_dir)}"
                f",tb path : {_vunit_cfg_escape(tb_dir)}"
            )
            return {**generics, "runner_cfg": cfg_val}
    return generics


def _sync_run_cfg(
    workdir: Path,
    top: str,
    sources: list[str],
    *,
    flt: str | None = None,
    keep_going: bool = False,
    discover: bool = False,
    force_seed: int | None = None,
) -> Path | None:
    """Write or clear ``tbf_run.cfg`` in ``workdir`` before simulation."""
    cfg_path = workdir / "tbf_run.cfg"
    needs_data_dir = False
    needs_lazy_suite = False
    for src in sources:
        p = Path(src)
        if not p.is_file():
            continue
        txt = p.read_text(encoding="utf-8", errors="replace").lower()
        if "tbf_data_dir" in txt:
            needs_data_dir = True
        if "tbf_pkg" in txt and "tbf_init" not in txt and "tbf_vunit_init" not in txt:
            needs_lazy_suite = True

    active = bool(flt or keep_going or discover or force_seed is not None or needs_data_dir or needs_lazy_suite)
    if not active:
        if cfg_path.exists():
            _move_aside(cfg_path)
        return None

    workdir.mkdir(parents=True, exist_ok=True)
    data_dir = (tbf_lib_dir() / "data").as_posix().rstrip("/") + "/"
    lines = [
        f"suite={top}",
        f"data_dir={data_dir}",
    ]
    if force_seed is not None:
        lines.append(f"force_seed={force_seed}")
    if keep_going:
        lines.append("stop_on_fail=0")
    if flt:
        lines.append(f"filter={flt}")
    if discover:
        lines.append("discover=1")
    text = "\n".join(lines) + "\n"
    tmp = cfg_path.with_name(cfg_path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, cfg_path)
    return cfg_path


def _uses_cosim(sources: list[str]) -> bool:
    for src in sources:
        path = Path(src)
        if not path.is_file():
            continue
        if "tbf_py_pkg" in path.read_text(encoding="utf-8", errors="replace"):
            return True
    return False


def _stream(
    cmd: list[str],
    cwd: Path,
    env: dict[str, str],
    *,
    echo: bool,
    timeout: float | None = None,
) -> tuple[int, str]:
    extra: dict[str, object] = {}
    try:
        from tbf.ckpt import pass_fds_from_env
        fds = pass_fds_from_env(env)
    except Exception:
        fds = ()
    if fds:
        for fd in fds:
            try:
                os.set_inheritable(fd, True)
            except OSError:
                pass
        extra["pass_fds"] = fds
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        **extra,
    )
    chunks: list[str] = []
    assert proc.stdout is not None
    hide_banner = not os.environ.get("TBF_SHOW_BANNER")
    if timeout is None:
        for line in proc.stdout:
            if echo and not (hide_banner and is_vendor_banner(line)):
                sys.stdout.write(line)
            chunks.append(line)
        return proc.wait(), "".join(chunks)

    def _pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            if echo and not (hide_banner and is_vendor_banner(line)):
                sys.stdout.write(line)
            chunks.append(line)

    reader = threading.Thread(target=_pump, daemon=True)
    reader.start()
    timed_out = False
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        try:
            rc = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            rc = 124
    reader.join(timeout=2)
    text = "".join(chunks)
    if timed_out:
        msg = f"tbf: timeout after {timeout:g}s"
        if echo:
            sys.stderr.write(msg + "\n")
        if text and not text.endswith("\n"):
            text += "\n"
        text += msg + "\n"
        return 124, text
    return rc, text


# Questa/vsim prints a ~15-line "// Questa ... Copyright ... SISW" license
# banner on every run. It stays in the log/transcript; it is just not echoed.
_BANNER_RE = re.compile(r"^#\s*//")


def is_vendor_banner(line: str) -> bool:
    return bool(_BANNER_RE.match(line.lstrip()))


def repro_cmd(
    tb: str,
    sim: str,
    generics: list[str],
    sources: list[str],
    *,
    netlist: str | None = None,
    netlist_entity: str | None = None,
) -> str:
    """Copy-pasteable command from the repo root, generics and ``--src`` in given order."""
    parts = ["run", tb, "--sim", sim]
    if netlist:
        parts.extend(["--netlist", netlist])
    if netlist_entity:
        parts.extend(["--netlist-entity", netlist_entity])
    raw_wave = _WAVE_REQUEST.get()
    if raw_wave is not None:
        parts.append("--wave")
        if raw_wave:
            parts.append(raw_wave)
    for item in generics:
        parts.extend(["-g", item])
    for item in sources:
        parts.extend(["--src", item])
    from ._common import format_repro

    return format_repro(parts, pythonpath=tbf_relpath("py"))



NO_SUMMARY_ERROR = "no_summary: simulation ended without tbf_finish (missing tbf_finish?)"

_RUNTIME_MARK_RE = re.compile(r"^(?:#\s*)?(?:--- TEST |TBF (?:TEST|PASS|FAIL|INFO|WARN|NOTE|DISCOVER)\b)")


def _bench_ran_without_summary(log_text: str | None) -> bool:
    """True when the simulator log shows the tbf bench started running."""
    for raw in (log_text or "").splitlines():
        if _RUNTIME_MARK_RE.match(raw.strip()):
            return True
    return False


def merge_runner_keys(
    workdir: Path,
    *,
    sim: str,
    sim_version_text: str,
    wall_ms: int,
    command: str,
    error: str | None = None,
    log_text: str | None = None,
    sources: list[str] | None = None,
    cobertura_info: dict | None = None,
) -> dict:
    """Rewrite ``tbf_summary.json`` with runner keys, preserving VHDL fields.

    A missing or unreadable summary becomes a minimal document so the verdict
    still has a file to point at. ``causal_cone`` and ``x_guard`` already in
    the summary are kept. Missing keys are filled from sidecars or, for
    x_guard, from ``log_text`` / workdir logs.
    """
    path = workdir / "tbf_summary.json"
    data: dict | None = None
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            loaded = None
            error = error or "unreadable tbf_summary.json"
        if isinstance(loaded, dict):
            data = loaded
        elif loaded is not None:
            error = error or "tbf_summary.json is not an object"
    if data is None:
        if _bench_ran_without_summary(log_text):
            # The bench started (it printed tbf test/report lines) but never
            # wrote tbf_summary.json: that is a run-time failure, not a
            # compile/elaborate error. Do not feed the log to the compile parser.
            data = {"totals": None, "error": NO_SUMMARY_ERROR, "reason": "no_summary"}
            error = NO_SUMMARY_ERROR
        else:
            data = {"totals": None, "error": error or "missing tbf_summary.json"}
    elif error and "error" not in data and data.get("totals") is None:
        data["error"] = error
    wave_file, wave_window = _wave_artifact(sim, workdir)
    compile_log_path = workdir / "compile.log"
    data["sim"] = sim
    data["sim_version"] = sim_version_text
    data["wall_ms"] = wall_ms
    data["repro_cmd"] = command
    artifacts: dict[str, object] = {
        "workdir": str(workdir),
        "wave_file": wave_file,
        "wave_window_ns": wave_window,
    }
    if compile_log_path.is_file():
        artifacts["compile_log"] = str(compile_log_path)
    if cobertura_info:
        if cobertura_info.get("cobertura"):
            artifacts["cobertura"] = str(cobertura_info["cobertura"])
        if cobertura_info.get("summary") is not None:
            data["code_coverage"] = cobertura_info["summary"]
    data["artifacts"] = artifacts
    data["runner"] = "tbf-cli"
    attach_fail_events(data, workdir)
    if data.get("totals") is None and data.get("reason") != "no_summary":
        from .compile_diag import parse_compile_output

        raw_compile = ""
        if compile_log_path.is_file():
            try:
                raw_compile = compile_log_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                raw_compile = ""
        if not raw_compile:
            raw_compile = log_text or str(data.get("error") or "")
        if raw_compile.strip():
            report = parse_compile_output(
                raw_compile,
                sim=sim,
                sources=sources,
                search_root=Path.cwd(),
                compile_log=str(compile_log_path) if compile_log_path.is_file() else None,
            )
            if report.diagnostics:
                data["compile_diagnostics"] = report.to_dict()
                if not error:
                    data["error"] = report.summary_line()
    attach_sidecars(data, workdir, log_text)
    netlist_path = workdir / "tbf_netlist.json"
    if netlist_path.is_file() and "netlist" not in data:
        try:
            payload = json.loads(netlist_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = None
        if isinstance(payload, dict):
            data["netlist"] = payload
    text = json.dumps(data, indent=2) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    sig = _file_sig(path)
    if sig is not None:
        _LAST_SUMMARY[str(path)] = (sig, text)
    return data


# tbf_summary.json text this process just wrote, keyed by path with its stat
# signature, so the memo does not reopen a freshly written file (an antivirus
# scan on Windows makes that open cost tens of milliseconds).
_LAST_SUMMARY: dict = {}


def _file_sig(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns if os.name != "nt" else 0)


def _read_summary_doc(workdir: Path):
    """Parsed ``workdir/tbf_summary.json``; raises OSError/ValueError like a read."""
    path = workdir / "tbf_summary.json"
    hit = _LAST_SUMMARY.get(str(path))
    if hit is not None and hit[0] == _file_sig(path):
        return json.loads(hit[1])
    return json.loads(path.read_text(encoding="utf-8"))



def _summary_failures(workdir: Path) -> int:
    return int(read_verdict(workdir).get("failures") or 0)



def _run_plain(
    sim: Sim,
    workdir: Path,
    sources: list[str],
    top: str,
    generics: dict[str, str],
    lib_dir: Path | None,
    *,
    echo: bool,
    elab_dir: Path | None = None,
    extra_libs: list[tuple[str, str]] | None = None,
    extra_lib_dirs: list[tuple[str, Path]] | None = None,
    legacy: bool = False,
    stop_time: str | None = None,
    timeout_s: float | None = None,
) -> tuple[int, str]:
    env = sim.env(str(workdir))
    if elab_dir is not None:
        install_elab(elab_dir, workdir, sim)
        _seed_cover_db(sim, elab_dir, workdir, top)
        _compile_cmds, run = _work_commands(
            sim,
            sources,
            top,
            generics,
            lib_dir,
            workdir=workdir,
            extra_libs=extra_libs,
            extra_lib_dirs=extra_lib_dirs,
            legacy=legacy,
            stop_time=stop_time,
        )
        commands = [run]
    elif lib_dir is None:
        _invalidate_elab_marker(workdir)
        if getattr(sim, "name", None) == "forkline" and not os.environ.get("TBF_FORKLINE_CHECK"):
            sim.stage_sources(str(workdir), default_tbf_sources(), sources, extra_libs=extra_libs)
            commands = [
                _adjust_run_argv(
                    "forkline",
                    sim.run_cmd(str(workdir), top, generics),
                    legacy=legacy,
                    stop_time=stop_time,
                    wave=_wave_arg("forkline", workdir),
                )
            ]
        elif extra_libs or extra_lib_dirs:
            tbf_cmds = _work_tbf_nocache_cmds(sim, default_tbf_sources(), workdir)
            compile_cmds, run = _work_commands(
                sim,
                sources,
                top,
                generics,
                None,
                workdir=workdir,
                extra_libs=extra_libs,
                extra_lib_dirs=extra_lib_dirs,
                legacy=legacy,
                stop_time=stop_time,
            )
            commands = [*tbf_cmds, *compile_cmds, run]
        else:
            commands = list(sim.compile(str(workdir), default_tbf_sources(), sources, top, generics))
            commands.append(
                _adjust_run_argv(
                    getattr(sim, "name", ""),
                    sim.run_cmd(str(workdir), top, generics),
                    legacy=legacy,
                    stop_time=stop_time,
                    wave=_wave_arg(getattr(sim, "name", ""), workdir),
                )
            )
    else:
        _invalidate_elab_marker(workdir)
        clear_local_tbf_lib(workdir, sim)
        compile_cmds, run = _work_commands(
            sim,
            sources,
            top,
            generics,
            lib_dir,
            workdir=workdir,
            extra_libs=extra_libs,
            extra_lib_dirs=extra_lib_dirs,
            legacy=legacy,
            stop_time=stop_time,
        )
        commands = [*compile_cmds, run]
    output: list[str] = []
    for index, cmd in enumerate(commands):
        if index == len(commands) - 1 and getattr(sim, "name", None) == "fork":
            from tbf_cosim.shm import reset_default_hal_shm
            reset_default_hal_shm()
        rc, text = _stream(cmd, workdir, env, echo=echo, timeout=timeout_s)
        output.append(text)
        if rc != 0:
            if index == len(commands) - 1:
                _collect_cover_db(sim, elab_dir, workdir, top)
            is_forkline_compile_err = (
                getattr(sim, "name", None) == "forkline"
                and index == len(commands) - 1
                and "error[E_" in text
            )
            is_crash = is_sim_crash_output(text) or rc == 124
            kind = 2 if (index != len(commands) - 1 or is_forkline_compile_err or is_crash) else 1
            blob = "".join(output)
            if kind == 2:
                _write_compile_log(workdir, blob, cmd)
            return kind, blob
    _collect_cover_db(sim, elab_dir, workdir, top)
    return 0, "".join(output)


def _work_tbf_nocache_cmds(sim: Sim, tbf_srcs: list[str], workdir: Path) -> list[list[str]]:
    binary = sim.binary
    if sim.name == "ghdl":
        return [[binary, "-a", "--std=08", "-frelaxed", "--work=tbf", src] for src in tbf_srcs]
    if sim.name in ("nvc", "fork"):
        return [[binary, "--std=2008", "--work=tbf:tbf", "-a", src] for src in tbf_srcs]
    if sim.name == "questa":
        vlib, vmap, vcom = sim._tool("vlib"), sim._tool("vmap"), sim._tool("vcom")
        cmds: list[list[str]] = []
        if not (workdir / "modelsim.ini").is_file():
            cmds.append([vmap, "-c"])
        cmds += [[vlib, "tbf"], [vmap, "tbf", "tbf"]]
        cmds.extend([vcom, "-2008", "-work", "tbf", src] for src in tbf_srcs)
        return cmds
    return []


def _run_cosim(
    sim: Sim,
    workdir: Path,
    sources: list[str],
    top: str,
    generics: dict[str, str],
    lib_dir: Path | None,
    *,
    echo: bool,
    handlers: list[str] | None = None,
    elab_dir: Path | None = None,
    extra_libs: list[tuple[str, str]] | None = None,
    extra_lib_dirs: list[tuple[str, Path]] | None = None,
    legacy: bool = False,
    stop_time: str | None = None,
) -> tuple[int, str]:
    registry = Registry()
    register_all(registry)
    for path in handlers or []:
        load_handlers(path, registry)
    if elab_dir is not None:
        install_elab(elab_dir, workdir, sim)
        _seed_cover_db(sim, elab_dir, workdir, top)
    else:
        _invalidate_elab_marker(workdir)
        if lib_dir is not None:
            clear_local_tbf_lib(workdir, sim)
    bound: Sim
    if lib_dir is not None:
        bound = _CachedSim(
            sim,
            lib_dir,
            skip_compile=elab_dir is not None,
            extra_libs=extra_libs,
            extra_lib_dirs=extra_lib_dirs,
            legacy=legacy,
            stop_time=stop_time,
        )
        tbf: list[str] | None = []
    elif getattr(sim, "name", None) == "forkline" and not os.environ.get("TBF_FORKLINE_CHECK"):
        bound = _DirectForklineSim(sim, stop_time=stop_time, extra_libs=extra_libs)
        tbf = None
    else:
        bound = sim
        tbf = None
    session = Session(
        bound,
        workdir=str(workdir),
        top=top,
        sources=sources,
        registry=registry,
        generics=generics,
        mode="auto",  # fifo (POSIX fifo / Windows named pipe) unless TBF_COSIM_MODE or --cosim-mode says file
        tbf_sources=tbf,
    )
    result = session.run()
    if echo and result.stdout:
        sys.stdout.write(result.stdout)
        if not result.stdout.endswith("\n"):
            sys.stdout.write("\n")
    if echo and result.stderr:
        sys.stderr.write(result.stderr)
        if not result.stderr.endswith("\n"):
            sys.stderr.write("\n")
    blob = result.stdout + "\n" + result.stderr
    is_forkline_compile_err = getattr(sim, "name", None) == "forkline" and "error[E_" in blob
    if not result.compile_ok or result.timed_out or is_forkline_compile_err or is_sim_crash_output(blob):
        return 2, blob
    failed = (
        result.returncode not in (0, None)
        or bool(result.failures)
        or result.tbf_result_line.startswith("TBF RESULT FAIL")
        or "TBF RESULT FAIL" in blob
    )
    return (1 if failed else 0), blob




def _publish(
    args: argparse.Namespace,
    sim: Sim,
    workdir: Path | None,
    wall_ms: int,
    cache_state: str,
    status: str,
    error: str | None,
    log_text: str | None = None,
    sources: list[str] | None = None,
    cobertura_info: dict | None = None,
) -> None:
    command = repro_cmd(args.tb, args.sim, list(args.generic), list(args.src), netlist=getattr(args, 'netlist', None), netlist_entity=getattr(args, 'netlist_entity', None))
    try:
        version = sim_version(sim)
    except (OSError, RuntimeError):
        version = ""
    data: dict
    if workdir is not None:
        data = merge_runner_keys(
            workdir,
            sim=args.sim,
            sim_version_text=version,
            wall_ms=wall_ms,
            command=command,
            error=error,
            log_text=log_text,
            sources=sources,
            cobertura_info=cobertura_info,
        )
    else:
        data = {
            "sim": args.sim,
            "sim_version": version,
            "wall_ms": wall_ms,
            "repro_cmd": command,
            "artifacts": {"workdir": None, "wave_file": None, "wave_window_ns": None},
            "runner": "tbf-cli",
            "totals": None,
            "error": error or status,
        }
    fmt = getattr(args, "format", "human")
    if fmt == "llm":
        sys.stdout.write(format_llm(data, args.tb))
    elif fmt == "card":
        from .human_fmt import format_card, should_use_color

        raw_log = ""
        if workdir is not None:
            clog = workdir / "compile.log"
            if clog.is_file():
                raw_log = clog.read_text(encoding="utf-8", errors="replace")
        if not raw_log:
            raw_log = log_text or ""
        if not raw_log and workdir is not None:
            for cand in ("sim.log", "run.log"):
                lp = workdir / cand
                if lp.is_file():
                    raw_log = lp.read_text(encoding="utf-8", errors="replace")
                    break
        sys.stdout.write(
            format_card(
                data,
                raw_log=raw_log,
                tb=args.tb,
                sim=args.sim,
                wall_ms=wall_ms,
                cache=cache_state,
                color=should_use_color(),
            )
            + "\n"
        )
    elif fmt == "json":
        sys.stdout.write(json.dumps(data, indent=2) + "\n")
    elif fmt != "junit":
        _verdict(args.tb, args.sim, wall_ms, cache_state, status)
    _emit_junit(args, data, workdir)


def _apply_netlist(
    args: argparse.Namespace,
    sources: list[str],
    generics: dict[str, str],
    workdir: Path,
) -> tuple[list[str], dict[str, str]]:
    """Swap DUT RTL for a cached post-synth netlist when ``--netlist`` is set."""
    backend = getattr(args, "netlist", None)
    if not backend:
        return sources, generics
    if str(backend).strip().lower() == "quartus":
        from tbf.netlist import QUARTUS_GHDL_UNSUPPORTED, quartus_sim_supported

        sim_name = getattr(args, "sim", None)
        if sim_name and not quartus_sim_supported(str(sim_name)):
            print(QUARTUS_GHDL_UNSUPPORTED, file=sys.stderr)
            raise SystemExit(2)
    from tbf.netlist import NetlistError, apply_netlist

    try:
        report = apply_netlist(
            sources,
            backend=backend,
            tb=getattr(args, "tb", None),
            entity=getattr(args, "netlist_entity", None),
            generics=generics,
            bloat_limit=getattr(args, "bloat_limit", None),
            timing=bool(getattr(args, "netlist_timing", False)),
        )
    except NetlistError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    payload = report.to_dict()
    text = json.dumps(payload, indent=2) + "\n"
    sidecar = workdir / "tbf_netlist.json"
    tmp = sidecar.with_name(sidecar.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, sidecar)
    summary = (
        f"tbf: netlist={report.backend} entity={report.entity} "
        f"cache={report.cache} lines={report.bloat.total_lines} "
        f"{report.bloat.compact_line()}"
    )
    print(summary, file=sys.stderr)
    if report.bloat.flagged() and getattr(args, "bloat_fail", False):
        print(
            f"tbf: bloat linter failed (limit {report.bloat.limit}): "
            + ", ".join(f"{hit.entity}={hit.lines}" for hit in report.bloat.hits),
            file=sys.stderr,
        )
        raise SystemExit(2)
    return report.sources, generics


def _split_vunit_compat_sources(
    sources: list[str],
) -> tuple[list[str], list[tuple[str, str]]]:
    """Pull ``vunit_compat`` sources out of ``work`` and into library ``vunit_lib``.

    ``tbf run --src`` otherwise analyses every file into ``work``. The reverse
    shim is library ``vunit_lib`` (``context vunit_lib.vunit_context``). A path
    component named ``vunit_compat`` selects that library. Package files are
    analysed before the context.
    """
    work: list[str] = []
    compat: list[Path] = []
    for item in sources:
        path = Path(item)
        if any(part.lower() == "vunit_compat" for part in path.parts):
            compat.append(path)
        else:
            work.append(item)

    # Auto-inject bundled vunit_compat shim when a bench uses `library vunit_lib`
    # and no explicit vunit_compat sources were passed.
    if not compat and work:
        uses_vunit = False
        for item in work:
            p = Path(item)
            if p.is_file():
                try:
                    txt = p.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if re.search(
                    r"\blibrary\s+[^;]*\bvunit_lib\b[^;]*;",
                    re.sub(r"--[^\n]*", "", txt),
                    re.IGNORECASE,
                ):
                    uses_vunit = True
                    break
        if uses_vunit:
            shim_dir = tbf_lib_dir() / "adapters" / "vunit_compat"
            if shim_dir.is_dir():
                compat = sorted(shim_dir.glob("*.vhd"))

    def rank(path: Path) -> tuple[int, str]:
        name = path.name.lower()
        if "context" in name:
            return (5, name)
        if name.startswith("run_"):
            return (0, name)
        if name.startswith("com_"):
            return (2, name)
        if name.startswith(("axi_", "bus_master_", "memory_")):
            return (3, name)
        if name.startswith("vc_entities"):
            return (4, name)
        return (1, name)

    extra = [("vunit_lib", str(path)) for path in sorted(compat, key=rank)]
    return work, extra


def _prepare_bench_workdir(args: argparse.Namespace, target_wd: Path) -> None:
    """Create ``target_wd`` and apply per-bench ``mkdir`` and ``stage_files`` entries."""
    target_wd.mkdir(parents=True, exist_ok=True)
    ctx = getattr(args, "_bench_workdir_ctx", None)
    if not (isinstance(ctx, tuple) and len(ctx) == 3):
        return
    bench_cfg, ws_root, tb_dir = ctx
    if bench_cfg is None:
        return
    for raw_dir in bench_cfg.mkdir:
        expanded = interpolate_vars(raw_dir, root=ws_root, tb_dir=tb_dir, workdir=target_wd)
        if not expanded:
            continue
        target_dir = Path(expanded) if Path(expanded).is_absolute() else (target_wd / expanded)
        target_dir.mkdir(parents=True, exist_ok=True)
    for raw_stage in bench_cfg.stage_files:
        expanded = interpolate_vars(raw_stage, root=ws_root, tb_dir=tb_dir, workdir=target_wd)
        if not expanded:
            continue
        src_stage = Path(expanded) if Path(expanded).is_absolute() else (ws_root / expanded)
        if src_stage.is_file():
            dst_stage = target_wd / src_stage.name
            if not dst_stage.exists() or dst_stage.stat().st_mtime < src_stage.stat().st_mtime:
                shutil.copy2(src_stage, dst_stage)


def _prepare_run(args: argparse.Namespace) -> tuple[Sim, list[str], dict[str, str], Path, str, Path | None, int]:
    """Resolve the simulator, sources, and cached library once for this invocation."""
    started = time.perf_counter()
    try:
        sim = get_sim(args.sim)
    except KeyError:
        print(f"unknown simulator {args.sim!r}", file=sys.stderr)
        raise SystemExit(2) from None
    if args.sim not in ("ghdl", "nvc", "fork", "questa", "forkline"):
        print(f"simulator {args.sim!r} is not supported by tbf run", file=sys.stderr)
        raise SystemExit(2)
    if not sim.available():
        if args.sim == "forkline":
            print(FORKLINE_MISSING, file=sys.stderr)
        else:
            print(f"simulator {args.sim} is not available ({sim.binary})", file=sys.stderr)
        raise SystemExit(2)
    want_cover_flag = bool(getattr(args, "cover", False))
    want_cover_spec = getattr(args, "cover_spec", None)
    want_cobertura = getattr(args, "cobertura", None)
    if args.sim == "forkline":
        blocked = []
        if want_cover_spec:
            blocked.append("--cover-spec")
        if getattr(args, "netlist", None):
            blocked.append("--netlist")
        if blocked:
            print(
                "tbf: " + " ".join(blocked) + " is not supported on the forkline candidate",
                file=sys.stderr,
            )
            raise SystemExit(2)
    if want_cover_flag or want_cover_spec or want_cobertura:
        if args.sim in ("nvc", "fork"):
            args.cover = True
            sim.cover = "statement,branch,toggle"
            if want_cover_spec:
                spec_path = Path(want_cover_spec).resolve()
                if not spec_path.is_file():
                    print(f"tbf: missing --cover-spec file: {spec_path}", file=sys.stderr)
                    raise SystemExit(2)
                sim.cover_spec = str(spec_path)
        elif args.sim == "forkline":
            args.cover = True
        else:
            print("tbf: --cover is only supported on nvc, fork, and forkline", file=sys.stderr)
            raise SystemExit(2)
    accel = getattr(args, "accel", None) or os.environ.get("TBF_ACCEL", "auto")
    kind, warn = resolve_hal_kind(args.sim, accel, sim.binary)
    set_hal_kind(kind)
    if warn:
        print(warn, file=sys.stderr)
    extra_libs: list[tuple[str, str]] = []
    if args.src:
        sources = [str(Path(item).resolve()) for item in args.src]
        tb_str = str(args.tb or "")
        if tb_str.lower().endswith((".vhd", ".vhdl")) or "/" in tb_str or "\\" in tb_str:
            p_tb = Path(tb_str)
            args.tb = (entity_in_file(p_tb) if p_tb.is_file() else None) or p_tb.stem
        sources, extra_libs = _split_vunit_compat_sources(sources)
    else:
        start_cwd = getattr(args, "_start_cwd", None)
        dag = tb_dag(args.tb, start_cwd=start_cwd)
        args.tb = dag.top
        sources, vunit_libs = _split_vunit_compat_sources(dag.work_sources)
        extra_libs = list(dag.lib_sources)
        seen_libs = set(extra_libs)
        for item in vunit_libs:
            if item not in seen_libs:
                seen_libs.add(item)
                extra_libs.append(item)
    args._extra_libs = extra_libs
    missing = [item for item in sources if not Path(item).is_file()]
    missing.extend(src for _lib, src in extra_libs if not Path(src).is_file())
    workdir = Path(args.workdir).resolve() if args.workdir else repo_root() / "build" / "tbf-run" / args.sim / args.tb
    if args.sim == "forkline" and getattr(args, "cover", False):
        sim.cov_out = f"{args.tb}.fcov.json"
    if args.sim == "forkline":
        woe_env = os.environ.get("TBF_FORKLINE_WAVE_ON_ERROR", "").strip()
        if woe_env:
            sim.wave_on_error = woe_env
    if missing:
        print("missing testbench source: " + ", ".join(missing), file=sys.stderr)
        if not args.src:
            from .ux import suggest_testbenches

            sugg = suggest_testbenches(str(args.tb or ""), start_cwd=getattr(args, "_start_cwd", None))
            if sugg:
                print(
                    f"tbf: did you mean: {', '.join(sugg)}? (run 'tbf run --list' to see available benches)",
                    file=sys.stderr,
                )
        wall_ms = int((time.perf_counter() - started) * 1000)
        _publish(args, sim, None, wall_ms, "off", "FAIL", "missing testbench source")
        raise SystemExit(2)
    args._is_legacy = is_legacy_bench(
        [*sources, *(src for _lib, src in extra_libs)],
        explicit=bool(getattr(args, "legacy", False)),
    )
    ws_cfg = load_workspace_config(getattr(args, "_start_cwd", None))
    bench_cfg = ws_cfg.bench_config(args.tb)
    args._ws_root = ws_cfg.root
    args._stop_time = (
        getattr(args, "stop_time", None)
        or (bench_cfg.stop_time if bench_cfg and bench_cfg.stop_time else None)
        or ws_cfg.stop_time
    )
    yaml_allow = bench_cfg.allow_assert if (bench_cfg and bench_cfg.allow_assert is not None) else ws_cfg.allow_assert
    args._allow_assert = allow_assert_requested(
        flag=bool(getattr(args, "allow_assert", False)),
        yaml_value=bool(yaml_allow),
    )
    _execute._allow_assert = args._allow_assert  # type: ignore[attr-defined]
    if not getattr(args, "isolate_tests", False) and bench_cfg and bench_cfg.isolate_tests is True:
        args.isolate_tests = True
    cli_timeout = getattr(args, "timeout", None)
    if cli_timeout is not None:
        args._timeout_s = float(cli_timeout)
    elif bench_cfg and bench_cfg.timeout_s is not None:
        args._timeout_s = float(bench_cfg.timeout_s)
    elif ws_cfg.timeout_s is not None:
        args._timeout_s = float(ws_cfg.timeout_s)
    else:
        args._timeout_s = None

    tb_file = _find_tb_source_file(sources, args.tb)
    tb_dir = tb_file.parent.resolve() if tb_file is not None else ws_cfg.root
    merged_generics: dict[str, str] = {}
    if bench_cfg and bench_cfg.generics:
        for gk, gv in bench_cfg.generics.items():
            merged_generics[gk] = interpolate_vars(
                gv, root=ws_cfg.root, tb_dir=tb_dir, workdir=workdir
            )
    merged_generics.update(_generics(args.generic))
    generics = _apply_runner_cfg(
        sources,
        _apply_tb_path(sources, _apply_data_dir(sources, merged_generics), top=args.tb),
        top=args.tb,
        workdir=workdir,
    )
    args._bench_workdir_ctx = (bench_cfg, ws_cfg.root, tb_dir) if bench_cfg else None
    _prepare_bench_workdir(args, workdir)

    extra_lib_dirs: list[tuple[str, Path]] = []
    if uses_osvvm([*sources, *(s for _l, s in extra_libs)]) and not any(
        ln.lower() == "osvvm" for ln, _s in extra_libs
    ):
        osvvm_dir = find_osvvm_dir(ws_cfg, start_cwd=getattr(args, "_start_cwd", None))
        if osvvm_dir is not None:
            ov_srcs = [str(p) for p in osvvm_sources(osvvm_dir)]
            if ov_srcs:
                if args.sim != "forkline" and not getattr(args, "no_cache", False):
                    try:
                        ov_dir = ensure_ext_lib(sim, repo_root(), "osvvm", ov_srcs)
                        extra_lib_dirs.append(("osvvm", ov_dir))
                    except (OSError, RuntimeError, CompileCacheError) as exc:
                        print(f"tbf osvvm cache: {exc}", file=sys.stderr)
                        wall_ms = int((time.perf_counter() - started) * 1000)
                        _publish(args, sim, workdir, wall_ms, "off", "FAIL", _clip(f"tbf osvvm cache: {exc}"))
                        raise SystemExit(2) from exc
                else:
                    for ov_src in ov_srcs:
                        extra_libs.append(("osvvm", ov_src))
        else:
            print(
                "tbf: hint: OSVVM library not found; set TBF_OSVVM_DIR, add 'osvvm:' to .tbf.yaml, or install vunit_hdl",
                file=sys.stderr,
            )
    args._extra_lib_dirs = extra_lib_dirs

    if not (
        getattr(args, "seeds", None)
        or getattr(args, "list_tests", False)
        or getattr(args, "isolate_tests", False)
    ):
        _sync_run_cfg(
            workdir,
            args.tb,
            sources,
            flt=getattr(args, "filter", None),
            keep_going=bool(getattr(args, "keep_going", False)),
        )
    sources, generics = _apply_netlist(args, sources, generics, workdir)
    cache_state = "off"
    lib_dir: Path | None = None
    # The forkline candidate resolves library tbf via --lib, not the analysed cache.
    if args.sim != "forkline" and not args.no_cache:
        dest_key = repo_root() / "build" / "tbf-cache" / args.sim / lib_key(sim)[:16]
        cache_state = "hit" if (dest_key / ".ok").is_file() else "miss"
        try:
            lib_dir = ensure_lib(sim, repo_root())
        except (OSError, RuntimeError) as exc:
            print(f"tbf cache: {exc}", file=sys.stderr)
            wall_ms = int((time.perf_counter() - started) * 1000)
            _publish(args, sim, workdir, wall_ms, cache_state, "FAIL", _clip(f"tbf cache: {exc}"))
            raise SystemExit(2) from exc
    return sim, sources, generics, workdir, cache_state, lib_dir, started


_RUN_SIDECARS = ("tbf_summary.json", "tbf_cone.json", "tbf_xguard.json", "tbf_events.jsonl", "compile.log")


def _write_compile_log(workdir: Path, text: str, cmd: list[str] | None = None) -> Path:
    """Persist full untruncated compiler/elaboration output to ``<workdir>/compile.log``."""
    workdir.mkdir(parents=True, exist_ok=True)
    log_path = workdir / "compile.log"
    header = f"# cmd: {shlex.join(cmd)}\n" if cmd else ""
    body = text if (not text or text.endswith("\n")) else (text + "\n")
    log_path.write_text(header + body, encoding="utf-8", errors="replace")
    return log_path


def _invalidate_elab_marker(workdir: Path) -> None:
    """Drop a stale ``.elab-key`` when this workdir is elaborated in place."""
    _move_aside(workdir / ".elab-key")


def _clear_run_sidecars(workdir: Path) -> None:
    """Move aside leftover run JSON so a crash cannot inherit a prior PASS."""
    for name in _RUN_SIDECARS:
        _move_aside(workdir / name)


def _execute(
    sim: Sim,
    workdir: Path,
    sources: list[str],
    top: str,
    generics: dict[str, str],
    lib_dir: Path | None,
    *,
    echo: bool,
    handlers: list[str] | None = None,
    cache_root: Path | None = None,
    extra_libs: list[tuple[str, str]] | None = None,
    extra_lib_dirs: list[tuple[str, Path]] | None = None,
    legacy: bool = False,
    stop_time: str | None = None,
    timeout_s: float | None = None,
) -> tuple[int, str, int, str]:
    """Run one testbench. Returns ``(rc, output, wall_ms, cache_state)``."""
    started = time.perf_counter()
    workdir.mkdir(parents=True, exist_ok=True)
    _prepare_wave_dir(getattr(sim, "name", ""), workdir)
    _clear_run_sidecars(workdir)
    cache_state = "off"
    elab_dir: Path | None = None
    if cache_root is not None and lib_dir is not None:
        def _cmds(wd: Path) -> list[list[str]]:
            compile_cmds, _run = _work_commands(
                sim,
                sources,
                top,
                generics,
                lib_dir,
                workdir=wd,
                extra_libs=extra_libs,
                extra_lib_dirs=extra_lib_dirs,
                legacy=legacy,
                stop_time=stop_time,
            )
            return compile_cmds

        try:
            elab_dir, hit = ensure_elab(
                sim,
                cache_root,
                sources,
                top,
                generics,
                lib_dir,
                _cmds,
                extra_libs=extra_libs,
                extra_lib_dirs=extra_lib_dirs,
            )
        except CompileCacheError as exc:
            output = str(exc)
            _write_compile_log(workdir, exc.detail, exc.cmd)
            wall_ms = int((time.perf_counter() - started) * 1000)
            return 2, output, wall_ms, "miss"
        except (OSError, RuntimeError) as exc:
            output = str(exc)
            _write_compile_log(workdir, output)
            wall_ms = int((time.perf_counter() - started) * 1000)
            return 2, output, wall_ms, "miss"
        cache_state = "hit" if hit else "miss"
    if _uses_cosim(sources):
        def runner(*args, **kwargs):
            return _run_cosim(
                *args,
                **kwargs,
                handlers=handlers,
                elab_dir=elab_dir,
                extra_libs=extra_libs,
                extra_lib_dirs=extra_lib_dirs,
                legacy=legacy,
                stop_time=stop_time,
            )
    else:
        def runner(*args, **kwargs):
            return _run_plain(
                *args,
                **kwargs,
                elab_dir=elab_dir,
                extra_libs=extra_libs,
                extra_lib_dirs=extra_lib_dirs,
                legacy=legacy,
                stop_time=stop_time,
                timeout_s=timeout_s,
            )
    try:
        rc, output = runner(sim, workdir, sources, top, generics, lib_dir, echo=echo)
    except OSError as exc:
        output = str(exc)
        rc = 2
    if rc == 2 and not (workdir / "compile.log").is_file() and output:
        _write_compile_log(workdir, output)
    if legacy and rc != 2 and not (workdir / "tbf_summary.json").is_file():
        rc, _legacy_sum = write_legacy_summary(workdir, top, output, rc, stop_time=stop_time)
        if _legacy_sum.get("warning"):
            print(f"tbf: warning: {_legacy_sum['warning']}", file=sys.stderr)
    if rc != 2:
        rc, output = apply_foreign_asserts(
            workdir,
            output,
            rc,
            legacy=legacy,
            allow_assert=bool(getattr(_execute, "_allow_assert", False)),
        )
    summary_missing = not (workdir / "tbf_summary.json").is_file()
    failed = rc != 0 or _summary_failures(workdir) > 0 or "TBF RESULT FAIL" in output or summary_missing
    if rc == 2:
        failed = True
    elif failed and rc == 0:
        rc = 1
    elif summary_missing and rc == 0:
        rc = 1
    wall_ms = int((time.perf_counter() - started) * 1000)
    return rc, output, wall_ms, cache_state


def _outcome(rc: int, workdir: Path, output: str) -> str:
    """``pass``, ``fail`` (TBF failure), or ``error`` (tool / missing summary)."""
    summary = workdir / "tbf_summary.json"
    if rc == 2 or not summary.is_file():
        return "error"
    try:
        data = json.loads(summary.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "error"
    if not isinstance(data, dict):
        return "error"
    totals = data.get("totals")
    failures = _summary_failures(workdir)
    tbf_fail = failures > 0 or "TBF RESULT FAIL" in output or bool(data.get("error"))
    if isinstance(totals, dict) and failures == 0 and rc == 0 and not tbf_fail:
        return "pass"
    if rc == 0 and failures == 0 and not tbf_fail and totals is None:
        return "error"
    if tbf_fail or rc == 1:
        return "fail"
    if rc == 0:
        return "pass"
    return "error"


def _record(
    args: argparse.Namespace,
    sim: Sim,
    workdir: Path,
    wall_ms: int,
    generics: list[str],
    rc: int,
    output: str,
) -> dict:
    command = repro_cmd(args.tb, args.sim, generics, list(args.src), netlist=getattr(args, 'netlist', None), netlist_entity=getattr(args, 'netlist_entity', None))
    try:
        version = sim_version(sim)
    except (OSError, RuntimeError):
        version = ""
    summary_missing = not (workdir / "tbf_summary.json").is_file()
    error = _short_reason(rc, output) if summary_missing or rc == 2 else None
    return merge_runner_keys(
        workdir,
        sim=args.sim,
        sim_version_text=version,
        wall_ms=wall_ms,
        command=command,
        error=error,
        log_text=output,
    )


def _seed_generics(base: dict[str, str], name: str, seed: int) -> dict[str, str]:
    updated = dict(base)
    updated[name] = str(seed)
    return updated


def _generic_list(base_items: list[str], name: str, value: str) -> list[str]:
    kept = []
    for item in base_items:
        key = item.split("=", 1)[0]
        if key != name:
            kept.append(item)
    kept.append(f"{name}={value}")
    return kept


def _write_seeds(path: Path, rows: list[dict]) -> None:
    payload = {"seeds": rows}
    text = json.dumps(payload, indent=2) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _run_seeds(
    args: argparse.Namespace,
    sim: Sim,
    sources: list[str],
    generics: dict[str, str],
    base: Path,
    lib_dir: Path | None,
    seeds: list[int],
) -> tuple[int, str | None]:
    jobs = args.jobs if args.jobs is not None else _default_jobs()
    if jobs < 1:
        print(f"-j must be >= 1, got {jobs}", file=sys.stderr)
        return 2, None
    jobs = cap_jobs(args.sim, jobs)
    name = args.seed_generic
    has_seed_gen = _tb_declares_generic(sources, name)
    extra_libs = getattr(args, "_extra_libs", None)
    extra_lib_dirs = getattr(args, "_extra_lib_dirs", None)
    legacy = bool(getattr(args, "_is_legacy", False))
    stop_time = getattr(args, "_stop_time", None)
    timeout_s = getattr(args, "_timeout_s", None)
    cache_root = None if getattr(args, "no_cache", False) else repo_root()
    echo = False
    try:
        sim_version(sim)
    except (OSError, RuntimeError):
        pass

    # Pre-build the shared elaboration once when the bench uses tbf_run.cfg seeds
    # (no per-seed generic change), so parallel workers never race to elaborate.
    if not has_seed_gen and cache_root is not None and lib_dir is not None:
        def _pre_cmds(wd: Path) -> list[list[str]]:
            compile_cmds, _run = _work_commands(
                sim,
                sources,
                args.tb,
                generics,
                lib_dir,
                workdir=wd,
                extra_libs=extra_libs,
                extra_lib_dirs=extra_lib_dirs,
                legacy=legacy,
                stop_time=stop_time,
            )
            return compile_cmds

        try:
            ensure_elab(
                sim,
                cache_root,
                sources,
                args.tb,
                generics,
                lib_dir,
                _pre_cmds,
                extra_libs=extra_libs,
                extra_lib_dirs=extra_lib_dirs,
            )
        except (OSError, RuntimeError):
            pass

    def _one(seed: int) -> dict:
        workdir = base / f"seed_{seed}"
        gens = _seed_generics(generics, name, seed) if has_seed_gen else dict(generics)
        listed = _generic_list(list(args.generic), name, str(seed)) if has_seed_gen else list(args.generic)
        _sync_run_cfg(
            workdir,
            args.tb,
            sources,
            flt=getattr(args, "filter", None),
            keep_going=bool(getattr(args, "keep_going", False)),
            force_seed=seed,
        )
        rc, output, wall_ms, _cs = _execute(
            sim,
            workdir,
            sources,
            args.tb,
            gens,
            lib_dir,
            echo=echo,
            handlers=getattr(args, "handlers", None),
            cache_root=cache_root,
            extra_libs=extra_libs,
            extra_lib_dirs=extra_lib_dirs,
            legacy=legacy,
            stop_time=stop_time,
            timeout_s=timeout_s,
        )
        _record(args, sim, workdir, wall_ms, listed, rc, output)
        repro = repro_cmd(
            args.tb,
            args.sim,
            listed,
            list(args.src),
            netlist=getattr(args, "netlist", None),
            netlist_entity=getattr(args, "netlist_entity", None),
        )
        if not has_seed_gen:
            repro += f" --seeds {seed}"
        kind = _outcome(rc, workdir, output)
        verdict = "PASS" if kind == "pass" else "FAIL"
        return {
            "seed": seed,
            "verdict": verdict,
            "kind": kind,
            "wall_ms": wall_ms,
            "workdir": str(workdir),
            "repro_cmd": repro,
            "rc": rc,
        }

    workers = min(jobs, len(seeds))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(_one, seeds))
    _write_seeds(base / "seeds.json", [
        {
            "seed": row["seed"],
            "verdict": row["verdict"],
            "wall_ms": row["wall_ms"],
            "workdir": row["workdir"],
            "repro_cmd": row["repro_cmd"],
        }
        for row in rows
    ])
    fmt = getattr(args, "format", "human")
    if fmt == "json":
        sys.stdout.write((base / "seeds.json").read_text(encoding="utf-8"))
    elif fmt != "junit":
        for row in rows:
            if fmt == "llm" and row["verdict"] == "PASS":
                continue
            print(f"seed={row['seed']} {row['verdict']} wall_ms={row['wall_ms']}")
    passed = sum(1 for row in rows if row["verdict"] == "PASS")
    status = "PASS" if passed == len(rows) else "FAIL"
    total = f"tbf: seeds {passed}/{len(rows)} {status} {args.tb} sim={args.sim}"
    if fmt not in ("json", "junit"):
        print(total)
    first = next((row for row in rows if row["verdict"] != "PASS"), None)
    if first is not None and fmt not in ("json", "junit"):
        print(f"repro: {first['repro_cmd']}")
    _emit_junit_dirs(
        args,
        [Path(row["workdir"]) for row in rows],
        [f"{args.tb}/seed_{row['seed']}" for row in rows],
    )
    if any(row["kind"] == "error" for row in rows) and passed != len(rows):
        if not any(row["kind"] == "fail" for row in rows):
            return 2, first["repro_cmd"] if first else None
    if passed != len(rows):
        return 1, first["repro_cmd"] if first else None
    return 0, None


_STATIC_SUBTEST_RE = re.compile(r'\btbf_(?:run|test)\s*\(\s*"([^"]+)"', re.IGNORECASE)
_DISCOVER_LINE_RE = re.compile(r"^(?:#\s*)?TBF DISCOVER (\S.*?\S|\S)\s*$")


def warn_duplicate_runs(names: list[str], tb: str) -> list[str]:
    """Print one stderr warning per test name that appears more than once."""
    dups: list[str] = []
    for name in names:
        if names.count(name) > 1 and name not in dups:
            dups.append(name)
    for name in dups:
        print(
            f"tbf: warning: duplicate test name '{name}' in {tb} "
            f"({names.count(name)} tbf_run/tbf_test calls); -k and {tb}::{name} select all of them",
            file=sys.stderr,
        )
    return dups


def _discover_subtests(
    args: argparse.Namespace,
    sim: Sim,
    sources: list[str],
    generics: dict[str, str],
    base: Path,
    lib_dir: Path | None,
) -> tuple[list[str], str]:
    """Return ``(test_names, mode)`` where ``mode`` is ``dynamic`` or ``static``."""
    disc_dir = base / "_discover"
    _prepare_bench_workdir(args, disc_dir)
    _sync_run_cfg(disc_dir, args.tb, sources, discover=True)
    rc, output, _wall, _cs = _execute(
        sim,
        disc_dir,
        sources,
        args.tb,
        generics,
        lib_dir,
        echo=False,
        handlers=getattr(args, "handlers", None),
        cache_root=None if getattr(args, "no_cache", False) else repo_root(),
        extra_libs=getattr(args, "_extra_libs", None),
        extra_lib_dirs=getattr(args, "_extra_lib_dirs", None),
        legacy=bool(getattr(args, "_is_legacy", False)),
        stop_time=getattr(args, "_stop_time", None),
        timeout_s=getattr(args, "_timeout_s", None),
    )
    dynamic: list[str] = []
    seen_dyn: list[str] = []
    for line in output.splitlines():
        m = _DISCOVER_LINE_RE.match(line)
        if m:
            name = m.group(1)
            seen_dyn.append(name)
            if name not in dynamic:
                dynamic.append(name)
    if dynamic:
        warn_duplicate_runs(seen_dyn, args.tb)
        return dynamic, "dynamic"
    # Fallback: static scan of tbf_run("...") / tbf_test("...") calls in sources
    static: list[str] = []
    seen_static: list[str] = []
    for src in sources:
        p = Path(src)
        if not p.is_file():
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        for m in _STATIC_SUBTEST_RE.finditer(txt):
            if m.group(0).lower().startswith("tbf_run"):
                seen_static.append(m.group(1))
            if m.group(1) not in static:
                static.append(m.group(1))
    warn_duplicate_runs(seen_static, args.tb)
    if rc == 2 and not static:
        raise RuntimeError(_short_reason(rc, output))
    return static, "static"


def _filter_subtest_names(names: list[str], flt: str | None) -> list[str]:
    if not flt:
        return names
    import fnmatch

    pats = [p.strip() for p in flt.split(",") if p.strip()]
    if not pats:
        return names
    return [n for n in names if any(fnmatch.fnmatchcase(n, p) for p in pats)]


def _run_isolated_tests(
    args: argparse.Namespace,
    sim: Sim,
    sources: list[str],
    generics: dict[str, str],
    base: Path,
    lib_dir: Path | None,
) -> int:
    """Discover ``tbf_run()`` sub-tests, elaborate once, and run each in parallel."""
    try:
        names, mode = _discover_subtests(args, sim, sources, generics, base, lib_dir)
    except RuntimeError as exc:
        print(f"tbf: sub-test discovery failed: {exc}", file=sys.stderr)
        return 2
    selected = _filter_subtest_names(names, getattr(args, "filter", None))
    if not selected:
        print(f"tbf: no sub-tests matched in {args.tb}", file=sys.stderr)
        return 1
    if mode != "dynamic":
        print(
            f"tbf: {args.tb} uses sequential tbf_test() rather than if tbf_run(); running full bench",
            file=sys.stderr,
        )
        return -1

    jobs = args.jobs if args.jobs is not None else _default_jobs()
    jobs = cap_jobs(args.sim, max(1, jobs))
    extra_libs = getattr(args, "_extra_libs", None)
    extra_lib_dirs = getattr(args, "_extra_lib_dirs", None)
    legacy = bool(getattr(args, "_is_legacy", False))
    stop_time = getattr(args, "_stop_time", None)
    timeout_s = getattr(args, "_timeout_s", None)
    cache_root = None if getattr(args, "no_cache", False) else repo_root()
    memo_on = False
    if _memo_enabled(args):
        why = _memo_ineligible(args, allow_isolate=True)
        if why:
            print(f"tbf memo: off for {why}", file=sys.stderr)
        else:
            memo_on = True
    memo_lock = threading.Lock()
    memo_state = {"uncertain": False}

    def _one_test(test_name: str) -> dict:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", test_name)
        wd = base / f"test_{safe}"
        _prepare_bench_workdir(args, wd)
        _sync_run_cfg(
            wd,
            args.tb,
            sources,
            flt=test_name,
            keep_going=bool(getattr(args, "keep_going", False)),
        )
        repro = repro_cmd(
            f"{args.tb}::{test_name}",
            args.sim,
            list(args.generic),
            list(args.src),
            netlist=getattr(args, "netlist", None),
            netlist_entity=getattr(args, "netlist_entity", None),
        )
        memo_box = None
        if memo_on and not memo_state["uncertain"]:
            from . import memo as _memo

            try:
                hit_at = time.perf_counter()
                with memo_lock:
                    since_ns = time.time_ns()
                    pk, static = _memo_static(
                        args, sim, sources, generics, wd, lib_dir, test_name=test_name
                    )
                    rec, reason = _memo.find_hit(
                        _memo.load_records(repo_root(), args.sim, pk), static, repo_root()
                    )
                if rec is not None:
                    wall_ms = _memo_restore_isolated(wd, rec, hit_at)
                    stored = rec.get("verdict") or {}
                    status = stored.get("status") or "FAIL"
                    verdict = "PASS" if status == "PASS" else "FAIL"
                    print(f"tbf memo: cache=memo {test_name}", file=sys.stderr)
                    return {
                        "test": test_name,
                        "verdict": verdict,
                        "kind": "pass" if verdict == "PASS" else "fail",
                        "wall_ms": wall_ms,
                        "workdir": str(wd),
                        "repro_cmd": repro,
                        "rc": int(stored.get("rc", 0 if verdict == "PASS" else 1)),
                        "cache": "memo",
                    }
                if getattr(args, "format", "human") == "human":
                    print(f"tbf memo: miss ({test_name}: {reason})", file=sys.stderr)
                memo_box = (pk, static, since_ns)
            except _memo.MemoUncertain as exc:
                with memo_lock:
                    if not memo_state["uncertain"]:
                        memo_state["uncertain"] = True
                        print(f"tbf memo: uncertain ({exc}); running", file=sys.stderr)
                memo_box = None
            except (OSError, ValueError) as exc:
                print(f"tbf memo: uncertain ({exc}); running", file=sys.stderr)
                memo_box = None
        rc, output, wall_ms, _cs = _execute(
            sim,
            wd,
            sources,
            args.tb,
            generics,
            lib_dir,
            echo=False,
            handlers=getattr(args, "handlers", None),
            cache_root=cache_root,
            extra_libs=extra_libs,
            extra_lib_dirs=extra_lib_dirs,
            legacy=legacy,
            stop_time=stop_time,
            timeout_s=timeout_s,
        )
        _record(args, sim, wd, wall_ms, list(args.generic), rc, output)
        kind = _outcome(rc, wd, output)
        verdict = "PASS" if kind == "pass" else "FAIL"
        if memo_box is not None:
            pk, static, since_ns = memo_box
            summary_missing = not (wd / "tbf_summary.json").is_file()
            final = rc if rc != 0 else (0 if verdict == "PASS" else 1)
            with memo_lock:
                _memo_save(
                    args,
                    sources,
                    pk,
                    static,
                    final,
                    verdict,
                    output,
                    wd,
                    wall_ms,
                    since_ns,
                    bench_verdict=not summary_missing,
                )
        return {
            "test": test_name,
            "verdict": verdict,
            "kind": kind,
            "wall_ms": wall_ms,
            "workdir": str(wd),
            "repro_cmd": repro,
            "rc": rc,
        }

    workers = min(jobs, len(selected))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(_one_test, selected))

    passed = sum(1 for r in rows if r["verdict"] == "PASS")
    status = "PASS" if passed == len(rows) else "FAIL"
    payload = {
        "tb": args.tb,
        "sim": args.sim,
        "status": status,
        "passed": passed,
        "total": len(rows),
        "tests": [
            {
                "test": r["test"],
                "verdict": r["verdict"],
                "wall_ms": r["wall_ms"],
                "workdir": r["workdir"],
                "repro_cmd": r["repro_cmd"],
            }
            for r in rows
        ],
    }
    dest = base / "isolated_tests.json"
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, dest)

    fmt = getattr(args, "format", "human")
    if fmt == "json":
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    elif fmt != "junit":
        for r in rows:
            if fmt == "llm" and r["verdict"] == "PASS":
                continue
            cached = " cache=memo" if r.get("cache") == "memo" else ""
            print(f"test={r['test']} {r['verdict']} wall_ms={r['wall_ms']}{cached}")
        print(f"tbf: isolated {passed}/{len(rows)} {status} {args.tb} sim={args.sim}")
        first_fail = next((r for r in rows if r["verdict"] != "PASS"), None)
        if first_fail is not None:
            print(f"repro: {first_fail['repro_cmd']}")
    _emit_junit_dirs(
        args,
        [Path(r["workdir"]) for r in rows],
        [f"{args.tb}.{r['test']}" for r in rows],
    )
    return 0 if passed == len(rows) else 1


def _fault_checks(
    args: argparse.Namespace,
    sim: Sim,
    sources: list[str],
    generics: dict[str, str],
    base: Path,
    lib_dir: Path | None,
) -> int:
    checks = list(getattr(args, "fault_check", None) or [])
    if not checks:
        return 0
    for index, item in enumerate(checks):
        if "=" not in item:
            print(f"generic must be NAME=VALUE, got {item!r}", file=sys.stderr)
            return 2
        name, value = item.split("=", 1)
        gens = dict(generics)
        gens[name] = value
        listed = _generic_list(list(args.generic), name, value)
        workdir = base / f"fault_{index}"
        echo = args.format == "human" and not args.seeds
        rc, output, wall_ms, _cs = _execute(
            sim,
            workdir,
            sources,
            args.tb,
            gens,
            lib_dir,
            echo=echo,
            handlers=getattr(args, "handlers", None),
            cache_root=None if getattr(args, "no_cache", False) else repo_root(),
            extra_libs=getattr(args, "_extra_libs", None),
            extra_lib_dirs=getattr(args, "_extra_lib_dirs", None),
            legacy=bool(getattr(args, "_is_legacy", False)),
            stop_time=getattr(args, "_stop_time", None),
            timeout_s=getattr(args, "_timeout_s", None),
        )
        _record(args, sim, workdir, wall_ms, listed, rc, output)
        kind = _outcome(rc, workdir, output)
        if kind == "fail":
            print(f"tbf: fault-check ok {name}={value}")
            continue
        if kind == "pass":
            print(f"tbf: FAULT-CHECK FAILED {args.tb} {name}={value} passed but must fail")
            return 1
        print(f"tbf: fault-check tool error {name}={value}", file=sys.stderr)
        return 2
    return 0


def _seed_cover_db(sim: Sim, elab_dir: Path | None, workdir: Path, top: str) -> None:
    """Copy the elaborated ``<top>.ncdb`` into the run directory."""
    if elab_dir is None or not str(getattr(sim, "cover", "") or ""):
        return
    src = elab_dir / f"{top}.ncdb"
    dest = workdir / f"{top}.ncdb"
    if not src.is_file() or dest.exists():
        return
    dest.write_bytes(src.read_bytes())


def _cover_db_stale(dest: Path, src: Path) -> bool:
    """True when the cache database looks newer or has more data than workdir."""
    if not dest.is_file() or dest.stat().st_size <= 0:
        return True
    src_stat = src.stat()
    dest_stat = dest.stat()
    if src_stat.st_size > dest_stat.st_size:
        return True
    if src_stat.st_size == dest_stat.st_size and src_stat.st_mtime > dest_stat.st_mtime:
        try:
            return dest.read_bytes() != src.read_bytes()
        except OSError:
            return True
    return False


def _collect_cover_db(sim: Sim, elab_dir: Path | None, workdir: Path, top: str) -> None:
    """After a run, copy a newer or larger cache ``<top>.ncdb`` into ``workdir``."""
    if elab_dir is None or not str(getattr(sim, "cover", "") or ""):
        return
    src = elab_dir / f"{top}.ncdb"
    dest = workdir / f"{top}.ncdb"
    if not src.is_file() or src.stat().st_size <= 0:
        return
    if not _cover_db_stale(dest, src):
        return
    if dest.exists():
        _move_aside(dest)
    dest.write_bytes(src.read_bytes())


def _export_pcapng(args, workdir) -> None:
    """Write a .pcapng from the RMII frame log when one is present or requested."""
    dest = getattr(args, "pcapng", None)
    try:
        from tbf.pcapng import export_rmii_pcapng
    except ImportError:
        if dest:
            raise
        return
    path = export_rmii_pcapng(workdir, dest, required=bool(dest))
    if path is not None and getattr(args, "format", "human") == "human":
        print(f"tbf: pcapng {path}")


def _export_cobertura_run(args: argparse.Namespace, workdir: Path) -> dict | None:
    """Export Cobertura XML from ``<top>.ncdb`` (or ``<top>.fcov.json`` on forkline) after a ``tbf run --cobertura``."""
    dest = getattr(args, "cobertura", None)
    if not dest:
        return None
    ext = "fcov.json" if getattr(args, "sim", None) == "forkline" else "ncdb"
    ncdb = workdir / f"{args.tb}.{ext}"
    if not ncdb.is_file():
        cands = sorted(workdir.glob(f"*.{ext}"))
        if not cands:
            return None
        ncdb = cands[0]
    from .cover_code import export_cobertura, parse_cobertura_summary

    rel_base = getattr(args, "_ws_root", None)
    try:
        xml_path = export_cobertura(
            ncdb,
            Path(dest),
            sim=args.sim,
            relative=Path(rel_base) if rel_base else None,
        )
        summary = parse_cobertura_summary(xml_path)
    except Exception as exc:  # noqa: BLE001
        print(f"tbf: cobertura export warning: {exc}", file=sys.stderr)
        return None
    return {"cobertura": str(xml_path), "summary": summary}


def _memo_enabled(args) -> bool:
    return (getattr(args, "memo", False) or os.environ.get("TBF_MEMO") == "1") and not getattr(args, "no_memo", False)


def _memo_ineligible(args, *, allow_isolate: bool = False) -> str | None:
    if getattr(args, "wave", None) is not None:
        return "--wave"
    if getattr(args, "gui", False):
        return "--gui"
    if getattr(args, "triage", False):
        return "--triage"
    # A repeated run must execute; a stored single verdict cannot answer flaky.
    try:
        if _repeat_count(args) > 1:
            return "--repeat"
    except (TypeError, ValueError):
        pass
    for attr, flag in (
        ("seeds", "--seeds"),
        ("fault_check", "--fault-check"),
        ("cover", "--cover"),
        ("rewind", "--rewind"),
        ("netlist", "--netlist"),
        ("pcapng", "--pcapng"),
        ("list_tests", "--list-tests"),
        ("isolate_tests", "--isolate-tests"),
    ):
        if attr == "isolate_tests" and allow_isolate:
            continue
        if getattr(args, attr, None):
            return flag
    return None


def _memo_pk(args, generics, test_name: str | None = None) -> str:
    from . import memo as _memo

    root = repo_root()
    extra: dict[str, object] = {"hal": hal_body_rel()}
    if getattr(args, "filter", None):
        extra["filter"] = str(args.filter)
    if test_name:
        extra["test"] = str(test_name)
    if getattr(args, "keep_going", False):
        extra["keep_going"] = True
    if getattr(args, "_is_legacy", False):
        extra["legacy"] = True
    if getattr(args, "_stop_time", None):
        extra["stop_time"] = str(args._stop_time)
    return _memo.primary_key(
        args.sim,
        args.tb,
        {key: _memo.norm_value(str(value), root) for key, value in generics.items()},
        [_memo.rel_key(src, root) for src in (args.src or [])],
        extra,
    )


def _memo_prefetch_records(root, sim_name, pk):
    """Start ``load_records`` on a thread; the returned callable joins it."""
    import threading

    from . import memo as _memo

    box: dict = {}

    def work():
        try:
            box["recs"] = _memo.load_records(root, sim_name, pk)
        except Exception:  # noqa: BLE001 - fall back to a direct read
            pass

    th = threading.Thread(target=work, daemon=True)
    th.start()

    def get(actual_pk):
        th.join()
        if actual_pk == pk and "recs" in box:
            return box["recs"]
        return _memo.load_records(root, sim_name, actual_pk)

    return get


def _memo_static(args, sim, sources, generics, workdir, lib_dir, test_name: str | None = None) -> tuple[str, dict]:
    from . import memo as _memo

    root = repo_root()
    simd = {
        "name": args.sim,
        "version": sim_version(sim),
        "hal": hal_body_rel(),
        "cover": str(getattr(sim, "cover", "") or ""),
    }
    simd.update(_memo.sim_stamp(sim.binary))
    extra_files = list(getattr(args, "handlers", None) or [])
    for _lib_name, lib_src in getattr(args, "_extra_libs", None) or []:
        extra_files.append(lib_src)
    for _lib_name, ext_dir in getattr(args, "_extra_lib_dirs", None) or []:
        ok_marker = Path(ext_dir) / ".ok"
        if ok_marker.is_file():
            extra_files.append(str(ok_marker))
    static = _memo.static_inputs(
        root,
        sim=simd,
        tb=args.tb,
        sources=list(sources),
        generics=dict(generics),
        workdir=workdir,
        lib_sources=default_tbf_sources(),
        lib_proven=lib_dir is not None,
        extra_files=extra_files,
        test_name=test_name,
    )
    return _memo_pk(args, generics, test_name=test_name), static


_EMIT_MARK = "\x1eTBF_MEMO_EMIT "


def _memo_emit_mode() -> bool:
    """``tbf run --suite`` child: the parent already keyed this run (probe miss)."""
    return os.environ.get("TBF_MEMO_EMIT") == "1"


def _read_events_jsonl(workdir: Path, max_bytes: int = 2_000_000) -> str | None:
    path = workdir / "tbf_events.jsonl"
    try:
        if not path.is_file() or path.stat().st_size > max_bytes:
            return None
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _restore_events_jsonl(workdir: Path, verdict: dict) -> None:
    text = verdict.get("events_jsonl")
    if isinstance(text, str):
        (workdir / "tbf_events.jsonl").write_text(text, encoding="utf-8")


def _memo_emit(args, sources, rc, status, output, workdir, wall_ms, bench_verdict) -> None:
    """Print the verdict and raw Python trace as one marked stdout line."""
    if _MEMO_TRACER is None:
        return
    summary = None
    try:
        summary = _read_summary_doc(workdir)
    except (OSError, ValueError):
        summary = None
    payload = {
        "format": 1,
        "sim": args.sim,
        "tb": args.tb,
        "rc": rc,
        "status": status,
        "output": output,
        "summary": summary,
        "events_jsonl": _read_events_jsonl(workdir),
        "wall_ms": wall_ms,
        "bench_verdict": bool(bench_verdict),
        "cosim": _uses_cosim(sources),
        "trace": _MEMO_TRACER.export(),
    }
    sys.stdout.flush()
    sys.stdout.write(_EMIT_MARK + json.dumps(payload) + "\n")
    sys.stdout.flush()


def split_emit(output: str) -> tuple[str, dict | None]:
    """Remove the marked emit line from child output. Returns (output, payload)."""
    if _EMIT_MARK not in output:
        return output, None
    kept = []
    payload = None
    for line in output.split("\n"):
        if line.endswith("\r"):
            line = line[:-1]
        if line.startswith(_EMIT_MARK):
            try:
                payload = json.loads(line[len(_EMIT_MARK):])
            except ValueError:
                payload = None
            continue
        kept.append(line)
    return "\n".join(kept), payload


def memo_save_emitted(sim_name: str, tb: str, miss: dict, workdir: Path, payload: dict | None) -> str:
    """Store a record from a probe miss (key) plus the child's emit line."""
    from . import memo as _memo

    if not isinstance(payload, dict) or payload.get("format") != 1:
        return "no emit line"
    if payload.get("sim") != sim_name or payload.get("tb") != tb:
        return "emit does not match"
    rc = payload.get("rc")
    if rc not in (0, 1):
        return f"rc {rc}"
    if not payload.get("bench_verdict"):
        return "no bench verdict"
    root = repo_root()
    try:
        tracer = _memo.PyTracer.from_export(payload.get("trace"), [Path(__file__).resolve().parents[1]])
        full_dirs = [Path(__file__).resolve().parents[1] / "tbf_cosim"] if payload.get("cosim") else []
        pyrec = tracer.record(root, full_dirs=full_dirs)
        since_ns = int(miss["since_ns"])
        static = miss["static"]
        moved = _memo.inputs_changed_during_run(static, root, workdir, since_ns)
        if moved:
            return "input changed during run: " + ", ".join(moved[:3])
        static, outputs = _memo.split_outputs(static, root, workdir, since_ns)
        static.pop("_slice_wholes", None)
        record = _memo.make_record(
            static,
            pyrec,
            {
                "rc": rc,
                "status": payload.get("status"),
                "output": payload.get("output") or "",
                "summary": payload.get("summary"),
                "events_jsonl": payload.get("events_jsonl"),
                "wall_ms": payload.get("wall_ms"),
                "bench_verdict": True,
            },
            outputs,
        )
        _memo.save_record(root, sim_name, miss["pk"], record)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, SyntaxError, _memo.MemoUncertain) as exc:
        return f"not stored ({exc})"
    return "stored"


def _memo_restore_isolated(workdir: Path, record: dict, started: float) -> int:
    """Restore one isolated test's summary and log. Does not start a simulator."""
    workdir.mkdir(parents=True, exist_ok=True)
    _clear_run_sidecars(workdir)
    verdict = record["verdict"]
    if verdict.get("summary") is not None:
        data = dict(verdict["summary"])
        data["cache"] = "memo"
        data["memo_created"] = record.get("created")
        (workdir / "tbf_summary.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    _restore_events_jsonl(workdir, verdict)
    output = verdict.get("output") or ""
    (workdir / "sim.log").write_text(output if (not output or output.endswith("\n")) else output + "\n", encoding="utf-8")
    return int((time.perf_counter() - started) * 1000)


def _memo_restore(args, sim, workdir, record, started) -> int:
    _clear_run_sidecars(workdir)
    verdict = record["verdict"]
    if verdict.get("summary") is not None:
        data = dict(verdict["summary"])
        data["cache"] = "memo"
        data["memo_created"] = record.get("created")
        (workdir / "tbf_summary.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    _restore_events_jsonl(workdir, verdict)
    output = verdict.get("output") or ""
    if args.format == "human" and output:
        sys.stdout.write(output if output.endswith("\n") else output + "\n")
    wall_ms = int((time.perf_counter() - started) * 1000)
    _publish(args, sim, workdir, wall_ms, "memo", verdict.get("status", "FAIL"), None, output)
    return _junit_exit(args, int(verdict.get("rc", 1)))


def _memo_save(args, sources, pk, static, rc, status, output, workdir, wall_ms, since_ns=None, bench_verdict=True) -> None:
    from . import memo as _memo

    try:
        if _MEMO_TRACER is None or rc not in (0, 1):
            return
        if not bench_verdict:
            print("tbf memo: not stored (no bench verdict: tbf_summary.json missing)", file=sys.stderr)
            return
        try:
            root = repo_root()
            full_dirs = [Path(_memo._realpath(__file__)).parents[1] / "tbf_cosim"] if _uses_cosim(sources) else []
            box: dict = {}

            def _check_inputs():
                try:
                    box["moved"] = _memo.inputs_changed_during_run(static, root, workdir, since_ns)
                except BaseException as exc:  # noqa: BLE001 - re-raised below
                    box["exc"] = exc

            th = threading.Thread(target=_check_inputs, daemon=True)
            th.start()
            try:
                pyrec = _MEMO_TRACER.record(root, full_dirs=full_dirs)
            finally:
                th.join()
            if "exc" in box:
                raise box["exc"]
            summary = None
            try:
                summary = _read_summary_doc(workdir)
            except (OSError, ValueError):
                summary = None
            moved = box["moved"]
            if moved:
                print(f"tbf memo: not stored (input changed during run: {', '.join(moved[:3])})", file=sys.stderr)
                return
            static, outputs = _memo.split_outputs(static, root, workdir, since_ns)
            static.pop("_slice_wholes", None)
            record = _memo.make_record(
                static,
                pyrec,
                {
                    "rc": rc,
                    "status": status,
                    "output": output,
                    "summary": summary,
                    "events_jsonl": _read_events_jsonl(workdir),
                    "wall_ms": wall_ms,
                    "bench_verdict": True,
                },
                outputs,
            )
            _memo.save_record(root, args.sim, pk, record)
        except (OSError, ValueError, RuntimeError, SyntaxError, _memo.MemoUncertain) as exc:
            print(f"tbf memo: not stored ({exc})", file=sys.stderr)
    finally:
        _memo.flush_stat_index()


def _probe_parser():
    parser = getattr(_PROBE_PARSER, "parser", None)
    if parser is None:
        parser = build_parser()
        _PROBE_PARSER.parser = parser
    return parser


def memo_probe(
    tb: str,
    sim_name: str,
    generics: list[str],
    workdir: Path,
    accel: str | None = None,
    miss_out: list | None = None,
) -> dict | None:
    """In-process memo lookup for one bench, used by ``tbf run --suite``."""
    from . import memo as _memo

    argv = ["run", tb, "--sim", sim_name, "--workdir", str(workdir), "--memo", "--format", "json"]
    for item in generics:
        argv.extend(["-g", item])
    if accel:
        argv.extend(["--accel", accel])
    try:
        args = _probe_parser().parse_args(argv)
        resolve_tb(args)
        _resolve_run_paths(args, Path.cwd())
        if _memo_ineligible(args):
            return None
        sim, sources, gens, wd, _cache_state, lib_dir, _started = _prepare_run(args)
        since_ns = time.time_ns()
        pk, static = _memo_static(args, sim, sources, gens, wd, lib_dir)
        rec, _reason = _memo.find_hit(_memo.load_records(repo_root(), args.sim, pk), static, repo_root())
    except (SystemExit, _memo.MemoUncertain, OSError, ValueError, RuntimeError):
        return None
    if rec is None:
        if miss_out is not None:
            miss_out.append({"pk": pk, "static": static, "since_ns": since_ns})
        return None
    _clear_run_sidecars(wd)
    verdict = rec["verdict"]
    if verdict.get("summary") is not None:
        data = dict(verdict["summary"])
        data["cache"] = "memo"
        data["memo_created"] = rec.get("created")
        (wd / "tbf_summary.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    _restore_events_jsonl(wd, verdict)
    return verdict


def _affected_skip(args) -> int | None:
    if not getattr(args, "affected_since", None):
        return None
    from . import memo as _memo

    sources = [str(Path(item).resolve()) for item in args.src] if args.src else tb_sources(args.tb)
    generics = _apply_data_dir(sources, _generics(args.generic))
    root = repo_root()
    try:
        workdir = (
            Path(args.workdir).resolve()
            if args.workdir
            else root / "build" / "tbf-run" / args.sim / args.tb
        )
        static = _memo.static_inputs(
            root,
            sim={"name": args.sim},
            tb=args.tb,
            sources=sources,
            generics=generics,
            workdir=workdir,
            lib_sources=default_tbf_sources(),
            lib_proven=True,
        )
        pk = _memo_pk(args, generics)
        records = _memo.load_records(root, args.sim, pk)
        pyfiles = sorted(records[0]["pyrec"]) if records else _memo.all_pyfiles(root)
        hits = _memo.affected_by(static, pyfiles, _memo.git_changed(root, args.affected_since))
    except _memo.MemoUncertain as exc:
        print(f"tbf: affected-since: {exc}; running", file=sys.stderr)
        return None
    if not hits:
        print(f"tbf: SKIP {args.tb} sim={args.sim} unaffected since {args.affected_since}")
        return 0
    print(
        f"tbf: affected since {args.affected_since}: "
        + ", ".join(hits[:5])
        + (" ..." if len(hits) > 5 else ""),
        file=sys.stderr,
    )
    return None


def _cmd_workspace_discover(args: argparse.Namespace) -> int:
    from .commands.workspace_cmd import run_workspace_discover

    return run_workspace_discover(args)


class _RepeatAction(argparse.Action):
    """``--repeat`` on ``tbf run``. Sets ``repeat_explicit`` when the flag is present."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, "repeat_explicit", True)


def _repeat_count(args: argparse.Namespace) -> int:
    """Requested repetitions. A missing flag is one run, today's behaviour."""
    raw = getattr(args, "repeat", 1)
    if raw is None:
        return 1
    return int(raw)


def _reject_bad_repeat(args: argparse.Namespace) -> int | None:
    """Exit 2 when ``--repeat`` is invalid or combined with ``--seeds``."""
    try:
        repeat = _repeat_count(args)
    except (TypeError, ValueError):
        print("tbf: --repeat N must be an integer >= 1", file=sys.stderr)
        return 2
    if repeat < 1:
        print(f"tbf: --repeat must be >= 1, got {repeat}", file=sys.stderr)
        return 2
    explicit = bool(getattr(args, "repeat_explicit", False)) or repeat != 1
    if explicit and getattr(args, "seeds", None):
        print("tbf: --repeat and --seeds cannot be used together", file=sys.stderr)
        return 2
    return None


def _repeat_base(verdicts: list[str], docs: list[dict | None]) -> dict:
    """Prefer a failing iteration's summary, else the last summary that has totals."""
    for verdict, doc in zip(verdicts, docs):
        if verdict != "PASS" and isinstance(doc, dict) and isinstance(doc.get("totals"), dict):
            return dict(doc)
    for doc in reversed(docs):
        if isinstance(doc, dict) and isinstance(doc.get("totals"), dict):
            return dict(doc)
    for doc in reversed(docs):
        if isinstance(doc, dict):
            return dict(doc)
    return {"totals": None, "error": "missing tbf_summary.json"}


def _run_repeat(
    args: argparse.Namespace,
    sim: Sim,
    sources: list[str],
    generics: dict[str, str],
    workdir: Path,
    lib_dir: Path | None,
    started: float,
    repeat: int,
) -> int:
    """Run one command ``repeat`` times and write ``<workdir>/tbf_summary.json``.

    Each iteration's summary is copied to ``repeat_<n>/`` before the next
    ``_execute`` replaces the workdir copy. The combined document carries
    ``flaky``, ``repeat``, and ``iterations``. This is not the ``--seeds`` path.
    """
    echo = getattr(args, "format", "human") == "human"
    verdicts: list[str] = []
    outputs: list[str] = []
    rcs: list[int] = []
    docs: list[dict | None] = []
    cache_state = "off"
    for index in range(1, repeat + 1):
        rc, output, _wall, cache_state = _execute(
            sim,
            workdir,
            sources,
            args.tb,
            generics,
            lib_dir,
            echo=echo,
            handlers=getattr(args, "handlers", None),
            cache_root=None if getattr(args, "no_cache", False) else repo_root(),
            extra_libs=getattr(args, "_extra_libs", None),
            extra_lib_dirs=getattr(args, "_extra_lib_dirs", None),
            legacy=bool(getattr(args, "_is_legacy", False)),
            stop_time=getattr(args, "_stop_time", None),
            timeout_s=getattr(args, "_timeout_s", None),
        )
        if echo and rc == 2 and output:
            sys.stdout.write(output if output.endswith("\n") else output + "\n")
        verdict = "PASS" if _outcome(rc, workdir, output) == "pass" else "FAIL"
        verdicts.append(verdict)
        outputs.append(output)
        rcs.append(rc)
        slot = workdir / f"repeat_{index}"
        slot.mkdir(parents=True, exist_ok=True)
        src = workdir / "tbf_summary.json"
        dest = slot / "tbf_summary.json"
        doc: dict | None = None
        if src.is_file():
            shutil.copyfile(src, dest)
            try:
                loaded = json.loads(dest.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                loaded = None
            if isinstance(loaded, dict):
                doc = loaded
        else:
            stub = {
                "totals": None,
                "error": "missing tbf_summary.json",
                "verdict": verdict,
                "rc": rc,
            }
            dest.write_text(json.dumps(stub, indent=2) + "\n", encoding="utf-8")
        ev_src = workdir / "tbf_events.jsonl"
        if ev_src.is_file():
            shutil.copyfile(ev_src, slot / "tbf_events.jsonl")
        docs.append(doc)
    base = _repeat_base(verdicts, docs)
    base.update(flake.summary_fields(verdicts))
    path = workdir / "tbf_summary.json"
    text = json.dumps(base, indent=2) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    info = flake.classify(verdicts)
    wall_ms = int((time.perf_counter() - started) * 1000)
    failed = info["exit_code"] != 0
    if info["flaky"]:
        status = "FLAKY"
    elif failed:
        status = "FAIL"
    else:
        status = "PASS"
    log_text = ""
    for verdict, output in zip(verdicts, outputs):
        if verdict != "PASS":
            log_text = output
            break
    else:
        log_text = outputs[-1] if outputs else ""
    _export_pcapng(args, workdir)
    _publish(args, sim, workdir, wall_ms, cache_state, status, None, log_text)
    _maybe_open_gui(args, workdir, args.sim)
    if not failed:
        final = _fault_checks(args, sim, sources, generics, workdir, lib_dir)
    elif rcs and all(rc == 2 for rc in rcs):
        final = 2
    else:
        final = 1
    return _junit_exit(args, final)


def _cmd_run(args: argparse.Namespace) -> int:
    if getattr(args, "suite", None):
        from .suite import run_suite

        return run_suite(args)
    if getattr(args, "failed", False) or getattr(args, "repro", None):
        from .repro import apply_failed_rerun

        code = apply_failed_rerun(args)
        if code is not None:
            return code
    tb_raw = getattr(args, "tb", None)
    is_glob_tb = isinstance(tb_raw, str) and ("*" in tb_raw or "?" in tb_raw)
    if getattr(args, "discover", False) or is_glob_tb or (not tb_raw and not getattr(args, "src", None)):
        return _cmd_workspace_discover(args)
    if not tb_raw and getattr(args, "src", None):
        last_src = Path(args.src[-1])
        args.tb = (entity_in_file(last_src) if last_src.is_file() else None) or last_src.stem
    _require_tb(args)
    skip = _affected_skip(args)
    if skip is not None:
        return skip
    if getattr(args, "rewind", False):
        from .rewind import cmd_run_rewind

        return cmd_run_rewind(args)
    token = _arm_wave_request(args)
    try:
        return _cmd_run_armed(args)
    finally:
        if token is not None:
            _WAVE_REQUEST.reset(token)
        _WAVE_FAIL_ONLY.set(False)
        _WAVE_SETTLED.set(False)


def _cmd_run_armed(args: argparse.Namespace) -> int:
    rejected = _reject_bad_repeat(args)
    if rejected is not None:
        return rejected
    if getattr(args, "cosim_mode", None):
        os.environ["TBF_COSIM_MODE"] = args.cosim_mode
    try:
        sim, sources, generics, workdir, cache_state, lib_dir, started = _prepare_run(args)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    if getattr(args, "list_tests", False):
        try:
            names, mode = _discover_subtests(args, sim, sources, generics, workdir, lib_dir)
        except RuntimeError as exc:
            print(f"tbf: {exc}", file=sys.stderr)
            return 2
        selected = _filter_subtest_names(names, getattr(args, "filter", None))
        emit_format(
            getattr(args, "format", "human"),
            selected,
            {"tb": args.tb, "mode": mode, "tests": selected},
        )
        return 0
    if getattr(args, "isolate_tests", False):
        iso_rc = _run_isolated_tests(args, sim, sources, generics, workdir, lib_dir)
        if iso_rc != -1:
            return _junit_exit(args, iso_rc)
        # Fallback when bench uses sequential tbf_test() instead of if tbf_run():
        _sync_run_cfg(
            workdir,
            args.tb,
            sources,
            flt=getattr(args, "filter", None),
            keep_going=bool(getattr(args, "keep_going", False)),
        )
    memo_pk = memo_static = None
    memo_since = None
    if _memo_enabled(args):
        why = _memo_ineligible(args)
        if why:
            print(f"tbf memo: off for {why}", file=sys.stderr)
        else:
            from . import memo as _memo

            if _memo_emit_mode():
                memo_pk = "emit"
            else:
                try:
                    memo_since = time.time_ns()
                    root_ = repo_root()
                    pre = _memo_prefetch_records(root_, args.sim, _memo_pk(args, generics))
                    memo_pk, memo_static = _memo_static(args, sim, sources, generics, workdir, lib_dir)
                    rec, reason = _memo.find_hit(pre(memo_pk), memo_static, root_)
                except (_memo.MemoUncertain, OSError, ValueError) as exc:
                    print(f"tbf memo: uncertain ({exc}); running", file=sys.stderr)
                    memo_pk = None
                    rec = None
                    reason = ""
                if rec is not None:
                    return _memo_restore(args, sim, workdir, rec, started)
                if memo_pk is not None and args.format == "human":
                    print(f"tbf memo: miss ({reason})", file=sys.stderr)
    if args.seeds:
        rc, _repro = _run_seeds(args, sim, sources, generics, workdir, lib_dir, list(args.seeds))
        if rc != 0:
            return _junit_exit(args, rc)
        fault = _fault_checks(args, sim, sources, generics, workdir, lib_dir)
        return _junit_exit(args, fault)
    repeat = _repeat_count(args)
    if repeat > 1:
        return _run_repeat(args, sim, sources, generics, workdir, lib_dir, started, repeat)
    echo = args.format == "human" or (bool(getattr(args, "verbose", False)) and args.format != "json")
    if memo_pk is not None and memo_pk != "emit" and _MEMO_TRACER is not None:
        _MEMO_TRACER.prewarm(repo_root())
    rc, output, _wall, cache_state = _execute(
        sim,
        workdir,
        sources,
        args.tb,
        generics,
        lib_dir,
        echo=echo,
        handlers=getattr(args, "handlers", None),
        cache_root=None if getattr(args, "no_cache", False) else repo_root(),
        extra_libs=getattr(args, "_extra_libs", None),
        extra_lib_dirs=getattr(args, "_extra_lib_dirs", None),
        legacy=bool(getattr(args, "_is_legacy", False)),
        stop_time=getattr(args, "_stop_time", None),
        timeout_s=getattr(args, "_timeout_s", None),
    )
    _export_pcapng(args, workdir)
    cobertura_info = _export_cobertura_run(args, workdir)
    if echo and rc == 2:
        clog = workdir / "compile.log"
        if clog.is_file() and output.startswith("tbf elab cache failed"):
            raw = clog.read_text(encoding="utf-8", errors="replace")
            sys.stdout.write(raw if raw.endswith("\n") else raw + "\n")
        elif output:
            sys.stdout.write(output if output.endswith("\n") else output + "\n")
    wall_ms = int((time.perf_counter() - started) * 1000)
    summary_missing = not (workdir / "tbf_summary.json").is_file()
    failed = rc != 0 or summary_missing
    if failed and getattr(args, "triage", False) and rc != 2:
        try:
            sim_log = workdir / "sim.log"
            sim_log.write_text(output or "", encoding="utf-8")
            if args.sim == "forkline":
                from .forkline_native import (
                    run_forkline_why,
                    why_payload_to_cone,
                    why_payload_to_counterfactual,
                )

                why_res = run_forkline_why(
                    args.tb,
                    workdir / "triage_why",
                    src=sources,
                    extra_libs=getattr(args, "_extra_libs", None),
                    stop=getattr(args, "_stop_time", None),
                    generics=generics or None,
                    accel=getattr(args, "accel", None) or "auto",
                )
                if isinstance(why_res.payload, dict):
                    cone = why_payload_to_cone(why_res.payload)
                    if cone is not None:
                        (workdir / "tbf_cone.json").write_text(
                            json.dumps(cone, indent=2) + "\n", encoding="utf-8"
                        )
                    summary_path = workdir / "tbf_summary.json"
                    if summary_path.is_file():
                        summary_data = json.loads(summary_path.read_text(encoding="utf-8"))
                    else:
                        summary_data = {"schema_version": 2, "totals": None}
                    if isinstance(summary_data, dict):
                        summary_data["counterfactual"] = why_payload_to_counterfactual(why_res.payload)
                        summary_path.parent.mkdir(parents=True, exist_ok=True)
                        summary_path.write_text(
                            json.dumps(summary_data, indent=2) + "\n", encoding="utf-8"
                        )
            else:
                from .probe_bridge import run_probe_action

                run_probe_action(
                    tb=args.tb,
                    action="why",
                    workdir=workdir,
                    srcs=sources,
                    sim=args.sim,
                    log_file=sim_log,
                    fail_wave=wave_path_for(args.sim, workdir),
                    project_root=repo_root(),
                )
        except Exception as exc:  # noqa: BLE001
            print(f"tbf: triage skipped ({exc})", file=sys.stderr)
    error = _short_reason(rc, output) if summary_missing or rc == 2 else None
    _publish(
        args,
        sim,
        workdir,
        wall_ms,
        cache_state,
        "FAIL" if failed else "PASS",
        error,
        output,
        sources=sources,
        cobertura_info=cobertura_info,
    )
    _maybe_open_gui(args, workdir, args.sim)
    if failed:
        final = rc if rc != 0 else 1
    else:
        final = _fault_checks(args, sim, sources, generics, workdir, lib_dir)
    final = _junit_exit(args, final)
    if memo_pk == "emit":
        _memo_emit(args, sources, final, "FAIL" if failed else "PASS", output, workdir, wall_ms, not summary_missing)
    elif memo_pk is not None:
        _memo_save(args, sources, memo_pk, memo_static, final, "FAIL" if failed else "PASS", output, workdir, wall_ms, memo_since, bench_verdict=not summary_missing)
    return final




def _cmd_not_yet(name: str):
    def _cmd(_args: argparse.Namespace) -> int:
        print(f"tbf: {name} is not implemented yet", file=sys.stderr)
        return 2

    _cmd.__name__ = f"cmd_{name.replace(' ', '_')}"
    return _cmd


def _add_format(parser: argparse.ArgumentParser, choices: tuple[str, ...] = ("human", "llm", "json")) -> None:
    parser.add_argument("--format", choices=choices, default="human")


def _allow_run_junit(parser: argparse.ArgumentParser) -> None:
    """``tbf run`` accepts ``--format junit`` and ``--junit-xml PATH``."""
    for action in parser._actions:
        if action.dest == "format" and action.choices:
            action.choices = tuple(action.choices) + ("junit", "card")
            break
    parser.add_argument(
        "--junit-xml",
        dest="junit_xml",
        default=None,
        metavar="PATH",
        help="write JUnit XML from tbf_summary.json to PATH",
    )


def _add_formal_args(parser: argparse.ArgumentParser) -> None:
    """Flags for ``tbf verify formal`` and the ``tbf formal`` alias.

    The positional is a trace, an sby work directory, or a ``.sby`` file.
    It is not a testbench, so this parser does not use ``add_run_args``.
    """
    parser.add_argument(
        "path",
        nargs="?",
        default=None,
        help=".sby file, .yw/.vcd trace, or sby task directory",
    )
    parser.add_argument(
        "--export-sim",
        dest="export_sim",
        default=None,
        help="export a replay from a .yw, .vcd, or sby workdir (no --sim, no testbench)",
    )
    parser.add_argument("--formal-vhd", dest="formal_vhd", default=None, help="VHDL with PSL comments used to pick the expect")
    parser.add_argument("--dut-entity", dest="dut_entity", default=None, help="DUT entity name in the replay bench")
    parser.add_argument(
        "--dut-file",
        dest="dut_files",
        action="append",
        default=None,
        help="DUT source for rig.yaml (repeatable)",
    )
    parser.add_argument(
        "--depth",
        type=int,
        default=None,
        help="recorded on the result; the .sby file is not rewritten",
    )
    parser.add_argument("--timeout", type=int, default=120, help="sby process timeout in seconds (default 120)")
    parser.add_argument(
        "--run-sby",
        dest="run_sby",
        action="store_true",
        help="run sby even when the path is a work directory rather than a .sby file",
    )
    parser.add_argument(
        "--check-assumes",
        dest="check_assumes",
        default=None,
        metavar="PATH",
        help="check PSL assume directives in this VHDL file against --trace (no .sby run)",
    )
    parser.add_argument(
        "--trace",
        dest="trace",
        default=None,
        help="trace for --check-assumes: .vcd, .yw, sby workdir, or JSON cycles",
    )
    parser.add_argument(
        "--strict-vacuity",
        dest="strict_vacuity",
        action="store_true",
        help="exit 1 when an assume implication is never enabled on the trace",
    )
    parser.add_argument(
        "--sim",
        choices=("sby", "forkline"),
        default=None,
        help="formal backend (default: auto/sby for .sby, or forkline with --psl/--prove/--target/--top)",
    )
    parser.add_argument("--top", default=None, help="top RTL entity name (Forkline formal)")
    parser.add_argument("--src", action="append", default=[], metavar="FILE", help="VHDL source (repeatable, Forkline formal)")
    parser.add_argument("-g", dest="generic", action="append", default=[], metavar="NAME=VALUE", help="top-level generic (Forkline formal)")
    parser.add_argument("--workdir", default=None, metavar="DIR", help="working directory")
    parser.add_argument(
        "--accel",
        choices=("auto", "on", "off"),
        default=None,
        help="HAL body selection for Forkline staging",
    )
    parser.add_argument("--cycles", type=int, default=10, help="BMC unroll / max k-induction cycles (Forkline formal)")
    parser.add_argument("--psl", action="store_true", help="check embedded -- psl assertions/covers (Forkline formal)")
    parser.add_argument("--prove", action="store_true", help="unbounded k-induction proof (Forkline formal)")
    parser.add_argument(
        "--from-sim-cycles",
        dest="from_sim_cycles",
        type=int,
        default=None,
        help="simulate N cycles before freezing snapshot for formal (Forkline formal)",
    )
    parser.add_argument("--target", default=None, help="reachability target PATH=VAL (Forkline formal)")
    parser.add_argument("--clock", default=None, help="primary clock signal name (Forkline formal)")
    parser.add_argument(
        "--solver",
        choices=("auto", "z3", "bitwuzla", "cvc5"),
        default="auto",
        help="SMT solver for Forkline formal (default: auto)",
    )
    parser.add_argument("--no-solve", dest="no_solve", action="store_true", help="emit SMT-LIB2 without invoking solver")
    parser.add_argument(
        "--verify-witness",
        dest="verify_witness",
        action="store_true",
        help="replay formal SAT counterexample/witness in 9-state Forkline simulator",
    )
    parser.add_argument(
        "--allow-partial",
        dest="allow_partial",
        action="store_true",
        help="warn rather than fail on unmodeled constructs (Forkline formal)",
    )
    parser.add_argument("--btor2", default=None, metavar="PATH", help="write word-level BTOR2 model (Forkline formal)")
    add_out_args(parser, help="directory for cex.script and the replay bench (default cex-out)")
    _add_format(parser)


def _add_signoff_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("tb", nargs="?", default=None, help="testbench entity name, path, or glob (with --discover)")
    parser.add_argument("--tb", dest="tb_flag", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--dut", default=None, help="DUT VHDL source for adequacy/formal stages (default: inferred or .tbf.yaml)")
    parser.add_argument("--dut-top", dest="dut_top", default=None, help="DUT entity name (default: inferred from --dut, tb, or .tbf.yaml)")
    parser.add_argument("--src", action="append", default=[], help="VHDL source file (repeatable; optional with .tbf.yaml auto-DAG)")
    parser.add_argument("-g", "--generic", action="append", default=[], help="generic override NAME=VALUE (repeatable)")
    parser.add_argument("--sims", default=None, help="comma-separated simulators for run/xsim, or 'auto' (default: .tbf.yaml or auto)")
    parser.add_argument("--stages", default=None, help="comma-separated stages, 'default', or 'all' (default: .tbf.yaml or default)")
    parser.add_argument("--repeat", type=int, default=None, help="repeat count per sim for flake check (default: .tbf.yaml or 1)")
    parser.add_argument("--min-score", dest="min_score", type=float, default=None, help="minimum mutation score %% for adequacy")
    parser.add_argument("--budget", type=int, default=None, help="max mutants for adequacy campaign (default: .tbf.yaml or 20, 0 = all)")
    parser.add_argument("--chaos-seeds", dest="chaos_seeds", type=int, default=None, help="chaos seed count (default: .tbf.yaml or 4)")
    parser.add_argument("--rdw", action="store_true", default=None, help="enable BRAM read-during-write collision check in chaos")
    parser.add_argument("--formal-cycles", dest="formal_cycles", type=int, default=None, help="BMC/k-induction depth for PSL formal (default: .tbf.yaml or 15)")
    parser.add_argument("--prove", action="store_true", default=None, help="use unbounded k-induction in formal stage")
    parser.add_argument("--solver", choices=("auto", "z3", "bitwuzla", "cvc5"), default=None, help="SMT solver for formal/adequacy (default: .tbf.yaml or auto)")
    parser.add_argument("--related-clocks", dest="related_clocks", action="append", default=[], help="comma-separated related clock group for CDC")
    parser.add_argument("--sdc", default=None, help="SDC constraints file for CDC stage")
    parser.add_argument("--waive", action="append", default=[], help="CDC waiver rule (repeatable)")
    parser.add_argument("--fuzz-budget", dest="fuzz_budget", default="3s", help="fuzz duration budget when fuzz stage is included")
    parser.add_argument("--fuzz-iters", dest="fuzz_iters", type=int, default=None, help="max fuzz iterations")
    parser.add_argument("--oracle", choices=("nvc", "ghdl"), default=None, help="oracle simulator for fuzz counterexamples")
    parser.add_argument("--clock", default=None, help="primary clock port for formal/fuzz")
    parser.add_argument("--reset", default=None, help="primary reset port for fuzz")
    parser.add_argument("--stop-time", dest="stop_time", default=None, help="simulation stop-time ceiling (e.g. 10us)")
    parser.add_argument("--timeout", dest="timeout_s", type=float, default=None, help="wall-clock timeout per stage in seconds")
    parser.add_argument("--legacy", action="store_true", help="force legacy Tier-0 mode for run stage")
    parser.add_argument("--fail-fast", dest="fail_fast", action="store_true", default=None, help="skip downstream stages if run fails")
    parser.add_argument("--require-multi-sim", dest="require_multi_sim", action="store_true", default=None, help="error if fewer than 2 sims available")
    parser.add_argument("--strict-stages", dest="strict_stages", action="store_true", default=None, help="error if any selected stage is skipped for missing tools")
    parser.add_argument("--discover", action="store_true", help="discover and sign off workspace testbenches matching <tb> or *")
    parser.add_argument("--affected-since", dest="affected_since", default=None, metavar="REF", help="skip benches whose VHDL closure is unchanged since git REF")
    parser.add_argument("--tag", dest="tags", action="append", default=[], metavar="TAG", help="workspace sign-off: filter benches by TAG in .tbf.yaml (repeatable)")
    parser.add_argument("--include-skipped", dest="include_skipped", action="store_true", help="workspace sign-off: include benches marked skip: true in .tbf.yaml")
    parser.add_argument("--workdir", default=None, help="signoff report directory")
    add_out_args(parser, help="signoff report directory (alias for --workdir)")
    _add_format(parser)


def build_parser() -> argparse.ArgumentParser:
    """Build the 8-verb tbf parser (plus backward-compatible aliases)."""
    from .daemon import cmd_daemon
    from .fault import cmd_fault
    from .fuzz import cmd_fuzz
    from .cover_campaign import cmd_cover
    from .metamorphic import cmd_metamorphic
    from .meta import cmd_meta
    from .riggen import cmd_riggen
    from .scaffold import cmd_new, cmd_shadow
    from .shrink import cmd_shrink
    from .formal import cmd_formal
    from .rewind import cmd_rewind
    from .whatif import cmd_whatif
    from .bisect_dd import cmd_bisect

    parser = TbfArgumentParser(prog="tbf")
    from . import __version__ as _tbf_version

    parser.add_argument("--version", action="version", version=f"tbf {_tbf_version}")
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<command>", parser_class=TbfArgumentParser)

    run = sub.add_parser("run", help="compile and run a tbf testbench")
    add_run_args(run, candidates=True)
    _allow_run_junit(run)
    run.add_argument("--watch", action="store_true", help="re-run on .vhd file changes using --memo and --format card")
    run.add_argument("--watch-once", dest="watch_once", action="store_true", help="run one watch cycle and exit")
    run.add_argument(
        "--cosim-mode",
        choices=("auto", "fifo", "file"),
        default=None,
        help="co-sim transport (default auto: fifo/named pipes, else file; env TBF_COSIM_MODE)",
    )
    run.add_argument("--seeds", type=parse_seeds, default=None, help="A..B, comma list, or mix (1..10,42)")
    run.add_argument(
        "--repeat",
        action=_RepeatAction,
        type=int,
        default=1,
        metavar="N",
        help="run the same command N times; mixed PASS/FAIL is FLAKY (default: 1)",
    )
    run.add_argument("-j", dest="jobs", type=int, default=None, help="parallel seed workers (default: min(8, cpu_count))")
    run.add_argument("--seed-generic", default="g_SEED", help="generic set to each seed (default g_SEED)")
    run.add_argument("--fault-check", action="append", default=[], help="GEN=VAL that must fail after a passing run")
    run.add_argument("--cover", action="store_true", help="NVC/fork statement,branch,toggle coverage (relative <top>.ncdb)")
    run.add_argument("--cover-spec", dest="cover_spec", default=None, metavar="PATH", help="NVC/fork --cover-spec file (implies --cover)")
    run.add_argument("--cobertura", default=None, metavar="PATH", help="export Cobertura XML from <top>.ncdb after run (implies --cover)")
    run.add_argument("--timeout", type=float, default=None, metavar="SEC", help="wall-clock timeout per simulator step in seconds")
    run.add_argument(
        "--rewind",
        action="store_true",
        help="soak with no waves; on failure, elab-cached (or CoW if available) replay with fail.fst and cone",
    )
    run.add_argument(
        "--wave",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="write a waveform (default <workdir>/fail.fst; GHDL fail.ghw; Questa fail.vcd)",
    )
    run.add_argument(
        "--gui",
        action="store_true",
        help="open Surfer or GTKWave near first_fail_ns when a causal_cone is present, else at time 0",
    )
    run.add_argument(
        "--wave-on-fail",
        action="store_true",
        help="keep a waveform when the run fails (default with --format llm)",
    )
    run.add_argument(
        "--no-wave-on-fail",
        action="store_true",
        help="do not keep a waveform on failure (overrides the --format llm default)",
    )
    run.add_argument(
        "--triage",
        action="store_true",
        help="on failure, capture a waveform and attach root-cause triage (probe tool or portable fallback)",
    )
    run.add_argument(
        "--memo",
        action="store_true",
        help="reuse a stored verdict when no input changed (per simulator; env TBF_MEMO=1)",
    )
    run.add_argument(
        "--no-memo",
        action="store_true",
        dest="no_memo",
        help="always run; overrides --memo and TBF_MEMO",
    )
    run.add_argument(
        "--affected-since",
        dest="affected_since",
        default=None,
        metavar="REF",
        help="skip when no input of this bench changed since git REF (REF assumed green)",
    )
    run.add_argument(
        "--suite",
        choices=("run_all",),
        default=None,
        help="run the lib/tbf/run_all.sh case table through tbf run",
    )
    run.add_argument(
        "--list",
        action="store_true",
        dest="suite_list",
        help="with --suite or --discover (or omitted <tb>): list testbench/case ids and exit",
    )
    run.add_argument(
        "--failed",
        action="store_true",
        help="rerun tests that failed in <workdir>/isolated_tests.json or tbf_summary.json",
    )
    run.add_argument(
        "--repro",
        default=None,
        metavar="PATH",
        help="rerun failures from PATH (isolated_tests.json, tbf_summary.json, or JUnit XML)",
    )
    run.add_argument(
        "--list-tests",
        action="store_true",
        dest="list_tests",
        help="list tbf_run()/tbf_test() sub-tests in <tb> and exit",
    )
    run.add_argument(
        "--isolate-tests",
        action="store_true",
        dest="isolate_tests",
        help="run each tbf_run() sub-test in its own parallel simulation from one elaboration; with --memo, one verdict per name",
    )
    run.add_argument(
        "--discover",
        action="store_true",
        help="discover and run (or --list) workspace testbenches matching <tb> or *",
    )
    run.add_argument(
        "--tag",
        action="append",
        default=[],
        metavar="TAG",
        help="workspace runs: only run benches matching TAG in .tbf.yaml (repeatable)",
    )
    run.add_argument(
        "--include-skipped",
        dest="include_skipped",
        action="store_true",
        help="workspace runs: also run benches marked skip: true in .tbf.yaml",
    )
    run.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="stream full raw simulator/compiler output even in card mode",
    )
    run.set_defaults(func=_cmd_run)

    flow = sub.add_parser("flow", help="run a YAML or Python flow spec in simulation or on a board")
    flow.add_argument(
        "spec",
        nargs="?",
        default=None,
        help="YAML flow table or Python flow module (omit with --peer-report)",
    )
    flow_mode = flow.add_mutually_exclusive_group()
    flow_mode.add_argument("--sim", choices=("ghdl", "nvc", "fork", "questa"), help="simulator (default: TBF_SIM, .tbf.yaml, questa)")
    flow_mode.add_argument("--board", help="board IP for HIL (UDP peer)")
    flow.add_argument("--tb", default=None, help="testbench entity (if the spec does not name one)")
    flow.add_argument("--only", action="append", default=[], help="run only these flow names (repeatable, comma-separated)")
    flow.add_argument("--bind", default=None, help="local bind address for --board (default 0.0.0.0)")
    flow.add_argument("--min-timeout", type=float, default=None, dest="min_timeout_s", help="minimum expect timeout in seconds for --board (default 0.25)")
    flow.add_argument("--hil-monitors", action="store_true", default=None, help="program and read dbg_chk_* over udp_wb_bridge")
    flow.add_argument("--no-hil-monitors", action="store_true", help="do not use on-chip dbg_chk_* twins")
    flow.add_argument("--pcapng", default=None, help="write a Wireshark .pcapng from tbf_rmii_frames.jsonl")
    flow.add_argument("--workdir", default=None)
    flow.add_argument("--src", action="append", default=[])
    flow.add_argument("-g", dest="generic", action="append", default=[])
    flow.add_argument("--format", choices=("human", "llm", "json", "card"), default="human")
    flow.add_argument("-v", "--verbose", action="store_true", help="stream full raw simulator/compiler output")
    flow.add_argument("--html", default=None, metavar="PATH", help="write HTML flow report to PATH")
    flow.add_argument(
        "--lockstep",
        action="store_true",
        help="board: compare dbg_sig_misr window signatures with the simulation and bisect the first divergent beat",
    )
    flow.add_argument(
        "--lockstep-ref",
        default=None,
        help="simulation beat log tbf_sig_<name>.log to compare against",
    )
    flow.add_argument(
        "--lockstep-sim",
        choices=("ghdl", "nvc", "fork", "questa"),
        default=None,
        help="run the spec in this simulator first for the reference, and rewind there on divergence",
    )
    flow.add_argument("--lockstep-name", default="wb_sig", help="signature stream name (default wb_sig)")
    flow.add_argument("--lockstep-window", type=int, default=16, help="first signature window in beats (default 16)")
    flow.add_argument(
        "--lockstep-perturb",
        type=int,
        default=None,
        help="debug: corrupt this beat on the board to prove localization",
    )
    from tbf_flow.cli import _add_peer_report_args

    _add_peer_report_args(flow)
    flow.set_defaults(func=_cmd_flow)

    daemon = sub.add_parser("daemon", help="keep an elaborated rig warm and stream script commands")
    add_run_args(daemon)
    daemon.add_argument("--script", default=None, help="script file to stream (default: stdin)")
    daemon.set_defaults(func=_cmd_daemon)

    gen = sub.add_parser("gen", help="generate a testbench, shadow harness, rig, register package, or PSL")
    gsub = gen.add_subparsers(dest="gen_cmd", required=True, metavar="<subcommand>", parser_class=TbfArgumentParser)
    g_tb = gsub.add_parser("tb", help="scaffold a self-checking testbench for a DUT entity")
    g_tb.add_argument("dut", help="path to the DUT VHDL source")
    g_tb.add_argument("--entity", default=None, help="entity name when the file has several")
    add_out_args(g_tb, help="directory for tb_<entity>.vhd (default: cwd)")
    g_tb.add_argument("--force", action="store_true", help="overwrite an existing testbench")
    g_tb.add_argument(
        "--regs",
        default=None,
        help="*.regs.yaml map; emit tbf_run(\"reset_defaults\") expects for each readable register's reset value (default 0)",
    )
    g_tb.set_defaults(func=cmd_new)
    g_shadow = gsub.add_parser(
        "shadow",
        help="sidecar harness: instantiate a legacy bench and attach tbf_mon by external name",
        description=(
            "tbf gen shadow <legacy_tb.vhd> -o tb_shadow.vhd writes a VHDL-2008 wrapper\n"
            "that instantiates the legacy bench (u_legacy : entity work.<legacy>)\n"
            "and can attach tbf_mon observers through external names, for example\n"
            "<< signal .tb_shadow.u_legacy.u_dut.o_irq : std_logic >>.\n"
            "The generated file is the -o path. External names are not written under src/."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "monitor specs:\n"
            "  forbid:NAME:CLK:COND[:TYPE]                 (TYPE: std_logic|boolean)\n"
            "  glitch:NAME:SIG[:MIN_WIDTH[:CHECK_DELTA]]   (default min_width=0ns, delta=true)\n"
            "  pulse_width:NAME:SIG:MIN:MAX                (high pulse bounds)\n"
            "  stable:NAME:SIG:QUAL[:WIDTH]                (stable while QUAL='1')\n"
            "  window:NAME:TRIG:RESP:MIN:MAX               (timed response window)\n"
            "  window_clk:NAME:CLK:TRIG:RESP:MIN_C:MAX_C   (clocked response window)\n"
            "  A path that does not start with '.' is rooted at .<top>.<instance>\n"
            "  (default .tb_shadow.u_legacy when -o is tb_shadow.vhd).\n"
            "\n"
            "example:\n"
            "  tbf gen shadow tb_legacy.vhd -o tb_shadow.vhd \\\n"
            "    --mon forbid:no_irq:clk:u_dut.o_irq --mon glitch:en_clean:u_dut.o_en:20ns:true --hold 100ns"
        ),
    )
    g_shadow.add_argument("legacy", metavar="legacy_tb.vhd", help="portless legacy testbench VHDL (not modified)")
    g_shadow.add_argument("--entity", default=None, help="entity name when the file has several")
    g_shadow.add_argument("--top", default=None, help="wrapper entity (default: stem of -o, else <legacy>_shadow)")
    g_shadow.add_argument("--instance", default="u_legacy", help="instance label of the legacy bench (default u_legacy)")
    g_shadow.add_argument(
        "--mon",
        action="append",
        default=[],
        help="observer spec (forbid/glitch/pulse_width/stable/window/window_clk); repeatable",
    )
    g_shadow.add_argument(
        "--hold",
        default=None,
        help="VHDL time to sample, then report monitors and tbf_finish (default: wait for the legacy bench)",
    )
    g_shadow.add_argument("-g", dest="generic", action="append", default=[], help="legacy generic NAME=VALUE")
    add_out_args(g_shadow, help="output VHDL file, for example tb_shadow.vhd (not under src/)")
    g_shadow.add_argument("--force", action="store_true", help="overwrite an existing file")
    g_shadow.set_defaults(func=cmd_shadow)
    g_rig = gsub.add_parser("rig", help="generate a VHDL rig from rig.yaml")
    g_rig.add_argument("yaml", help="rig description")
    add_out_args(g_rig, help="output VHDL (default: stdout)")
    g_rig.add_argument("--check", action="store_true", help="validate only")
    g_rig.add_argument("--emit-psl", action="store_true", help="emit PSL comments instead of VHDL")
    g_rig.set_defaults(func=cmd_riggen)
    g_regs = gsub.add_parser("regs", help="generate VHDL and Python registers from *.regs.yaml")
    g_regs.add_argument("yaml", help="register map (*.regs.yaml)")
    g_regs.add_argument("--vhdl", default=None, help="output VHDL package")
    g_regs.add_argument("--python", default=None, help="output Python module")
    add_out_args(g_regs, help="write <name>_regs_pkg.vhd and <name>_regs.py here")
    g_regs.set_defaults(func=cmd_meta)
    g_psl = gsub.add_parser("psl", help="generate PSL comments from rig.yaml monitors")
    g_psl.add_argument("yaml", help="rig description")
    add_out_args(g_psl, help="output PSL (default: stdout)")
    g_psl.set_defaults(func=cmd_riggen, emit_psl=True)

    g_init = gsub.add_parser("init", help="scan project and generate a starter .tbf.yaml")
    g_init.add_argument("--dir", default=".", help="project root directory (default: .)")
    g_init.add_argument("--sim", default=None, help="override detected simulator")
    g_init.add_argument("--force", action="store_true", help="overwrite existing .tbf.yaml")
    from .commands import cmd_init as _cmd_gen_init
    g_init.set_defaults(func=_cmd_gen_init)

    def _cmd_gen_signals(args):
        from tbf_flow.signals import cmd_gen_signals

        return cmd_gen_signals(args)

    g_signals = gsub.add_parser(
        "signals",
        help="generate typed Python signal stubs and VHDL helpers from packages, signal lists, or rig.yaml",
    )
    g_signals.add_argument("--rig", default=None, help="rig.yaml to inspect")
    g_signals.add_argument("--pkg", action="append", default=[], help="VHDL package file (repeatable)")
    g_signals.add_argument("--signals", action="append", default=[], help="CSV/TSV/YAML signal list (repeatable)")
    g_signals.add_argument("--regs", action="append", default=[], help="register map *.regs.yaml (repeatable)")
    g_signals.add_argument("--dut", default=None, help="DUT VHDL entity file")
    g_signals.add_argument("--entity", default=None, help="DUT entity name when --dut has multiple entities")
    g_signals.add_argument("--bus-ep", dest="bus_ep", default=None, help="default register bus endpoint name")
    g_signals.add_argument(
        "--bus-type",
        dest="bus_type",
        choices=("wb", "axil", "apb", "reg"),
        default="wb",
        help="default register bus transport (default: wb)",
    )
    g_signals.add_argument("--python", default=None, help="output typed Python module path")
    g_signals.add_argument("--vhdl", default=None, help="output VHDL helper package path")
    g_signals.add_argument("--pkg-name", dest="pkg_name", default="tbf_signals_pkg", help="VHDL package name")
    g_signals.add_argument("--list", action="store_true", help="list resolved catalog signals")
    g_signals.set_defaults(func=_cmd_gen_signals)

    verify = sub.add_parser("verify", help="search, shrink, inject faults, or run formal checks")
    vsub = verify.add_subparsers(dest="verify_cmd", required=True, metavar="<subcommand>", parser_class=TbfArgumentParser)

    v_fuzz = vsub.add_parser("fuzz", help="coverage-guided mutation of a rig script, or native Forkline RTL fuzzing")
    add_run_args(v_fuzz, candidates=True)
    v_fuzz.add_argument("--script", default=None, help="seed rig script")
    add_out_args(v_fuzz, help="summary and kept scripts (default: <workdir>/fuzz)")
    v_fuzz.add_argument("--iterations", type=int, default=None, help="mutation/fuzz iterations (non-Forkline default: 12)")
    v_fuzz.add_argument("--seed", type=int, default=1)
    v_fuzz.add_argument("--unit", default="can_ctrl", help="substring used to filter coverage bins")
    v_fuzz.add_argument("--budget", default="5s", help="Forkline fuzz time budget (default: 5s)")
    v_fuzz.add_argument("-j", "--jobs", dest="jobs", type=int, default=None, help="worker threads (Forkline)")
    v_fuzz.add_argument("--clock", default=None, help="clock port name (Forkline fuzz)")
    v_fuzz.add_argument("--reset", default=None, help="reset port name (Forkline fuzz)")
    v_fuzz.add_argument("--xguard", action="store_true", help="enable X-propagation guard (Forkline fuzz)")
    v_fuzz.add_argument("--target", default=None, help="target signal or coverpoint (Forkline fuzz)")
    v_fuzz.add_argument("--emit-tb", dest="emit_tb", default=None, metavar="PATH", help="emit VHDL reproducer testbench (Forkline fuzz)")
    v_fuzz.add_argument("--emit-wave", dest="emit_wave", default=None, metavar="PATH", help="emit counterexample waveform (Forkline fuzz)")
    v_fuzz.add_argument("--cov", default=None, metavar="PATH", help="write .fcov.json coverage report (Forkline fuzz)")
    v_fuzz.add_argument("--oracle", choices=("nvc", "ghdl"), default=None, help="replay Forkline reproducer TB on an oracle simulator")
    v_fuzz.set_defaults(func=_need_tb(cmd_fuzz))

    v_cover = vsub.add_parser(
        "cover",
        help="run seeds until coverage v2 goals are met, or merge/export code coverage (.ncdb/.fcov.json)",
        description="run seeds until coverage v2 goals are met, or merge/export code coverage (.ncdb/.fcov.json)",
    )
    add_run_args(v_cover, candidates=True)
    v_cover.add_argument(
        "--max-seeds",
        dest="max_seeds",
        type=int,
        default=8,
        help="maximum seeds to run (default 8; default seed set is 1..max-seeds)",
    )
    v_cover.add_argument(
        "--seeds",
        type=parse_seeds,
        default=None,
        help="A..B, comma list, or mix (1..10,42); default 1..max-seeds",
    )
    v_cover.add_argument(
        "--merge",
        nargs="+",
        default=None,
        metavar="PATH",
        help="merge .ncdb files or directories into --out (requires nvc or fork)",
    )
    v_cover.add_argument(
        "--ncdb",
        action="append",
        default=[],
        metavar="PATH",
        help="input .ncdb file or directory (repeatable)",
    )
    v_cover.add_argument(
        "-o",
        "--out",
        default=None,
        metavar="PATH",
        help="output merged .ncdb path (default: build/tbf-cover/<sim>/merged.ncdb)",
    )
    v_cover.add_argument(
        "--merge-mode",
        dest="merge_mode",
        choices=("union", "intersect"),
        default="union",
        help="NVC coverage merge mode (default: union)",
    )
    v_cover.add_argument(
        "--cobertura",
        default=None,
        metavar="PATH",
        help="export Cobertura XML report to PATH",
    )
    v_cover.add_argument(
        "--html",
        default=None,
        metavar="DIR",
        help="generate NVC HTML coverage report directory at DIR",
    )
    v_cover.add_argument(
        "--exclude-file",
        dest="exclude_file",
        default=None,
        metavar="PATH",
        help="coverage waivers / exclude file for --html",
    )
    v_cover.add_argument(
        "--per-file",
        dest="per_file",
        action="store_true",
        help="include per-file HTML coverage pages",
    )
    v_cover.add_argument(
        "--relative",
        default=None,
        metavar="DIR",
        help="base directory for relative filenames in --cobertura",
    )

    def _cmd_verify_cover(args: argparse.Namespace) -> int:
        if any(getattr(args, k, None) for k in ("merge", "ncdb", "cobertura", "html")):
            from .cover_code import cmd_cover_code

            return cmd_cover_code(args)
        return _need_tb(cmd_cover)(args)

    v_cover.set_defaults(func=_cmd_verify_cover)

    v_shrink = vsub.add_parser("shrink", help="delta-debug a failing rig script to a 1-minimal op list")
    add_run_args(v_shrink)
    v_shrink.add_argument("--script", required=True, help="failing rig script to reduce")
    add_out_args(v_shrink, help="directory for shrunk.script (default: <workdir>/shrunk)")
    v_shrink.set_defaults(func=_need_tb(cmd_shrink))

    v_fault = vsub.add_parser("fault", help="stuck-at via TBF_CAP_FAULT, Forkline native fault/mutate, or source-mutation fallback")
    add_run_args(v_fault, candidates=True)
    v_fault.add_argument("--spec", default=None, help="JSON fault spec (default: sa0/sa1 on --signal)")
    v_fault.add_argument("--signal", default=None, help="signal to stick or include (non-Forkline default: q)")
    v_fault.add_argument("--value", default="0", help="0 is stuck-at-0; 1 is stuck-at-1")
    v_fault.add_argument("--mutate", action="store_true", help="force the source-mutation fallback")
    v_fault.add_argument("--dut", default=None, help="VHDL file to mutate (default: examples/dut/fault_toy.vhd)")
    v_fault.add_argument("--model", choices=("seu", "sa0", "sa1", "set"), default=None, help="Forkline fault model")
    v_fault.add_argument("--scope", default=None, help="hierarchy scope filter (Forkline)")
    v_fault.add_argument("--include", default=None, help="signal include pattern (Forkline)")
    v_fault.add_argument("--at", default=None, help="fault injection timestamp, e.g. 50ns (Forkline)")
    v_fault.add_argument("--detect", default=None, help="detection signal or assertion expression (Forkline)")
    v_fault.add_argument("--coi-prune", dest="coi_prune", action=argparse.BooleanOptionalAction, default=True, help="enable/disable Cone-of-Influence fault site pruning (Forkline, default on)")
    camp = v_fault.add_argument_group("adequacy campaign (--campaign)")
    camp.add_argument("--campaign", action="store_true", help="many source mutants plus fork signal faults; mutation score per bench")
    camp.add_argument("--ops", default=None, help="comma-separated operators: rel,inv,rst,andor,const,case,stuck (default all)")
    camp.add_argument("--budget", type=int, default=0, help="max mutants, stratified by operator (default 0: all)")
    camp.add_argument("--seed", type=int, default=1, help="sampling and SEU seed (default 1)")
    camp.add_argument("--sims", default=None, help="comma-separated simulators, or `all` for every available one; verdicts must agree (default: the single --sim)")
    camp.add_argument("--with-tb", dest="with_tb", action="append", default=[], help="another bench that uses --dut (repeatable)")
    camp.add_argument("--no-signals", dest="no_signals", action="store_true", help="skip fork TBF_CAP_FAULT signal faults")
    camp.add_argument("--seu", type=int, default=0, help="extra single-bit upsets per signal at random times (fork only)")
    camp.add_argument("-j", dest="jobs", type=int, default=1, help="parallel runs (default 1)")
    camp.add_argument("--timeout", type=float, default=120.0, help="seconds per run; longer is TIMEOUT, counted as killed")
    camp.add_argument("--min-score", dest="min_score", type=float, default=None, help="exit 1 when any bench/sim score is below this percent")
    camp.add_argument("--elim-equiv", dest="elim_equiv", nargs="?", const="auto", default=None, help="eliminate equivalent mutants via SMT solver on Forkline (auto|z3|bitwuzla|cvc5)")
    camp.add_argument("--eq-cycles", dest="eq_cycles", type=int, default=None, help="equivalence k-induction depth for --elim-equiv (Forkline)")
    camp.add_argument("--eq-bounded", dest="eq_bounded", action="store_true", help="use bounded BMC for --elim-equiv (Forkline)")
    v_fault.set_defaults(func=_need_tb(cmd_fault))

    v_meta = vsub.add_parser(
        "metamorphic",
        help="oracle-free invariance laws across perturbed universes",
    )
    add_run_args(v_meta, require_sim=False)
    v_meta.add_argument(
        "--law",
        default=None,
        choices=("dirty-reset", "clock-skew", "backpressure", "generic-sweep", "cross-sim", "rtl-vs-synth"),
        help="invariance law to check",
    )
    v_meta.add_argument("--rig", default=None, help="rig.yaml used to generate the testbench")
    v_meta.add_argument("--flows", default=None, help="Python module with make_flows() or FLOWS")
    v_meta.add_argument("--flow", action="append", default=[], help="flow name (repeatable)")
    v_meta.add_argument(
        "--history",
        action="append",
        default=[],
        help="dirty-reset: flow to run before the warm-reset probe (repeatable)",
    )
    v_meta.add_argument("--clock", default=None, help="clock-skew: clock name to perturb")
    v_meta.add_argument("--ppm", type=int, default=200, help="clock-skew: parts-per-million (default 200)")
    v_meta.add_argument("--phase-ps", dest="phase_ps", type=int, default=7001, help="clock-skew: prime phase offset")
    v_meta.add_argument("--period-ps", dest="period_ps", type=int, default=None, help="clock-skew: nominal full period")
    v_meta.add_argument("--stall", default=None, help="backpressure: value for g_STALL on the perturbed run")
    v_meta.add_argument("--stall-flow", action="append", default=[], help="backpressure: stalled flow name")
    v_meta.add_argument("--sweep", action="append", default=[], help="generic-sweep: NAME=VALUE for the large side")
    v_meta.add_argument(
        "--sims",
        default=None,
        help=(
            "cross-sim: comma-separated simulators (ghdl, nvc, fork, questa, `all`, "
            "or the optional forkline candidate). Without --rig/--flows, "
            "compare a plain testbench TBF EVT stream"
        ),
    )
    add_out_args(v_meta, help="directory for metamorphic_summary.json")
    v_meta.set_defaults(func=cmd_metamorphic)

    v_whatif = vsub.add_parser(
        "whatif",
        help="counterfactual single-signal forcing from causal_cone (or Forkline CoW `why`)",
    )
    add_run_args(v_whatif, require_sim=True, candidates=True)
    v_whatif.add_argument("--summary", default=None, help="tbf_summary.json with causal_cone (default: <workdir>/tbf_summary.json)")
    v_whatif.add_argument("--signal", action="append", default=None, help="extra suspect signal (repeatable)")
    v_whatif.add_argument("--kinds", default=None, help="comma-separated kinds (default sa0,sa1; hold maps to sa0/sa1)")
    v_whatif.add_argument("--window-ns", dest="window_ns", type=int, default=1000, help="window around the first failure, in ns")
    v_whatif.add_argument("--script", default=None, help="failing rig script; when set, export <workdir>/shrunk.script")
    v_whatif.add_argument("--dut", default=None, help="VHDL file for the mutate fallback when TBF_CAP_FAULT is absent")
    v_whatif.set_defaults(func=_need_tb(cmd_whatif))

    v_rewind = vsub.add_parser(
        "rewind",
        help="soak with no waves; on failure replay with fail.fst and a cone (single-pass flight recorder on forkline)",
    )
    add_run_args(v_rewind, require_sim=True, candidates=True)
    v_rewind.set_defaults(func=_need_tb(cmd_rewind))

    v_formal = vsub.add_parser(
        "formal",
        help="run sby on a .sby file, or export a counterexample replay",
    )
    _add_formal_args(v_formal)
    v_formal.set_defaults(func=cmd_formal)

    v_bisect = vsub.add_parser(
        "bisect",
        help="find the first bad commit for a bench, then the minimal failing hunks",
    )
    v_bisect.add_argument("tb", nargs="?", default=None, help="testbench entity")
    v_bisect.add_argument("--sim", default=None, help="ghdl, nvc, fork or questa; a comma list or `all` bisects on each (default: TBF_SIM, .tbf.yaml, questa)")
    v_bisect.add_argument("--good", required=True, help="a ref where the bench passes")
    v_bisect.add_argument("--bad", default="HEAD", help="a ref where the bench fails (default HEAD)")
    v_bisect.add_argument("-g", dest="generic", action="append", default=[])
    v_bisect.add_argument(
        "--src",
        dest="rel_src",
        action="append",
        default=[],
        help="repo-relative VHDL file run with this tbf (repeatable); default runs each commit's own tbf",
    )
    v_bisect.add_argument("--repo", default=None, help="git repository to bisect (default: this fpga-library)")
    v_bisect.add_argument("--timeout", type=float, default=600.0, help="seconds per probe; a timeout counts as SKIP")
    v_bisect.add_argument("--repeat", type=int, default=1, help="runs per probe; mixed PASS/FAIL is FLAKY")
    v_bisect.add_argument("--no-hunks", dest="no_hunks", action="store_true", help="stop after the commit phase")
    v_bisect.add_argument("--keep-worktree", dest="keep_worktree", action="store_true")
    add_out_args(v_bisect, help="report directory (default: build/bisect/<tb>-<sim>)")
    v_bisect.add_argument("--format", choices=("human", "llm", "json"), default="human")
    v_bisect.set_defaults(func=_need_tb(cmd_bisect))

    v_xsim = vsub.add_parser(
        "xsim",
        help="compare JUnit or tbf_summary fingerprints across two or more sims",
    )
    v_xsim.add_argument(
        "results",
        nargs="+",
        metavar="RESULT",
        help="JUnit XML, tbf_summary.json, or a directory containing one",
    )
    _add_format(v_xsim)
    v_xsim.set_defaults(func=cmd_xsim)

    v_gate = vsub.add_parser(
        "gate",
        help="default pass/fail gate: --repeat flake check + cross-sim verdict match",
    )
    v_gate.add_argument("tb", help="testbench entity name or path")
    v_gate.add_argument("--repeat", type=int, default=2, help="repeat count per sim (default: 2)")
    v_gate.add_argument("--sims", default="auto", help="comma-separated sims or 'auto' (default)")
    v_gate.add_argument("--src", action="append", default=[], help="extra VHDL source")
    v_gate.add_argument("-g", "--generic", action="append", default=[], help="generic override")
    v_gate.add_argument("--workdir", default=None, help="working directory")
    v_gate.add_argument(
        "--require-multi-sim",
        action="store_true",
        help="fail with exit 2 if fewer than 2 simulators are available",
    )
    _add_format(v_gate)
    v_gate.set_defaults(func=cmd_gate)

    v_signoff = vsub.add_parser(
        "signoff",
        help="composite sequential sign-off: run (+triage) -> xsim -> cdc -> chaos -> adequacy -> formal -> [fuzz]",
    )
    _add_signoff_args(v_signoff)
    v_signoff.set_defaults(func=cmd_signoff)

    v_probe = vsub.add_parser(
        "probe",
        help="zero-touch full-design logging/triage via an optional probe tool or Forkline (portable fallback when absent)",
    )
    v_probe.add_argument("tb", help="testbench entity name")
    v_probe.add_argument(
        "--action",
        choices=("tree", "changes", "triage", "why"),
        default="triage",
        help="probe action (default: triage)",
    )
    v_probe.add_argument("--sim", default="nvc", help="simulator backend (default: nvc; supports forkline)")
    v_probe.add_argument("--src", action="append", default=[], help="VHDL source")
    v_probe.add_argument("--workdir", default=None, help="working directory")
    v_probe.add_argument("--sig", default=None, help="signal path for --action why")
    v_probe.add_argument("--time", default=None, help="timestamp for --action why (e.g. 1305ns)")
    _add_format(v_probe)
    v_probe.set_defaults(func=cmd_probe)

    v_cdc = vsub.add_parser(
        "cdc",
        help="static Clock-Domain-Crossing & async-reset analysis via Forkline",
    )
    add_run_args(v_cdc, require_sim=False, candidates=True)
    v_cdc.add_argument(
        "--related-clocks",
        dest="related_clocks",
        action="append",
        default=[],
        help="synchronous clock pair A:B (repeatable)",
    )
    v_cdc.add_argument("--sdc", default=None, metavar="PATH", help="SDC constraints file")
    v_cdc.add_argument("--waive", action="append", default=[], help="CDC waiver rule (repeatable)")
    v_cdc.add_argument(
        "--async-inputs",
        dest="async_inputs",
        action="store_true",
        help="treat primary inputs as asynchronous",
    )
    add_out_args(v_cdc, help="report directory (default: build/tbf-cdc/<top>)")
    v_cdc.set_defaults(func=_need_tb(cmd_cdc))

    v_chaos = vsub.add_parser(
        "chaos",
        help="CoW power-up randomization, X-prop, and BRAM RDW verification via Forkline",
    )
    add_run_args(v_chaos, require_sim=False, candidates=True)
    v_chaos.add_argument("--scope", default=None, help="hierarchy scope filter")
    v_chaos.add_argument("--at", default=None, help="perturbation timestamp (e.g. 20ns)")
    v_chaos.add_argument(
        "--xprop",
        dest="xprop",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="enable/disable X-propagation chaos pairs (default on)",
    )
    v_chaos.add_argument("--rdw", action="store_true", help="check BRAM read-during-write collisions")
    v_chaos.add_argument("--seeds", type=int, default=None, help="number of chaos seeds")
    v_chaos.add_argument("--qual", action="append", default=[], help="qualified reset/enable expression (repeatable)")
    v_chaos.add_argument("--observe", default=None, help="observation signal filter")
    add_out_args(v_chaos, help="report directory (default: build/tbf-chaos/<tb>)")
    v_chaos.set_defaults(func=_need_tb(cmd_chaos))

    v_slice = vsub.add_parser(
        "slice",
        help="dynamic backward causal slice explaining a signal value via Forkline",
    )
    add_run_args(v_slice, require_sim=False, candidates=True)
    v_slice.add_argument("--sig", required=True, help="target signal hierarchical path")
    v_slice.add_argument("--at", default=None, help="query timestamp (default: end of run)")
    v_slice.add_argument("--depth", type=int, default=None, help="maximum causal hop depth")
    v_slice.add_argument("--inject", default=None, help="optional fault-injection signal path")
    v_slice.add_argument("--bit", type=int, default=None, help="bit index for --inject")
    v_slice.add_argument("--at-inject", dest="at_inject", default=None, help="fault-injection timestamp")
    add_out_args(v_slice, help="report directory (default: build/tbf-slice/<tb>)")
    v_slice.set_defaults(func=_need_tb(cmd_slice))

    v_diff = vsub.add_parser(
        "diff",
        help="lockstep CoW golden-vs-faulty timeline divergence analysis via Forkline",
    )
    add_run_args(v_diff, require_sim=False, candidates=True)
    v_diff.add_argument("--inject", required=True, help="signal path to flip in faulty timeline")
    v_diff.add_argument("--bit", type=int, default=None, help="bit index to flip")
    v_diff.add_argument("--at", required=True, help="fault-injection timestamp")
    v_diff.add_argument("--sig", default=None, help="observation signal filter")
    add_out_args(v_diff, help="report directory (default: build/tbf-diff/<tb>)")
    v_diff.set_defaults(func=_need_tb(cmd_diff))

    v_fix = vsub.add_parser(
        "fix",
        help="CEGAR automated single-line VHDL repair synthesis via Forkline",
    )
    add_run_args(v_fix, require_sim=False, candidates=True)
    v_fix.add_argument("--scope", default=None, help="restrict localization to DUT scope")
    v_fix.add_argument("--file", dest="file_filter", default=None, help="restrict edits to files matching substring")
    v_fix.add_argument("--psl", action="store_true", help="verify repairs against -- psl assertions")
    v_fix.add_argument("--prove", action="store_true", help="verify repairs with unbounded k-induction")
    v_fix.add_argument("--solver", choices=("auto", "z3", "bitwuzla", "cvc5"), default="auto", help="SMT solver")
    v_fix.add_argument("--cycles", type=int, default=None, help="max k-induction cycles in --psl mode")
    v_fix.add_argument("--max-candidates", dest="max_candidates", type=int, default=None, help="max patches to test")
    v_fix.add_argument("--all", dest="find_all", action="store_true", help="return up to 5 verified patches")
    v_fix.add_argument("--apply", action="store_true", help="write first verified patch directly to disk")
    add_out_args(v_fix, help="report directory (default: build/tbf-fix/<top>)")
    v_fix.set_defaults(func=_need_tb(cmd_fix))

    v_mine = vsub.add_parser(
        "mine",
        help="mine dynamic RTL invariants & emit synthesizable hardware monitors via Forkline",
    )
    add_run_args(v_mine, require_sim=False, candidates=True)
    v_mine.add_argument("--scope", default=None, help="target DUT scope")
    v_mine.add_argument("--clock", default=None, help="clock signal name")
    v_mine.add_argument("--reset", default=None, help="reset signal name")
    v_mine.add_argument("--start", default=None, help="observation start time")
    v_mine.add_argument("--rank-mutants", dest="rank_mutants", action="store_true", help="rank mined invariants against mutants")
    v_mine.add_argument("--max-mutants", dest="max_mutants", type=int, default=None, help="max mutants for ranking")
    v_mine.add_argument("--emit-hw-monitor", dest="emit_hw_monitor", default=None, metavar="PATH", help="emit VHDL-2008 monitor file")
    v_mine.add_argument("--monitor-entity", dest="monitor_entity", default=None, help="entity name for emitted monitor")
    v_mine.add_argument("--top-n", dest="top_n", type=int, default=None, help="top N invariants in monitor")
    add_out_args(v_mine, help="report directory (default: build/tbf-mine/<tb>)")
    v_mine.set_defaults(func=_need_tb(cmd_mine))

    v_hw_replay = vsub.add_parser(
        "hw-replay",
        help="replay VCD/CSV/JSON silicon captures against RTL or emit VHDL replay bench via Forkline",
    )
    add_run_args(v_hw_replay, require_sim=False, candidates=True)
    v_hw_replay.add_argument("--capture", required=True, metavar="PATH", help="input VCD, CSV, or JSON capture file")
    v_hw_replay.add_argument("--scope", default=None, help="capture signal scope prefix")
    v_hw_replay.add_argument("--tick-ns", dest="tick_ns", type=int, default=None, help="sample period in ns for CSV")
    v_hw_replay.add_argument("--start", default=None, help="capture start time")
    v_hw_replay.add_argument("--skip", type=int, default=None, help="initial samples to skip")
    v_hw_replay.add_argument("--map", dest="maps", action="append", default=[], metavar="CAP=PORT", help="capture-to-port mapping (repeatable)")
    v_hw_replay.add_argument("--emit-tb", dest="emit_tb", default=None, metavar="PATH", help="write standalone VHDL replay TB")
    add_out_args(v_hw_replay, help="report directory (default: build/tbf-hw-replay/<top>)")
    v_hw_replay.set_defaults(func=cmd_hw_replay)

    v_eq = vsub.add_parser(
        "eq",
        help="formal combinational & sequential RTL equivalence checking via Forkline",
    )
    add_run_args(v_eq, positional_tb=False, require_sim=False, candidates=True)
    v_eq.add_argument("--ref", required=True, help="reference RTL entity name")
    v_eq.add_argument("--impl", required=True, help="implementation RTL entity name")
    v_eq.add_argument("--ref-arch", dest="ref_arch", default=None, help="reference architecture name")
    v_eq.add_argument("--impl-arch", dest="impl_arch", default=None, help="implementation architecture name")
    v_eq.add_argument("--cycles", type=int, default=10, help="bounded/k-induction depth (default: 10)")
    v_eq.add_argument("--prove", action="store_true", help="unbounded k-induction equivalence proof")
    v_eq.add_argument("--output", action="append", default=[], help="restrict comparison to output port (repeatable)")
    v_eq.add_argument("--clock", default=None, help="primary clock port name")
    v_eq.add_argument("--solver", choices=("auto", "z3", "bitwuzla", "cvc5"), default="auto", help="SMT solver")
    v_eq.add_argument("--no-solve", dest="no_solve", action="store_true", help="emit SMT-LIB2 miter only")
    add_out_args(v_eq, help="report directory (default: build/tbf-eq/<ref>_vs_<impl>)")
    v_eq.set_defaults(func=cmd_eq)

    v_close = vsub.add_parser(
        "close",
        help="SMT-guided coverage hole closure & stimulus generation via Forkline",
    )
    add_run_args(v_close, require_sim=False, candidates=True)
    v_close.add_argument("--cov", required=True, metavar="PATH", help="input .fcov.json coverage report")
    v_close.add_argument("--cycles", type=int, default=10, help="bounded reachability depth (default: 10)")
    v_close.add_argument("--solver", choices=("auto", "z3", "bitwuzla", "cvc5"), default="auto", help="SMT solver")
    v_close.add_argument("--no-solve", dest="no_solve", action="store_true", help="emit SMT-LIB2 queries without solving")
    v_close.add_argument("--out-dir", dest="out_dir", default=None, metavar="DIR", help="output directory for witnesses")
    add_out_args(v_close, help="witness output directory")
    v_close.set_defaults(func=_need_tb(cmd_close))

    configs = sub.add_parser("configs", help="generic profiles, sweeps, and grouped runs")
    configs_sub = configs.add_subparsers(dest="configs_cmd", required=True, metavar="<subcommand>", parser_class=TbfArgumentParser)
    show = configs_sub.add_parser("show", help="print generics for one profile")
    show.add_argument("profile_yaml")
    show.add_argument("profile")
    show.set_defaults(func=_cmd_configs_show)
    sweep = configs_sub.add_parser("sweep", help="expand a sweep and validate generics")
    sweep.add_argument("profile_yaml")
    sweep.add_argument("--entity", default=None, help="VHDL entity used to validate generic names and types")
    mode = sweep.add_mutually_exclusive_group()
    mode.add_argument("--pairwise", action="store_true", help="all-pairs covering array (default)")
    mode.add_argument("--full", action="store_true", help="full cartesian product")
    sweep.add_argument("--format", choices=("json", "table"), default="table")
    sweep.add_argument("--seed", type=int, default=0)
    sweep.set_defaults(func=_cmd_configs_sweep)
    run_cfg = configs_sub.add_parser("run", help="run one tbf invocation per config")
    add_run_args(run_cfg)
    run_cfg.add_argument("profile_yaml")
    run_cfg.add_argument("--pairwise", action="store_true", help="all-pairs sweep (default when a sweep is present)")
    run_cfg.add_argument("--full", action="store_true", help="full cartesian product")
    run_cfg.add_argument("-j", dest="jobs", type=int, default=None)
    run_cfg.add_argument("--entity", default=None)
    run_cfg.add_argument("--seed", type=int, default=0)
    run_cfg.set_defaults(func=_cmd_configs_run)

    cosim = sub.add_parser("cosim", help="co-simulation helpers (serve is the tbf entry; run stays on tbf_cosim)")
    cosim_sub = cosim.add_subparsers(dest="cosim_cmd", required=True, metavar="<subcommand>", parser_class=TbfArgumentParser)
    serve = cosim_sub.add_parser("serve", help="answer co-sim calls until BYE or idle")
    serve.add_argument("--workdir", default=".")
    serve.add_argument("--mode", default="auto")
    serve.add_argument("--handlers", action="append", default=[])
    serve.add_argument("--call-timeout", type=float, default=10.0)
    serve.add_argument("--idle-timeout", type=float, default=30.0)
    serve.set_defaults(func=_cmd_cosim_serve)

    env = sub.add_parser("env", help="inspect simulators, the elab cache, sources, or the host")
    env_sub = env.add_subparsers(dest="env_cmd", required=True, metavar="<subcommand>", parser_class=TbfArgumentParser)
    env_sims = env_sub.add_parser("sims", help="list simulators")
    _add_format(env_sims)
    env_sims.set_defaults(func=_cmd_sims)
    env_cache = env_sub.add_parser("cache", help="print tbf library cache directories")
    _add_format(env_cache)
    env_cache.add_argument(
        "--memo",
        action="store_true",
        dest="memo",
        help="show verdict memo records instead of library caches",
    )
    env_cache.set_defaults(func=_cmd_cache)
    env_sources = env_sub.add_parser("sources", help="list the VHDL compile manifest")
    env_sources.add_argument("--hal", choices=("portable", "nvc"), default="portable")
    _add_format(env_sources)
    env_sources.set_defaults(func=_cmd_env_sources)
    env_doctor = env_sub.add_parser("doctor", help="report simulators and whether fork NVC exposes tbf_abi_v1")
    _add_format(env_doctor)
    env_doctor.set_defaults(func=_cmd_env_doctor)
    env_completion = env_sub.add_parser(
        "completion",
        help="print or install shell tab-completion (bash/zsh/fish/powershell)",
    )
    env_completion.add_argument(
        "shell",
        nargs="?",
        choices=("bash", "zsh", "fish", "powershell"),
        default=None,
        help="target shell (default: auto-detected from $SHELL)",
    )
    env_completion.add_argument(
        "--install",
        action="store_true",
        help="install completion hook into your shell profile/completions dir",
    )
    env_completion.set_defaults(func=cmd_env_completion)

    # Backward-compatible aliases (one release cycle). They accept the old flags.
    sims = sub.add_parser("sims", help="deprecated: use `tbf env sims`")
    _add_format(sims)
    sims.set_defaults(func=_alias(_cmd_sims, "tbf sims", "tbf env sims"))

    cache = sub.add_parser("cache", help="deprecated: use `tbf env cache`")
    _add_format(cache)
    cache.set_defaults(func=_alias(_cmd_cache, "tbf cache", "tbf env cache"))

    new = sub.add_parser("new", help="deprecated: use `tbf gen tb`")
    new.add_argument("dut", help="path to the DUT VHDL source")
    new.add_argument("--entity", default=None, help="entity name when the file has several")
    add_out_args(new, help="directory for tb_<entity>.vhd (default: cwd)")
    new.add_argument("--force", action="store_true", help="overwrite an existing testbench")
    new.add_argument(
        "--regs",
        default=None,
        help="*.regs.yaml map; emit tbf_run(\"reset_defaults\") expects for each readable register's reset value (default 0)",
    )
    new.set_defaults(func=_alias(cmd_new, "tbf new", "tbf gen tb"))

    riggen = sub.add_parser("riggen", help="deprecated: use `tbf gen rig`")
    riggen.add_argument("yaml", help="rig description")
    add_out_args(riggen, help="output VHDL (default: stdout)")
    riggen.add_argument("--check", action="store_true", help="validate only")
    riggen.add_argument("--emit-psl", action="store_true", help="emit PSL comments instead of VHDL")
    riggen.set_defaults(func=_alias(cmd_riggen, "tbf riggen", "tbf gen rig"))

    meta = sub.add_parser("meta", help="deprecated: use `tbf gen regs`")
    meta.add_argument("yaml", help="register map (*.regs.yaml)")
    meta.add_argument("--vhdl", default=None, help="output VHDL package")
    meta.add_argument("--python", default=None, help="output Python module")
    add_out_args(meta, help="write <name>_regs_pkg.vhd and <name>_regs.py here")
    meta.set_defaults(func=_alias(cmd_meta, "tbf meta", "tbf gen regs"))

    shrink = sub.add_parser("shrink", help="deprecated: use `tbf verify shrink`")
    add_run_args(shrink)
    shrink.add_argument("--script", required=True, help="failing rig script to reduce")
    add_out_args(shrink, help="directory for shrunk.script (default: <workdir>/shrunk)")
    shrink.set_defaults(func=_alias(_need_tb(cmd_shrink), "tbf shrink", "tbf verify shrink"))

    fuzz = sub.add_parser("fuzz", help="deprecated: use `tbf verify fuzz`")
    add_run_args(fuzz)
    fuzz.add_argument("--script", default=None, help="seed rig script")
    add_out_args(fuzz, help="summary and kept scripts (default: <workdir>/fuzz)")
    fuzz.add_argument("--iterations", type=int, default=12)
    fuzz.add_argument("--seed", type=int, default=1)
    fuzz.add_argument("--unit", default="can_ctrl", help="substring used to filter coverage bins")
    fuzz.set_defaults(func=_alias(_need_tb(cmd_fuzz), "tbf fuzz", "tbf verify fuzz"))

    fault = sub.add_parser("fault", help="deprecated: use `tbf verify fault`")
    add_run_args(fault)
    fault.add_argument("--spec", default=None, help="JSON fault spec (default: sa0/sa1 on --signal)")
    fault.add_argument("--signal", default="q")
    fault.add_argument("--value", default="0", help="0 is stuck-at-0; 1 is stuck-at-1")
    fault.add_argument("--mutate", action="store_true", help="force the source-mutation fallback")
    fault.add_argument("--dut", default=None, help="VHDL file to mutate (default: examples/dut/fault_toy.vhd)")
    fault.set_defaults(func=_alias(_need_tb(cmd_fault), "tbf fault", "tbf verify fault"))

    whatif = sub.add_parser("whatif", help="alias of `tbf verify whatif`")
    add_run_args(whatif, require_sim=True, candidates=True)
    whatif.add_argument("--summary", default=None, help="tbf_summary.json with causal_cone (default: <workdir>/tbf_summary.json)")
    whatif.add_argument("--signal", action="append", default=None, help="extra suspect signal (repeatable)")
    whatif.add_argument("--kinds", default=None, help="comma-separated kinds (default sa0,sa1; hold maps to sa0/sa1)")
    whatif.add_argument("--window-ns", dest="window_ns", type=int, default=1000, help="window around the first failure, in ns")
    whatif.add_argument("--script", default=None, help="failing rig script; when set, export <workdir>/shrunk.script")
    whatif.add_argument("--dut", default=None, help="VHDL file for the mutate fallback when TBF_CAP_FAULT is absent")
    whatif.set_defaults(func=_need_tb(cmd_whatif))

    rewind = sub.add_parser("rewind", help="alias of `tbf verify rewind`")
    add_run_args(rewind, require_sim=True, candidates=True)
    rewind.set_defaults(func=_need_tb(cmd_rewind))

    formal = sub.add_parser("formal", help="alias of `tbf verify formal`")
    _add_formal_args(formal)
    formal.set_defaults(func=cmd_formal)

    signoff = sub.add_parser("signoff", help="alias of `tbf verify signoff`")
    _add_signoff_args(signoff)
    signoff.set_defaults(func=cmd_signoff)

    mutate = sub.add_parser("mutate", help="deprecated: use `tbf verify fault --mutate`")
    add_run_args(mutate)
    mutate.add_argument("--signal", default="q")
    mutate.add_argument("--value", default="0")
    mutate.add_argument("--dut", default=None)
    mutate.set_defaults(func=_alias(_need_tb(cmd_fault), "tbf mutate", "tbf verify fault --mutate"), mutate=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    global _MEMO_TRACER
    raw = list(argv) if argv is not None else list(sys.argv[1:])
    start_cwd = Path.cwd()
    if raw[:1] == ["_complete"]:
        return cmd_internal_complete(raw[1:], start_cwd=start_cwd)
    if not raw:
        from .human_fmt import should_use_color
        from .ux import safe_console_text

        print(safe_console_text(format_project_guide(start_cwd=start_cwd, color=should_use_color())))
        return 0
    if len(raw) == 1 and raw[0] in ("verify", "gen", "env", "configs", "cosim"):
        from .human_fmt import should_use_color
        from .ux import safe_console_text

        print(safe_console_text(format_group_guide(raw[0], start_cwd=start_cwd, color=should_use_color())))
        return 0
    if ("--memo" in raw or os.environ.get("TBF_MEMO") == "1") and "--no-memo" not in raw and raw[:1] == ["run"]:
        from . import memo as _memo

        _MEMO_TRACER = _memo.PyTracer([Path(__file__).resolve().parents[1]])
        _MEMO_TRACER.start()
    try:
        parser = build_parser()
        args = parser.parse_args(argv)
        if getattr(args, "watch", False) or getattr(args, "watch_once", False):
            from .commands import run_watch_loop

            fwd = [a for a in raw if a not in ("--watch", "--watch-once")]
            if not any(a == "--format" or a.startswith("--format=") for a in fwd):
                fwd.extend(["--format", "card"])
            if "--memo" not in fwd and "--no-memo" not in fwd:
                fwd.append("--memo")
            wpaths = [Path(s) for s in (getattr(args, "src", None) or [])] or [start_cwd]
            return run_watch_loop(
                str(getattr(args, "tb", None) or "workspace"),
                fwd,
                wpaths,
                start_cwd=start_cwd,
                max_runs=1 if getattr(args, "watch_once", False) else 0,
            )
        if (
            getattr(args, "cmd", None) == "run"
            and not any(a == "--format" or a.startswith("--format=") for a in raw)
            and sys.stdout.isatty()
            and not os.environ.get("TBF_NO_CARD")
            and not getattr(args, "list_tests", False)
            and not getattr(args, "suite_list", False)
        ):
            args.format = "card"
        if hasattr(args, "sim"):
            args._sim_explicit = args.sim
        if getattr(args, "verify_cmd", None) in ("formal", "signoff") or getattr(args, "cmd", None) in ("formal", "signoff"):
            pass
        elif getattr(args, "verify_cmd", None) in (
            "cdc",
            "chaos",
            "slice",
            "diff",
            "fix",
            "mine",
            "hw-replay",
            "eq",
            "close",
        ):
            args.sim = getattr(args, "_sim_explicit", None) or "forkline"
        else:
            apply_default_sim(args)
        resolve_tb(args)
        resolve_out(args)
        _resolve_run_paths(args, start_cwd)
        return int(args.func(args) or 0)
    finally:
        tracer = _MEMO_TRACER
        _MEMO_TRACER = None
        if tracer is not None:
            tracer.stop()


def run(tb: str, *flags: str, sim: str | None = None) -> int:
    """Compile and run a testbench. Returns the process exit code.

    ``sim=None`` uses the default simulator (``TBF_SIM``, ``.tbf.yaml``, questa).
    """
    return main(["run", tb, *(["--sim", sim] if sim else []), *flags])
