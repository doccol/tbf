# Command-line and repository reference

Detailed reference for the `tbf` command line, simulator selection, output formats and the repository layout. Start with [QUICKSTART.md](QUICKSTART.md); the full map of docs is [INDEX.md](INDEX.md).

## Default simulator

A normal `tbf` command runs **one** simulator. `--sim` is optional everywhere.
Order: explicit `--sim` > env `TBF_SIM` > project file `.tbf.yaml` at the project
root (`sim: nvc`) > built-in default `questa`. If a default (env, file or built-in)
names a simulator that is not installed, tbf falls back to `nvc` (then `ghdl`,
`fork`) and prints `tbf: questa not found, using nvc (set TBF_SIM or --sim)` on
stderr. An explicit `--sim questa` that is unavailable still exits 2. `tbf env sims`
ends with a `default` line (json key `default`) showing the resolved choice.

Commands that compare simulators (`verify fault --campaign --sims`,
`python -m tbf.lrm_pack run --sims`, `verify metamorphic --law cross-sim --sims`,
`verify bisect --sim a,b`) use the single resolved simulator unless you opt in:
`--sims all` (or `--sim all` for bisect) means every installed reference
simulator, or give a comma list. `cross-sim` needs at least two, so it always
needs `--sims`. forkline stays an optional candidate: name it explicitly (the
lrm_pack `all` also adds it when found).

Questa Starter allows one vsim session, so tbf serialises Questa (`-j1` for
`--seeds`, `configs run`, `--suite` and campaigns) on Windows; set
`TBF_QUESTA_SINGLE=1` to force that elsewhere or `0` to lift it.

## Commands

`tbf --help` lists the commands below. `tbf --version` prints the installed version. New features are options of these commands, not new top-level commands. `tbf --help` also lists a few old names (`sims`, `cache`, `new`, `riggen`, `meta`, `shrink`, `fuzz`, `fault`, `mutate`) that still work and print a deprecation note, plus the non-deprecated shortcuts `whatif`, `rewind` and `formal` for the matching `tbf verify` sub-commands.

| Command | Purpose |
|---|---|
| `run` | compile and run one bench, discovered workspace pattern, or zero-arg workspace auto-run (elab cache, `--legacy` Tier-0 plain VHDL, `.tbf.yaml` auto-DAG, `--watch` DAG rerun, `--triage` probe localization, `-k` / `--isolate-tests`, `--memo`, `--netlist`, `--cover`, `--affected-since`, `--format card` / `--format llm`, `--suite run_all`) |
| `flow` | system flows through the Python flow engine (`rig.signals`, `watch`, `assign`), YAML `params:` tables, timing cards/HTML reports, board HIL, signature lockstep |
| `daemon` | warm simulator session |
| `gen` | generate a bench (`gen tb`), `shadow`, `rig`, `regs`, `psl`, `signals`, `.tbf.yaml` (`init`) |
| `verify` | `fuzz`, `shrink`, `fault` (incl. `--campaign` mutation scoring), `metamorphic`, `whatif`, `rewind`, `formal`, `bisect`, `xsim`, `gate` (`--repeat` flake + cross-sim gate), `probe` (`doccol/probe` zero-touch triage) |
| `configs` | YAML profiles, sweeps, pairwise |
| `cosim` | Python co-simulation channel |
| `env` | `sims`, `cache`, `sources`, `doctor` |

**Benchmarks, VUnit Compatibility & Bus BFMs**: On the 65-test GHDL rerun suite ([BENCHMARK.md](BENCHMARK.md)), `tbf` is **4.3x faster cold** (`8.51 s` vs `36.32 s`) and **38.7x faster warm with `--memo`** (`0.88 s` vs `34.10 s`) than VUnit, and passes **65/80** real pure-VUnit benches in `fpga-library` unmodified on NVC ([VUNIT_CONFORMANCE.md](VUNIT_CONFORMANCE.md)). `adapters/vunit_compat/` provides `vunit_context`, `data_types_context`, `vunit_vc_context` (`run_pkg`, `check_pkg`, `logging_pkg`, `queue_pkg`, `integer_array_pkg`, `memory_pkg`, `com_pkg`, plus entity VCs `axi_stream_master`/`slave`, `axi_lite_master`, `wishbone_master`). Native VHDL BFMs include [src/tbf_axi4_slave_pkg.vhd](../src/tbf_axi4_slave_pkg.vhd) with INCR/FIXED/WRAP bursts, narrow/unaligned `awsize`/`arsize` lanes, and out-of-order read responses (`ooo_mode`).

