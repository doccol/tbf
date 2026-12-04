# tbf: a standalone VHDL-2008 test framework

Status: on `main` through `d6d2fba`. Gates are `run_all.sh` (GHDL, stock NVC, fork NVC) and `pytests/`. Questa is `questa/Run-TbfQuesta.bat` ([QUESTA.md](QUESTA.md)). This repo has no CI.
A heading marked *(shipped)* is implemented and tested. A heading marked *(spec)* is design only.

## 1. Positioning

`tbf` is a standalone test runner and verification framework. It competes with VUnit. A bench compiles and runs with the `tbf` CLI and library `tbf` (`ieee` and `std` only).

VUnit interop is a migration path, not a dependency. `adapters/vunit_compat/` is a `vunit_lib` stand-in (`test_suite`, `run`, `check`, `check_equal`) that runs an existing VUnit bench unchanged, with no Python `vunit`. `tbf gen shadow` writes a sidecar harness for comparison when the bench cannot be edited. `tbf_vunit_pkg` is the optional forward adapter for a bench that still links a real VUnit. See [ADAPTERS.md](ADAPTERS.md).

OSVVM coverage and alert counts are the optional `adapters/tbf_osvvm_pkg`, compiled only when a bench uses them. Nothing is copied from VUnit, OSVVM, or UVVM. Upstream licences are MPL-2.0 and Apache-2.0; `tbf` is MIT/Apache-2.0.

### Goals

- Fast incremental reruns: elaboration cache, verdict memo, and `--affected-since`.
- Cross-simulator truth: the same verdict on NVC, GHDL, and Questa. `tbf verify xsim` compares JUnit or `tbf_summary.json` fingerprints.
- Automatic minimisation of a failure: `tbf verify shrink` and `tbf verify bisect`.
- Flake detection: a repeated run that mixes PASS and FAIL is a flake.
- Machine-readable output: JUnit XML (`--junit-xml`), `tbf_summary.json`, and compact `--format llm` text.

The VHDL core keeps the cocotb shape that does not need a simulator bridge: short sequential tests, one-line checks, a failure that names the signal, the time, and expected versus actual, and golden data from Python. cocotb on VHDL needs FLI or VHPI plus a C++ shim. Some Questa versions break that bridge (`NextTimeStep`, `vhpi_control(vhpiFinish)` exiting early, null-range strings, no package lookup). Plain VHDL-2008 has no bridge: if the simulator compiles it, it runs.

## 2. Other libraries

| Library | Licence | Strong at | Limits |
|---|---|---|---|
| **OSVVM** (2026.09) | Apache-2.0 | AlertLog, Scoreboards (generic pkgs), RandomPkg, CoveragePkg, MemoryPkg, AXI4/AXI4-Lite/AXI-Stream/UART/Wishbone VCs, HTML/YAML reports | Own TCL build scripts (`.pro`), transaction-record VC architecture, many packages to learn, VC models assume the OSVVM runner |
| **UVVM** | Apache-2.0 | Util (log/alert/check), BFMs, VVC framework with command queues, scoreboards, many bus VVCs | Heavy: VVC per interface, central sequencer, verbose boilerplate, large compile |
| **VUnit** | MPL-2.0 | Runner, test discovery, `check_*`, logging, `com` message passing, verification components (AXI-lite/stream, Wishbone, UART, RAM), Python `run.py` | VCs are message-passing based; check messages carry no signal path; no built-in vector or reference-model helpers |

VUnit, OSVVM, and UVVM each cover a large part of a VHDL bench. `tbf` is a separate runner with its own checks and bus drivers. The `tbf`-only side of that comparison is `verify` (fuzz, shrink, fault, metamorphic, bisect), Python cosim, HIL, lockstep, the verdict memo, and compact LLM output. Command detail is in [CLI.md](CLI.md) and [ROADMAP.md](project/ROADMAP.md).

## 3. Architecture

```
library tbf   (src/; analysis order is src/manifest.txt, shared by
              sims.py, run.sh, run_all.sh, and questa/Run-TbfQuesta.bat)
  @HAL_BODY@ in the manifest is src/tbf_hal_portable_body.vhd or
  src/tbf_hal_nvc_body.vhd. The packages stay modular; do not merge them.
  tbf_ctrl_pkg    protected t_tbf_ctrl: current suite/test, check/fail counts, failure log, JSON text
  tbf_pkg         user API: lifecycle, check_*, await_*, wait_until_*, fork/join, watchdog
  tbf_hal_pkg     frozen HAL spec; portable or VHPIDIRECT body (see HAL.md)
  tbf_blob_pkg    byte-blob arena, file of character load/save, blob:<id> refs
  tbf_queue_pkg   protected t_tbf_queue (slv elements), t_tbf_sb in-order scoreboard on top of it
  tbf_wb_pkg      wishbone-like master BFM (cyc/stb/we/sel/addr/wdata), classic and pipelined bursts
  tbf_vecmath_pkg FIR, DFT, quantised sine, LFSR/PRNG, q-format helpers
  tbf_binio_pkg   TBV1 int32 files and TBV2 i8/i16/i32/f64, optional frame table
  tbf_py_pkg      lock-step Python co-sim (textio)
  tbf_rand_pkg    constrained-random (core): Lehmer PRNG, randc, flat bins, coverage v2
  tbf_task_pkg    dynamic tasks on a fixed worker pool (core): spawn, cooperative kill, join
  tbf_wbq_pkg     one Wishbone owner, many task submitters (sel and classic bursts)
  tbf_axil_pkg    32-bit AXI4-Lite master BFM (records + flat-pin overloads, independent AW/W/B/AR/R stalls)
  tbf_axilq_pkg   one AXI4-Lite owner, many task submitters (R4/R5 deterministic ordering)
  tbf_apb_pkg     32-bit APB master BFM (record and flat pins)
  tbf_avmm_pkg    32-bit Avalon-MM master BFM (record and flat pins)
  tbf_sb_pkg      keyed out-of-order scoreboard
  tbf_axis_pkg    AXI-Stream source, sink, in-order frame scoreboard
  tbf_uart_pkg    UART wire send/expect
  tbf_spi_pkg     SPI master and slave pin BFMs
  tbf_i2c_pkg     I2C target BFM
  tbf_sig_pkg     lockstep window CRC, shared with dbg_sig_misr
  tbf_ep_* / tbf_evt_pkg / tbf_mon_pkg / tbf_reset_pkg / tbf_rig_pkg  flows and monitors
  adapters/       optional, not in src/: tbf_osvvm_pkg, tbf_vunit_pkg, vunit_compat (vunit_lib stand-in; migration path)
  (spec) tbf_json_pkg (mini JSON/CSV reader)
py/tbf_vec.py     Python side of the vector file contract + golden generators
```

