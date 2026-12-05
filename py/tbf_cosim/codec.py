"""Value tokens and request/response lines for the tbf co-sim wire protocol.

Normative rules live in ``lib/tbf/docs/guides/COSIM.md``. Tokens are a single
whitespace-free word. Strings are percent-escaped. Reals use Python's
``%.17e`` form (a decimal point and an exponent) so VHDL ``real'value`` accepts
them. ``inf`` and ``nan`` are rejected.

``Slv`` is a bit string, MSB first. Metavalues (``UXZWLH-``) are preserved.
``int(slv)`` is the unsigned magnitude and raises ``ValueError`` when any bit
is not ``0`` or ``1``.
"""

from __future__ import annotations

import math
import re
from typing import Any

__all__ = [
    "ProtocolError",
    "Slv",
    "decode_token",
    "encode_token",
    "format_request",
    "format_response",
    "parse_request",
    "parse_response",
    "percent_decode",
    "percent_encode",
]

_OP_RE = re.compile(r"[A-Za-z0-9_.-]+")
_HEX_RE = re.compile(r"[0-9A-Fa-f]+")
_META = set("UXZWLH-")
_BITS = set("01UXZWLH-")


class ProtocolError(Exception):
    """A request, response, or value token broke the wire protocol."""


class Slv:
    """``std_logic_vector`` value, MSB first.

    Equality accepts another ``Slv``, a bit string, or an ``int`` (the integer
    comparison raises no error: a metavalue makes it unequal).
    """

    __slots__ = ("bits",)

    def __init__(self, bits: str):
        if not isinstance(bits, str) or any(c not in _BITS for c in bits):
            raise ValueError(f"invalid std_logic bits: {bits!r}")
        self.bits = bits

    @classmethod
    def from_int(cls, value: int, width: int) -> "Slv":
        if not isinstance(width, int) or isinstance(width, bool) or width < 0:
            raise ValueError(f"width must be a non-negative int, got {width!r}")
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(f"value must be int, got {value!r}")
        limit = 1 << width
        if value < 0:
            if width == 0 or value < -(1 << (width - 1)):
                raise ValueError(f"{value} does not fit in {width} bits")
            value = limit + value
        elif value >= limit:
            raise ValueError(f"{value} does not fit in {width} bits")
        return cls(format(value, f"0{width}b") if width else "")

    @classmethod
    def from_hex(cls, digits: str, width: int) -> "Slv":
        if not _HEX_RE.fullmatch(digits or ""):
            raise ValueError(f"bad hex digits: {digits!r}")
        if width < 0:
            raise ValueError("negative width")
        value = int(digits, 16) if digits else 0
        if width == 0:
            if value != 0:
                raise ValueError("hex value does not fit in 0 bits")
            return cls("")
        if value >= (1 << width):
            raise ValueError(f"hex value does not fit in {width} bits")
        return cls(format(value, f"0{width}b"))

    @property
    def width(self) -> int:
        return len(self.bits)

    @property
    def hex(self) -> str:
        """Upper-case hex of a fully resolved 0/1 vector (padded to nibbles)."""
        if any(c not in "01" for c in self.bits):
            raise ValueError("metavalue in hex conversion")
        if not self.bits:
            return ""
        nibbles = (self.width + 3) // 4
        return f"{int(self):0{nibbles}X}"

    def __int__(self) -> int:
        if any(c not in "01" for c in self.bits):
            raise ValueError(f"metavalue in integer conversion: {self.bits}")
        if not self.bits:
            return 0
        return int(self.bits, 2)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Slv):
            return self.bits == other.bits
        if isinstance(other, str):
            return self.bits == other
        if isinstance(other, int) and not isinstance(other, bool):
            try:
                return int(self) == other
            except ValueError:
                return False
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.bits)

    def __repr__(self) -> str:
        return f"Slv({self.bits!r})"

    def __str__(self) -> str:
        return self.bits