## Layout and use modes

* `src/` VHDL packages (order in `src/manifest.txt`), `examples/` benches, `py/` Python (`tbf`, `tbf_flow`, `tbf_cosim`), `pytests/`, `docs/`, `data/`, `questa/Run-TbfQuesta.bat`, `run.sh`, `run_all.sh`.
* **Standalone** (this repo checked out on its own): the project root is the repo itself. `lib/<mod>/rtl/` holds small snapshots of fpga-library RTL (timer_ctrl, byte_fifo, async_fifo, wb_pkg, uart, spi, i2c, dbg_sig_misr, udp_cap_rle) so the example benches run. `build/` is written under the repo root.
* **Host mode** (git submodule at `<host>/lib/tbf`, as in fpga-library): the project root is `<host>`, and the real `<host>/lib/<mod>/rtl` files are used; the fixtures here are ignored. `TBF_PROJECT_ROOT` overrides the detection.
* **External workspace mode** (`.tbf.yaml` in any project directory): configure `sim:`, optional `stop_time:`, `sources:` globs, and custom `libraries:` mappings once; `tbf run <tb>` (or `tbf run path/to/tb.vhd`, `tbf run "tb_*"`, `tbf run --list`) automatically resolves the VHDL dependency DAG (including VHDL-93 component instantiations and multi-library packages) with zero `--src` flags.
* **Non-intrusive legacy adoption**: unmodified plain VHDL-93/2008 testbenches (`assert ... severity error`, `std.env.finish`, free-running clocks with `--stop-time`, or `assert false report "End of simulation" severity failure`) run out-of-the-box via `tbf run` (auto-detected or `--legacy`) and emit a full schema-v2 `tbf_summary.json` (`legacy: true`). Dropping `use tbf.tbf_pkg.all;` into an existing bench works without `tbf_init` (lazy auto-init), and flat-pin Wishbone (`tbf_wb_pkg`) / AXI4-Lite (`tbf_axil_pkg`) overloads drive discrete DUT wires without wrapper records.
* `pytests/` modules that need host-only files (project rigs and flows under `projects/*/tbf`, the house benches `lib/*/tb/tb_tbf_*.vhd`, CAN/Ethernet RTL, `sim/formal.sh`) are not collected standalone and run in the host gate. See `HOST_ONLY_MODULES` in `pytests/conftest.py`.
* **Known limitation:** `tbf verify bisect` in commit mode walks the git history of the repo it runs in. In fpga-library, tbf is a submodule, so worktrees of fpga-library commits made after the split have an empty `lib/tbf` and those probes report SKIP. Bisect tbf itself inside this repo, where every commit has the tbf files.
* Windows/Questa: `questa\Run-TbfQuesta.bat` detects host versus standalone layout from its own location.

## Command line

`python -m tbf` reuses one analysed `tbf` library per simulator under `build/tbf-cache/<sim>/<key>/` and caches the elaborated work library under `build/tbf-elab-cache/<sim>/<key>/`. Testbench runs go in `build/tbf-run/<sim>/<tb>/`. A cached NVC rerun skips analyse and elaborate. The CLI never changes the process working directory; relative paths are resolved against the caller's cwd, and simulator subprocesses are given `cwd` equal to the repo root. `src/manifest.txt` is the single analysis order for `sims.py`, `run.sh`, `run_all.sh`, and `questa/Run-TbfQuesta.bat`. `pip install -e .` installs the `tbf`, `tbf-flow` and `tbf-mcp` console scripts plus bundled `src/` and `adapters/vunit_compat/`; `python -m tbf` with `PYTHONPATH=py` still works from a checkout without installing. `python -m tbf_flow` is the same command as `tbf flow`. Old verbs (`sims`, `cache`, `new`, `riggen`, `meta`, `shrink`, `fuzz`, `fault`, `mutate`) are aliases for one release and print a deprecation note on stderr. `--tb` and `--outdir` still work; the canonical forms are a positional `<tb>` and `-o/--out`. The Python facades are `from tbf import run, RunResult, riggen, meta, shrink, fuzz, fault, metamorphic` and `from tbf_flow import flow, run_flows, run_board_flows, SignalCatalog, CustomTransport, UdpPeer, FakePeer, FlowResult, to_card, to_llm, to_html`. `tbf` stays separate from `probe` at the frozen `tbf_abi_v1` seam.

