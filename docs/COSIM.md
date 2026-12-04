# tbf Python co-simulation: wire protocol (normative)

VHDL (`tbf.tbf_py_pkg`) and Python (`tbf_cosim`) talk in lock-step, one request line and one response
line per call, over plain VHDL-2008 `std.textio`. Simulation time does not advance during a call.
No FLI/VHPI/VHPIDIRECT is used, so any VHDL-2008 simulator works.

## Transports

| mode | how | when |
|---|---|---|
| `fifo` | two pipes `<req>`, `<rsp>`. On Linux/macOS Python creates them with `mkfifo` and keeps `<req>` open `O_RDONLY\|O_NONBLOCK` and `<rsp>` open `O_RDWR`. On Windows the same mode is `WinPipeTransport` in `py/tbf_cosim/server.py` (`\\.\pipe\tbf_<pid>_<n>_req` / `_rsp`). VHDL opens/writes/closes `<req>` per call, then opens/reads/closes `<rsp>` per call. | default for GHDL, NVC and the fork, including Windows |
| `file` | two plain files. VHDL rewrites `<req>` (open write_mode, one line, close), then polls `<rsp>` (open read_mode, readline, close) until the first token equals its sequence number. Python reads the request file once per poll and publishes `<rsp>` via write tmp + `os.replace` (retry on PermissionError). | Questa, and any OS when `TBF_COSIM_MODE=file` |

Python selects the mode: `TBF_COSIM_MODE=fifo|file|auto` (auto: fifo on POSIX `mkfifo` and on Windows named pipes; file otherwise). Questa runs stay on file mode.
Python tells the simulator through the config file `tbf_py.cfg` in the simulator's cwd (key=value lines):

```
mode=fifo            # fifo | file
req=tbf_py.req       # path, relative to the simulator cwd or absolute
rsp=tbf_py.rsp
poll_limit=2000000   # file mode only: max polls per call before the call fails (VHDL has no wall clock)
```
`py_init` (VHDL) resolves settings in this order: explicit non-empty procedure arguments (the testbench
may wire them to generics `g_PY_MODE`, `g_PY_REQ`, `g_PY_RSP`, `g_PY_POLL_LIMIT`), else `tbf_py.cfg`, else the
defaults `mode=file req=tbf_py.req rsp=tbf_py.rsp poll_limit=2000000`.

## Framing

Request line:  `<seq> <op> <arg-token>*`   separated by single spaces
Response line: `<seq> OK <value-token>` or `<seq> ERR <text>`
`seq` is a positive decimal integer starting at 1, +1 per call (VHDL owns the counter). `op` matches
`[A-Za-z0-9_.-]+`. A line has no CR; Python must accept a trailing `\r`.
Python must reply with the same `seq`; VHDL fails the call if it differs (fifo) or keeps polling (file).
`ERR` text is free text (percent-escape not needed, but no newline).

Reserved ops: `HELLO` (first call from `py_init`, arg `s:tbf_py/1`; reply `OK s:tbf_cosim/1`; the
version after the slash is the protocol version, mismatch fails), `BYE` (optional, from `py_close`; reply `OK n:`),
`PING` (reply `OK s:<same text>`).

## Value tokens (both directions)

| tok | meaning | VHDL type | Python type |
|---|---|---|---|
| `i:-42` | integer | `integer` | `int` |
| `r:1.25000000000000000e+00` | real, written with 17 significant digits, always with a `.` and an exponent so `real'value` accepts it. No inf/nan: Python raises, reply is `ERR` | `real` | `float` |
| `iv:1,2,3` / `iv:` | integer vector (empty ok) | `integer_vector` | `list[int]` (NumPy array on request) |
| `rv:1.0e+00,2.5e-01` / `rv:` | real vector | `real_vector` | `list[float]` |
| `b:01XU` | bit string, chars from `01UXZWLH-`, MSB first, preserves metavalues | `std_logic_vector` | `Slv` |
| `x:A5/8` | hex digits `/` width (width = bit count, upper hex), only for fully 0/1 values; Python decodes either `b:` or `x:` into `Slv`; Python replies with `x:` when it has an int plus width, `b:` when the value has metavalues | `std_logic_vector` | `Slv` |
| `s:text%20here` | string, percent-escape `%`, space, CR, LF, and any char outside 0x21..0x7E as `%XX` (hex, Latin-1 bytes) | `string` | `str` |
| `n:` | none (void result) | - | `None` |

VHDL typed call functions accept: `i:` -> integer; `i:` or `r:` -> real; `iv:` -> integer_vector;
`rv:`/`iv:` -> real_vector; `b:`/`x:` -> std_logic_vector (width taken from the reply; the call with a
`width` argument also checks it); `s:` -> string; `n:` -> accepted by procedure calls only.
Any other tag is a type-mismatch failure naming the op and the tag received.

## Failure semantics