def percent_encode(text: str) -> str:
    """Escape ``%``, space, CR, LF, and every char outside ASCII 0x21..0x7E.

    Each escaped byte is Latin-1 ``%XX`` (upper hex).
    """
    if not isinstance(text, str):
        raise ProtocolError(f"string expected, got {type(text).__name__}")
    try:
        raw = text.encode("latin-1")
    except UnicodeEncodeError as exc:
        raise ProtocolError(f"string is not Latin-1: {text!r}") from exc
    out: list[str] = []
    for byte, ch in zip(raw, text):
        if ch == "%" or byte < 0x21 or byte > 0x7E:
            out.append(f"%{byte:02X}")
        else:
            out.append(ch)
    return "".join(out)


def percent_decode(text: str) -> str:
    out = bytearray()
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "%":
            hexv = text[i + 1 : i + 3]
            if len(hexv) < 2 or any(c not in "0123456789ABCDEFabcdef" for c in hexv):
                raise ProtocolError(f"bad percent escape in {text!r}")
            out.append(int(hexv, 16))
            i += 3
        else:
            out.append(ord(text[i]) & 0xFF)
            i += 1
    return out.decode("latin-1")


def format_real(value: float) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProtocolError(f"real expected, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ProtocolError(f"real is not finite: {value!r}")
    return "%.17e" % number


def _numpy_pair(value: Any) -> tuple[str, Any] | None:
    try:
        import numpy as np
    except ImportError:
        return None
    if isinstance(value, np.ndarray):
        kind = value.dtype.kind
        if kind in "iu":
            return "i", [int(x) for x in value.tolist()]
        if kind == "f":
            return "f", [float(x) for x in value.tolist()]
        if kind == "b":
            return "i", [int(x) for x in value.tolist()]
        raise ProtocolError(f"unsupported numpy dtype {value.dtype}")
    if isinstance(value, np.generic):
        return "s", value.item()
    return None


def encode_token(value: Any) -> str:
    """Encode one Python value as a wire token."""
    if value is None:
        return "n:"
    if isinstance(value, bool):
        return "i:1" if value else "i:0"
    if isinstance(value, Slv):
        if any(c not in "01" for c in value.bits):
            return "b:" + value.bits
        return f"x:{value.hex}/{value.width}"
    if isinstance(value, int):
        return f"i:{value}"
    if isinstance(value, float):
        return "r:" + format_real(value)
    if isinstance(value, str):
        return "s:" + percent_encode(value)
    np_pair = _numpy_pair(value)
    if np_pair is not None:
        kind, item = np_pair
        if kind == "s":
            return encode_token(item)
        value = item
        if kind == "f":
            return "rv:" + ",".join(format_real(float(x)) for x in value)
        return "iv:" + ",".join(str(int(x)) for x in value)
    if isinstance(value, (list, tuple)):
        return _encode_seq(list(value))
    raise ProtocolError(f"cannot encode {type(value).__name__}")


def _encode_seq(items: list[Any]) -> str:
    if not items:
        return "iv:"
    flat: list[Any] = []
    for item in items:
        np_pair = _numpy_pair(item)
        flat.append(np_pair[1] if np_pair and np_pair[0] == "s" else item)
    kinds = set()
    for item in flat:
        if isinstance(item, bool) or isinstance(item, int):
            kinds.add("i")
        elif isinstance(item, float):
            kinds.add("f")
        else:
            raise ProtocolError(f"vector element {item!r} is not int or float")
    if kinds == {"i"}:
        return "iv:" + ",".join(str(int(x)) for x in flat)
    return "rv:" + ",".join(format_real(float(x)) for x in flat)


def decode_token(token: str) -> Any:
    """Decode one wire token into int, float, list, Slv, str, or None."""
    if not isinstance(token, str) or ":" not in token:
        raise ProtocolError(f"bad token {token!r}")
    tag, rest = token.split(":", 1)
    try:
        if tag == "i":
            return int(rest, 10)
        if tag == "r":
            value = float(rest)
            if not math.isfinite(value):
                raise ProtocolError(f"real is not finite: {token}")
            return value
        if tag == "iv":
            if rest == "":
                return []
            return [int(part, 10) for part in rest.split(",")]
        if tag == "rv":
            if rest == "":
                return []
            out = []
            for part in rest.split(","):
                value = float(part)
                if not math.isfinite(value):
                    raise ProtocolError(f"real is not finite: {token}")
                out.append(value)
            return out
        if tag == "b":
            return Slv(rest)
        if tag == "x":
            if "/" not in rest:
                raise ProtocolError(f"hex token needs width: {token}")
            digits, width_s = rest.split("/", 1)
            return Slv.from_hex(digits, int(width_s, 10))
        if tag == "s":
            return percent_decode(rest)
        if tag == "n":
            if rest != "":
                raise ProtocolError(f"none token must be bare n:: {token}")
            return None
    except ProtocolError:
        raise
    except (ValueError, IndexError) as exc:
        raise ProtocolError(f"bad token {token}: {exc}") from exc
    raise ProtocolError(f"unknown tag {tag!r}")


def format_request(seq: int, op: str, args: list[Any] | tuple[Any, ...]) -> str:
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        raise ProtocolError(f"seq must be a positive int, got {seq!r}")
    if not isinstance(op, str) or not _OP_RE.fullmatch(op):
        raise ProtocolError(f"bad op {op!r}")
    parts = [str(seq), op, *[encode_token(a) for a in args]]
    return " ".join(parts)


def parse_request(line: str) -> tuple[int, str, list[Any]]:
    """Return ``(seq, op, args)``. Argument decode errors name the 1-based index."""
    text = line.strip("\r\n")
    if text.endswith("\r"):
        text = text[:-1]
    if not text or text != text.strip(" \t") or "\t" in text:
        # single spaces only; leading/trailing space is a broken frame
        if not text.strip():
            raise ProtocolError("empty request")
    parts = text.split(" ")
    if any(p == "" for p in parts):
        raise ProtocolError(f"malformed request: {text!r}")
    try:
        seq = int(parts[0], 10)
    except ValueError as exc:
        raise ProtocolError(f"bad seq {parts[0]!r}") from exc
    if seq < 1 or len(parts) < 2:
        raise ProtocolError(f"malformed request: {text!r}")
    op = parts[1]
    if not _OP_RE.fullmatch(op):
        raise ProtocolError(f"bad op {op!r}")
    args: list[Any] = []
    for index, token in enumerate(parts[2:], start=1):
        try:
            args.append(decode_token(token))
        except ProtocolError as exc:
            raise ProtocolError(f"bad argument {index}: {exc}") from exc
    return seq, op, args


def format_response(seq: int, payload: Any = None, *, error: str | None = None) -> str:
    if not isinstance(seq, int) or isinstance(seq, bool):
        raise ProtocolError(f"bad seq {seq!r}")
    if error is not None:
        text = error.replace("\r", " ").replace("\n", " ")
        if not text:
            text = "error"
        return f"{seq} ERR {text}"
    return f"{seq} OK {encode_token(payload)}"


def parse_response(line: str) -> tuple[int, str, Any]:
    """Return ``(seq, 'OK'|'ERR', value or error text)``."""
    text = line.strip("\r\n")
    parts = text.split(" ")
    if len(parts) < 3 or any(p == "" for p in parts[:2]):
        raise ProtocolError(f"malformed response: {text!r}")
    try:
        seq = int(parts[0], 10)
    except ValueError as exc:
        raise ProtocolError(f"bad seq {parts[0]!r}") from exc
    kind = parts[1]
    if kind == "OK":
        if len(parts) != 3:
            raise ProtocolError(f"malformed response: {text!r}")
        return seq, "OK", decode_token(parts[2])
    if kind == "ERR":
        return seq, "ERR", " ".join(parts[2:])
    raise ProtocolError(f"malformed response: {text!r}")