```bash
tbf run tb_tbf_core --sim nvc
tbf run tb_tbf_axil::flat_pins --sim ghdl
tbf run tb_tbf_axil --sim ghdl --isolate-tests -j 3
tbf run tb_tbf_timer --sim nvc --netlist ghdl
tbf run tb_tbf_core --sim ghdl -g g_FAIL=1
tbf run tb_tbf_wb_tasks --sim nvc --no-cache
tbf env sims
tbf env cache
tbf env sources --hal portable
tbf env doctor --format json
tbf gen tb lib/timer/rtl/timer_ctrl.vhd --out build/tb
tbf flow path/to/flows.py --sim nvc --tb tb_tbf_rig
python -m tbf_flow path/to/flows.py --sim nvc --tb tb_tbf_rig
tbf configs show profiles.yaml fast_sim
```

`tbf run --netlist ghdl` replaces the DUT RTL with a cached `ghdl --synth` VHDL netlist and runs the same testbench; the per-entity bloat linter warns (or `--bloat-fail` exits 2) when a synthesised unit reaches 50,000 lines, which is how `can_bsp`'s 430k-line explosion is flagged. `--netlist quartus` is optional and capability-gated. See [NETLIST.md](NETLIST.md).

`tbf run` injects `g_DATA_DIR` (the repo `data/` directory, forward slashes, trailing slash) when any resolved source — the built-in bench list or files passed with `--src` — declares that string generic, unless the caller already passed `-g g_DATA_DIR=...`. That includes `tb_tbf_tbv2`, `tb_tbf_vec`, and an external testbench that declares the same generic. The VHDL generic itself defaults to an empty string; always let the runner inject the path, or pass `-g g_DATA_DIR=...`.

`tbf configs` loads YAML profiles (`extends`, sweeps, pairwise or full), checks generics against an entity, and runs one elaboration per `(sim, hashed generics)`. See [CONFIGS.md](CONFIGS.md).

`tbf gen tb <dut.vhd>` (alias: `tbf new`) writes `tb_<entity>.vhd` (clock, reset, Wishbone, AXI4-Lite, AXI-Stream when those ports are present, wrapped in `if tbf_run("sample") then`) and prints a `tbf run` line. It will not replace an existing file unless `--force` is set. The bench has `g_FAIL` (default 0); `-g g_FAIL=1` is a deliberate failing check. `tbf gen tb <dut.vhd> --regs <file.regs.yaml>` adds `if tbf_run("reset_defaults")` with one expect per readable register, using that register's `reset` (default 0). See [docs/L4.md](L4.md).

`tbf verify shrink <tb> --sim SIM --script FILE` (alias: `tbf shrink --tb TB`) reduces a failing rig script to a 1-minimal op list and writes `<out>/shrunk.script`. A step is one script op. The original script must FAIL. See [docs/L4.md](L4.md).

`tbf verify fuzz <tb> --sim SIM --script FILE` (alias: `tbf fuzz --tb TB`) mutates that script under `tbf run --cover` and keeps a mutant that hits a new coverage bin. `--cover` is nvc and fork only. A `TBF_COV_DUMP` file is used when fork NVC writes one; otherwise the run's `.ncdb` is exported. See [docs/L4.md](L4.md).

