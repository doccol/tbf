# tbf: closing the three weak spots against cocotb

Status: the three spots below are in the core. The probes under `probes/` remain experiments. They are not part of the gates. Probes live in `probes/` and run with `probes/run_probes.sh`.

| Spot | In core now | Write-up |
|---|---|---|
| Python libraries | `tbf_cosim` session and pipes (`py/tbf_cosim/session.py`), Windows named pipes (`WinPipeTransport` in `py/tbf_cosim/server.py`), file transport that reads the request once per poll, TBV2 binary vectors (`tbf_binio_pkg`, `tbf_vec.py`), batch helpers `tbf_cosim.batch`, pytest plugin | [COSIM_GUIDE.md](../COSIM_GUIDE.md) |
| Dynamic tasks | `tbf_task_pkg` and the shared Wishbone queue `tbf_wbq_pkg` (byte enables and classic bursts) | [TASKS.md](../TASKS.md) |
| Constrained random | `tbf_rand_pkg` (Lehmer, randc, flat bins) and coverage v2 (named points, one 2D cross, JSON `coverage` array). Optional OSVVM bridge: [ADAPTERS.md](../ADAPTERS.md) | [RAND.md](../RAND.md), [SPEC.md](../SPEC.md) |

## What shipped

| Piece | Where |
|---|---|
| Lock-step Python, pipes, file mode, TBV2, batch | [COSIM_GUIDE.md](../COSIM_GUIDE.md) |
| Worker pool, kill, join, Wishbone owner | [TASKS.md](../TASKS.md) |
| Seeds, distributions, coverage v2 | [RAND.md](../RAND.md) |
| Package list and bus BFMs | [SPEC.md](../SPEC.md) |

## original analysis (historical)

**Proof level reached:** self-checking simulation on GHDL 5.0.1 (mcode), stock NVC 1.23.0 and the fork NVC
(probe-linux-x86_64). 19 of 19 probe runs pass (6 probes x 3 simulators, plus the pytest wrapper with
13 tests). Not reached: Questa/Riviera (Questa is only on the laptop and was not part of this task),
Windows, vendor timing and hardware. Timing and hardware do not apply to testbench code.

Setup used for every number below: Linux box, 8 cores, Python 3.13, NumPy 2.5.5, pytest 9.1.1.

## 1. Python's libraries (NumPy, ML, pytest, networking)

### Options

