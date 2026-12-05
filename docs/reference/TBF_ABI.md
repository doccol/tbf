# tbf_abi_v1

Frozen contract between the NVC fork (`doccol/nvc`, built-in runtime
symbols) and `doccol/fpga-library` (`tbf_hal_nvc_body.vhd` plus the
Python `tbf_cosim/shm.py` client). This file is the source of truth
for the landed `tbf_abi_v1` (fork `67023c9dc`, including F1–F5 hooks). A copy lives at `docs/TBF_ABI.md` in the fork and at
the NVC fork so the VHDL worker can follow or reconcile against it.

Version: **1**. `tbf_abi_version` returns `1`. Adding, removing, or
reordering existing C symbols, or changing their VHPIDIRECT argument
shape, requires a new version. Reserved capability bits may be set
later without bumping the version.

## Discovery

```
nvc --tbf-abi
```

prints parseable lines and exits 0:

```
tbf_abi_version=1
tbf_abi_caps=0x1ef
TBF_CAP_SHM=1
TBF_CAP_BLOB=1
TBF_CAP_WALL=1
TBF_CAP_CKPT=1
TBF_CAP_COV_SHM=0
TBF_CAP_FAULT=1
TBF_CAP_CONE=1
TBF_CAP_XGUARD=1
TBF_CAP_NET=1
```

That listing is Linux. On Windows the same fork reports `tbf_abi_caps=0x1e7`
(`TBF_CAP_CKPT=0`); checkpoint is Linux-only.

`nvc --version` also contains the token `+tbf-abi`. Stock NVC has
neither the flag nor the token.

On the landed fork (`67023c9dc`) the live mask is `0x1ef` on Linux
(`SHM|BLOB|WALL|CKPT|FAULT|CONE|XGUARD|NET`) and `0x1e7` on Windows
(the same without `CKPT`). `COV_SHM` (bit 4) stays clear in the default
mask unless coverage shared memory is enabled.

## Capability bitmask

Returned by `tbf_abi_caps` as a 64-bit integer.

| Bit | Constant | Meaning | Linux `0x1ef` | Windows `0x1e7` |
|---:|---|---|---|---|
| 0 | `TBF_CAP_SHM` | Shared-memory RPC + `f64`/`i32`/`u8` bulk | set | set |
| 1 | `TBF_CAP_BLOB` | C-backed blob arena in that mapping | set | set |
| 2 | `TBF_CAP_WALL` | Monotonic nanosecond clock | set | set |
| 3 | `TBF_CAP_CKPT` | POSIX `fork()` CoW checkpoints | set | clear (Linux only) |
| 4 | `TBF_CAP_COV_SHM` | Live coverage bitmap | clear (default) | clear (default) |
| 5 | `TBF_CAP_FAULT` | Runtime stuck-at / SEU / CDC jitter | set | set |
| 6 | `TBF_CAP_CONE` | Causal `file:line` backtrace | set | set |
| 7 | `TBF_CAP_XGUARD` | Post-reset `'U'`/`'X'` sentinel | set | set |
| 8 | `TBF_CAP_NET` | PCAPng + Linux TAP / SocketCAN | set | set |

## How NVC resolves the symbols (no `--load`)

NVC treats the FOREIGN string `VHPIDIRECT <symbol>` the same as
`GHDL <symbol>`. At first JIT initialisation it `dlopen`s the
executable (`ffi_load_dll(NULL)` → `dlopen(NULL)` on Linux,
`GetModuleHandle(NULL)` on Windows) and looks up the symbol with
`dlsym` / `GetProcAddress`.

The fork links `nvc` with `--dynamic-list=src/symbols.txt` and marks
each ABI function `DLLEXPORT`. Listing a symbol there is what makes
it visible to VHPIDIRECT **without** `--load`. Windows also has the
existing `+probe-winffi` process-wide `EnumProcessModules` fallback.

If a symbol is missing (stock NVC, or an older fork), NVC fatals
with `foreign function <name> not found`. The portable HAL body
must not reference these names; the NVC body is only selected when
`--tbf-abi` / `+tbf-abi` is present.

