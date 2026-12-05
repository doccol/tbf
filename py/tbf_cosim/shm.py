"""Python client for the tbf_abi_v1 shared-memory layout.

Attaches to the same POSIX / Windows mapping that fork NVC creates in
``tbf_shm_attach``, can serve RPC requests, and can read or write blob
slots (including a zero-copy ``memoryview`` into the arena). Uses
``multiprocessing.shared_memory`` and ``numpy.frombuffer`` when numpy
is available.

See ``docs/reference/TBF_ABI.md`` for the on-wire layout.
"""

from __future__ import annotations

import ctypes
import os
import struct
import time
from multiprocessing import shared_memory
from typing import Optional

TBF_MAGIC = 0x31464254
TBF_VERSION = 1
TBF_LAYOUT = 1
HDR_SIZE = 256
SLOT_HDR_SIZE = 128
GLOBAL_FMT = "<IIIIQQII"  # 40 bytes
COV_HDR_OFF = 40
COV_HDR_FMT = "<IIII"  # cov_n, cov_off, cov_snap_off, cov_gen
SLOT_FMT = "<16I"  # 64 bytes
BLOB_ENT_FMT = "<II"

# Fork NVC auto-attaches to this name when a rig does not call tbf_hal_attach.
DEFAULT_HAL_SHM_NAME = "tbf_hal"

# Linux futex (shared, not PRIVATE) for cross-process waits.
def _sys_futex_nr():
    if os.name != "posix":
        return None
    machine = os.uname().machine
    if machine == "x86_64":
        return 202
    if machine in ("aarch64", "arm64"):
        return 98
    return None


SYS_FUTEX = _sys_futex_nr()
FUTEX_WAIT = 0
FUTEX_WAKE = 1

_libc = None


def _get_libc():
    global _libc
    if _libc is None and os.name == "posix":
        _libc = ctypes.CDLL("libc.so.6", use_errno=True)
    return _libc


def _spin_budget_s() -> float:
    """Seconds to busy-spin before WaitOnAddress/futex. Override with TBF_SPIN_S."""
    raw = os.environ.get("TBF_SPIN_S", "0.002")
    try:
        v = float(raw)
    except ValueError:
        v = 0.002
    return max(0.0, min(v, 1.0))


def _os_name(name: str) -> str:
    """Map a VHDL/user shm name to the OS object name used by tbf_shm_attach."""
    body = name.lstrip("/")
    if os.name == "nt":
        if body.startswith("Local\\") or body.startswith("Global\\"):
            return body
        return "Local\\" + body
    return body


def _event_name(os_name: str, slot: int | None, kind: str) -> str:
    """Windows event name: Local\\<body>.ready or Local\\<body>.s<slot>.req/.rsp."""
    body = os_name
    if body.startswith("Local\\"):
        body = body[6:]
    elif body.startswith("Global\\"):
        body = body[7:]
    body = body.lstrip("/")
    if kind == "ready":
        return f"Local\\{body}.ready"
    return f"Local\\{body}.s{slot}.{kind}"


_k32 = None


def _kernel32():
    global _k32
    if _k32 is None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        k32.CreateEventA.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_char_p,
        ]
        k32.CreateEventA.restype = ctypes.c_void_p
        k32.SetEvent.argtypes = [ctypes.c_void_p]
        k32.SetEvent.restype = ctypes.c_int
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.WaitForSingleObject.restype = ctypes.c_uint32
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int
        _k32 = k32
    return _k32


def _open_event(name: str, manual: bool):
    h = _kernel32().CreateEventA(None, 1 if manual else 0, 0, name.encode("ascii"))
    if not h:
        raise OSError(f"CreateEventA failed for {name!r}")
    return h


def _spin_then_wait(mv: memoryview, off: int, expect_fn, timeout_s: float, ev=None) -> bool:

    """Wait until expect_fn(current_u32) is true on the word at off."""
    t0 = time.monotonic()
    budget = _spin_budget_s()
    # Read from the full memoryview (a 4-byte slice can be a snapshot
    # on Windows). Check the clock every 64 iterations.
    iters = 0
    while True:
        val = struct.unpack_from("<I", mv, off)[0]
        if expect_fn(val):
            return True
        iters += 1
        if (iters & 63) == 0 and (time.monotonic() - t0) >= budget:
            break
    while True:
        val = struct.unpack_from("<I", mv, off)[0]
        if expect_fn(val):
            return True
        if time.monotonic() - t0 >= timeout_s:
            return False
        left = timeout_s - (time.monotonic() - t0)
        if left <= 0:
            return False
        if os.name == "nt" and ev is not None:
            # Named auto-reset event (cross-process). Wait the remaining time.
            _kernel32().WaitForSingleObject(
                ev, ctypes.c_uint32(max(1, int(left * 1000)))
            )
        else:
            _futex_wait(mv, off, val, left)
    return False


