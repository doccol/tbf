"""Declarative packet codecs (pure Python, no dependencies).

Define a packet as an ordered ``layout`` of fields, then ``pack`` / ``unpack`` /
``pretty``. Integer fields wider than 8 bits follow the packet ``endian``.
Computed fields (``length``, ``crc16``, ``crc32``, ``ip_checksum``) are filled
on pack and read back on unpack. ``pack(bad_crc=True)`` corrupts every CRC and
IP-checksum field; ``pack(override_<name>=value)`` replaces a field after it
is computed.
"""

from __future__ import annotations

from typing import Any, Mapping


def crc16(data: bytes, variant: str = "ccitt-false") -> int:
    """CRC-16. ``ccitt-false`` is CRC-16/CCITT-FALSE; ``modbus`` is CRC-16/MODBUS."""
    if variant in ("ccitt-false", "ccitt_false", "ccitt"):
        crc = 0xFFFF
        for byte in data:
            crc ^= byte << 8
            for _ in range(8):
                if crc & 0x8000:
                    crc = ((crc << 1) ^ 0x1021) & 0xFFFF
                else:
                    crc = (crc << 1) & 0xFFFF
        return crc
    if variant == "modbus":
        crc = 0xFFFF
        for byte in data:
            crc ^= byte
            for _ in range(8):
                if crc & 1:
                    crc = (crc >> 1) ^ 0xA001
                else:
                    crc >>= 1
        return crc & 0xFFFF
    raise ValueError(f"unknown crc16 variant {variant!r}")