* Python handler raised: reply `ERR <ExceptionType>: <message>` (newlines replaced by spaces, max 500 chars).
* Unknown op: `ERR unknown op <op>`. Bad argument token: `ERR bad argument <n>: <detail>`.
* Handler exceeded the call timeout (Python-side, default 10 s, per call): reply `ERR call timeout after <s> s`
  and the server marks the late handler result as discarded.
* VHDL gets `ERR` or a malformed reply or a file-mode poll limit: it calls `tbf_fail("PY <op>: <reason>")`, which
  records the failure in `tbf_summary.json`; with the default `stop_on_fail` the run ends there (wave-on-error window
  still contains the failure). With `stop_on_fail => false` the call returns a neutral value (0, 0.0, empty
  vector, all-'X' slv, "") and `py_last_error` holds the reason.
* If the Python side is gone, VHDL blocks in a file open or read (fifo mode) or polls (file mode). The Python
  harness (`tbf_cosim.Session`) owns the wall-clock watchdog and kills the simulator process group; the pytest result
  says `co-sim watchdog: ...` and includes the last request seen. Standalone use must supply its own timeout.

## Implementation notes (as built)

* Real tokens written by VHDL use the shortest exponent (`e+0`, `e-1`, `e+10`, no leading zeros): stock NVC's `real'value`
  misreads `e-01`/`e+02`. Python accepts any float syntax, and VHDL strips leading exponent zeros on input.
* Empty Python sequences are sent as `iv:`. `bool` is `i:0`/`i:1`. Python `SLEEP` returns `i:0`.
* `call timeout` 0 or None disables the per-call timeout; the harness watchdog still applies.

## TBV2 binary bulk

The portable f64 pack in `tbf_binio_pkg` hoists `c_Pows`/`c_InvPows` and writes
bytes directly (still bit-exact IEEE-754). Accelerated shm bulk I/O is a later
fork capability, gated by `tbf_hal_pkg` / [HAL.md](HAL.md). Until then every
simulator uses the portable body.

Offline golden files, not part of the live co-sim line protocol. `tbf_binio_pkg` and
`tbf_vec.py` share the layout. Bytes are little-endian. TBV1 (`tbf_bin_write_i32` /
`tbf_bin_read_i32`, magic `TBV1`, uint32 count, uint32 word_bits = 32, int32 words)
is unchanged.

TBV2 header, 12 bytes:

| offset | field | meaning |
|---|---|---|
| 0 | 4 bytes | magic `TBV2` |
| 4 | uint16 | dtype: 1 = i8, 2 = i16, 3 = i32, 4 = f64 (IEEE-754 binary64) |
| 6 | uint16 | flags; bit 0 set means a frame table follows the elements |
| 8 | uint32 | count, number of elements |

Elements follow immediately: one, two, four, or eight bytes each. Signed integers are
two's complement. f64 is a raw binary64 pattern, including the sign of zero, subnormals,
and the extreme finite values. VHDL packs and unpacks that pattern with integer scaling
of powers of two. `real'image` / `real'value` are not on the value path (a zero is the
one exception: its sign bit is the leading character of a textio write, because
relational operators and `float_pkg` both collapse `-0.0` to `+0.0` on GHDL and NVC).

When flags bit 0 is set, the frame table is a uint32 `nframes` and then `nframes`
uint32 lengths (elements per frame). The lengths sum to `count`. That is the AXIS-style
bulk: one vector plus the cuts that group it into frames.

VHDL entry points: `tbf_bv_write_i` / `tbf_bv_read_i` (i8/i16/i32, sign-extended on
read), `tbf_bv_write_f64` / `tbf_bv_read_f64`, and `tbf_bv_write_frames` /
`tbf_bv_read_frames`. The frame reader returns two `t_ivec_acc` access values through
procedure outputs. The caller deallocates both. Nothing in this path returns `ptr.all`.

REAL range: Questa's `REAL` is ±1.0e308, below the binary64 maximum (1.797e308).
The reader clamps a finite pattern above `real'high` to ±`real'high` instead of
raising a range error, and `tbf_bv_check_f64` compares such samples against the
clamped value. `tbf_bv_unpack_f64(bits, max_real)` and `tbf_bv_f64_over(bits, max_real)`
expose this; GHDL and NVC hold the full binary64 range, so nothing is clamped there.

Python: `write_bv(path, values, dtype, frames=None)` and `read_bv(path) -> (values, frames)`.
`dtype` is `i8`, `i16`, `i32`, or `f64` (or the integer code). Numpy `tofile` / `fromfile`
is used when numpy imports; otherwise `struct`. `python3 tbf_vec.py dump <file>` prints
either a TBV1 or a TBV2 summary. `gen_golden.py` writes `data/tbv2_f64.bin`
(40 000 binary64 values, specials first), `tbv2_i8.bin`, `tbv2_i16.bin`, and
`tbv2_i32_frames.bin` (three frames). `tb_tbf_tbv2` reads those and writes
`tbv2_f64_out.bin` and `tbv2_i32_frames_out.bin` in the simulator cwd.
