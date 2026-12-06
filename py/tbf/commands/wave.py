"""Waveform capture flags, viewer command builders, and GUI launch helpers."""

from __future__ import annotations

import argparse
import contextvars
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

# ``None``: ``--wave`` / ``--gui`` were not passed. ``""``: flag with no path.
# Any other string is the path the user gave (relative to the run workdir).
_WAVE_REQUEST: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "tbf_wave_request", default=None
)

# True when ``--format llm`` (or ``--wave-on-fail``) asked for a dump that
# should be deleted if the run passes. An explicit ``--wave`` / ``--gui`` /
# ``--triage`` does not set this.
_WAVE_FAIL_ONLY: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "tbf_wave_fail_only", default=False
)

# Set once the run has finished and ``_wave_artifact`` has decided. A
# fail-only path that is not on disk then resolves to no file, so a passing
# run does not report the wave it just deleted. Cleared again before the
# next simulator invocation.
_WAVE_SETTLED: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "tbf_wave_settled", default=False
)

# Width recorded on ``artifacts.wave_window_ns``. The simulator may write a
# full dump; this is the focus, centred on ``first_fail_ns`` when known.
_FAIL_WAVE_WINDOW_NS = 20000

# View around first_fail_ns when a causal_cone is present. Clamped at time 0.
_GUI_MARGIN_NS = 1000


def _shutil_which(name: str) -> str | None:
    cli_mod = sys.modules.get("tbf.cli")
    cli_shutil = getattr(cli_mod, "shutil", shutil) if cli_mod is not None else shutil
    return cli_shutil.which(name)


def _default_wave_name(sim_name: str) -> str:
    if sim_name == "ghdl":
        return "fail.ghw"
    if sim_name == "questa":
        return "fail.vcd"
    return "fail.fst"


def _resolve_wave_raw(sim_name: str, workdir: str | Path, raw: str) -> Path:
    root = Path(workdir)
    if raw == "":
        return (root / _default_wave_name(sim_name)).resolve()
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def _active_wave_raw() -> tuple[str | None, bool]:
    """``(raw, fail_only)``. ``raw`` is ``None`` when nothing asked for a dump."""
    raw = _WAVE_REQUEST.get()
    if raw is not None:
        return raw, False
    if _WAVE_FAIL_ONLY.get():
        return "", True
    return None, False


def wave_path_for(sim_name: str, workdir: str | Path, raw: str | None = None) -> Path | None:
    """Absolute wave path for an explicit ``--wave`` or ``--gui`` request.

    ``raw`` defaults to the current request. ``None`` means the flags were
    not passed. ``""`` selects the simulator's default file name. A fail-only
    dump (``--format llm``) uses that default until the run passes and the
    file is removed; after that this returns ``None``.
    """
    fail_only = False
    if raw is None:
        raw, fail_only = _active_wave_raw()
    if raw is None:
        return None
    path = _resolve_wave_raw(sim_name, workdir, raw)
    if fail_only and _WAVE_SETTLED.get() and not path.is_file():
        return None
    return path


def _wave_arg(sim_name: str, workdir: str | Path | None) -> str | None:
    path = wave_path_for(sim_name, Path(workdir) if workdir is not None else Path("."))
    if path is None:
        return None
    return str(path)


def _arm_wave_request(args: argparse.Namespace) -> contextvars.Token[str | None] | None:
    """Arm a dump for ``--wave``, ``--gui``, ``--triage``, or a failing llm run.

    ``--format llm`` keeps a waveform only when the run fails. ``--wave`` still
    keeps one after a pass. ``--no-wave-on-fail`` turns the llm default off.
    ``--wave-on-fail`` turns that default on for other formats. Returns the
    context token only for an explicit path request.
    """
    _WAVE_FAIL_ONLY.set(False)
    _WAVE_SETTLED.set(False)
    raw = getattr(args, "wave", None)
    gui = bool(getattr(args, "gui", False)) or bool(getattr(args, "triage", False))
    if raw is not None or gui:
        if raw is None:
            raw = ""
        return _WAVE_REQUEST.set(raw)
    if getattr(args, "no_wave_on_fail", False):
        return None
    fmt = getattr(args, "format", "human") or "human"
    if fmt == "llm" or getattr(args, "wave_on_fail", False):
        _WAVE_FAIL_ONLY.set(True)
    return None