def crc32(data: bytes) -> int:
    """CRC-32/ISO-HDLC (poly 0x04C11DB7, reflected, init/xorout 0xFFFFFFFF)."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xEDB88320
            else:
                crc >>= 1
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def ip_checksum(data: bytes) -> int:
    """Internet checksum (RFC 1071) over ``data`` as big-endian 16-bit words."""
    acc = 0
    view = data
    if len(view) % 2:
        view = view + b"\x00"
    for i in range(0, len(view), 2):
        acc += (view[i] << 8) | view[i + 1]
    while acc >> 16:
        acc = (acc & 0xFFFF) + (acc >> 16)
    return (~acc) & 0xFFFF


class Field:
    """One layout entry. Build with :func:`uint`, :func:`bytes_`, :func:`length`,
    :func:`crc16_field`, :func:`crc32_field`, or :func:`ip_checksum_field`.
    """

    def __init__(
        self,
        name: str,
        kind: str,
        *,
        bits: int = 0,
        size: int | str | None = None,
        variant: str = "ccitt-false",
        of: str | None = None,
        default: Any = None,
    ) -> None:
        self.name = name
        self.kind = kind
        self.bits = bits
        self.size = size
        self.variant = variant
        self.of = of
        self.default = default

    @property
    def computed(self) -> bool:
        return self.kind in ("length", "crc16", "crc32", "ip_checksum")


def uint(name: str, bits: int, default: int | None = None) -> Field:
    """Unsigned integer of ``bits`` (1..64)."""
    if bits < 1 or bits > 64:
        raise ValueError(f"{name}: bits must be 1..64")
    return Field(name, "uint", bits=bits, default=default)


def bytes_(name: str, size: int | str) -> Field:
    """Byte string. ``size`` is a fixed length or the name of an earlier integer field."""
    return Field(name, "bytes", size=size)


def length(name: str, bits: int, *, of: str | None = None) -> Field:
    """Auto-filled length. ``of=None`` is the whole packet in bytes; otherwise
    the byte length of the named field.
    """
    return Field(name, "length", bits=bits, of=of)


def crc16_field(name: str, variant: str = "ccitt-false") -> Field:
    """CRC-16 over every byte packed before this field."""
    return Field(name, "crc16", bits=16, variant=variant)


def crc32_field(name: str) -> Field:
    """CRC-32 over every byte packed before this field."""
    return Field(name, "crc32", bits=32)


def ip_checksum_field(name: str) -> Field:
    """IP checksum over every byte packed before this field."""
    return Field(name, "ip_checksum", bits=16)


class Packet:
    """Bit/byte struct. Subclass and set ``layout`` and optional ``endian``."""

    layout: tuple[Field, ...] = ()
    endian: str = "big"

    def __init__(self, **values: Any) -> None:
        unknown = set(values) - {f.name for f in self.layout}
        if unknown:
            raise TypeError(f"unknown field(s): {', '.join(sorted(unknown))}")
        self._values: dict[str, Any] = dict(values)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name not in {f.name for f in type(self).layout}:
            raise AttributeError(name)
        if name not in self._values:
            raise AttributeError(name)
        return self._values[name]

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ("_values", "layout", "endian") or name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        if name in {f.name for f in type(self).layout}:
            self._values[name] = value
            return
        object.__setattr__(self, name, value)

    def _get(self, field: Field, values: Mapping[str, Any]) -> Any:
        if field.name in values:
            return values[field.name]
        if field.default is not None:
            return field.default
        raise ValueError(f"{type(self).__name__}: missing field {field.name}")

    def pack(self, *, bad_crc: bool = False, **overrides: Any) -> bytes:
        """Serialize. Keyword ``override_<field>`` replaces that field after compute."""
        hooked: dict[str, Any] = {}
        extra: dict[str, Any] = {}
        for key, value in overrides.items():
            if key.startswith("override_"):
                hooked[key[len("override_"):]] = value
            else:
                extra[key] = value
        if extra:
            raise TypeError(f"unexpected pack argument(s): {', '.join(sorted(extra))}")
        values: dict[str, Any] = dict(self._values)
        for field in self.layout:
            if field.name in hooked and not field.computed:
                values[field.name] = hooked[field.name]
        self._fill_lengths(values)
        blob = bytearray()
        for field in self.layout:
            if field.kind in ("crc16", "crc32", "ip_checksum"):
                raw = self._digest(field, bytes(blob))
                if bad_crc:
                    width = 0xFFFF if field.bits == 16 else 0xFFFFFFFF
                    raw ^= width
                if field.name in hooked:
                    raw = int(hooked[field.name])
                values[field.name] = raw & ((1 << field.bits) - 1)
                blob += _emit_uint(values[field.name], field.bits, self.endian)
            elif field.kind == "length":
                blob += _emit_uint(int(values[field.name]), field.bits, self.endian)
            elif field.kind == "uint":
                blob += _emit_uint(int(self._get(field, values)), field.bits, self.endian)
            elif field.kind == "bytes":
                raw_b = self._as_bytes(field, values)
                blob += raw_b
            else:
                raise ValueError(field.kind)
        self._values.update(values)
        return bytes(blob)

    def _fill_lengths(self, values: dict[str, Any]) -> None:
        sizes: dict[str, int] = {}
        for field in self.layout:
            if field.kind == "bytes":
                sizes[field.name] = len(self._as_bytes(field, values))
            elif field.kind == "uint":
                sizes[field.name] = (field.bits + 7) // 8
            elif field.kind in ("crc16", "crc32", "ip_checksum", "length"):
                sizes[field.name] = (field.bits + 7) // 8
        total = sum(sizes.values())
        for field in self.layout:
            if field.kind != "length":
                continue
            if field.of is None:
                values[field.name] = total
            else:
                if field.of not in sizes:
                    raise ValueError(f"length {field.name} refers to unknown {field.of}")
                values[field.name] = sizes[field.of]

    def _as_bytes(self, field: Field, values: Mapping[str, Any]) -> bytes:
        raw = self._get(field, values)
        if isinstance(raw, str):
            raw = raw.encode()
        data = bytes(raw)
        size = field.size
        if isinstance(size, int):
            if len(data) != size:
                raise ValueError(f"{field.name}: expected {size} bytes, got {len(data)}")
            return data
        if isinstance(size, str):
            if size in values and len(data) != int(values[size]):
                raise ValueError(
                    f"{field.name}: expected {int(values[size])} bytes, got {len(data)}"
                )
            return data
        raise ValueError(f"{field.name}: bad size")

    def _digest(self, field: Field, prefix: bytes) -> int:
        if field.kind == "crc16":
            return crc16(prefix, field.variant)
        if field.kind == "crc32":
            return crc32(prefix)
        if field.kind == "ip_checksum":
            return ip_checksum(prefix)
        raise ValueError(field.kind)

    @classmethod
    def unpack(cls, data: bytes) -> Packet:
        """Parse ``data``. Raises ``ValueError`` when the buffer is truncated or has trailing junk."""
        buf = bytes(data)
        pos = 0
        values: dict[str, Any] = {}
        for field in cls.layout:
            if field.kind in ("uint", "length", "crc16", "crc32", "ip_checksum"):
                nbytes = (field.bits + 7) // 8
                if field.bits % 8 != 0:
                    raise ValueError(f"{field.name}: unpack supports byte-aligned fields")
                if pos + nbytes > len(buf):
                    raise ValueError(f"{cls.__name__}: truncated at {field.name}")
                values[field.name] = _read_uint(buf[pos:pos + nbytes], field.bits, cls.endian)
                pos += nbytes
            elif field.kind == "bytes":
                if isinstance(field.size, int):
                    n = field.size
                else:
                    if field.size not in values:
                        raise ValueError(f"{field.name}: missing length {field.size}")
                    n = int(values[field.size])
                if n < 0 or pos + n > len(buf):
                    raise ValueError(f"{cls.__name__}: truncated at {field.name}")
                values[field.name] = buf[pos:pos + n]
                pos += n
            else:
                raise ValueError(field.kind)
        if pos != len(buf):
            raise ValueError(f"{cls.__name__}: {len(buf) - pos} trailing byte(s)")
        return cls(**values)

    def pretty(self) -> str:
        """One line: ``Name(field=0x.. ...)``. Byte fields are hex without a prefix."""
        parts: list[str] = []
        for field in self.layout:
            if field.name not in self._values:
                continue
            val = self._values[field.name]
            if field.kind == "bytes":
                parts.append(f"{field.name}={bytes(val).hex()}")
            else:
                parts.append(f"{field.name}=0x{int(val):x}")
        return f"{type(self).__name__}(" + " ".join(parts) + ")"


def _emit_uint(value: int, bits: int, endian: str) -> bytes:
    if bits % 8 != 0:
        raise ValueError("pack supports byte-aligned fields only")
    nbytes = bits // 8
    if value < 0 or value >= 1 << bits:
        raise ValueError(f"value {value} does not fit in {bits} bits")
    return value.to_bytes(nbytes, byteorder="little" if endian == "little" else "big")


def _read_uint(chunk: bytes, bits: int, endian: str) -> int:
    return int.from_bytes(chunk, byteorder="little" if endian == "little" else "big")


__all__ = [
    "Field",
    "Packet",
    "bytes_",
    "crc16",
    "crc16_field",
    "crc32",
    "crc32_field",
    "ip_checksum",
    "ip_checksum_field",
    "length",
    "uint",
]