## VHPIDIRECT calling convention (NVC = GHDL)

NVC's FFI is the GHDL VHPIDIRECT convention (`src/jit/jit-ffi.c`).

| VHDL | C |
|---|---|
| `integer` (mode `in`) | `int32_t` by value |
| `integer` (mode `out` / `inout`) | `int32_t *` |
| user `integer` type of 64-bit range (mode `in` / function return) | `int64_t` |
| same, mode `out` / `inout` | `int64_t *` |
| `real` (mode `in`) | `double` by value |
| `real` (mode `out` / `inout`) | `double *` |
| enumeration (e.g. `character`, `std_logic`), mode `in` | integer of the enum's byte width (`uint8_t` for `character`) |
| unconstrained 1-D array, mode any (`string`, `real_vector`, `integer_vector`, …) | `T *data`, then the left index is **dropped**, then `int64_t length` (element count, not bytes) |
| constrained 1-D array | `T *data` only (no length) |
| `access` / record | pointer |

Notes:

1. `string` is an unconstrained array of `character`. It is **not**
   NUL-terminated. The pointer refers to element 0 of the actual
   (which may have `'range` starting at something other than 1);
   `length` is `name'length`.
2. Do **not** also pass an explicit `n` for an unconstrained array:
   the convention already supplies `int64_t length`. (The historical
   `vhpi4` `sum_array` test gets this wrong and only works by luck.)
3. VHDL-2008 `integer` is 32-bit in NVC. `tbf_abi_caps` and
   `tbf_abi_wall_ns` therefore use a 64-bit integer type:

   ```vhdl
   type t_tbf_i64 is range -9223372036854775807 - 1 to 9223372036854775807;
   ```

4. Functions may only have mode `in` parameters. Anything that
   writes a buffer (`tbf_shm_rpc`, `tbf_cov_delta`, `tbf_cone_dump`)
   must be a **procedure** with `out` / `inout` parameters. A C
   `int32_t` return value on a procedure is ignored; status goes in
   an `out integer`.
5. `real_vector` / `integer_vector` elements are `double` and
   `int32_t`. `tbf_shm_write_u8` / `read_u8` use `string` (1 byte
   per `character`). Do not pass an `integer_vector` to the u8
   functions: NVC stores those as 4-byte elements.

## C symbols and the matching VHDL

Every function below is exported from the `nvc` binary. The C
prototype is the one VHPIDIRECT actually calls (GHDL lengths
included).

### Discovery and wall clock

```c
int32_t tbf_abi_version(void);          // returns 1
int64_t tbf_abi_caps(void);
int64_t tbf_abi_wall_ns(void);          // CLOCK_MONOTONIC / QPC
```

```vhdl
function tbf_abi_version return integer;
function tbf_abi_caps    return t_tbf_i64;
function tbf_abi_wall_ns return t_tbf_i64;
attribute foreign of tbf_abi_version : function is "VHPIDIRECT tbf_abi_version";
attribute foreign of tbf_abi_caps    : function is "VHPIDIRECT tbf_abi_caps";
attribute foreign of tbf_abi_wall_ns : function is "VHPIDIRECT tbf_abi_wall_ns";
```

`tbf_abi_wall_ns` is a monotonic clock in nanoseconds, not
simulation time. It is safe to call from a testbench to measure
wall latency.

### Shared memory

```c
int32_t tbf_shm_attach(const char *name, int64_t name_len, int32_t slot);

int32_t tbf_shm_write_f64(int32_t slot, int32_t blob_id,
                          const double  *buf, int64_t n);
int32_t tbf_shm_read_f64 (int32_t slot, int32_t blob_id,
                          double        *buf, int64_t n);
int32_t tbf_shm_write_i32(int32_t slot, int32_t blob_id,
                          const int32_t *buf, int64_t n);
int32_t tbf_shm_read_i32 (int32_t slot, int32_t blob_id,
                          int32_t       *buf, int64_t n);
int32_t tbf_shm_write_u8 (int32_t slot, int32_t blob_id,
                          const uint8_t *buf, int64_t n);
int32_t tbf_shm_read_u8  (int32_t slot, int32_t blob_id,
                          uint8_t       *buf, int64_t n);

/* procedure on the VHDL side: status is written through the last pointer */
void tbf_shm_rpc(int32_t slot,
                 const char *req, int64_t req_len,
                 char *rsp, int64_t rsp_cap,
                 int32_t *status);
```