| Option | How | Portable across GHDL / NVC / Questa | Risk | Verdict |
|---|---|---|---|---|
| A. Offline golden files (exists) | Python writes TBV1 files, VHDL reads them | Yes, plain file I/O | None. No live Python. | Keep as the default for big, fixed data |
| B. textio request/response over named pipes | VHDL opens the pipe per message, Python answers | Probe: GHDL, NVC, fork NVC pass. Questa expected to work on Linux (plain `fopen`), not tried | Blocks forever if Python is gone, so the harness needs a wall-clock timeout | **Recommended live channel on Linux** |
| C. Same, but plain files with polling | VHDL writes `<seq> <msg>`, Python replaces the response file atomically | Probe: GHDL, NVC, fork NVC pass. Needs nothing OS-specific, so it is the Windows fallback | ~8x slower than pipes, busy-waits | **Recommended fallback, Windows and unknown simulators** |
| D. Pipes with persistent handles | Keep both files open across calls | Not usable in the probe: NVC hung (no flush after `writeline`), GHDL saw EOF at once. VHDL-2008 has no `flush` | Simulator-specific buffering | Rejected |
| E. VHPIDIRECT / foreign C shim | VHDL calls a C function, C talks to Python | NVC and fork NVC pass with `--load libshim.so`. **GHDL mcode (this box's build) cannot bind user symbols at all** (`PROGRAM_ERROR` in `simul-vhdl_compile`, also with `LD_PRELOAD` and `--vpi`). A gcc or llvm GHDL build would work. Questa needs a different, FLI-based attribute | Re-creates the bridge we are avoiding, with a different attribute per simulator | Reject for tbf. Optional extra for NVC only |
| F. Fork NVC probe VHPI hooks | probe peeks and pokes signals by name | Fork only | Not portable by design | Use for debug, not for the framework. Gives the cocotb-style `dut.sig` peek and poke that tbf lacks |
| G. pytest wrapper | pytest builds and runs the sim, parses `tbf_summary.json`, runs handlers in-process | Any simulator on the command line | None. Pure Python | **Recommended, combined with B or C** |

### Recommendation

Use B with C as fallback, driven from pytest (G). VHDL calls Python only for what Python is good at
(NumPy reference results, ML model output, protocol stacks, sockets), in lock-step. Simulation time does not
advance during a call, so runs stay deterministic as long as the handler is. Keep A for large fixed vectors.

Do not use persistent handles (D). Do not add a C shim to the framework (E).

### API sketch

```vhdl
-- VHDL side
library tbf;  use tbf.tbf_pkg.all;  use tbf.tbf_cosim_pkg.all;
...
x := py_real("FFT 64 3");                      -- NumPy |FFT[3]|
check_near(x, 32.0, 0.001, "numpy |FFT[3]|");
check_eq(py_int("SATADD 200 100"), 255, "python reference model");
py_vec_out("FIR", samples);  py_vec_in(expected);  -- bulk helpers, text lines
```
```python
# pytest side
def test_fir(sim, tbf):                 # fixtures: sim name, work dir, cosim server
    @tbf.py("FFT")
    def _fft(n, k): return abs(np.fft.fft(...)[int(k)])
    tbf.run("tb_fir")                   # builds, runs, collects tbf_summary.json
    assert tbf.summary.failures == 0
```

### Probe evidence

* `probes/cosim/run_fifo.sh <sim> 20000`: 20 004 round trips, results correct, including a NumPy FFT
  (`|FFT[3]| = 32.000000`) and an int64 dot product.

  | Sim | Round trips | Wall time | Per call |
  |---|---|---|---|
  | GHDL | 20 005 | 0.44 s | 22 us |
  | NVC | 20 005 | 0.83 s | 41 us |
  | fork NVC | 20 005 | 0.58 s | 29 us |
* `probes/cosim/run_file.sh <sim> 2000`: GHDL 0.64 s, NVC 0.68 s, fork 0.77 s for 2 003 calls, so 0.3 to 0.4 ms
  per call (dominated by the 0.2 ms Python poll).
* `probes/pytest/test_tbf_probes.py`: Python handlers run in-process in a thread. `tb_cosim_tbf` makes tbf
  `check_near` and `check_eq` calls against live NumPy values on all three simulators. A deliberately wrong
  expectation stops the run at the first failing check and `tbf_summary.json` records the failure.
* `probes/ffi/run_ffi.sh`: GHDL mcode FAIL, NVC PASS, fork PASS.

### Effort and proof

* Promote `tbf_cosim_pkg` (typed `py_int`, `py_real`, vector and string calls, error replies as `ERR ...`, a
  wall-clock timeout in the harness) plus `tbf_cosim.py` and a pytest plugin (fixtures, handler registry,
  summary collection, per-simulator parametrization): **2 to 3 agent-days**.
* Windows run (named pipes via `\\.\pipe\...` untested, polling mode expected to work): 0.5 day.
* Questa run on the laptop (needs per-command approval): 0.5 day.
* Proof: self-checking sim on GHDL, NVC and fork on Linux and Windows, then Questa. A negative test must show
  that a dead Python process ends in a harness timeout and not a hang.

### Risks to remember

* A crashed Python leaves the simulator blocked inside `file_open`. The harness must own the timeout.
* Lock-step calls are slow compared with pure VHDL (about 30 us each). Do not call per clock cycle, call per
  transaction or per vector.
* Questa's file I/O on pipes is unverified.

## 2. Starting tasks on the fly (dynamic start and kill)

### Options

| Option | Fit | Verdict |
|---|---|---|
| Worker pool plus command queue in a protected object (probe) | Plain VHDL-2008, any simulator. Spawn enqueues, an idle worker takes the job at the next clock edge | **Recommended** |
| UVVM VVC style | Same idea with a central sequencer and per-interface VVCs. Heavy boilerplate | Take the idea, not the code |
| VUnit `com` message passing | Needs actors and the VUnit runner. Still static processes | Optional adapter later |
| Protected-type task descriptors | Needed anyway: the descriptor is how the pool stores kind, arg and result | Part of the recommendation |
| Kill through event or abort flag | Only cooperative kill is possible in VHDL | Part of the recommendation |
| VHDL-2019 | No dynamic processes and no procedure references. Nothing helps here | Rejected |
| True preemptive kill | Not possible in any simulator-neutral way | Document the limit |

### Recommendation

A pool of N worker processes written once with a `generate` loop, a job queue in a protected object, and
cooperative kill. Spawning more tasks than workers queues the extra ones, which also gives UVVM-like
back-pressure. A task starts at the **next clock edge** after `tbf_spawn`. A kill is seen at the task's next
`tbf_tick`. This matches cocotb's `start_soon` well enough: started tasks run concurrently, can be joined,
return a value and can be killed.

One real limit the probe found: a process that drives a signal owns a driver, so workers cannot all drive the
same pin. Two ways around it. Tasks drive their own per-slot signals (the probe does this), or, better for
real designs, tasks submit transactions to the bus model that owns the pins (the Wishbone BFM already works
like that), so tasks never drive DUT pins directly.

### API sketch (this is what the probe implements)

```vhdl
-- once per testbench
g_Workers : for i in 0 to c_Workers - 1 generate
  p_Worker : process
    variable v_Job : t_tbf_job;
  begin
    tbf_worker_wait(w_Clk, v_Job);              -- blocks until a job is queued
    case v_Job.kind is
      when 1 => while tbf_alive(v_Job) loop tbf_tick(w_Clk); ... end loop;   -- monitor
      when 2 => for k in 1 to v_Job.arg loop tbf_tick(w_Clk); end loop; check_eq(...);
    end case;
    tbf_worker_done(v_Job, result);
  end process;
end generate;

-- in a test
tbf_spawn(1, 0, h_Mon);         -- like cocotb.start_soon
tbf_spawn(2, 5, h_A);           -- queued if all workers are busy
tbf_settle;                     -- let same-edge workers run (see below)
tbf_kill(h_Mon);  tbf_join(w_Clk, h_Mon);
check_eq(tbf_task_result(h_A), 5, "A result");
tbf_join_all(w_Clk);
```

### Probe evidence

`probes/tasks/tb_tasks.vhd`: 3 workers, 5 spawns (two queue and start as workers free), a monitor killed
while running, a queued task killed before it starts, and worker reuse. 18 checks pass on GHDL, NVC and fork
NVC. With `g_FAIL=1` a check inside a worker fails and the run stops with
`TBF FAIL tb_tasks.spawn_queue_join @ 55 ns  task2 cycles: expected 6, got 5` on all three, and the fork
`tbf_summary.json` records it.

The probe also found a real portability trap. GHDL and NVC wake processes that wait on the same edge in a
different order. The first version passed on NVC and failed on GHDL (`running after spawn: expected 3, got 0`)
because the test read the pool at the same edge the workers took their jobs. `tbf_settle` (one `wait for 0 ns`)
fixes it, and any serious test that observes worker effects must use it or wait one more edge.

### Effort and proof

* Promote `tbf_task_pkg` into the core, hook task failures into `tbf_ctrl` (task name in the failure line and
  JSON), add `tbf_spawn_after(delay)`, a `tbf_cmdq` for the transaction style, and a worked example with the
  Wishbone BFM: **1.5 to 2 agent-days**.
* Proof: the existing `tb_tasks` on all three simulators with pass and deliberate-fail variants, plus a stress
  test (hundreds of spawns, kills at the same edge as a spawn, a kill of an already finished task), then Questa.

### Risks to remember

* Kill is cooperative. A task stuck in a long plain `wait for` cannot be killed. Helpers must check
  `tbf_alive`, and long waits should use `tbf_tick`.
* Pool size is fixed at elaboration. The handle table is 4096 entries and is not recycled. Both are
  documented limits.
* Idle workers poll the clock edge, which is cheap but not free on very long runs.

## 3. Constrained random without OSVVM

### Options

| Option | Notes | Verdict |
|---|---|---|
| Thin native package (probe `tbf_rand_pkg`) | PRNG, ranges, weights, exclusions, chance, normal, exponential, randc, coverage bins | **Recommended default** |
| `ieee.math_real.uniform` as the PRNG | Portable, slow, 2 seeds to manage, and sequences depend on how a vendor implements it | Rejected for the core |
| Rejection loops for arbitrary constraints | A plain `loop ... exit when <predicate>` in the testbench. VHDL has no predicate arguments | Documented pattern, works well for dense constraints |
| Exact constraint solving (SAT or SMT) | Needs an external solver, which means the co-sim channel or offline generation | Out of scope. Use the co-sim channel and Python if ever needed |
| OSVVM adapter | Full RandomPkg and CoveragePkg for people who already use them | Optional `tbf_osvvm_pkg`, as the spec says |

### Recommendation

Ship the thin native package as the default and add the optional OSVVM adapter later for people who want
cross-coverage and the whole OSVVM report. The probe PRNG is a combined Lehmer generator (L'Ecuyer 1988, two
Schrage steps). It is integer-only, fits in 32-bit integers, and gives **bit-identical sequences on every
simulator** for the same seed, which is what makes a failing seed reproducible between GHDL and Questa.
Unbiased ranges use rejection, so there is no modulo bias.

### API sketch (implemented in the probe)

```vhdl
variable r  : t_rand;   variable rc : t_randc;   variable cv : t_cov;
r.seed(42);                                  -- tbf_init should log the seed and write it to the JSON
v := r.uniform(0, 255);                      -- unbiased
k := r.weighted((70, 20, 10));               -- index with probability 70/20/10
v := r.uniform_excl(0, 15, (3, 5, 7));       -- exact, no rejection
if r.chance(5) then ... end if;
x := r.normal(10.0, 2.0);   y := r.exponential(4.0);
rc.init(0, 15, seed);  v := rc.next_value;   -- randc: each value once per cycle, random order
cv.add_bin(0, 7, atleast => 2);  cv.hit(v);  v := cv.pick_uncovered(r.next31);  -- coverage-driven
-- any other constraint: plain rejection
loop v := r.uniform(0, 99); exit when v mod 2 = 0 and v mod 3 /= 0; end loop;
```

### Probe evidence

`probes/rand/tb_rand.vhd`, 9 tests and 201 139 checks, passing on GHDL, NVC and fork NVC:

* Same seed gives the same stream, different seeds differ.
* 24 printed values (seed streams, a randc permutation, coverage draw counts, a 1M-draw sum) are
  **byte-identical on all three simulators** (md5 compared). The golden is `probes/rand/golden_randsig.txt`.
* Uniform buckets within 2% of the mean over 100 000 draws. Weights 70/20/10 within 2 points.
* Exclusions never drawn and every other value reachable. randc gives a full permutation in each of 3 cycles.
* Normal mean and exponential mean within tolerance.
* Coverage closure for 32 bins x 2 hits: pure random needed 190 draws, coverage-driven needed exactly 64, the
  minimum.
* A deliberate out-of-bound check (`g_FAIL=1`) fails on all three.

Speed. Standalone 1M `uniform(0,255)` draws, whole process wall time (`probes/rand/osvvm_bench.vhd`,
`probes/rand/bench_fastprng.vhd`):

| Generator | NVC | GHDL mcode |
|---|---|---|
| OSVVM `RandomPkg.RandInt` (VUnit-bundled copy, compiled only for this test) | 0.12 s | 0.27 s |
| Integer-only combined Lehmer (the final tbf sketch) | 0.18 s | 0.06 s |

The whole `tb_rand` run (201 139 checks plus the 1M draws) took 0.30 s on NVC, 0.32 s on fork and 1.1 s on
GHDL with the final generator. The first sketch used an `unsigned` xorshift128 and the same run took 0.87 s on
NVC and 4.7 s on GHDL, so the PRNG choice matters: stay integer-only.

OSVVM is still ahead on features: intersection and union of value sets, cross coverage, many more
distributions, and `RandCovPoint` (which closes coverage inside the coverage model).

### Effort and proof

* Promote `tbf_rand_pkg` into the core, connect the seed to `tbf_init` (print it in the failing line, write it
  to `tbf_summary.json`, accept a `+seed` or generic override), per-test derived seeds, tests of seed
  reproducibility: **1 to 1.5 agent-days**.
* Optional `tbf_osvvm_pkg` adapter (an OSVVM `RandomPType` wrapper with the same method names): 0.5 day.
* Proof: the existing `tb_rand` with the cross-simulator golden diff, then Questa.

### Risks to remember

* The generator has a period of about 2^61 and is not cryptographic. That is fine for stimulus.
* `t_cov` is a bin list, not a cross-coverage model. For real functional-coverage closure users should still
  use OSVVM or the optional adapter.
* Sequences are bit-exact only if every simulator has at least 32-bit `integer`. The standard guarantees that.

## 4. Suggested build order

1. **Constrained random** (1 to 1.5 days). Cheapest, no dependencies, strongest evidence, and it lifts the
   cocotb comparison immediately.
2. **Python co-sim and pytest wrapper** (2 to 3 days). Closes the biggest remaining gap (Python libraries),
   and the probes already work on all three simulators. Windows and Questa checks go in this step.
3. **Dynamic tasks** (1.5 to 2 days). The probe works, but it should be done after the Wishbone command-queue
   idea, so tasks submit transactions and do not drive pins.
4. Questa run of all three on the laptop, then merge decision.

Total about 5 to 7 agent-days. Steps 1 and 2 are independent and can run in parallel.

## 5. Not covered

Questa and Riviera runs, Windows runs, VHDL-2019 compile support in each simulator (conclusion above comes from
the language standard: it adds no dynamic processes), and any large real design.
