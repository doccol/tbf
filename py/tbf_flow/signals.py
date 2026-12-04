"""Unified signal catalog, pluggable transport registry, and typed DSL handles."""

from __future__ import annotations

import difflib
import math
import re
from abc import ABC
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from tbf.configs.yaml_subset import load_yaml
from tbf.meta import load_regs
from tbf.scaffold import parse_entity

from .vhdl_parser import VhdlPackageInfo, parse_loc, parse_signal_list, parse_vhdl_package

if TYPE_CHECKING:
    from .flow import Rig

__all__ = [
    "CustomTransport",
    "PacketTransport",
    "PinTransport",
    "RegBusTransport",
    "SignalCatalog",
    "SignalHandle",
    "SignalNamespace",
    "SignalSpec",
    "Transport",
    "generate_python_stub",
    "generate_vhdl_helpers",
    "get_transport",
    "parse_time_ns",
    "register_transport",
    "to_vhdl_time_token",
]

_TIME_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*([A-Za-z]*)\s*$")
_UNIT_SCALE_FS = {
    "fs": 1,
    "ps": 1_000,
    "ns": 1_000_000,
    "us": 1_000_000_000,
    "ms": 1_000_000_000_000,
    "s": 1_000_000_000_000_000,
    "sec": 1_000_000_000_000_000,
}


def parse_time_ns(val: int | float | str) -> int:
    """Convert an int/float (ns) or time string (``100ms``, ``20 us``) to int ns."""
    if isinstance(val, bool):
        raise ValueError(f"invalid duration {val!r}")
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val) or val < 0:
            raise ValueError(f"duration must be non-negative, got {val!r}")
        return int(round(val))
    text = str(val).strip()
    m = _TIME_RE.fullmatch(text)
    if not m:
        raise ValueError(f"invalid duration {val!r}")
    num_s, unit = m.group(1), (m.group(2) or "ns").lower()
    if num_s.startswith("-"):
        raise ValueError(f"duration must be non-negative, got {val!r}")
    if unit not in _UNIT_SCALE_FS:
        raise ValueError(f"unknown time unit {unit!r} in {val!r}")
    scale = _UNIT_SCALE_FS[unit]
    if "." in num_s:
        total_fs = round(float(num_s) * scale)
    else:
        total_fs = int(num_s) * scale
    return total_fs // 1_000_000


def to_vhdl_time_token(val: int | float | str) -> str:
    """Normalize a duration into a compact single-token VHDL time string."""
    if isinstance(val, bool):
        raise ValueError(f"invalid duration {val!r}")
    if isinstance(val, int):
        if val < 0:
            raise ValueError(f"duration must be non-negative, got {val!r}")
        return f"{val}ns"
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val) or val < 0:
            raise ValueError(f"duration must be non-negative, got {val!r}")
        if val.is_integer():
            return f"{int(val)}ns"
        total_fs = round(val * 1_000_000)
        return _format_compact_fs(total_fs)
    text = str(val).strip()
    m = _TIME_RE.fullmatch(text)
    if not m:
        raise ValueError(f"invalid duration {val!r}")
    num_s, unit = m.group(1), (m.group(2) or "ns").lower()
    if num_s.startswith("-"):
        raise ValueError(f"duration must be non-negative, got {val!r}")
    if unit not in _UNIT_SCALE_FS:
        raise ValueError(f"unknown time unit {unit!r} in {val!r}")
    if "." in num_s:
        total_fs = round(float(num_s) * _UNIT_SCALE_FS[unit])
        return _format_compact_fs(total_fs)
    n = int(num_s.lstrip("+"))
    if n == 0:
        return "0ns"
    if unit == "sec":
        unit = "s"
    return f"{n}{unit}"


def _format_compact_fs(total_fs: int) -> str:
    if total_fs <= 0:
        return "0ns"
    for u, scale in (
        ("s", 1_000_000_000_000_000),
        ("ms", 1_000_000_000_000),
        ("us", 1_000_000_000),
        ("ns", 1_000_000),
        ("ps", 1_000),
        ("fs", 1),
    ):
        if total_fs % scale == 0:
            return f"{total_fs // scale}{u}"
    return f"{total_fs}fs"


def _parse_int_literal(text: str) -> int:
    s = text.strip()
    if len(s) == 3 and s[0] == "'" and s[2] == "'":
        if s[1] in ("0", "L"):
            return 0
        if s[1] in ("1", "H"):
            return 1
    bm = re.fullmatch(r"(\d+)#([0-9A-Za-z_]+)#", s)
    if bm:
        return int(bm.group(2).replace("_", ""), int(bm.group(1)))
    if re.fullmatch(r"0[xX][0-9A-Fa-f_]+", s):
        return int(s.replace("_", ""), 16)
    if re.fullmatch(r"0[bB][01_]+", s):
        return int(s.replace("_", ""), 2)
    return int(s.replace("_", ""), 10)


@dataclass
class SignalSpec:
    """Normalized definition of a named pin, register field, packet, or custom signal."""

    name: str
    transport: str = "pin"
    endpoint: str = ""
    mon_endpoint: str | None = None
    direction: str = "inout"
    addr: int | None = None
    lo: int = 0
    hi: int = 0
    mask: int | None = None
    enum: dict[int, str] = field(default_factory=dict)
    active_low: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def width(self) -> int:
        return max(1, self.hi - self.lo + 1)

    @property
    def effective_mask(self) -> int:
        if self.mask is not None:
            return self.mask
        return ((1 << self.width) - 1) << self.lo

    def encode(self, value: Any) -> int:
        """Convert bool/int/enum/literal into an unshifted integer value."""
        if isinstance(value, bool):
            raw = 1 if value else 0
            if self.active_low and self.width == 1:
                raw ^= 1
            return raw
        if isinstance(value, int):
            raw = value
        elif isinstance(value, str):
            s = value.strip()
            low = s.lower()
            for code, label in self.enum.items():
                if label.lower() == low:
                    raw = int(code)
                    break
            else:
                try:
                    raw = _parse_int_literal(s)
                except ValueError as exc:
                    valid = ", ".join(self.enum.values()) if self.enum else "<int>"
                    raise ValueError(
                        f"signal {self.name!r}: invalid value {value!r} (expected {valid})"
                    ) from exc
        else:
            raise TypeError(f"signal {self.name!r}: unsupported value type {type(value).__name__}")

        if self.transport in ("pin", "pin_drv", "pin_mon", "wb", "axil", "apb", "reg"):
            return raw & ((1 << self.width) - 1)
        return raw

    def shifted(self, value: Any) -> tuple[int, int]:
        """Return ``(shifted_value, effective_mask)``."""
        raw = self.encode(value)
        mask = self.effective_mask
        return ((raw << self.lo) & mask, mask)

    def decode(self, raw: int) -> str | int:
        extracted = (int(raw) & self.effective_mask) >> self.lo
        if extracted in self.enum:
            return self.enum[extracted]
        return extracted


