"""Portable PCAPng writer for RMII endpoint captures.

Reads ``tbf_rmii_frames.jsonl`` (written by ``tbf_ep_rmii_pkg`` in the
simulator working directory) and emits a Wireshark / tshark-readable
``.pcapng``. No TBF_CAP_NET required. Frames are Ethernet without FCS.
Timestamps use nanosecond resolution.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

SHB_TYPE = 0x0A0D0D0A
BYTE_ORDER_MAGIC = 0x1A2B3C4D
IDB_TYPE = 1
EPB_TYPE = 6
LINKTYPE_ETHERNET = 1
OPT_TSRESOL = 9
OPT_END = 0
FRAME_LOG_NAME = "tbf_rmii_frames.jsonl"
DEFAULT_PCAPNG = "tbf_rmii.pcapng"


def _u16(n: int) -> bytes:
    return struct.pack("<H", int(n) & 0xFFFF)


def _u32(n: int) -> bytes:
    return struct.pack("<I", int(n) & 0xFFFFFFFF)


def _block(typ: int, body: bytes) -> bytes:
    total = 12 + len(body)
    pad = (4 - (len(body) % 4)) % 4
    total += pad
    return _u32(typ) + _u32(total) + body + (b"\x00" * pad) + _u32(total)


def _option(code: int, data: bytes) -> bytes:
    body = _u16(code) + _u16(len(data)) + data
    body += b"\x00" * ((4 - (len(body) % 4)) % 4)
    return body


def section_header() -> bytes:
    body = _u32(BYTE_ORDER_MAGIC) + _u16(1) + _u16(0) + struct.pack("<q", -1)
    return _block(SHB_TYPE, body)


def interface_description(*, snaplen: int = 65535) -> bytes:
    body = _u16(LINKTYPE_ETHERNET) + _u16(0) + _u32(snaplen)
    body += _option(OPT_TSRESOL, bytes([9]))
    body += _option(OPT_END, b"")
    return _block(IDB_TYPE, body)


def enhanced_packet(frame: bytes, t_ns: int, *, interface_id: int = 0) -> bytes:
    data = bytes(frame)
    ts = max(int(t_ns), 0) & 0xFFFFFFFFFFFFFFFF
    body = (
        _u32(interface_id)
        + _u32(ts >> 32)
        + _u32(ts & 0xFFFFFFFF)
        + _u32(len(data))
        + _u32(len(data))
        + data
    )
    return _block(EPB_TYPE, body)


def write_pcapng(path: str | Path, frames: list[dict]) -> Path:
    """Write SHB + Ethernet IDB + one EPB per frame. ``frames`` items need

    ``t_ns`` and ``data`` (bytes) or ``hex``.
    """
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    chunks = [section_header(), interface_description()]
    for item in frames:
        data = item.get("data")
        if data is None:
            data = bytes.fromhex(str(item.get("hex") or ""))
        else:
            data = bytes(data)
        chunks.append(enhanced_packet(data, int(item.get("t_ns") or 0)))
    dest.write_bytes(b"".join(chunks))
    return dest



def _parse_frame_line(line: str) -> dict | None:
    """Accept the VHDL token line or a JSON object with hex + t_ns."""
    raw = line.strip()
    if not raw:
        return None
    item: dict
    if raw.startswith("{"):
        try:
            item = json.loads(raw)
        except json.JSONDecodeError:
            return None
    else:
        item = {}
        for tok in raw.split():
            key, sep, val = tok.partition("=")
            if sep:
                item[key] = val
    hex_data = str(item.get("hex") or "")
    try:
        data = bytes.fromhex(hex_data)
    except ValueError:
        return None
    return {
        "t_ns": int(item.get("t_ns") or 0),
        "src": str(item.get("src") or ""),
        "dir": str(item.get("dir") or ""),
        "hex": hex_data,
        "data": data,
    }


def load_frame_log(path: str | Path) -> list[dict]:
    """Parse ``tbf_rmii_frames.jsonl``. Unknown or empty lines are skipped."""
    src = Path(path)
    if not src.is_file():
        return []
    frames: list[dict] = []
    for raw in src.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        item = _parse_frame_line(line)
        if item is None:
            continue
        frames.append(item)
    return frames


def export_rmii_pcapng(
    workdir: str | Path,
    dest: str | Path | None = None,
    *,
    required: bool = False,
) -> Path | None:
    """Convert ``<workdir>/tbf_rmii_frames.jsonl`` to a ``.pcapng``.

    If the log is missing and ``required`` is false, return None. An empty
    log still writes a valid SHB+IDB file.
    """
    work = Path(workdir)
    log = work / FRAME_LOG_NAME
    out = Path(dest) if dest is not None else work / DEFAULT_PCAPNG
    if not log.is_file():
        if dest is not None:
            return write_pcapng(out, [])
        if required:
            raise FileNotFoundError(f"tbf: no RMII frame log at {log}")
        return None
    return write_pcapng(out, load_frame_log(log))


__all__ = [
    "DEFAULT_PCAPNG",
    "FRAME_LOG_NAME",
    "export_rmii_pcapng",
    "load_frame_log",
    "write_pcapng",
]
