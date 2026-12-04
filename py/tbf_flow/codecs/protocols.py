"""Example frames used by the flow runner.

UdpWbWrite / UdpWbRead
    ``op`` (u8) ``length`` (u16, whole frame) ``addr`` (u32) ``data`` (u32) ``crc`` (CRC-16/CCITT-FALSE).
    Write ``op`` is 1, read ``op`` is 2. ``data`` is the write data or the read-response word.

UdpUartFrame
    ``port`` (u16) ``length`` (u16, payload size) ``payload`` (bytes).

PtpReq / PtpResp
    ``kind`` (u8, 0 request / 1 response) ``seq`` (u16) ``timestamp`` (8 bytes).
"""

from __future__ import annotations

from tbf_flow.codecs import Packet, bytes_, crc16_field, ip_checksum, length, uint


class UdpWbWrite(Packet):
    """Wishbone write: address, data, length and CRC-16."""

    layout = (
        uint("op", 8, default=1),
        length("length", 16),
        uint("addr", 32),
        uint("data", 32),
        crc16_field("crc", "ccitt-false"),
    )


class UdpWbRead(Packet):
    """Wishbone read: address, data word, length and CRC-16."""

    layout = (
        uint("op", 8, default=2),
        length("length", 16),
        uint("addr", 32),
        uint("data", 32),
        crc16_field("crc", "ccitt-false"),
    )


class UdpUartFrame(Packet):
    """UART byte burst: port, payload length, payload."""

    layout = (
        uint("port", 16),
        length("length", 16, of="payload"),
        bytes_("payload", "length"),
    )


class PtpReq(Packet):
    """PTP delay-request: sequence and 8-byte timestamp."""

    layout = (
        uint("kind", 8, default=0),
        uint("seq", 16),
        bytes_("timestamp", 8),
    )


class PtpResp(Packet):
    """PTP delay-response: sequence and 8-byte timestamp."""

    layout = (
        uint("kind", 8, default=1),
        uint("seq", 16),
        bytes_("timestamp", 8),
    )



ETH_TYPE_ARP = 0x0806
ETH_TYPE_IPV4 = 0x0800
IP_PROTO_ICMP = 1
IP_PROTO_UDP = 17
ICMP_ECHO = 8
ICMP_ECHO_REPLY = 0

DUT_MAC = bytes.fromhex("020000000001")
HOST_MAC = bytes.fromhex("020000000099")
DUT_IP = bytes.fromhex("c0a80132")  # 192.168.1.50
HOST_IP = bytes.fromhex("c0a8010a")  # 192.168.1.10
UDP_ECHO_PORT = 5000
UDP_STAT_PORT = 5001


def pad60(frame: bytes) -> bytes:
    """Pad an Ethernet payload (no FCS) to the 60-byte legal minimum."""
    if len(frame) < 60:
        return frame + bytes(60 - len(frame))
    return frame


def as_mac(value: bytes | str) -> bytes:
    if isinstance(value, str):
        return bytes.fromhex(value.replace(":", ""))
    data = bytes(value)
    if len(data) != 6:
        raise ValueError(f"MAC must be 6 bytes, got {len(data)}")
    return data


def as_ip(value: bytes | str) -> bytes:
    if isinstance(value, str) and "." in value:
        parts = value.split(".")
        if len(parts) != 4:
            raise ValueError(f"bad IPv4 address {value!r}")
        return bytes(int(p) for p in parts)
    if isinstance(value, str):
        return bytes.fromhex(value)
    data = bytes(value)
    if len(data) != 4:
        raise ValueError(f"IPv4 must be 4 bytes, got {len(data)}")
    return data


class EthHeader(Packet):
    """Destination, source, EtherType. Payload is not part of this header."""

    layout = (
        bytes_("dst", 6),
        bytes_("src", 6),
        uint("ethertype", 16),
    )


class Arp(Packet):
    """28-byte ARP body (Ethernet/IPv4). oper 1 is request, 2 is reply."""

    layout = (
        uint("htype", 16, default=1),
        uint("ptype", 16, default=0x0800),
        uint("hlen", 8, default=6),
        uint("plen", 8, default=4),
        uint("oper", 16),
        bytes_("sha", 6),
        bytes_("spa", 4),
        bytes_("tha", 6),
        bytes_("tpa", 4),
    )


def eth(dst: bytes | str, src: bytes | str, typ: int, payload: bytes) -> bytes:
    """Ethernet header plus payload, no preamble, SFD or FCS."""
    return as_mac(dst) + as_mac(src) + int(typ).to_bytes(2, "big") + bytes(payload)


