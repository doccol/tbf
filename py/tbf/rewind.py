"""Soak without waves, then replay a failure with fail.fst and a cone path.

``tbf run --rewind``, ``tbf verify rewind``, and the alias ``tbf rewind`` all
call :func:`run_rewind`. The default mode is ``elab-cache`` on every simulator.
Linux fork copy-on-write is reported only when this process still holds a live
checkpoint (``TBF_CAP_CKPT`` plus open ``TBF_CKPT_IN`` / ``TBF_CKPT_OUT``).
The checkpoint API does not keep an on-disk image after the parent exits, so
a finished soak always degrades to an elab-cached ``tbf run``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from tbf._common import move_aside

__all__ = [
    "RewindResult",
    "cmd_rewind",
    "cmd_run_rewind",
    "run_rewind",
    "select_mode",
    "wave_enabled",
    "waves_requested",
]

_WAVE_OFF = {"0", "off", "no"}


def waves_requested() -> bool:
    """True unless ``TBF_WAVE`` is ``0``, ``off``, or ``no`` (default on)."""
    return os.environ.get("TBF_WAVE", "1").strip().lower() not in _WAVE_OFF


def wave_enabled() -> bool:
    """Same check as :func:`waves_requested`."""
    return waves_requested()


def _ckpt_advertised() -> bool:
    raw = os.environ.get("TBF_CAP_CKPT", "").strip().lower()
    if raw and raw not in {"0", "false", "no", "off"}:
        return True
    caps = os.environ.get("TBF_CAPS", "").strip()
    if not caps:
        return False
    try:
        return bool(int(caps, 0) & 0x2)
    except ValueError:
        return False


def _live_checkpoint() -> bool:
    """True only while this process still holds the forkserver pipes."""
    if os.name == "nt" or not sys.platform.startswith("linux"):
        return False
    for key in ("TBF_CKPT_IN", "TBF_CKPT_OUT"):
        raw = os.environ.get(key, "").strip()
        if not raw.isdigit():
            return False
        try:
            os.fstat(int(raw))
        except OSError:
            return False
    return True


def select_mode(sim: str) -> str:
    """``forkline_flight_recorder`` on forkline, ``cow`` on live fork checkpoint, else ``elab-cache``."""
    if sim == "forkline":
        return "forkline_flight_recorder"
    if sim == "fork" and _ckpt_advertised() and _live_checkpoint():
        return "cow"
    return "elab-cache"


@dataclass
class RewindResult:
    mode: str
    failed: bool
    fail_ns: int | None
    soak_wall_s: float
    replay_wall_s: float
    wave_file: str | None
    cone_path: str | None
    replay_workdir: Path | None
    line: str

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "failed": self.failed,
            "fail_ns": self.fail_ns,
            "soak_wall_s": self.soak_wall_s,
            "replay_wall_s": self.replay_wall_s,
            "wave_file": self.wave_file,
            "cone_path": self.cone_path,
            "replay_workdir": None if self.replay_workdir is None else str(self.replay_workdir),
            "line": self.line,
        }


def _child_env(**updates: str | None) -> dict[str, str]:
    env = {str(key): str(value) for key, value in os.environ.items()}
    for key, value in updates.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def _read_summary(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _fail_ns(summary: dict | None) -> int | None:
    if not summary or "first_fail_ns" not in summary:
        return None
    try:
        return int(summary["first_fail_ns"])
    except (TypeError, ValueError):
        return None


def _write_summary(workdir: Path, data: dict) -> None:
    dest = workdir / "tbf_summary.json"
    if dest.exists():
        move_aside(dest)
    dest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _inner_cmd(
    tb: str,
    sim: str,
    slot: Path,
    src: list[str] | None,
    generics: list[str] | None,
    accel: str | None,
    extra_args: list[str] | None,
    *,
    stop_time: str | None = None,
    legacy: bool = False,
) -> list[str]:
    cmd = [sys.executable, "-m", "tbf", "run", tb, "--sim", sim, "--workdir", str(slot)]
    if accel:
        cmd.extend(["--accel", accel])
    if stop_time and "--stop-time" not in (extra_args or []):
        cmd.extend(["--stop-time", stop_time])
    if legacy and "--legacy" not in (extra_args or []):
        cmd.append("--legacy")
    for item in generics or []:
        cmd.extend(["-g", item])
    for item in src or []:
        cmd.extend(["--src", item])
    for item in extra_args or []:
        if item == "--rewind":
            continue
        cmd.append(item)
    return cmd


def _default_runner(cmd: list[str], env: dict) -> tuple[int, str]:
    cwd = None
    try:
        from tbf._common import repo_root

        cwd = str(repo_root())
    except Exception:
        cwd = None
    proc = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True)
    text = (proc.stdout or "") + (proc.stderr or "")
    return int(proc.returncode), text


def _copy_wave(src: Path, dest: Path) -> str | None:
    if not src.is_file():
        return None
    if dest.exists():
        move_aside(dest)
    shutil.copy2(src, dest)
    return str(dest)


def run_rewind(
    tb: str,
    sim: str,
    workdir: Path,
    *,
    src: list[str] | None = None,
    generics: list[str] | None = None,
    accel: str | None = None,
    format: str = "human",
    extra_args: list[str] | None = None,
    stop_time: str | None = None,
    legacy: bool = False,
    start_cwd: Path | None = None,
    runner=None,
) -> tuple[int, RewindResult]:
    """Soak in ``workdir/rewind_soak`` with waves off. Replay only on rc 1.

    ``runner(cmd, env) -> (rc, text)`` replaces the inner ``tbf run``. The
    inner argv never contains ``--rewind``. ``format`` is for the caller;
    the inner run stays on the default human summary file.
    """
    del format  # outer emit_format owns presentation
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    mode = select_mode(sim)
    soak_dir = workdir / "rewind_soak"
    replay_dir = workdir / "rewind_replay"
    soak_dir.mkdir(parents=True, exist_ok=True)
    run = runner or _default_runner

    if sim == "forkline":
        woe_dest = (workdir / "fail.vcd").resolve()
        if woe_dest.exists():
            move_aside(woe_dest)
        soak_cmd = _inner_cmd(
            tb,
            sim,
            soak_dir,
            src,
            generics,
            accel,
            extra_args,
            stop_time=stop_time,
            legacy=legacy,
        )
        started = time.perf_counter()
        soak_rc, _soak_text = run(
            soak_cmd,
            _child_env(TBF_WAVE="0", TBF_FORKLINE_WAVE_ON_ERROR=str(woe_dest)),
        )
        soak_wall = time.perf_counter() - started
        soak_summary = _read_summary(soak_dir / "tbf_summary.json")
        fail_ns = _fail_ns(soak_summary)

        if soak_rc == 0:
            result = RewindResult(
                mode="forkline_flight_recorder",
                failed=False,
                fail_ns=fail_ns,
                soak_wall_s=soak_wall,
                replay_wall_s=0.0,
                wave_file=None,
                cone_path=None,
                replay_workdir=None,
                line=f"tbf: rewind PASS {tb} sim={sim} mode=forkline_flight_recorder",
            )
            payload = dict(soak_summary or {"schema_version": 2, "totals": {"failures": 0}})
            payload["rewind"] = result.as_dict()
            _write_summary(workdir, payload)
            return 0, result

        if soak_rc == 2:
            result = RewindResult(
                mode="forkline_flight_recorder",
                failed=True,
                fail_ns=fail_ns,
                soak_wall_s=soak_wall,
                replay_wall_s=0.0,
                wave_file=None,
                cone_path=None,
                replay_workdir=None,
                line=f"tbf: rewind ERROR {tb} sim={sim} mode=forkline_flight_recorder",
            )
            payload = dict(
                soak_summary or {"schema_version": 2, "totals": None, "error": "rewind soak tool error"}
            )
            payload["rewind"] = result.as_dict()
            _write_summary(workdir, payload)
            return 2, result

        wave_file: str | None = str(woe_dest) if woe_dest.is_file() else None
        if wave_file is None:
            wave_file = _copy_wave(soak_dir / "fail.vcd", woe_dest)

        payload = (
            dict(soak_summary)
            if soak_summary is not None
            else {"schema_version": 2, "totals": {"failures": 1}, "first_fail_ns": fail_ns}
        )
        cone_path: str | None = None
        if runner is None:
            try:
                from tbf.forkline_native import (
                    run_forkline_why,
                    why_payload_to_cone,
                    why_payload_to_counterfactual,
                )

                why_res = run_forkline_why(
                    tb,
                    workdir / "rewind_why",
                    src=src,
                    start_cwd=start_cwd,
                    stop=stop_time,
                    generics=generics,
                    accel=accel or "auto",
                )
                if isinstance(why_res.payload, dict):
                    cone = why_payload_to_cone(why_res.payload)
                    if cone is not None:
                        cone_target = (workdir / "tbf_cone.json").resolve()
                        cone_target.write_text(json.dumps(cone, indent=2) + "\n", encoding="utf-8")
                        cone_path = str(cone_target)
                        payload["causal_cone"] = cone
                    payload["counterfactual"] = why_payload_to_counterfactual(why_res.payload)
                    if fail_ns is None:
                        cf_ns = payload["counterfactual"].get("fail_ns")
                        if isinstance(cf_ns, int):
                            fail_ns = cf_ns
            except Exception:
                pass
        else:
            existing_cone = workdir / "tbf_cone.json"
            if existing_cone.is_file():
                cone_path = str(existing_cone)
            else:
                soak_cone = soak_dir / "tbf_cone.json"
                if soak_cone.is_file():
                    cone_path = str(soak_cone)

        result = RewindResult(
            mode="forkline_flight_recorder",
            failed=True,
            fail_ns=fail_ns,
            soak_wall_s=soak_wall,
            replay_wall_s=0.0,
            wave_file=wave_file,
            cone_path=cone_path,
            replay_workdir=None,
            line=f"tbf: rewind FAIL {tb} sim={sim} mode=forkline_flight_recorder replay=0",
        )
        payload["rewind"] = result.as_dict()
        _write_summary(workdir, payload)
        return (soak_rc if soak_rc != 0 else 1), result

    soak_cmd = _inner_cmd(
        tb,
        sim,
        soak_dir,
        src,
        generics,
        accel,
        extra_args,
        stop_time=stop_time,
        legacy=legacy,
    )
    started = time.perf_counter()
    soak_rc, _soak_text = run(soak_cmd, _child_env(TBF_WAVE="0"))
    soak_wall = time.perf_counter() - started
    soak_summary = _read_summary(soak_dir / "tbf_summary.json")
    fail_ns = _fail_ns(soak_summary)

    if soak_rc == 0:
        result = RewindResult(
            mode=mode if mode == "cow" else "elab-cache",
            failed=False,
            fail_ns=fail_ns,
            soak_wall_s=soak_wall,
            replay_wall_s=0.0,
            wave_file=None,
            cone_path=None,
            replay_workdir=None,
            line=f"tbf: rewind PASS {tb} sim={sim} mode={mode if mode == 'cow' else 'elab-cache'}",
        )
        payload = dict(soak_summary or {"schema_version": 2, "totals": {"failures": 0}})
        payload["rewind"] = result.as_dict()
        _write_summary(workdir, payload)
        return 0, result

    if soak_rc == 2:
        result = RewindResult(
            mode="elab-cache",
            failed=True,
            fail_ns=fail_ns,
            soak_wall_s=soak_wall,
            replay_wall_s=0.0,
            wave_file=None,
            cone_path=None,
            replay_workdir=None,
            line=f"tbf: rewind ERROR {tb} sim={sim} mode=elab-cache",
        )
        payload = dict(soak_summary or {"schema_version": 2, "totals": None, "error": "rewind soak tool error"})
        payload["rewind"] = result.as_dict()
        _write_summary(workdir, payload)
        return 2, result

    replay_dir.mkdir(parents=True, exist_ok=True)
    cone_target = replay_dir / "tbf_cone.json"
    replay_cmd = _inner_cmd(
        tb,
        sim,
        replay_dir,
        src,
        generics,
        accel,
        extra_args,
        stop_time=stop_time,
        legacy=legacy,
    )
    started = time.perf_counter()
    replay_rc, _replay_text = run(
        replay_cmd,
        _child_env(TBF_WAVE="1", TBF_CONE_JSON_PATH=str(cone_target)),
    )
    replay_wall = time.perf_counter() - started
    wave_file = _copy_wave(replay_dir / "fail.fst", workdir / "fail.fst")
    cone_path = str(cone_target) if cone_target.is_file() else None
    if cone_path is None:
        alt = workdir / "tbf_cone.json"
        if alt.is_file():
            cone_path = str(alt)
    reported = mode if mode == "cow" else "elab-cache"
    result = RewindResult(
        mode=reported,
        failed=replay_rc != 0,
        fail_ns=fail_ns if fail_ns is not None else _fail_ns(_read_summary(replay_dir / "tbf_summary.json")),
        soak_wall_s=soak_wall,
        replay_wall_s=replay_wall,
        wave_file=wave_file,
        cone_path=cone_path,
        replay_workdir=replay_dir,
        line=f"tbf: rewind FAIL {tb} sim={sim} mode={reported} replay=1",
    )
    payload = _read_summary(replay_dir / "tbf_summary.json")
    if payload is None:
        payload = dict(soak_summary or {"schema_version": 2, "totals": {"failures": 1}, "first_fail_ns": fail_ns})
    else:
        payload = dict(payload)
    if cone_path is not None:
        from tbf.cone import attach_sidecars

        attach_sidecars(payload, replay_dir)
        if "causal_cone" not in payload:
            attach_sidecars(payload, workdir)
    payload["rewind"] = result.as_dict()
    _write_summary(workdir, payload)
    return (replay_rc if replay_rc != 0 else 1), result


def _invoke(args, *, default_workdir: bool) -> int:
    from tbf._common import emit_format, repo_root

    tb = args.tb
    sim = args.sim
    if getattr(args, "workdir", None):
        workdir = Path(args.workdir)
    elif default_workdir:
        workdir = repo_root() / "build" / "tbf-rewind" / tb
    else:
        workdir = repo_root() / "build" / "tbf-rewind" / tb
    rc, result = run_rewind(
        tb,
        sim,
        workdir,
        src=list(args.src) if getattr(args, "src", None) else None,
        generics=list(args.generic) if getattr(args, "generic", None) else None,
        accel=getattr(args, "accel", None),
        format=getattr(args, "format", "human") or "human",
        stop_time=getattr(args, "_stop_time", None) or getattr(args, "stop_time", None),
        legacy=bool(getattr(args, "legacy", False)),
        start_cwd=getattr(args, "_start_cwd", None),
    )
    status = "PASS" if rc == 0 else ("ERROR" if rc == 2 else "FAIL")
    emit_format(
        getattr(args, "format", "human"),
        [result.line],
        {"status": status, "rewind": result.as_dict()},
    )
    return rc


def cmd_rewind(args) -> int:
    """CLI entry for ``tbf verify rewind`` and the ``tbf rewind`` alias."""
    return _invoke(args, default_workdir=True)


def cmd_run_rewind(args) -> int:
    """CLI entry for ``tbf run --rewind``. Reuses ``args.workdir`` when set."""
    return _invoke(args, default_workdir=False)
