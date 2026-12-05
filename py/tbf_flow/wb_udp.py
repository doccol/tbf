"""UDP Wishbone (protocol v3, port 5002) helpers for HIL monitor twins.

Used by ``board.py`` and ``mon_flows.py`` to program and read
``dbg_chk_period`` / ``dbg_chk_timeout`` over ``udp_wb_bridge``. Stdlib only.
"""

from __future__ import annotations

import struct
from typing import Protocol

WB_PORT = 5002
CMD_PING = 0x3F
CMD_READ = 0x52
CMD_WRITE = 0x57
ST_OK = 0
BRIDGE_ID = 0x57420003

PERIOD_BASE = 0x80000300
TIMEOUT_BASE = 0x80000320
# dbg_sig_misr window signature (docs/guides/hardware/HIL.md); offsets live in tbf.sig.
SIG_BASE = 0x80000340
ID_SIG = 0xDB61C600
ID_PERIOD = 0xDB61C400
ID_TIMEOUT = 0xDB61C500

OFF_ID = 0x00
OFF_LO = 0x04
OFF_HI = 0x08
OFF_MIN = 0x0C
OFF_MAX = 0x10
OFF_EDGES = 0x14
OFF_ERRORS = 0x18
OFF_STATUS = 0x1C

SYS_HZ = 62_500_000
REF_HZ = 50_000_000
# reply_latency on the rig is 1..80000 cycles at 50 MHz ETH_REFCLK (1.6 ms).
REPLY_LO_CYCLES = 1
REPLY_HI_REF_CYCLES = 80_000
# r_Alive_Cnt(15) rises every 2^16 system-clock cycles.
PERIOD_TICK_CYCLES = 65_536
PERIOD_MARGIN = 256