def _questa_tcl_path(path: str) -> str:
    """One Tcl word for a filesystem path in a Questa ``-do`` script.

    Forward slashes, then braces. Questa on Windows accepts ``C:/...``.
    Braces keep spaces in the word and stop Tcl from treating ``\\t`` and
    ``\\f`` in a backslash path as escapes (vsim-7). A brace or newline
    cannot sit inside braces, so those paths are double-quoted.
    """
    text = os.fspath(path).replace("\\", "/")
    if any(ch in text for ch in "{}\r\n"):
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        escaped = escaped.replace("$", "\\$").replace("[", "\\[").replace("]", "\\]")
        return f'"{escaped}"'
    return "{" + text + "}"


def _inject_wave_flags(sim_name: str, argv: list[str], wave: str) -> list[str]:
    """Put a dump request on a simulator run argv. ``wave`` is absolute."""
    out = list(argv)
    if sim_name in ("nvc", "fork"):
        out = [arg for arg in out if not arg.startswith("--wave=")]
        flag = f"--wave={wave}"
        if "-r" in out:
            out.insert(out.index("-r") + 1, flag)
        else:
            out.append(flag)
        if sim_name == "fork" and not any(arg.startswith("--wave-on-error") for arg in out):
            from ..rewind import waves_requested

            if waves_requested():
                out.insert(out.index(flag) + 1, "--wave-on-error=20us")
        return out
    if sim_name == "ghdl":
        out = [
            arg
            for arg in out
            if not (
                arg.startswith("--wave=")
                or arg.startswith("--vcd=")
                or arg.startswith("--fst=")
            )
        ]
        lower = wave.lower()
        if lower.endswith(".vcd"):
            flag = f"--vcd={wave}"
        elif lower.endswith(".fst"):
            flag = f"--fst={wave}"
        else:
            flag = f"--wave={wave}"
        out.append(flag)
        return out
    if sim_name == "questa":
        shown = _questa_tcl_path(wave)
        prefix = f"vcd file {shown}; vcd add -r /*; "
        for idx, arg in enumerate(out):
            if arg == "-do" and idx + 1 < len(out) and "vcd file " not in out[idx + 1]:
                out[idx + 1] = prefix + out[idx + 1]
                break
        return out
    if sim_name == "forkline":
        cleaned: list[str] = []
        skip_next = False
        for arg in out:
            if skip_next:
                skip_next = False
                continue
            if arg in ("--wave", "--fst"):
                skip_next = True
                continue
            if arg.startswith("--wave=") or arg.startswith("--fst="):
                continue
            cleaned.append(arg)
        if "sim" in cleaned:
            idx = cleaned.index("sim") + 1
            cleaned[idx:idx] = ["--wave", wave]
        else:
            cleaned.extend(["--wave", wave])
        return cleaned
    return out


def _prepare_wave_dir(sim_name: str, workdir: Path) -> None:
    _WAVE_SETTLED.set(False)
    path = wave_path_for(sim_name, workdir)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)


def gui_focus(summary: dict) -> tuple[bool, int]:
    """``(cone present, time in ns)``.

    A causal cone focuses near ``first_fail_ns`` (0 when that field is missing
    or negative). No cone focuses at time 0 and adds no signals.
    """
    cone = summary.get("causal_cone") if isinstance(summary, dict) else None
    has_cone = isinstance(cone, dict) and bool(cone.get("signal") or cone.get("events"))
    if not has_cone:
        return False, 0
    try:
        ns = int(summary.get("first_fail_ns"))
    except (TypeError, ValueError):
        return True, 0
    return True, ns if ns >= 0 else 0


def cone_signals(summary: dict) -> list[str]:
    """Signal names from ``causal_cone``, primary first, then event signals."""
    cone = summary.get("causal_cone") if isinstance(summary, dict) else None
    if not isinstance(cone, dict):
        return []
    names: list[str] = []
    primary = cone.get("signal")
    if isinstance(primary, str) and primary.strip():
        names.append(primary.strip())
    events = cone.get("events")
    if isinstance(events, list):
        for event in events:
            if not isinstance(event, dict):
                continue
            sig = event.get("signal")
            if isinstance(sig, str) and sig.strip() and sig.strip() not in names:
                names.append(sig.strip())
    return names


def _focus_window(focus_ns: int) -> tuple[int, int]:
    start = max(0, focus_ns - _GUI_MARGIN_NS)
    end = focus_ns + _GUI_MARGIN_NS
    if end <= start:
        end = start + _GUI_MARGIN_NS
    return start, end


def _safe_signal(name: str) -> str:
    return name.replace("\n", " ").replace(";", " ").strip()


class ViewerCommand:
    """A Surfer or GTKWave invocation and the script text it needs."""

    def __init__(
        self,
        viewer: str,
        argv: list[str],
        script_text: str = "",
        script_path: Path | None = None,
    ) -> None:
        self.viewer = viewer
        self.argv = argv
        self.script_text = script_text
        self.script_path = script_path


