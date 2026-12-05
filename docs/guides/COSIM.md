# tbf Python co-simulation

Call Python from a native VHDL-2008 testbench with no simulator bridge. Start with the [user guide](#tbf-python-co-simulation-user-guide). The [wire protocol](#tbf-python-co-simulation-wire-protocol-normative) is normative when you are implementing a transport.

## tbf Python co-simulation: wire protocol (normative)

VHDL (`tbf.tbf_py_pkg`) and Python (`tbf_cosim`) talk in lock-step, one request line and one response
line per call, over plain VHDL-2008 `std.textio`. Simulation time does not advance during a call.
No FLI/VHPI/VHPIDIRECT is used, so any VHDL-2008 simulator works.

### Transports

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

### Framing

Request line:  `<seq> <op> <arg-token>*`   separated by single spaces
Response line: `<seq> OK <value-token>` or `<seq> ERR <text>`
`seq` is a positive decimal integer starting at 1, +1 per call (VHDL owns the counter). `op` matches
`[A-Za-z0-9_.-]+`. A line has no CR; Python must accept a trailing `\r`.
Python must reply with the same `seq`; VHDL fails the call if it differs (fifo) or keeps polling (file).
`ERR` text is free text (percent-escape not needed, but no newline).

Reserved ops: `HELLO` (first call from `py_init`, arg `s:tbf_py/1`; reply `OK s:tbf_cosim/1`; the
version after the slash is the protocol version, mismatch fails), `BYE` (optional, from `py_close`; reply `OK n:`),
`PING` (reply `OK s:<same text>`).

### Value tokens (both directions)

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

### Failure semantics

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

### Implementation notes (as built)

* Real tokens written by VHDL use the shortest exponent (`e+0`, `e-1`, `e+10`, no leading zeros): stock NVC's `real'value`
  misreads `e-01`/`e+02`. Python accepts any float syntax, and VHDL strips leading exponent zeros on input.
* Empty Python sequences are sent as `iv:`. `bool` is `i:0`/`i:1`. Python `SLEEP` returns `i:0`.
* `call timeout` 0 or None disables the per-call timeout; the harness watchdog still applies.

### TBV2 binary bulk

The portable f64 pack in `tbf_binio_pkg` hoists `c_Pows`/`c_InvPows` and writes
bytes directly (still bit-exact IEEE-754). Accelerated shm bulk I/O is a later
fork capability, gated by `tbf_hal_pkg` / [HAL.md](../design/HAL.md). Until then every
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

## tbf Python co-simulation: user guide

Call Python from a native VHDL-2008 testbench (NumPy, ML models, protocol stacks) with no simulator bridge:
plain `std.textio` over named pipes (POSIX fifos, or `WinPipeTransport` on Windows) or polled files (any OS, and the Questa bat). The normative rules are in the [wire protocol](#tbf-python-co-simulation-wire-protocol-normative).

**Proof level reached:** self-checking simulation (the strongest level that applies to testbench code):
* Linux: GHDL 5.0.1 (mcode, `--std=08`), stock NVC 1.23.0 and the fork NVC, fifo and file transport.
* Windows (native, MSYS2 bash for `run.sh`): stock NVC 1.23.1 and the fork NVC 1.24-devel. `auto` uses named
  pipes (`fifo`); file mode remains available.
* Questa Altera Starter FPGA Edition 2025.2 (Windows), file transport.

Not reached: GHDL on Windows inside this suite (a standalone pipe experiment did run GHDL; see below), Riviera-PRO,
vendor timing, hardware (not applicable to testbench code).

### VHDL side (`tbf.tbf_py_pkg`)

```vhdl
library tbf;  use tbf.tbf_pkg.all;  use tbf.tbf_py_pkg.all;
...
tbf_init("tb_fir");
py_init;                                   -- mode/paths from tbf_py.cfg (written by the harness) or generics
tbf_test("fir_vs_numpy");
y := py_ints("FIR", 32, pa_ints(taps) & pa_ints(x) & pa_int(shift));   -- integer_vector, length checked
for i in y'range loop check_eq(dut_out(i), y(i), "fir sample"); end loop;
mag_py := py_reals("DFT_MAG", mag_vhdl'length, pa_reals(xr));   -- NumPy abs(fft)
for k in mag_py'range loop check_near(mag_vhdl(k), mag_py(k), 1.0e-2, "dft bin"); end loop;
tbf_finish;
```

| Group | Names |
|---|---|
| lifecycle | `py_init([mode, req, rsp, poll_limit])`, `py_close` |
| argument builders (concatenate with `&`) | `pa_int`, `pa_real`, `pa_ints`, `pa_reals`, `pa_slv` (bit string), `pa_hex` (hex, falls back to bits if metavalues), `pa_str` |
| typed calls `(op, args)` | `py_int`, `py_real`, `py_ints`, `py_reals`, `py_slv`, `py_str`, `py_bool`; `py_ints/py_reals(op, expected_len, args)` and `py_slv(op, width, args)` check the size; `py_raw` returns the raw reply; `py_call` ignores the value |
| status | `py_last_error`, `py_calls`, `py_ok` |

Any failure (Python exception, unknown op, call timeout, type mismatch, malformed reply, file-mode poll limit)
calls `tbf_fail("PY <op>: <reason>")`: it lands in `tbf_summary.json` and, with the default `stop_on_fail`, ends the
run at that call, so the fork's wave-on-error window ends on it. With `stop_on_fail => false` the call returns a neutral
value and `py_last_error` holds the text.

Notes: reals travel as 17 significant digits. NVC's and GHDL's `real'value` are not always exact (GHDL about 1e-8
relative, stock NVC cannot parse very large exponents, so 1e+/-300 and the extremes use a scaled path), so compare
reals with `check_near`. Integers are exact. Do not call per clock cycle: a call costs about 50 us (fifo) to 175 us
(file); batch per vector.

### Batch pattern (recommended)

Ship a whole vector as one TBV2 file, run the DUT at the clock, and check the capture in one more call. The samples
never travel on the RPC wire. `py_batch_stim` is `py_str`: the handler returns a path. `py_batch_check` is `py_str`
again and calls `check_eq` unless the reply is exactly `ok`, so a mismatch report (index, expected, actual) is a
normal tbf failure.

```vhdl
write(v_path, py_batch_stim("BATCH_STIM"));
v_x := tbf_bv_read_i(v_path.all);
-- clock fir_sync, write v_y with tbf_bv_write_i
py_batch_check("BATCH_CHECK", pa_str("fir_cap.tbv2"));
```

```python
from tbf_cosim import stim_file, load_capture, compare

def BATCH_STIM():
    return stim_file("fir_stim", samples, "i16")   # unique file in the sim workdir

def BATCH_CHECK(path):
    actual = load_capture(path)                    # ndarray if NumPy imports, else a list
    report = compare(fir(samples), actual, tol=0)
    return "ok" if report["ok"] else (
        "mismatch n=%s mismatches=%s first=%s exp=%s act=%s" % (
            report["n"], report["mismatches"], report["first_index"],
            report["expected_at_first"], report["actual_at_first"]))
```

`stim_file(name, values, dtype, frames=None)` writes TBV2 (`i8`/`i16`/`i32`/`f64`, optional frame lengths) and
returns a forward-slash path. `load_capture(path)` returns the array, or `(array, frames)` when the file is framed.
`compare` returns `ok`, `n`, `mismatches`, `first_index`, `expected_at_first`, `actual_at_first`. `tol` is an
absolute tolerance; `0` is exact. Both helpers work without NumPy (lists instead of arrays).

`examples/tb_tbf_py_fir_batch.vhd` drives `fir_sync` with 4096 samples this way (handlers in
`examples/py_fir_batch.py`). `g_FAIL=1` bumps the first tap and the check fails at index 0. The data path is two
RPCs (`BATCH_STIM`, `BATCH_CHECK`); `HELLO` and `BYE` are the only other calls.

### Python side (`tbf_cosim`, `py`, NumPy optional)

```python
# test_fir.py   (run: python -m pytest after pip install -e ".[test]")
import numpy as np

def test_fir(tbf):                       # fixtures: tbf (harness), tbf_sim (ghdl|nvc|fork parametrised)
    @tbf.handler("FIR", numpy=True)      # list arguments arrive as numpy arrays
    def fir(taps, x, shift):
        return (np.convolve(x, taps)[:len(x)] >> shift).tolist()

    tbf.run("tb_fir", ["examples/dut/fir_sync.vhd", "examples/tb_fir.vhd"])          # expect pass
    tbf.run("tb_fir", [...], generics={"g_FAIL": 1}, expect="fail")                  # deliberate fail
```

* `@handler("OP")` / `Registry`: handlers take decoded arguments (`int`, `float`, `list`, `Slv`, `str`) and return
  `int/float/bool/str/Slv/list/tuple/ndarray/None`. A raised exception becomes `ERR <Type>: <msg>` and a tbf failure.
* `tbf.run(top, sources, generics=None, expect="pass"|"fail"|"timeout", timeout=120, call_timeout=10, mode=None,
  poll_limit=None)` builds with the chosen simulator, serves handlers, runs under a watchdog, reads
  `tbf_summary.json`, and raises a readable `AssertionError` (failing checks, TBF lines, server errors, watchdog
  reason, stdout tail). `call_timeout=0` disables the per-call timeout. Sources compile into library `work`; the tbf
  packages (including `tbf_py_pkg`) compile into library `tbf`.
* Options: `--tbf-sims=ghdl,nvc,fork`, `--tbf-cosim-mode=auto|fifo|file`, `--tbf-timeout`, `--tbf-call-timeout`,
  `--tbf-keep`. Env: `TBF_COSIM_MODE`, `TBF_FORK_NVC`, `GHDL`, `NVC`, `QUESTA_DIR`, `TBF_ACCEL` (`auto`/`on`/`off`; see [HAL.md](../design/HAL.md)). The terminal summary prints a
  "tbf co-sim" table (suite, test, checks, failures, calls).
* Without pytest: `python -m tbf_cosim run --sim nvc --stdlib --top tb_tbf_py_fir --src ... -g g_FAIL=1`
  (exit 0 pass, 1 fail, 2 watchdog timeout), `python -m tbf_cosim sims`, `python -m tbf_cosim serve ...`.
* Stock handlers used by the examples are in `tbf_cosim.stdlib_handlers` (`ECHO_*`, `ADD`, `FIR`, `DFT_MAG`, ...).

### Transport and failure behaviour

| Situation | Result |
|---|---|
| Handler raises / unknown op | `ERR` reply, tbf failure `PY <op>: ValueError: deliberate`, run stops, summary records it |
| Handler slower than `call_timeout` | `ERR call timeout after <s> s` reply, tbf failure `PY SLEEP: call timeout after 1 s`, late result discarded |
| Python hung with no call timeout, or any silent peer | the simulator blocks in its pipe read; the harness watchdog (`timeout`) kills the simulator process group: `co-sim watchdog: simulator still running after 4s; last request: 2 SLEEP i:30; server alive: True`, `result.timed_out`; wall time = timeout (+0.3 s), no leftover processes |
| File mode, server gone | VHDL gives up after `poll_limit` polls: `PY ...: no response after N polls` (VHDL has no wall clock, so this is a coarse backstop; the watchdog is authoritative) |
| Simulator exits or crashes first | server stops without waiting for BYE, summary read if present |
| pytest killed | on Linux the simulator gets `PR_SET_PDEATHSIG=SIGKILL` |

`mode=auto` picks fifo on Linux/macOS (`os.mkfifo`) and on Windows (named pipes). `TBF_COSIM_MODE` overrides
`auto`. `file` stays available on every OS. The harness writes `tbf_py.cfg` into the simulator's working directory
(`req`/`rsp` are `\\.\pipe\tbf_<pid>_<n>_req` and `_rsp` when the Windows pipe transport is selected), so the
testbench needs no generics (they are optional overrides).

### Measured (Linux, Python 3.13, NumPy 2.5.5; N = 20000 `ADD` calls, startup subtracted)

| Simulator | fifo | file |
|---|---|---|
| GHDL 5.0.1 mcode | 50 us/call | 181 us/call |
| NVC 1.23 stock | 55 us/call | 172 us/call |
| fork NVC | 50 us/call | 171 us/call |

Large vectors: 40 000 reals out and back in one call take 5.2 s on GHDL and 1.7 s on NVC (mostly real formatting
and parsing in VHDL).

#### Windows and Questa (file mode)

| Simulator (Windows) | Wall per `ADD` call, N = 300, startup included |
|---|---|
| stock NVC 1.23.1 | about 17 ms |
| fork NVC 1.24-devel | about 15 ms |
| Questa Starter 2025.2 (N = 200) | about 77-80 ms (about 2.5 s of the run is simulator start) |

File mode: VHDL rewrites the request file in place (it cannot rename atomically) and polls the response file until
the sequence number matches. Python reads that file once per poll. A request is complete only when it ends with the
newline the simulator writes; a short or torn read is ignored and the file is read again after an adaptive sleep
(a few immediate yields, then from 50 µs, doubling, capped at 2 ms). The response is published with a temporary file
and `os.replace`. Aside files this server created in its own work directory (`*.aside.<ns>`) are removed on stop;
files left by earlier runs are left in place.

File mode on Windows is limited by file open/replace cost and the roughly 0.6 ms sleep granularity, not by the
protocol: use vector-valued calls (one call per block of samples) for anything beyond a few hundred calls. Details that
matter on Windows and were exercised: `os.replace` of the response retries (up to 30 s, 1 ms sleep, never 10 ms) while
the simulator has the file open, VHDL retries opening the request file while Python reads it, the watchdog uses
`taskkill /T /F` and leaves no simulator process, `run.sh` converts paths with `cygpath -m` because a native simulator
cannot open `/c/...` paths.

#### Windows named pipes (`fifo`)

On Windows, mode `fifo` (and therefore `auto`, unless `TBF_COSIM_MODE` says `file`) is `WinPipeTransport`: a
`CreateNamedPipeW` byte-mode duplex server. Pipe names are `\\.\pipe\tbf_<pid>_<counter>_req` and `_rsp`, written
into `tbf_py.cfg` so the unchanged VHDL textio path (`file_open` write, `writeline`, close, then `file_open` read,
`readline`, close) talks to those names. Each call connects the ready instance (`ERROR_PIPE_CONNECTED` counts as
success), immediately creates a spare instance, then reads or writes one line, flushes the response, and
disconnects. `stop()` and a dead simulator are polled on a short wait; a blocked `ConnectNamedPipe` / `ReadFile` /
`FlushFileBuffers` is released with `CancelIoEx` and `CloseHandle`.

Standalone experiment (not the tbf pytest suite), N = 5000 `ADD` calls, zero open retries: 0.2 ms/call on stock
NVC, the fork NVC, and GHDL on Windows, versus 15-17 ms/call in file mode. Later suite numbers are in the
external PROGRESS log. Questa on Windows stays in file mode.

Questa notes: vsim exits 0 even when a check fails, so the verdict comes from `tbf_summary.json`
(`questa/Run-TbfQuesta.bat` and the Python session both do this). Generics are passed unquoted in the
`Popen` argv. Do not discard the result of an impure function that only exists for its side effects (an earlier
`sink := f_slv_of(...)` was removed by Questa's optimiser and `py_slv` reported "bad slv"; it is now a procedure).

### Examples (in `examples/`, driven by `pytests/test_sim_cosim.py`)

| Testbench | What |
|---|---|
| `tb_tbf_py_basic` | every typed call, empty/1/4096-element vectors, slv with `X`, strings with spaces and `%`, precision round trips |
| `tb_tbf_py_fir` (+ `dut/fir_sync.vhd`) | registered FIR DUT checked sample by sample against live NumPy; DFT magnitude of the DUT output against `numpy.fft`; `g_FAIL=1` corrupts a tap and the first mismatching sample fails |
| `tb_tbf_py_fir_batch` (+ `py_fir_batch.py`) | same FIR, 4096 samples via TBV2: one stim RPC, clock-rate drive, one check RPC (`pytests/test_sim_cosim_batch.py`) |
| `tb_tbf_py_err` | `g_CASE` 1 handler raises, 2 call timeout, 3 type mismatch, 4 `stop_on_fail => false` soft failure |
| `tb_tbf_py_bench` | `g_N` ADD calls |

### Vector files

TBV1 is still int32 only. TBV2 ([wire protocol](#tbv2-binary-bulk)) adds i8, i16, i32 and f64, plus a frame-length table. `tb_tbf_tbv2` checks the committed files under `data/`. Still open: float32, a uint8 dtype distinct from i8, and a sidecar JSON per file (`shape`, `dtype`, generating script, seed). Heavy maths stays in a Python script that is run once and checked into `data/`; the live co-sim path is opt-in. See [QUESTA.md](../simulators/QUESTA.md) for the Questa setup rules (`vmap -c`, generic quoting, exit code). Named pipes on Windows are for GHDL, NVC and the fork. The Questa bat stays on file mode.

### Reproducing the Windows/Questa runs

* Windows NVC: `PYTHONPATH=py NVC=<nvc.exe> TBF_FORK_NVC=<fork nvc.exe> python -m pytest ./pytests --tbf-sims=nvc,fork --tbf-cosim-mode=file`
  (`run.sh` needs a bash with `cygpath`, for example MSYS2).
* Questa: `lib\tbf\questa\Run-TbfQuesta.bat` compiles everything, runs every testbench (pass, deliberate fail, rand and
  task golden signatures) and the Python co-sim part; set `QUESTA_DIR` (the bat also accepts legacy `QDIR`) to the folder with `vsim.exe` and `TBF_PY_ONLY=1` to
  run only the Python part. Results land in `build\questa\results` (+ `results.zip`).

* Optional follow-ups: a `tbf_py` flag in probe, a `tbf_py_pkg` call counter in `tbf_summary.json`.