class Transport(ABC):
    """Pluggable command emitter translating named signal ops onto Rig ops."""

    name: str = "base"

    def _unsupported(self, op: str, spec: SignalSpec) -> None:
        raise NotImplementedError(
            f"transport {self.name!r} does not support {op!r} for signal {spec.name!r}"
        )

    def emit_set(self, rig: "Rig", spec: SignalSpec, value: Any, **kw: Any) -> None:
        self._unsupported("set", spec)

    def emit_write(self, rig: "Rig", spec: SignalSpec, value: Any, **kw: Any) -> None:
        self.emit_set(rig, spec, value, **kw)

    def emit_batch_set(
        self, rig: "Rig", endpoint: str, items: list[tuple[SignalSpec, Any]]
    ) -> None:
        for spec, val in items:
            self.emit_set(rig, spec, val)

    def emit_pulse(
        self, rig: "Rig", spec: SignalSpec, value: Any, duration: int | str, **kw: Any
    ) -> None:
        self._unsupported("pulse", spec)

    def emit_glitch(
        self, rig: "Rig", spec: SignalSpec, duration: int | str = "0ns", **kw: Any
    ) -> None:
        self._unsupported("glitch", spec)

    def emit_bounce(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        edges: int = 5,
        min_time: int | str = "10ns",
        max_time: int | str = "100ns",
        seed: int = 1,
        **kw: Any,
    ) -> None:
        self._unsupported("bounce", spec)

    def emit_burst(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any = 1,
        count: int = 3,
        hi: int | str = "10ns",
        lo: int | str = "10ns",
        **kw: Any,
    ) -> None:
        self._unsupported("burst", spec)

    def emit_expect(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        within: int | str | None = None,
        **kw: Any,
    ) -> None:
        self._unsupported("expect", spec)

    def emit_expect_edge(
        self,
        rig: "Rig",
        spec: SignalSpec,
        edge: str,
        within: int | str = "1ms",
        **kw: Any,
    ) -> None:
        self._unsupported("expect_edge", spec)

    def emit_hold(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        duration: int | str,
        mode: str = "strict",
        **kw: Any,
    ) -> None:
        self._unsupported("hold", spec)

    def emit_hold_then(
        self,
        rig: "Rig",
        spec: SignalSpec,
        from_val: Any,
        to_val: Any,
        min_time: int | str,
        max_time: int | str,
        mode: str = "strict",
        **kw: Any,
    ) -> None:
        self._unsupported("hold_then", spec)

    def emit_expect_pulse(
        self,
        rig: "Rig",
        spec: SignalSpec,
        level: Any,
        min_time: int | str,
        max_time: int | str,
        within: int | str = "1ms",
        mode: str = "strict",
        **kw: Any,
    ) -> None:
        self._unsupported("expect_pulse", spec)


class PinTransport(Transport):
    """Transport targeting ``tbf_ep_pin_drv`` and ``tbf_ep_pin_mon`` endpoints."""

    name = "pin"

    @staticmethod
    def _drv_ep(spec: SignalSpec) -> str:
        ep = spec.endpoint or spec.mon_endpoint
        if not ep:
            raise ValueError(f"pin signal {spec.name!r} has no endpoint")
        return ep

    @staticmethod
    def _mon_ep(spec: SignalSpec) -> str:
        ep = spec.mon_endpoint or spec.endpoint
        if not ep:
            raise ValueError(f"pin signal {spec.name!r} has no monitor endpoint")
        return ep

    def emit_set(self, rig: "Rig", spec: SignalSpec, value: Any, **kw: Any) -> None:
        shifted, mask = spec.shifted(value)
        rig.ep(self._drv_ep(spec)).cmd("set", f"0x{shifted:x}", f"0x{mask:x}")

    def emit_batch_set(
        self, rig: "Rig", endpoint: str, items: list[tuple[SignalSpec, Any]]
    ) -> None:
        val_acc = 0
        mask_acc = 0
        for spec, value in items:
            shifted, mask = spec.shifted(value)
            val_acc = (val_acc & ~mask) | shifted
            mask_acc |= mask
        rig.ep(endpoint).cmd("set", f"0x{val_acc:x}", f"0x{mask_acc:x}")

    def emit_pulse(
        self, rig: "Rig", spec: SignalSpec, value: Any, duration: int | str, **kw: Any
    ) -> None:
        shifted, mask = spec.shifted(value)
        rig.ep(self._drv_ep(spec)).cmd(
            "pulse", f"0x{shifted:x}", to_vhdl_time_token(duration), f"0x{mask:x}"
        )

    def emit_glitch(
        self, rig: "Rig", spec: SignalSpec, duration: int | str = "0ns", **kw: Any
    ) -> None:
        rig.ep(self._drv_ep(spec)).cmd(
            "glitch", to_vhdl_time_token(duration), f"0x{spec.effective_mask:x}"
        )

    def emit_bounce(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        edges: int = 5,
        min_time: int | str = "10ns",
        max_time: int | str = "100ns",
        seed: int = 1,
        **kw: Any,
    ) -> None:
        shifted, mask = spec.shifted(value)
        rig.ep(self._drv_ep(spec)).cmd(
            "bounce",
            f"0x{shifted:x}",
            int(edges),
            to_vhdl_time_token(min_time),
            to_vhdl_time_token(max_time),
            f"0x{mask:x}",
            int(seed),
        )

    def emit_burst(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any = 1,
        count: int = 3,
        hi: int | str = "10ns",
        lo: int | str = "10ns",
        **kw: Any,
    ) -> None:
        shifted, mask = spec.shifted(value)
        rig.ep(self._drv_ep(spec)).cmd(
            "burst",
            f"0x{shifted:x}",
            int(count),
            to_vhdl_time_token(hi),
            to_vhdl_time_token(lo),
            f"0x{mask:x}",
        )

    def emit_expect(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        within: int | str | None = "1ms",
        min_time: int | str | None = None,
        change: bool = False,
        **kw: Any,
    ) -> None:
        shifted, mask = spec.shifted(value)
        mon = self._mon_ep(spec)
        if change or min_time is not None:
            args: list[Any] = [
                f"0x{shifted:x}",
                f"0x{mask:x}",
                to_vhdl_time_token("1ms" if within is None else within),
            ]
            if min_time is not None:
                args.append(to_vhdl_time_token(min_time))
            rig.ep(mon).cmd("expect_change", *args)
            return
        rig.ep(mon).cmd(
            "expect",
            f"0x{shifted:x}",
            f"0x{mask:x}",
            to_vhdl_time_token("1ms" if within is None else within),
        )

    def emit_expect_edge(
        self,
        rig: "Rig",
        spec: SignalSpec,
        edge: str,
        within: int | str = "1ms",
        **kw: Any,
    ) -> None:
        if edge not in ("rise", "fall"):
            raise ValueError(f"edge must be 'rise' or 'fall', got {edge!r}")
        rig.ep(self._mon_ep(spec)).cmd(
            "expect_edge", int(spec.lo), edge, to_vhdl_time_token(within)
        )

    def emit_hold(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        duration: int | str,
        mode: str = "strict",
        **kw: Any,
    ) -> None:
        shifted, mask = spec.shifted(value)
        rig.ep(self._mon_ep(spec)).cmd(
            "hold", f"0x{shifted:x}", f"0x{mask:x}", to_vhdl_time_token(duration), str(mode)
        )

    def emit_hold_then(
        self,
        rig: "Rig",
        spec: SignalSpec,
        from_val: Any,
        to_val: Any,
        min_time: int | str,
        max_time: int | str,
        mode: str = "strict",
        **kw: Any,
    ) -> None:
        from_s, mask = spec.shifted(from_val)
        to_s, _ = spec.shifted(to_val)
        rig.ep(self._mon_ep(spec)).cmd(
            "hold_then",
            f"0x{from_s:x}",
            f"0x{to_s:x}",
            f"0x{mask:x}",
            to_vhdl_time_token(min_time),
            to_vhdl_time_token(max_time),
            str(mode),
        )

    def emit_expect_pulse(
        self,
        rig: "Rig",
        spec: SignalSpec,
        level: Any,
        min_time: int | str,
        max_time: int | str,
        within: int | str = "1ms",
        mode: str = "strict",
        **kw: Any,
    ) -> None:
        lvl = 1 if spec.encode(level) else 0
        rig.ep(self._mon_ep(spec)).cmd(
            "expect_pulse",
            int(spec.lo),
            lvl,
            to_vhdl_time_token(min_time),
            to_vhdl_time_token(max_time),
            to_vhdl_time_token(within),
            str(mode),
        )