def _pick_viewer() -> str:
    forced = os.environ.get("TBF_WAVE_VIEWER", "").strip().lower()
    if forced in ("surfer", "gtkwave"):
        return forced
    if _shutil_which("surfer"):
        return "surfer"
    if _shutil_which("gtkwave"):
        return "gtkwave"
    return "surfer"


def build_viewer_command(wave: Path, summary: dict, *, viewer: str | None = None) -> ViewerCommand:
    """Command that opens ``wave`` near the failure, or at time 0.

    Surfer gets a ``-C`` command string. GTKWave gets ``tbf_gui.tcl`` beside
    the wave (``gtkwave -S``). The Tcl file is not written here.
    """
    chosen = viewer or _pick_viewer()
    has_cone, focus_ns = gui_focus(summary)
    signals = [_safe_signal(name) for name in cone_signals(summary)] if has_cone else []
    signals = [name for name in signals if name]
    wave_text = str(wave)
    if chosen == "gtkwave":
        lines: list[str] = []
        if signals:
            braced = " ".join("{" + name.replace("}", "") + "}" for name in signals)
            lines.append(f"gtkwave::addSignalsFromList {{{braced}}}")
        if has_cone:
            start, end = _focus_window(focus_ns)
            lines.append(f"gtkwave::setZoomRangeTimes {start}ns {end}ns")
            lines.append(f"gtkwave::setMarker {focus_ns}ns")
        else:
            lines.append("gtkwave::setMarker 0ns")
            lines.append("gtkwave::setWindowStartTime 0ns")
        script = "\n".join(lines) + "\n"
        script_path = Path(wave).parent / "tbf_gui.tcl"
        return ViewerCommand(
            "gtkwave",
            ["gtkwave", "-S", str(script_path), wave_text],
            script,
            script_path,
        )
    parts: list[str] = [f"variable_add {name}" for name in signals]
    if has_cone:
        start, end = _focus_window(focus_ns)
        parts.append(f"zoom_to {start}ns {end}ns")
        parts.append(f"cursor_set {focus_ns}ns")
        parts.append(f"goto_time {focus_ns}ns")
    else:
        parts.append("cursor_set 0ns")
        parts.append("goto_start")
    return ViewerCommand("surfer", ["surfer", wave_text, "-C", "; ".join(parts)])