```vhdl
function tbf_shm_attach(name : string; slot : integer) return integer;

function tbf_shm_write_f64(slot, blob_id : integer; buf : real_vector)    return integer;
function tbf_shm_read_f64 (slot, blob_id : integer; buf : real_vector)    return integer;
function tbf_shm_write_i32(slot, blob_id : integer; buf : integer_vector) return integer;
function tbf_shm_read_i32 (slot, blob_id : integer; buf : integer_vector) return integer;
function tbf_shm_write_u8 (slot, blob_id : integer; buf : string)         return integer;
function tbf_shm_read_u8  (slot, blob_id : integer; buf : string)         return integer;

procedure tbf_shm_rpc(slot   : in  integer;
                      req    : in  string;
                      rsp    : out string;
                      status : out integer);
```

`tbf_shm_attach` creates or opens a POSIX shared-memory object
(`shm_open` + `mmap`) named `name` (a leading `/` is added if
missing). On Windows it uses `CreateFileMapping` / `MapViewOfFile`
with the same name, slash stripped, under the `Local\` namespace.
`slot` is `0 .. nslots-1` (default `nslots` is 8). Several slots
share one mapping so later CoW children can each own a slot.

Return values (attach and the `write_*`/`read_*` functions, and
`status` from `tbf_shm_rpc`):

| Code | Meaning |
|---:|---|
| `>= 0` | Success. For `read_*`/`write_*`, the element count. For `tbf_shm_rpc`, the response length in bytes. For `attach`, `0`. |
| `-1` | Generic failure |
| `-2` | Slot not attached |
| `-3` | Bad argument (slot, blob id, name, length) |
| `-4` | No space in the blob arena or RPC buffer |
| `-5` | RPC timeout (default 30 s, override `TBF_SHM_TIMEOUT_MS`) |
| `-6` | OS mapping / I/O error |
| `-7` | Existing mapping has the wrong magic or version |

Environment (consulted only when this process **creates** the
mapping):

- `TBF_SHM_SIZE` — total bytes (default 16 MiB, minimum 2 MiB).
- `TBF_SHM_SLOTS` — slot count (default 8, maximum 8).

`write_*` copies `n` elements into `blob_id` (allocating or
growing the blob). `read_*` copies `min(n, blob.size / elem)`
elements out and returns that count. Blobs are visible to a Python
client at a documented offset for zero-copy use.

`tbf_shm_rpc` is a single in-flight request per slot: the
simulator writes the request, advances `req_seq`, and waits until
`rsp_seq == req_seq`. The Python peer waits on `req_seq`, writes
the response, then sets `rsp_seq`. Waiting is spin-then-futex
(`FUTEX_WAIT` / `FUTEX_WAKE`, **shared**, not `PRIVATE`) on Linux
and named Win32 auto-reset events (`CreateEventA` of `Local\...`,
`WaitForSingleObject` / `SetEvent`) on Windows. The Windows client
does not use `WaitOnAddress`.

### Kernel hooks (F2–F5)

On fork `67023c9dc` these are live when the corresponding capability
bit is set. A clear bit keeps the HAL on the portable / no-op path
and does not require the C hook to succeed. `CAP_CKPT` is Linux only.
`CAP_COV_SHM` is off in the default mask.

```c
int32_t tbf_ckpt_enter(const char *tag, int64_t tag_len);
int32_t tbf_cov_reset(void);
void    tbf_cov_delta(int32_t *new_hits, int64_t *bitmap_hash, int32_t *status);
int32_t tbf_fault_load(const char *spec_json, int64_t spec_len);
void    tbf_cone_dump(const char *sig_path, int64_t sig_len, int32_t depth,
                      char *json_out, int64_t cap, int32_t *status);
