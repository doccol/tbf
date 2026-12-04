"""udp_wb_bridge monitor-twin helpers: codec, program/read, FlowResult merge."""

from __future__ import annotations

import struct

from tbf_flow.board import apply_hil_snapshot, reply_latency_armed, timeout_auto_fail
from tbf_flow.runner import FlowResult
from tbf_flow.wb_udp import (
    CMD_READ,
    CMD_WRITE,
    ID_PERIOD,
    ID_TIMEOUT,
    OFF_ERRORS,
    OFF_ID,
    OFF_STATUS,
    PERIOD_BASE,
    REPLY_HI_CYCLES,
    TIMEOUT_BASE,
    WB_PORT,
    WbClient,
    pack_read,
    pack_write,
    program_hil_monitors,
    read_hil_monitors,
    read_reply_payload,
    scale_cycles,
    unpack_read,
    write_reply_payload,
)


def test_scale_and_ids():
    assert scale_cycles(80_000) == 100_000
    assert REPLY_HI_CYCLES == 100_000
    assert unpack_read(read_reply_payload(7, ID_PERIOD)) == ID_PERIOD
    assert write_reply_payload(3)[4] == 0


class RegisterPeer:
    """Minimal Wishbone UDP peer with a dbg_chk_* register file."""

    def __init__(self) -> None:
        self.regs = {
            PERIOD_BASE + OFF_ID: ID_PERIOD,
            TIMEOUT_BASE + OFF_ID: ID_TIMEOUT,
        }
        self._pending: list[bytes] = []

    def send_udp(self, payload: bytes, dst_ip: str, dst_port: int, src_port: int) -> None:
        del dst_ip, src_port
        assert dst_port == WB_PORT
        assert len(payload) >= 5
        seq = struct.unpack(">I", payload[:4])[0]
        cmd = payload[4]
        if cmd == CMD_READ:
            addr = struct.unpack(">I", payload[5:9])[0]
            self._pending.append(read_reply_payload(seq, self.regs.get(addr, 0)))
        elif cmd == CMD_WRITE:
            addr, val = struct.unpack(">II", payload[5:13])
            self.regs[addr] = val & 0xFFFFFFFF
            if addr in (PERIOD_BASE + OFF_STATUS, TIMEOUT_BASE + OFF_STATUS):
                base = addr - OFF_STATUS
                for off in (0x0C, 0x10, 0x14, 0x18):  # MIN MAX EDGES ERRORS
                    self.regs[base + off] = 0
                self.regs[addr] = 0
            self._pending.append(write_reply_payload(seq))
        else:
            raise AssertionError(f"bad cmd {cmd:#x}")

    def recv_udp(self, timeout_s: float):
        del timeout_s
        if not self._pending:
            return None
        data = self._pending.pop(0)
        return data, ("192.168.1.50", WB_PORT)

    def arp_lookup(self, ip: str):
        del ip
        return None


def test_program_and_read_register_peer():
    peer = RegisterPeer()
    client = WbClient(peer, "192.168.1.50", timeout_s=0.05)
    assert client.read(PERIOD_BASE + OFF_ID) == ID_PERIOD
    assert client.read(TIMEOUT_BASE + OFF_ID) == ID_TIMEOUT
    program_hil_monitors(client)
    snap = read_hil_monitors(client)
    assert snap["timeout"]["lo"] == 1
    assert snap["timeout"]["hi"] == REPLY_HI_CYCLES
    assert snap["timeout"]["errors"] == 0
    peer.regs[TIMEOUT_BASE + OFF_ERRORS] = 1
    peer.regs[TIMEOUT_BASE + OFF_STATUS] = 3
    peer.regs[TIMEOUT_BASE + 0x10] = 40  # MAX
    snap = read_hil_monitors(client)
    rec = FlowResult(name="udp_echo", status="PASS")
    apply_hil_snapshot(rec, snap, t_ns=5000)
    assert rec.status == "FAIL"
    assert rec.monitor == "reply_latency"
    assert rec.fail_line is not None and "hardware errors" in rec.fail_line
    assert any(e.src == "dbg_chk_timeout" for e in rec.events)
    assert any(e.src == "dbg_chk_period" for e in rec.events)