`tbf verify fault <tb> --sim fork` (alias: `tbf fault --tb TB`) loads a stuck-at through `tbf_fault_load` when `TBF_CAP_FAULT` is set. `tbf verify fault --mutate` (alias: `tbf mutate`) forces the same net by editing the DUT source. See [docs/L4.md](L4.md). `tbf verify fault <tb> --campaign --dut FILE` grades the bench: many source mutants on every `--sims` simulator, a mutation score per bench, survivors split into `unchecked` and `unexercised`, and on fork NVC a map of DUT signals no check observes. See [ADEQUACY.md](ADEQUACY.md).

`tbf verify whatif <tb> --sim SIM` (alias: `tbf whatif`, not deprecated) searches the causal cone for one stuck-at that flips FAIL to PASS and writes a `counterfactual` object into `tbf_summary.json`. See [WHATIF.md](WHATIF.md).

`tbf verify rewind <tb> --sim SIM` (alias: `tbf rewind`, not deprecated) and `tbf run --rewind` soak with waves off and, on failure, replay with `fail.fst` and `TBF_CONE_JSON_PATH`. Default mode is elab-cache. See [REWIND.md](REWIND.md).

`tbf verify formal` (alias: `tbf formal`, not deprecated) runs `sby` on a `.sby` file and, on FAIL, writes `cex.script` plus a `tbf_fail` replay bench. `--export-sim` reads a `.yw`, `.vcd`, or sby workdir without a testbench or `--sim`. See [FORMAL.md](FORMAL.md).

`tbf verify bisect <tb> --sim SIM --good A [--bad B]` finds the first commit on the first-parent path where the bench goes from PASS to FAIL, then runs `shrink.ddmin` over that commit's hunks and writes the 1-minimal failing hunk set as `minimal.patch` plus `report.json` under `build/bisect/<tb>-<sim>/`. `--src REL` (repeatable) runs this tbf as a fixed harness on files taken from each commit; without it each commit's own `tbf run` is used. A comma list in `--sim` bisects per simulator and reports cross-sim agreement. Probes use one disposable worktree that is moved aside, never deleted. No alias: it is only a `verify` sub-command. See [BISECT.md](BISECT.md).

`tbf verify metamorphic <tb> --law LAW` compares a baseline universe to perturbed ones (dirty-reset, clock-skew, backpressure, generic-sweep, cross-sim, rtl-vs-synth) with no golden model. See [METAMORPHIC.md](METAMORPHIC.md).

`tbf gen regs FILE.regs.yaml --out DIR` (alias: `tbf meta --outdir DIR`) writes `<name>_regs_pkg.vhd` and `<name>_regs.py` (addresses, field masks, and `LOCS` file:line attribution). See [docs/L4.md](L4.md).

`tbf gen psl rig.yaml` writes PSL comments for the rig monitors. `tbf gen rig --emit-psl` and `tbf riggen --emit-psl` write the same text. See [FORMAL.md](FORMAL.md).

`tbf flow <spec> --sim SIM [--tb TB] [--only NAME] [--format human|llm|json]` runs a YAML flow table or a Python flow module. `python -m tbf_flow` is the same command. `--board <ip>` drives a board peer instead of a simulator. `tbf cosim serve` wraps `python -m tbf_cosim serve`; `python -m tbf_cosim run` is unchanged and is what `Run-TbfQuesta.bat` uses.

`--no-cache` analyses every source in the work directory, the same split `run.sh` uses (`src/` into library `tbf`, everything else into `work`). The last line is `tbf: PASS|FAIL <tb> sim=<sim> wall_ms=<ms> cache=hit|miss|off`.

`TBF_FORK_NVC` (fork NVC; there is no built-in default path and no fallback to stock `nvc`), `NVC` / `GHDL`, and Questa (`QUESTA_DIR`, then legacy `QDIR`, then `vsim` on `PATH`) locate the simulator binaries. `tbf env sims` shows `not configured` with the variable to set when one is missing. The vsim license banner is hidden on the console (it stays in the log); set `TBF_SHOW_BANNER=1` to show it. Output goes to `build/tbf-run/<sim>/<tb>/` (including
`tbf_summary.json`, and `fail.fst` on `fork`).

