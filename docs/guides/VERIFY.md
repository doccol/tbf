# Verification

Verdict reuse, mutation grading, and failure localisation. `tbf verify` is the canonical entry point. `tbf run --memo`, `--rewind` and `--netlist` are the run flags that belong with these commands.

- [Verdict memo](#tbf-verdict-memo) — `--memo` and `--affected-since`
- [Metamorphic laws](#tbf-n1-oracle-free-metamorphic-testing) — `tbf verify metamorphic`
- [Mutation campaigns](#tbf-verify-fault---campaign) — `tbf verify fault --campaign`
- [Counterfactual what-if](#tbf-verify-whatif) — `tbf verify whatif`
- [Soak and replay](#tbf-rewind) — `tbf verify rewind`
- [Commit bisect](#tbf-verify-bisect) — `tbf verify bisect`
- [Formal](#tbf-verify-formal) — `tbf verify formal`
- [Post-synthesis netlist](#tbf-n2-post-synthesis---netlist-and-the-bloat-linter) — `tbf run --netlist`

## tbf verdict memo

The memo is off by default. `tbf run --memo` (or `TBF_MEMO=1`) reuses a stored verdict for one bench on one simulator when none of its keyed inputs changed. A hit prints `cache=memo`, replays the stored log, restores `tbf_summary.json` with `"cache": "memo"` (and `memo_created`), and returns the stored exit code. `--no-memo` always runs and overrides both the flag and the env var. Verdicts are per simulator: the primary key includes the simulator name, so a GHDL record never answers for NVC, fork NVC, or Questa.

`--seeds`, `--fault-check`, `--cover`, `--rewind`, `--netlist`, and `--pcapng` turn the memo off and print `tbf memo: off for <flag>`. Nightly and release gates should run with `--no-memo`.

### What is keyed

| Input | What is stored |
| --- | --- |
| VHDL closure | Light tokenizer: unit names used as identifiers, plus architectures and package bodies of included units. All bench extras (`--src`, handlers) are always included. When the `tbf` library cache did not build (`lib_proven` false), the whole manifest is hashed instead of the closure. |
| Runner files | `run.sh`, `src/manifest.txt`, `src/read_manifest.sh`, `py/pyproject.toml`. |
| Data | Every file under `data` (tree hash, 2000-file cap). |
| Generics | Values that are files or directories (a directory is hashed as a tree; a path-shaped value that is missing is keyed as `absent`). Other generic text is normalised with the repo root rewritten to `<ROOT>`. |
| Textio-style literals | String literals that look like file names are checked in the workdir, `data`, `examples`, and `tbf`. An absolute literal path is hashed too. |
| Environment | Every `TBF_*` variable and the simulator vars `GHDL`, `NVC`, `FORK_NVC`, `QUESTA_DIR`, `QDIR`, `NVC_LIBPATH`, `GHDL_PREFIX`, `MODELSIM`. Names starting with `TBF_MEMO` are excluded. |
| Simulator | Name, version line, HAL body, cover mode, and the binary path, mtime, and size. A fork NVC rebuilt with the same version string still misses. |
| Python | Interpreter version (`sys.version` first token). Function-level digests of the functions that actually ran, plus a module skeleton digest (function bodies replaced by `pass`), in the same spirit as pytest-testmon. Co-sim benches key the whole `tbf_cosim` package by file hash. |

The primary key is the simulator, the bench name, normalised generics, extra `--src` paths, and the HAL body. Static input hashes live inside each record. Workdir files the run itself rewrote (`tbf_summary.json`, a textio log) are outputs, not inputs; their keys are stored on the record and ignored on the next lookup.

### Why it is conservative

Any doubt raises `MemoUncertain` and the bench runs. The miss or the uncertainty is printed on stderr in human format (`tbf memo: uncertain ...` or `tbf memo: miss ...`). Corrupt store files are ignored.

- Tool errors (exit 2) are never stored. Only exit 0 and 1 are written, and only when the Python tracer was installed.
- A run is stored only when the bench itself wrote `tbf_summary.json` (sidecars are moved aside before every run). An exit 1 without a bench summary, such as a refused Questa license or `Error loading design`, prints `tbf memo: not stored (no bench verdict ...)`. Records are marked `bench_verdict`; a record without that mark never hits.
- The library is built before the lookup, so an unused but broken package still fails every bench.
- Duplicate unit names include every file that defines that name.
- An extended identifier in a unit definition (`\name\`) is uncertain and the bench runs.
- Closure files are whole-file hashes, so a comment edit in a keyed VHDL file reruns. `--isolate-tests --memo` slices the bench file per `tbf_run` name (see Known limits); packages, the DUT, and the tbf library stay whole-file.
- A generic directory with more than 2000 files, or a directory where a file was expected, is uncertain.
- An input that changes while the bench runs is not stored. After the run, every keyed file outside the workdir is checked: an mtime at or after the run start (plus 100 ms for coarse file-system clocks) counts as changed, an mtime in the 2 s before that is rehashed and compared, and a file that appeared or vanished counts as changed. A traced Python file with an mtime at or after tracer start makes the record uncertain. Both print `tbf memo: not stored (...)`.

### Known limits

These inputs are outside the key:

- A simulator's own installed libraries changed without touching the binary.
- System libraries.
- A file the bench opens through a computed path that is not a generic and not a string literal matching the file-name pattern.
- Python site-packages other than the interpreter version. The tracer only watches `py`.

- File content is trusted from the stat index only when device, inode (file id), size, mtime and change time all match. Windows has no change time, so on Windows a rewrite that keeps the same size and restores the same mtime on the same file id is not seen. Set `TBF_MEMO_STATCACHE=0` to hash every file every time.
- A `tbf` package reached through a symlinked directory whose path contains none of the names at the top of `py` is not traced.

Known cost: a single `tbf run --memo` that misses builds the key and the record in the same process as the run. On Windows that is about +10% on a fast bench (0.1 s on a 1.1 s fork NVC run); on Linux about +4 to +5%. A miss inside `--suite` stays within a few percent on every simulator because the key and the record are built beside the runs.

The workdir must be tool-owned. A file already in the workdir that the run does not rewrite stays in the key; a file the run rewrites is dropped as an output.

`tbf run --isolate-tests --memo` stores one verdict per `tbf_run` name. The bench file's digest for a name is that name's `if tbf_run("name")` region, any architecture- or process-level constant, function, or procedure referenced only in that region, and the shared remainder (everything that is not another test's exclusive region or exclusive declaration). A non-literal `tbf_run(...)` region, such as a name built in a loop, is not pinned to one static name: it is left out of every literal name's digest and included for every other name. An unreferenced declaration stays in the shared remainder, so adding one misses every name. A comment that sits only inside another name's exclusive region does not miss this name. Any parse doubt (an extended identifier, a region or declaration that does not parse, a name used both in a test and outside the tests, duplicate test names) misses every name and may print `tbf memo: uncertain ...`. A `run("name")` call is not sliced. Other files in the closure stay whole-file hashes, so editing a shared package or the DUT misses every name. `--affected-since` stays at bench-file granularity: a change to the bench file still runs discovery, then the per-name memo decides which names simulate.

### `--affected-since REF`

Per bench, `tbf run` skips with `tbf: SKIP <tb> sim=<sim> unaffected since REF` when `git diff REF` plus untracked files (`git ls-files --others --exclude-standard`) do not touch any keyed repo file. Python files come from the bench's last memo record for that primary key; if there is no record, every `tbf` and `tbf_cosim` module is treated as keyed. A hit prints the first few paths on stderr and the bench runs. Git failure is uncertain and the bench runs.

`REF` must have been green. The check does not see env or simulator changes. Use `--memo` for those.

### `tbf run --suite run_all`

`tbf run --suite run_all --sim S [--memo] [--affected-since REF] [-j N] [--list]` runs the `run_all.sh` case table through `tbf run`: pass cases, generic pass cases (`PASSG`), deliberate-fail cases with expected text (and `task=` on the task benches), golden `RANDSIG` / `TASKSIG` lines, the LRM runtime traps (`LRM_TRAPS`: `tb_tbf_lrm_trap g_CASE=N` must exit non-zero, print `LRM BEFORE <name>` and not `LRM AFTER <name>`; a trap run writes no bench verdict, so it is never memoized), and the three warm-rig cases (`rig_demo.script` with 30 `TBF FLOW` lines, `rig_guard_fail.script`, `rig_leak.script`). Each case is judged the same way `run_all.sh` judges it. Questa prefixes transcript and stdout lines with `# `; the suite strips that prefix before matching golden `RANDSIG`/`TASKSIG` lines, `TBF FLOW` lines, and `LRM BEFORE`/`LRM AFTER` (without this, `tb_tbf_rand` and `tb_tbf_tasks` were judged FAIL on Questa even though `tbf: PASS`). A skip counts as ok. The summary is `build/tbf-suite/<sim>/suite_summary.json`. `--list` prints the case ids and does not run them. Exit status is 0 when every case is ok, else 1.

Questa Starter uses an uncounted nodelocked license that allows one session per machine. Run the Questa suite with `-j 1` and not alongside any other Questa job, or cases fail with `License checkout has been disallowed`.

### Store

Records live at `build/tbf-memo/<sim>/<key>.json`, where `<key>` is the first 24 hex characters of the primary key. `TBF_MEMO_DIR` overrides the directory. Each file keeps the last 4 records for that bench shape. `tbf` never deletes a key file; it only rewrites that key's list. `tbf env cache --memo` prints the directory and, per simulator, key count, record count, and bytes.

Python digests are cached by content hash under `build/tbf-memo/.pydigest/<hh>/<hash>.json` (or under `TBF_MEMO_DIR/.pydigest`).

### Keeping a miss cheap

A miss must not cost much more than a plain run. Three caches and one pipeline do that:

- Stat index (`.statidx.json` in the memo dir), as in git's index. Each entry stores device, inode, size, mtime, change time and the SHA-256. A file is rehashed unless all of these match. A file whose mtime or change time is within 2 s of the moment it was hashed is never indexed, so a same-tick rewrite cannot hide behind a stale entry, even one that restores the old mtime (`cp -p`, `tar x`) within one coarse change-time tick. On Windows the change time is not available (stored as 0), so only the mtime half of this guard applies there.
- Digest pack (`.pydigest.pack`): per path, the content hash plus the Python function digests and the VHDL unit scan. An entry is used only when its content hash equals the file's current hash.
- An in-process realpath cache, and a path pre-filter so the tracer never calls the file system for standard-library modules.
- `--suite` pipeline: a probe thread keys the next cases while the current ones run. On a miss the child runs with the parent's key and prints its trace and result on one marker line, and a single saver thread in the parent applies the same checks (Python changed during run, inputs changed during run, bench verdict) and writes the record.

The index and pack are written only when they changed. Deleting them (or the whole memo dir) is always safe.

### Evaluation (replay of 20 main commits)

Method: for each of the last 20 commits before the memo branch (529deac..85b047d, base 5388d7b), every `run_all.sh` case plus five extra benches (226 to 228 cases per commit over GHDL and stock NVC) ran at that commit under this branch's tracer and key code. The lookup used the records from earlier commits. Records were updated only on a miss and only under the production rules (bench verdict present, no input changed during the run). Every case was also simulated, so each hit could be checked against the real verdict.

| Measure | Result |
| --- | --- |
| False skips (hit whose stored verdict differs from the real one) | 0 of 4552 case runs |
| Hits / reruns | 2044 / 2508 (rerun ratio 0.55) |
| Commits fully skippable | 8 of 20; one more 222 of 228 |
| Gross skippable simulation wall time | 44.0% |
| Net suite wall time saved (Linux, -j 2) | GHDL 41.0%, NVC 38.8%, both 40.1% |
| Net suite wall time saved (fork NVC, Windows) | 36.0% |

Suite cost per mode (`tbf run --suite run_all -j 2`, 112 cases before the LRM pack was added, medians; a miss is a warm all-miss run after a `TBF_*` change):

| Simulator | Plain | All miss | All hit |
| --- | --- | --- | --- |
| GHDL (Linux, 5 runs) | 15.17 s | 15.34 s (+1.1%) | 0.88 s |
| NVC (Linux, 12 runs) | 10.53 s | 10.90 s (+3.5%) | 0.86 s |
| fork NVC (Windows, shared machine, 1 run) | 70.5 s | 71.5 s (+1.4%) | 12.0 s |

The net figures are 20 x (per-commit skippable fraction x hit cost + rest x miss cost) against 20 plain suites. The 11 rerun commits changed Python that every bench loads (`cli.py` skeletons, `build_parser`, `_cmd_run`, `run.sh`, `pyproject.toml`), so every bench reran there; the saving comes from the other nine.

A single `tbf run --memo` miss costs more than a suite miss, because the key and the record are built in the same process as the run instead of beside it. On `tb_tbf_core`, one of the fastest benches: GHDL +5.4% and NVC +3.8% on Linux, and about +10% (0.1 s on a 1.1 s run) for fork NVC on Windows, where file opens are slow.

No commit in the window changed a verdict, so 14 synthetic mutations were replayed against records taken at 85b047d. Every verdict change was rerun and caught: DUT bug in `byte_fifo` (14 of 14), `spi_pkg` behaviour (6 of 6), golden `RANDSIG` (2 of 2), a `tbv2` data byte (2 of 2), a rig script flow (2 of 2), a Python verdict change (142 of 142), and a textio literal file (2 of 2). A comment in `rmii_pkg` reran 14 benches with no verdict change (whole-file hashes). A new `TBF_*` variable reran everything. A body edit in a function the run never calls reran nothing; a body edit in `tbf_cosim/shm.py` reran only the 6 co-sim cases. Adding a new function to a loaded module reran everything (skeleton change).

The first Questa measurement was invalid: other jobs held the one-session license, and 29 of 109 cases failed with `License checkout has been disallowed`. The second memo pass replayed those 29 failures, which found the bug fixed by the bench-verdict rule above.

## tbf N1: oracle-free metamorphic testing

`tbf verify metamorphic` compares a baseline universe `U0` to one or more
perturbed universes and asserts an invariance law. There is no golden
reference model: the passing baseline run is the only oracle. Proof level
for the laws that have landed: self-checking simulation.

```bash
tbf verify metamorphic tb_de10_eth_rig \
  --sim nvc --law clock-skew \
  --rig projects/de10_eth/tbf/rig_eth.yaml \
  --flow arp_reply --flow udp_echo \
  --clock eth_refclk --ppm 200 --phase-ps 7001 --period-ps 20000 \
  --format json -o build/tbf-metamorphic/eth-skew
```

`--format human|llm|json` (default `human`). `llm` is at most 15 lines.
`-o/--out` is the directory for `metamorphic_summary.json`.

The default `equiv=data` comparison groups `TBF EVT` values by `(src, kind)`, minus pin-monitor bit edges, un-indexed rise/fall, `rig.step`, and absolute timestamps. Handshake stalls and FIFO depth change wr/rd interleaving; each kind's value sequence must still match. Cold vs warm SoC runs toggle a different number of HEX/LED bits; commands and payload must match, and flow verdicts must match. `equiv=stream` compares the interleaved event list (still without time). A universe that does not run is `ERROR` (not a law fail).
A law `FAIL` means the baseline passed and a perturbation disagreed — that
is how a mutant is killed.

### Laws

| Law | Baseline `U0` | Perturbation | Invariance |
|---|---|---|---|
| `dirty-reset` | cold `--flow` probe | `--history` in the same warm session, then the probe (the probe flow must itself warm-reset the DUT) | probe verdicts and decoded stream |
| `clock-skew` | nominal `rig.yaml` clocks | ±`--ppm` (default 200) and a prime `--phase-ps` (default 7001) on `--clock` | same |
| `backpressure` | zero-stall `--flow` | `--stall-flow` and/or `--stall` (`g_STALL`) | decoded stream (timing may differ) |
| `generic-sweep` | `-g` small resources | `--sweep NAME=VALUE` large resources, traffic that must not overflow | same |
| `cross-sim` | first name in `--sims` | the other simulators (GHDL, NVC, fork, Questa; Questa uses `-t 1ps`). Optional candidate `forkline` is allowed and is not part of the four-simulator invariant. With no `--rig` and no `--flows`, a positional testbench is compared as a plain `tbf run` stream (`equiv=stream`) | same for a flow; bit-for-bit `TBF EVT` stream (timestamps dropped) for a plain testbench |
| `rtl-vs-synth` | RTL `tbf run` | the same testbench with `--netlist ghdl` (or `--netlist quartus`) | bit-for-bit `TBF EVT` stream (timestamps dropped) |

`clock-skew` overlays the named clock in the rig. `period_ps` is the **full**
period. The handwritten `tb_de10_eth_top` uses half-periods 9998/10002 ps for
±200 ppm of a 20 ns `ETH_REFCLK`; the equivalent full periods are 19996 and
20004 ps (`--period-ps 20000 --ppm 200`). `clk50` is left alone unless
`--clock clk50`. The 7001 ps default phase is a prime near the handwritten
7 ns offset.

On Linux fork NVC, when `TBF_CAP_CKPT` (or bit `0x2` of `TBF_CAPS`) is
present, the runner may use a CoW checkpoint. Otherwise it falls back to
the ordinary elab cache, including on Windows, GHDL, and Questa.

### Python API

```python
from tbf.metamorphic import (
    run_dirty_reset, run_clock_skew, run_backpressure,
    run_generic_sweep, run_cross_sim,
)
```

`from tbf import metamorphic` is `run_law`. Tests live in
`pytests/test_metamorphic.py`. Production proofs live in `test_metamorphic_can.py`, `test_metamorphic_fifo.py`,
`test_metamorphic_eth.py`, `test_metamorphic_rle.py`, and `test_metamorphic_cross.py`.

### Gate

Each law has a passing case on a correct DUT and a mutant or seeded bug
that the law catches without a golden model. Identical verdicts on GHDL,
stock NVC, fork NVC, and Questa 2025.2 where those sims are installed.

### de10_can dirty-reset

`--history glitch_ignored` or `--history no_peer_error_passive` followed by
`--flow loopback_rearm`. That probe disarms the forbid monitors, pulses KEY0,
waits until LEDR7 (error-passive) is clear, re-arms, then runs the usual
loopback checks. A sticky TEC/REC mutant in `can_bsp` (the reset branch
does not clear the counters) leaves LEDR7 set and the probe fails.

### async_fifo

`lib/common/tb/tb_tbf_async_fifo.vhd` streams `g_N` incrementing bytes across
two unrelated clocks and posts `fifo.wr` / `fifo.rd` events. Laws:

- `clock-skew`: nominal 8000/13000 ps vs ±200 ppm and a 7001 ps read-phase.
- `backpressure`: `g_STALL=0` vs `g_STALL=40`.
- `generic-sweep`: `g_DEPTH=4` vs `g_DEPTH=64` on 16 words (no overflow).

Mutants (source patches in the tests):

- Pointer: the write occupancy check uses `>= g_DEPTH` instead of `>`.
  A depth-64 run still passes; the same 16-word traffic at depth 4 sets
  `o_Wr_Err` and the law fails.
- Gray: `f_Bin2Gray` returns the binary pointer. The clock-skew campaign
  has no passing universe (the run watchdogs). The correct DUT passes all
  four clock-skew cases.

### de10_eth clock-skew

`tbf verify metamorphic --law clock-skew --rig projects/de10_eth/tbf/rig_eth.yaml --clock eth_refclk --period-ps 20000 --flow arp_reply --flow udp_echo`.
`clk50` stays 20 ns. Full periods 19996/20004 ps are ±200 ppm of 20 ns.

### udp_cap_rle

`lib/eth/tb/tb_tbf_rle_meta.vhd` feeds 40 known samples and posts the
decoded `rle.out` stream. The stop-closed run is the baseline. Mid-run
plus final `i_Flush`, `g_STALL` on `i_Valid`, and a one-cycle `i_Stop`
while `i_Space_Ge2` is low must conserve that stream.

Mutants:

- Flush: the close condition ignores `i_Flush`. A stop-closed run still
  passes; a flush-only close fails and the law fails.
- Stop-arm: `r_Stop_Arm` is never set. A held `i_Stop` still passes; a
  one-cycle STOP while the write port is blocked loses the last run.

### Cross-sim

The same flow or testbench stream is the oracle. GHDL, stock NVC, fork
NVC, and Questa (`-t 1ps` in the Questa wrapper) must agree on the
decoded `TBF EVT` stream and on the verdict. Tests use every simulator
that is on `PATH` (or `TBF_FORK_NVC` for the fork) and skip when fewer
than two are present. Questa's `# ` transcript prefix is stripped before
the stream is parsed, and `transcript.log` is read if stdout is quiet.

A plain testbench (no `--rig` and no `--flows`) is a second mode:

```bash
tbf verify metamorphic --law cross-sim \
  --tb tb_tbf_core --sims ghdl,forkline
```

Each simulator is one universe (`U0`, `U1`, …). Events are compared in
order with timestamps dropped (`equiv=stream`). The first mismatch names
the index and the case kind, for example
`U0 vs U1: event[5] (lrm, sh_bv_sll_p3, 10011000) vs (lrm, sh_bv_sll_p3, XXXXXXXX)`.
`forkline` may appear in `--sims`. It is an optional candidate and is
not required for the four-simulator identical-verdict invariant. Without
a testbench name and without `--rig` or `--flows`, cross-sim still
errors with `cross-sim needs --rig or --flows`.

A simulator that emits a different decoded stream is killed in the
mocked unit test `test_backpressure_and_generic_sweep_and_cross_sim`.
There is no DUT mutant for this law: the disagreement is between
simulators, not in the VHDL.


## tbf verify fault --campaign

`tbf verify fault <tb> --campaign` grades a bench instead of checking one fault. It writes many source mutants of one DUT file, runs every mutant through the normal `tbf run` path on each simulator, and reports a mutation score per bench, the survivors with `file:line`, and (on fork NVC) a map of DUT signals whose corruption no check notices. It is a flag under `verify fault`, not a new command. The MCP tool is `tbf_adequacy` ([CLI.md](../reference/CLI.md#tbf-mcp)).

```bash
tbf verify fault tb_tbf_timer --campaign \
  --with-tb tb_tbf_wb_tasks --dut lib/timer/rtl/timer_ctrl.vhd \
  --sim ghdl --sims ghdl,nvc,fork -j 2
tbf verify fault tb_tbf_fifo_rand --campaign \
  --dut lib/common/rtl/byte_fifo.vhd --sim nvc --ops rel,stuck --budget 20 --min-score 80
```

| Flag | Meaning |
| --- | --- |
| `--dut FILE` | VHDL file to mutate. It must be in each bench's source list (`run.sh` case or `--src`). Default `examples/dut/fault_toy.vhd`. |
| `--with-tb TB` | Another bench that uses the same DUT (repeatable). Scores are per bench, plus a combined score. |
| `--sims a,b` | Simulators to run. Every mutant must get the same verdict and class on all of them. Default: the single `--sim` (or the resolved default simulator); `all` runs every installed reference simulator. |
| `--ops` | Comma list of operators (below). Unknown names exit 2. Default: all. |
| `--budget N` | At most N mutants, sampled round-robin over operators with `--seed`. `0` (default) runs all. |
| `--no-signals` / `--seu K` | Skip the fork signal faults, or add K single-bit upsets per signal at random times. |
| `-j N`, `--timeout S` | Parallel runs (default 1) and the per-run cap in seconds (default 120). |
| `--min-score P` | Exit 1 when any bench/simulator score is below P percent. |

### Operators

Mutants are made from a VHDL token stream, so comments and strings are never edited. Only the architecture statement part is mutated: declarations, port maps and generic maps are skipped.

| Op | Edit |
| --- | --- |
| `rel` | In a condition: `<`↔`<=`, `>`↔`>=`, `=`↔`/=` (not compares against `'0'`/`'1'`). |
| `inv` | In a condition: `x = '1'`↔`x = '0'` (an inverted enable). |
| `rst` | `if rst = '1' then` becomes `if false then` (the reset branch is dropped). |
| `andor` | `and`↔`or`. Inside a chain such as `a and b and c` the two operands are parenthesised, `(a or b) and c`, because mixing `and` with `or` is illegal (LRM 9.1). |
| `const` | A decimal literal ±1 (never range bounds, widths after `,`, or time literals). |
| `case` | Two adjacent `when` choices are swapped (`others` is never moved). |
| `stuck` | In a process, `t <= expr;` becomes `t <= t;` for an architecture signal or an output port (a stuck register). |

### Verdicts and survivor classes

Each run is `KILL` (the bench fails), `SURVIVE` (it passes), `INVALID` (it does not analyse or elaborate, or a signal fault did not bind) or `TIMEOUT`. Two simulator conditions also make a run `INVALID`, in `--campaign` and `--mutate` alike: a refused license (`License checkout has been disallowed` and similar), and a static out-of-range index that Questa only warns about (`vopt-1152`) while GHDL and NVC reject it at analysis. A license refusal is retried three times with a back-off (10 s, 30 s, 60 s) and stays `INVALID` if it never clears; the logs of the refused attempt are moved aside. A Questa Starter license runs one session per machine, so run Questa campaigns with `-j 1` and nothing else using Questa at the same time. The score is `(KILL + TIMEOUT) / (runs that are not INVALID)`.

The campaign adds a passive process `p_tbf_obs` to the DUT copy (baseline and mutants alike). It writes every change of every output port to `tbf_obs.txt` with `std.textio`, so it is plain VHDL-2008 and the file is byte-identical on GHDL, NVC, fork NVC and Questa. A survivor is then:

- `unchecked`: the DUT outputs differ from the clean run but no check failed. This is a missing check.
- `unexercised`: the outputs are identical to the clean run. Either the mutant is equivalent, or the stimulus never propagates it to an output (for example a reset value that equals the initial value). Formal equivalence is not attempted.
- `unknown`: there was no observer output to compare.

### Signal faults (fork only)

On fork NVC with `--tbf-abi` (`TBF_CAP_FAULT`), each DUT output port and architecture signal of type `std_logic`, `std_logic_vector`, `unsigned` or `signed` gets stuck-at-0 and stuck-at-1 on every bit from time 0, through `TBF_FAULT_SPEC` and the bench's `tbf_fault_load("*")` call. Input ports are skipped: they are bench stimulus, and simulators collapse them into the bench's actual net, so a DUT-scoped path does not bind. A signal whose faults all survive is listed as `unobserved`. A fault whose path does not bind (`TBF_FAULT_BIND_ERR`, or no `TBF_FAULT_BIND` line) is `INVALID`, never `SURVIVE`.

The section degrades with a note in the report when no simulator has the capability (GHDL, stock NVC, Questa, a fork without `--tbf-abi`) or when the bench does not call `tbf_fault_load`. Source mutants still run everywhere. `tb_tbf_timer`, `tb_tbf_wb_tasks`, `tb_tbf_fifo_rand` and `tb_tbf_fault_toy` call `tbf_fault_load("*")`; on other simulators it returns `TBF_HAL_ERR_CAP` and does nothing.

### Output and exit status

`<workdir>/campaign.json` (schema `tbf.adequacy/1`) and a self-contained `campaign.html` hold the baselines, every mutant with its edits and per-bench/per-simulator results, `scores`, `by_op`, `combined`, `agreement`, `survivors`, `signals` and `unobserved`. Default workdir is `build/tbf-adequacy/<tb>`. The first output line is the report path, then:

```text
tbf: adequacy report build/tbf-adequacy/tb_tbf_timer/campaign.json
tbf: adequacy tb=tb_tbf_timer sim=nvc score=64/161 (39.8%) survivors=97 unchecked=2 unexercised=95 invalid=1 timeout=0
tbf: adequacy agree=162/162
tbf: adequacy unobserved tb=tb_tbf_timer sim=fork signals=o_PWM1, r_Cap, r_QCnt, ...
```

Exit status is `0`, `1` when any mutant's verdicts disagree across simulators or a score is below `--min-score`, and `2` when no baseline passes or no mutant was generated.

### E1 evaluation (2026-12-01)

Linux: GHDL, stock NVC 1.23.0 and fork NVC 67023c9dc (`+tbf-abi`), `-j 2`. Windows: Questa Starter 2025.2 (`-j 1`, one session per machine) and the Windows fork 67023c9dc (`-j 2`). All runs use the benches with the `o_PWM1` check below.

| DUT / benches | Mutants | Score (`tb_tbf_timer` / `tb_tbf_wb_tasks`) | Per-mutant agreement | Wall time |
| --- | --- | --- | --- | --- |
| `timer_ctrl` / `tb_tbf_timer`, `tb_tbf_wb_tasks` | 162 (1 INVALID: `r_IR(1)` → `r_IR(2)` is out of range) | 66/161 (41.0%) / 36/161 (22.4%) on every simulator | 162/162 on GHDL, NVC, fork (Linux and Windows) and Questa | Linux 125 s (972 runs plus 112 signal faults); Windows fork 393 s; Questa 65 min |
| `byte_fifo` / `tb_tbf_fifo_rand` | 46 | 38/46 (82.6%) on every simulator | 46/46 on all five | Linux 17 s; Windows fork 50 s; Questa 8 min |

Signal faults (fork only) are identical on Linux and Windows: `tb_tbf_timer` kills 36/56, `tb_tbf_wb_tasks` 22/56, `tb_tbf_fifo_rand` 12/16. Findings:

- Survivors pointed at a real missing check. `inv001` and `andor002` on `o_PWM1` survived `tb_tbf_timer` as `unchecked` (`o_PWM1` went high at 305 ns while PWM1 was disabled). The bench now checks `o_PWM1` in `register_rw`; both mutants are killed on all simulators, the clean RTL still passes, and `o_PWM1` left the unobserved list (score 64/161 before, 66/161 after).
- The unobserved map shows that `tb_tbf_timer` never drives capture or quadrature inputs (`r_Cap`, `r_QCnt`, `r_QA*`, `r_QB*`), that `tb_tbf_wb_tasks` never looks at PWM, capture or QDEC, and that `tb_tbf_fifo_rand` never checks `o_Level`. The 8 `unchecked` survivors of `tb_tbf_wb_tasks` change `o_IRQ`, `o_Ack` timing or read data without failing a check; `tb_tbf_timer` kills 5 of them, and `stuck008`, `stuck015` and `andor020` survive both benches (they are `unexercised` in `tb_tbf_timer`).
- All 8 `byte_fifo` survivors are `unexercised`: the single power-on reset hits registers that already hold their reset values.
- A first prototype flipped one `and` in a chain. GHDL and Questa reject the result (`vcom-1627`), while stock NVC 1.23.0 and fork 67023c9dc accept mixed `and`/`or` without parentheses, so 10 verdicts split. The operator now parenthesises; the NVC leniency is a portability hazard for any RTL that only ever sees NVC.
- A first Questa run at `-j 2` agreed on only 139/162 timer mutants: 35 Questa runs were refused a license while another Questa session ran, and the refusal counted as `KILL`. Questa also only warned (`vopt-1152`) about `r_IR(2)` and ran it. Both now count as `INVALID` (see above), and the rerun agrees on every mutant.

A follow-up (2026-12-01, after all five ideas landed on main) added the
missing checks for the three mutants that had still survived both timer
benches: `stuck008` (reset did not clear `r_Count`), `stuck015` (reset
did not clear `r_IR`, so writing IE raised `o_IRQ` immediately) and
`andor020` (the Wishbone qualifier `i_Cyc and i_Stb` became `or`, so the
timer Acked CYC-only RAM cycles). `tb_tbf_timer` is now 24 checks,
`tb_tbf_wb_tasks` 25. A mid-run reset with COUNT already non-zero and IR
still set, plus an explicit CYC-without-STB / STB-without-CYC probe and
a `w_Tim_Ack` guard on RAM cycles, kills all three on both benches.
Linux rerun (GHDL, NVC, fork, `-j 2`): `tb_tbf_timer` 69/161 (42.9%),
`tb_tbf_wb_tasks` 42/161 (26.1%), agreement 162/162, 170 s. The timer
bench has no remaining `unchecked` survivors. `const010` and `rel005`
are still `unchecked` on `tb_tbf_wb_tasks` only.

## tbf verify whatif

`tbf verify whatif` is the canonical command. `tbf whatif` is a justified alias of that command. It does not print a deprecation warning.

The command reads `causal_cone` from `--summary` or from `<workdir>/tbf_summary.json`. Repeatable `--signal` adds suspects after the cone order. It tries `sa0` and `sa1`. `hold` in `--kinds` is mapped onto `sa0` or `sa1` from the cone value for that signal. The default window is `--window-ns 1000`.

On `fork`, a search uses `TBF_CAP_FAULT` and elab-cached reruns. Without that capability, `--dut` enables the source-mutation fallback. The run writes a `counterfactual` object into `<workdir>/tbf_summary.json`. `--format llm` prints a `counterfactual:` block, for example:

```text
PROVEN TRIGGER: forcing en=1 @40ns flips FAIL->PASS
```

Optional `--script` exports `<workdir>/shrunk.script` through `tbf shrink`.

Exit status:

- `0` when a single-signal force is proven
- `1` when a search ran and no trigger flipped FAIL to PASS
- `2` when there are no suspects (`mode` is `none`), or when the search raises `ValueError` (`tbf: whatif: ...` on stderr)

Windows, stock NVC, GHDL, and Questa degrade to elab-cached reruns or the mutate fallback. Soak-and-replay with waves is [VERIFY.md](#tbf-rewind) (`tbf verify rewind`, alias `tbf rewind`), not this command.

See also [HAL.md](../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop) and [LLM_REFERENCE.md](../reference/LLM_REFERENCE.md).

Path matching is suffix and case-insensitive. A short DUT port name such as `en` can bind the wrong net. Prefer the testbench driver, for example `w_En`.

The N3 done gate covers two stuck-enable seeds. After an elab-cache warmup on the Linux fork, `tbf verify whatif` isolates `w_En` `sa1` in under 1 s for:

- a mutant of `examples/tb_tbf_fault_toy.vhd` that never raises `w_En`
- `examples/tb_tbf_rle_whatif.vhd` with `g_STUCK=1` around `udp_cap_rle`

Interventions run in-process (`python -m tbf` is not respawned per child). On Windows, the same isolation is required, but four cached fork launches are each about 0.3 s of nvc, so the wall-clock budget is 5 s rather than 1 s.

`--script` writes `<workdir>/shrunk.script` through `tbf shrink`. That portable script is expected to FAIL identically on GHDL and Questa (`tb_tbf_rig` plus `examples/rig_guard_fail.script` is the checked export).

## tbf rewind

`tbf verify rewind` is the canonical command. `tbf rewind` is a justified alias of that command. It does not print a deprecation warning. `tbf run --rewind` is the same soak-and-replay on the run parser only.

The soak runs in `<workdir>/rewind_soak` with `TBF_WAVE=0`, so fork NVC does not pass `--wave=fail.fst`. A passing soak copies that summary to `<workdir>/tbf_summary.json` and adds a `rewind` object. Exit status is 0 and there is no replay.

A failing soak (exit 1) replays in `<workdir>/rewind_replay` with waves on and `TBF_CONE_JSON_PATH` pointed at the replay `tbf_cone.json`. When `fail.fst` appears it is copied to `<workdir>/fail.fst`. The visible summary is the replay summary plus `rewind`. A tool error (exit 2) does not replay.

The default `rewind.mode` is `elab-cache` on GHDL, stock NVC, Questa, Windows, and fork. Linux fork copy-on-write is used only when a checkpoint is actually still live in this process (`TBF_CAP_CKPT` and open checkpoint pipes). The checkpoint API has no persistent on-disk image after the parent exits, so a finished soak degrades to elab-cache.

`TBF_WAVE=0` (also `off` or `no`) keeps waves off for an ordinary `tbf run` as well. The default remains waves on for fork.

See also [VERIFY.md](#tbf-verify-whatif) and [LLM_REFERENCE.md](../reference/LLM_REFERENCE.md).

## tbf verify bisect

`tbf verify bisect <tb> --sim SIM --good A [--bad B]` turns "this bench went red somewhere between A and B" into "commit X broke it, and these hunks of X are the smallest part of it that still breaks it". It runs in two phases.

1. **Commit phase.** It walks the first-parent path from `--good` to `--bad` (default `HEAD`) and binary-searches it, like `git bisect run`. The good end must PASS and the bad end must FAIL; otherwise it stops and says so.
2. **Hunk phase.** On the first bad commit it splits the diff against its first parent into hunks and runs `shrink.ddmin` over them. A subset is "interesting" when the bench still FAILs with only those hunks applied to the parent. The result is 1-minimal: dropping any single remaining hunk makes the failure go away (or stops the design compiling). Files are reduced first, then hunks inside the remaining files.

Pure Python plus git. It runs on Linux and Windows, and on every simulator that `tbf run` supports.

### Usage

```sh
# Bisect a bench that lives in the repo (the commit's own tbf runs it)
tbf verify bisect tb_tbf_timer --sim nvc --good v1.2 --bad HEAD

# Bisect a DUT with this tbf as a fixed harness, sources taken from each commit
tbf verify bisect tb_my_dut --sim ghdl,nvc --good A --bad B \
    --repo ../my-ip --src rtl/my_dut.vhd --src tb/tb_my_dut.vhd
```

| Flag | Meaning |
|---|---|
| `--sim` | `ghdl`, `nvc`, `fork` or `questa`; optional (default: `TBF_SIM`, `.tbf.yaml`, then `questa`, `nvc` if Questa is missing). `all` or a comma list bisects once per simulator and prints `cross-sim agreement: yes/NO`. |
| `--good`, `--bad` | Any git ref. `--good` must be an ancestor of `--bad`. |
| `--src REL` | Repo-relative source (repeatable). Turns on **harness mode**: the current tbf runs the bench with those files taken from each probed tree. Without `--src`, **commit mode** runs each commit's own `python -m tbf run <tb>` from that commit's `py`. |
| `--repo` | Git repo to bisect (default: the fpga-library that holds this tbf). |
| `-g NAME=VALUE` | Generics passed to every probe. |
| `--timeout S` | Seconds per probe (default 600). A timeout is SKIP. |
| `--repeat N` | Run each probe N times. Mixed PASS/FAIL is FLAKY. |
| `--no-hunks` | Stop after the commit phase. |
| `--keep-worktree` | Leave `build/bisect/<tb>-<sim>/wt` in place for inspection. |
| `-o DIR` | Report directory (default `build/bisect/<tb>-<sim>`). |
| `--format human\|llm\|json` | Output format. |

### Verdicts

Each probe is one `tbf run`. Exit code 0 is PASS, 1 is FAIL (the bench ran and a check failed, or the run itself crashed), and anything else, including 2 (analyse or elaborate failed) and a timeout, is SKIP. Phase 1 steps around SKIP commits like `git bisect skip`. If every commit between the last PASS and the first FAIL is SKIP, the status is `ambiguous` and the candidates are listed. In phase 2 a SKIP subset is "not interesting", so hunk sets that do not compile on their own are dropped and the minimal set keeps whatever they depend on (for example a new constant plus the line that uses it).

| Status | Meaning | Exit |
|---|---|---|
| `found` | First bad commit (and minimal hunks) found | 0 |
| `no-failure` | `--bad` passes, nothing to bisect | 1 |
| `good-fails` | `--good` already fails (always-failing bench) | 1 |
| `flaky` | An end point gave mixed PASS/FAIL under `--repeat` | 1 |
| `ambiguous` | Untestable commits hide the transition | 1 |
| `error` | Bad refs, `--good` not an ancestor, or an end point could not be tested | 2 |

With several simulators the exit code is 2 if any simulator errored, else 1 if they disagree or any did not find a commit, else 0.

### Worktree, caches and files

Everything happens in one disposable git worktree, `build/bisect/<tb>-<sim>/wt`, created detached at `--good` and moved with `git checkout --force` for each probe. Untracked files left behind by a probe are moved to `build/bisect/<tb>-<sim>/aside/`, never deleted. In the hunk phase the worktree sits at the parent commit and only the changed files are rewritten for each subset; a file a subset does not contain is moved aside.

At the end the worktree is moved to `aside/wt-<stamp>-<id>` and `git worktree prune` drops its registration. Its `build/tbf-cache` and `build/tbf-elab-cache` are first moved to `build/bisect/<tb>-<sim>/cache/` and moved back into the next run's worktree, so the analysed tbf library and elaborations are reused across runs (both caches are keyed by content, so a probe that changes `src` simply misses). In harness mode the probes use this tbf's own `build/tbf-elab-cache`, so unchanged trees hit the cache too.

The run writes:

- `report.json`: status, refs, every probe with its verdict, wall time and detail line, the minimal hunks, `phase1_s`, `phase2_s`, `probe_count` and `phase2_probes`.
- `minimal.patch`: a unified diff of only the minimal hunks against the first bad commit's parent. `git apply` it on the parent to reproduce; the human output prints a `repro:` line.

### Bisect Python API

```python
from tbf.bisect_dd import run_bisect
res = run_bisect("tb_bisect_demo", "nvc", "A", "B", repo=Path("../ip"),
                 rel_src=["rtl/dut.vhd", "tb/tb.vhd"])
print(res.status, res.first_bad, [h.describe() for h in res.minimal])
```

`run_bisect(..., probe=fn)` takes any `fn(worktree: Path) -> Probe`, so the same search can drive a board run or a custom script.

### Limits

- Only the first-parent path is searched; a regression that enters through a merge is reported as that merge commit, and its hunks are taken against the first parent.
- Commit mode needs each probed commit to have a working `python -m tbf run`; older commits without it are SKIP.
- The hunk phase uses line hunks from Python's `difflib`, which can split or group lines differently from `git diff`. Each subset is still a valid file.
- ddmin is quadratic in the worst case. In practice one breaking hunk costs about log2(hunks) probes and two or three jointly needed hunks cost tens of probes (table below). Use `--no-hunks` for very large commits.
- A flaky bench should be bisected with `--repeat`; a FLAKY probe in the middle of the range is treated as SKIP.

### Evaluation (2026-12-01)

Planted regressions in scratch histories, run on Linux (GHDL, stock NVC, fork NVC) and in `pytests/test_bisect.py` on Windows (fork NVC and Questa 2025.2 on Windows).

| Scenario | What was planted | Result on ghdl, nvc, fork |
|---|---|---|
| S1 | 20 commits; bad commit has 5 hunks over 2 files, 1 breaks the bench | first bad commit and the 1 hunk found; 6 + 4 probes |
| S2 | 20 commits; 6 hunks, the break needs a new constant plus its use (the use alone does not compile) | both hunks found; 2 SKIP subsets dropped; 6 + 8 probes |
| S3 | 40 commits; 14 hunks over 4 files (incl. a non-breaking semantic change and a new file), 1 breaks | 1 hunk found; 8 + 7 probes |
| S4 | 16 commits; an uncompilable commit sits at the bisect midpoint | stepped around the SKIP, right commit; 7 + 1 probes |
| S5 | the first bad commit also does not compile | `ambiguous`, candidates = that commit and the next |
| S6 | no failure | `no-failure` (exit 1) after 2 probes |
| S7 | bench already fails at `--good` | `good-fails` (exit 1) after 1 probe |
| S8 | flaky bench (`--repeat 3`, every 2nd FAIL flipped) | `flaky` (exit 1) |
| CM | commit mode on a clone of fpga-library: 12 commits, `timer_ctrl.vhd` off-by-one in a 4-hunk commit, `tb_tbf_timer` | right commit and hunk |
| CM-100 | commit mode, 100 commits, bad at 73 with 5 hunks over 3 files (nvc) | right commit and hunk; 9 + 5 probes, 4.8 s wall |

Accuracy: 31 of 31 runs right (24 harness-mode, 3 commit-mode, 3 more for S4 with the SKIP moved to the midpoint, and CM-100). Wall time per bisect: harness mode median 1.3 s, max 4.1 s; commit mode 3.9 to 4.4 s for 12 commits, including a cold tbf library cache. The `minimal.patch` from CM-100 applied on the parent reproduced the FAIL.

ddmin probe counts for the hunk phase (fake verdicts, 20 random trials each, all 720 answers exact):

| Hunks | 1 needed (median/max) | 2 needed | 3 needed |
|---|---|---|---|
| 10 | 5 / 6 | 20 / 24 | 29 / 42 |
| 50 | 8 / 10 | 34 / 40 | 54 / 78 |
| 200 | 11 / 15 | 50 / 57 | 91 / 105 |

## tbf verify formal

`tbf verify formal` is the canonical command. `tbf formal` is a justified alias of that command. It does not print a deprecation warning.

### `tbf gen psl`

`tbf gen psl rig.yaml` writes VHDL-2008 PSL comments (`-- psl ...`) for the rig monitors. `tbf gen rig rig.yaml --emit-psl` and `tbf riggen rig.yaml --emit-psl` write the same text. Without `--emit-psl`, `tbf gen rig` still writes the VHDL rig. `--check` still validates only when `--emit-psl` is absent.

Each clock used by a property gets one `-- psl default clock is rising_edge(clk);` line. Property names are the monitor names.

| Monitor | PSL |
|---|---|
| `forbid` | `assert always not (cond = '1');` when `cond` is a bare signal name (the `std_logic` overload). A comparison or other expression is wrapped as `not (cond)`. |
| `window` cycles | `assert always (rose(trigger) -> next[min to max] (response = '1'));` |
| `window` time | `t_min_ns` / `t_max_ns` become cycles from that clock's `period_ns` or `period_ps` (`ceil`, at least 1). With no period, the nanosecond bounds stay in a comment and the property uses `next[1 to 1]`. |
| `stable` | `assert always (qualifier = '1' -> stable(sig));` (holds for every cycle the qualifier is high). |
| `quiet_window` | `t_quiet_ns` (or `t_quiet` / `quiet_ns`) becomes N cycles the same way: `assert always (rose(trigger) -> next[1 to N] (stable(sig)));` |

`cycle_time` and `pulse_width` are skipped with a comment. A rig that only has those kinds still exits 0. The VHDL generator also emits `tbf_mon_quiet_window` for `quiet_window`. ghdl `--std=08 -fpsl` is the intended consumer; this command does not run SymbiYosys.

The positional argument is a `.sby` file, a Yosys witness (`.yw`), a `.vcd`, or an sby task directory. It is not a testbench. `--export-sim PATH` is the same kind of path and does not take `--sim` or a bench. When both are set, `--export-sim` wins.

Passing a `.sby` file (or `--run-sby` on a directory that contains one) runs SymbiYosys:

```text
sby -f --yosys "yosys -m ghdl" <file.sby>
```

The `sby` binary is found in this order: `TBF_SBY` (path to the binary), `OSS_CAD_SUITE` (install root; uses `<root>/bin/sby`), `sby` on `PATH`, then `/opt/oss-cad-suite/bin/sby`.

The process working directory stays put. `sby` is started with `cwd` set to the `.sby` file's parent. The default timeout is 120 seconds (`--timeout`), a shallow bound for development. `--depth` is recorded on the JSON result and is not written back into the `.sby` file; the proof uses the depth already in that file. On `FAIL`, the task directory `<stem>_<task>/` is read (`status`, `engine_*/trace.yw` or `trace.vcd`) and a replay is written under `-o/--out` (default `cex-out`): `cex.json`, `cex.script`, `rig.yaml`, and `tb_*_replay.vhd`. A `PASS` proof does not invent a counterexample. An existing trace (`--export-sim` or a `.yw` / `.vcd` / workdir argument) is exported without calling `sby`.

Replay benches report the failing step with `tbf_fail`, so GHDL, NVC, fork NVC, and Questa agree. The generated simulation does not use PSL. `--formal-vhd` supplies PSL comments only so the script can place an `expect` (for example `cmd ovf expect 1 1`). `--dut-entity` names the DUT. Repeatable `--dut-file` lists DUT sources in `rig.yaml`.

`--format human|llm|json` follows the other verify commands. `llm` is at most 15 lines. A failing proof looks like:

```text
formal: FAIL a_ovf_set at step 6
exported: cex-out/cex.script
bench: cex-out/tb_byte_fifo_replay.vhd
```

A passing proof is `formal: PASS <file.sby>`. An export of an existing trace is `formal: exported N cycles -> <script>`.

### Assume cross-check

`--check-assumes FORMAL.vhd` reads PSL `assume` directives from that file and evaluates them on a real trace. It does not run `sby` and does not need a `.sby` file. Pass the trace as `--trace PATH` or as the positional path. `PATH` is a `.vcd`, a `.yw`, an sby task directory, or JSON: `{"steps":[{"i_Rst":"1"}, ...]}` or a bare list of those cycle objects.

A violation is a cycle where the assume is false. The proof is then over-constrained relative to that traffic, and the command exits 1. Human output looks like:

```text
assumes: 1 hold, 0 violate, 0 vacuous, 0 skipped
assume_init_reset: hold
```

`always` means every cycle. Without `always`, the property is checked only at cycle 0. That is the `assume_init_reset` form `init = '1' -> i_Rst = '1'`. `init` is a normal signal. The checker does not invent it; put `init` in the trace. If it is absent, the assume is `skipped`.

An `A -> B` assume (with or without `always`) whose antecedent is never true on the checked cycles is `vacuous`. Vacuity is reported and still exits 0. `--strict-vacuity` makes vacuity exit 1.

A signal that is missing from a checked cycle skips that assume (`skipped`, not a failure). Lookup is the exact name, then one case-insensitive match. Formal names are not aliased onto DUT ports (`ovf` is not `o_Overflow`).

The expression subset is comparisons (`SIG = '0'`, `SIG /= '1'`, `SIG = "bits"`, and `SIG < 8`), `not`, `and`, `or`, parentheses, and `->`. Anything else is `skipped` as unsupported.

When `--check-assumes` is set, that mode owns the command. `--export-sim` is a separate export path.

Exit status for this mode:

- `0` when every assume holds, is vacuous (unless `--strict-vacuity`), or is skipped
- `1` when any assume is violated, or when any assume is vacuous under `--strict-vacuity`
- `2` when the VHDL file or the trace is missing or unreadable

Exit status:

- `0` when sby returns PASS, or when an export has no `failed_assert`
- `1` when a counterexample was exported from a failing proof, or when an existing trace names a failed assertion
- `2` on usage errors, a missing `sby` binary, a timeout, or an sby status other than PASS or FAIL

See [LLM_REFERENCE.md](../reference/LLM_REFERENCE.md).

### Done gate

A planted overflow bug drops `r_Overflow <= '1'` on a write while the FIFO is full (the statement becomes `null`). That mutant is not production RTL. SymbiYosys BMC depth 12 with `smtbmc yices` fails property `a_ovf_set` at step 6 in under a second. `tbf formal` auto-exports `cex.script` (a `flow cex` script with `cmd ovf expect`) and `tb_*_replay.vhd` (`g_DEPTH` 4, verdict via `tbf_fail`). `tbf run` of that replay bench against the mutant FAILs under NVC, GHDL, and Questa. The live sby export is covered by `test_byte_fifo_overflow_bug_exports_and_fails_on_nvc_and_ghdl`. A frozen copy of the exported script and bench lives in `pytests/data/byte_fifo_ovf/` so `test_byte_fifo_overflow_fixture_fails_under_sim` can replay the same stimulus on NVC, GHDL, and Questa without sby (the laptop gate has Questa but not sby). The same bench against the good `byte_fifo` PASSes, because overflow is set. Reset in `rig.yaml` is a `pin_drv` so `cmd rst set` in the script drives the counterexample. `sim/formal.sh` runs every `lib/**/formal/*.sby` job (26 listed), one solver at a time. Light jobs are capped at 600 seconds and about 3.5 GiB (`TBF_SBY_MEM_KB`, default 3670016). Unsubstituted templates and the documented `can_cover` capacity limit are skipped and are not failures (`TBF_SBY_RUN_CAPACITY_LIMIT=1` forces `can_cover`). `can_prio` is uncapped by default (1800 s wall). `sim/formal.sh --list` prints those paths and does not call `sby`. The suite `sby` is invoked by path. Its wrapper selects the matching Yosys GHDL plugin for that process. The shell PATH is left alone so `tbf run --sim ghdl` stays on GHDL 5.

## tbf N2: post-synthesis `--netlist` and the bloat linter

`tbf run --netlist ghdl` synthesises the DUT with
`ghdl --synth --std=08 --out=vhdl`, caches the VHDL netlist, swaps it in
place of the DUT RTL, and runs the **same unmodified testbench** on NVC,
GHDL, or Questa. Packages such as `wb_pkg.vhd` stay at the front of the
source list. Proof level: self-checking simulation of the post-synth
netlist (not vendor timing, and not hardware).

```bash
tbf run tb_tbf_timer --sim nvc --netlist ghdl
tbf run tb_tbf_timer --sim ghdl --netlist ghdl --format json
tbf run tb_tbf_timer --sim nvc --netlist ghdl --bloat-fail
```

`--netlist` lives on the shared `add_run_args()` mixin, so `tbf run`,
`tbf daemon`, and `tbf verify *` all accept it, along with `--format`.
`--netlist-entity` selects the synthesis top when the source list has more
than one RTL unit (default: the last non-package, non-testbench file).
`--netlist quartus` is reserved for a MAX 10 gate-level + SDF path on
machines that have Quartus; it is capability-gated and not required to
import or run the rest of tbf.

The netlist is cached under `build/tbf-netlist-cache/<key[:16]>/<entity>_synth.vhd`,
keyed by backend, entity, GHDL version, DUT generics, and the SHA-256 of
the RTL + package bytes. Override the cache root with `$TBF_NETLIST_CACHE`.
A run writes `tbf_netlist.json` next to `tbf_summary.json` and, on a
passing or failing TBF run, attaches the same object as a `netlist` key
in the summary.

`tbf env doctor` reports `netlist.ghdl` and `netlist.quartus` availability.

### Bloat linter

After synthesis, tbf counts lines per entity in the netlist (entity
declaration plus every architecture of that entity). A compact breakdown
is printed to stderr:

```
tbf: netlist=ghdl entity=timer_ctrl cache=miss lines=1117 bloat=ok limit=50000 timer_ctrl=1117
```

The default limit is 50,000 lines (`--bloat-limit`, or `$TBF_BLOAT_LIMIT`;
`0` disables flagging). That limit lets `timer_ctrl` (~1.1k lines) pass
and flags `can_bsp`, whose GHDL netlist is about 430k lines because of a
dynamic-mux explosion. `--bloat-fail` turns a warning into exit 2 so the
explosion cannot land as a silent, 177-second compile in a later PR.

The linter does not need a testbench: `tbf.netlist.apply_netlist()` and
`lint_bloat()` are the Python entry points used by the tests.

### Tier 2: `--netlist quartus`

On a machine with Quartus Lite (set `QUARTUS_ROOTDIR` or put the Quartus
`bin64` directory on `PATH`), `tbf run --netlist quartus`
writes a temporary MAX 10 project (`10M50DAF484C7G` by default;
`$TBF_QUARTUS_FAMILY` / `$TBF_QUARTUS_DEVICE` override), runs
`quartus_map` (or `quartus_syn`), then
`quartus_eda --simulation --tool=questasim --format=vhdl`. The `.vho`
replaces the DUT RTL. Vendor VHDL from `quartus/eda/sim_lib` (`altera`,
`fiftyfivenm`) is compiled before the testbench so NVC, fork NVC, or
Questa can elaborate the netlist. GHDL is not supported for
`--netlist quartus`: GHDL 6 (and 5.1) rejects Intel's
`fiftyfivenm_atoms.vhd` because architectures declare signals before
the `VITAL_Level0` attribute (`first declaration must be the VITAL
attribute specification`). `-frelaxed` and `-fsynopsys` do not disable
that check. `tbf run --sim ghdl --netlist quartus` exits 2 with that
reason before `quartus_map` runs. `fiftyfivenm_atoms.vhd` is analysed
before `fiftyfivenm_components.vhd` because the components package uses
`work.fiftyfivenm_atom_pack`. NVC analyses the 1993 vendor
models with `--std=2008` (plus `--relaxed`)
so they share `STD.STANDARD` with the 2008 testbench and tbf library;
mixing 1993- and 2008-analysed units is a fatal NVC error. `--relaxed`
is an NVC *analysis* option and must be placed after `-a`; as a global
option it is a fatal "unrecognised global option". NVC also
adds the work directory to the library search path (`-L .`)
so those vendor libraries are visible at elaborate and run;
`install_elab` copies them out of the elab cache alongside `work`.
Questa still compiles the vendor files with `-93` and the testbench
with `-2008`. Tools are found via `$QUARTUS_ROOTDIR` and
well-known install paths; they do not have to be on `PATH`.

`--netlist-timing` runs `quartus_fit` and `quartus_sta` first, then EDA
with `--functional=off`. Quartus 25.1std Lite still emits a **functional**
`.vho` for MAX 10 (warning 10905: SDF is not supported for this device).
If an `.sdo` is produced, it is cached next to the netlist and Questa is
invoked with `-sdfmax`. Physical synthesis is forced OFF (KDB 355940). Every DUT port is assigned `VIRTUAL_PIN ON` so Quartus does not insert device I/O pads (`fiftyfivenm_io_ibuf` / `fiftyfivenm_io_obuf`). A top-level compile of `timer_ctrl` for the 10M50DAF484C7G package produced those pads, and fork NVC then timed out on the first Wishbone ack in `reset_defaults`. Quartus still emits those I/O primitives in the `.vho` even for virtual pins, so tbf collapses each `fiftyfivenm_io_ibuf` / `fiftyfivenm_io_obuf` to a direct `o <= i` assignment before caching the netlist.

Project work happens under `$TBF_NETLIST_CACHE` (default
`build/tbf-netlist-cache`).

### `rtl-vs-synth`

`tbf verify metamorphic <tb> --law rtl-vs-synth --sim nvc` runs the same
unmodified testbench on RTL (U0) and on `--netlist ghdl` (U1) and diffs
`TBF EVT` traces bit-for-bit, ignoring timestamps. `tb_tbf_timer` passes.
A seeded mutant, `tb_tbf_init_mismatch`, initialises `r` to `'1'` while
the async reset value is `'0'`. With reset held low, RTL keeps the
initial value; the GHDL netlist drops signal initialisers to model FPGA
power-up, the check fails, and the law reports FAIL (the mutant is
killed). GHDL often moves the initialiser onto a generated register
(for example `n10`); tbf strips every `signal ... :=` and will also
re-strip a cache hit that still has one, so a stale `.ok` cache cannot
hide the mutant.

```bash
tbf verify metamorphic tb_tbf_timer \
  --sim nvc --law rtl-vs-synth --format json
tbf verify metamorphic tb_tbf_init_mismatch \
  --sim nvc --law rtl-vs-synth   # exits 1: the init/reset mutant is killed
```