### 3.1 Test API *(shipped)*

```vhdl
tbf_init("tb_timer");                  -- suite name; stop at first failure by default
tbf_test("reset_defaults");            -- starts a test, prints a header, closes the previous one
tbf_watchdog(2 ms);                    -- concurrent statement: fails the run if it is still going

await_rising(clk);   await_falling(clk);   await_cycles(clk, 10);
wait_until_eq(clk, o_Done, '1', 50 us, "o_Done");   -- sampled on clk edges, timeout fails

check_eq(o_Level, 5, "o_Level");       -- slv/unsigned/signed/integer/std_logic/boolean/string/time overloads
check_ne / check_true / check_false / check_near(real) / check_in_range

tbf_fork(2);                           -- main declares two tasks...
--   other processes: tbf_await_test(clk, "stream"); ...; tbf_task_done;
tbf_join(1 ms);                        -- ...and waits for both (clocked/timed poll)
tbf_finish;                            -- summary, JSON, std.env.finish(exit code)
```

Auto-naming: failures carry the current test name. Names are plain strings. `tbf_run("name")` in `tbf_pkg` is the filter (`-k`, `<tb>::<name>`, `--list-tests`). The `vunit_lib` stand-in forwards `run("name")` to `tbf_run`. `tbf_test("name")` is the direct marker.

`tbf_ctrl` (the shared protected variable) is declared in `tbf_pkg`, not in `tbf_ctrl_pkg`: NVC rejects
a shared variable of a protected type in the same package as the type (the body is not elaborated yet,
LRM 14.4.2); GHDL only warns.

`tbf_init` takes an optional integer `seed` (default 1). The same value is stored on the suite, printed
as `seed=` on the `TBF SUMMARY` line and on every `TBF FAIL` line, and written as `"seed"` in
`tbf_summary.json`. Each test also gets a `test_seed`, an integer-only mix of that suite seed and the
test name (stable for a given pair, no `now` and no simulator-specific overflow). The open test prints
`test_seed=` in its header and on the fail line, and each `tests[]` row stores `"test_seed"`. Pass the
logged seed back in as `tbf_init(..., seed => n)` or `g_SEED` to reproduce the run. `tbf_rand_pkg` is
the core generator. `tbf_osvvm_pkg` is an optional adapter that copies OSVVM coverage counts into that model ([ADAPTERS.md](ADAPTERS.md)).

**Signal names.** VHDL cannot recover the actual signal behind a `signal` parameter: `s'path_name` inside a
procedure returns the *formal* (`:work:pp:show[std_logic_vector]:s` on both GHDL and NVC, tested).
cocotb knows the handle; we do not. So the name is an explicit string. Cheapest form at the call site is
`check_eq(w_Level, 5, w_Level'path_name)`. That gives the full instance path on every simulator.

**fork/join.** `tbf_fork(n)` / `tbf_task_done` / `tbf_join` remain a barrier on processes that already
exist, gated by `tbf_await_test`. That still fits producer/consumer. Dynamic spawn is `tbf_task_pkg`:
a fixed `generate` of workers, a queue, and cooperative kill. Write-up: [docs/TASKS.md](TASKS.md).

**Tasks *(shipped)*.** `tbf_task_pkg` and `tbf_wbq_pkg` are implemented core (protected type in a
`*_ctrl_pkg`, shared variable in the next package). Wake order on one edge is not the same on GHDL,
NVC and fork NVC, so every cross-process hand-off uses a strictly-later time. R1: a spawn at time T
is eligible only on a rising edge with `now > T` (`now >= T + delay` as well for `tbf_spawn_after`).
R2: `tbf_kill` on a running task is visible to the worker only when `now > T`; a queued kill is
immediate (`s_Cancelled`); a kill in the same delta as the start edge races with take. R3: a finish
at T still reads as running for `tbf_alive(h)`, `tbf_join` and `tbf_join_all` until `now > T`; the
result integer is stored at T. R4: a Wishbone submit at T is taken only when `now > T`, completion
is visible only when `now` is past the completion time, and the owner orders eligible rows by
`(submit_time, submitter id, per-submitter sequence)`. A blocking transaction costs the ack cycles
plus about two edges; posted transactions pipeline. R5: worker resumes (`tbf_worker_wait`,
`tbf_tick` / `tbf_ticks`, `tbf_task_here`, and the restoring waits `tbf_wbq_wait` / `tbf_wbq_idle`)
set the failure context; `tbf_join`, `tbf_join_all` and `tbf_settle` clear it. A check in that same
activation therefore names the task. A non-empty name is inserted on the `TBF FAIL` line as
`task=<name>` before `seed=`. `tbf_summary.json` always stores `"task"` on each failure (empty when
none). An ack timeout is attributed to the submitter, then the context is cleared.

### 3.2 Checks and failure messages *(shipped)*

One line per failure, same shape for every type:

```
** TBF FAIL tb_timer.pwm_duty @ 1,245 ns  o_Count: expected 0x00000007 (7), got 0x00000008 (8)  [bits differing: 0,1,2,3]
```

