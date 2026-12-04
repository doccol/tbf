"""Scaffold a VHDL-2008 testbench, and a shadow harness for a legacy bench."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "AxisGroup",
    "Entity",
    "Generic",
    "Port",
    "ShadowMon",
    "cmd_new",
    "cmd_shadow",
    "parse_entity",
    "parse_mon_spec",
    "render_shadow",
    "render_tb",
    "run_command",
]

_MODES = ("in", "out", "inout", "buffer", "linkage")
_WB = {
    "cyc": "cyc",
    "stb": "stb",
    "we": "we",
    "addr": "addr",
    "adr": "addr",
    "wdata": "wdata",
    "wdat": "wdata",
    "rdata": "rdata",
    "rdat": "rdata",
    "ack": "ack",
    "sel": "sel",
    "err": "err",
    "stall": "stall",
    "dat_i": "wdata",
    "data_i": "wdata",
    "dat_o": "rdata",
    "data_o": "rdata",
}
_AXIS_ROLES = ("tvalid", "tready", "tdata", "tlast", "tkeep")
_AXIL_ROLES = (
    "awaddr", "awprot", "awvalid", "awready",
    "wdata", "wstrb", "wvalid", "wready",
    "bresp", "bvalid", "bready",
    "araddr", "arprot", "arvalid", "arready",
    "rdata", "rresp", "rvalid", "rready",
)
_USE_WORK = re.compile(r"(?i)\buse\s+work\.([A-Za-z_]\w*)\s*\.")
_REQ_WB = ("cyc", "stb", "we", "addr", "wdata", "rdata", "ack")
_REQ_AXIL = (
    "awaddr", "awvalid", "awready",
    "wdata", "wvalid", "wready",
    "bvalid", "bready",
    "araddr", "arvalid", "arready",
    "rdata", "rvalid", "rready",
)
_APB = {
    "paddr": "paddr",
    "pprot": "pprot",
    "psel": "psel",
    "pselx": "psel",
    "penable": "penable",
    "pwrite": "pwrite",
    "pwdata": "pwdata",
    "pstrb": "pstrb",
    "pready": "pready",
    "prdata": "prdata",
    "pslverr": "pslverr",
}
_REQ_APB = ("paddr", "psel", "penable", "pwrite", "pwdata", "pready", "prdata")
_SPI_ROLE = {
    **{n: "sclk" for n in ("sclk", "sck", "spi_sclk", "spi_clk", "spiclk")},
    **{n: "mosi" for n in ("mosi", "spi_mosi", "copi")},
    **{n: "miso" for n in ("miso", "spi_miso", "cipo")},
    **{n: "cs" for n in (
        "cs_n", "csn", "ss_n", "nss", "ncs", "spi_cs_n", "spi_csn", "spi_cs", "cs", "ss",
    )},
}
_REQ_SPI = ("sclk", "mosi", "miso", "cs")
_UART_TX = {"tx", "txd", "uart_tx", "tx_serial", "serial_tx", "uart_txd", "sout"}
_UART_RX = {"rx", "rxd", "uart_rx", "rx_serial", "serial_rx", "uart_rxd", "sin"}
_FIFO = {
    "wr_clk": "wr_clk",
    "wclk": "wr_clk",
    "wrclk": "wr_clk",
    "write_clk": "wr_clk",
    "clk_wr": "wr_clk",
    "rd_clk": "rd_clk",
    "rclk": "rd_clk",
    "rdclk": "rd_clk",
    "read_clk": "rd_clk",
    "clk_rd": "rd_clk",
    "wr_en": "wr_en",
    "wren": "wr_en",
    "write_en": "wr_en",
    "write_enable": "wr_en",
    "wen": "wr_en",
    "rd_en": "rd_en",
    "rden": "rd_en",
    "read_en": "rd_en",
    "read_enable": "rd_en",
    "ren": "rd_en",
    "wr_data": "wr_data",
    "write_data": "wr_data",
    "din": "wr_data",
    "rd_data": "rd_data",
    "read_data": "rd_data",
    "dout": "rd_data",
    "wr_full": "wr_full",
    "full": "full",
    "rd_empty": "rd_empty",
    "empty": "empty",
    "wr_rst": "wr_rst",
    "rd_rst": "rd_rst",
}
_REQ_FIFO = ("wr_clk", "rd_clk", "wr_en", "wr_data", "rd_en", "rd_data")
_PKG_UNITS = {
    "apb": "tbf_apb_pkg",
    "spi": "tbf_spi_pkg",
    "uart": "tbf_uart_pkg",
    "i2c": "tbf_i2c_pkg",
}


@dataclass
class Generic:
    name: str
    type: str
    default: str | None


@dataclass
class Port:
    name: str
    mode: str
    type: str


@dataclass
class AxisGroup:
    prefix: str
    roles: dict[str, str] = field(default_factory=dict)

    @property
    def source(self) -> bool:
        """True when the DUT receives ``tvalid`` (the bench is the source)."""
        return self.roles.get("tvalid", "").startswith("in:")


@dataclass
class Entity:
    name: str
    generics: list[Generic]
    ports: list[Port]
    clocks: list[str]
    resets: list[tuple[str, bool]]
    wishbone: dict[str, str]
    axis: list[AxisGroup]
    axil: dict[str, str] = field(default_factory=dict)
    apb: dict[str, str] = field(default_factory=dict)
    spi: dict[str, str] = field(default_factory=dict)
    uart: dict[str, str] = field(default_factory=dict)
    i2c: dict[str, str] = field(default_factory=dict)
    fifo: dict[str, str] = field(default_factory=dict)


def _strip_comments(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == '"':
            out.append('"')
            i += 1
            while i < n:
                out.append(text[i])
                if text[i] == '"':
                    if i + 1 < n and text[i + 1] == '"':
                        out.append('"')
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if text.startswith("--", i):
            i += 2
            while i < n and text[i] not in "\n\r":
                i += 1
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _scan_end(text: str, start: int) -> int:
    depth = 0
    i = start
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n:
                if text[i] == '"':
                    if i + 1 < n and text[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif depth == 0 and re.match(r"(?i)end\b", text[i:]):
            return i
        i += 1
    return n


def _matching_paren(text: str, open_at: int) -> int:
    depth = 0
    i = open_at
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n:
                if text[i] == '"':
                    if i + 1 < n and text[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("unbalanced '(' in entity declaration")


def _split_depth(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            buf.append(c)
            i += 1
            while i < n:
                buf.append(text[i])
                if text[i] == '"':
                    if i + 1 < n and text[i + 1] == '"':
                        buf.append('"')
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if c == "(":
            depth += 1
            buf.append(c)
        elif c == ")":
            depth -= 1
            buf.append(c)
        elif c == sep and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(c)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return [p for p in parts if p]


def _paren_block(body: str, keyword: str) -> str | None:
    match = re.search(rf"(?i)\b{keyword}\b", body)
    if not match:
        return None
    rest = body[match.end():]
    paren = rest.find("(")
    if paren < 0:
        return None
    # Only treat the keyword as a section when '(' is the next token.
    between = rest[:paren].strip()
    if between:
        return None
    open_at = match.end() + paren
    close = _matching_paren(body, open_at)
    return body[open_at + 1:close]


def _split_names(text: str) -> tuple[str, str] | None:
    """Split ``names : subtype`` on the first depth-0 ':' that is not ':='."""
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n:
                if text[i] == '"':
                    if i + 1 < n and text[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == ":" and depth == 0:
            if i + 1 < n and text[i + 1] == "=":
                i += 2
                continue
            return text[:i].strip(), text[i + 1 :].strip()
        i += 1
    return None


def _parse_decls(block: str, *, is_port: bool) -> list[Generic] | list[Port]:
    found: list[Generic] | list[Port] = []
    for raw in _split_depth(block, ";"):
        split = _split_names(raw)
        if split is None:
            continue
        names = [n.strip() for n in _split_depth(split[0], ",") if n.strip()]
        right = split[1]
        default: str | None = None
        typ_and_mode = right
        eq_at = _find_assign(right)
        if eq_at is not None:
            typ_and_mode = right[:eq_at].strip()
            default = right[eq_at + 2 :].strip()
        mode = "in"
        if is_port:
            tokens = typ_and_mode.split(None, 1)
            if tokens and tokens[0].lower() in _MODES:
                mode = tokens[0].lower()
                typ_and_mode = tokens[1].strip() if len(tokens) > 1 else ""
        typ = re.sub(r"\s+", " ", typ_and_mode).strip()
        for name in names:
            if is_port:
                found.append(Port(name, mode, typ))  # type: ignore[arg-type]
            else:
                found.append(Generic(name, typ, default))  # type: ignore[arg-type]
    return found


def _find_assign(text: str) -> int | None:
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n:
                if text[i] == '"':
                    if i + 1 < n and text[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == ":" and depth == 0 and i + 1 < n and text[i + 1] == "=":
            return i
        i += 1
    return None


def _pin_stem(name: str) -> str:
    """Drop ``i_`` / ``o_`` / ``s_`` prefixes and ``_i`` / ``_o`` suffixes."""
    n = name.lower()
    changed = True
    while changed and n:
        changed = False
        for pre in ("i_", "o_", "io_", "s_", "m_"):
            if n.startswith(pre) and len(n) > len(pre):
                n = n[len(pre):]
                changed = True
                break
        if n.endswith("_i") or n.endswith("_o"):
            n = n[:-2]
            changed = True
    return n


def _is_clock(name: str) -> bool:
    n = name.lower()
    if n in ("clk", "i_clk", "aclk", "i_aclk", "pclk", "i_pclk"):
        return True
    return n.endswith("_clk") or n.endswith("_aclk") or n.endswith("_pclk")


def _reset_active_low(name: str) -> bool | None:
    n = name.lower()
    if n.endswith("presetn") or n.endswith("preset_n"):
        return True
    if n.endswith("rstn") or n.endswith("resetn") or n.endswith("_rst_n") or n.endswith("_reset_n"):
        return True
    if n in ("rst_n", "i_rst_n", "reset_n", "i_reset_n"):
        return True
    if n in ("rst", "i_rst", "reset", "i_reset") or n.endswith("_rst") or n.endswith("_reset"):
        return False
    return None


def wb_role(name: str) -> str | None:
    n = name.lower()
    for pre in ("i_", "o_"):
        if n.startswith(pre) and len(n) > len(pre):
            n = n[len(pre):]
            break
    if n.startswith("wb_") and len(n) > 3:
        n = n[3:]
    if n in _WB:
        return _WB[n]
    if n.endswith("_i") or n.endswith("_o"):
        n = n[:-2]
    return _WB.get(n)


def axil_role(name: str) -> str | None:
    n = name.lower()
    for pre in ("s_axil_", "s_axi_lite_", "s_axi_", "axil_", "axi_", "i_", "o_", "s_"):
        if n.startswith(pre) and len(n) > len(pre):
            n = n[len(pre):]
            break
    if n in _AXIL_ROLES:
        return n
    if (n.endswith("_i") or n.endswith("_o")) and n[:-2] in _AXIL_ROLES:
        return n[:-2]
    return None


def axis_prefix_role(name: str) -> tuple[str, str] | None:
    n = name.lower()
    for pre in ("s_axis_", "m_axis_", "axis_", "s_", "m_"):
        if n.startswith(pre):
            role = n[len(pre):]
            if role in _AXIS_ROLES:
                return pre, role
    if n in _AXIS_ROLES:
        return "", n
    return None


def apb_role(name: str) -> str | None:
    n = _pin_stem(name)
    if n.startswith("apb_") and len(n) > 4:
        n = n[4:]
    if n in _APB:
        return _APB[n]
    if n.startswith("psel") and n[4:].isdigit():
        return "psel"
    return None


def spi_role(name: str) -> str | None:
    return _SPI_ROLE.get(_pin_stem(name))


def uart_role(name: str) -> str | None:
    n = _pin_stem(name)
    if n.startswith("uart_") and len(n) > 5:
        n = n[5:]
    if n in _UART_TX:
        return "tx"
    if n in _UART_RX:
        return "rx"
    return None


def i2c_kind(name: str) -> str | None:
    n = _pin_stem(name)
    if n.startswith("i2c_") and len(n) > 4:
        n = n[4:]
    if n in ("scl", "i2c_scl"):
        return "scl"
    if n in ("sda", "i2c_sda"):
        return "sda"
    return None


def fifo_role(name: str) -> str | None:
    return _FIFO.get(_pin_stem(name))


def _first_roles(ports: list[Port], role_of) -> dict[str, str]:
    found: dict[str, str] = {}
    for port in ports:
        role = role_of(port.name)
        if role and role not in found:
            found[role] = port.name
    return found


def _cs_rank(name: str) -> int:
    n = name.lower()
    if "cs_n" in n or n.endswith("csn") or "ss_n" in n or n.endswith("nss"):
        return 2
    return 1


def _match_apb(ports: list[Port]) -> dict[str, str]:
    found = _first_roles(ports, apb_role)
    if any(role not in found for role in _REQ_APB):
        return {}
    return found


def _match_spi(ports: list[Port]) -> dict[str, str]:
    found: dict[str, str] = {}
    for port in ports:
        role = spi_role(port.name)
        if role is None:
            continue
        if role not in found or (role == "cs" and _cs_rank(port.name) > _cs_rank(found[role])):
            found[role] = port.name
    if any(role not in found for role in _REQ_SPI):
        return {}
    return found


def _match_uart(ports: list[Port]) -> dict[str, str]:
    return _first_roles(ports, uart_role)


def _match_i2c(ports: list[Port]) -> dict[str, str]:
    found: dict[str, str] = {}
    for port in ports:
        kind = i2c_kind(port.name)
        if kind is None:
            continue
        if port.mode in ("out", "buffer"):
            key = f"{kind}_o"
        elif port.mode == "in":
            key = f"{kind}_i"
        else:
            key = kind
        if key not in found:
            found[key] = port.name
    for kind in ("scl", "sda"):
        single, inn, outp = kind, f"{kind}_i", f"{kind}_o"
        if single in found:
            continue
        if inn in found and outp in found:
            continue
        if inn in found:
            found[single] = found.pop(inn)
        elif outp in found:
            found[single] = found.pop(outp)
    has_scl = "scl" in found or ("scl_i" in found and "scl_o" in found)
    has_sda = "sda" in found or ("sda_i" in found and "sda_o" in found)
    if not (has_scl and has_sda):
        return {}
    return found


def _match_fifo(ports: list[Port]) -> dict[str, str]:
    found = _first_roles(ports, fifo_role)
    if any(role not in found for role in _REQ_FIFO):
        return {}
    if found["wr_clk"].lower() == found["rd_clk"].lower():
        return {}
    return found


def parse_entity(text: str, name: str | None = None) -> Entity:
    """Parse one entity from ``text`` (comments and multi-name ports tolerated)."""
    cleaned = _strip_comments(text)
    matches = list(re.finditer(r"(?i)\bentity\s+([A-Za-z_]\w*)\s+is\b", cleaned))
    if not matches:
        raise ValueError("no entity declaration found")
    chosen = None
    if name is not None:
        for match in matches:
            if match.group(1).lower() == name.lower():
                chosen = match
                break
        if chosen is None:
            raise ValueError(f"entity {name!r} not found")
    else:
        chosen = matches[0]
    body = cleaned[chosen.end():_scan_end(cleaned, chosen.end())]
    generic_block = _paren_block(body, "generic")
    port_block = _paren_block(body, "port")
    generics = _parse_decls(generic_block, is_port=False) if generic_block is not None else []
    ports = _parse_decls(port_block, is_port=True) if port_block is not None else []
    clocks = [p.name for p in ports if _is_clock(p.name)]
    resets: list[tuple[str, bool]] = []
    for port in ports:
        low = _reset_active_low(port.name)
        if low is not None:
            resets.append((port.name, low))
    wishbone: dict[str, str] = {}
    for port in ports:
        role = wb_role(port.name)
        if role and role not in wishbone:
            wishbone[role] = port.name
    if any(role not in wishbone for role in _REQ_WB):
        wishbone = {}
    axil: dict[str, str] = {}
    if not wishbone:
        for port in ports:
            role = axil_role(port.name)
            if role and role not in axil:
                axil[role] = port.name
        if any(role not in axil for role in _REQ_AXIL):
            axil = {}
    groups: dict[str, AxisGroup] = {}
    for port in ports:
        hit = axis_prefix_role(port.name)
        if hit is None:
            continue
        prefix, role = hit
        group = groups.get(prefix)
        if group is None:
            group = AxisGroup(prefix)
            groups[prefix] = group
        group.roles[role] = f"{port.mode}:{port.name}"
    axis = [g for g in groups.values() if "tvalid" in g.roles and "tdata" in g.roles and "tlast" in g.roles]
    apb = {} if wishbone or axil else _match_apb(ports)
    return Entity(
        chosen.group(1), generics, ports, clocks, resets, wishbone, axis, axil,
        apb, _match_spi(ports), _match_uart(ports), _match_i2c(ports), _match_fifo(ports),
    )


def _sig(name: str) -> str:
    return "w_" + name


def _port(entity: Entity, name: str) -> Port:
    for port in entity.ports:
        if port.name.lower() == name.lower():
            return port
    raise KeyError(name)


def _literal_span(typ: str) -> tuple[str, int, int] | None:
    match = re.search(
        r"(?i)(std_logic_vector|std_ulogic_vector|unsigned|signed)\s*\(\s*(-?\d+)\s+(downto|to)\s+(-?\d+)\s*\)",
        typ,
    )
    if not match:
        return None
    return match.group(3).lower(), int(match.group(2)), int(match.group(4))


def _init_for(port: Port, active_low: bool) -> str | None:
    if port.mode not in ("in", "inout"):
        return None
    if active_low:
        return "'1'"
    low = re.sub(r"\s+", "", port.type.lower())
    if low.startswith(("integer", "natural", "positive")):
        return "0"
    if low.startswith("boolean"):
        return "false"
    if low.startswith(("unsigned", "signed")):
        return "(others => '0')"
    if "vector" in low or low.startswith("std_logic") or low.startswith("std_ulogic"):
        if "(" in port.type or "vector" in low:
            if "vector" in low or "(" in port.type and not low.startswith("std_logic("):
                if "vector" in low or re.search(r"\(", port.type):
                    if "vector" in low:
                        return "(others => '0')"
                    if "(" in port.type:
                        return "(others => '0')"
        return "'0'"
    return None


def _vhdl_string(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


# VHDL ``natural`` stops at 2**31-1. Wider power-on values use a hex vector.
_VHDL_NATURAL_MAX = 2147483647


def _reset_pulse(entity: Entity, clk: str) -> str | None:
    """``tbf_reset`` call for the first reset port, or None when the DUT has none."""
    if not entity.resets:
        return None
    rst_name, active_low = entity.resets[0]
    active = "'0'" if active_low else "'1'"
    return f"tbf_reset({_sig(rst_name)}, {_sig(clk)}, 4, {active});"


def _vhdl_expect(value: int) -> str:
    """Literal for ``tbf_wb_expect`` / ``tbf_axil_expect`` (natural, else 32-bit hex)."""
    if 0 <= value <= _VHDL_NATURAL_MAX:
        return str(value)
    return f'x"{value:08X}"'


def _reset_defaults_lines(entity: Entity, rmap) -> list[str]:
    """``tbf_run("reset_defaults")`` expects for readable registers in ``rmap``."""
    if not entity.clocks:
        raise ValueError("--regs needs a clock port")
    if not entity.wishbone and not entity.axil:
        raise ValueError("--regs needs a Wishbone or AXI4-Lite slave")
    clk = entity.clocks[0]
    if entity.wishbone:
        call, m2s, s2m = "tbf_wb_expect", "w_M2s", "w_S2m"
    else:
        call, m2s, s2m = "tbf_axil_expect", "w_AxilM2s", "w_AxilS2m"
    lines = [
        f"    -- reset_defaults: power-on values from {rmap.source}",
        '    if tbf_run("reset_defaults") then',
    ]
    pulse = _reset_pulse(entity, clk)
    if pulse is not None:
        lines.append(f"      {pulse}")
    readable = False
    for reg in rmap.registers:
        if reg.access == "wo":
            lines.append(
                f"      -- {reg.name} is write-only; power-on value is not read back"
            )
            continue
        readable = True
        addr = f"16#{reg.addr:02X}#"
        value = _vhdl_expect(reg.reset)
        lines.append(
            f'      {call}({_sig(clk)}, {m2s}, {s2m}, {addr}, {value}, what => "{reg.name}");'
        )
    if not readable:
        lines.append("      -- no readable registers in the map")
    lines.append("    end if;")
    return lines


def render_tb(entity: Entity, rmap=None) -> str:
    """Render ``tb_<entity>.vhd`` source for ``entity``.

    ``rmap`` is a ``tbf.meta.RegMap``. When it is set, the bench gains a
    ``reset_defaults`` block that expects each readable register's power-on value.
    """
    sample = _sample_kind(entity)
    clk = entity.clocks[0] if entity.clocks else None
    timing = _spi_timing_clock(entity) if sample == "spi" else clk
    lines: list[str] = [
        "-- Generated by tbf new. Sample stimulus is marked below.",
        "library ieee;",
        "use ieee.std_logic_1164.all;",
        "use ieee.numeric_std.all;",
        "library tbf;",
        "use tbf.tbf_pkg.all;",
    ]
    if entity.wishbone:
        lines.append("use tbf.tbf_wb_pkg.all;")
    if entity.axil:
        lines.append("use tbf.tbf_axil_pkg.all;")
    if sample == "apb":
        lines.append("use tbf.tbf_apb_pkg.all;")
    if sample == "spi":
        lines.append("use tbf.tbf_spi_pkg.all;")
    if sample == "uart":
        lines.append("use tbf.tbf_uart_pkg.all;")
    if sample == "i2c":
        lines.append("use tbf.tbf_i2c_pkg.all;")
    if entity.axis:
        lines.append("use tbf.tbf_rand_pkg.all;")
        lines.append("use tbf.tbf_axis_pkg.all;")
    lines.append(f"entity tb_{entity.name} is")
    generic_lines: list[str] = []
    for gen in entity.generics:
        if gen.name.lower() == "g_fail":
            continue
        decl = f"    {gen.name} : {gen.type}"
        if gen.default is not None:
            decl += f" := {gen.default}"
        generic_lines.append(decl)
    generic_lines.append("    g_FAIL : integer := 0")
    lines.append("  generic (")
    lines.append(";\n".join(generic_lines))
    lines.append("  );")
    lines.append(f"end entity tb_{entity.name};")
    lines.append(f"architecture RTL of tb_{entity.name} is")
    reset_low = {name.lower(): low for name, low in entity.resets}
    od_pins = _i2c_open_drain_pins(entity) if sample == "i2c" else set()
    for port in entity.ports:
        if port.name.lower() in od_pins and port.mode in ("in", "inout"):
            init = "'H'"
        else:
            init = _init_for(port, reset_low.get(port.name.lower(), False))
        decl = f"  signal {_sig(port.name)} : {port.type}"
        if init is not None:
            decl += f" := {init}"
        lines.append(decl + ";")
    if entity.wishbone:
        lines.append("  signal w_M2s : t_tbf_wb_m2s := c_tbf_wb_idle;")
        lines.append("  signal w_S2m : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;")
    if entity.axil:
        lines.append("  signal w_AxilM2s : t_tbf_axil_m2s := c_tbf_axil_idle;")
        lines.append("  signal w_AxilS2m : t_tbf_axil_s2m := c_tbf_axil_s2m_idle;")
    if sample == "apb":
        lines.append("  signal w_ApbM2s : t_tbf_apb_m2s := c_tbf_apb_idle;")
        lines.append("  signal w_ApbS2m : t_tbf_apb_s2m := c_tbf_apb_s2m_idle;")
    if sample == "spi" and timing is None:
        lines.append("  signal w_SpiBeat : std_logic := '0';")
    if sample == "i2c":
        if _i2c_style(entity) == "split":
            lines.append("  signal w_I2cScl : std_logic := 'H';")
            lines.append("  signal w_I2cSda : std_logic := 'H';")
        lines.append("  signal w_I2cDone : std_logic := '0';")
        lines.append("  shared variable sv_I2c : t_tbf_i2c_dev;")
    lines.append("begin")
    lines.append("  tbf_watchdog(1 ms);")
    if sample == "spi" and timing is None:
        lines.append("  tbf_clk_gen(w_SpiBeat, 10 ns);")
    skip_clk = set()
    if sample == "spi":
        skip_clk.add(entity.spi["sclk"].lower())
    for clock in entity.clocks:
        if clock.lower() in skip_clk:
            continue
        period = "14 ns" if sample == "fifo" and clock.lower() == entity.fifo["rd_clk"].lower() else "10 ns"
        lines.append(f"  tbf_clk_gen({_sig(clock)}, {period});")
    if entity.wishbone:
        lines.extend(_wb_wires(entity))
    if entity.axil:
        lines.extend(_axil_wires(entity))
    if sample == "apb":
        lines.extend(_apb_wires(entity))
    if sample == "i2c":
        lines.extend(_i2c_wires(entity))
    lines.extend(_instance(entity))
    lines.append("  p_Main : process")
    if entity.axis and clk is not None:
        lines.append("    variable v_Rng : t_tbf_rand;")
        if any(not group.source for group in entity.axis):
            lines.append("    variable v_Beats : integer_vector(0 to 7);")
            lines.append("    variable v_N : natural;")
    if sample == "spi" and _spi_side(entity) == "master":
        lines.append("    variable v_SpiRx : std_logic_vector(7 downto 0);")
    lines.append("  begin")
    lines.append(f"    tbf_init({_vhdl_string('tb_' + entity.name)});")
    if clk is not None and sample != "spi":
        pulse = _reset_pulse(entity, clk)
        if pulse is not None:
            lines.append(f"    {pulse}")
    elif sample == "spi" and timing is not None:
        pulse = _reset_pulse(entity, timing)
        if pulse is not None:
            lines.append(f"    {pulse}")
    if rmap is not None:
        lines.extend(_reset_defaults_lines(entity, rmap))
    lines.append('    if tbf_run("sample") then')
    lines.extend(_sample_lines(entity, sample, clk, timing))
    if entity.axis and clk is not None:
        lines.append("      -- sample AXIS source/sink calls")
        lines.append("      v_Rng.seed_from_test;")
        for group in entity.axis:
            lines.extend("  " + ln for ln in _axis_call(entity, group, clk))
    lines.append("      if g_FAIL /= 0 then")
    lines.append('        check_eq(0, 1, "g_FAIL");')
    lines.append("      end if;")
    lines.append("    end if;")
    lines.append("    tbf_finish;")
    lines.append("    wait;")
    lines.append("  end process p_Main;")
    lines.append("end architecture RTL;")
    lines.append("")
    return "\n".join(lines)


def _wb_wires(entity: Entity) -> list[str]:
    wb = entity.wishbone
    lines = ["  -- Wishbone master (tbf_wb_pkg) wired to the slave port group"]
    direct = {"cyc": "cyc", "stb": "stb", "we": "we"}
    for role, field in direct.items():
        if role in wb:
            lines.append(f"  {_sig(wb[role])} <= w_M2s.{field};")
    if "addr" in wb:
        lines.append(_slice_from_bfm(entity, wb["addr"], "w_M2s.addr"))
    if "wdata" in wb:
        lines.append(_slice_from_bfm(entity, wb["wdata"], "w_M2s.wdata"))
    if "sel" in wb:
        lines.append(_slice_from_bfm(entity, wb["sel"], "w_M2s.sel"))
    if "ack" in wb:
        lines.append(f"  w_S2m.ack <= {_sig(wb['ack'])};")
    if "rdata" in wb:
        lines.append(_rdata_wire(entity, wb["rdata"], "w_S2m.rdata"))
    return lines


def _axil_wires(entity: Entity) -> list[str]:
    axil = entity.axil
    lines = ["  -- AXI4-Lite master (tbf_axil_pkg) wired to the slave port group"]
    for role in ("awvalid", "wvalid", "bready", "arvalid", "rready"):
        if role in axil:
            lines.append(f"  {_sig(axil[role])} <= w_AxilM2s.{role};")
    for role in ("awaddr", "awprot", "wdata", "wstrb", "araddr", "arprot"):
        if role in axil:
            lines.append(_slice_from_bfm(entity, axil[role], f"w_AxilM2s.{role}"))
    for role in ("awready", "wready", "bvalid", "arready", "rvalid"):
        if role in axil:
            lines.append(f"  w_AxilS2m.{role} <= {_sig(axil[role])};")
    for role in ("bresp", "rresp"):
        if role in axil:
            lines.append(f"  w_AxilS2m.{role} <= {_sig(axil[role])};")
    if "rdata" in axil:
        lines.append(_rdata_wire(entity, axil["rdata"], "w_AxilS2m.rdata"))
    return lines


def _package_present(kind: str) -> bool:
    """False when ``src/<unit>.vhd`` is not in the tbf tree. FIFO has no package.

    Protocol units sit with the other tbf sources. That directory is
    ``<tbf>/src`` standalone and ``<host>/lib/tbf/src`` when this repo is
    checked out at ``lib/tbf``. ``repo_root()/src`` is the host project and
    does not contain them.
    """
    unit = _PKG_UNITS.get(kind)
    if unit is None:
        return True
    from tbf_cosim.sims import tbf_lib_dir

    return (tbf_lib_dir() / "src" / f"{unit}.vhd").is_file()


def _mode(entity: Entity, name: str) -> str:
    return _port(entity, name).mode


def _spi_side(entity: Entity) -> str | None:
    """``master`` when the bench drives SCLK, ``slave`` when the DUT does."""
    spi = entity.spi
    if any(role not in spi for role in _REQ_SPI):
        return None
    sclk = _mode(entity, spi["sclk"])
    mosi = _mode(entity, spi["mosi"])
    miso = _mode(entity, spi["miso"])
    cs = _mode(entity, spi["cs"])
    if sclk in ("out", "buffer") and mosi in ("out", "buffer") and miso in ("in", "inout") and cs in ("out", "buffer"):
        return "slave"
    if sclk in ("in", "inout") and mosi in ("in", "inout") and miso in ("out", "buffer", "inout") and cs in ("in", "inout"):
        return "master"
    return None


def _spi_timing_clock(entity: Entity) -> str | None:
    sclk = entity.spi.get("sclk", "").lower()
    for clock in entity.clocks:
        if clock.lower() != sclk:
            return clock
    return None


def _uart_actions(entity: Entity) -> list[tuple[str, str]]:
    actions: list[tuple[str, str]] = []
    if "rx" in entity.uart and _mode(entity, entity.uart["rx"]) in ("in", "inout"):
        actions.append(("send", entity.uart["rx"]))
    if "tx" in entity.uart and _mode(entity, entity.uart["tx"]) in ("out", "buffer", "inout"):
        actions.append(("expect", entity.uart["tx"]))
    return actions


def _i2c_style(entity: Entity) -> str | None:
    i2c = entity.i2c
    if {"scl_i", "scl_o", "sda_i", "sda_o"} <= set(i2c):
        return "split"
    if "scl" not in i2c or "sda" not in i2c:
        return None
    if _mode(entity, i2c["sda"]) == "out":
        return None
    return "single"


def _i2c_open_drain_pins(entity: Entity) -> set[str]:
    if _i2c_style(entity) != "single":
        return set()
    return {entity.i2c["scl"].lower(), entity.i2c["sda"].lower()}


def _fifo_ready(entity: Entity) -> bool:
    fifo = entity.fifo
    if any(role not in fifo for role in _REQ_FIFO):
        return False
    driven = ("wr_clk", "rd_clk", "wr_en", "wr_data", "rd_en")
    if any(_mode(entity, fifo[role]) not in ("in", "inout") for role in driven):
        return False
    return _mode(entity, fifo["rd_data"]) in ("out", "buffer")


def _sample_kind(entity: Entity) -> str:
    """One sample group. Wishbone and AXI-Lite keep their existing priority."""
    if entity.wishbone and entity.clocks:
        return "wb"
    if entity.axil and entity.clocks:
        return "axil"
    if entity.apb and entity.clocks and _package_present("apb"):
        return "apb"
    if entity.spi and _spi_side(entity) and _package_present("spi"):
        return "spi"
    if _uart_actions(entity) and _package_present("uart"):
        return "uart"
    if _i2c_style(entity) and _package_present("i2c"):
        return "i2c"
    if _fifo_ready(entity):
        return "fifo"
    return ""


def _sample_lines(entity: Entity, sample: str, clk: str | None, timing: str | None) -> list[str]:
    if sample == "wb" and clk is not None:
        return [
            "      -- sample register write/read (replace the address with a real register)",
            f"      tbf_wb_write({_sig(clk)}, w_M2s, w_S2m, 16#04#, x\"00000001\");",
            f"      tbf_wb_expect({_sig(clk)}, w_M2s, w_S2m, 16#04#, x\"00000001\", what => \"sample_reg\");",
        ]
    if sample == "axil" and clk is not None:
        return [
            "      -- sample AXI4-Lite register write/read (replace the address with a real register)",
            f"      tbf_axil_write({_sig(clk)}, w_AxilM2s, w_AxilS2m, 16#00#, x\"00000001\");",
            f"      tbf_axil_expect({_sig(clk)}, w_AxilM2s, w_AxilS2m, 16#00#, x\"00000001\", what => \"sample_reg\");",
        ]
    if sample == "apb" and clk is not None:
        return [
            "      -- sample APB register write/read (replace the address with a real register)",
            f"      tbf_apb_write({_sig(clk)}, w_ApbM2s, w_ApbS2m, 16#00#, x\"00000001\");",
            f"      tbf_apb_expect({_sig(clk)}, w_ApbM2s, w_ApbS2m, 16#00#, x\"00000001\", what => \"sample_reg\");",
        ]
    if sample == "spi":
        return _spi_sample(entity, _sig(timing) if timing is not None else "w_SpiBeat")
    if sample == "uart":
        return _uart_sample(entity)
    if sample == "i2c":
        return [
            "      -- sample I2C: the target above ACKs address 16#50#; expect one write",
            '      tbf_i2c_expect_write(w_I2cDone, sv_I2c, 0, x"A5", timeout => 200 us, what => "sample_i2c");',
        ]
    if sample == "fifo":
        return _fifo_sample(entity)
    return ['      check_true(true, "scaffold");']


def _cs_actual(entity: Entity, name: str) -> str:
    port = _port(entity, name)
    sig = _sig(name)
    low = re.sub(r"\s+", "", port.type.lower())
    if low.startswith(("std_logic_vector", "std_ulogic_vector", "unsigned", "signed")):
        return f"{sig}(0)"
    return sig


def _spi_sample(entity: Entity, clk: str) -> list[str]:
    spi = entity.spi
    sclk = _sig(spi["sclk"])
    mosi = _sig(spi["mosi"])
    miso = _sig(spi["miso"])
    cs = _cs_actual(entity, spi["cs"])
    if _spi_side(entity) == "slave":
        return [
            "      -- sample SPI slave answer (mode 0); the DUT master shifts one byte",
            f"      tbf_spi_expect_mosi({clk}, {sclk}, {cs}, {mosi}, {miso}, '0', '0', x\"A5\", x\"A5\", what => \"sample_spi\");",
        ]
    return [
        "      -- sample SPI master shift (mode 0)",
        f"      tbf_spi_master({clk}, {sclk}, {mosi}, {miso}, {cs}, '0', '0', x\"A5\", v_SpiRx, 4);",
        "      -- tbf_spi_master does not record a check; tbf_run rejects an empty block",
        '      check_true(true, "sample_spi");',
    ]


def _uart_sample(entity: Entity) -> list[str]:
    lines = ["      -- sample UART frame (8N1)"]
    saw_expect = False
    for action, name in _uart_actions(entity):
        sig = _sig(name)
        if action == "send":
            lines.append(f'      tbf_uart_send({sig}, x"5A", 100 ns);')
        else:
            saw_expect = True
            lines.append(
                f'      tbf_uart_expect({sig}, x"5A", 100 ns, 500 us, what => "sample_uart");'
            )
    # tbf_uart_send does not record a check. tbf_run fails a block that checked nothing.
    if not saw_expect:
        lines.append("      -- tbf_uart_send does not record a check; tbf_run rejects an empty block")
        lines.append('      check_true(true, "sample_uart");')
    return lines


def _i2c_wires(entity: Entity) -> list[str]:
    i2c = entity.i2c
    if _i2c_style(entity) == "split":
        scl_i, scl_o = _sig(i2c["scl_i"]), _sig(i2c["scl_o"])
        sda_i, sda_o = _sig(i2c["sda_i"]), _sig(i2c["sda_o"])
        return [
            "  -- open-drain join: DUT drives '0' or releases '1'",
            "  w_I2cScl <= 'H';",
            "  w_I2cSda <= 'H';",
            f"  w_I2cScl <= '0' when {scl_o} = '0' else 'Z';",
            f"  w_I2cSda <= '0' when {sda_o} = '0' else 'Z';",
            f"  {scl_i} <= w_I2cScl;",
            f"  {sda_i} <= w_I2cSda;",
            "  tbf_i2c_target(w_I2cScl, w_I2cSda, 16#50#, sv_I2c, w_I2cDone);",
        ]
    scl, sda = _sig(i2c["scl"]), _sig(i2c["sda"])
    return [
        "  -- open-drain pull-ups for the I2C target",
        f"  {scl} <= 'H';",
        f"  {sda} <= 'H';",
        f"  tbf_i2c_target({scl}, {sda}, 16#50#, sv_I2c, w_I2cDone);",
    ]


def _fifo_sample(entity: Entity) -> list[str]:
    fifo = entity.fifo
    wr_clk = _sig(fifo["wr_clk"])
    rd_clk = _sig(fifo["rd_clk"])
    wr_en = _sig(fifo["wr_en"])
    rd_en = _sig(fifo["rd_en"])
    wr_data = _sig(fifo["wr_data"])
    rd_data = _sig(fifo["rd_data"])
    lines = [
        "      -- sample dual-clock FIFO push, then pop once the word has crossed",
        f"      {wr_data} <= (others => '1');",
        f"      {wr_en} <= '1';",
        f"      wait until rising_edge({wr_clk});",
        f"      {wr_en} <= '0';",
    ]
    empty = fifo.get("rd_empty") or fifo.get("empty")
    if empty:
        empty_s = _sig(empty)
        lines.extend([
            "      for i in 1 to 16 loop",
            f"        wait until rising_edge({rd_clk});",
            f"        exit when {empty_s} = '0';",
            "      end loop;",
            f'      check_eq({empty_s}, \'0\', "fifo_not_empty");',
        ])
    else:
        lines.extend([
            "      for i in 1 to 8 loop",
            f"        wait until rising_edge({rd_clk});",
            "      end loop;",
        ])
    lines.extend([
        f"      {rd_en} <= '1';",
        f"      wait until rising_edge({rd_clk});",
        f"      {rd_en} <= '0';",
        f"      wait until rising_edge({rd_clk});",
        f'      check_eq((and {rd_data}), \'1\', "sample_fifo");',
    ])
    return lines


def _apb_wires(entity: Entity) -> list[str]:
    apb = entity.apb
    lines = ["  -- APB master (tbf_apb_pkg) wired to the slave port group"]
    for role in ("psel", "penable", "pwrite"):
        if role in apb:
            lines.append(f"  {_sig(apb[role])} <= w_ApbM2s.{role};")
    for role in ("paddr", "pprot", "pwdata", "pstrb"):
        if role in apb:
            lines.append(_slice_from_bfm(entity, apb[role], f"w_ApbM2s.{role}"))
    if "pready" in apb:
        lines.append(f"  w_ApbS2m.pready <= {_sig(apb['pready'])};")
    if "prdata" in apb:
        lines.append(_rdata_wire(entity, apb["prdata"], "w_ApbS2m.prdata"))
    if "pslverr" in apb:
        lines.append(f"  w_ApbS2m.pslverr <= {_sig(apb['pslverr'])};")
    return lines


def _slice_from_bfm(entity: Entity, port_name: str, expr: str) -> str:
    port = _port(entity, port_name)
    span = _literal_span(port.type)
    dst = _sig(port_name)
    base = port.type.lower().replace(" ", "")
    cast_unsigned = base.startswith("unsigned") or base.startswith("signed")
    if span is None:
        if cast_unsigned:
            return f"  {dst} <= unsigned({expr}({dst}'length - 1 downto 0));"
        return f"  {dst} <= {expr}({dst}'length - 1 downto 0);"
    direction, left, right = span
    hi, lo = max(left, right), min(left, right)
    if hi <= 31:
        rhs = f"{expr}({hi} downto {lo})"
    else:
        rhs = expr
    if cast_unsigned:
        kind = "signed" if base.startswith("signed") else "unsigned"
        return f"  {dst} <= {kind}({rhs});"
    if direction == "to":
        return f"  {dst} <= {rhs};"
    return f"  {dst} <= {rhs};"


def _rdata_wire(entity: Entity, port_name: str, lhs: str = "w_S2m.rdata") -> str:
    port = _port(entity, port_name)
    span = _literal_span(port.type)
    src = _sig(port_name)
    base = port.type.lower().replace(" ", "")
    value = src
    if base.startswith("unsigned") or base.startswith("signed"):
        value = f"std_logic_vector({src})"
    if span is None:
        return f"  {lhs}({src}'length - 1 downto 0) <= {value};"
    direction, left, right = span
    hi, lo = max(left, right), min(left, right)
    width = hi - lo + 1
    if width >= 32 and hi == 31 and direction == "downto":
        return f"  {lhs} <= {value};"
    if width == 32:
        return f"  {lhs} <= {value};"
    return f"  {lhs}({width - 1} downto 0) <= {value};"


def _instance(entity: Entity) -> list[str]:
    lines = [f"  u_dut : entity work.{entity.name}"]
    gens = [g for g in entity.generics if g.name.lower() != "g_fail"]
    if gens:
        lines.append("    generic map (")
        maps = [f"      {g.name} => {g.name}" for g in gens]
        lines.append(",\n".join(maps))
        lines.append("    )")
    lines.append("    port map (")
    maps = [f"      {p.name} => {_sig(p.name)}" for p in entity.ports]
    lines.append(",\n".join(maps))
    lines.append("    );")
    return lines


def _axis_call(entity: Entity, group: AxisGroup, clk: str) -> list[str]:
    def pname(role: str) -> str | None:
        raw = group.roles.get(role)
        if raw is None:
            return None
        return raw.split(":", 1)[1]

    label = group.prefix or "axis"
    tvalid = pname("tvalid")
    tready = pname("tready")
    tdata = pname("tdata")
    tlast = pname("tlast")
    tkeep = pname("tkeep")
    if not all((tvalid, tdata, tlast)):
        return [f"    -- sample AXIS group {label} is missing tvalid/tdata/tlast"]
    if tready is None:
        return [f"    -- sample AXIS group {label} has no tready; source/sink call omitted"]
    clk_s = _sig(clk)
    if group.source:
        args = [
            clk_s,
            _sig(tvalid),
            _sig(tready),
            _sig(tdata),
            _sig(tlast),
        ]
        if tkeep is not None:
            args.append(_sig(tkeep))
        args.append("integer_vector'(1, 2, 3)")
        args.append("v_Rng")
        return [f"    tbf_axis_send({', '.join(args)});"]
    args = [
        clk_s,
        _sig(tvalid),
        _sig(tready),
        _sig(tdata),
        _sig(tlast),
    ]
    if tkeep is not None:
        args.append(_sig(tkeep))
    args.extend(["v_Beats", "v_N", "v_Rng"])
    return [f"    tbf_axis_recv({', '.join(args)});"]


from tbf_cosim.sims import tbf_relpath  # noqa: E402


def _repo_root() -> Path:
    from tbf_cosim.sims import repo_root

    return repo_root()


def work_dependencies(text: str, dut: Path) -> list[Path]:
    """Resolve ``use work.<pkg>`` units next to the DUT and under ``lib/``."""
    root = _repo_root()
    ordered: list[Path] = []
    seen: set[Path] = set()
    pending = list(dict.fromkeys(_USE_WORK.findall(text)))
    lib = root / "lib"
    while pending:
        name = pending.pop(0)
        candidates = [dut.parent / f"{name}.vhd"]
        if lib.is_dir():
            candidates.extend(sorted(lib.glob(f"**/{name}.vhd")))
        found = next((c for c in candidates if c.is_file() and c.resolve() != dut.resolve()), None)
        if found is None:
            continue
        resolved = found.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        body = resolved.read_text(encoding="utf-8", errors="replace")
        for dep in _USE_WORK.findall(body):
            if dep not in pending and dep.lower() != name.lower():
                pending.append(dep)
        ordered.append(resolved)
    return ordered


def run_command(tb: Path, dut: Path, deps: list[Path], sim: str = "nvc") -> str:
    root = _repo_root()

    def show(path: Path) -> str:
        try:
            return path.resolve().relative_to(root).as_posix()
        except ValueError:
            return path.as_posix()

    parts = [
        "PYTHONPATH=" + tbf_relpath("py"),
        "python3",
        "-m",
        "tbf",
        "run",
        f"tb_{_entity_from_tb(tb)}",
        "--sim",
        sim,
    ]
    for src in [*deps, dut, tb]:
        parts.extend(["--src", show(src)])
    return " ".join(parts)


def _entity_from_tb(tb: Path) -> str:
    stem = tb.stem
    if stem.startswith("tb_"):
        return stem[3:]
    return stem


def scaffold_path(dut: Path, entity: str, out_dir: Path | None) -> Path:
    directory = out_dir if out_dir is not None else Path.cwd()
    return directory / f"tb_{entity}.vhd"


def cmd_new(args: argparse.Namespace) -> int:
    dut = Path(args.dut)
    if not dut.is_file():
        print(f"DUT source not found: {dut}", file=sys.stderr)
        return 2
    text = dut.read_text(encoding="utf-8", errors="replace")
    try:
        entity = parse_entity(text, args.entity)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    out_dir = Path(args.out) if args.out else None
    dest = scaffold_path(dut, entity.name, out_dir)
    rmap = None
    regs = getattr(args, "regs", None)
    if regs:
        from tbf.meta import MetaError, load_regs

        try:
            rmap = load_regs(regs)
        except MetaError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if not entity.clocks:
            print(f"{entity.name}: --regs needs a clock port", file=sys.stderr)
            return 2
        if not entity.wishbone and not entity.axil:
            print(
                f"{entity.name}: --regs needs a Wishbone or AXI4-Lite slave",
                file=sys.stderr,
            )
            return 2
    if dest.is_file() and not args.force:
        print(f"refusing to overwrite {dest} (pass --force)", file=sys.stderr)
        return 1
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        bench = render_tb(entity, rmap)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    dest.write_text(bench, encoding="utf-8")
    deps = work_dependencies(text, dut)
    print(f"wrote {dest.as_posix()}")
    print(run_command(dest, dut, deps))
    return 0


_VHDL_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_PATH_ELEM = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\(\d+\))?$")
_TIME = re.compile(r"(?i)^\s*(\d+(?:\.\d+)?)\s*(fs|ps|ns|us|ms|s|sec|min|hr)\s*$")
_MON_TYPES = {"std_logic", "boolean"}


@dataclass(frozen=True)
class ShadowMon:
    """One ``tbf_mon_*`` observer bound to external-name paths."""

    kind: str
    name: str
    clk: str | None = None
    cond: str = ""
    typ: str = "std_logic"
    sig: str | None = None
    aux: str | None = None
    min_val: str | None = None
    max_val: str | None = None
    check_delta: bool = True


def _absolute_path(raw: str, top: str, instance: str) -> str:
    text = raw.strip()
    if not text:
        raise ValueError("empty external path")
    if text.startswith("<<"):
        raise ValueError(f"pass a hierarchical path, not an external name: {raw}")
    body = text[1:] if text.startswith(".") else f"{top}.{instance}.{text}"
    parts = body.split(".")
    if not parts or any(not _PATH_ELEM.match(part) for part in parts):
        raise ValueError(f"not a hierarchical path: {raw}")
    return "." + ".".join(parts)


def _check_mon_name(name: str) -> str:
    if not _VHDL_ID.match(name):
        raise ValueError(f"monitor name must be a VHDL identifier, got {name!r}")
    if len(name) > 24:
        raise ValueError(f"monitor name {name!r} is longer than 24 characters")
    return name


def parse_mon_spec(text: str, top: str, instance: str) -> ShadowMon:
    """Parse ``forbid|glitch|pulse_width|stable|window|window_clk:...`` into ShadowMon."""
    fields = [part.strip() for part in text.split(":")]
    if len(fields) < 2:
        raise ValueError("monitor spec must include KIND:NAME:..., got " + repr(text))
    kind = fields[0].lower()
    name = _check_mon_name(fields[1])

    if kind == "forbid":
        if len(fields) not in (4, 5):
            raise ValueError(
                "monitor spec must be forbid:NAME:CLK:COND[:TYPE], got " + repr(text)
            )
        clk, cond = fields[2], fields[3]
        typ = fields[4] if len(fields) == 5 else "std_logic"
        if typ.lower() not in _MON_TYPES:
            raise ValueError(f"cond type must be std_logic or boolean, got {typ!r}")
        return ShadowMon(
            "forbid",
            name,
            _absolute_path(clk, top, instance),
            _absolute_path(cond, top, instance),
            typ.lower(),
        )

    if kind == "glitch":
        if len(fields) not in (3, 4, 5, 6):
            raise ValueError(
                "monitor spec must be glitch:NAME:SIG[:MIN_WIDTH[:CHECK_DELTA[:WIDTH]]], got " + repr(text)
            )
        sig = _absolute_path(fields[2], top, instance)
        min_w = _normalize_time(fields[3]) if len(fields) >= 4 and fields[3] else "0 ns"
        chk_delta = True
        if len(fields) >= 5 and fields[4]:
            low_d = fields[4].lower()
            if low_d not in ("true", "false", "1", "0", "yes", "no"):
                raise ValueError(f"check_delta must be true/false, got {fields[4]!r}")
            chk_delta = low_d in ("true", "1", "yes")
        typ = "std_logic"
        if len(fields) == 6 and fields[5]:
            w = int(fields[5])
            if w <= 0:
                raise ValueError(f"vector width must be positive, got {w}")
            typ = f"std_logic_vector({w - 1} downto 0)"
        return ShadowMon("glitch", name, sig=sig, typ=typ, min_val=min_w, check_delta=chk_delta)

    if kind == "pulse_width":
        if len(fields) != 5:
            raise ValueError(
                "monitor spec must be pulse_width:NAME:SIG:MIN:MAX, got " + repr(text)
            )
        return ShadowMon(
            "pulse_width",
            name,
            sig=_absolute_path(fields[2], top, instance),
            typ="std_logic",
            min_val=_normalize_time(fields[3]),
            max_val=_normalize_time(fields[4]),
        )

    if kind == "stable":
        if len(fields) not in (4, 5):
            raise ValueError(
                "monitor spec must be stable:NAME:SIG:QUAL[:WIDTH], got " + repr(text)
            )
        typ = "std_logic"
        if len(fields) == 5 and fields[4]:
            w = int(fields[4])
            if w <= 0:
                raise ValueError(f"vector width must be positive, got {w}")
            typ = f"std_logic_vector({w - 1} downto 0)"
        return ShadowMon(
            "stable",
            name,
            sig=_absolute_path(fields[2], top, instance),
            aux=_absolute_path(fields[3], top, instance),
            typ=typ,
        )

    if kind == "window":
        if len(fields) != 6:
            raise ValueError(
                "monitor spec must be window:NAME:TRIG:RESP:MIN:MAX, got " + repr(text)
            )
        return ShadowMon(
            "window",
            name,
            sig=_absolute_path(fields[2], top, instance),
            aux=_absolute_path(fields[3], top, instance),
            typ="std_logic",
            min_val=_normalize_time(fields[4]),
            max_val=_normalize_time(fields[5]),
        )

    if kind == "window_clk":
        if len(fields) != 7:
            raise ValueError(
                "monitor spec must be window_clk:NAME:CLK:TRIG:RESP:MIN_CYC:MAX_CYC, got " + repr(text)
            )
        lo = int(fields[5])
        hi = int(fields[6])
        if lo < 0 or hi < 1:
            raise ValueError(f"window_clk bounds must be >=0 and >=1, got {lo}..{hi}")
        return ShadowMon(
            "window_clk",
            name,
            clk=_absolute_path(fields[2], top, instance),
            sig=_absolute_path(fields[3], top, instance),
            aux=_absolute_path(fields[4], top, instance),
            typ="std_logic",
            min_val=str(lo),
            max_val=str(hi),
        )

    raise ValueError(
        f"unsupported monitor kind {fields[0]!r} (expected forbid, glitch, pulse_width, stable, window, window_clk)"
    )


def _normalize_time(text: str) -> str:
    match = _TIME.match(text)
    if match is None:
        raise ValueError(f"time must be a VHDL time literal (for example 100 ns), got {text!r}")
    unit = match.group(2).lower()
    if unit == "s":
        unit = "sec"
    return f"{match.group(1)} {unit}"


def _alias_base(path: str) -> str:
    last = path.rsplit(".", 1)[-1]
    last = re.sub(r"[^A-Za-z0-9_]", "_", last).strip("_") or "sig"
    if last[0].isdigit():
        last = "s_" + last
    return "a_" + last


def _fresh_alias(path: str, used: set[str]) -> str:
    base = _alias_base(path)
    name = base
    n = 2
    while name.lower() in used:
        name = f"{base}_{n}"
        n += 1
    used.add(name.lower())
    return name


def _fallback_top(entity: str) -> str:
    if entity.lower().startswith("tb_"):
        return f"{entity}_shadow"
    return f"tb_{entity}_shadow"


def _top_from_out(out: str | None, entity: str) -> str:
    if out:
        raw = str(out)
        path = Path(raw)
        as_dir = raw.endswith(("/", "\\")) or (path.exists() and path.is_dir())
        if not as_dir and path.suffix.lower() in {".vhd", ".vhdl"} and _VHDL_ID.match(path.stem):
            return path.stem
    return _fallback_top(entity)


def _shadow_dest(out: str, top: str) -> Path:
    raw = str(out)
    path = Path(raw)
    if raw.endswith(("/", "\\")) or (path.exists() and path.is_dir()):
        return path / f"{top}.vhd"
    return path


def _under_repo_src(path: Path) -> bool:
    src = (_repo_root() / "src").resolve()
    try:
        path.resolve().relative_to(src)
    except ValueError:
        return False
    return True


def render_shadow(
    legacy: str,
    top: str,
    instance: str,
    monitors: list[ShadowMon],
    *,
    hold: str | None = None,
    generics: list[tuple[str, str]] | None = None,
) -> str:
    """Render a sidecar that instantiates ``legacy`` and attaches ``monitors``.

    External names live in a block elaborated after the legacy instance, which
    is the form GHDL and NVC both accept. They are not placed under ``src/``.
    """
    lines = [
        "-- Generated by tbf gen shadow.",
        "-- Sidecar for a legacy testbench. tbf_mon observers attach through",
        "-- VHDL-2008 external names in this file only; nothing under src/ is touched.",
        "library ieee;",
        "use ieee.std_logic_1164.all;",
        "library tbf;",
        "use tbf.tbf_pkg.all;",
    ]
    if monitors:
        lines.append("use tbf.tbf_mon_pkg.all;")
    lines.append(f"entity {top} is")
    lines.append(f"end entity {top};")
    lines.append(f"architecture sim of {top} is")
    lines.append("begin")
    inst = f"  {instance} : entity work.{legacy}"
    pairs = list(generics or [])
    if pairs:
        lines.append(inst)
        lines.append("    generic map (")
        lines.append(",\n".join(f"      {name} => {value}" for name, value in pairs))
        lines.append("    );")
    else:
        lines.append(inst + ";")
    if monitors:
        lines.append("")
        lines.append("  b_mon : block")
        used: set[str] = set()
        aliases: dict[tuple[str, str], str] = {}
        decls: list[str] = []
        calls: list[str] = []

        def ensure_alias(path: str, typ: str) -> str:
            key = (path, typ)
            a = aliases.get(key)
            if a is None:
                a = _fresh_alias(path, used)
                aliases[key] = a
                decls.append(f"    alias {a} is << signal {path} : {typ} >>;")
            return a

        for mon in monitors:
            if mon.kind == "forbid":
                assert mon.clk is not None
                clk_name = ensure_alias(mon.clk, "std_logic")
                cond_name = ensure_alias(mon.cond, mon.typ)
                calls.append(f'    tbf_mon_forbid("{mon.name}", {clk_name}, {cond_name});')
            elif mon.kind == "glitch":
                assert mon.sig is not None
                sig_name = ensure_alias(mon.sig, mon.typ)
                cd = "true" if mon.check_delta else "false"
                calls.append(
                    f'    tbf_mon_glitch("{mon.name}", {sig_name}, {mon.min_val or "0 ns"}, {cd});'
                )
            elif mon.kind == "pulse_width":
                assert mon.sig is not None
                sig_name = ensure_alias(mon.sig, "std_logic")
                calls.append(
                    f'    tbf_mon_pulse_width("{mon.name}", {sig_name}, {mon.min_val}, {mon.max_val});'
                )
            elif mon.kind == "stable":
                assert mon.sig is not None and mon.aux is not None
                sig_name = ensure_alias(mon.sig, mon.typ)
                qual_name = ensure_alias(mon.aux, "std_logic")
                calls.append(f'    tbf_mon_stable("{mon.name}", {sig_name}, {qual_name});')
            elif mon.kind == "window":
                assert mon.sig is not None and mon.aux is not None
                trig_name = ensure_alias(mon.sig, "std_logic")
                resp_name = ensure_alias(mon.aux, "std_logic")
                calls.append(
                    f'    tbf_mon_window("{mon.name}", {trig_name}, {resp_name}, {mon.min_val}, {mon.max_val});'
                )
            elif mon.kind == "window_clk":
                assert mon.clk is not None and mon.sig is not None and mon.aux is not None
                clk_name = ensure_alias(mon.clk, "std_logic")
                trig_name = ensure_alias(mon.sig, "std_logic")
                resp_name = ensure_alias(mon.aux, "std_logic")
                calls.append(
                    f'    tbf_mon_window("{mon.name}", {clk_name}, {trig_name}, {resp_name}, {mon.min_val}, {mon.max_val});'
                )
        lines.extend(decls)
        lines.append("  begin")
        lines.extend(calls)
        lines.append("  end block b_mon;")
    else:
        lines.append("  -- No observers attached. Example:")
        lines.append("  --   tbf gen shadow <legacy_tb.vhd> -o tb_shadow.vhd --mon forbid:no_irq:clk:u_dut.o_irq")
    lines.append("")
    lines.append("  p_Shadow : process")
    lines.append("  begin")
    if monitors and hold:
        lines.append(f"    tbf_init({_vhdl_string(top)});")
        lines.append(f"    wait for {hold};")
        lines.append("    tbf_mon_report;")
        for mon in monitors:
            if mon.kind == "forbid":
                lines.append(f'    check_true(tbf_mon_checks("{mon.name}") > 0, "shadow_{mon.name}_ran");')
            lines.append(f'    check_eq(tbf_mon_trips("{mon.name}"), 0, "shadow_{mon.name}_trips");')
        lines.append("    tbf_finish;")
    elif hold:
        lines.append(f"    tbf_init({_vhdl_string(top)}, allow_no_checks => true);")
        lines.append(f"    wait for {hold};")
        lines.append("    tbf_finish;")
    else:
        lines.append(f"    tbf_init({_vhdl_string(top)}, allow_no_checks => true);")
        lines.append("    wait;")
    lines.append("  end process p_Shadow;")
    lines.append("end architecture sim;")
    lines.append("")
    return "\n".join(lines)


def cmd_shadow(args: argparse.Namespace) -> int:
    """``tbf gen shadow``: write an external-name sidecar for a legacy bench."""
    from tbf._common import parse_generics

    legacy_path = Path(args.legacy)
    if not legacy_path.is_file():
        print(f"legacy testbench not found: {legacy_path}", file=sys.stderr)
        return 2
    text = legacy_path.read_text(encoding="utf-8", errors="replace")
    try:
        entity = parse_entity(text, getattr(args, "entity", None))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if entity.ports:
        names = ", ".join(port.name for port in entity.ports)
        print(
            f"{entity.name} has ports ({names}); tbf gen shadow wraps a portless legacy testbench",
            file=sys.stderr,
        )
        return 2
    top = getattr(args, "top", None) or _top_from_out(getattr(args, "out", None), entity.name)
    instance = getattr(args, "instance", None) or "u_legacy"
    for label, value in (("top", top), ("instance", instance)):
        if not _VHDL_ID.match(value):
            print(f"{label} must be a VHDL identifier, got {value!r}", file=sys.stderr)
            return 2
    try:
        monitors = [
            parse_mon_spec(spec, top, instance) for spec in (getattr(args, "mon", None) or [])
        ]
        hold = _normalize_time(args.hold) if getattr(args, "hold", None) else None
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    seen: set[str] = set()
    for mon in monitors:
        key = mon.name.lower()
        if key in seen:
            print(f"duplicate monitor name {mon.name!r}", file=sys.stderr)
            return 2
        seen.add(key)
    supplied = parse_generics(list(getattr(args, "generic", None) or []))
    known = {gen.name.lower(): gen for gen in entity.generics}
    pairs: list[tuple[str, str]] = []
    for name, value in supplied.items():
        gen = known.get(name.lower())
        if gen is None:
            print(f"unknown generic {name!r} on {entity.name}", file=sys.stderr)
            return 2
        pairs.append((gen.name, value))
    missing = [
        gen.name
        for gen in entity.generics
        if gen.default is None and gen.name.lower() not in {item.lower() for item in supplied}
    ]
    if missing:
        print(
            f"{entity.name} generic {', '.join(missing)} has no default; pass -g NAME=VALUE",
            file=sys.stderr,
        )
        return 2
    out = getattr(args, "out", None)
    if not out:
        print("tbf gen shadow: -o is required (VHDL file, not under src/)", file=sys.stderr)
        return 2
    dest = _shadow_dest(str(out), top)
    if _under_repo_src(dest):
        print(f"refusing to write a shadow harness under src/: {dest}", file=sys.stderr)
        return 2
    if dest.is_file() and not getattr(args, "force", False):
        print(f"refusing to overwrite {dest} (pass --force)", file=sys.stderr)
        return 1
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        render_shadow(entity.name, top, instance, monitors, hold=hold, generics=pairs),
        encoding="utf-8",
    )
    print(f"wrote {dest.as_posix()}")
    if monitors:
        noun = "observer" if len(monitors) == 1 else "observers"
        print(f"attached {len(monitors)} {noun} via external name")
    return 0