class RegBusTransport(Transport):
    """Transport for register-mapped bus endpoints (``wb``, ``axil``, ``apb``)."""

    name = "reg"

    def __init__(self, bus_name: str = "reg") -> None:
        self.name = bus_name

    @staticmethod
    def _addr(spec: SignalSpec) -> str:
        addr = 0 if spec.addr is None else int(spec.addr)
        return f"0x{addr:08x}"

    def _ep(self, spec: SignalSpec, use_mon: bool = False) -> str:
        ep = (spec.mon_endpoint or spec.endpoint) if use_mon else (spec.endpoint or spec.mon_endpoint)
        if not ep:
            raise ValueError(f"register signal {spec.name!r} has no endpoint")
        return ep

    def emit_set(self, rig: "Rig", spec: SignalSpec, value: Any, **kw: Any) -> None:
        shifted, mask = spec.shifted(value)
        ep = self._ep(spec)
        addr_s = self._addr(spec)
        if (mask & 0xFFFFFFFF) == 0xFFFFFFFF:
            rig.ep(ep).cmd("write", addr_s, f"0x{shifted & 0xFFFFFFFF:08x}")
        else:
            rig.ep(ep).cmd("rmw", addr_s, f"0x{shifted & 0xFFFFFFFF:08x}", f"0x{mask & 0xFFFFFFFF:08x}")

    def emit_write(
        self, rig: "Rig", spec: SignalSpec, value: Any, rmw: bool = False, **kw: Any
    ) -> None:
        shifted, mask = spec.shifted(value)
        ep = self._ep(spec)
        addr_s = self._addr(spec)
        if rmw:
            rig.ep(ep).cmd("rmw", addr_s, f"0x{shifted & 0xFFFFFFFF:08x}", f"0x{mask & 0xFFFFFFFF:08x}")
        else:
            rig.ep(ep).cmd("write", addr_s, f"0x{shifted & 0xFFFFFFFF:08x}")

    def emit_expect(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        within: int | str | None = None,
        interval: int | str | None = None,
        **kw: Any,
    ) -> None:
        shifted, mask = spec.shifted(value)
        ep = self._ep(spec, use_mon=True)
        addr_s = self._addr(spec)
        val_s = f"0x{shifted & 0xFFFFFFFF:08x}"
        mask_s = f"0x{mask & 0xFFFFFFFF:08x}"
        if within is None:
            rig.ep(ep).cmd("expect", addr_s, val_s, mask_s)
        else:
            args = [addr_s, val_s, mask_s, to_vhdl_time_token(within)]
            if interval is not None:
                args.append(to_vhdl_time_token(interval))
            rig.ep(ep).cmd("poll", *args)

    def emit_hold(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        duration: int | str,
        mode: str = "strict",
        interval: int | str | None = None,
        **kw: Any,
    ) -> None:
        shifted, mask = spec.shifted(value)
        args = [
            self._addr(spec),
            f"0x{shifted & 0xFFFFFFFF:08x}",
            f"0x{mask & 0xFFFFFFFF:08x}",
            to_vhdl_time_token(duration),
        ]
        if interval is not None:
            args.append(to_vhdl_time_token(interval))
        rig.ep(self._ep(spec, use_mon=True)).cmd("hold_reg", *args)

    def emit_hold_then(
        self,
        rig: "Rig",
        spec: SignalSpec,
        from_val: Any,
        to_val: Any,
        min_time: int | str,
        max_time: int | str,
        mode: str = "strict",
        interval: int | str | None = None,
        **kw: Any,
    ) -> None:
        self.emit_hold(rig, spec, from_val, min_time, mode=mode, interval=interval)
        min_ns = parse_time_ns(min_time)
        max_ns = parse_time_ns(max_time)
        rem_ns = max(1, max_ns - min_ns)
        self.emit_expect(rig, spec, to_val, within=f"{rem_ns}ns", interval=interval)


