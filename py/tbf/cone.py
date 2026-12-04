"""Optional causal-cone and X-guard fields for tbf_summary.json."""

from __future__ import annotations

import json
import os
from pathlib import Path

_EVENT_STR = ("signal", "process", "file", "old", "new")
_EVENT_INT = ("line", "time_fs", "time_ps", "delta")
_LOG_NAMES = ("run.log", "stdout.txt", "stderr.txt")


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            try:
                return int(text)
            except ValueError:
                return None
    return None


def _read_object(path: Path) -> dict | None:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if isinstance(loaded, dict):
        return loaded
    return None


def normalize_cone(obj: object) -> dict | None:
    """Return a cone object matching the fork dump, or None."""
    if not isinstance(obj, dict):
        return None
    signal = obj.get("signal")
    depth = _as_int(obj.get("depth"))
    events = obj.get("events")
    if not isinstance(signal, str) or depth is None or not isinstance(events, list):
        return None
    cleaned: list[dict] = []
    for event in events:
        if not isinstance(event, dict):
            return None
        item: dict = {}
        for key in _EVENT_STR:
            value = event.get(key)
            if not isinstance(value, str):
                return None
            item[key] = value
        for key in _EVENT_INT:
            number = _as_int(event.get(key))
            if number is None:
                return None
            item[key] = number
        cleaned.append(item)
    return {"signal": signal, "depth": depth, "events": cleaned}


def normalize_xguard(obj: object) -> dict | None:
    """Return an x_guard object when a trip was recorded, or None."""
    if not isinstance(obj, dict) or obj.get("tripped") is not True:
        return None
    signal = obj.get("signal")
    file_name = obj.get("file")
    if not isinstance(signal, str) or not isinstance(file_name, str):
        return None
    time_fs = _as_int(obj.get("time_fs"))
    time_ps = _as_int(obj.get("time_ps"))
    delta = _as_int(obj.get("delta"))
    line = _as_int(obj.get("line"))
    if None in (time_fs, time_ps, delta, line):
        return None
    out: dict = {
        "tripped": True,
        "signal": signal,
        "time_fs": time_fs,
        "time_ps": time_ps,
        "delta": delta,
        "file": file_name,
        "line": line,
    }
    drive_file = obj.get("drive_file")
    if isinstance(drive_file, str) and drive_file:
        out["drive_file"] = drive_file
    drive_line = obj.get("drive_line")
    if drive_line is not None:
        parsed = _as_int(drive_line)
        if parsed is None:
            return None
        out["drive_line"] = parsed
    return out


def parse_xguard_trip(text: str | None) -> dict | None:
    """Parse the first ``TBF_XGUARD_TRIP`` line. Optional ``drive_file`` / ``drive_line``."""
    if not text:
        return None
    for raw in text.splitlines():
        mark = raw.find("TBF_XGUARD_TRIP")
        if mark < 0:
            continue
        fields: dict[str, str] = {}
        for token in raw[mark + len("TBF_XGUARD_TRIP") :].split():
            if "=" not in token:
                continue
            key, value = token.split("=", 1)
            fields[key] = value
        payload: dict = {
            "tripped": True,
            "signal": fields.get("signal", ""),
            "time_fs": fields.get("time_fs"),
            "time_ps": fields.get("time_ps"),
            "delta": fields.get("delta"),
            "file": fields.get("file", ""),
            "line": fields.get("line"),
        }
        if "drive_file" in fields:
            payload["drive_file"] = fields["drive_file"]
        if "drive_line" in fields:
            payload["drive_line"] = fields["drive_line"]
        parsed = normalize_xguard(payload)
        if parsed is not None:
            return parsed
    return None


def _sidecar(workdir: Path, name: str, env_key: str) -> dict | None:
    direct = workdir / name
    if direct.is_file():
        return _read_object(direct)
    env_path = os.environ.get(env_key) or ""
    if env_path:
        path = Path(env_path)
        if path.is_file():
            return _read_object(path)
    return None


def _log_text(workdir: Path) -> str:
    chunks: list[str] = []
    for name in _LOG_NAMES:
        path = workdir / name
        if not path.is_file():
            continue
        try:
            chunks.append(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return "\n".join(chunks)


def attach_sidecars(data: dict, workdir: Path, log_text: str | None = None) -> None:
    """Fill missing cone / x_guard keys. Keys already in ``data`` win."""
    if "causal_cone" not in data:
        cone = normalize_cone(_sidecar(workdir, "tbf_cone.json", "TBF_CONE_JSON_PATH"))
        if cone is not None:
            data["causal_cone"] = cone
    if "x_guard" not in data:
        guard = normalize_xguard(_sidecar(workdir, "tbf_xguard.json", "TBF_XGUARD_JSON_PATH"))
        if guard is None:
            source = log_text if log_text is not None else _log_text(workdir)
            guard = parse_xguard_trip(source)
        if guard is not None:
            data["x_guard"] = guard


def _base_line(file_name: object, line: object) -> str:
    name = Path(str(file_name or "")).name or "?"
    return f"{name}:{line}"


def cone_section(data: dict, limit: int = 3) -> list[str]:
    cone = data.get("causal_cone")
    if not isinstance(cone, dict):
        return []
    events = cone.get("events")
    if not isinstance(events, list) or not events:
        return []
    lines = ["cone:"]
    for event in events[:limit]:
        if not isinstance(event, dict):
            continue
        where = _base_line(event.get("file"), event.get("line"))
        signal = event.get("signal") or ""
        old = event.get("old")
        new = event.get("new")
        lines.append(
            f"  {where} {signal} {old}->{new} @{event.get('time_ps')}ps d{event.get('delta')}"
        )
    if len(lines) == 1:
        return []
    return lines


def xguard_section(data: dict) -> list[str]:
    guard = data.get("x_guard")
    if not isinstance(guard, dict) or guard.get("tripped") is not True:
        return []
    where = _base_line(guard.get("file"), guard.get("line"))
    signal = guard.get("signal") or ""
    return [f"x_guard: {signal} @{guard.get('time_ps')}ps d{guard.get('delta')} {where}"]