def _gui_headless() -> bool:
    flag = os.environ.get("TBF_GUI_LAUNCH", "").strip().lower()
    if flag in ("0", "no", "off", "false"):
        return True
    if flag in ("1", "yes", "on", "true"):
        return False
    if os.name == "nt":
        return False
    return not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def open_wave_gui(wave: Path, summary: dict) -> list[str]:
    """Print the viewer command. Launch it when a binary and a display exist.

    A missing Surfer/GTKWave, or no display, leaves the run status alone.
    The returned argv is the command that would have been run.
    """
    command = build_viewer_command(wave, summary)
    if command.script_path is not None and command.script_text:
        command.script_path.parent.mkdir(parents=True, exist_ok=True)
        command.script_path.write_text(command.script_text, encoding="utf-8")
    rendered = " ".join(shlex.quote(part) for part in command.argv)
    print(f"tbf: gui: {rendered}", file=sys.stderr)
    binary = command.argv[0]
    found = _shutil_which(binary) if not os.path.isabs(binary) else (
        os.path.isfile(binary) and os.access(binary, os.X_OK)
    )
    if not found:
        print(
            f"tbf: gui: {command.viewer} is not installed; waveform left at {wave}",
            file=sys.stderr,
        )
        return command.argv
    if _gui_headless():
        print(f"tbf: gui: not launched (no display); waveform left at {wave}", file=sys.stderr)
        return command.argv
    try:
        subprocess.Popen(
            command.argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        print(f"tbf: gui: could not start {command.viewer}: {exc}", file=sys.stderr)
    return command.argv


def _maybe_open_gui(args: argparse.Namespace, workdir: Path, sim_name: str) -> None:
    if not getattr(args, "gui", False):
        return
    summary: dict = {}
    path = workdir / "tbf_summary.json"
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            loaded = None
        if isinstance(loaded, dict):
            summary = loaded
    wave = wave_path_for(sim_name, workdir)
    if wave is None:
        art = summary.get("artifacts") if isinstance(summary.get("artifacts"), dict) else {}
        recorded = art.get("wave_file") if isinstance(art, dict) else None
        if isinstance(recorded, str) and recorded:
            wave = Path(recorded)
    if wave is None:
        print("tbf: gui: no wave path", file=sys.stderr)
        return
    try:
        open_wave_gui(wave, summary)
    except OSError as exc:
        print(f"tbf: gui: {exc}", file=sys.stderr)


def _summary_dict_passed(data: object) -> bool:
    """True when a summary object is a completed run with no failures."""
    if not isinstance(data, dict):
        return False
    if data.get("error"):
        return False
    totals = data.get("totals")
    if not isinstance(totals, dict):
        return False
    try:
        if int(totals.get("failures") or 0) > 0:
            return False
    except (TypeError, ValueError):
        return False
    failures = data.get("failures")
    if isinstance(failures, list) and failures:
        return False
    return True


def _workdir_passed(workdir: Path) -> bool:
    path = Path(workdir) / "tbf_summary.json"
    if not path.is_file():
        return False
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return _summary_dict_passed(loaded)


def _delete_wave(path: Path | None) -> None:
    if path is None or not path.is_file():
        return
    try:
        path.unlink()
    except OSError:
        pass


def _event_ns(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip()
    if not text:
        return None
    token = []
    for ch in text:
        if ch.isdigit() or (ch == "-" and not token):
            token.append(ch)
        elif token:
            break
    if not token or token == ["-"]:
        return None
    try:
        return int("".join(token))
    except ValueError:
        return None


def clip_events_for_fail(
    workdir: str | Path,
    first_fail_ns: object,
    *,
    limit: int = 5,
    window_ns: int = _FAIL_WAVE_WINDOW_NS,
) -> list[dict]:
    """Up to ``limit`` ``tbf_events.jsonl`` rows near ``first_fail_ns``.

    Each row is ``{"t_ns", "src", "kind"}``. The window is ``window_ns`` wide
    and centred on the failure. When that time is missing, the last rows are
    kept. A missing or oversized log yields an empty list.
    """
    focus = _event_ns(first_fail_ns)
    if focus is None:
        focus = -1
    path = Path(workdir) / "tbf_events.jsonl"
    try:
        if not path.is_file() or path.stat().st_size > 2_000_000:
            return []
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    parsed: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        t_ns = _event_ns(obj.get("t_ns"))
        if t_ns is None:
            continue
        parsed.append({"t_ns": t_ns, "src": obj.get("src"), "kind": obj.get("kind")})
    if not parsed:
        return []
    if focus < 0:
        return parsed[-limit:]
    half = max(0, int(window_ns) // 2)
    lo, hi = max(0, focus - half), focus + half
    windowed = [item for item in parsed if lo <= item["t_ns"] <= hi]
    pool = windowed or parsed
    pool.sort(key=lambda item: (abs(item["t_ns"] - focus), item["t_ns"]))
    chosen = pool[:limit]
    chosen.sort(key=lambda item: item["t_ns"])
    return chosen


def attach_fail_events(data: dict, workdir: Path) -> None:
    """Store a clipped ``evt`` list on a failing summary. A pass is left alone."""
    if _summary_dict_passed(data):
        return
    evt = clip_events_for_fail(workdir, data.get("first_fail_ns"))
    if evt:
        data["evt"] = evt


def _wave_artifact(sim_name: str, workdir: Path) -> tuple[str | None, int | None]:
    _WAVE_SETTLED.set(True)
    fail_only = _WAVE_FAIL_ONLY.get() and _WAVE_REQUEST.get() is None
    passed = _workdir_passed(workdir)
    requested = wave_path_for(sim_name, workdir)
    if fail_only:
        if passed:
            _delete_wave(requested)
            return None, None
        if requested is not None and requested.is_file() and requested.stat().st_size > 0:
            return str(requested), _FAIL_WAVE_WINDOW_NS
        return None, None
    if requested is not None:
        window = _FAIL_WAVE_WINDOW_NS if (sim_name == "fork" or not passed) else None
        return str(requested), window
    if sim_name == "forkline":
        woe = os.environ.get("TBF_FORKLINE_WAVE_ON_ERROR", "").strip()
        if woe:
            woe_path = Path(woe)
            if not woe_path.is_absolute():
                woe_path = (Path(workdir) / woe_path).resolve()
            if woe_path.is_file() and woe_path.stat().st_size > 0:
                return str(woe_path), _FAIL_WAVE_WINDOW_NS
        return None, None
    if sim_name != "fork":
        return None, None
    wave = workdir / "fail.fst"
    if not wave.is_file():
        return None, None
    return str(wave.resolve()), _FAIL_WAVE_WINDOW_NS
