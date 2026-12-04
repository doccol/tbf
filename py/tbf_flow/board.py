"""Board-in-the-loop runner: compiled eth flows over a UDP BoardPeer.

Frames are Ethernet without FCS, the same bytes ``phy_tx`` carries in simulation.
Pin endpoints (KEY/SW/HEX/LED) are sim-only and are ignored. Raw Ethernet cases
that a userspace UDP socket cannot express (bad FCS, runt, oversize, wrong MAC,
minimum IPG) finish as SKIP.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from tbf.sig import (
    CTRL_ARM,
    CTRL_CLEAR,
    CTRL_FLUSH,
    ID_SIG,
    OFF_BEATS,
    OFF_COUNT,
    OFF_CTRL,
    OFF_ID,
    OFF_INFO,
    OFF_PERTURB,
    OFF_SKIP,
    OFF_TOTAL,
    OFF_WIN,
    OFF_WIN_IDX,
    OFF_WIN_SIG,
    PERTURB_EN,
    Measurement,
    localize,
    total,
    window_sigs,
)
from tbf_flow.codecs.protocols import (
    DUT_MAC,
    ETH_TYPE_ARP,
    ETH_TYPE_IPV4,
    IP_PROTO_ICMP,
    IP_PROTO_UDP,
)
from tbf_flow.flow import materialize
from tbf_flow.runner import FlowResult, StepRec, apply_post_checks
from tbf_flow.wb_udp import SIG_BASE

_BROADCAST = b"\xff" * 6
_DEFAULT_EXPECT_S = 2.0
_MIN_BOARD_EXPECT_S = 0.25
_DEFAULT_ARP_RETRY_S = 0.2
_PIN_EPS = frozenset({"key", "sw", "hex10", "hex32", "hex54", "led"})


class UnsupportedOnBoard(Exception):
    """This compiled op cannot be expressed on a userspace UDP socket."""

    def __init__(self, reason: str) -> None:
        self.reason = str(reason)
        super().__init__(self.reason)


class BoardPeer(Protocol):
    """UDP transport a board (or a fake) must provide.

    ``send_icmp`` / ``recv_icmp`` are optional. A peer without ``send_icmp``
    makes ICMP stimulus SKIP.
    """

    def send_udp(self, payload: bytes, dst_ip: str, dst_port: int, src_port: int) -> None: ...

    def recv_udp(self, timeout_s: float) -> tuple[bytes, tuple[str, int]] | None: ...

    def arp_lookup(self, ip: str) -> bytes | None: ...


def _ip_str(b: bytes) -> str:
    raw = bytes(b)
    if len(raw) != 4:
        raise ValueError(f"IPv4 must be 4 bytes, got {len(raw)}")
    return ".".join(str(x) for x in raw)


def _mac_bytes(text: str) -> bytes | None:
    token = text.strip().strip(",").replace("-", ":")
    parts = token.split(":")
    if len(parts) != 6:
        return None
    try:
        mac = bytes(int(p, 16) for p in parts)
    except ValueError:
        return None
    if mac == bytes(6):
        return None
    return mac


def _parse_neigh_text(text: str, ip: str) -> bytes | None:
    """MAC for ``ip`` from ``ip neigh`` or ``arp -a`` text. Incomplete rows are ignored."""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or ip not in line.replace("(", " ").replace(")", " ").split():
            # Windows ``arp -a`` lines contain the IP as its own column.
            if ip not in line.split():
                continue
        low = line.lower()
        if "incomplete" in low or "failed" in low:
            continue
        for tok in line.replace("(", " ").replace(")", " ").replace(",", " ").split():
            mac = _mac_bytes(tok)
            if mac is not None:
                return mac
    return None


def _read_neighbor(ip: str) -> bytes | None:
    """Read the OS neighbour table. Does not change NIC configuration."""
    if sys.platform.startswith("win"):
        commands = (["arp", "-a"],)
    else:
        commands = (["ip", "neigh", "show", ip], ["ip", "neigh"], ["arp", "-n", ip], ["arp", "-a"])
    for cmd in commands:
        try:
            out = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            continue
        mac = _parse_neigh_text(out.stdout or "", ip)
        if mac is not None:
            return mac
    return None


def parse_frame(frame: bytes) -> dict:
    """Classify an Ethernet frame with no FCS.

    Keys always include ``kind`` (``arp``, ``udp``, ``icmp``, ``other``, ``short``)
    and ``raw``. ARP adds ``oper``, ``sha``, ``spa``, ``tha``, ``tpa``. UDP adds
    ``src_ip``, ``dst_ip``, ``src_port``, ``dst_port``, ``payload``. ICMP adds
    ``src_ip``, ``dst_ip``, ``typ``. IPv4 options (IHL > 5) are skipped.
    """
    raw = bytes(frame)
    if len(raw) < 14:
        return {"kind": "short", "raw": raw}
    dst = raw[0:6]
    src = raw[6:12]
    ethertype = int.from_bytes(raw[12:14], "big")
    body = raw[14:]
    base = {"raw": raw, "dst_mac": dst, "src_mac": src, "ethertype": ethertype}
    if ethertype == ETH_TYPE_ARP:
        if len(body) < 28:
            return {**base, "kind": "short"}
        return {
            **base,
            "kind": "arp",
            "oper": int.from_bytes(body[6:8], "big"),
            "sha": body[8:14],
            "spa": body[14:18],
            "tha": body[18:24],
            "tpa": body[24:28],
        }
    if ethertype != ETH_TYPE_IPV4:
        return {**base, "kind": "other"}
    if len(body) < 20:
        return {**base, "kind": "short"}
    ihl = body[0] & 0x0F
    if ihl < 5:
        return {**base, "kind": "short"}
    ihl_bytes = ihl * 4
    if len(body) < ihl_bytes:
        return {**base, "kind": "short"}
    proto = body[9]
    src_ip = _ip_str(body[12:16])
    dst_ip = _ip_str(body[16:20])
    rest = body[ihl_bytes:]
    if proto == IP_PROTO_UDP:
        if len(rest) < 8:
            return {**base, "kind": "short"}
        src_port = int.from_bytes(rest[0:2], "big")
        dst_port = int.from_bytes(rest[2:4], "big")
        ulen = int.from_bytes(rest[4:6], "big")
        if ulen < 8:
            return {**base, "kind": "short"}
        payload = rest[8:ulen]
        if len(rest) < ulen:
            return {**base, "kind": "short"}
        return {
            **base,
            "kind": "udp",
            "src_ip": src_ip,
            "dst_ip": dst_ip,
            "src_port": src_port,
            "dst_port": dst_port,
            "payload": payload,
        }
    if proto == IP_PROTO_ICMP:
        if len(rest) < 1:
            return {**base, "kind": "short"}
        return {**base, "kind": "icmp", "src_ip": src_ip, "dst_ip": dst_ip, "typ": rest[0]}
    return {**base, "kind": "other", "src_ip": src_ip, "dst_ip": dst_ip}


class UdpPeer:
    """One datagram socket (plus a per-source-port cache) against a real board.

    ``arp_lookup`` sends a 1-byte UDP datagram on a throwaway socket to prime
    the neighbour entry (never on the flow socket: port 5000 is the DUT echo
    port and would bounce ``b"\x00"`` into the unread recv buffer), retries
    ``ip neigh`` / ``arp -a`` for ``arp_retry_s`` (default 0.2 s), then
    returns the MAC. ``min_timeout_s`` (default 0.25 s) is the floor applied
    to ``expect`` timeouts so a 2 ms sim limit is not a false OS-scheduling
    miss on a real socket.
    """

    def __init__(
        self,
        bind: tuple[str, int] = ("0.0.0.0", 0),
        default_host: str | None = None,
        default_port: int = 5000,
        *,
        min_timeout_s: float | None = None,
        arp_retry_s: float | None = None,
    ) -> None:
        self.bind_ip = bind[0]
        self.default_host = default_host
        self.default_port = int(default_port)
        self.min_timeout_s = (
            _MIN_BOARD_EXPECT_S if min_timeout_s is None else float(min_timeout_s)
        )
        self.arp_retry_s = (
            _DEFAULT_ARP_RETRY_S if arp_retry_s is None else float(arp_retry_s)
        )
        self._socks: dict[int, socket.socket] = {}
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind((self.bind_ip, int(bind[1])))
        self._socks[sock.getsockname()[1]] = sock
        self._sock = sock

    def _socket_for(self, src_port: int) -> socket.socket:
        port = int(src_port or 0)
        if port <= 0 or port in self._socks:
            if port in self._socks:
                self._sock = self._socks[port]
            return self._sock
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind((self.bind_ip, port))
        self._socks[port] = sock
        self._sock = sock
        return sock

    def send_udp(self, payload: bytes, dst_ip: str, dst_port: int, src_port: int) -> None:
        sock = self._socket_for(src_port)
        sock.sendto(bytes(payload), (dst_ip, int(dst_port)))

    def recv_udp(self, timeout_s: float) -> tuple[bytes, tuple[str, int]] | None:
        sock = self._sock
        sock.settimeout(timeout_s if timeout_s and timeout_s > 0 else 0.001)
        try:
            data, addr = sock.recvfrom(65535)
        except (socket.timeout, TimeoutError, OSError):
            return None
        return data, (str(addr[0]), int(addr[1]))

    def arp_lookup(self, ip: str) -> bytes | None:
        port = self.default_port or 5000
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.settimeout(0.05)
            try:
                probe.sendto(b"\x00", (ip, int(port)))
            except OSError:
                pass
            try:
                probe.recvfrom(65535)
            except (socket.timeout, TimeoutError, OSError):
                pass
        finally:
            probe.close()
        window = max(float(self.arp_retry_s), 0.0)
        deadline = time.perf_counter() + window
        mac = _read_neighbor(ip)
        while mac is None and time.perf_counter() < deadline:
            time.sleep(0.002)
            mac = _read_neighbor(ip)
        return mac

    def close(self) -> None:
        for sock in self._socks.values():
            try:
                sock.close()
            except OSError:
                pass
        self._socks.clear()


class FakePeer:
    """UDP echo stand-in. Delivers only to ``dut_ip`` or 127.0.0.1.

    ``arp_lookup`` returns the programmed table (default DUT MAC for
    192.168.1.50). Echoed datagrams are reported as source port 5000, the
    DUT echo port. ``recv_icmp`` stays empty.
    """

    def __init__(
        self,
        echo: tuple[str, int] | None = None,
        arp: dict[str, bytes] | None = None,
        dut_ip: str = "192.168.1.50",
        *,
        host: str | None = None,
        port: int | None = None,
    ) -> None:
        if echo is not None:
            self._host, self._port = str(echo[0]), int(echo[1])
        elif host is not None and port is not None:
            self._host, self._port = str(host), int(port)
        else:
            raise TypeError("FakePeer needs an echo server address")
        self.dut_ip = dut_ip
        self.arp_table: dict[str, bytes] = dict(arp or {dut_ip: DUT_MAC})
        self.icmp_sent: list[str] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", 0))
        self._armed = False

    def send_udp(self, payload: bytes, dst_ip: str, dst_port: int, src_port: int) -> None:
        del dst_port, src_port
        self._armed = True
        if dst_ip not in (self.dut_ip, "127.0.0.1", self._host):
            return
        self._sock.sendto(bytes(payload), (self._host, self._port))

    def recv_udp(self, timeout_s: float) -> tuple[bytes, tuple[str, int]] | None:
        self._sock.settimeout(timeout_s if timeout_s and timeout_s > 0 else 0.001)
        try:
            data, _addr = self._sock.recvfrom(65535)
        except (socket.timeout, TimeoutError, OSError):
            return None
        return data, (self.dut_ip, 5000)

    def arp_lookup(self, ip: str) -> bytes | None:
        """Programmed MAC after a who-has (this call) or a prior ``send_udp``."""
        self._armed = True
        mac = self.arp_table.get(ip)
        return bytes(mac) if mac is not None else None

    def send_icmp(self, dst_ip: str) -> None:
        self.icmp_sent.append(str(dst_ip))

    def recv_icmp(self, timeout_s: float) -> tuple | None:
        del timeout_s
        return None

    def drain(self) -> None:
        self._sock.settimeout(0.01)
        for _ in range(32):
            try:
                self._sock.recvfrom(65535)
            except (socket.timeout, TimeoutError, OSError):
                return

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


def _now(t0: int) -> int:
    return time.perf_counter_ns() - t0


def _as_frame(arg: object) -> bytes:
    if isinstance(arg, (bytes, bytearray)):
        return bytes(arg)
    return bytes.fromhex(str(arg))


def _expect_timeout(args: tuple, *, floor_s: float = 0.0) -> float:
    """``expect`` stores timeout in args[1]; fall back to 2.0 s.

    On a real board socket, pass ``floor_s=_board_floor(peer)`` (default
    0.25 s, overridable as ``UdpPeer.min_timeout_s``) so a sim timeout of
    2 ms is not a false timeout from OS scheduling jitter. FakePeer tests
    keep the raw converted value (floor 0).
    """
    if len(args) >= 2:
        try:
            val = int(args[1]) / 1e9
        except (TypeError, ValueError):
            val = _DEFAULT_EXPECT_S
    else:
        val = _DEFAULT_EXPECT_S
    if floor_s and floor_s > 0:
        return max(val, floor_s)
    return val


def _board_floor(peer: BoardPeer) -> float:
    """Configurable floor on a real OS socket; 0 on FakePeer so unit tests stay quick."""
    if hasattr(peer, "min_timeout_s"):
        return max(float(getattr(peer, "min_timeout_s")), 0.0)
    return _MIN_BOARD_EXPECT_S if isinstance(peer, UdpPeer) else 0.0


def _fail(rec: FlowResult, t0: int, line: str) -> None:
    rec.status = "FAIL"
    rec.fail_line = line
    rec.fail_ns = _now(t0)


def _check_tx_frame(parsed: dict) -> None:
    kind = parsed["kind"]
    raw = parsed["raw"]
    if len(raw) > 1518:
        raise UnsupportedOnBoard("oversize frame")
    dst = parsed.get("dst_mac")
    if dst is not None and dst != DUT_MAC and dst != _BROADCAST:
        raise UnsupportedOnBoard("wrong dest MAC cannot be set from a UDP socket")
    padded_legal = len(raw) >= 60 and kind in {"udp", "arp", "icmp"}
    if kind in {"udp", "arp", "icmp"} and padded_legal:
        return
    if kind in {"other", "short"} or len(raw) < 60 or not padded_legal:
        raise UnsupportedOnBoard("runt/raw frame")


def _do_tx(peer: BoardPeer, args: tuple, ctx: dict) -> None:
    if ctx["tx_in_step"] >= 1:
        raise UnsupportedOnBoard("cannot guarantee min IPG from a userspace UDP socket")
    ctx["tx_in_step"] += 1
    frame = _as_frame(args[0])
    parsed = parse_frame(frame)
    _check_tx_frame(parsed)
    kind = parsed["kind"]
    if kind == "arp":
        if int(parsed.get("oper", 0)) == 1:
            ctx["last_arp_mac"] = peer.arp_lookup(_ip_str(parsed["tpa"]))
        else:
            ctx["last_arp_mac"] = peer.arp_lookup(_ip_str(parsed["spa"]))
        return
    if kind == "udp":
        peer.send_udp(parsed["payload"], parsed["dst_ip"], int(parsed["dst_port"]), int(parsed["src_port"]))
        return
    if kind == "icmp":
        send_icmp = getattr(peer, "send_icmp", None)
        if not callable(send_icmp):
            raise UnsupportedOnBoard("ICMP not supported by this peer")
        send_icmp(parsed["dst_ip"])
        return
    raise UnsupportedOnBoard("runt/raw frame")


def _do_expect(peer: BoardPeer, args: tuple, ctx: dict, rec: FlowResult, t0: int) -> None:
    ctx["tx_in_step"] = 0
    parsed = parse_frame(_as_frame(args[0]))
    kind = parsed["kind"]
    if kind == "arp":
        mac = ctx.get("last_arp_mac")
        sha = parsed.get("sha")
        if mac is not None and (mac == DUT_MAC or mac == sha):
            return
        _fail(rec, t0, f"TBF FAIL expect: arp mac {mac!r}")
        return
    if kind == "udp":
        got = peer.recv_udp(_expect_timeout(args, floor_s=_board_floor(peer)))
        if got is None:
            _fail(rec, t0, "TBF FAIL expect: timeout")
            return
        data, addr = got
        exp_payload = parsed["payload"]
        exp_sport = int(parsed["src_port"])
        if addr is not None and len(addr) >= 2 and int(addr[1]) != exp_sport:
            _fail(rec, t0, f"TBF FAIL expect: src_port {addr[1]} != {exp_sport}")
            return
        if data != exp_payload:
            _fail(rec, t0, f"TBF FAIL expect: payload {data!r} != {exp_payload!r}")
        return
    if kind == "icmp":
        recv_icmp = getattr(peer, "recv_icmp", None)
        if not callable(recv_icmp):
            _fail(rec, t0, "TBF FAIL expect: icmp timeout")
            return
        got = recv_icmp(_expect_timeout(args, floor_s=_board_floor(peer)))
        if got is None:
            _fail(rec, t0, "TBF FAIL expect: icmp timeout")
        return
    _fail(rec, t0, f"TBF FAIL expect: unhandled kind {kind}")


def _do_expect_none(peer: BoardPeer, args: tuple, ctx: dict, rec: FlowResult, t0: int) -> None:
    ctx["tx_in_step"] = 0
    timeout_s = 0.001
    if args:
        try:
            timeout_s = int(args[0]) / 1e9
        except (TypeError, ValueError):
            timeout_s = 0.001
    got = peer.recv_udp(timeout_s if timeout_s > 0 else 0.001)
    if got is not None:
        _fail(rec, t0, "TBF FAIL expect_none: unexpected datagram")


def _drain(peer: BoardPeer) -> None:
    drain = getattr(peer, "drain", None)
    if callable(drain):
        drain()
        return
    recv = getattr(peer, "recv_udp", None)
    if not callable(recv):
        return
    for _ in range(32):
        try:
            got = recv(0.01)
        except Exception:
            return
        if not got:
            return


def _run_one(flow, peer: BoardPeer, bind: str | None) -> FlowResult:
    t0 = time.perf_counter_ns()
    shown = bind if bind is not None else peer
    rec = FlowResult(
        name=flow.name,
        status="NOT_RUN",
        reproducer=f"run_board_flows flow={flow.name} bind={shown}",
    )
    ctx: dict = {"last_arp_mac": None, "tx_in_step": 0}
    step_i = 0
    try:
        for op in flow.ops:
            kind = op[0]
            if kind == "step":
                step_i += 1
                name = str(op[1])
                rec.steps.append(StepRec(idx=step_i, name=name, t_ns=_now(t0)))
                rec.active_step = name
                if rec.status == "NOT_RUN":
                    rec.status = "running"
                ctx["tx_in_step"] = 0
            elif kind == "wait":
                continue
            elif kind == "run":
                time.sleep(int(op[1]) / 1e9)
            elif kind in {"arm", "disarm"}:
                continue
            elif kind == "cmd":
                _ep, ep_op, args = op[1], op[2], op[3]
                if _ep in _PIN_EPS:
                    continue
                if _ep == "phy_tx" and ep_op == "tx_bad_crc":
                    raise UnsupportedOnBoard("tx_bad_crc requires a raw bad FCS; cannot run over UDP")
                if _ep == "phy_tx" and ep_op == "tx":
                    _do_tx(peer, args, ctx)
                elif _ep == "phy_rx" and ep_op == "expect":
                    _do_expect(peer, args, ctx, rec, t0)
                elif _ep == "phy_rx" and ep_op == "expect_none":
                    _do_expect_none(peer, args, ctx, rec, t0)
                if rec.status == "FAIL":
                    break
            if rec.status == "FAIL":
                break
        else:
            if rec.status != "FAIL":
                rec.status = "PASS"
                if flow.post_checks:
                    apply_post_checks(rec, flow.post_checks)
    except UnsupportedOnBoard as exc:
        rec.status = "SKIP"
        rec.fail_line = f"TBF SKIP: {exc.reason}"
        rec.fail_ns = _now(t0)
    rec.t_start_ns = 0
    rec.t_end_ns = _now(t0)
    return rec



def _hil_host(peer: BoardPeer, bind: str | None) -> str | None:
    host = getattr(peer, "default_host", None)
    if host:
        return str(host)
    if bind and bind not in {"0.0.0.0", "::"}:
        return str(bind)
    return None


def _open_hil_client(peer: BoardPeer, host: str):
    from tbf_flow.wb_udp import WbClient, WbError, identify_hil_monitors

    timeout = max(_board_floor(peer), 0.25)
    client = WbClient(peer, host, timeout_s=timeout)
    try:
        if not identify_hil_monitors(client):
            return None
    except (WbError, OSError, ValueError):
        return None
    return client


def _program_hil(client) -> bool:
    from tbf_flow.wb_udp import WbError, program_hil_monitors

    try:
        program_hil_monitors(client)
        return True
    except (WbError, OSError, ValueError):
        return False


def reply_latency_armed(flow) -> bool:
    """Last arm/disarm of ``reply_latency`` in the compiled ops wins.

    Silent eth_flows (wrong IP, ICMP, bad FCS, …) disarm the sim window.
    The silicon twin must not fail those flows for an unanswered CRS_DV.
    """
    armed = True
    for op in getattr(flow, "ops", ()) or ():
        if not op:
            continue
        kind = op[0]
        name = op[1] if len(op) > 1 else ""
        if kind == "disarm" and name == "reply_latency":
            armed = False
        elif kind == "arm" and name == "reply_latency":
            armed = True
    return armed


def timeout_auto_fail(flow, snapshot: dict | None) -> bool:
    """Whether a timeout-checker error should fail the FlowResult.

    Fail only when the sim-side ``reply_latency`` monitor would also be
    armed and the on-chip HI is the default 1.6 ms window. A flow that
    programs a tight HI (``chk_tight_window``) checks STATUS itself.
    """
    if not reply_latency_armed(flow):
        return False
    from tbf_flow.wb_udp import REPLY_HI_CYCLES

    timeout = (snapshot or {}).get("timeout") or {}
    hi = timeout.get("hi")
    if hi is not None and int(hi) != int(REPLY_HI_CYCLES):
        return False
    return True


def apply_hil_snapshot(
    rec: FlowResult,
    snapshot: dict,
    *,
    t_ns: int = 0,
    fail_on_timeout: bool = True,
) -> None:
    """Merge on-chip checker counters into a FlowResult (same shape as sim)."""
    from tbf_flow.runner import Event

    timeout = snapshot.get("timeout") or {}
    period = snapshot.get("period") or {}
    errors = int(timeout.get("errors") or 0)
    rec.events.append(
        Event(
            t_ns,
            "dbg_chk_timeout",
            "status",
            f"errors={errors} max={int(timeout.get('max') or 0)} "
            f"edges={int(timeout.get('edges') or 0)}",
        )
    )
    rec.events.append(
        Event(
            t_ns,
            "dbg_chk_period",
            "status",
            f"errors={int(period.get('errors') or 0)} "
            f"min={int(period.get('min') or 0)} max={int(period.get('max') or 0)} "
            f"edges={int(period.get('edges') or 0)}",
        )
    )
    if errors and rec.status != "SKIP" and fail_on_timeout:
        rec.status = "FAIL"
        rec.monitor = rec.monitor or "reply_latency"
        rec.fail_line = (
            f"TBF FAIL mon reply_latency window: {errors} hardware errors "
            f"max={int(timeout.get('max') or 0)} cycles"
        )
        rec.fail_ns = t_ns


def run_board_flows(
    flows,
    peer: BoardPeer,
    *,
    bind: str | None = None,
    min_timeout_s: float | None = None,
    hil_monitors: bool | None = None,
) -> list[FlowResult]:
    """Materialize each flow, run it on ``peer``, return one FlowResult per flow.

    ``min_timeout_s`` overrides ``peer.min_timeout_s`` when the peer has that
    attribute. ``hil_monitors`` programs ``dbg_chk_*`` over UDP port 5002
    before each flow and reads them back after: True requires the checkers,
    False skips them, None auto-detects on a UdpPeer with a default host.
    """
    if min_timeout_s is not None and hasattr(peer, "min_timeout_s"):
        peer.min_timeout_s = float(min_timeout_s)
    if isinstance(flows, dict):
        items = list(flows.values())
    else:
        items = list(flows)
    host = _hil_host(peer, bind)
    auto = isinstance(peer, UdpPeer) and host is not None
    use_hil = auto if hil_monitors is None else bool(hil_monitors)
    client = None
    if use_hil:
        if host is None:
            if hil_monitors:
                raise UnsupportedOnBoard("hil monitors need a board IP")
        else:
            client = _open_hil_client(peer, host)
            if client is None and hil_monitors:
                raise UnsupportedOnBoard("dbg_chk_* not found on udp_wb_bridge")
    results: list[FlowResult] = []
    for item in items:
        flow = materialize(item)
        if client is not None:
            _program_hil(client)
            _drain(peer)
        rec = _run_one(flow, peer, bind)
        if client is not None:
            try:
                from tbf_flow.wb_udp import WbError, read_hil_monitors

                snap = read_hil_monitors(client)
                apply_hil_snapshot(
                    rec,
                    snap,
                    t_ns=rec.t_end_ns or 0,
                    fail_on_timeout=timeout_auto_fail(flow, snap),
                )
            except (WbError, OSError, ValueError):
                if hil_monitors:
                    rec.status = "FAIL"
                    rec.fail_line = "TBF FAIL: failed to read dbg_chk_* after the flow"
        results.append(rec)
        _drain(peer)
    return results


def program_sig(client, window: int, skip: int, perturb: int = 0, base: int = SIG_BASE) -> None:
    """CLEAR, program the window, then ARM ``dbg_sig_misr``."""
    client.write(base + OFF_CTRL, CTRL_CLEAR)
    client.write(base + OFF_WIN, int(window))
    client.write(base + OFF_SKIP, int(skip))
    client.write(base + OFF_PERTURB, int(perturb) & 0xFFFFFFFF)
    client.write(base + OFF_CTRL, CTRL_ARM)


def read_sig(client, n_ring: int, base: int = SIG_BASE) -> Measurement:
    """FLUSH (arm off) and read beats, count, total, and the signature ring."""
    client.write(base + OFF_CTRL, CTRL_FLUSH)
    beats = int(client.read(base + OFF_BEATS))
    count = int(client.read(base + OFF_COUNT))
    tot = int(client.read(base + OFF_TOTAL))
    sigs: list[int] = []
    for i in range(min(count, int(n_ring))):
        client.write(base + OFF_WIN_IDX, i)
        sigs.append(int(client.read(base + OFF_WIN_SIG)))
    return Measurement(beats, count, tot, sigs)


@dataclass
class LockstepReport:
    match: bool
    beats_ref: int
    beats_board: int
    windows: int
    window: int
    total_ref: int
    total_board: int
    runs: int
    localization: dict
    perturb: int | None
    beat: int | None
    beat_t_ns: int | None
    rewind: dict | None
    rewind_cmd: str | None

    def as_dict(self) -> dict:
        total_ref = int(self.total_ref)
        total_board = int(self.total_board)
        return {
            "match": bool(self.match),
            "beats_ref": int(self.beats_ref),
            "beats_board": int(self.beats_board),
            "windows": int(self.windows),
            "window": int(self.window),
            "total_ref": total_ref,
            "total_board": total_board,
            "total_ref_hex": f"{total_ref & 0xFFFFFFFF:08X}",
            "total_board_hex": f"{total_board & 0xFFFFFFFF:08X}",
            "runs": int(self.runs),
            "localization": self.localization,
            "perturb": None if self.perturb is None else int(self.perturb),
            "beat": None if self.beat is None else int(self.beat),
            "beat_t_ns": None if self.beat_t_ns is None else int(self.beat_t_ns),
            "rewind": self.rewind,
            "rewind_cmd": self.rewind_cmd,
        }

    def line(self) -> str:
        href = f"{int(self.total_ref) & 0xFFFFFFFF:08X}"
        hboard = f"{int(self.total_board) & 0xFFFFFFFF:08X}"
        reason = (self.localization or {}).get("reason")
        if self.match:
            return (
                f"tbf: lockstep MATCH beats={int(self.beats_ref)} windows={int(self.windows)} "
                f"W={int(self.window)} total={href}"
            )
        if reason == "localized":
            return (
                f"tbf: lockstep DIVERGED beat={self.beat} window={(self.localization or {}).get('window0')} "
                f"W={int(self.window)} runs={int(self.runs)} total_ref={href} total_board={hboard}"
            )
        return (
            f"tbf: lockstep DIVERGED unlocalized reason={reason} "
            f"window={(self.localization or {}).get('window0')} W={int(self.window)} "
            f"runs={int(self.runs)} total_ref={href} total_board={hboard}"
        )


def run_board_lockstep(
    flows,
    peer: BoardPeer,
    ref,
    *,
    bind: str | None = None,
    window: int = 16,
    perturb: int | None = None,
    min_timeout_s: float | None = None,
    hil_monitors: bool | None = None,
    base: int = SIG_BASE,
    client=None,
    run_flows_fn: Callable | None = None,
    ref_times: list[int] | None = None,
) -> tuple[list[FlowResult], LockstepReport]:
    """Compare board window signatures to ``ref`` and bisect the first divergent beat.

    ``ref`` is the simulation beat byte-strings. ``run_flows_fn`` replaces
    ``run_board_flows`` (tests pass a feeder). The first flow result list is
    the one returned.
    """
    host = _hil_host(peer, bind)
    if client is None:
        if host is None:
            raise UnsupportedOnBoard("lockstep needs a board IP")
        from tbf_flow.wb_udp import WbClient

        client = WbClient(peer, host, timeout_s=max(_board_floor(peer), 0.25))
    if int(client.read(base + OFF_ID)) != ID_SIG:
        raise UnsupportedOnBoard("dbg_sig_misr not found at 0x%08X" % base)
    n_ring = int(client.read(base + OFF_INFO)) & 0xFFFF
    if n_ring == 0:
        raise UnsupportedOnBoard("dbg_sig_misr ring depth is 0 at 0x%08X" % base)
    pert = (PERTURB_EN | (int(perturb) & 0x7FFFFFFF)) if perturb is not None else 0
    run = run_flows_fn or (
        lambda: run_board_flows(
            flows,
            peer,
            bind=bind,
            min_timeout_s=min_timeout_s,
            hil_monitors=hil_monitors,
        )
    )
    first_results = None
    first_m: Measurement | None = None

    def measure(w: int, skip: int) -> Measurement:
        nonlocal first_results, first_m
        program_sig(client, w, skip, pert, base)
        try:
            _drain(peer)
        except AttributeError:
            pass
        res = run()
        got = read_sig(client, n_ring, base)
        if first_results is None:
            first_results = res
            first_m = got
        return got

    loc = localize(measure, ref, int(window), n_ring)
    ref_sigs = window_sigs(ref, loc.first_window, 0, flush=True)
    beat = loc.beat
    beat_t_ns = None
    if ref_times and beat is not None and beat < len(ref_times):
        beat_t_ns = int(ref_times[beat])
    board_total = int(first_m.total) if first_m is not None else 0
    board_beats = int(first_m.beats) if first_m is not None else 0
    report = LockstepReport(
        match=loc.reason == "match",
        beats_ref=len(ref),
        beats_board=board_beats,
        windows=len(ref_sigs),
        window=int(loc.first_window),
        total_ref=total(ref_sigs),
        total_board=board_total,
        runs=int(loc.runs),
        localization=loc.as_dict(),
        perturb=None if perturb is None else int(perturb),
        beat=None if beat is None else int(beat),
        beat_t_ns=beat_t_ns,
        rewind=None,
        rewind_cmd=None,
    )
    results = list(first_results) if first_results is not None else []
    return results, report


__all__ = [
    "BoardPeer",
    "FakePeer",
    "LockstepReport",
    "UdpPeer",
    "UnsupportedOnBoard",
    "apply_hil_snapshot",
    "parse_frame",
    "program_sig",
    "read_sig",
    "reply_latency_armed",
    "run_board_flows",
    "run_board_lockstep",
    "timeout_auto_fail",
]