def test_clean_snapshot_keeps_a_pass():
    rec = FlowResult(name="udp_echo", status="PASS")
    apply_hil_snapshot(
        rec,
        {
            "timeout": {"errors": 0, "max": 200, "edges": 1},
            "period": {"errors": 0, "min": 65536, "max": 65536, "edges": 2},
        },
    )
    assert rec.status == "PASS"
    assert rec.monitor is None
    assert rec.fail_line is None


def test_wb_reply_udp_checksum_is_nonzero():
    from tbf_flow.codecs.protocols import udp_echo_reply
    from tbf_flow.wb_udp import OFF_ID, PERIOD_BASE, WB_PORT, patch_udp_checksum, read_reply_payload, ID_PERIOD

    raw = udp_echo_reply(read_reply_payload(1, ID_PERIOD), src_port=WB_PORT, dst_port=0x9C40)
    assert raw[40:42] == b"\x00\x00"
    patched = patch_udp_checksum(raw)
    assert patched[40:42] != b"\x00\x00"
    assert patched[:40] == raw[:40]

def test_disarmed_reply_latency_keeps_a_pass():
    """wrong_ip_dropped disarms the sim window; leftover CRS_DV must not fail it.

    Fail-before (Windows HIL, 2026-11-30 14:32 CET, 2c41bb0):
    wrong_ip_dropped was FAIL mon reply_latency with 1 hardware error.
    Evidence: evidence/hw/eth_flows-2c41bb0-failbefore.json.
    """
    from tbf_flow.flow import Flow, Rig

    rec = FlowResult(name="wrong_ip_dropped", status="PASS")
    snap = {
        "timeout": {"errors": 1, "max": 959540, "edges": 1, "hi": 100000},
        "period": {"errors": 0, "min": 0, "max": 0, "edges": 0},
    }
    apply_hil_snapshot(rec, snap, t_ns=1000, fail_on_timeout=False)
    assert rec.status == "PASS"
    assert rec.fail_line is None
    assert any(e.src == "dbg_chk_timeout" and "errors=1" in e.val for e in rec.events)

    rig = Rig()
    rig.mon.disarm("reply_latency")
    with rig.step("UDP to 192.168.1.51 is dropped"):
        rig.run(20)
    flow = Flow(name="wrong_ip_dropped", ops=list(rig.ops), steps=list(rig.step_names))
    assert reply_latency_armed(flow) is False
    assert timeout_auto_fail(flow, snap) is False


def test_tight_window_snapshot_does_not_override_the_flow():
    """chk_tight_window programs HI=2 and checks STATUS itself.

    Fail-before (Windows HIL, 2026-11-30 14:32 CET, 2c41bb0):
    apply_hil_snapshot failed the flow with 18 hardware errors after the
    intended trip. Evidence: evidence/hw/mon_flows-2c41bb0-failbefore.json.
    """
    from tbf_flow.flow import Flow

    rec = FlowResult(name="chk_tight_window", status="PASS")
    snap = {
        "timeout": {"errors": 18, "max": 687, "edges": 18, "hi": 2},
        "period": {"errors": 0, "min": 0, "max": 0, "edges": 0},
    }
    flow = Flow(name="chk_tight_window", ops=[], steps=[])
    assert timeout_auto_fail(flow, snap) is False
    apply_hil_snapshot(
        rec, snap, t_ns=2000, fail_on_timeout=timeout_auto_fail(flow, snap)
    )
    assert rec.status == "PASS"
    assert rec.fail_line is None


def test_default_window_still_fails_an_armed_echo():
    from tbf_flow.flow import Flow
    from tbf_flow.wb_udp import REPLY_HI_CYCLES

    rec = FlowResult(name="udp_echo", status="PASS")
    snap = {
        "timeout": {"errors": 1, "max": 40, "edges": 1, "hi": REPLY_HI_CYCLES},
        "period": {"errors": 0, "min": 0, "max": 0, "edges": 0},
    }
    flow = Flow(name="udp_echo", ops=[], steps=[])
    assert reply_latency_armed(flow) is True
    assert timeout_auto_fail(flow, snap) is True
    apply_hil_snapshot(
        rec, snap, t_ns=3000, fail_on_timeout=timeout_auto_fail(flow, snap)
    )
    assert rec.status == "FAIL"
    assert rec.monitor == "reply_latency"

