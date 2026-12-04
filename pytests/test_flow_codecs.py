"""Round-trip and fault-hook tests for tbf_flow.codecs."""

from __future__ import annotations

import pytest

from tbf_flow.codecs import (
    Packet,
    bytes_,
    crc16,
    crc16_field,
    crc32,
    crc32_field,
    ip_checksum,
    ip_checksum_field,
    length,
    uint,
)
from tbf_flow.codecs.protocols import PtpReq, PtpResp, UdpUartFrame, UdpWbRead, UdpWbWrite


def test_crc_known_vectors() -> None:
    msg = b"123456789"
    assert crc16(msg, "ccitt-false") == 0x29B1
    assert crc16(msg, "modbus") == 0x4B37
    assert crc32(msg) == 0xCBF43926


def test_udp_wb_roundtrip_and_length() -> None:
    frame = UdpWbWrite(addr=0x10, data=0xDEADBEEF)
    raw = frame.pack()
    assert len(raw) == 1 + 2 + 4 + 4 + 2
    assert frame.length == len(raw)
    back = UdpWbWrite.unpack(raw)
    assert back.op == 1 and back.addr == 0x10 and back.data == 0xDEADBEEF
    assert back.crc == crc16(raw[:-2], "ccitt-false")
    read = UdpWbRead(addr=0x20, data=0)
    got = UdpWbRead.unpack(read.pack())
    assert got.op == 2 and got.addr == 0x20 and got.length == 13


def test_endian_and_modbus_crc() -> None:
    class Le(Packet):
        endian = "little"
        layout = (
            uint("n", 16),
            crc16_field("crc", "modbus"),
        )

    raw = Le(n=0x0102).pack()
    assert raw[:2] == b"\x02\x01"
    assert int.from_bytes(raw[2:], "little") == crc16(raw[:2], "modbus")
    assert Le.unpack(raw).n == 0x0102


def test_crc32_and_ip_checksum_fields() -> None:
    class Wrap(Packet):
        layout = (
            bytes_("body", 9),
            crc32_field("crc"),
            ip_checksum_field("sum"),
        )

    body = b"123456789"
    raw = Wrap(body=body).pack()
    assert int.from_bytes(raw[9:13], "big") == 0xCBF43926
    assert int.from_bytes(raw[13:15], "big") == ip_checksum(raw[:13])
    back = Wrap.unpack(raw)
    assert back.body == body and back.crc == 0xCBF43926


def test_uart_and_ptp() -> None:
    uart = UdpUartFrame(port=7, payload=b"\x01\x02\x03")
    raw = uart.pack()
    assert uart.length == 3
    assert UdpUartFrame.unpack(raw).payload == b"\x01\x02\x03"
    ts = b"\x00\x01\x02\x03\x04\x05\x06\x07"
    req = PtpReq(seq=9, timestamp=ts).pack()
    resp = PtpResp(seq=9, timestamp=ts).pack()
    assert PtpReq.unpack(req).seq == 9
    assert PtpResp.unpack(resp).kind == 1
    assert req[0] == 0 and resp[0] == 1


def test_pretty_and_hooks() -> None:
    frame = UdpWbWrite(addr=1, data=2)
    good = frame.pack()
    text = frame.pretty()
    assert text.startswith("UdpWbWrite(")
    assert "addr=0x1" in text and "data=0x2" in text and "crc=0x" in text
    bad = UdpWbWrite(addr=1, data=2).pack(bad_crc=True)
    assert bad[:-2] == good[:-2]
    assert bad[-2:] != good[-2:]
    forced = UdpWbWrite(addr=1, data=2).pack(override_crc=0xABCD, override_addr=5)
    assert UdpWbWrite.unpack(forced).addr == 5
    assert forced[-2:] == b"\xAB\xCD"


def test_unpack_truncated() -> None:
    with pytest.raises(ValueError, match="truncated"):
        UdpWbWrite.unpack(b"\x01\x00")
    with pytest.raises(ValueError, match="truncated"):
        UdpUartFrame.unpack(b"\x00\x01\x00\x05\xff")


def test_length_field_used_by_bytes() -> None:
    class Msg(Packet):
        layout = (
            length("n", 8, of="payload"),
            bytes_("payload", "n"),
        )

    pkt = Msg(payload=b"abcd")
    assert pkt.pack() == b"\x04abcd"
    assert Msg.unpack(b"\x02xy").payload == b"xy"


def test_ethernet_arp_udp_icmp_roundtrip() -> None:
    from tbf_flow.codecs.protocols import (
        Arp,
        EthHeader,
        arp_reply,
        arp_request,
        icmp_echo,
        udp_echo_reply,
        udp_frame,
    )

    req = arp_request()
    assert len(req) == 60
    eth = EthHeader.unpack(req[:14])
    assert eth.ethertype == 0x0806
    arp = Arp.unpack(req[14:42])
    assert arp.oper == 1 and arp.tpa == bytes.fromhex("c0a80132")
    rep = arp_reply()
    assert Arp.unpack(rep[14:42]).oper == 2
    hello = b"HELLO DE10"
    frame = udp_frame(hello)
    back = udp_echo_reply(hello)
    assert frame[36:38] == (5000).to_bytes(2, "big")
    assert back[34:36] == (5000).to_bytes(2, "big")
    assert back[42:42 + len(hello)] == hello
    ping = icmp_echo(b"ping")
    assert ping[14 + 20] == 8
    assert len(ping) == 60