def _to_hex_bytes(spec: SignalSpec, value: Any) -> str:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    pkt_cls = spec.meta.get("packet_cls")
    if isinstance(value, dict) and pkt_cls is not None:
        return pkt_cls.pack(**value).hex()
    if hasattr(value, "pack") and callable(value.pack):
        return bytes(value.pack()).hex()
    if isinstance(value, (list, tuple)):
        return bytes(int(b) & 0xFF for b in value).hex()
    if isinstance(value, str):
        s = value.strip()
        if s.lower().startswith("0x"):
            s = s[2:]
        s = s.replace("_", "").replace(" ", "")
        if len(s) % 2:
            s = "0" + s
        if re.fullmatch(r"[0-9A-Fa-f]+", s):
            return s.lower()
    raw = spec.encode(value)
    nbytes = max(1, (spec.width + 7) // 8)
    return int(raw).to_bytes(nbytes, "big", signed=False).hex()


class PacketTransport(Transport):
    """Transport for UART, AXI-Stream, and RMII framing endpoints."""

    name = "packet"

    def _wire_kind(self, spec: SignalSpec) -> str:
        return str(spec.meta.get("wire") or spec.transport).lower()

    def emit_set(self, rig: "Rig", spec: SignalSpec, value: Any, **kw: Any) -> None:
        ep = spec.endpoint
        if not ep:
            raise ValueError(f"packet signal {spec.name!r} has no endpoint")
        hx = _to_hex_bytes(spec, value)
        kind = self._wire_kind(spec)
        if kind in ("axis", "axis_src", "axis_sink"):
            args: list[Any] = [hx]
            if "throttle_pct" in kw:
                args.append(int(kw["throttle_pct"]))
            rig.ep(ep).cmd("send", *args)
        else:
            rig.ep(ep).cmd("tx", hx)

    def emit_expect(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        within: int | str | None = "1ms",
        **kw: Any,
    ) -> None:
        ep = spec.mon_endpoint or spec.endpoint
        if not ep:
            raise ValueError(f"packet signal {spec.name!r} has no monitor endpoint")
        hx = _to_hex_bytes(spec, value)
        timeout_ns = parse_time_ns("1ms" if within is None else within)
        rig.ep(ep).cmd("expect", hx, int(timeout_ns))


class CustomTransport(Transport):
    """User-extensible template or callable transport for legacy BFM endpoints."""

    name = "custom"

    def __init__(
        self,
        name: str = "custom",
        templates: dict[str, str | Callable[[SignalSpec, dict[str, Any]], Any]] | None = None,
    ) -> None:
        self.name = name
        self.templates = dict(templates or {})

    def _resolve_tpl(
        self, op: str, spec: SignalSpec
    ) -> str | Callable[[SignalSpec, dict[str, Any]], Any] | None:
        per_sig = spec.meta.get("templates")
        if isinstance(per_sig, dict) and op in per_sig:
            return per_sig[op]
        if op in self.templates:
            return self.templates[op]
        return None

    def _emit_tpl(self, rig: "Rig", spec: SignalSpec, op: str, ctx: dict[str, Any], use_mon: bool = False) -> None:
        tpl = self._resolve_tpl(op, spec)
        if tpl is None:
            self._unsupported(op, spec)
        ep = (spec.mon_endpoint or spec.endpoint) if use_mon else (spec.endpoint or spec.mon_endpoint)
        if not ep:
            raise ValueError(f"custom signal {spec.name!r} has no endpoint")
        if callable(tpl):
            rendered = tpl(spec, ctx)
            if isinstance(rendered, (list, tuple)):
                parts = [str(p) for p in rendered]
            else:
                parts = str(rendered).split()
        else:
            parts = str(tpl).format(**ctx).split()
        if not parts:
            raise ValueError(f"custom transport {self.name!r} produced empty command for {op!r}")
        rig.ep(ep).cmd(parts[0], *parts[1:])

    def _base_ctx(self, spec: SignalSpec, value: Any = 0, **extra: Any) -> dict[str, Any]:
        raw = 0 if value is None else spec.encode(value)
        shifted, mask = (raw << spec.lo, spec.effective_mask)
        addr = 0 if spec.addr is None else int(spec.addr)
        ctx: dict[str, Any] = {
            "name": spec.name,
            "endpoint": spec.endpoint,
            "mon_endpoint": spec.mon_endpoint or spec.endpoint,
            "raw": raw,
            "shifted": shifted,
            "hex": f"0x{raw:x}",
            "shifted_hex": f"0x{shifted:x}",
            "value": value,
            "mask": mask,
            "mask_hex": f"0x{mask:x}",
            "addr": addr,
            "addr_hex": f"0x{addr:08x}",
            "lo": spec.lo,
            "hi": spec.hi,
            "width": spec.width,
        }
        ctx.update(extra)
        return ctx

    def emit_set(self, rig: "Rig", spec: SignalSpec, value: Any, **kw: Any) -> None:
        self._emit_tpl(rig, spec, "set", self._base_ctx(spec, value, **kw))

    def emit_write(self, rig: "Rig", spec: SignalSpec, value: Any, **kw: Any) -> None:
        op = "write" if self._resolve_tpl("write", spec) is not None else "set"
        self._emit_tpl(rig, spec, op, self._base_ctx(spec, value, **kw))

    def emit_pulse(
        self, rig: "Rig", spec: SignalSpec, value: Any, duration: int | str, **kw: Any
    ) -> None:
        dur_s = to_vhdl_time_token(duration)
        self._emit_tpl(
            rig, spec, "pulse", self._base_ctx(spec, value, for_=dur_s, duration=dur_s, **kw)
        )

    def emit_glitch(
        self, rig: "Rig", spec: SignalSpec, duration: int | str = "0ns", **kw: Any
    ) -> None:
        dur_s = to_vhdl_time_token(duration)
        self._emit_tpl(
            rig, spec, "glitch", self._base_ctx(spec, 0, for_=dur_s, duration=dur_s, **kw)
        )

    def emit_bounce(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        edges: int = 5,
        min_time: int | str = "10ns",
        max_time: int | str = "100ns",
        seed: int = 1,
        **kw: Any,
    ) -> None:
        self._emit_tpl(
            rig,
            spec,
            "bounce",
            self._base_ctx(
                spec,
                value,
                edges=int(edges),
                min_=to_vhdl_time_token(min_time),
                max_=to_vhdl_time_token(max_time),
                seed=int(seed),
                **kw,
            ),
        )

    def emit_burst(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any = 1,
        count: int = 3,
        hi: int | str = "10ns",
        lo: int | str = "10ns",
        **kw: Any,
    ) -> None:
        self._emit_tpl(
            rig,
            spec,
            "burst",
            self._base_ctx(
                spec,
                value,
                count=int(count),
                hi_t=to_vhdl_time_token(hi),
                lo_t=to_vhdl_time_token(lo),
                **kw,
            ),
        )

    def emit_expect(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        within: int | str | None = "1ms",
        **kw: Any,
    ) -> None:
        win_s = to_vhdl_time_token("1ms" if within is None else within)
        self._emit_tpl(
            rig, spec, "expect", self._base_ctx(spec, value, within=win_s, **kw), use_mon=True
        )

    def emit_expect_edge(
        self,
        rig: "Rig",
        spec: SignalSpec,
        edge: str,
        within: int | str = "1ms",
        **kw: Any,
    ) -> None:
        self._emit_tpl(
            rig,
            spec,
            "expect_edge",
            self._base_ctx(spec, 0, edge=edge, within=to_vhdl_time_token(within), **kw),
            use_mon=True,
        )

    def emit_hold(
        self,
        rig: "Rig",
        spec: SignalSpec,
        value: Any,
        duration: int | str,
        mode: str = "strict",
        **kw: Any,
    ) -> None:
        dur_s = to_vhdl_time_token(duration)
        self._emit_tpl(
            rig,
            spec,
            "hold",
            self._base_ctx(spec, value, for_=dur_s, duration=dur_s, mode=mode, **kw),
            use_mon=True,
        )

    def emit_hold_then(
        self,
        rig: "Rig",
        spec: SignalSpec,
        from_val: Any,
        to_val: Any,
        min_time: int | str,
        max_time: int | str,
        mode: str = "strict",
        **kw: Any,
    ) -> None:
        from_raw = spec.encode(from_val)
        to_raw = spec.encode(to_val)
        self._emit_tpl(
            rig,
            spec,
            "hold_then",
            self._base_ctx(
                spec,
                from_val,
                from_raw=from_raw,
                to_raw=to_raw,
                from_hex=f"0x{from_raw:x}",
                to_hex=f"0x{to_raw:x}",
                min_=to_vhdl_time_token(min_time),
                max_=to_vhdl_time_token(max_time),
                mode=mode,
                **kw,
            ),
            use_mon=True,
        )

    def emit_expect_pulse(
        self,
        rig: "Rig",
        spec: SignalSpec,
        level: Any,
        min_time: int | str,
        max_time: int | str,
        within: int | str = "1ms",
        mode: str = "strict",
        **kw: Any,
    ) -> None:
        self._emit_tpl(
            rig,
            spec,
            "expect_pulse",
            self._base_ctx(
                spec,
                level,
                min_=to_vhdl_time_token(min_time),
                max_=to_vhdl_time_token(max_time),
                within=to_vhdl_time_token(within),
                mode=mode,
                **kw,
            ),
            use_mon=True,
        )


_GLOBAL_TRANSPORTS: dict[str, Transport] = {}


def register_transport(
    name_or_transport: str | Transport, transport: Transport | None = None
) -> Transport:
    """Register a pluggable :class:`Transport` globally."""
    if isinstance(name_or_transport, Transport):
        obj = name_or_transport
        key = obj.name.lower()
    else:
        if transport is None:
            raise TypeError("register_transport(name, transport) requires a Transport instance")
        obj = transport
        key = str(name_or_transport).strip().lower()
    _GLOBAL_TRANSPORTS[key] = obj
    return obj


def _init_builtin_transports() -> None:
    pin = PinTransport()
    for k in ("pin", "pin_drv", "pin_mon"):
        register_transport(k, pin)
    for k in ("wb", "axil", "apb", "reg"):
        register_transport(k, RegBusTransport(k))
    pkt = PacketTransport()
    for k in ("uart", "axis", "axis_src", "axis_sink", "rmii", "packet"):
        register_transport(k, pkt)
    register_transport("custom", CustomTransport())


_init_builtin_transports()


def get_transport(
    name: str, local_registry: dict[str, Transport] | None = None
) -> Transport:
    key = str(name).strip().lower()
    if local_registry and key in local_registry:
        return local_registry[key]
    if key in _GLOBAL_TRANSPORTS:
        return _GLOBAL_TRANSPORTS[key]
    known = sorted(set(_GLOBAL_TRANSPORTS) | set(local_registry or {}))
    raise KeyError(f"unknown transport {name!r} (registered: {', '.join(known)})")


class SignalHandle:
    """Fluent driver/checker handle bound to one :class:`SignalSpec` and :class:`Rig`."""

    def __init__(
        self,
        rig: "Rig",
        spec: SignalSpec,
        transport: Transport,
        namespace: "SignalNamespace | None" = None,
    ) -> None:
        self._rig = rig
        self.spec = spec
        self.transport = transport
        self._ns = namespace

    def __getattr__(self, item: str) -> "SignalHandle":
        if self._ns is not None and not item.startswith("_"):
            cand = f"{self.spec.name}_{item}"
            try:
                return self._ns[cand]
            except KeyError:
                pass
        raise AttributeError(
            f"{type(self).__name__} for {self.spec.name!r} has no field/attribute {item!r}"
        )

    def __getitem__(self, item: str) -> "SignalHandle":
        if self._ns is not None:
            return self._ns[f"{self.spec.name}_{item}"]
        raise KeyError(item)

    def set(self, value: Any, **kw: Any) -> "SignalHandle":
        self.transport.emit_set(self._rig, self.spec, value, **kw)
        return self

    def write(self, value: Any, **kw: Any) -> "SignalHandle":
        self.transport.emit_write(self._rig, self.spec, value, **kw)
        return self

    def pulse(self, value: Any, duration: int | str, **kw: Any) -> "SignalHandle":
        self.transport.emit_pulse(self._rig, self.spec, value, duration, **kw)
        return self

    def glitch(self, duration: int | str = "0ns", **kw: Any) -> "SignalHandle":
        self.transport.emit_glitch(self._rig, self.spec, duration, **kw)
        return self

    def bounce(
        self,
        value: Any,
        edges: int = 5,
        min_time: int | str = "10ns",
        max_time: int | str = "100ns",
        seed: int = 1,
        **kw: Any,
    ) -> "SignalHandle":
        self.transport.emit_bounce(
            self._rig, self.spec, value, edges=edges, min_time=min_time, max_time=max_time, seed=seed, **kw
        )
        return self

    def burst(
        self,
        value: Any = 1,
        count: int = 3,
        hi: int | str = "10ns",
        lo: int | str = "10ns",
        **kw: Any,
    ) -> "SignalHandle":
        self.transport.emit_burst(
            self._rig, self.spec, value=value, count=count, hi=hi, lo=lo, **kw
        )
        return self

    def expect(
        self, value: Any, within: int | str | None = "1ms", **kw: Any
    ) -> "SignalHandle":
        self.transport.emit_expect(self._rig, self.spec, value, within=within, **kw)
        return self

    def expect_rise(self, within: int | str = "1ms", **kw: Any) -> "SignalHandle":
        self.transport.emit_expect_edge(self._rig, self.spec, "rise", within=within, **kw)
        return self

    def expect_fall(self, within: int | str = "1ms", **kw: Any) -> "SignalHandle":
        self.transport.emit_expect_edge(self._rig, self.spec, "fall", within=within, **kw)
        return self

    def hold(
        self,
        value: Any,
        duration: int | str | None = None,
        *,
        for_: int | str | None = None,
        mode: str = "strict",
        **kw: Any,
    ) -> "SignalHandle":
        dur = duration if duration is not None else for_
        if dur is None:
            raise ValueError(f"signal {self.spec.name!r}: hold() needs duration or for_=")
        self.transport.emit_hold(self._rig, self.spec, value, dur, mode=mode, **kw)
        return self

    def hold_then(
        self,
        from_val: Any,
        to_val: Any,
        min_time: int | str,
        max_time: int | str,
        *,
        mode: str = "strict",
        **kw: Any,
    ) -> "SignalHandle":
        self.transport.emit_hold_then(
            self._rig, self.spec, from_val, to_val, min_time, max_time, mode=mode, **kw
        )
        return self

    def expect_pulse(
        self,
        level: Any,
        min_time: int | str,
        max_time: int | str,
        within: int | str = "1ms",
        *,
        mode: str = "strict",
        **kw: Any,
    ) -> "SignalHandle":
        self.transport.emit_expect_pulse(
            self._rig, self.spec, level, min_time, max_time, within=within, mode=mode, **kw
        )
        return self

    def expect_path(
        self,
        states: list[Any],
        *,
        mode: str = "strict",
        **kw: Any,
    ) -> "SignalHandle":
        """Verify an ordered sequence of states with min hold and transition deadlines."""
        if not states:
            return self
        norm: list[tuple[Any, int | str | None, int | str | None]] = []
        for entry in states:
            if isinstance(entry, tuple):
                if len(entry) == 1:
                    norm.append((entry[0], None, None))
                elif len(entry) == 2:
                    norm.append((entry[0], entry[1], None))
                elif len(entry) == 3:
                    norm.append((entry[0], entry[1], entry[2]))
                else:
                    raise ValueError(f"expect_path entry must have 1..3 items, got {entry!r}")
            else:
                norm.append((entry, None, None))

        if len(norm) == 1:
            val, d_min, _d_max = norm[0]
            if d_min is not None:
                self.hold(val, d_min, mode=mode, **kw)
            else:
                self.expect(val, **kw)
            return self

        for i in range(len(norm) - 1):
            cur_val, cur_min, cur_max = norm[i]
            nxt_val, _nxt_min, _nxt_max = norm[i + 1]
            min_t = "0ns" if cur_min is None else cur_min
            max_t = "1ms" if cur_max is None else cur_max
            self.hold_then(cur_val, nxt_val, min_t, max_t, mode=mode, **kw)

        last_val, last_min, _last_max = norm[-1]
        if last_min is not None:
            self.hold(last_val, last_min, mode=mode, **kw)
        return self


class _FieldGroupProxy:
    """Proxy allowing ``ns.CTRL.EN`` when ``CTRL`` has child fields ``CTRL_EN``."""

    def __init__(self, ns: "SignalNamespace", prefix: str) -> None:
        self._ns = ns
        self._prefix = prefix

    def __getattr__(self, item: str) -> SignalHandle:
        return self._ns[f"{self._prefix}_{item}"]

    def __getitem__(self, item: str) -> SignalHandle:
        return self._ns[f"{self._prefix}_{item}"]


class SignalNamespace:
    """Attribute and index lookup namespace of :class:`SignalHandle` objects."""

    def __init__(self, rig: "Rig", catalog: "SignalCatalog") -> None:
        self._rig = rig
        self._catalog = catalog

    def _lookup(self, name: str) -> SignalHandle:
        spec = self._catalog.get(name)
        tr = self._catalog.transport_for(spec.transport)
        return SignalHandle(self._rig, spec, tr, namespace=self)

    def __getitem__(self, name: str) -> SignalHandle:
        return self._lookup(name)

    def __getattr__(self, item: str) -> Any:
        if item.startswith("_"):
            raise AttributeError(item)
        try:
            return self._lookup(item)
        except KeyError as exc:
            # Support hierarchical register/group access when no top-level 'CTRL' exists
            low_prefix = item.lower() + "_"
            if any(k.lower().startswith(low_prefix) for k in self._catalog.names()):
                return _FieldGroupProxy(self, item)
            raise AttributeError(str(exc)) from exc

    def assign(self, **values: Any) -> None:
        """Assign multiple named signals simultaneously per endpoint."""
        groups: dict[tuple[str, str], list[tuple[SignalSpec, Any]]] = {}
        for name, val in values.items():
            spec = self._catalog.get(name)
            ep = spec.endpoint or spec.mon_endpoint or ""
            key = (spec.transport.lower(), ep)
            groups.setdefault(key, []).append((spec, val))
        for (tname, ep), items in groups.items():
            tr = self._catalog.transport_for(tname)
            tr.emit_batch_set(self._rig, ep, items)


class SignalCatalog:
    """Central catalog merging VHDL packages, signal lists, regmaps, and rig.yaml."""

    def __init__(self) -> None:
        self._signals: dict[str, SignalSpec] = {}
        self._by_lower: dict[str, str] = {}
        self._packages: list[VhdlPackageInfo] = []
        self._enums: dict[str, dict[int, str]] = {}
        self._constants: dict[str, int] = {}
        self._transports: dict[str, Transport] = {}

    def register_transport(
        self, name_or_transport: str | Transport, transport: Transport | None = None
    ) -> Transport:
        if isinstance(name_or_transport, Transport):
            obj = name_or_transport
            key = obj.name.lower()
        else:
            if transport is None:
                raise TypeError("register_transport(name, transport) requires a Transport instance")
            obj = transport
            key = str(name_or_transport).strip().lower()
        self._transports[key] = obj
        return obj

    def transport_for(self, name: str) -> Transport:
        return get_transport(name, self._transports)

    def add(self, spec: SignalSpec) -> SignalSpec:
        key = spec.name.lower()
        prev = self._by_lower.get(key)
        if prev is not None and prev != spec.name:
            self._signals.pop(prev, None)
        self._by_lower[key] = spec.name
        self._signals[spec.name] = spec
        return spec

    def add_enum(self, name: str, values: dict[int, str] | dict[str, int] | list[str]) -> None:
        if isinstance(values, list):
            emap = {idx: str(v) for idx, v in enumerate(values)}
        elif isinstance(values, dict):
            emap = {}
            for k, v in values.items():
                if isinstance(k, int):
                    emap[k] = str(v)
                else:
                    emap[int(v)] = str(k)
        else:
            raise TypeError(f"unsupported enum spec {values!r}")
        self._enums[name.lower()] = emap

    def add_vhdl_pkg(
        self,
        path_or_text: str | Path,
        *,
        bus_endpoint: str | None = None,
        bus_type: str = "wb",
        include_inferred_regs: bool = False,
    ) -> VhdlPackageInfo:
        pkg = parse_vhdl_package(path_or_text)
        self._packages.append(pkg)
        self._constants.update(pkg.constants)
        for ename, emap in pkg.enums.items():
            self._enums[ename.lower()] = dict(emap)
        if include_inferred_regs and pkg.inferred_regs:
            for rname, rinfo in pkg.inferred_regs.items():
                ep = bus_endpoint or ""
                self.add(
                    SignalSpec(
                        name=rname,
                        transport=bus_type,
                        endpoint=ep,
                        addr=int(rinfo["addr"]),
                        lo=0,
                        hi=31,
                        mask=0xFFFFFFFF,
                    )
                )
                for fname, finfo in (rinfo.get("fields") or {}).items():
                    self.add(
                        SignalSpec(
                            name=f"{rname}_{fname}",
                            transport=bus_type,
                            endpoint=ep,
                            addr=int(rinfo["addr"]),
                            lo=int(finfo["lo"]),
                            hi=int(finfo["hi"]),
                            mask=int(finfo["mask"]),
                        )
                    )
        return pkg

    def add_regs(
        self,
        path: str | Path,
        *,
        endpoint: str = "",
        bus_type: str = "wb",
    ) -> None:
        rmap = load_regs(path)
        full_mask = (1 << rmap.width) - 1
        for reg in rmap.registers:
            dir_mode = "out" if reg.access == "wo" else ("in" if reg.access == "ro" else "inout")
            self.add(
                SignalSpec(
                    name=reg.name,
                    transport=bus_type,
                    endpoint=endpoint,
                    direction=dir_mode,
                    addr=reg.addr,
                    lo=0,
                    hi=rmap.width - 1,
                    mask=full_mask,
                    meta={"access": reg.access, "reset": reg.reset},
                )
            )
            for fld in reg.fields:
                mask = ((1 << (fld.hi - fld.lo + 1)) - 1) << fld.lo
                self.add(
                    SignalSpec(
                        name=f"{reg.name}_{fld.name}",
                        transport=bus_type,
                        endpoint=endpoint,
                        direction=dir_mode,
                        addr=reg.addr,
                        lo=fld.lo,
                        hi=fld.hi,
                        mask=mask,
                        meta={"access": reg.access, "reset": reg.reset},
                    )
                )

    def add_signal_list(
        self,
        path_or_text: str | Path,
        *,
        default_endpoints: dict[str, str] | None = None,
    ) -> list[SignalSpec]:
        entries = parse_signal_list(path_or_text, vhdl_pkgs=self._packages)
        added: list[SignalSpec] = []
        dflt_eps = {k.lower(): v for k, v in (default_endpoints or {}).items()}
        for item in entries:
            name = item["name"]
            existing = None
            if name.lower() in self._by_lower:
                existing = self._signals[self._by_lower[name.lower()]]
            transport = item["transport"]
            endpoint = item["endpoint"]
            if not endpoint and existing is not None:
                endpoint = existing.endpoint
            if not endpoint:
                endpoint = dflt_eps.get(transport.lower(), "")
            mon_ep = item["mon_endpoint"]
            if mon_ep is None and existing is not None:
                mon_ep = existing.mon_endpoint
            enum_map = dict(item["enum"])
            if not enum_map and "enum" in item.get("meta", {}):
                enum_key = str(item["meta"]["enum"]).lower()
                enum_map = dict(self._enums.get(enum_key, {}))
            elif not enum_map and item.get("meta", {}).get("enum_type"):
                enum_key = str(item["meta"]["enum_type"]).lower()
                enum_map = dict(self._enums.get(enum_key, {}))
            addr = item["addr"]
            lo = item["lo"]
            hi = item["hi"]
            mask = item["mask"]
            if (
                existing is not None
                and item.get("addr") is None
                and item["lo"] == 0
                and item["hi"] == 0
                and item["mask"] is None
                and existing.endpoint
            ):
                # Merge enum/direction onto pin signal already mapped by rig.yaml
                lo, hi, mask, addr = existing.lo, existing.hi, existing.mask, existing.addr
            spec = SignalSpec(
                name=name,
                transport=transport,
                endpoint=endpoint,
                mon_endpoint=mon_ep,
                direction=item["direction"],
                addr=addr,
                lo=lo,
                hi=hi,
                mask=mask,
                enum=enum_map,
                active_low=item["active_low"],
                meta=dict(item["meta"]),
            )
            added.append(self.add(spec))
        return added

    def add_entity(
        self,
        path_or_text: str | Path,
        entity_name: str | None = None,
        *,
        drv_endpoint: str = "pin_drv",
        mon_endpoint: str = "pin_mon",
    ) -> list[SignalSpec]:
        p = Path(path_or_text)
        text = p.read_text(encoding="utf-8") if "\n" not in str(path_or_text) and p.is_file() else str(path_or_text)
        ent = parse_entity(text, entity_name)
        out: list[SignalSpec] = []
        for port in ent.ports:
            width = 1
            m = re.search(r"\((\d+)\s+downto\s+(\d+)\)", port.type, re.IGNORECASE)
            if m:
                width = abs(int(m.group(1)) - int(m.group(2))) + 1
            enum_map = {}
            for k, v in self._enums.items():
                if k == port.type.strip().lower():
                    enum_map = dict(v)
                    break
            ep = drv_endpoint if port.mode == "in" else mon_endpoint
            spec = SignalSpec(
                name=port.name,
                transport="pin",
                endpoint=ep if port.mode == "in" else "",
                mon_endpoint=mon_endpoint if port.mode != "in" else None,
                direction=port.mode,
                lo=0,
                hi=width - 1,
                enum=enum_map,
            )
            out.append(self.add(spec))
        return out

    @classmethod
    def from_rig(cls, rig_yaml_path: str | Path) -> "SignalCatalog":
        """Build a :class:`SignalCatalog` automatically from a ``rig.yaml`` file."""
        yp = Path(rig_yaml_path).resolve()
        spec = load_yaml(yp.read_text(encoding="utf-8"))
        if not isinstance(spec, dict):
            raise ValueError(f"{rig_yaml_path}: rig yaml must be a mapping")
        base_dir = yp.parent
        cat = cls()

        def _res(rel: str) -> Path:
            p = Path(rel)
            if p.is_absolute():
                return p
            cand = base_dir / p
            if cand.exists():
                return cand.resolve()
            from .runner import _repo_root

            return (_repo_root() / p).resolve()

        endpoints = spec.get("endpoints") or []
        by_type: dict[str, list[dict[str, Any]]] = {}
        sig_to_pin_ep: dict[str, tuple[str, str, int]] = {}
        for ep in endpoints:
            etype = str(ep.get("type", "")).lower()
            ename = str(ep.get("name", ""))
            by_type.setdefault(etype, []).append(ep)
            if etype in ("pin_drv", "pin_mon") and ep.get("signal"):
                sig_to_pin_ep[str(ep["signal"]).lower()] = (
                    ename,
                    etype,
                    int(ep.get("width", 1)),
                )

        default_bus_ep = ""
        default_bus_type = "wb"
        for bt in ("wb", "axil", "apb"):
            if bt in by_type:
                default_bus_ep = str(by_type[bt][0]["name"])
                default_bus_type = bt
                break

        default_eps: dict[str, str] = {}
        for bt in ("wb", "axil", "apb", "uart", "axis_src", "axis_sink", "rmii", "custom"):
            if len(by_type.get(bt, [])) == 1:
                default_eps[bt] = str(by_type[bt][0]["name"])
        if default_bus_ep:
            default_eps["reg"] = default_bus_ep

        raw_pkgs = spec.get("vhdl_pkgs") or []
        pkg_list = raw_pkgs if isinstance(raw_pkgs, list) else [raw_pkgs]
        for pkg_path in pkg_list:
            cat.add_vhdl_pkg(
                _res(str(pkg_path)),
                bus_endpoint=default_bus_ep,
                bus_type=default_bus_type,
                include_inferred_regs=bool(default_bus_ep and not spec.get("regs")),
            )

        raw_regs = spec.get("regs") or []
        reg_list = raw_regs if isinstance(raw_regs, list) else [raw_regs]
        for reg_path in reg_list:
            cat.add_regs(_res(str(reg_path)), endpoint=default_bus_ep, bus_type=default_bus_type)

        # Auto-derive named pin signals from rig `map:` entries targeting pin_drv / pin_mon
        mapping = spec.get("map") or {}
        pin_accum: dict[str, dict[str, Any]] = {}
        for port_name, target_raw in mapping.items():
            target = str(target_raw).strip()
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\((.+)\))?$", target)
            if not m:
                continue
            rig_sig, idx_expr = m.group(1), m.group(2)
            ep_info = sig_to_pin_ep.get(rig_sig.lower())
            if ep_info is None:
                continue
            ep_name, ep_type, vec_w = ep_info
            if idx_expr is None:
                lo, hi = 0, max(0, vec_w - 1)
            else:
                loc_d = parse_loc(f"[{idx_expr}]", consts=cat._constants)
                lo, hi = loc_d["lo"], loc_d["hi"]
            entry = pin_accum.setdefault(
                str(port_name),
                {"endpoint": "", "mon_endpoint": None, "lo": lo, "hi": hi},
            )
            if ep_type == "pin_drv":
                entry["endpoint"] = ep_name
            else:
                entry["mon_endpoint"] = ep_name
                if not entry["endpoint"]:
                    entry["endpoint"] = ep_name
        for pname, pinfo in pin_accum.items():
            cat.add(
                SignalSpec(
                    name=pname,
                    transport="pin",
                    endpoint=pinfo["endpoint"],
                    mon_endpoint=pinfo["mon_endpoint"],
                    direction="out" if pinfo["mon_endpoint"] else "in",
                    lo=pinfo["lo"],
                    hi=pinfo["hi"],
                )
            )

        # Load file-based `signals_file:` and inline `signal_list:` (merging enums onto map signals)
        if spec.get("signals_file"):
            cat.add_signal_list(_res(str(spec["signals_file"])), default_endpoints=default_eps)
        if spec.get("signal_list"):
            raw_sl = spec["signal_list"]
            sl_items = [s for s in (raw_sl if isinstance(raw_sl, list) else [raw_sl]) if isinstance(s, dict)]
            if sl_items:
                cat.add_signal_list(yaml_dump_list(sl_items), default_endpoints=default_eps)
        return cat

    def get(self, name: str) -> SignalSpec:
        if name in self._signals:
            return self._signals[name]
        low = name.lower()
        if low in self._by_lower:
            return self._signals[self._by_lower[low]]
        close = difflib.get_close_matches(name, self.names(), n=3, cutoff=0.4)
        hint = f" (did you mean: {', '.join(close)}?)" if close else ""
        raise KeyError(f"unknown signal {name!r}{hint}")

    def names(self) -> list[str]:
        return list(self._signals.keys())

    def enums(self) -> dict[str, dict[int, str]]:
        return dict(self._enums)

    def constants(self) -> dict[str, int]:
        return dict(self._constants)

    def bind(self, rig: "Rig") -> SignalNamespace:
        return SignalNamespace(rig, self)


