"""Stuck-at fault runs: fork ``TBF_CAP_FAULT`` or a source-mutation fallback."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from tbf_flow.runner import _default_runner

from tbf._common import emit_format, move_aside as _move_aside, read_verdict, repo_root

from .mutate import write_mutant

__all__ = [
    "FaultVerdict",
    "cmd_fault",
    "run_fault_spec",
    "run_mutate_force",
]

FaultVerdict = str  # "KILL" | "SURVIVE" | "INVALID"


def _claim_dir(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _move_aside(path)
    path.mkdir(parents=True, exist_ok=False)
    return path


def _generic_list(generics: dict[str, str] | list[str] | None) -> list[str]:
    if not generics:
        return []
    if isinstance(generics, dict):
        return [f"{key}={value}" for key, value in generics.items()]
    return [str(item) for item in generics]


def _call_runner(runner, cmd: list[str], env: dict[str, str], scrub: tuple[str, ...] = ()) -> tuple[int, str]:
    keys = list(dict.fromkeys([*env.keys(), *scrub]))
    saved = {key: os.environ.get(key) for key in keys}
    for key in scrub:
        os.environ.pop(key, None)
    os.environ.update(env)
    try:
        if runner is None:
            return _default_runner(cmd)
        try:
            return runner(cmd, dict(os.environ))
        except TypeError:
            return runner(cmd)
    finally:
        for key, previous in saved.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


# A refused or missing simulator license says nothing about the bench.
_LICENSE_RE = re.compile(
    r"License checkout has been disallowed|Unable to checkout|FLEXnet Licensing error"
    r"|Invalid license|license (?:error|failure)|No license (?:found|available)",
    re.IGNORECASE,
)
# Questa only warns about a static out-of-range index and runs anyway; GHDL
# and NVC reject the same source at analysis.
_STATIC_RANGE_RE = re.compile(r"\((?:vcom|vopt|vlog)-1152\)")


_INFRA_LOGS = ("*.log", "transcript", "*/*.log", "*/transcript")


def infra_reason(text: str, workdir: Path) -> str | None:
    """Return ``"license"`` or ``"static-range"`` when a run must count as INVALID."""
    blobs = [text or ""]
    root = Path(workdir)
    for pattern in _INFRA_LOGS:
        for path in sorted(root.glob(pattern)):
            try:
                if path.is_file() and path.stat().st_size < 4_000_000:
                    blobs.append(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
    blob = "\n".join(blobs)
    if _LICENSE_RE.search(blob):
        return "license"
    if _STATIC_RANGE_RE.search(blob):
        return "static-range"
    return None


def _verdict(rc: int, text: str, workdir: Path) -> FaultVerdict:
    if infra_reason(text, workdir):
        return "INVALID"
    if rc == 2 or not (Path(workdir) / "tbf_summary.json").is_file():
        return "INVALID"
    blob = text or ""
    if "tbf: FAIL" in blob or "TBF RESULT FAIL" in blob:
        return "KILL"
    if "tbf: PASS" in blob or "TBF RESULT PASS" in blob:
        return "SURVIVE"
    result = read_verdict(workdir)
    if result["status"] == "FAIL":
        return "KILL"
    if result["status"] == "PASS" and rc == 0:
        return "SURVIVE"
    data = result.get("data") or {}
    if rc == 0 and not data.get("error"):
        return "SURVIVE"
    if rc == 1:
        return "KILL"
    return "INVALID"


def _run_cmd(
    tb: str,
    sim: str,
    workdir: Path,
    *,
    src: list[str] | None,
    generics: dict[str, str] | list[str] | None,
    accel: str | None,
    extra_env: dict[str, str],
    scrub: tuple[str, ...] = (),
    runner=None,
) -> FaultVerdict:
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "tbf", "run", tb, "--sim", sim, "--workdir", str(workdir)]
    if accel is not None:
        cmd.extend(["--accel", accel])
    for item in _generic_list(generics):
        cmd.extend(["-g", item])
    for item in src or []:
        cmd.extend(["--src", str(item)])
    rc, text = _call_runner(runner, cmd, extra_env, scrub=scrub)
    return _verdict(rc, text, workdir)


def run_fault_spec(
    tb: str,
    sim: str,
    workdir: str | Path,
    spec_json: str | dict,
    *,
    src: list[str] | None = None,
    generics: dict[str, str] | list[str] | None = None,
    accel: str = "on",
    runner=None,
) -> FaultVerdict:
    """Run ``tb`` with ``TBF_FAULT_SPEC`` set. Restore the environment afterwards."""
    if isinstance(spec_json, dict):
        spec = json.dumps(spec_json, separators=(",", ":"))
    else:
        spec = str(spec_json)
    return _run_cmd(
        tb,
        sim,
        Path(workdir),
        src=src,
        generics=generics,
        accel=accel if sim in ("fork", "forkline") else None,
        extra_env={"TBF_FAULT_SPEC": spec},
        runner=runner,
    )


def _source_list(tb: str, src: list[str] | None) -> list[str]:
    if src:
        return [str(Path(item).resolve()) for item in src]
    from .sources import tb_sources

    return list(tb_sources(tb))


def _matches_source(listed: Path, source: Path) -> bool:
    if listed.name == source.name:
        return True
    try:
        return listed.resolve() == source.resolve()
    except OSError:
        return False


def run_mutate_force(
    tb: str,
    sim: str,
    workdir: str | Path,
    source: Path,
    signal: str,
    value: str,
    *,
    src: list[str] | None = None,
    generics: dict[str, str] | list[str] | None = None,
    runner=None,
) -> FaultVerdict:
    """Copy sources, force ``signal`` to ``value`` in the matching file, and run."""
    workdir = Path(workdir)
    listed = _source_list(tb, src)
    source = Path(source)
    root = _claim_dir(workdir / "mutate_src")
    copied: list[Path] = []
    target: Path | None = None
    for item in listed:
        origin = Path(item)
        dest = root / origin.name
        if dest.exists():
            _move_aside(dest)
        shutil.copy2(origin, dest)
        copied.append(dest)
        if _matches_source(origin, source):
            target = dest
    if target is None:
        raise ValueError(f"source {source} is not in the --src list")
    write_mutant(target, target, signal=signal, value=value)
    accel = "off" if sim == "fork" else None
    return _run_cmd(
        tb,
        sim,
        workdir / "mutate_run",
        src=[str(path) for path in copied],
        generics=generics,
        accel=accel,
        extra_env={},
        scrub=("TBF_FAULT_SPEC", "TBF_FAULT_CAMPAIGN"),
        runner=runner,
    )


def _spec_for(signal: str, value: str, spec: str | None) -> str:
    if spec:
        return spec
    kind = "sa1" if str(value).strip() in {"1", "'1'", "sa1"} else "sa0"
    return json.dumps({"kind": kind, "signal": signal}, separators=(",", ":"))


def cmd_fault(args) -> int:
    """CLI entry for ``tbf fault`` and ``tbf mutate``."""
    if getattr(args, "sim", None) == "forkline":
        from .commands.forkline_cmds import cmd_forkline_fault

        return cmd_forkline_fault(args)

    from tbf_cosim.sims import tbf_lib_dir

    if getattr(args, "campaign", False):
        from .campaign import cmd_campaign

        return cmd_campaign(args)
    tb = args.tb
    sim = args.sim
    workdir = Path(args.workdir) if getattr(args, "workdir", None) else repo_root() / "build" / "tbf-fault" / tb
    signal = getattr(args, "signal", None) or "q"
    value = getattr(args, "value", None)
    if value is None:
        value = "0"
    mutate = bool(getattr(args, "mutate", False)) or sim != "fork"
    src = list(args.src) if getattr(args, "src", None) else None
    generics = list(args.generic) if getattr(args, "generic", None) else None
    if mutate:
        dut = getattr(args, "dut", None)
        source = Path(dut) if dut else tbf_lib_dir() / "examples" / "dut" / "fault_toy.vhd"
        verdict = run_mutate_force(
            tb, sim, workdir, source, signal, str(value), src=src, generics=generics
        )
        mode = "mutate"
    else:
        spec = _spec_for(signal, str(value), getattr(args, "spec", None))
        verdict = run_fault_spec(
            tb, sim, workdir, spec, src=src, generics=generics, accel="on"
        )
        mode = "cap"
    line = f"tbf: fault {verdict} mode={mode} tb={tb} sim={sim}"
    data = {"status": verdict, "mode": mode, "tb": tb, "sim": sim}
    emit_format(getattr(args, "format", "human"), [line], data)
    if verdict == "INVALID":
        return 2
    return 0
