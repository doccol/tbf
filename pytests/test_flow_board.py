"""Board-in-the-loop runner against a loopback UDP echo peer."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import socket
import sys
import threading
import time
from pathlib import Path

from tbf_flow.board import FakePeer, parse_frame, run_board_flows
from tbf_flow.codecs.protocols import (
    DUT_IP,
    DUT_MAC,
    HOST_IP,
    UDP_ECHO_PORT,
    arp_request,
    udp_echo_reply,
    udp_frame,
)
from tbf_flow.flow import Flow, Rig
from tbf_flow.report import to_html, to_llm

_TBF = repo_root() / "projects" / "de10_eth" / "tbf"
if str(_TBF) not in sys.path:
    sys.path.insert(0, str(_TBF))

import eth_flows  # noqa: E402


def start_echo_server():
    """Background UDP echo on 127.0.0.1:0. Returns (host, port, stop_fn)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(0.05)
    host, port = sock.getsockname()[:2]
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                sock.sendto(data, addr)
            except OSError:
                break

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()

    def stop_fn() -> None:
        stop.set()
        try:
            sock.close()
        except OSError:
            pass
        thread.join(timeout=1)

    return host, port, stop_fn


def _peer(host, port, **kwargs):
    return FakePeer((host, port), arp={"192.168.1.50": DUT_MAC}, dut_ip="192.168.1.50", **kwargs)


class _NopePeer:
    """Replies ``NOPE`` to every UDP expect. ARP still resolves."""

    def __init__(self) -> None:
        self._pending: bytes | None = None

    def send_udp(self, payload: bytes, dst_ip: str, dst_port: int, src_port: int) -> None:
        del payload, dst_ip, dst_port, src_port
        self._pending = b"NOPE"

    def recv_udp(self, timeout_s: float):
        del timeout_s
        if self._pending is None:
            return None
        data, self._pending = self._pending, None
        return data, ("192.168.1.50", UDP_ECHO_PORT)

    def arp_lookup(self, ip: str):
        del ip
        return DUT_MAC

    def drain(self) -> None:
        self._pending = None


class _ImmediatePeer:
    """A datagram is already waiting for every recv."""

    def send_udp(self, payload: bytes, dst_ip: str, dst_port: int, src_port: int) -> None:
        del payload, dst_ip, dst_port, src_port

    def recv_udp(self, timeout_s: float):
        del timeout_s
        return b"\x01", ("127.0.0.1", 9)

    def arp_lookup(self, ip: str):
        del ip
        return None

    def drain(self) -> None:
        return None


def test_parse_frame_arp_and_udp():
    arp = parse_frame(arp_request())
    assert arp["kind"] == "arp"
    assert arp["oper"] == 1
    assert arp["tpa"] == DUT_IP
    assert arp["spa"] == HOST_IP
    assert arp["raw"] == arp_request()

    hello = b"HELLO DE10"
    sent = parse_frame(udp_frame(hello))
    assert sent["kind"] == "udp"
    assert sent["src_ip"] == "192.168.1.10"
    assert sent["dst_ip"] == "192.168.1.50"
    assert sent["dst_port"] == UDP_ECHO_PORT
    assert sent["payload"] == hello

    reply = parse_frame(udp_echo_reply(hello))
    assert reply["kind"] == "udp"
    assert reply["src_port"] == UDP_ECHO_PORT
    assert reply["dst_ip"] == "192.168.1.10"
    assert reply["src_ip"] == "192.168.1.50"
    assert reply["payload"] == hello


def test_arp_udp_and_max_pass():
    host, port, stop = start_echo_server()
    try:
        flows = eth_flows.make_flows()
        names = ["arp_reply", "udp_echo", "udp_echo_max"]
        results = run_board_flows([flows[n] for n in names], _peer(host, port), bind="127.0.0.1")
        assert [r.status for r in results] == ["PASS", "PASS", "PASS"]
        expected_steps = {
            "arp_reply": ["reset", "who-has 192.168.1.50"],
            "udp_echo": ["reset", "echo HELLO DE10", "echo min 18-byte payload"],
            "udp_echo_max": ["reset", "echo 1472-byte payload"],
        }
        for rec in results:
            assert rec.steps[0].name == "reset"
            assert [s.name for s in rec.steps] == expected_steps[rec.name]
        text = to_llm(results)
        for name in names:
            assert f"flow={name}" in text
            assert "status=PASS" in text
    finally:
        stop()


def test_wrong_ip_and_icmp_pass():
    host, port, stop = start_echo_server()
    try:
        flows = eth_flows.make_flows()
        results = run_board_flows(
            [flows["wrong_ip_dropped"], flows["icmp_no_reply"]],
            _peer(host, port),
        )
        assert [r.name for r in results] == ["wrong_ip_dropped", "icmp_no_reply"]
        assert [r.status for r in results] == ["PASS", "PASS"]
    finally:
        stop()