def yaml_dump_list(items: list[dict[str, Any]]) -> str:
    """Serialize simple signal dicts into YAML text for ``parse_signal_list``."""
    lines: list[str] = ["signals:"]
    for item in items:
        first = True
        for k, v in item.items():
            prefix = "  - " if first else "    "
            first = False
            if isinstance(v, dict):
                inner = ", ".join(f"{ek}: {ev}" for ek, ev in v.items())
                lines.append(f"{prefix}{k}: {{{inner}}}")
            elif isinstance(v, bool):
                lines.append(f"{prefix}{k}: {'true' if v else 'false'}")
            else:
                sval = str(v)
                if any(c in sval for c in (":", "#", "[", "]")) or " " in sval:
                    sval = '"' + sval.replace('"', '\\"') + '"'
                lines.append(f"{prefix}{k}: {sval}")
    return "\n".join(lines) + "\n"


def _vhdl_ident(name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_]+", "_", name)
    clean = re.sub(r"_+", "_", clean).strip("_")
    if not clean:
        clean = "sig"
    if clean[0].isdigit():
        clean = "sig_" + clean
    return clean


def _py_ident(name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_")
    if not clean or clean[0].isdigit():
        clean = "s_" + clean
    return clean


def generate_python_stub(catalog: SignalCatalog) -> str:
    """Generate an importable typed Python signal module for IDE autocomplete."""
    lines = [
        '"""Auto-generated signal definitions for ``tbf_flow``."""',
        "",
        "from __future__ import annotations",
        "",
        "from tbf_flow.signals import SignalCatalog, SignalHandle, SignalNamespace, SignalSpec",
        "",
    ]
    for ename, emap in sorted(catalog.enums().items()):
        cls_name = _py_ident(ename).upper()
        lines.append(f"# Enum {ename}")
        for code, lit in sorted(emap.items()):
            lines.append(f"{cls_name}_{_py_ident(lit).upper()} = {code}")
        lines.append("")

    lines.append("SIGNALS = [")
    for name in catalog.names():
        spec = catalog.get(name)
        lines.append("    SignalSpec(")
        lines.append(f"        name={spec.name!r},")
        lines.append(f"        transport={spec.transport!r},")
        lines.append(f"        endpoint={spec.endpoint!r},")
        lines.append(f"        mon_endpoint={spec.mon_endpoint!r},")
        lines.append(f"        direction={spec.direction!r},")
        lines.append(f"        addr={spec.addr!r},")
        lines.append(f"        lo={spec.lo!r},")
        lines.append(f"        hi={spec.hi!r},")
        lines.append(f"        mask={spec.mask!r},")
        lines.append(f"        enum={spec.enum!r},")
        lines.append(f"        active_low={spec.active_low!r},")
        lines.append("    ),")
    lines.append("]")
    lines.append("")
    lines.extend(
        [
            "def load_catalog() -> SignalCatalog:",
            "    cat = SignalCatalog()",
            "    for spec in SIGNALS:",
            "        cat.add(spec)",
            "    return cat",
            "",
            "",
            "class Signals(SignalNamespace):",
            "    \"\"\"Typed attribute view of catalog signals.\"\"\"",
            "",
            "    def __init__(self, rig) -> None:",
            "        super().__init__(rig, load_catalog())",
            "",
        ]
    )
    return "\n".join(lines)


def generate_vhdl_helpers(
    catalog: SignalCatalog, pkg_name: str = "tbf_signals_pkg"
) -> str:
    """Generate a VHDL-2008 helper package (compatible with both NVC and GHDL)."""
    pname = _vhdl_ident(pkg_name)
    decls: list[str] = []
    bodies: list[str] = []
    used_fn: set[str] = set()
    used_upper: set[str] = set()

    for name in catalog.names():
        spec = catalog.get(name)
        sname = _vhdl_ident(spec.name)
        up = sname.upper()
        if up in used_upper:
            continue
        used_upper.add(up)
        decls.append(f"  -- Signal: {spec.name} ({spec.transport} ep={spec.endpoint})")
        if spec.addr is not None:
            if 0 <= spec.addr <= 2147483647:
                decls.append(f"  constant C_{up}_ADDR  : natural := 16#{spec.addr:08X}#;")
            else:
                decls.append(
                    f"  constant C_{up}_ADDR  : std_logic_vector(31 downto 0) := x\"{spec.addr & 0xFFFFFFFF:08X}\";"
                )
        decls.append(f"  constant C_{up}_LO    : natural := {spec.lo};")
        decls.append(f"  constant C_{up}_HI    : natural := {spec.hi};")
        decls.append(f"  constant C_{up}_WIDTH : positive := {spec.width};")
        mask32 = spec.effective_mask & 0xFFFFFFFF
        decls.append(
            f"  constant C_{up}_MASK  : std_logic_vector(31 downto 0) := x\"{mask32:08X}\";"
        )

        # Pure bitfield helpers when signal sits inside a <= 32-bit word
        low_fn = sname.lower()
        if 0 <= spec.lo <= spec.hi <= 31 and low_fn not in used_fn:
            used_fn.add(low_fn)
            if spec.width == 1:
                decls.append(
                    f"  function get_{low_fn} (word : std_logic_vector) return std_logic;"
                )
                decls.append(
                    f"  function set_{low_fn} (word : std_logic_vector; val : std_logic) return std_logic_vector;"
                )
                bodies.extend(
                    [
                        f"  function get_{low_fn} (word : std_logic_vector) return std_logic is",
                        f"    alias a_w : std_logic_vector(word'length - 1 downto 0) is word;",
                        "  begin",
                        f"    return a_w({spec.lo});",
                        f"  end function get_{low_fn};",
                        "",
                        f"  function set_{low_fn} (word : std_logic_vector; val : std_logic) return std_logic_vector is",
                        f"    variable v : std_logic_vector(word'length - 1 downto 0) := word;",
                        "  begin",
                        f"    v({spec.lo}) := val;",
                        "    return v;",
                        f"  end function set_{low_fn};",
                        "",
                    ]
                )
            else:
                decls.append(
                    f"  function get_{low_fn} (word : std_logic_vector) return std_logic_vector;"
                )
                decls.append(
                    f"  function get_{low_fn}_int (word : std_logic_vector) return integer;"
                )
                decls.append(
                    f"  function set_{low_fn} (word : std_logic_vector; val : integer) return std_logic_vector;"
                )
                bodies.extend(
                    [
                        f"  function get_{low_fn} (word : std_logic_vector) return std_logic_vector is",
                        f"    alias a_w : std_logic_vector(word'length - 1 downto 0) is word;",
                        "  begin",
                        f"    return a_w({spec.hi} downto {spec.lo});",
                        f"  end function get_{low_fn};",
                        "",
                        f"  function get_{low_fn}_int (word : std_logic_vector) return integer is",
                        f"    alias a_w : std_logic_vector(word'length - 1 downto 0) is word;",
                        "  begin",
                        f"    return to_integer(unsigned(a_w({spec.hi} downto {spec.lo})));",
                        f"  end function get_{low_fn}_int;",
                        "",
                        f"  function set_{low_fn} (word : std_logic_vector; val : integer) return std_logic_vector is",
                        f"    variable v : std_logic_vector(word'length - 1 downto 0) := word;",
                        "  begin",
                        f"    v({spec.hi} downto {spec.lo}) := std_logic_vector(to_unsigned(val, {spec.width}));",
                        "    return v;",
                        f"  end function set_{low_fn};",
                        "",
                    ]
                )
        decls.append("")

    for ename, emap in sorted(catalog.enums().items()):
        up_e = _vhdl_ident(ename).upper()
        decls.append(f"  -- Enum {ename}")
        for code, lit in sorted(emap.items()):
            decls.append(f"  constant C_{up_e}_{_vhdl_ident(lit).upper()} : integer := {code};")
        decls.append("")

    header = [
        "-- Generated by tbf gen signals (VHDL-2008, NVC + GHDL compatible)",
        "library ieee;",
        "use ieee.std_logic_1164.all;",
        "use ieee.numeric_std.all;",
        "",
        "library tbf;",
        "use tbf.tbf_pkg.all;",
        "use tbf.tbf_seq_pkg.all;",
        "",
        f"package {pname} is",
        "",
        *decls,
        f"end package {pname};",
        "",
    ]
    if bodies:
        header.extend(
            [
                f"package body {pname} is",
                "",
                *bodies,
                f"end package body {pname};",
                "",
            ]
        )
    return "\n".join(header)


def cmd_gen_signals(args) -> int:
    """Handler for ``tbf gen signals``."""
    import sys

    cat = SignalCatalog.from_rig(args.rig) if getattr(args, "rig", None) else SignalCatalog()
    bus_ep = getattr(args, "bus_ep", None) or ""
    bus_type = getattr(args, "bus_type", None) or "wb"
    if not bus_ep:
        for nm in cat.names():
            sp = cat.get(nm)
            if sp.transport in ("wb", "axil", "apb", "reg") and sp.endpoint:
                bus_ep = sp.endpoint
                if not getattr(args, "bus_type", None):
                    bus_type = sp.transport
                break

    try:
        for pkg_path in getattr(args, "pkg", None) or []:
            cat.add_vhdl_pkg(
                pkg_path,
                bus_endpoint=bus_ep,
                bus_type=bus_type,
                include_inferred_regs=True,
            )
        for reg_path in getattr(args, "regs", None) or []:
            cat.add_regs(reg_path, endpoint=bus_ep, bus_type=bus_type)
        dflts = {bus_type: bus_ep, "reg": bus_ep} if bus_ep else {}
        for sig_path in getattr(args, "signals", None) or []:
            cat.add_signal_list(sig_path, default_endpoints=dflts)
        if getattr(args, "dut", None):
            cat.add_entity(args.dut, getattr(args, "entity", None))
    except (OSError, ValueError) as exc:
        print(f"tbf gen signals: {exc}", file=sys.stderr)
        return 1

    pkg_name = getattr(args, "pkg_name", None) or "tbf_signals_pkg"
    py_out = getattr(args, "python", None)
    vhd_out = getattr(args, "vhdl", None)
    do_list = bool(getattr(args, "list", False)) or (not py_out and not vhd_out)

    if do_list:
        for nm in cat.names():
            sp = cat.get(nm)
            if sp.addr is not None:
                loc = (
                    f"0x{sp.addr:08x}"
                    if sp.width == 32 and sp.lo == 0
                    else (
                        f"0x{sp.addr:08x}[{sp.lo}]"
                        if sp.width == 1
                        else f"0x{sp.addr:08x}[{sp.hi}:{sp.lo}]"
                    )
                )
            else:
                loc = f"bit {sp.lo}" if sp.width == 1 else f"[{sp.hi}:{sp.lo}]"
            enum_info = f" enum={list(sp.enum.values())}" if sp.enum else ""
            ep_info = sp.mon_endpoint or sp.endpoint or "-"
            print(f"{sp.name}\t{sp.transport}\t{ep_info}\t{loc}{enum_info}")

    try:
        if py_out:
            p = Path(py_out)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(generate_python_stub(cat), encoding="utf-8")
            print(str(p))
        if vhd_out:
            p = Path(vhd_out)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(generate_vhdl_helpers(cat, pkg_name=pkg_name), encoding="utf-8")
            print(str(p))
    except OSError as exc:
        print(f"tbf gen signals: {exc}", file=sys.stderr)
        return 1
    return 0