def _word_addr(mv: memoryview, off: int) -> int:
    """Address of a u32 in the underlying shared-memory buffer (not a copy)."""
    base = (ctypes.c_uint8 * mv.nbytes).from_buffer(mv)
    return ctypes.addressof(base) + off


class _TimeSpec(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_nsec", ctypes.c_long)]


def _futex_wait(mv: memoryview, off: int, expect: int, timeout_s: float) -> None:
    if os.name == "nt":
        _wait_on_address(mv, off, expect, timeout_s)
        return
    libc = _get_libc()
    if libc is None or SYS_FUTEX is None:
        time.sleep(min(0.00005, timeout_s))
        return
    nsec = max(0, int(timeout_s * 1e9))
    ts = _TimeSpec(nsec // 1_000_000_000, nsec % 1_000_000_000)
    libc.syscall(
        ctypes.c_long(SYS_FUTEX),
        ctypes.c_void_p(_word_addr(mv, off)),
        ctypes.c_int(FUTEX_WAIT),
        ctypes.c_int(expect),
        ctypes.byref(ts),
        ctypes.c_void_p(0),
        ctypes.c_int(0),
    )


def _futex_wake(mv: memoryview, off: int) -> None:
    if os.name == "nt":
        _wake_by_address(mv, off)
        return
    libc = _get_libc()
    if libc is None or SYS_FUTEX is None:
        return
    libc.syscall(
        ctypes.c_long(SYS_FUTEX),
        ctypes.c_void_p(_word_addr(mv, off)),
        ctypes.c_int(FUTEX_WAKE),
        ctypes.c_int(1),
        ctypes.c_void_p(0),
        ctypes.c_void_p(0),
        ctypes.c_int(0),
    )


_synch = None


def _synch_dll():
    """WaitOnAddress lives in KernelBase, not kernel32, on current Windows."""
    global _synch
    if _synch is not None:
        return _synch
    last = None
    for name in ("api-ms-win-core-synch-l1-2-0", "kernelbase"):
        try:
            dll = ctypes.WinDLL(name, use_last_error=True)  # type: ignore[attr-defined]
            # BOOL WaitOnAddress(volatile VOID*, PVOID, SIZE_T, DWORD)
            # Without argtypes, ctypes passes SIZE_T as a 32-bit int on
            # Win64 and the wait returns immediately (RPC then times out).
            dll.WaitOnAddress.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_size_t,
                ctypes.c_uint32,
            ]
            dll.WaitOnAddress.restype = ctypes.c_int
            dll.WakeByAddressSingle.argtypes = [ctypes.c_void_p]
            dll.WakeByAddressSingle.restype = None
            dll.WaitOnAddress
            dll.WakeByAddressSingle
            _synch = dll
            return _synch
        except (AttributeError, OSError, ValueError) as exc:
            last = exc
    raise OSError(
        "WaitOnAddress not found in KernelBase / api-ms-win-core-synch-l1-2-0"
    ) from last


def _wait_on_address(mv: memoryview, off: int, expect: int, timeout_s: float) -> None:
    dll = _synch_dll()
    addr = _word_addr(mv, off)
    cmp = ctypes.c_uint32(expect)
    dll.WaitOnAddress(
        ctypes.c_void_p(addr),
        ctypes.byref(cmp),
        ctypes.c_size_t(4),
        ctypes.c_uint32(max(1, int(timeout_s * 1000))),
    )


def _wake_by_address(mv: memoryview, off: int) -> None:
    dll = _synch_dll()
    addr = _word_addr(mv, off)
    dll.WakeByAddressSingle(ctypes.c_void_p(addr))



def _forget_existing_shm(os_name: str) -> None:
    """Stop the resource tracker unlinking a mapping this process did not create."""
    try:
        from multiprocessing import resource_tracker
    except Exception:
        return
    names = [os_name]
    if os_name.startswith("/"):
        names.append(os_name.lstrip("/"))
    else:
        names.append("/" + os_name)
    for name in names:
        try:
            resource_tracker.unregister(name, "shared_memory")
        except Exception:
            pass


class TbfShm:
    """Attach to (or create) a tbf_abi_v1 shared-memory mapping."""

    def __init__(
        self,
        name: str,
        slot: int = 0,
        *,
        create: bool = False,
        size: int = 16 * 1024 * 1024,
        nslots: int = 8,
        timeout_s: float = 30.0,
    ) -> None:
        self.name = _os_name(name)
        self.slot = slot
        self.timeout_s = timeout_s
        self._shm: Optional[shared_memory.SharedMemory] = None
        self._mv: Optional[memoryview] = None
        self._created = False

        try:
            self._shm = shared_memory.SharedMemory(name=self.name, create=False)
        except FileNotFoundError:
            if not create:
                raise
            self._shm = shared_memory.SharedMemory(
                name=self.name, create=True, size=size
            )
            self._created = True

        self._mv = memoryview(self._shm.buf)
        if not self._created:
            _forget_existing_shm(self._shm.name or self.name)
        self._ev_ready = self._ev_req = self._ev_rsp = None
        if os.name == "nt":
            self._ev_ready = _open_event(_event_name(self.name, None, "ready"), True)
            self._ev_req = _open_event(_event_name(self.name, slot, "req"), False)
            self._ev_rsp = _open_event(_event_name(self.name, slot, "rsp"), False)
        if self._created:
            self._init_mapping(size, nslots)
            if self._ev_ready is not None:
                _kernel32().SetEvent(self._ev_ready)
        else:
            if not _spin_then_wait(
                self._mv, 0, lambda v: v == TBF_MAGIC, timeout_s, ev=self._ev_ready
            ):
                raise TimeoutError("timed out waiting for tbf shm magic")
            self._read_global()
        self._bind_slot(slot)

    def _init_mapping(self, size: int, nslots: int) -> None:
        assert self._mv is not None
        nslots = max(1, min(8, nslots))
        stride = (size - HDR_SIZE) // nslots
        stride &= ~63
        # zero the header then fill fields; magic last
        self._mv[:HDR_SIZE] = b"\x00" * HDR_SIZE
        struct.pack_into(
            GLOBAL_FMT,
            self._mv,
            0,
            0,  # magic later
            TBF_VERSION,
            TBF_LAYOUT,
            nslots,
            0x7,  # SHM|BLOB|WALL
            size,
            stride,
            0,
        )
        for i in range(nslots):
            self._init_slot(i, stride)
        struct.pack_into("<I", self._mv, 0, TBF_MAGIC)
        self._nslots = nslots
        self._stride = stride
        self._total = size

    def _init_slot(self, idx: int, stride: int) -> None:
        assert self._mv is not None
        base = HDR_SIZE + idx * stride
        req_off = SLOT_HDR_SIZE
        req_cap = 256 * 1024
        rsp_off = req_off + req_cap
        rsp_cap = 256 * 1024
        table_off = rsp_off + rsp_cap
        table_count = 4096
        arena_off = (table_off + table_count * 8 + 7) & ~7
        arena_size = max(0, stride - arena_off)
        # zero slot header
        self._mv[base : base + SLOT_HDR_SIZE] = b"\x00" * SLOT_HDR_SIZE
        struct.pack_into(
            SLOT_FMT,
            self._mv,
            base,
            idx,
            0,
            0,
            0,
            0,
            0,
            req_off,
            req_cap,
            rsp_off,
            rsp_cap,
            table_off,
            table_count,
            arena_off,
            arena_size,
            0,
            0,
        )

    def _read_global(self) -> None:
        assert self._mv is not None
        magic, ver, layout, nslots, caps, total, stride, _ = struct.unpack_from(
            GLOBAL_FMT, self._mv, 0
        )
        if magic != TBF_MAGIC or ver != TBF_VERSION or layout != TBF_LAYOUT:
            raise RuntimeError(
                f"bad tbf shm header magic=0x{magic:x} ver={ver} layout={layout}"
            )
        self._nslots = nslots
        self._stride = stride
        self._total = total
        self._caps = caps

    def _bind_slot(self, slot: int) -> None:
        if slot < 0 or slot >= self._nslots:
            raise ValueError(f"slot {slot} out of range 0..{self._nslots-1}")
        self.slot = slot
        self._base = HDR_SIZE + slot * self._stride
        fields = struct.unpack_from(SLOT_FMT, self._mv, self._base)
        (
            self._slot_id,
            self._flags,
            _,
            _,
            _,
            _,
            self._req_off,
            self._req_cap,
            self._rsp_off,
            self._rsp_cap,
            self._table_off,
            self._table_count,
            self._arena_off,
            self._arena_size,
            self._bump,
            _,
        ) = fields

    def _u32(self, off: int) -> int:
        assert self._mv is not None
        return struct.unpack_from("<I", self._mv, off)[0]

    def _set_u32(self, off: int, val: int) -> None:
        assert self._mv is not None
        struct.pack_into("<I", self._mv, off, val)

    def reset_arenas(self) -> None:
        """Drop leftover blob allocations so a new simulator run starts empty.

        F1 has no shm free. The default mapping name ``tbf_hal`` is not
        unlinked when the simulator exits, so ``blob_bump`` otherwise grows
        across runs until ``tbf_blob_put`` returns ``TBF_HAL_ERR_NOSPACE``.
        """
        assert self._mv is not None
        for idx in range(self._nslots):
            base = HDR_SIZE + idx * self._stride
            table_off = self._u32(base + 40)
            table_count = self._u32(base + 44)
            start = base + table_off
            nbytes = table_count * 8
            if nbytes > 0:
                self._mv[start : start + nbytes] = b"\x00" * nbytes
            self._set_u32(base + 56, 0)
        self._bind_slot(self.slot)

    def exhaust_arena(self) -> None:
        """Set ``blob_bump`` to ``blob_arena_size`` on the bound slot (tests)."""
        self._set_u32(self._base + 56, self._arena_size)
        self._bump = self._arena_size


    def cov_header(self) -> tuple[int, int, int, int]:
        """Return (n, off, snap_off, gen) from the global header."""
        n, off, snap, gen = struct.unpack_from(COV_HDR_FMT, self._mv, COV_HDR_OFF)
        return n, off, snap, gen

    def cov_counts(self) -> list[int]:
        """Live int32 coverage counters published in this map."""
        n, off, _, _ = self.cov_header()
        if n <= 0 or off == 0:
            return []
        return list(struct.unpack_from("<" + "i" * n, self._mv, off))

    def cov_snapshot(self) -> list[int]:
        n, _, snap, _ = self.cov_header()
        if n <= 0 or snap == 0:
            return []
        return list(struct.unpack_from("<" + "i" * n, self._mv, snap))

    def cov_hit_bits(self) -> list[int]:
        return [1 if c > 0 else 0 for c in self.cov_counts()]

    def cov_bitmap_hash(self) -> int:
        """FNV-1a 64 of the hit bitmap, matching tbf_cov_delta."""
        counts = self.cov_counts()
        h = 1469598103934665603
        acc = 0
        bits = 0
        for c in counts:
            if c > 0:
                acc |= 1 << bits
            bits += 1
            if bits == 8:
                h ^= acc
                h = (h * 1099511628211) & 0xFFFFFFFFFFFFFFFF
                acc = 0
                bits = 0
        if bits:
            h ^= acc
            h = (h * 1099511628211) & 0xFFFFFFFFFFFFFFFF
        h ^= len(counts)
        h = (h * 1099511628211) & 0xFFFFFFFFFFFFFFFF
        return h

    def close(self, unlink: bool | None = None) -> None:
        if os.name == "nt":
            k32 = _kernel32()
            for attr in ("_ev_req", "_ev_rsp", "_ev_ready"):
                h = getattr(self, attr, None)
                if h:
                    k32.CloseHandle(h)
                    setattr(self, attr, None)
        if self._mv is not None:
            self._mv.release()
            self._mv = None
        if self._shm is not None:
            self._shm.close()
            # Default (unlink is None): unlink only if this process created the
            # mapping. An explicit False keeps a leftover object in place.
            should_unlink = self._created if unlink is None else unlink
            if should_unlink:
                try:
                    self._shm.unlink()
                except FileNotFoundError:
                    pass
            self._shm = None

    def __enter__(self) -> "TbfShm":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # --- RPC server (Python is the peer of tbf_shm_rpc) ---

    def wait_request(self, timeout_s: Optional[float] = None) -> bytes:
        assert self._mv is not None
        timeout = self.timeout_s if timeout_s is None else timeout_s
        req_seq_off = self._base + 8
        rsp_seq_off = self._base + 12
        # Wait until req_seq == rsp_seq + 1 (a request is pending).
        want_from = self._u32(rsp_seq_off) + 1
        if not _spin_then_wait(
            self._mv,
            req_seq_off,
            lambda v, w=want_from: v >= w,
            timeout,
            ev=getattr(self, "_ev_req", None),
        ):
            raise TimeoutError("timed out waiting for tbf RPC request")
        req_len = self._u32(self._base + 16)
        start = self._base + self._req_off
        return bytes(self._mv[start : start + req_len])

    def post_response(self, data: bytes) -> None:
        assert self._mv is not None
        if len(data) > self._rsp_cap:
            raise ValueError("response larger than rsp_cap")
        start = self._base + self._rsp_off
        if data:
            self._mv[start : start + len(data)] = data
        self._set_u32(self._base + 20, len(data))  # rsp_len
        req_seq = self._u32(self._base + 8)
        self._set_u32(self._base + 12, req_seq)  # rsp_seq
        if os.name == "nt" and getattr(self, "_ev_rsp", None) is not None:
            _kernel32().SetEvent(self._ev_rsp)
        else:
            _futex_wake(self._mv, self._base + 12)

    def serve_echo(self, ncalls: int, timeout_s: Optional[float] = None) -> None:
        for _ in range(ncalls):
            req = self.wait_request(timeout_s)
            self.post_response(req)

    # --- blobs ---

    def blob_view(self, blob_id: int) -> memoryview:
        assert self._mv is not None
        if blob_id < 0 or blob_id >= self._table_count:
            raise IndexError(blob_id)
        off, size = struct.unpack_from(
            BLOB_ENT_FMT, self._mv, self._base + self._table_off + blob_id * 8
        )
        if size == 0:
            raise KeyError(blob_id)
        start = self._base + off
        return self._mv[start : start + size]

    def read_f64(self, blob_id: int):
        view = self.blob_view(blob_id)
        n = len(view) // 8
        try:
            import numpy as np
            return np.frombuffer(view, dtype="<f8", count=n).copy()
        except ImportError:
            return list(struct.unpack_from(f"<{n}d", view, 0))

    def read_i32(self, blob_id: int):
        view = self.blob_view(blob_id)
        n = len(view) // 4
        try:
            import numpy as np
            return np.frombuffer(view, dtype="<i4", count=n).copy()
        except ImportError:
            return list(struct.unpack_from(f"<{n}i", view, 0))

    def read_u8(self, blob_id: int) -> bytes:
        return bytes(self.blob_view(blob_id))

    def _blob_alloc(self, blob_id: int, size: int) -> int:
        """Return an offset from the slot base for ``size`` bytes."""
        if blob_id < 1 or blob_id >= self._table_count:
            raise IndexError(blob_id)
        table = self._base + self._table_off + blob_id * 8
        off, old_size = struct.unpack_from(BLOB_ENT_FMT, self._mv, table)
        if old_size >= size and off != 0:
            return off
        bump = self._u32(self._base + 56)
        aligned = (bump + 7) & ~7
        if aligned + size > self._arena_size:
            raise MemoryError(
                f"tbf shm arena full: need {size} bytes, {self._arena_size - aligned} left"
            )
        new_off = self._arena_off + aligned
        self._set_u32(self._base + 56, aligned + size)
        self._bump = aligned + size
        return new_off

    def write_bytes(self, blob_id: int, data: bytes | bytearray | memoryview) -> int:
        size = len(data)
        off = self._blob_alloc(blob_id, size)
        start = self._base + off
        self._mv[start : start + size] = data
        struct.pack_into(
            BLOB_ENT_FMT, self._mv, self._base + self._table_off + blob_id * 8, off, size
        )
        return size

    def write_f64(self, blob_id: int, values) -> int:
        try:
            import numpy as np
            arr = np.ascontiguousarray(np.asarray(values, dtype="<f8"))
            return self.write_bytes(blob_id, memoryview(arr).cast("B"))
        except ImportError:
            seq = list(values)
            return self.write_bytes(blob_id, struct.pack(f"<{len(seq)}d", *seq))

    def write_i32(self, blob_id: int, values) -> int:
        try:
            import numpy as np
            arr = np.ascontiguousarray(np.asarray(values, dtype="<i4"))
            return self.write_bytes(blob_id, memoryview(arr).cast("B"))
        except ImportError:
            seq = [int(v) for v in values]
            return self.write_bytes(blob_id, struct.pack(f"<{len(seq)}i", *seq))

    def write_u8(self, blob_id: int, data: bytes | bytearray | memoryview) -> int:
        return self.write_bytes(blob_id, data)


def reset_default_hal_shm(name: str = DEFAULT_HAL_SHM_NAME) -> bool:
    """Re-initialize blob tables on an existing default HAL mapping.

    Returns True when a mapping was opened and reset. Returns False when
    the name is absent or cannot be opened. Does not unlink the object.
    On Windows the mapping is gone after the last handle closes, so this
    returns False unless another handle is still holding the name.
    """
    try:
        shm = TbfShm(name, create=False, timeout_s=0.5)
    except FileNotFoundError:
        return False
    except Exception:
        return False
    try:
        shm.reset_arenas()
        return True
    finally:
        shm.close(unlink=False)