int32_t tbf_xguard_set(int32_t armed, const char *filter_glob, int64_t filt_len);
```

```vhdl
function  tbf_ckpt_enter(tag : string) return integer;
function  tbf_cov_reset return integer;
procedure tbf_cov_delta(new_hits : out integer; bitmap_hash : out t_tbf_i64; status : out integer);
function  tbf_fault_load(spec_json : string) return integer;
procedure tbf_cone_dump(sig_path : in string; depth : in integer; json_out : out string; status : out integer);
function  tbf_xguard_set(armed : integer; filter_glob : string) return integer;
```

## Shared-memory layout (little-endian)

Total size `total_size`. Global header at offset 0, then `nslots`
slot regions of `slot_stride` bytes each.

### Global header (256 bytes) at offset 0

| Offset | Type | Field |
|---:|---|---|
| 0 | `u32` | `magic` = `0x31464254` (`'TBF1'`). Written **last** by the creator. |
| 4 | `u32` | `version` = 1 |
| 8 | `u32` | `layout` = 1 |
| 12 | `u32` | `nslots` |
| 16 | `u64` | `caps` |
| 24 | `u64` | `total_size` |
| 32 | `u32` | `slot_stride` |
| 36 | `u32` | reserved |
| 40 | `u8[216]` | pad |

`struct` format: `'<IIIIQQII'` then 216 pad bytes.

Slot `i` starts at `256 + i * slot_stride`.

### Slot header (128 bytes) at the start of each slot

| Offset | Type | Field |
|---:|---|---|
| 0 | `u32` | `slot_id` |
| 4 | `u32` | `flags` |
| 8 | `u32` | `req_seq` (futex word: posted request count) |
| 12 | `u32` | `rsp_seq` (futex word: posted response count) |
| 16 | `u32` | `req_len` (bytes in the request buffer) |
| 20 | `u32` | `rsp_len` (bytes in the response buffer) |
| 24 | `u32` | `req_off` (from slot base) |
| 28 | `u32` | `req_cap` |
| 32 | `u32` | `rsp_off` |
| 36 | `u32` | `rsp_cap` |
| 40 | `u32` | `blob_table_off` |
| 44 | `u32` | `blob_table_count` |
| 48 | `u32` | `blob_arena_off` |
| 52 | `u32` | `blob_arena_size` |
| 56 | `u32` | `blob_bump` (bytes allocated in the arena) |
| 60 | `u32` | reserved |
| 64 | `u8[64]` | pad |

`struct` format: `'<16I'` then 64 pad bytes.

Default offsets inside a slot (F1):

- `req_off` = 128, `req_cap` = 262144
- `rsp_off` = 128 + 262144, `rsp_cap` = 262144
- `blob_table_off` = 128 + 2*262144, `blob_table_count` = 4096
  (each entry is two `u32`: `offset` from slot base, `size` in bytes)
- `blob_arena_off` = table end, `blob_arena_size` = rest of the stride

Payload ordering for RPC:

1. Producer writes the request/response bytes, then `req_len`/`rsp_len`.
2. Producer does a release-store of `req_seq`/`rsp_seq` and wakes the futex.
3. Consumer acquire-loads the seq, then reads `*_len` and the bytes.

Blob visibility: write the bytes, then release-store the table
entry (`offset`, `size`). A zero `size` means the id is free.
`blob_id` is `0 .. blob_table_count-1`.

## Python client

`contrib/probe-patches/tbf-abi/tbf_shm.py` is the prototype for
`tbf_cosim/shm.py`. It uses `multiprocessing.shared_memory` plus a
futex/`WaitOnAddress` helper, attaches with the same name and slot,
and can act as the RPC server or read/write blobs (including
zero-copy `memoryview` into the arena).

## Performance targets (F1 proof)

- 40 000 `f64` write-then-read round trip, fork NVC, **under 1 ms**
  wall (measured with `tbf_abi_wall_ns`).
- 20 000 RPC calls (echo), **about 1–2 µs per call**.