## Conformance pack

[CONFORMANCE.md](CONFORMANCE.md) describes the LRM conformance pack (`tb_tbf_lrm_*`, `python -m tbf.lrm_pack`): 148 language cases (138 table cases + 10 legal trap-bench operations) and 20 runtime traps with Python-computed expected values. It must pass on GHDL, stock NVC, fork NVC and Questa, and it qualifies the optional forkline candidate.

## Candidate simulator: forkline

`forkline` is optional. Set `FORKLINE` to the binary or put `forkline` on `PATH`. `TBF_FORKLINE_STOP` is the simulation stop time (default `3600sec`; a bench ends itself with `finish`, so this is only a ceiling, and a short value such as `1ms` stops long benches like `tb_tbf_time` before they print their summary). It is not one of GHDL, stock NVC, fork NVC, or Questa, and it is never part of the four-simulator identical-verdict invariant. `tbf env sims` lists it as `candidate`. When the binary is missing, `tbf run --sim forkline` exits 2 and prints `forkline not found: set FORKLINE=/path/to/forkline or put it on PATH (optional candidate simulator, skipped)`. A bench that says `library tbf;` is compiled with `--lib tbf=<workdir>/forkline-tbf` (the core sources copied there). The analysed library cache is not used. `--cover`, `--netlist`, `--seeds`, and `--rewind` are rejected on this candidate.

```bash
FORKLINE=/path/to/forkline tbf run tb_tbf_core --sim forkline
tbf verify metamorphic --law cross-sim --tb tb_tbf_core --sims ghdl,forkline
```

## Bench examples

From `examples/tb_tbf_timer.vhd` (DUT: `lib/timer/rtl/timer_ctrl.vhd`, house wishbone-like host):

```vhdl
tbf_init("tb_tbf_timer");
tbf_test("reset_defaults");
tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#08#, 100, what => "PERIOD");

tbf_test("overflow_irq");
tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#08#, 8);          -- PERIOD
tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#20#, 1);          -- IE
tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#00#, 1);          -- CTRL.EN
wait_until_eq(w_Clk, w_IRQ, '1', 2 us, "o_IRQ");
check_eq(w_IRQ, '0', "o_IRQ");
...
tbf_finish;                                               -- summary, tbf_summary.json, exit code
```

Producer/consumer with a scoreboard (`examples/tb_tbf_fifo.vhd`, DUT `byte_fifo`): two processes gate on the
test name, the main process joins them.

```vhdl
tbf_test("stream");  tbf_fork(2);  tbf_join(400 us);     -- main
-- p_Producer: tbf_await_test(w_Clk, "stream"); ... sb.expect(v_Byte); ... tbf_task_done;
-- p_Consumer: tbf_await_test(w_Clk, "stream"); ... sb.actual(w_Rd_Data, "fifo read data"); ... tbf_task_done;
```

Constrained random (`tbf_rand_pkg`, full write-up in [RAND.md](RAND.md)). The suite
seed is an argument of `tbf_init`. It is printed on `TBF SUMMARY` (`seed=`), on every `TBF FAIL` line
(`seed=` and `test_seed=`), and stored in `tbf_summary.json` (`"seed"`, and `"test_seed"` on each test).

```vhdl
tbf_init("tb_tbf_fifo_rand", seed => 42);
tbf_test("stream");
r.seed_from_test;                                 -- same stream given suite seed + test name
v := r.uniform(0, 255);
b := r.rand_slv(8);
if r.weighted((60, 40)) = 0 then                  -- write, else idle
  sb.expect(b);
end if;
```

Tasks (`tbf_task_pkg`, `tbf_wbq_pkg`). Full rules, including the strictly-later visibility that
keeps GHDL, NVC and fork NVC on the same edge, are in [TASKS.md](TASKS.md).