Failures are recorded (test, time, what, expected, actual) in `t_tbf_ctrl`. Default policy `stop_on_fail =>
true`: after the first failure `tbf_finish` runs immediately (summary, JSON, exit code 1). Reason: on fork
NVC `--wave-on-error` flushes its ring at simulation end, so stopping at the failure keeps the failing
window in the file. `stop_on_fail => false` keeps going, collects all failures, and records
`first_fail_ns` so the window can still be found.

`tbf_finish` writes `tbf_summary.json` (suite, per-test pass/fail and check counts, failure list,
`first_fail_ns`), plain `std.textio`, identical on every simulator. That file is the LLM-ready summary
and works without probe.

Before the summary, `tbf_finish` applies two rules. If the run recorded no checks and no failure,
it fails once with what `no_checks` and message `test ran 0 checks`, unless `tbf_init` was called
with `allow_no_checks => true` (last argument, default false). Each scoreboard registers on
`init` or the first `expect`. At finish, every scoreboard that still holds expected items and was
not opted out fails once with what `scoreboard_drain` and message
`scoreboard <name>: <n> expected items never seen at finish` (unnamed boards print `sb<id>`).
`check_empty` marks that board drained so the same leftover is not reported twice.
`no_drain_at_finish` opts a board out. Both rules run before the PASS/FAIL result, so they show
up in the summary counts, a `TBF FAIL` line, and the JSON `failures` list.

`tbf_clk_gen(clk, period)` is a concurrent clock. `tbf_reset(rst, clk, cycles, active)` holds reset
for `cycles` rising edges (default 4, active `'1'`), then drops it. `tbf_reset_flow` (in `tbf_reset_pkg`) runs a hook registry; the default is `tbf_mon_disarm_all` then `tbf_reset`, so a sticky DUT bit cannot false-trip a monitor during the pulse. See `docs/L2.md`. `tbf_str` prints integer,
std_logic, std_logic_vector (via `tbf_fmt`), boolean, time (decimal nanoseconds, no leading space)
and real. `tbf_info` and `tbf_warn` print `TBF INFO` / `TBF WARN <suite>.<test> @ <t> ns  <msg>`,
record a trace, and warnings increment the JSON field `warnings` appended after `trace_total`.

Summary v2 adds `"schema_version": 2` immediately after `seed`. The same object also carries
`recent_events` and `trace_total`. `recent_events` is the flight recorder: a fixed ring of 32
`{t_ns, test, task, msg}` objects, oldest first, with `msg` truncated to 120 characters. Nothing is
written to a file until `tbf_finish`. `tbf_trace(msg)` appends one entry at `now`. Each `tbf_test`
records `test <name>`, and each failure records `FAIL <what>`. `trace_total` is the number of traces
ever stored, including those overwritten in the ring. Existing keys and their shapes are unchanged.

### 3.3 Data structures and scoreboard *(shipped)*

`t_tbf_queue` is a protected type holding `std_logic_vector` elements of any width (linked list of
`access std_logic_vector`), so no generic packages are needed for the common case. `t_tbf_sb` is an
in-order scoreboard: `sb.expect(v)`, `sb.actual(v, "name")` compares and records a failure through
`t_tbf_ctrl`, `sb.check_empty("name")` fails if expectations are left over.
*(spec)* A typed generic queue is not in `src/`.

### 3.4 Bus models

*(shipped)* `tbf_wb_pkg`: wishbone-like master matching the house host cycle
(`cyc/stb/we/sel/addr/wdata` to `ack/rdata`, as in `timer_ctrl`, `uart_ctrl`, ...). Bus is a pair of
records so one `signal` carries the whole port set. `sel` is four byte enables, `sel(0)` the least
significant byte, default `"1111"` on every write and read so existing calls stay valid.
`tbf_wb_write(clk, m2s, s2m, addr, data)`, `tbf_wb_read`, `tbf_wb_expect(clk, m2s, s2m, addr, expected, mask)`.
Bursts are `tbf_wb_write_burst` / `tbf_wb_read_burst` over `t_tbf_wb_data` (array of 32-bit words) or
`integer_vector`. Default is classic: every beat (`stb`, `we`, `sel`, `wdata`) is held until its ack,
then the next address (`addr`, `addr+4`, ...) starts, so any classic slave (one ack per held request,
like `timer_ctrl` and `uart_ctrl`) works. Single reads and writes are always classic. `pipelined => true`
on a burst issues one request per clock and then drops `stb` while `cyc` stays up until the remaining
acks arrive; use it only with a slave that accepts a beat on every `stb` clock. Edges with no ack share
one stall budget for the whole access (`timeout`, default 64). Every wait saves
and restores `cur_task` (same idea as `p_wait_ack`), so a timeout inside a task prints `task=<name>`.
The failure text is `wb ack timeout at addr 0x........`. Address is 32 bit in the record; slice it onto
narrower DUT ports (`i_Addr => m2s.addr(7 downto 0)`). Slaves that ignore `sel` can leave it unconnected.

`tbf_wbq_pkg` is the single owner for multi-task tests (`tbf_wb_serve`). Queue entries carry `sel` and
the burst length (1 for a single beat). Tasks call `tbf_wbq_write` / `tbf_wbq_read` (optional `sel`) or
`tbf_wbq_write_burst` / `tbf_wbq_read_burst`. The owner runs the same engine (classic) and, on stall, attributes
the failure to the submitter's task name, then clears that context. A completion is still visible only
when `now` is strictly later (R4). `tbf_wbq_wait` and `tbf_wbq_idle` still restore the caller's task.

AXI-Stream, UART, SPI and I2C are sections 8 to 11. Shipped masters: Wishbone (`tbf_wb_pkg`, `tbf_wbq_pkg`), 32-bit AXI4-Lite (`tbf_axil_pkg`, `tbf_axilq_pkg`, `examples/tb_tbf_axil.vhd`), 32-bit APB (`tbf_apb_pkg`), and 32-bit Avalon-MM (`tbf_avmm_pkg`). Protocol monitors `tbf_mon_wb`, `tbf_mon_axil`, and `tbf_mon_axis` are in `tbf_mon_pkg` (section 12).

### 3.5 Vector generation

