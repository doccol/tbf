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


def wave_path_for(sim_name: str, workdir: str | Path, raw: str | None = None) -> Path | None:
    """Absolute wave path for an explicit ``--wave`` or ``--gui`` request.

    ``raw`` defaults to the current request. ``None`` means the flags were
    not passed. ``""`` selects the simulator's default file name.
    """
    if raw is None:
        raw = _WAVE_REQUEST.get()
    if raw is None:
        return None
    root = Path(workdir)
    if raw == "":
        return (root / _default_wave_name(sim_name)).resolve()
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def _wave_arg(sim_name: str, workdir: str | Path | None) -> str | None:
    path = wave_path_for(sim_name, Path(workdir) if workdir is not None else Path("."))
    if path is None:
        return None
    return str(path)


def _arm_wave_request(args: argparse.Namespace) -> contextvars.Token[str | None] | None:
    raw = getattr(args, "wave", None)
    gui = bool(getattr(args, "gui", False)) or bool(getattr(args, "triage", False))
    if raw is None and not gui:
        return None
    if raw is None:
        raw = ""
    return _WAVE_REQUEST.set(raw)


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
    return out


def _prepare_wave_dir(sim_name: str, workdir: Path) -> None:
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


def _wave_artifact(sim_name: str, workdir: Path) -> tuple[str | None, int | None]:
    requested = wave_path_for(sim_name, workdir)
    if requested is not None:
        window = 20000 if sim_name == "fork" else None
        return str(requested), window
    if sim_name != "fork":
        return None, None
    wave = workdir / "fail.fst"
    if not wave.is_file():
        return None, None
    return str(wave.resolve()), 20000