```vhdl
g_Workers : for i in 0 to 3 generate
  p_Worker : process
    variable v_Job : t_tbf_job;
  begin
    loop
      tbf_worker_wait(w_Clk, v_Job);
      tbf_wbq_write(w_Clk, 16#08#, v_Job.arg);
      tbf_worker_done(v_Job, v_Job.arg);
    end loop;
  end process p_Worker;
end generate g_Workers;
-- p_WB: tbf_wb_serve(w_Clk, wb_m2s, wb_s2m);  p_Main: h := tbf_spawn(1, 8, "cfg"); tbf_join(w_Clk, h);
```

## Calling Python from a test

`tbf_py_pkg` + the `tbf_cosim` Python package/pytest plugin give lock-step calls to NumPy or any Python model over plain
textio (pipes or polled files), with call timeout, watchdog and `tbf_summary.json` collected into pytest. Guide:
[COSIM_GUIDE.md](COSIM_GUIDE.md), protocol: [COSIM.md](COSIM.md).

```bash
python -m pytest -q ./pytests          # ghdl, nvc, fork, fifo and file
# L4.6 portability (ghdl, nvc, fork, questa when present): pytests/test_portability_contract.py
```

## Failure output

```
** Error: 1026ns+0: TBF FAIL tb_tbf_timer.pwm_duty @ 1026 ns  o_PWM0 high clocks per period: expected 4, got 3
** Error: 965ns+1: TBF FAIL tb_tbf_fifo.stream @ 965 ns  fifo:fifo read data: expected 0x25 (37), got 0x24 (36) [bits differing: 0]
```

`tbf_summary.json` carries the same data (test, time in ns, name, expected, actual) for tools and LLMs.

A bare VHDL `assert` or `report` at `severity error` or `failure` that is not a
tbf check also fails the run (`foreign_assert` in the summary). Opt out with
`tbf run --allow-assert`, `TBF_ALLOW_ASSERT=1`, or `allow_assert: true` in
`.tbf.yaml`. Legacy (Tier-0) benches already treat a severity-error assert as a
failure; `--allow-assert` does not change that.

A tbf bench that never reaches `tbf_finish` (stopped by `--stop-time`, a
watchdog outside tbf, or a simulator abort) writes no summary of its own. The
runner reports that as a `no_summary` runtime failure with exit 1, not as a
compile or elaboration error.

`check_match(actual, expected, what)` compares `std_logic_vector` values with
`'-'` in `expected` as a don't-care (the `std_match` rule); use it instead of
`check_eq` when some bits are not specified.

## Files