* `tbf_vecmath_pkg`: `tbf_fir`, `tbf_dft_re/_im/_mag`, `tbf_sine_q`, `tbf_lfsr32_next`,
  `tbf_to_q/_from_q`. All on `integer_vector`/`real_vector` (VHDL-2008) so no custom array types.
  *(spec)* matmul, IIR (biquad), FFT, tiny dense layer with ReLU, fixed/float packages wrappers.
* `tbf_binio_pkg`: binary vector files. Contract: 4 byte magic `TBV1`, `uint32 count`, `uint32 word_bits
  (=32)`, then `count` signed 32-bit little-endian words. Reads/writes via `file of character`, which is
  the one binary file type all VHDL-2008 simulators agree on. `py/tbf_vec.py` writes and reads the same
  format, so heavy maths (NumPy, FFT, NN) is generated offline and checked inside the simulator with no
  runtime coupling. `data/fir_golden.bin` is produced by an independent pure-Python implementation, and
  the VHDL `tbf_fir` is checked against it.
* *(spec)* `tbf_json_pkg`/`tbf_csv_pkg`: mini reader for flat JSON arrays / CSV with a fixed token
  scanner on `std.textio`; strings and maps via protected types with access types.

### 3.6 probe integration *(shipped: no VHDL dependency, tested on the fork; spec: tighter hooks)*

* Core has **no** probe dependency, so it runs identically on Questa and stock simulators.
* On fork NVC (`+probe-waveonerror`), because `tbf` stops at the first failure with an `error` report,
  `nvc -r --wave=fail.fst --wave-on-error=20us` leaves the failure window in `fail.fst`.
  `probe run-nvc` / `probe triage` use the same path. `tbf_summary.json` sits next to it.
* *(spec)* `tbf_probe_pkg`, compiled only when library `probe` exists: on failure calls `p_dump_tree`,
  a driver trace for the failing signal path (fork driver query, not yet checked against tbf), and adds the probe artefact paths
  to the JSON. Kept out of the core so that the core stays portable.

## 4. Simulator compatibility notes

The matrix is the original prototype pass. Questa 2025.2 has since run the current `run_all.sh` list, including binary IO in `tb_tbf_vec` and `tb_tbf_tbv2`. Current numbers are in [QUESTA.md](QUESTA.md).

| Feature | GHDL 5.0 | NVC 1.23 stock | NVC fork c90e3f517 | Questa |
|---|---|---|---|---|
| Protected types (non generic) | ok | ok | ok | ok (long supported) |
| Generic package with protected type and generic type | not in `src/` | not in `src/` | not in `src/` | not in `src/`; older Questa have had bugs, so the core avoids it |
| `integer_vector` / `real_vector` | ok | ok | ok | ok |
| Unconstrained function return from protected type | ok | ok | ok | ok in principle (not run here) |
| `file of character` binary IO | ok | ok | ok | ok (`tb_tbf_vec`, `tb_tbf_tbv2`) |
| `'path_name` of a signal formal | formal only | formal only | formal only | formal only (LRM) |
| External names `<<signal ...>>` | ok | ok | ok | partial in older versions, so core never needs them |
| `std.env.finish(status)` exit code | ok | ok | ok | `finish` ends the run; exit code per `-onfinish` / `quit -code` |
| `to_string` for slv, time | ok | ok | ok | ok (2008) |
| Concurrent procedure call with `wait` | ok | ok | ok | ok |
| Shared variable of a protected type declared in the *same* package as the type | warns | **error** | **error** | not run here; declare it in the next package (the core does) |
| Function returning a 65,536-element array | **fails** (default 128 kB temporary stack) | ok | ok | not run here; fill big vectors in the calling process |
| `-frelaxed` (GHDL) | used by the runner, as the rest of the repo does | n/a | n/a | n/a |

Rules the core follows: no external names, no VHDL-2019 syntax, no generics on protected types, no
`file` inside a protected type (not allowed), no `now` in a default parameter (NVC rejects it), no
`'instance_name` tricks, flat `std_logic_vector` over `unsigned` at API boundaries.

## 4a. Prototype results

Historical result from the original prototype (`feat/vhdl-tbfw`, since merged to `main`); `run_all.sh` has grown since. It then ran 6 testbenches and 6 deliberate-failure variants on GHDL 5.0.1,
NVC 1.23.0 stock and the NVC fork `c90e3f517` (1.24-devel): 36 of 36 as expected. The 6 passing tbs are
core, queue/scoreboard, wishbone BFM (registered and combinational ack), vectors (FIR/DFT/sine/LFSR vs
Python-generated goldens, binary round trip incl. integer extremes, 65,536-word copy), `timer_ctrl` over
wishbone, and `byte_fifo` with producer/consumer processes and a scoreboard. Mutation check: changing
`timer_ctrl`'s PWM compare from `<` to `<=` makes `tb_tbf_timer` fail with
`o_PWM0 high clocks per period: expected 3, got 4`.

The current bench list and deliberate-fail generics are the arrays in `run_all.sh` (see `run_all.sh`; this section does not restate a count). `lib/timer/tb/tb_tbf_timer_ctrl.vhd` and `lib/eth/tb/tb_tbf_udp_cap_rle.vhd` live in the host tree, not in this checkout. `pytests/test_migrated_timer.py` and `pytests/test_migrated_rle.py` cover them on the host gate.

Questa results are in [QUESTA.md](QUESTA.md). There is still no `tbf_probe_pkg`. The OSVVM adapter and the VUnit migration stand-in are optional and live under `adapters/`.

probe on the fork: `probe run-nvc` compiles and runs the tbf testbenches unchanged (tbf flattened into library
`work`), the failure stops the run at the failing check, and `nvc -r --wave=fail.fst --wave-on-error=20us`
leaves an FST whose last timestamp is the failure time (1026 ns for the timer fault). `probe triage` /
`probe report` are VUnit-oriented and were not tried on tbf.

## 5. Honest comparison with cocotb

