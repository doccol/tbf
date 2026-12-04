"""TBV1 int32 files and TBV2 bulk vectors.

TBV1, little-endian:
  magic b'TBV1', uint32 count, uint32 word_bits (=32),
  then `count` signed 32-bit two's-complement words.

TBV2, little-endian:
  magic b'TBV2', uint16 dtype, uint16 flags, uint32 count, then the elements.
  dtype: 1=i8, 2=i16, 3=i32, 4=f64. flags bit 0 means a frame table follows
  the elements (uint32 nframes, then that many uint32 lengths). The lengths
  sum to count.

`write_bv` uses numpy ``tofile`` when numpy imports, and ``struct`` otherwise.
`python3 tbf_vec.py dump <file>` prints a short header and the first 16 values.
"""

import struct
import sys

_MAGIC = b"TBV1"
_HDR = struct.Struct("<4sII")
_WORD = struct.Struct("<i")

_TBV2 = b"TBV2"
_TBV2_HDR = struct.Struct("<4sHHI")
DTYPE_CODE = {"i8": 1, "i16": 2, "i32": 3, "f64": 4}
CODE_DTYPE = {1: "i8", 2: "i16", 3: "i32", 4: "f64"}
_STRUCT_FMT = {1: "<b", 2: "<h", 3: "<i", 4: "<d"}
_NUMPY_DTYPE = {1: "<i1", 2: "<i2", 3: "<i4", 4: "<f8"}
_ELEM_SIZE = {1: 1, 2: 2, 3: 4, 4: 8}


def write_i32(path, values):
    words = [int(v) for v in values]
    with open(path, "wb") as fh:
        fh.write(_HDR.pack(_MAGIC, len(words), 32))
        for v in words:
            fh.write(_WORD.pack(v))


def read_i32(path):
    with open(path, "rb") as fh:
        blob = fh.read()
    if len(blob) < _HDR.size:
        raise ValueError("short header: %s" % path)
    magic, count, bits = _HDR.unpack_from(blob, 0)
    if magic != _MAGIC:
        raise ValueError("bad magic: %s" % path)
    if bits != 32:
        raise ValueError("word_bits is not 32: %s" % path)
    need = _HDR.size + count * _WORD.size
    if len(blob) < need:
        raise ValueError("short body: %s" % path)
    out = []
    off = _HDR.size
    for _ in range(count):
        out.append(_WORD.unpack_from(blob, off)[0])
        off += _WORD.size
    return out


def _dtype_code(dtype):
    if isinstance(dtype, str):
        key = dtype.strip().lower()
        if key not in DTYPE_CODE:
            raise ValueError("unknown dtype %r" % dtype)
        return DTYPE_CODE[key]
    code = int(dtype)
    if code not in CODE_DTYPE:
        raise ValueError("unknown dtype %r" % dtype)
    return code


def _numpy():
    try:
        import numpy as np
    except ImportError:
        return None
    return np


def encode_bv(values, dtype, frames=None, engine="auto"):
    """Return the TBV2 bytes for `values`.

    `engine` is ``auto`` (numpy when importable), ``numpy``, or ``struct``.
    """
    code = _dtype_code(dtype)
    words = list(values)
    if frames is None:
        flags = 0
        frame_list = None
    else:
        flags = 1
        frame_list = [int(n) for n in frames]
        if sum(frame_list) != len(words):
            raise ValueError("frame lengths do not sum to count")
    use_numpy = engine == "numpy" or (engine == "auto" and _numpy() is not None)
    if engine == "struct":
        use_numpy = False
    if engine not in ("auto", "numpy", "struct"):
        raise ValueError("unknown engine %r" % engine)
    if use_numpy and _numpy() is None:
        raise RuntimeError("numpy is not importable")
    header = _TBV2_HDR.pack(_TBV2, code, flags, len(words))
    if use_numpy:
        import os
        import tempfile
        np = _numpy()
        arr = np.asarray(words, dtype=_NUMPY_DTYPE[code])
        fd, name = tempfile.mkstemp(prefix="tbv2-")
        os.close(fd)
        try:
            with open(name, "wb") as fh:
                fh.write(header)
                arr.tofile(fh)
                if frame_list is not None:
                    fh.write(struct.pack("<I", len(frame_list)))
                    for n in frame_list:
                        fh.write(struct.pack("<I", n))
            with open(name, "rb") as fh:
                return fh.read()
        finally:
            os.remove(name)
    out = bytearray(header)
    packer = struct.Struct(_STRUCT_FMT[code])
    for v in words:
        out.extend(packer.pack(v))
    if frame_list is not None:
        out.extend(struct.pack("<I", len(frame_list)))
        for n in frame_list:
            out.extend(struct.pack("<I", n))
    return bytes(out)


def write_bv(path, values, dtype, frames=None, engine="auto"):
    blob = encode_bv(values, dtype, frames=frames, engine=engine)
    with open(path, "wb") as fh:
        fh.write(blob)


def read_bv(path):
    """Return ``(values, frames)``. `frames` is ``None`` when the flag is clear."""
    with open(path, "rb") as fh:
        blob = fh.read()
    if len(blob) < _TBV2_HDR.size:
        raise ValueError("short header: %s" % path)
    magic, code, flags, count = _TBV2_HDR.unpack_from(blob, 0)
    if magic != _TBV2:
        raise ValueError("bad magic: %s" % path)
    if code not in CODE_DTYPE:
        raise ValueError("bad dtype: %s" % path)
    size = _ELEM_SIZE[code]
    need = _TBV2_HDR.size + count * size
    if len(blob) < need:
        raise ValueError("short body: %s" % path)
    np = _numpy()
    if np is not None:
        with open(path, "rb") as fh:
            fh.seek(_TBV2_HDR.size)
            arr = np.fromfile(fh, dtype=_NUMPY_DTYPE[code], count=count)
        values = arr.tolist()
    else:
        raw = blob[_TBV2_HDR.size:need]
        packer = struct.Struct(_STRUCT_FMT[code])
        values = []
        off = 0
        for _ in range(count):
            values.append(packer.unpack_from(raw, off)[0])
            off += packer.size
    frames = None
    if flags & 1:
        off = need
        if len(blob) < off + 4:
            raise ValueError("short frame table: %s" % path)
        (nframes,) = struct.unpack_from("<I", blob, off)
        off += 4
        if len(blob) < off + 4 * nframes:
            raise ValueError("short frame table: %s" % path)
        frames = []
        for _ in range(nframes):
            (n,) = struct.unpack_from("<I", blob, off)
            frames.append(n)
            off += 4
        if sum(frames) != count:
            raise ValueError("frame lengths do not sum to count: %s" % path)
    return values, frames


def _dump(path):
    with open(path, "rb") as fh:
        magic = fh.read(4)
    if magic == _TBV2:
        values, frames = read_bv(path)
        with open(path, "rb") as fh:
            _magic, code, flags, count = _TBV2_HDR.unpack(fh.read(_TBV2_HDR.size))
        print(
            "TBV2 dtype=%s count=%d framed=%d"
            % (CODE_DTYPE.get(code, str(code)), count, flags & 1)
        )
        if frames is not None:
            print("frames %s" % " ".join(str(n) for n in frames))
        head = values[:16]
        print(" ".join(repr(v) if isinstance(v, float) else str(v) for v in head))
        return
    words = read_i32(path)
    print("count=%d" % len(words))
    head = words[:16]
    print(" ".join(str(v) for v in head))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "dump":
        _dump(sys.argv[2])
    else:
        sys.stderr.write("usage: tbf_vec.py dump <file>\n")
        sys.exit(2)