| File | What |
|---|---|
| `src/tbf_ctrl_pkg.vhd` | protected `t_tbf_ctrl`: test log, failure log, JSON text, fork barrier |
| `src/tbf_pkg.vhd` | `tbf_init/test/finish/fail`, `check_*`, `await_*`, `wait_until_eq`, `tbf_fork/join`, `tbf_watchdog`; holds `shared variable tbf_ctrl` |
| `src/tbf_queue_pkg.vhd` | `t_tbf_queue` (variable-width slv queue), `t_tbf_sb` in-order scoreboard |
| `src/tbf_wb_pkg.vhd` | wishbone-like master BFM: `sel`, classic and pipelined bursts |
| `src/tbf_vecmath_pkg.vhd` | FIR, DFT, quantised sine, LFSR, q-format helpers |
| `src/tbf_hal_pkg.vhd` | Frozen HAL spec (caps, wall, bulk f64/i32/u8). See [HAL.md](HAL.md) |
| `src/tbf_hal_portable_body.vhd`, `src/tbf_hal_nvc_body.vhd` | Swappable HAL bodies (portable vs VHPIDIRECT). The CLI compiles one |
| `src/tbf_hal_mem_pkg.vhd` | In-memory / `file of character` backend used by both bodies |
| `src/tbf_blob_pkg.vhd` | Byte-blob arena (`blob:<id>`) for large frames |
| `src/tbf_binio_pkg.vhd` | TBV1 int32 files and TBV2 i8/i16/i32/f64 |
| `src/tbf_rand_pkg.vhd` | `t_tbf_rand` / `t_tbf_randc` / `t_tbf_cov` and coverage v2. See [RAND.md](RAND.md) |
| `src/tbf_task_pkg.vhd` | Worker pool: `tbf_spawn` / `tbf_kill` / `tbf_join` / `tbf_tick`. See [TASKS.md](TASKS.md) |
| `src/tbf_wbq_pkg.vhd` | One Wishbone owner (`tbf_wb_serve`), `sel`, classic bursts |
| `src/tbf_axis_pkg.vhd` | AXI-Stream source, sink, frame scoreboard (`throttle_pct` 0..99) |
| `src/tbf_sb_pkg.vhd` | keyed out-of-order scoreboard `t_sb_ooo` |
| `src/tbf_uart_pkg.vhd` | UART wire BFM. `tb_tbf_uart` drives `uart_ctrl` and `byte_fifo` |
| `src/tbf_spi_pkg.vhd` | SPI pin BFM against `spi_master` / `spi_slave` |
| `src/tbf_i2c_pkg.vhd` | I2C target BFM against `i2c_master` |
| `src/tbf_evt_pkg.vhd` | Timestamped event ring (`tbf_evt_post`, `tbf_evt_expect_seq`, `tbf_evt_dump`) |
| `src/tbf_mon_pkg.vhd` | Observation monitors armed by name: forbid, window, cycle_time, stable, pulse_width ([SPEC.md](SPEC.md)) |
| `src/tbf_ep_pkg.vhd` | Endpoint contract: command FIFO per endpoint, busy/idle, event posting ([SPEC.md](SPEC.md)) |
| `src/tbf_ep_uart_pkg.vhd`, `src/tbf_ep_wb_pkg.vhd`, `src/tbf_ep_axis_pkg.vhd`, `src/tbf_ep_pin_pkg.vhd`, `src/tbf_ep_rmii_pkg.vhd` | Endpoints for UART, Wishbone, AXI-Stream, pins and PHY-side RMII ([FLOW.md](FLOW.md)) |
| `src/tbf_rig_pkg.vhd` | Warm-rig script runner with `RIG_RESET` ([FLOW.md](FLOW.md)) |
| `py/tbf/riggen.py` | `tbf gen rig rig.yaml` (alias `tbf riggen`): generate a rig testbench from a short YAML ([FLOW.md](FLOW.md)) |
| `py/tbf/meta.py` | `tbf gen regs *.regs.yaml` (alias `tbf meta`): VHDL package and Python registers, with `LOCS` file:line ([L4.md](L4.md)) |
| `py/tbf_flow/cli.py` | `tbf flow` / `python -m tbf_flow`: run a YAML or Python flow spec |
| `py/tbf_flow/` | Flow DSL, YAML tables, packet codecs, runner with isolate retry, LLM/Mermaid/HTML reports ([FLOW.md](FLOW.md)) |
| `adapters/` | optional `tbf_osvvm_pkg`, `tbf_vunit_pkg`, and the `vunit_lib` shim in `adapters/vunit_compat/`. See [ADAPTERS.md](ADAPTERS.md) |
| `docs/TASKS.md` | Task model, R1..R5 visibility, both APIs, attribution (`task=` / `"task"`) |
| `py/tbf_vec.py`, `py/gen_golden.py`, `data/*.bin` | Python side of the file contract and the committed golden vectors |
| `data/golden_randsig.txt` | bit-identical `RANDSIG` lines from `tb_tbf_rand` |
| `examples/tb_tbf_*.vhd` | self-tests (core, queue, wb, vec, rand) and DUT examples (timer, fifo, fifo_rand) |
| `docs/RAND.md` | constrained-random API, seeds, and limits |
| `src/tbf_py_state_pkg.vhd`, `src/tbf_py_pkg.vhd` | Python co-sim channel: `py_init`, `pa_*` builders, typed `py_*` calls |
| `py/tbf_cosim/` | Python server, simulator adapters (GHDL, NVC, fork, Questa), `Session` watchdog, pytest plugin, CLI |
| `pytests/` | pytest suite for the co-sim stack (pure Python plus every simulator) |
| `questa/Run-TbfQuesta.bat` | Windows Questa runner: all testbenches (pass, deliberate fail, golden signatures) plus the Python co-sim part; verdict from `tbf_summary.json` |