Where tbf is better: runs on anything that compiles VHDL-2008, **no bridge** (no FLI/VHPI, no Python at
run time, no `LIBPYTHON`), one binary to start, same behaviour on every simulator, simulation speed is
native (cocotb pays a context switch per await), also works as a plain VHDL testbench next to RTL in a
vendor flow, failure summaries are available as JSON with no tooling.

Where tbf is worse or equal: cocotb still has the wider Python ecosystem (Hypothesis, arbitrary
coroutines, `Timer`/`Edge` on any signal, plusargs). tbf reaches Python in lock-step through
`tbf_py_pkg` ([COSIM_GUIDE.md](COSIM_GUIDE.md)), spawns work on a fixed worker pool
([TASKS.md](TASKS.md)), and draws constrained-random stimulus from `tbf_rand_pkg`
([RAND.md](RAND.md)) with an optional OSVVM adapter. Fork/join of pre-declared processes remains
a barrier. Signal names are strings. Reaching into DUT internals needs external names or a simulator
feature (probe on NVC does it better than either).

Verdict: for RTL block and bus-level self-checking tests, plus golden vectors from offline Python,
tbf is the simpler and more robust choice, especially where cocotb's VHDL bridge is the problem.
For testbenches that are mostly software (protocol stacks, network models, ML), cocotb stays ahead.

## 6. Runner

Shipped on `main` through `d6d2fba`: JUnit output (`--junit-xml`); the `vunit_lib` stand-in (`test_suite` / `run` / `check` / `check_equal`); `tbf gen shadow`; the cross-simulator verdict gate (`tbf verify xsim`); per-test isolation, `-k` filters, and `--list-tests`; automatic compile ordering; elaboration cache, verdict memo, and `--affected-since`; bus drivers for Wishbone, AXI-Stream, AXI-Lite, APB, Avalon-MM, UART, SPI, and I2C; monitors for Wishbone, AXI-Lite, and AXI-Stream; `tbf gen tb` and `--regs`; `--wave` / `--gui`; Questa Starter single-session support. tbf-only: `verify` modes (fuzz, shrink, fault, metamorphic, bisect), Python cosim, HIL, lockstep, and compact LLM output.

Still *(spec)*, and not in `src/`: `tbf_probe_pkg`. (CSV/JSON readers, DSP/NN helpers, and the generic typed queue shipped in `tbf_csv_pkg`, `tbf_json_pkg`, `tbf_dsp_pkg`, and `tbf_gen_queue_pkg`.)

## Next phase

No dates.

- **(A)** *Shipped (harness + suite)*: 65-name synthetic rerun suite (`tb_tbf_rerun_suite`), timing harness (`scripts/bench_rerun.py`), and VUnit twin (`adapters/examples/tb_vunit_rerun_suite.vhd`).
- **(B)** *Shipped (shim)*: `adapters/vunit_compat/` extended with `runner_cfg_default`, `test_runner_watchdog`, `logging_pkg` (`info`/`debug`/`warning`/`error`/`failure`), `check_relation`, `check_match`, `queue_pkg` (`queue_t`), and `integer_array_pkg` (`integer_array_t`).
- **(C)** *Shipped (CLI + JUnit)*: `tbf run --repeat N` flake report and JUnit `tbf_repeat` / `tbf_flaky` properties; default cross-sim + flake gate integration remains.
- **(D)** *Shipped*: sparse byte memory model (`tbf_mem_pkg`), AXI4-Lite slave responder (`tbf_axil_slave_pkg`), and AXI4 burst slave responder (`tbf_axi4_slave_pkg`).

## 7. Keyed out-of-order scoreboard

`tbf_sb_pkg` (library `tbf`) provides protected type `t_sb_ooo` for pipelined bridges, arbiters and packet paths where responses return under a tag and not in issue order. Declare `shared variable sb : t_sb_ooo;`. It uses `tbf_pkg` checks and the same finish registration as `t_tbf_sb` in `tbf_queue_pkg`.

`init(name)` clears expectations and latency stats and registers the board (first call only). `expect(key, data)` and `expect(key, data, t)` push a beat. `data` is `std_logic_vector` (any width) or `integer` (stored as 32-bit signed). Omitting `t` stamps the beat at the call. The same key may be expected more than once; beats for one key stay in FIFO order. `observe` with the same overloads pops the oldest outstanding beat of that key, compares through `check_eq` (the `what` string is `<name> key <k>`, so a mismatch FAIL line carries path, expected and actual), and records latency `t_observe - t_expect`. An unknown key fails with `scoreboard <name>: unexpected key <k>`.

`outstanding` is the number of beats not yet observed. `check_empty` fails when that count is non-zero and lists up to eight leftover keys (`scoreboard <name>: <n> expected items never seen keys <k> ...`). It marks the board drained so `tbf_finish` does not report the same leftover again. `no_drain_at_finish` opts the board out of the finish rule. If `check_empty` is not called, `tbf_finish` still fails a board that has outstanding beats, with what `scoreboard_drain`.

Latency getters are `count`, `min_lat`, `max_lat` and `mean_lat` (`time`; mean is the truncated average, so `min_lat <= mean_lat <= max_lat` for the recorded samples). `report_stats` prints them with `tbf_info`. `clear` frees every key and beat. Nothing in the package returns an access value. `examples/tb_tbf_sb.vhd` issues 500 tagged beats with random delays from `tbf_rand_pkg`. `g_FAIL` 1, 2 and 3 are a data mismatch, a missing response, and an unexpected key.

## 8. AXI-Stream (`tbf_axis_pkg`)

`tbf_axis_send` drives one frame on `tvalid` / `tdata` / `tlast` (optional `tkeep`, held at all-ones for every beat). The frame is an `integer_vector`, one integer per beat, resized with `to_signed` onto `tdata`'s port width. The BFM presents a beat only while it is the current beat, waits until `tready` is high on a rising edge, then drops `tvalid`. `throttle_pct` is an integer percent in 0..99: the chance of inserting an extra idle cycle before the beat (`t_tbf_rand.chance`). Zero means `tvalid` stays high for the whole frame. A value above 99 calls `tbf_fail` with `throttle_pct N is above 99` and does not enter the stall loop (`tb_tbf_axis` `g_FAIL=3`). The caller owns the `t_tbf_rand` variable (one process) and seeds it; the package prints nothing.

