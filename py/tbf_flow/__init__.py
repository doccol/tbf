"""tbf-flow: Python flow DSL, codecs, runner and reports for the native VHDL rig."""

from __future__ import annotations

from tbf_flow.board import FakePeer, UdpPeer, run_board_flows
from tbf_flow.flow import flow
from tbf_flow.report import to_card, to_html, to_llm
from tbf_flow.runner import FlowResult, MeasureRec, run_flows
from tbf_flow.signals import (
    CustomTransport,
    PacketTransport,
    PinTransport,
    RegBusTransport,
    SignalCatalog,
    SignalHandle,
    SignalNamespace,
    SignalSpec,
    Transport,
    generate_python_stub,
    generate_vhdl_helpers,
    get_transport,
    parse_time_ns,
    register_transport,
    to_vhdl_time_token,
)
from tbf_flow.vhdl_parser import (
    VhdlPackageInfo,
    parse_loc,
    parse_signal_list,
    parse_vhdl_package,
)

__all__ = [
    "flow",
    "run_flows",
    "run_board_flows",
    "UdpPeer",
    "FakePeer",
    "FlowResult",
    "MeasureRec",
    "to_card",
    "to_llm",
    "to_html",
    "SignalCatalog",
    "SignalHandle",
    "SignalNamespace",
    "SignalSpec",
    "Transport",
    "PinTransport",
    "RegBusTransport",
    "PacketTransport",
    "CustomTransport",
    "register_transport",
    "get_transport",
    "parse_time_ns",
    "to_vhdl_time_token",
    "generate_python_stub",
    "generate_vhdl_helpers",
    "VhdlPackageInfo",
    "parse_loc",
    "parse_signal_list",
    "parse_vhdl_package",
]