def arp_request(
    *,
    sha: bytes | str = HOST_MAC,
    spa: bytes | str = HOST_IP,
    tpa: bytes | str = DUT_IP,
    dst: bytes | str | None = None,
    pad: bool = True,
) -> bytes:
    """Who-has ``tpa``. Broadcast destination unless ``dst`` is set."""
    sha_b, spa_b, tpa_b = as_mac(sha), as_ip(spa), as_ip(tpa)
    body = Arp(oper=1, sha=sha_b, spa=spa_b, tha=bytes(6), tpa=tpa_b).pack()
    frame = eth(dst if dst is not None else b"\xff" * 6, sha_b, ETH_TYPE_ARP, body)
    return pad60(frame) if pad else frame


def arp_reply(
    *,
    sha: bytes | str = DUT_MAC,
    spa: bytes | str = DUT_IP,
    tha: bytes | str = HOST_MAC,
    tpa: bytes | str = HOST_IP,
    pad: bool = True,
) -> bytes:
    """``sha`` is ``spa``. Destination MAC is ``tha``."""
    sha_b, spa_b, tha_b, tpa_b = as_mac(sha), as_ip(spa), as_mac(tha), as_ip(tpa)
    body = Arp(oper=2, sha=sha_b, spa=spa_b, tha=tha_b, tpa=tpa_b).pack()
    frame = eth(tha_b, sha_b, ETH_TYPE_ARP, body)
    return pad60(frame) if pad else frame


def ipv4(
    src: bytes | str,
    dst: bytes | str,
    proto: int,
    payload: bytes,
    *,
    ident: int = 0,
    ttl: int = 0x40,
    flags: int = 0x4000,
) -> bytes:
    """IPv4 header (no options) plus payload, checksum filled."""
    payload = bytes(payload)
    total = 20 + len(payload)
    header = bytearray(20)
    header[0] = 0x45
    header[2:4] = total.to_bytes(2, "big")
    header[4:6] = ident.to_bytes(2, "big")
    header[6:8] = flags.to_bytes(2, "big")
    header[8] = ttl
    header[9] = proto
    header[12:16] = as_ip(src)
    header[16:20] = as_ip(dst)
    header[10:12] = ip_checksum(header).to_bytes(2, "big")
    return bytes(header) + payload


def udp_dgram(src_port: int, dst_port: int, payload: bytes) -> bytes:
    """UDP header plus payload. Checksum is 0 (as the DUT echoes)."""
    payload = bytes(payload)
    ulen = 8 + len(payload)
    return (
        src_port.to_bytes(2, "big")
        + dst_port.to_bytes(2, "big")
        + ulen.to_bytes(2, "big")
        + b"\x00\x00"
        + payload
    )


def udp_frame(
    payload: bytes,
    *,
    src_mac: bytes | str = HOST_MAC,
    dst_mac: bytes | str = DUT_MAC,
    src_ip: bytes | str = HOST_IP,
    dst_ip: bytes | str = DUT_IP,
    src_port: int = 0x9C40,
    dst_port: int = UDP_ECHO_PORT,
    pad: bool = True,
) -> bytes:
    """Ethernet / IPv4 / UDP frame, no FCS. Default host ports match tb_de10_eth_top."""
    packet = ipv4(src_ip, dst_ip, IP_PROTO_UDP, udp_dgram(src_port, dst_port, payload))
    frame = eth(dst_mac, src_mac, ETH_TYPE_IPV4, packet)
    return pad60(frame) if pad else frame


def udp_echo_reply(
    payload: bytes,
    *,
    src_mac: bytes | str = DUT_MAC,
    dst_mac: bytes | str = HOST_MAC,
    src_ip: bytes | str = DUT_IP,
    dst_ip: bytes | str = HOST_IP,
    src_port: int = UDP_ECHO_PORT,
    dst_port: int = 0x9C40,
    pad: bool = True,
) -> bytes:
    """Expected echo from de10_eth: ident 0, TTL 0x40, UDP checksum 0."""
    return udp_frame(
        payload,
        src_mac=src_mac,
        dst_mac=dst_mac,
        src_ip=src_ip,
        dst_ip=dst_ip,
        src_port=src_port,
        dst_port=dst_port,
        pad=pad,
    )


def icmp_echo(
    payload: bytes = b"ping",
    *,
    src_mac: bytes | str = HOST_MAC,
    dst_mac: bytes | str = DUT_MAC,
    src_ip: bytes | str = HOST_IP,
    dst_ip: bytes | str = DUT_IP,
    ident: int = 1,
    seq: int = 1,
    pad: bool = True,
) -> bytes:
    """ICMP echo request (type 8). The DUT does not answer these."""
    payload = bytes(payload)
    body = bytearray(8 + len(payload))
    body[0] = ICMP_ECHO
    body[4:6] = ident.to_bytes(2, "big")
    body[6:8] = seq.to_bytes(2, "big")
    body[8:] = payload
    body[2:4] = ip_checksum(body).to_bytes(2, "big")
    frame = eth(dst_mac, src_mac, ETH_TYPE_IPV4, ipv4(src_ip, dst_ip, IP_PROTO_ICMP, body))
    return pad60(frame) if pad else frame