`tbf_axis_recv` is the sink: same throttle on `tready`, capture until `tlast` into a caller-sized `integer_vector`, and return the beat count. A second overload reads `tkeep` so a bus that has the port can be connected; the scoreboard checks data and `tlast`, not keep. Both BFMs restore `cur_task` around every `wait`, same as `tbf_wb_pkg.p_wait_ack`.

`t_tbf_axis_sb` is an in-order frame scoreboard (`init`, `push` of the expected `integer_vector`, `compare` of the captured frame). The first differing beat is reported as `beat <index>` with both values. A different length is reported as `tlast index` (last-beat position). `check_empty` marks the board drained. Otherwise `tbf_finish` uses the same `scoreboard_drain` rule as `t_tbf_sb` when frames are still queued. `no_drain_at_finish` opts out. See `examples/tb_tbf_axis.vhd`: source, 8-deep slice, sink, 20 frames at 0% throttle and 20 at 50%. `g_FAIL=1` flips a beat, `g_FAIL=2` strips one `tlast`.

## 9. UART BFM

`tbf_uart_pkg` (library `tbf`) drives and checks an 8-bit LSB-first UART wire. `tbf_uart_send(ser, byte, bit_time, parity, stop_bits, stop_level)` and `tbf_uart_expect(ser, expected, bit_time, timeout, parity, stop_bits, what)` take one `std_logic_vector(7 downto 0)` or an `integer_vector` of bytes (0..255). Parity is `UART_PARITY_NONE` (default), `UART_PARITY_EVEN`, or `UART_PARITY_ODD`. `stop_bits` is 1 or 2. The formal is `ser` so it does not hide `textio.line`. Each `wait` saves and restores `cur_task` the same way as `tbf_wb_pkg.p_wait_ack`.

Expect waits for the falling start edge (or `tbf_fail` on timeout), then samples at mid-bit. Start, data, parity, and each stop bit go through `check_eq`, so a mismatch FAIL line carries expected and actual. `stop_level` on send defaults to `'1'`; `'0'` is a framing error the expect procedure reports as `what/stop`.

`examples/tb_tbf_uart.vhd` instantiates the house `uart_ctrl` with `byte_fifo` on the TX and RX paths. The bench programs CTRL, DIV, TX, RX and STAT through `tbf_wb_pkg` and checks the wire with `tbf_uart_pkg` (8N1, bit time = DIV clocks). `g_FAIL=1` expects `0x00` when the transmitter sent `0x55`. `g_FAIL=2` drives a stop bit of 0. `run.sh` compiles `uart_ctrl.vhd` and `byte_fifo.vhd` with this bench.

## 10. I2C BFM

`tbf_i2c_pkg` (library `tbf`) is a 7-bit I2C target, not a second master. Call `tbf_i2c_target(scl, sda, addr7, dev, done)` concurrently. `sda` is open-drain: the procedure drives `'0'` or releases `'H'`. The bench adds an `'H'` pull-up and maps the master `o_Sda`/`o_Scl` (`'0'` drive, `'1'` release) to `'0'` or `'Z'` on the same resolved nets. A matching address is ACKed; any other address is NACKed and the data byte is skipped. One data byte per START, which is what `i2c_master` issues. Writes are appended to a 16-byte log and copied into the same memory index. Reads are driven from that memory (`load`, `set_rptr`) and the driven byte is logged. `done` pulses after the transaction.

`tbf_i2c_expect_write` / `tbf_i2c_expect_read` wait for `done` until that log index exists, then `check_eq`. The wait saves and restores `cur_task` the same way as `tbf_wb_pkg.p_wait_ack`. The target procedure does not touch the task name: it runs as its own process, and the name is one shared slot. A timeout is `tbf_fail`.

`examples/tb_tbf_i2c.vhd` is the house `i2c_master` (compiled by `run.sh` from `lib/i2c/rtl/i2c_master.vhd`) programmed with `tbf_wb_pkg` (DIV, ADDR, DATA, CTRL). Pass: write `0x42` to address `0x50`, read `0x5A`, then an absent address whose STAT `RXACK` is 1. `g_FAIL=1` expects the written byte to be `0x00`. `g_FAIL=2` still addresses the absent target but expects `RXACK` 0, so the NACK is a `check_eq` FAIL. The shared `t_tbf_i2c_dev` sits in the bench, not in the package that declares the type.

## 11. SPI BFM

`tbf_spi_pkg` (library `tbf`) is an 8-bit MSB-first SPI pin BFM. Bytes are `std_logic_vector` values whose length is a multiple of 8 (the first byte is the left end). `tbf_spi_slave` answers a DUT master: it waits for `cs_n` low, drives `miso` from `tx`, and returns captured MOSI in `rx`. `cpol`/`cpha` pick the sample edge. It sees `sclk` in the delta after the pin changes, so one sysclk of half-period is enough for `spi_master` (`DIV >= 1`). `tbf_spi_master` drives `sclk`, `mosi` and `cs_n` and returns MISO. `half_clks` is the number of `clk` rises between SCLK edges; the house `spi_slave` 2FF-syncs the pins, so use at least 8. Each byte has its own CS pulse.

`tbf_spi_expect_mosi` and `tbf_spi_expect_miso` are those transfers plus `check_eq`, so a mismatch FAIL line carries expected, actual and time. Timeouts use `tbf_fail`. Every wait saves and restores `cur_task` the same way as `tbf_wb_pkg.p_wait_ack`.

`examples/tb_tbf_spi.vhd` programs the house `spi_master` through `tbf_wb_pkg` (DIV=2, MODE, DATA) and answers it in modes 0–3, then clocks the house `spi_slave` (mode 0 only) from the master BFM. `run.sh` compiles both RTL files with this bench. `g_FAIL=1` expects MOSI `0x00` when the master sent `0xA5`. `g_FAIL=2` expects MISO `0x00` when the slave drove `0x3C`.