## Output formats

`tbf run`, `tbf flow`, `tbf daemon`, `tbf verify {fuzz,shrink,fault,metamorphic,bisect}`, and `tbf env {sims,cache,sources,doctor}` take `--format human|llm|json|card` (default `human`; `tbf flow` also accepts `--html PATH` for timing & signal-check HTML reports). `llm` is at most 15 lines; `json` is a machine-readable object.

- `human` streams the simulator log, then one verdict line: `tbf: PASS|FAIL <tb> sim=<sim> wall_ms=<ms> cache=hit|miss|off`.
- `llm` does not stream the simulator. A pass is one line, `PASS <tb> sim=<sim> tests=<n> checks=<n> wall_ms=<n>`. A fail is a block of 8–15 lines: a `FAIL` header, up to three failures, `recent:` (up to five events), `repro:`, `wave:` when a wave was kept, and `summary:`. Optional `causal_cone` adds a `cone:` section (up to three `basename:line` events) and a tripped `x_guard` adds one `x_guard:` line. Those lines replace the padding. With either field present the block may use 18 lines so repro and summary stay. A pass with neither stays one line.
- `json` prints only the merged summary object.

Before each run the CLI moves aside any existing `tbf_summary.json`, `tbf_cone.json`, and `tbf_xguard.json` in the work directory (never deletes them), so a simulator that exits 0 without writing a new summary — typical of Questa after a VHDL abort — cannot report a stale PASS. After every run the CLI rewrites `tbf_summary.json` in the work directory (atomically). VHDL keys stay as the simulator wrote them. The runner adds `sim`, `sim_version` (first line of `vsim -version` on Questa, `<sim> --version` on GHDL and NVC), `wall_ms`, `repro_cmd`, `artifacts` (`workdir`, `wave_file`, `wave_window_ns`), and `runner` (`tbf-cli`). `repro_cmd` is a shell command from the repo root with the same `--sim`, `-g`, and `--src` values. Fork runs that leave `fail.fst` set `wave_file` to that path and `wave_window_ns` to 20000. Optional `causal_cone` and `x_guard` are kept when the summary already has them. Otherwise the merge reads `tbf_cone.json` / `tbf_xguard.json` (or `TBF_CONE_JSON_PATH` / `TBF_XGUARD_JSON_PATH`) and, for a trip, the first `TBF_XGUARD_TRIP` line in the run log. Invalid sidecar JSON is skipped. If the simulator never wrote a summary, the file is a short document with those runner keys, `"totals": null`, and `"error"`. Exit codes stay 0 (pass), 1 (fail), and 2 (tool error).

## Seeds and fault-check

`--seeds SPEC` runs the same testbench once per seed. `SPEC` is an inclusive range (`1..8`), a comma list (`1,2,7`), or a mix (`1..10,42`). `-j N` is the worker count (default `min(8, os.cpu_count())`). `--seed-generic NAME` (default `g_SEED`) is passed as `-g NAME=<seed>`. The cached `tbf` library is built once before the workers start. Each seed has its own directory `<workdir>/seed_<n>/` and its own simulator process.

A passing seed prints `seed=<n> PASS wall_ms=<n>`. `--format llm` prints only the failing seeds, then one total line: `tbf: seeds <passed>/<total> PASS|FAIL <tb> sim=<sim>`. Any failure also prints `repro:` for the first failing seed and exits 1. `<workdir>/seeds.json` lists `verdict`, `wall_ms`, `workdir`, and `repro_cmd` for every seed.

`--fault-check GEN=VAL` (repeatable) runs after the normal run or seed sweep passes. That variant must fail with a TBF failure. Success prints `tbf: fault-check ok GEN=VAL`. A variant that passes prints `tbf: FAULT-CHECK FAILED <tb> GEN=VAL passed but must fail` and exits 1.

```bash
tbf run tb_tbf_fifo_rand --sim nvc --seeds 1..8 -j 4
tbf run tb_tbf_fifo_rand --sim nvc --fault-check g_FAULT=1
```