def test_skip_raw_only_flows():
    host, port, stop = start_echo_server()
    try:
        flows = eth_flows.make_flows()
        names = [
            "back_to_back",
            "bad_crc_dropped",
            "bad_crc_armed",
            "runt_dropped",
            "oversize_dropped",
            "wrong_mac_dropped",
        ]
        results = run_board_flows([flows[n] for n in names], _peer(host, port))
        assert [r.status for r in results] == ["SKIP"] * len(names)
        for rec in results:
            assert rec.fail_line is not None and rec.fail_line.startswith("TBF SKIP:")
        b2b = results[0]
        assert "min IPG" in b2b.fail_line
        assert any(s.name.startswith("two frames") for s in b2b.steps)
    finally:
        stop()


def test_payload_mismatch_fails():
    flows = eth_flows.make_flows()
    results = run_board_flows([flows["udp_echo"]], _NopePeer())
    assert results[0].status == "FAIL"
    assert results[0].fail_line is not None and "TBF FAIL" in results[0].fail_line


def test_expect_none_fails_when_a_packet_arrives():
    rig = Rig()
    with rig.step("silence"):
        rig.ep("phy_rx").cmd("expect_none", 200_000)
    flow = Flow(name="expect_none_only", ops=list(rig.ops), steps=list(rig.step_names))
    results = run_board_flows([flow], _ImmediatePeer())
    assert results[0].status == "FAIL"
    assert results[0].fail_line == "TBF FAIL expect_none: unexpected datagram"


def test_same_verdict_shape():
    host, port, stop = start_echo_server()
    try:
        flows = eth_flows.make_flows()
        results = run_board_flows([flows["arp_reply"]], _peer(host, port))
        rec = results[0]
        assert rec.status == "PASS"
        for attr in ("name", "status", "steps", "events", "fail_line"):
            assert hasattr(rec, attr)
        assert rec.events == [] or isinstance(rec.events, list)
        page = to_html(results)
        assert rec.name in page
    finally:
        stop()


def test_expect_timeout_floor():
    from tbf_flow.board import _expect_timeout

    assert _expect_timeout(("udp", 2_000_000)) == 0.002
    assert _expect_timeout(("udp", 2_000_000), floor_s=0.25) == 0.25
    assert _expect_timeout(("udp", 2_000_000_000), floor_s=0.25) == 2.0
    assert _expect_timeout(("udp",), floor_s=0.25) == 2.0


def test_udp_peer_arp_lookup_does_not_pollute_recv_buffer(monkeypatch):
    """The ARP primer must not use the flow socket: the DUT echo port would bounce b"\\x00" back."""
    from tbf_flow.board import UdpPeer

    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    stop = threading.Event()

    def echo() -> None:
        srv.settimeout(0.05)
        while not stop.is_set():
            try:
                data, addr = srv.recvfrom(65535)
            except (socket.timeout, TimeoutError, OSError):
                continue
            try:
                srv.sendto(data, addr)
            except OSError:
                return

    thread = threading.Thread(target=echo, daemon=True)
    thread.start()
    monkeypatch.setattr(
        "tbf_flow.board._read_neighbor", lambda ip: b"\x02\x00\x00\x00\x00\x01"
    )
    peer = UdpPeer(bind=("127.0.0.1", 0), default_port=port)
    try:
        mac = peer.arp_lookup("127.0.0.1")
        assert mac == b"\x02\x00\x00\x00\x00\x01"
        time.sleep(0.05)
        got = peer.recv_udp(0.05)
        assert got is None, got
    finally:
        stop.set()
        peer.close()
        srv.close()
        thread.join(timeout=1)


def test_min_timeout_s_is_configurable():
    from tbf_flow.board import UdpPeer, _board_floor, _expect_timeout

    peer = UdpPeer(bind=("127.0.0.1", 0), min_timeout_s=0.5)
    try:
        assert _board_floor(peer) == 0.5
        assert _expect_timeout(("udp", 2_000_000), floor_s=_board_floor(peer)) == 0.5
        peer.min_timeout_s = 0.0
        assert _board_floor(peer) == 0.0
        assert _expect_timeout(("udp", 2_000_000), floor_s=_board_floor(peer)) == 0.002
    finally:
        peer.close()


def test_run_board_flows_overrides_min_timeout():
    from tbf_flow.board import FakePeer, run_board_flows

    peer = FakePeer(("127.0.0.1", 9))
    peer.min_timeout_s = 0.0
    run_board_flows([], peer, min_timeout_s=0.4)
    assert peer.min_timeout_s == 0.4


def test_arp_lookup_retries_until_neighbor_appears(monkeypatch):
    from tbf_flow.board import UdpPeer

    calls = {"n": 0}

    def _read(ip: str):
        del ip
        calls["n"] += 1
        if calls["n"] < 3:
            return None
        return b"\x02\x00\x00\x00\x00\x01"

    monkeypatch.setattr("tbf_flow.board._read_neighbor", _read)
    peer = UdpPeer(bind=("127.0.0.1", 0), default_port=1, arp_retry_s=0.05)
    try:
        mac = peer.arp_lookup("127.0.0.1")
        assert mac == b"\x02\x00\x00\x00\x00\x01"
        assert calls["n"] >= 3
    finally:
        peer.close()