## 12. Phase 5 / Event log

`tbf_evt_pkg` (library `tbf`) is the timestamped bus Phase 5 monitors and endpoints post to. It is not the 32-deep flight recorder in `tbf_ctrl_pkg` (`recent_events` in `tbf_summary.json`). `tbf_ctrl_pkg` does not use this package, so the summary file has no `events` key. `tbf_evt_dump` is the contract: one stdout line per retained event, `TBF EVT t_ns=<ns> src=<s> kind=<k> val=<n>`. Python reads those lines. `t_ns` is printed with the same seconds-plus-remainder conversion as `tbf_ctrl_pkg`'s nanosecond image, so a stamp past 2.147 s stays exact.

`c_tbf_evt_cap` is 4096. The ring keeps that many newest events. `tbf_evt_count` is how many `tbf_evt_post` calls have happened since `tbf_evt_clear` (including overwritten ones). `tbf_evt_dropped` is how many were overwritten. Absolute indices run from `tbf_evt_dropped` through `tbf_evt_count - 1` while the log is full, and from 0 otherwise. `tbf_evt_get` outside that window calls `tbf_fail`.

`tbf_evt_post(src, kind, value := 0)` stamps `now`. `src` and `kind` are truncated to 24 characters. `tbf_evt_find(src, kind, from_idx, idx_found, found)` walks forward from `from_idx` (or the oldest retained index, whichever is later). An empty `src` or empty `kind` is a wildcard. `tbf_evt_delta(src1, kind1, src2, kind2)` is the time from the first `src1.kind1` to the next `src2.kind2`, or `-1 ns` when that pair is absent.