def scale_cycles(n: int, *, src_hz: int = REF_HZ, dst_hz: int = SYS_HZ) -> int:
    """Convert a cycle count from one clock to another, rounding down."""
    if n <= 0:
        return 0
    return max(1, int(n) * int(dst_hz) // int(src_hz))


REPLY_HI_CYCLES = scale_cycles(REPLY_HI_REF_CYCLES)  # 100000 at 62.5 MHz


class WbError(Exception):
    """The bridge did not return a successful reply."""


class _UdpLike(Protocol):
    def send_udp(self, payload: bytes, dst_ip: str, dst_port: int, src_port: int) -> None: ...

    def recv_udp(self, timeout_s: float) -> tuple[bytes, tuple[str, int]] | None: ...


def pack_ping(seq: int) -> bytes:
    return struct.pack(">I", int(seq) & 0xFFFFFFFF) + bytes((CMD_PING,))


def pack_read(seq: int, addr: int) -> bytes:
    return struct.pack(">I", int(seq) & 0xFFFFFFFF) + bytes((CMD_READ,)) + struct.pack(
        ">I", int(addr) & 0xFFFFFFFF
    )


def pack_write(seq: int, addr: int, val: int) -> bytes:
    return (
        struct.pack(">I", int(seq) & 0xFFFFFFFF)
        + bytes((CMD_WRITE,))
        + struct.pack(">II", int(addr) & 0xFFFFFFFF, int(val) & 0xFFFFFFFF)
    )


def unpack_seq(payload: bytes) -> int:
    if len(payload) < 4:
        raise WbError(f"short Wishbone reply ({len(payload)} bytes)")
    return struct.unpack(">I", payload[:4])[0]


def unpack_ping(payload: bytes) -> int:
    if len(payload) < 9:
        raise WbError(f"short ping reply ({len(payload)} bytes)")
    status = payload[4]
    ident = struct.unpack(">I", payload[5:9])[0]
    if status != ST_OK:
        raise WbError(f"ping status {status}")
    return ident


def unpack_read(payload: bytes) -> int:
    if len(payload) < 9:
        raise WbError(f"short read reply ({len(payload)} bytes)")
    status = payload[4]
    data = struct.unpack(">I", payload[5:9])[0]
    if status != ST_OK:
        raise WbError(f"read status {status}")
    return data


def unpack_write(payload: bytes) -> None:
    if len(payload) < 5:
        raise WbError(f"short write reply ({len(payload)} bytes)")
    status = payload[4]
    if status != ST_OK:
        raise WbError(f"write status {status}")


def ping_reply_payload(seq: int, ident: int = BRIDGE_ID) -> bytes:
    return struct.pack(">I", int(seq) & 0xFFFFFFFF) + bytes((ST_OK,)) + struct.pack(
        ">I", int(ident) & 0xFFFFFFFF
    )


def read_reply_payload(seq: int, data: int, status: int = ST_OK) -> bytes:
    return struct.pack(">I", int(seq) & 0xFFFFFFFF) + bytes((status,)) + struct.pack(
        ">I", int(data) & 0xFFFFFFFF
    )


def write_reply_payload(seq: int, status: int = ST_OK) -> bytes:
    return struct.pack(">I", int(seq) & 0xFFFFFFFF) + bytes((status,))


class WbClient:
    """One-at-a-time R/W over a BoardPeer-like UDP transport."""

    def __init__(
        self,
        peer: _UdpLike,
        dest_ip: str,
        *,
        dest_port: int = WB_PORT,
        src_port: int = 0x9C40,
        timeout_s: float = 1.0,
        start_seq: int = 1,
    ) -> None:
        self.peer = peer
        self.dest_ip = str(dest_ip)
        self.dest_port = int(dest_port)
        self.src_port = int(src_port)
        self.timeout_s = float(timeout_s)
        self.seq = int(start_seq)

    def _next_seq(self) -> int:
        seq = self.seq
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        if self.seq == 0:
            self.seq = 1
        return seq

    def _xfer(self, req: bytes) -> bytes:
        self.peer.send_udp(req, self.dest_ip, self.dest_port, self.src_port)
        got = self.peer.recv_udp(self.timeout_s)
        if got is None:
            raise WbError("Wishbone UDP timeout")
        data, _addr = got
        return bytes(data)

    def ping(self) -> int:
        seq = self._next_seq()
        return unpack_ping(self._xfer(pack_ping(seq)))

    def read(self, addr: int) -> int:
        seq = self._next_seq()
        return unpack_read(self._xfer(pack_read(seq, addr)))

    def write(self, addr: int, val: int) -> None:
        seq = self._next_seq()
        unpack_write(self._xfer(pack_write(seq, addr, val)))


def read_checker(client: WbClient, base: int) -> dict:
    """Read the eight-word dbg_chk_* map at ``base``."""
    return {
        "id": client.read(base + OFF_ID),
        "lo": client.read(base + OFF_LO),
        "hi": client.read(base + OFF_HI),
        "min": client.read(base + OFF_MIN),
        "max": client.read(base + OFF_MAX),
        "edges": client.read(base + OFF_EDGES),
        "errors": client.read(base + OFF_ERRORS),
        "status": client.read(base + OFF_STATUS),
        "base": int(base),
    }


def program_checker(client: WbClient, base: int, lo: int, hi: int) -> None:
    """Set LO/HI and write STATUS to clear counters and the sticky error.

    The STATUS write is issued twice. A leftover ``r_Reply_Req`` (an
    unanswered CRS_DV, including host-OS chatter) is only cleared on the
    next TXEN, and the first programming replies can ack that request and
    re-raise ERRORS in the same moment as the first clear.
    """
    client.write(base + OFF_LO, lo)
    client.write(base + OFF_HI, hi)
    client.write(base + OFF_STATUS, 1)
    client.write(base + OFF_STATUS, 1)


def program_hil_monitors(
    client: WbClient,
    *,
    timeout_lo: int = REPLY_LO_CYCLES,
    timeout_hi: int = REPLY_HI_CYCLES,
    period_lo: int = PERIOD_TICK_CYCLES - PERIOD_MARGIN,
    period_hi: int = PERIOD_TICK_CYCLES + PERIOD_MARGIN,
) -> None:
    program_checker(client, TIMEOUT_BASE, timeout_lo, timeout_hi)
    program_checker(client, PERIOD_BASE, period_lo, period_hi)


def read_hil_monitors(client: WbClient) -> dict:
    period = read_checker(client, PERIOD_BASE)
    timeout = read_checker(client, TIMEOUT_BASE)
    return {"period": period, "timeout": timeout}


def identify_hil_monitors(client: WbClient) -> bool:
    """True when both checker IDs are present on the Wishbone map."""
    try:
        if client.read(PERIOD_BASE + OFF_ID) != ID_PERIOD:
            return False
        if client.read(TIMEOUT_BASE + OFF_ID) != ID_TIMEOUT:
            return False
        return True
    except (WbError, OSError, ValueError):
        return False


def inet_checksum(data: bytes) -> int:
    raw = bytes(data)
    if len(raw) % 2:
        raw += b"\x00"
    total = 0
    for i in range(0, len(raw), 2):
        total += (raw[i] << 8) | raw[i + 1]
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


def patch_udp_checksum(frame: bytes) -> bytes:
    """Fill the UDP checksum of an Ethernet/IPv4/UDP frame (no FCS).

    udp_wb_bridge computes a real UDP checksum (0 is sent as 0xFFFF).
    Ethernet padding is not included; only the UDP length is checksummed.
    """
    buf = bytearray(frame)
    if len(buf) < 42 or buf[12:14] != b"\x08\x00":
        raise ValueError("not an IPv4 Ethernet frame")
    ihl = (buf[14] & 0x0F) * 4
    udp_off = 14 + ihl
    if len(buf) < udp_off + 8:
        raise ValueError("truncated UDP header")
    ulen = int.from_bytes(buf[udp_off + 4 : udp_off + 6], "big")
    if ulen < 8 or udp_off + ulen > len(buf):
        raise ValueError("bad UDP length")
    buf[udp_off + 6 : udp_off + 8] = b"\x00\x00"
    pseudo = bytes(buf[26:30]) + bytes(buf[30:34]) + b"\x00\x11" + ulen.to_bytes(2, "big")
    csum = inet_checksum(pseudo + bytes(buf[udp_off : udp_off + ulen]))
    if csum == 0:
        csum = 0xFFFF
    buf[udp_off + 6 : udp_off + 8] = csum.to_bytes(2, "big")
    return bytes(buf)

__all__ = [
    "BRIDGE_ID",
    "ID_PERIOD",
    "ID_SIG",
    "ID_TIMEOUT",
    "OFF_EDGES",
    "OFF_ERRORS",
    "OFF_HI",
    "OFF_ID",
    "OFF_LO",
    "OFF_MAX",
    "OFF_MIN",
    "OFF_STATUS",
    "PERIOD_BASE",
    "PERIOD_MARGIN",
    "PERIOD_TICK_CYCLES",
    "SIG_BASE",
    "REPLY_HI_CYCLES",
    "REPLY_HI_REF_CYCLES",
    "REPLY_LO_CYCLES",
    "TIMEOUT_BASE",
    "WB_PORT",
    "WbClient",
    "WbError",
    "identify_hil_monitors",
    "inet_checksum",
    "pack_ping",
    "pack_read",
    "pack_write",
    "patch_udp_checksum",
    "ping_reply_payload",
    "program_checker",
    "program_hil_monitors",
    "read_checker",
    "read_hil_monitors",
    "read_reply_payload",
    "scale_cycles",
    "unpack_ping",
    "unpack_read",
    "unpack_seq",
    "unpack_write",
    "write_reply_payload",
]