`tbf_evt_expect_seq(names, within := time'high)` takes a comma-separated list of `src.kind` items. From the read cursor it requires each item in order. Other events may sit between them. `within` bounds every later match to the first match's timestamp plus `within` (`time'high` leaves the bound off). The cursor then sits just after the last match. A miss calls `check_true` so the TBF FAIL line names that item and the time. `tbf_evt_cursor_reset` puts the cursor back at the oldest retained index. `tbf_evt_clear` drops the ring, the counts, and the cursor (warm-rig reset).

`examples/tb_tbf_evt.vhd` posts `mon.start`, `ep.beat`, `mon.stop`, then `mon.late` after 2.2 s, checks get/find/delta/expect, dumps, clears, posts 5000 events (`tbf_evt_dropped` = 904), and clears again. `g_FAIL=1` expects `mon.missing`. `g_FAIL=2` gets index 5 when only index 0 is retained.

### Observation monitors (`tbf_mon_pkg`)

`tbf_mon_pkg` (library `tbf`, analysed after `tbf_evt_pkg`) holds pure VHDL-2008 observation monitors for Layer 1 (no Python). Each monitor is a procedure with signal parameters and internal waits. Put one call directly in an architecture: a concurrent procedure call is one process. Monitors never keep the simulation alive; `tbf_finish` ends it as usual.

A registry (`c_tbf_mon_cap` = 64 monitors) maps a monitor name (24 characters kept) to armed, checks and trips. A monitor registers itself on first use and starts armed. `tbf_mon_arm(name)`, `tbf_mon_disarm(name)`, `tbf_mon_is_armed`, `tbf_mon_checks`, `tbf_mon_trips`, `tbf_mon_total_trips` and `tbf_mon_report` (one `TBF MON name=<n> checks=<c> trips=<t> armed=<b>` note per monitor) work by name, also at run time. A disarmed monitor neither counts a check nor trips.

A trip posts `<name>.trip` to `tbf_evt_pkg` and calls `tbf_fail` with `mon <name> <kind>: <what> (tripped at <t> ns)`, so the `TBF FAIL` line, `first_fail_ns` and `failures[0]` name the monitor and the exact time.

| Monitor | Property | Trips at |
|---|---|---|
| `tbf_mon_forbid(name, clk, cond)` (`std_logic` or `boolean`) | `cond` never '1' on a rising `clk` edge | that clk edge |
| `tbf_mon_window(name, clk, trigger, response, min_cycles, max_cycles)` | `response` is '1' at clk edge `min..max` after a rising `trigger` (edge 1 = first rising clk edge after the trigger; triggers inside a running window are ignored) | the early edge, or edge `max_cycles` |
| `tbf_mon_window(name, trigger, response, t_min, t_max)` | a rising `response` within `[t_min, t_max]` of a rising `trigger` | the early edge, or exactly trigger + `t_max` |
| `tbf_mon_window_pipe(..., t_min, t_max, depth)` (also a cycles overload) | each rising `trigger` pushes a deadline; each rising `response` pops the oldest (overlapping in-flight, default depth 8) | late at the deadline, early at the response, overflow at the extra trigger |
| `tbf_mon_quiet_window(name, trigger, sig, t_quiet)` | after a rising `trigger`, `sig` stays at its start value for `t_quiet` | a change before the window ends |
| `tbf_mon_cycle_time(name, sig, t_min, t_max)` | consecutive rising edges of `sig` are `[t_min, t_max]` apart | the early edge, or exactly last edge + `t_max` |
| `tbf_mon_stable(name, sig, qualifier)` (vector or bit) | `sig` does not change while `qualifier` = '1'; a qualifier window that ends clean is one check | the change |
| `tbf_mon_pulse_width(name, sig, t_min, t_max)` | a high pulse lasts `[t_min, t_max]` | the falling edge, or exactly rise + `t_max` |
| `tbf_mon_wb(name, clk, m2s, s2m, timeout)` (also flat `cyc/stb/we/addr/wdata/sel/ack`) | control lines `cyc`, `stb`, `we`, `ack` (and `sel` while `stb` is high) are 0 or 1; `stb` and `ack` are high only while `cyc` is high; `addr`/`we`/`wdata`/`sel` stay put while `stb` is held with `ack` low; that hold lasts fewer than `timeout` rising edges (default 64). A pipelined `ack` with `stb` low and `cyc` high is legal | the rising `clk` edge of the fault |
| `tbf_mon_axil(name, clk, m2s, s2m, timeout)` (also flat ready/valid and payload pins) | `awvalid`/`awready`, `wvalid`/`wready`, `bvalid`/`bready`, `arvalid`/`arready`, `rvalid`/`rready` are 0 or 1; `awprot`, `wstrb`, `bresp`, `arprot` and `rresp` are 0 or 1 while that channel's valid is high; valid stays high and its payload stays put until ready; that hold lasts fewer than `timeout` rising edges (default 64). A same-cycle valid and ready is legal | the rising `clk` edge of the fault |
| `tbf_mon_axis(name, clk, tvalid, tready, tdata, tlast, timeout)` | `tvalid` and `tready` are 0 or 1; `tlast` is 0 or 1 while `tvalid` is high; `tvalid` stays high and `tdata`/`tlast` stay put while `tvalid` is held with `tready` low; that hold lasts fewer than `timeout` rising edges (default 64). A same-cycle `tvalid` and `tready` is legal | the rising `clk` edge of the fault |

Clock-based checks sample at the clock edge like RTL does. A cycle-time monitor trips when the signal stops for longer than `t_max`; disarm it (or call `tbf_finish`) before a deliberate stop.

`examples/tb_tbf_mon.vhd` runs one legal stimulus per class and disarms `dis_forbid` over a window in which it would trip (checks and trips stay unchanged). `g_FAIL` 1..10 plants one violation each (forbid, window late/early in cycles, cycle_time short/long, stable, pulse_width short/long, window late/early in time). `g_FAIL` 11..14 plant one Wishbone fault each (ack X, stb without cyc, request changed while stb is held, ack timeout). `g_FAIL` 15..18 plant one AXI4-Lite fault each (awvalid X, awaddr changed while awvalid is held, wvalid dropped before wready, arvalid stall timeout). `g_FAIL` 19..23 plant one AXI-Stream fault each (tvalid X, tdata changed while tvalid is held, tlast changed while tvalid is held, tvalid dropped before tready, tvalid stall timeout). `pytests/test_mon_times.py` asserts the monitor name, kind and exact trip time per case on every simulator.

### Endpoint contract (`tbf_ep_pkg`)

An endpoint is one or more concurrent procedure calls (in their own `tbf_ep_*_pkg`) that share an endpoint name (24 characters kept; up to `c_tbf_ep_cap` = 32 endpoints). `tbf_ep_pkg` fixes the contract, in three parts:

- **take_cmd**: `tbf_ep_cmd(name, line)` enqueues a command line and returns at once. The endpoint polls `tbf_ep_pending(name)` on its clock and pulls the next line with `tbf_ep_take(name)`. A command line is plain text, `<op> <arg> <arg> ...`, with decimal or `0x` integers and hex byte strings. `tbf_ep_token(line, n)`, `tbf_ep_int(line, n, dflt)`, `tbf_ep_bytes(line, n)` (first hex pair is the leftmost byte) and `tbf_ep_hex(v)` parse and print them. A bad token calls `tbf_fail`.
- **drive**: the endpoint drives or samples its pins with the existing BFM procedures. Python codecs own framing, CRC and pretty-printing, so the VHDL stays at the PHY or link.
- **post_evt**: `tbf_ep_post(name, kind, value)` posts `name.kind` to `tbf_evt_pkg`.

While it runs a command the endpoint calls `tbf_ep_busy(name, true)` and at the end `tbf_ep_busy(name, false)`. `tbf_ep_is_idle(name)` is "queue empty and not busy". The rig or testbench enqueues commands on many endpoints and then waits with `tbf_ep_wait_idle(name, timeout)` or `tbf_ep_wait_all_idle(timeout)` (a timeout calls `tbf_fail`), so the endpoints run concurrently. Those waits wake on the `tbf_ep_done` doorbell (`poll` is a missed-pulse fallback). `tbf_ep_clear_all` empties every queue and busy flag (warm-rig reset).

`examples/tb_tbf_ep.vhd` covers parsing, FIFO order, busy/idle, a small endpoint process, name truncation and clear. `g_FAIL=1` makes the endpoint never finish (wait_idle timeout), `g_FAIL=2` passes a bad hex token.

### tbf-flow (endpoints, rig, Python)

The UART, Wishbone, AXI-Stream, pin and RMII endpoints, the warm-rig script and `RIG_RESET`, and the Python flow engine are specified in `docs/FLOW.md`. They follow the endpoint contract above. A passing endpoint `expect*` counts as a check.

### HAL, blobs and events (L1)

`tbf_hal_pkg` is the frozen portability seam. The CLI compiles either
`tbf_hal_portable_body.vhd` (GHDL, Questa, stock NVC, and fork NVC without
`--tbf-abi`) or `tbf_hal_nvc_body.vhd` (fork NVC with `--accel on` or `auto`
when `nvc --tbf-abi` is present). A missing ABI falls back to the portable
body with a warning. See [HAL.md](HAL.md) and [TBF_ABI.md](TBF_ABI.md).

`tbf_blob_pkg` stores byte payloads by id so a 1518-byte Ethernet frame does
not have to travel as hex on a rig script line. RMII `tx` / `expect` accept
`blob:<id>`. `tbf_evt_post` takes an optional `blob_id` and immediately
streams/flushes each event to `tbf_events.jsonl` (`tbf_evt_set_jsonl` redirects
or disables `""`, `tbf_evt_flush` flushes/creates the live file, and
`tbf_evt_dump_jsonl` snapshots the ring buffer).

The portable `tbf_binio_pkg` f64 pack hoists `c_Pows` / `c_InvPows` and
writes bytes directly. A 40k-sample TBV2 round trip is bit-exact and
measurably faster than the previous integer-scaling path; sub-millisecond
times still need the fork shared-memory path (F1 / L3).
