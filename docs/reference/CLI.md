# Command-line and repository reference

Generic profiles and sweeps are [below](#generic-profiles-and-sweeps). The `tbf-mcp` server is [below](#tbf-mcp).

Detailed reference for the `tbf` command line, simulator selection, output formats and the repository layout. Start with [QUICKSTART.md](../start/QUICKSTART.md); the full map of docs is [README.md](../README.md).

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

`tbf` without arguments prints a project-aware quickstart guide with recommended commands (bare `tbf verify`, `tbf gen`, `tbf env`, `tbf configs`, and `tbf cosim` likewise print tailored group guides). `tbf --help` lists all commands cleanly (grouping deprecated aliases into a footer), and typo errors suggest close commands, flags, or testbenches (`Did you mean: ...`). `tbf env completion [bash|zsh|fish|powershell] [--install]` installs fast schema-cached `<Tab>` completion (including `tb::subtest`, `-g <GENERIC>=`, and YAML `profiles:` names; on Windows it auto-detects PowerShell 5.1 vs 7 and OneDrive Documents, overridable via `TBF_PWSH_PROFILE`). Old names (`sims`, `cache`, `new`, `riggen`, `meta`, `shrink`, `fuzz`, `fault`, `mutate`) remain supported with a deprecation note, plus the non-deprecated shortcuts `signoff`, `whatif`, `rewind`, and `formal` for the matching `tbf verify` sub-commands.

| Command | Purpose |
|---|---|
| `run` | compile and run one bench, discovered workspace pattern, or zero-arg workspace auto-run (elab cache, `--legacy` Tier-0 plain VHDL, `.tbf.yaml` auto-DAG, `--watch` DAG rerun, `--triage` probe localization, `-k` / `--isolate-tests`, `--memo`, `--netlist`, `--cover`, `--affected-since`, `--format card` (`try next:` on FAIL/compile ERROR) / `--format llm`, `--suite run_all`) |
| `flow` | system flows through the Python flow engine (`rig.signals`, `watch`, `assign`), YAML `params:` tables, timing cards/HTML reports, board HIL, signature lockstep |
| `daemon` | warm simulator session |
| `gen` | generate a bench (`gen tb`), `shadow`, `rig`, `regs`, `psl`, `signals`, `.tbf.yaml` (`init`) |
| `verify` | `signoff` (also top-level `tbf signoff`, with stage-aware `try next:` hints on FAIL/ERROR), `fuzz`, `shrink`, `fault` (incl. `--campaign` mutation scoring), `metamorphic`, `whatif`, `rewind`, `formal`, `bisect`, `xsim`, `gate` (`--repeat` flake + cross-sim gate), `probe`, `cdc`, `chaos`, `slice`, `diff`, `fix`, `mine`, `hw-replay`, `eq`, `close` |
| `configs` | YAML profiles, sweeps, pairwise |
| `cosim` | Python co-simulation channel |
| `env` | `sims`, `cache`, `sources`, `doctor`, `completion` (`--install` for bash/zsh/fish/powershell `<Tab>` completion) |

**VUnit Compatibility & Bus BFMs**: `tbf` passes **77/82** real pure-VUnit benches in `fpga-library` unmodified on NVC (**82/82** with `.tbf.yaml` per-bench config; [CONFORMANCE.md](CONFORMANCE.md#fpga-library-vunit-conformance-report)). `adapters/vunit_compat/` provides `vunit_context`, `data_types_context`, `vunit_vc_context` (`run_pkg`, `check_pkg`, `logging_pkg`, `queue_pkg`, `integer_array_pkg`, `memory_pkg`, `com_pkg`, plus entity VCs `axi_stream_master`/`slave`, `axi_lite_master`, `wishbone_master`). Native VHDL BFMs include [src/tbf_axi4_slave_pkg.vhd](../../src/tbf_axi4_slave_pkg.vhd) with INCR/FIXED/WRAP bursts, narrow/unaligned `awsize`/`arsize` lanes, and out-of-order read responses (`ooo_mode`).

## Layout and use modes

* `src/` VHDL packages (order in `src/manifest.txt`), `examples/` benches, `py/` Python (`tbf`, `tbf_flow`, `tbf_cosim`), `pytests/`, `docs/` (`start/`, `guides/` with `hardware/`, `reference/`, `simulators/`, `design/`; [README.md](../README.md)), `data/`, `questa/Run-TbfQuesta.bat`, `run.sh`, `run_all.sh`.
* **Standalone** (this repo checked out on its own): the project root is the repo itself. `lib/<mod>/rtl/` holds small snapshots of fpga-library RTL (timer_ctrl, byte_fifo, async_fifo, wb_pkg, uart, spi, i2c, dbg_sig_misr, udp_cap_rle) so the example benches run. `build/` is written under the repo root.
* **Host mode** (git submodule at `<host>/lib/tbf`, as in fpga-library): the project root is `<host>`, and the real `<host>/lib/<mod>/rtl` files are used; the fixtures here are ignored. `TBF_PROJECT_ROOT` overrides the detection.
* **External workspace mode** (`.tbf.yaml` in any project directory): configure `sim:`, optional `stop_time:`, `timeout_s:`, `osvvm_dir:`, `sources:` / `exclude:` / `prefer:` globs, custom `libraries:` mappings, and per-bench `benches:` entries (`generics`, `mkdir`, `stage_files`, `isolate_tests`, `sources`, `exclude`, `timeout_s`, `stop_time`, `allow_assert`, `skip`, `tags`) once; `tbf run <tb>` (or `tbf run path/to/tb.vhd`, `tbf run "tb_*"`, `tbf run --list`, `tbf run --discover [--tag TAG] [--include-skipped] [--junit-xml PATH] [--cobertura PATH]`) automatically resolves the VHDL dependency DAG (including VHDL-93 component instantiations and multi-library packages) with zero `--src` flags, writes `workspace_summary.json`, combines per-bench JUnit XML, and merges workspace coverage into Cobertura XML. Also supports `TBF_CONFIG_FILE`, `TBF_WORKSPACE_ROOT`, and `TBF_OSVVM_DIR`.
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
tbf run tb_tbf_rerun_suite --isolate-tests --memo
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

`tbf run --isolate-tests --memo` stores a verdict per `tbf_run` name. See [VERIFY.md](../guides/VERIFY.md#known-limits).

`tbf run --netlist ghdl` replaces the DUT RTL with a cached `ghdl --synth` VHDL netlist and runs the same testbench; the per-entity bloat linter warns (or `--bloat-fail` exits 2) when a synthesised unit reaches 50,000 lines, which is how `can_bsp`'s 430k-line explosion is flagged. `--netlist quartus` is optional and capability-gated. See [VERIFY.md](../guides/VERIFY.md#tbf-n2-post-synthesis---netlist-and-the-bloat-linter).

`tbf run` injects `g_DATA_DIR` (the repo `data/` directory, forward slashes, trailing slash) when any resolved source — the built-in bench list or files passed with `--src` — declares that string generic, unless the caller already passed `-g g_DATA_DIR=...`. That includes `tb_tbf_tbv2`, `tb_tbf_vec`, and an external testbench that declares the same generic. The VHDL generic itself defaults to an empty string; always let the runner inject the path, or pass `-g g_DATA_DIR=...`.

`tbf configs` loads YAML profiles (`extends`, sweeps, pairwise or full), checks generics against an entity, and runs one elaboration per `(sim, hashed generics)`. See [CLI.md](#generic-profiles-and-sweeps).

`tbf gen tb <dut.vhd>` (alias: `tbf new`) writes `tb_<entity>.vhd` (clock, reset, Wishbone, AXI4-Lite, AXI-Stream when those ports are present, wrapped in `if tbf_run("sample") then`) and prints a `tbf run` line. It will not replace an existing file unless `--force` is set. The bench has `g_FAIL` (default 0); `-g g_FAIL=1` is a deliberate failing check. `tbf gen tb <dut.vhd> --regs <file.regs.yaml>` adds `if tbf_run("reset_defaults")` with one expect per readable register, using that register's `reset` (default 0). See [docs/design/HAL.md](../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop).

`tbf verify shrink <tb> --sim SIM --script FILE` (alias: `tbf shrink --tb TB`) reduces a failing rig script to a 1-minimal op list and writes `<out>/shrunk.script`. A step is one script op. The original script must FAIL. See [docs/design/HAL.md](../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop).

`tbf verify fuzz <tb> --sim SIM [--script FILE]` (alias: `tbf fuzz --tb TB`) mutates a rig script under `tbf run --cover` (`ghdl`, `nvc`, `fork`, `questa`), or with `--sim forkline` runs Forkline's coverage-guided RTL fuzzer (`--budget`, `--clock`, `--reset`, `--xguard`, `--emit-tb`, `--emit-wave`, `--cov`, `--oracle nvc|ghdl`). See [docs/design/HAL.md](../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop).

`tbf verify cover <tb> --sim SIM` runs seeds until coverage v2 goals are met, merging missed bins across seeds (a bin closes when any seed hits it). `--format llm` prints a `to hit:` line for each bin still open. Memo stays off. See [RAND.md](../guides/RAND.md#coverage-campaign). `tbf verify cover --merge PATH ... [-o merged] [--merge-mode union|intersect] [--cobertura PATH] [--html DIR] [--exclude-file PATH] [--per-file] [--relative DIR] --sim nvc|fork|forkline` merges `.ncdb` (`nvc`/`fork`) or `.fcov.json` (`forkline`) code-coverage databases across benches/runs and exports Cobertura XML (plus HTML on `nvc`/`fork`; `tbf run --cover [--cover-spec FILE] [--cobertura PATH]` enables coverage and exports per-run Cobertura XML directly).

`tbf verify fault <tb> --sim fork` (alias: `tbf fault --tb TB`) loads a stuck-at through `tbf_fault_load` when `TBF_CAP_FAULT` is set. `tbf verify fault --mutate` (alias: `tbf mutate`) forces the same net by editing the DUT source. See [docs/design/HAL.md](../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop). `tbf verify fault <tb> --campaign --dut FILE` grades the bench: many source mutants on every `--sims` simulator, a mutation score per bench, survivors split into `unchecked` and `unexercised`, and on fork NVC a map of DUT signals no check observes. With `--sim forkline`, single runs execute native `forkline fault` (`--model`, `--scope`, `--include`, `--at`, `--detect`, `--coi-prune`), and `--campaign` executes native `forkline mutate` (supporting `--elim-equiv` solver proving and writing `campaign.json` / `campaign.html`). See [VERIFY.md](../guides/VERIFY.md#tbf-verify-fault---campaign).

`tbf verify whatif <tb> --sim SIM` (alias: `tbf whatif`, not deprecated) searches the causal cone for one stuck-at that flips FAIL to PASS and writes a `counterfactual` object into `tbf_summary.json` (with `--sim forkline`, delegates directly to Forkline CoW `why` root-cause localization). See [VERIFY.md](../guides/VERIFY.md#tbf-verify-whatif).

`tbf verify rewind <tb> --sim SIM` (alias: `tbf rewind`, not deprecated) and `tbf run --rewind` soak with waves off and, on failure, replay with `fail.fst` and `TBF_CONE_JSON_PATH` (on `forkline`, single-pass `--wave-on-error` flight recorder + `forkline why` causal cone). Default mode is elab-cache. See [VERIFY.md](../guides/VERIFY.md#tbf-rewind).

`tbf verify cdc <top> [--src FILE ...] [--related-clocks A:B] [--sdc PATH] [--waive RULE] [--async-inputs]` runs Forkline's static Clock-Domain-Crossing and async-reset glitch analyzer and writes `<workdir>/tbf_cdc.json`.

`tbf verify chaos <tb> [--scope PATH] [--at TIME] [--xprop|--no-xprop] [--rdw] [--seeds N] [--qual EXPR] [--observe SIG]` runs Forkline's CoW power-up randomization, X-propagation, and BRAM read-during-write divergence check and writes `<workdir>/tbf_chaos.json`.

`tbf verify slice <tb> --sig PATH [--at TIME] [--depth N] [--inject PATH --bit N --at-inject TIME]` runs Forkline's dynamic backward causal slice and writes `<workdir>/tbf_slice.json`. `tbf verify diff <tb> --inject PATH --at TIME [--bit N] [--sig PATH]` pinpoints the exact first divergence between golden and faulty timelines (`<workdir>/tbf_diff.json`).

`tbf verify fix <top> [--scope PATH] [--file SUBSTR] [--psl] [--prove] [--solver SOLVER] [--cycles N] [--all] [--apply]` synthesizes and verifies minimal 1-line VHDL patches via CoW simulation or Z3 k-induction (`<workdir>/tbf_fix.json`).

`tbf verify mine <tb> [--scope PATH] [--clock SIG] [--reset SIG] [--rank-mutants] [--emit-hw-monitor OUT.vhd]` mines dynamic RTL invariants and optionally emits a synthesizable VHDL-2008 monitor (`<workdir>/tbf_mine.json`).

`tbf verify hw-replay [top] --capture FILE [--scope SCOPE] [--tick-ns N] [--map CAP=PORT] [--emit-tb OUT.vhd]` replays VCD/CSV/JSON silicon captures against RTL or emits a standalone VHDL replay testbench (`<workdir>/tbf_hw_replay.json`).

`tbf verify eq --ref ENT_A --impl ENT_B [--cycles N] [--prove] [--output PORT] [--clock SIG] [--solver SOLVER] [--no-solve]` formally proves combinational/sequential RTL equivalence via Forkline (`<workdir>/tbf_eq.json`).

`tbf verify close <top> --cov FILE.fcov.json [--cycles N] [--solver SOLVER] [--out-dir DIR]` synthesizes SMT-guided concrete witnesses for uncovered FSM/toggle holes (`<workdir>/tbf_close.json`).

`tbf verify formal` (alias: `tbf formal`, not deprecated) runs `sby` on a `.sby` file (or Forkline native BMC / k-induction / PSL / reachability when `--sim forkline`, `--psl`, `--prove`, `--target`, or `--top` is given) and, on FAIL, writes `cex.script` plus a `tbf_fail` replay bench (or `<workdir>/tbf_formal.json`). `--export-sim` reads a `.yw`, `.vcd`, or sby workdir without a testbench or `--sim`. See [VERIFY.md](../guides/VERIFY.md#tbf-verify-formal).

`tbf verify bisect <tb> --sim SIM --good A [--bad B]` finds the first commit on the first-parent path where the bench goes from PASS to FAIL, then runs `shrink.ddmin` over that commit's hunks and writes the 1-minimal failing hunk set as `minimal.patch` plus `report.json` under `build/bisect/<tb>-<sim>/`. `--src REL` (repeatable) runs this tbf as a fixed harness on files taken from each commit; without it each commit's own `tbf run` is used. A comma list in `--sim` bisects per simulator and reports cross-sim agreement. Probes use one disposable worktree that is moved aside, never deleted. No alias: it is only a `verify` sub-command. See [VERIFY.md](../guides/VERIFY.md#tbf-verify-bisect).

`tbf verify metamorphic <tb> --law LAW` compares a baseline universe to perturbed ones (dirty-reset, clock-skew, backpressure, generic-sweep, cross-sim, rtl-vs-synth) with no golden model. See [VERIFY.md](../guides/VERIFY.md#tbf-n1-oracle-free-metamorphic-testing).

`tbf verify signoff [tb] [--dut FILE] [--stages ...] [--discover] [--affected-since REF] [--tag TAG] [--include-skipped] --format human|llm|json` runs composite sequential verification (`run`+triage -> `xsim` -> `cdc` -> `chaos` -> `adequacy` -> `formal` -> `[fuzz]`). Inside a `.tbf.yaml` workspace (with optional top-level or per-bench `signoff:`, `dut:`, `dut_top:`), `<tb>` runs zero-flag using automatic VHDL DAG resolution and unique-DUT inference (CLI flags override `.tbf.yaml`). `--discover [PATTERN]` (or globs / `--affected-since` without `<tb>`) runs batch sign-off across discovered benches into `<workdir>/tbf_signoff_workspace.json`. All Forkline verification commands and `signoff` emit compact `<=15`-line `--format llm` digests with RTL `file:line` and `src:` source localization.

`tbf gen regs FILE.regs.yaml --out DIR` (alias: `tbf meta --outdir DIR`) writes `<name>_regs_pkg.vhd` and `<name>_regs.py` (addresses, field masks, and `LOCS` file:line attribution). See [docs/design/HAL.md](../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop).

`tbf gen psl rig.yaml` writes PSL comments for the rig monitors. `tbf gen rig --emit-psl` and `tbf riggen --emit-psl` write the same text. See [VERIFY.md](../guides/VERIFY.md#tbf-verify-formal).

`tbf flow <spec> --sim SIM [--tb TB] [--only NAME] [--format human|llm|json]` runs a YAML flow table or a Python flow module. `python -m tbf_flow` is the same command. `--board <ip>` drives a board peer instead of a simulator. `tbf cosim serve` wraps `python -m tbf_cosim serve`; `python -m tbf_cosim run` is unchanged and is what `Run-TbfQuesta.bat` uses.

`--timeout SECONDS` enforces a hard wall-clock cap on `tbf run` (exits 2 on timeout; also configurable via `timeout_s:` in `.tbf.yaml`). `--no-cache` analyses every source in the work directory, the same split `run.sh` uses (`src/` into library `tbf`, everything else into `work`). The last line is `tbf: PASS|FAIL <tb> sim=<sim> wall_ms=<ms> cache=hit|miss|off`.

`TBF_FORK_NVC` (fork NVC; there is no built-in default path and no fallback to stock `nvc`), `NVC` / `GHDL`, `TBF_OSVVM_DIR` (optional OSVVM VHDL source directory for automatic cached library `osvvm` compilation), and Questa (`QUESTA_DIR`, then legacy `QDIR`, then `vsim` on `PATH`) locate the simulator binaries and external libraries. `tbf env sims` shows `not configured` with the variable to set when one is missing. The vsim license banner is hidden on the console (it stays in the log); set `TBF_SHOW_BANNER=1` to show it. Output goes to `build/tbf-run/<sim>/<tb>/` (including
`tbf_summary.json`, and `fail.fst` on `fork`).

## Conformance pack

[CONFORMANCE.md](CONFORMANCE.md) describes the LRM conformance pack (`tb_tbf_lrm_*`, `python -m tbf.lrm_pack`): 148 language cases (138 table cases + 10 legal trap-bench operations) and 20 runtime traps with Python-computed expected values. It must pass on GHDL, stock NVC, fork NVC and Questa, and it qualifies the optional forkline candidate.

## Candidate simulator: forkline

`forkline` is optional. Set `FORKLINE` to the binary or put `forkline` on `PATH`. `TBF_FORKLINE_STOP` is the simulation stop time (default `3600sec`; a bench ends itself with `finish`, so this is only a ceiling, and a short value such as `1ms` stops long benches like `tb_tbf_time` before they print their summary). It is not one of GHDL, stock NVC, fork NVC, or Questa, and it is never part of the four-simulator identical-verdict invariant. `tbf env sims` lists it as `candidate`. When the binary is missing, `tbf run --sim forkline` exits 2 and prints `forkline not found: set FORKLINE=/path/to/forkline or put it on PATH (optional candidate simulator, skipped)`. A bench that says `library tbf;` is compiled with `--lib tbf=<workdir>/forkline-tbf` (the core sources copied there). The analysed library cache is not used. `--wave`/`--gui`, `--cover`/`--cobertura` (producing `<top>.fcov.json` and Cobertura XML), `--rewind` (single-pass `--wave-on-error` flight recorder + `forkline why`), `--triage` (CoW `forkline why` causal cone), `tbf verify cover --merge`, `tbf verify whatif --sim forkline` (`forkline why`), `tbf verify probe --sim forkline`, `tbf verify cdc`, `tbf verify chaos`, `tbf verify slice`, `tbf verify diff`, `tbf verify fix`, `tbf verify mine`, `tbf verify hw-replay`, `tbf verify formal --sim forkline`, `tbf verify eq`, `tbf verify close`, `tbf verify fault --sim forkline` (single or `--campaign [--elim-equiv]`), and `tbf verify fuzz --sim forkline` (with optional `--oracle nvc|ghdl`) are supported; `--cover-spec` and `--netlist` remain rejected on this candidate.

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

Constrained random (`tbf_rand_pkg`, full write-up in [RAND.md](../guides/RAND.md)). The suite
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
keeps GHDL, NVC and fork NVC on the same edge, are in [TASKS.md](../guides/TASKS.md).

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
[COSIM.md](../guides/COSIM.md#tbf-python-co-simulation-user-guide), protocol: [COSIM.md](../guides/COSIM.md).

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

A failing `tbf run --format llm` keeps a waveform and records `artifacts.wave_file` plus `artifacts.wave_window_ns` (20000). The window is the focus around `first_fail_ns` when that time is known. The simulator may write a full dump. A passing `--format llm` run deletes the wave it created and leaves `wave_file` unset. `--wave` still keeps a file after a pass. No viewer is opened unless `--gui` was passed.

### Rerun failed tests

`tbf run --failed` reads `<workdir>/isolated_tests.json` when that file is
present, otherwise `<workdir>/tbf_summary.json`, and runs only the test names
that failed. Omit `--sim` to reuse the recorded simulator; omit `-g` to reuse
the recorded generics. A seed recorded as `--seeds` on the stored `repro_cmd`
is reused the same way. `--workdir` selects the directory. After a passing run
in that directory, `tbf run --failed` prints `tbf: --failed: nothing to rerun`
and exits 0.

`tbf run --repro PATH` does the same from an explicit file. `PATH` may be
`isolated_tests.json`, `tbf_summary.json`, or JUnit XML. When the file names
the bench, `<tb>` may be omitted. If both flags are set, `PATH` wins.

Do not combine either flag with `-k` / `--filter` or `<tb>::<pattern>`. If
`--sim` names a different simulator from the one recorded in the file, the
command exits 2. `--list-tests --failed` prints the failed names and does not
simulate.

```bash
tbf run tb_tbf_axil -g g_FAIL=1 --sim nvc --isolate-tests
tbf run tb_tbf_axil --failed --sim nvc
tbf run --repro build/tbf-run/nvc/tb_tbf_axil/isolated_tests.json
```

## Files

| File | What |
|---|---|
| `src/tbf_ctrl_pkg.vhd` | protected `t_tbf_ctrl`: test log, failure log, JSON text, fork barrier |
| `src/tbf_pkg.vhd` | `tbf_init/test/finish/fail`, `check_*`, `await_*`, `wait_until_eq`, `tbf_fork/join`, `tbf_watchdog`; holds `shared variable tbf_ctrl` |
| `src/tbf_queue_pkg.vhd` | `t_tbf_queue` (variable-width slv queue), `t_tbf_sb` in-order scoreboard |
| `src/tbf_wb_pkg.vhd` | wishbone-like master BFM: `sel`, classic and pipelined bursts |
| `src/tbf_vecmath_pkg.vhd` | FIR, DFT, quantised sine, LFSR, q-format helpers |
| `src/tbf_hal_pkg.vhd` | Frozen HAL spec (caps, wall, bulk f64/i32/u8). See [HAL.md](../design/HAL.md) |
| `src/tbf_hal_portable_body.vhd`, `src/tbf_hal_nvc_body.vhd` | Swappable HAL bodies (portable vs VHPIDIRECT). The CLI compiles one |
| `src/tbf_hal_mem_pkg.vhd` | In-memory / `file of character` backend used by both bodies |
| `src/tbf_blob_pkg.vhd` | Byte-blob arena (`blob:<id>`) for large frames |
| `src/tbf_binio_pkg.vhd` | TBV1 int32 files and TBV2 i8/i16/i32/f64 |
| `src/tbf_rand_pkg.vhd` | `t_tbf_rand` / `t_tbf_randc` / `t_tbf_cov` and coverage v2. See [RAND.md](../guides/RAND.md) |
| `src/tbf_task_pkg.vhd` | Worker pool: `tbf_spawn` / `tbf_kill` / `tbf_join` / `tbf_tick`. See [TASKS.md](../guides/TASKS.md) |
| `src/tbf_wbq_pkg.vhd` | One Wishbone owner (`tbf_wb_serve`), `sel`, classic bursts |
| `src/tbf_axis_pkg.vhd` | AXI-Stream source, sink, frame scoreboard (`throttle_pct` 0..99) |
| `src/tbf_sb_pkg.vhd` | keyed out-of-order scoreboard `t_sb_ooo` |
| `src/tbf_uart_pkg.vhd` | UART wire BFM. `tb_tbf_uart` drives `uart_ctrl` and `byte_fifo` |
| `src/tbf_spi_pkg.vhd` | SPI pin BFM against `spi_master` / `spi_slave` |
| `src/tbf_i2c_pkg.vhd` | I2C target BFM against `i2c_master` |
| `src/tbf_evt_pkg.vhd` | Timestamped event ring (`tbf_evt_post`, `tbf_evt_expect_seq`, `tbf_evt_dump`) |
| `src/tbf_mon_pkg.vhd` | Observation monitors armed by name: forbid, window, cycle_time, stable, pulse_width ([SPEC.md](../design/SPEC.md)) |
| `src/tbf_ep_pkg.vhd` | Endpoint contract: command FIFO per endpoint, busy/idle, event posting ([SPEC.md](../design/SPEC.md)) |
| `src/tbf_ep_uart_pkg.vhd`, `src/tbf_ep_wb_pkg.vhd`, `src/tbf_ep_axis_pkg.vhd`, `src/tbf_ep_pin_pkg.vhd`, `src/tbf_ep_rmii_pkg.vhd` | Endpoints for UART, Wishbone, AXI-Stream, pins and PHY-side RMII ([FLOW.md](../guides/hardware/FLOW.md)) |
| `src/tbf_rig_pkg.vhd` | Warm-rig script runner with `RIG_RESET` ([FLOW.md](../guides/hardware/FLOW.md)) |
| `py/tbf/riggen.py` | `tbf gen rig rig.yaml` (alias `tbf riggen`): generate a rig testbench from a short YAML ([FLOW.md](../guides/hardware/FLOW.md)) |
| `py/tbf/meta.py` | `tbf gen regs *.regs.yaml` (alias `tbf meta`): VHDL package and Python registers, with `LOCS` file:line ([HAL.md](../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop)) |
| `py/tbf_flow/cli.py` | `tbf flow` / `python -m tbf_flow`: run a YAML or Python flow spec |
| `py/tbf_flow/` | Flow DSL, YAML tables, packet codecs, runner with isolate retry, LLM/Mermaid/HTML reports ([FLOW.md](../guides/hardware/FLOW.md)) |
| `adapters/` | optional `tbf_osvvm_pkg`, `tbf_vunit_pkg`, and the `vunit_lib` shim in `adapters/vunit_compat/`. See [FROM_VUNIT.md](../start/FROM_VUNIT.md) |
| `docs/guides/TASKS.md` | Task model, R1..R5 visibility, both APIs, attribution (`task=` / `"task"`) |
| `py/tbf_vec.py`, `py/gen_golden.py`, `data/*.bin` | Python side of the file contract and the committed golden vectors |
| `data/golden_randsig.txt` | bit-identical `RANDSIG` lines from `tb_tbf_rand` |
| `examples/tb_tbf_*.vhd` | self-tests (core, queue, wb, vec, rand) and DUT examples (timer, fifo, fifo_rand) |
| `docs/guides/RAND.md` | constrained-random API, seeds, and limits |
| `src/tbf_py_state_pkg.vhd`, `src/tbf_py_pkg.vhd` | Python co-sim channel: `py_init`, `pa_*` builders, typed `py_*` calls |
| `py/tbf_cosim/` | Python server, simulator adapters (GHDL, NVC, fork, Questa), `Session` watchdog, pytest plugin, CLI |
| `pytests/` | pytest suite for the co-sim stack (pure Python plus every simulator) |
| `questa/Run-TbfQuesta.bat` | Windows Questa runner: all testbenches (pass, deliberate fail, golden signatures) plus the Python co-sim part; verdict from `tbf_summary.json` |

## Output formats

`tbf run`, `tbf flow`, `tbf daemon`, `tbf verify {fuzz,shrink,fault,metamorphic,bisect}`, and `tbf env {sims,cache,sources,doctor}` take `--format human|llm|json|card` (default `human`; `tbf flow` also accepts `--html PATH` for timing & signal-check HTML reports). `llm` is at most 15 lines; `json` is a machine-readable object.

- `human` streams the simulator log, then one verdict line: `tbf: PASS|FAIL <tb> sim=<sim> wall_ms=<ms> cache=hit|miss|off`.
- `llm` does not stream the simulator. A pass is one line, `PASS <tb> sim=<sim> tests=<n> checks=<n> wall_ms=<n>`. A fail is a block of 8–15 lines: a `FAIL` header, up to three failures, `recent:` (up to five events), `repro:`, `wave:` when a wave was kept, up to five `evt:` lines (`t_ns`, `src`, `kind` from `tbf_events.jsonl` near `first_fail_ns`), and `summary:`. Optional `causal_cone` adds a `cone:` section (up to three `basename:line` events) and a tripped `x_guard` adds one `x_guard:` line. Those lines replace the padding. With either field present the block may use 18 lines so repro and summary stay. A pass with neither stays one line. On failure the run keeps a waveform (window 20000 ns, centred on `first_fail_ns` when known) without opening a viewer. A passing run deletes that wave. `--no-wave-on-fail` turns the default off; `--wave` still keeps a file after a pass.
- `json` prints only the merged summary object.

Before each run the CLI moves aside any existing `tbf_summary.json`, `tbf_cone.json`, and `tbf_xguard.json` in the work directory (never deletes them), so a simulator that exits 0 without writing a new summary — typical of Questa after a VHDL abort — cannot report a stale PASS. After every run the CLI rewrites `tbf_summary.json` in the work directory (atomically). VHDL keys stay as the simulator wrote them. The runner adds `sim`, `sim_version` (first line of `vsim -version` on Questa, `<sim> --version` on GHDL and NVC), `wall_ms`, `repro_cmd`, `artifacts` (`workdir`, `wave_file`, `wave_window_ns`), and `runner` (`tbf-cli`). `repro_cmd` is a shell command from the repo root with the same `--sim`, `-g`, and `--src` values. Fork runs that leave `fail.fst` set `wave_file` to that path and `wave_window_ns` to 20000. A failing `--format llm` run does the same for NVC (`fail.fst`), GHDL (`fail.ghw`), and Questa (`fail.vcd`), and stores a short `evt` list clipped from `tbf_events.jsonl`. A passing `--format llm` run removes the wave it created. Optional `causal_cone` and `x_guard` are kept when the summary already has them. Otherwise the merge reads `tbf_cone.json` / `tbf_xguard.json` (or `TBF_CONE_JSON_PATH` / `TBF_XGUARD_JSON_PATH`) and, for a trip, the first `TBF_XGUARD_TRIP` line in the run log. Invalid sidecar JSON is skipped. If the simulator never wrote a summary, the file is a short document with those runner keys, `"totals": null`, and `"error"`. Exit codes stay 0 (pass), 1 (fail), and 2 (tool error).

## Seeds and fault-check

`--seeds SPEC` runs the same testbench once per seed. `SPEC` is an inclusive range (`1..8`), a comma list (`1,2,7`), or a mix (`1..10,42`). `-j N` is the worker count (default `min(8, os.cpu_count())`). `--seed-generic NAME` (default `g_SEED`) is passed as `-g NAME=<seed>`. The cached `tbf` library is built once before the workers start. Each seed has its own directory `<workdir>/seed_<n>/` and its own simulator process.

A passing seed prints `seed=<n> PASS wall_ms=<n>`. `--format llm` prints only the failing seeds, then one total line: `tbf: seeds <passed>/<total> PASS|FAIL <tb> sim=<sim>`. Any failure also prints `repro:` for the first failing seed and exits 1. `<workdir>/seeds.json` lists `verdict`, `wall_ms`, `workdir`, and `repro_cmd` for every seed.

`--fault-check GEN=VAL` (repeatable) runs after the normal run or seed sweep passes. That variant must fail with a TBF failure. Success prints `tbf: fault-check ok GEN=VAL`. A variant that passes prints `tbf: FAULT-CHECK FAILED <tb> GEN=VAL passed but must fail` and exits 1.

```bash
tbf run tb_tbf_fifo_rand --sim nvc --seeds 1..8 -j 4
tbf run tb_tbf_fifo_rand --sim nvc --fault-check g_FAULT=1
```

## Generic profiles and sweeps

`tbf configs` resolves YAML profiles, checks generic names against a VHDL entity, and runs one elaboration per distinct `(sim, generics)` set.

```yaml
profiles:
  fast_sim: { g_CLK_HZ: 1000000, g_TIMEOUT_US: 10 }
  hw_exact: { extends: fast_sim, g_CLK_HZ: 50000000 }
sweep:
  g_A: [1, 2, 3]
  g_B: [false, true]
constraints:
  - "not (g_A == 3 and g_B == true)"
```

`extends` is a profile name or a list. Later profiles overwrite earlier keys. A cycle is an error. `expect_fail: true` on a profile marks a run that must fail (a deliberate `g_FAULT` check).

Constraints are boolean expressions over the generic names: comparisons, `and` / `or` / `not`, `in`, numbers, strings, and booleans. Calls and other syntax are rejected.

YAML is read with PyYAML when it imports. Otherwise a built-in subset handles nested maps, lists, scalars, `#` comments, and inline `[a, b]` / `{k: v}` values.

```bash
tbf configs show profiles.yaml hw_exact
tbf configs sweep profiles.yaml --entity dut.vhd --pairwise --format table
tbf configs run tb_tbf_fifo profiles.yaml --sim nvc --pairwise -j 4
```

`--full` expands the cartesian product. The default sweep is pairwise: a deterministic greedy all-pairs array (`--seed`, default 0). Pairs that no legal assignment can realize are dropped and reported by `pairwise_report`. Each run's key is `sha256(sim + sorted generics)[:12]`. Identical elaborations share one simulator invocation. The command exits 0 only when every row passes, or fails when `expect_fail` said it must.

## tbf-mcp

`tbf-mcp` is a separate console script installed by `pip install -e .`, not a `tbf` sub-command.

```bash
python -m tbf.mcp_server --root /path/to/project
tbf-mcp --root . --list-tools
tbf-mcp --root . --print-config cursor
tbf-mcp --root . --print-config grok
```

The server speaks newline-delimited JSON-RPC 2.0 on stdio (`initialize`, `tools/list`, `tools/call`, `ping`). Notifications are ignored. Each tool runs `[python, -m, tbf, ...]` as an argument list. The child working directory is `--root`. The server process does not change directory.

### Tools

| Tool | CLI |
| --- | --- |
| `tbf_run` | `tbf run <tb> --sim <sim> --format llm` (supports `filter`, `isolate_tests`, `timeout`, `cover`, `cobertura`, `triage`, and `forkline`) |
| `tbf_whatif` | `tbf verify whatif ...` |
| `tbf_shrink` | `tbf verify shrink ... --script` |
| `tbf_metamorphic` | `tbf verify metamorphic --law ...` |
| `tbf_fault` | `tbf verify fault ...` |
| `tbf_adequacy` | `tbf verify fault <tb> --campaign --dut ... --format llm` (see [VERIFY.md](../guides/VERIFY.md#tbf-verify-fault---campaign)) |
| `tbf_discover` | `tbf run [pattern] --discover --list --format json` |
| `tbf_doctor` | `tbf env doctor --format json` |
| `tbf_cover` | `tbf verify cover --merge ... [--cobertura PATH] --format json` |
| `tbf_probe` | `tbf verify probe <tb> --action ... --format json` |
| `tbf_cdc` | `tbf verify cdc <top> --sim forkline [--sdc PATH] --format json` |
| `tbf_chaos` | `tbf verify chaos <tb> --sim forkline [--xprop|--no-xprop] [--rdw] --format json` |
| `tbf_fuzz` | `tbf verify fuzz <top> --sim forkline [--budget 5s] [--oracle nvc|ghdl] --format json` |
| `tbf_rewind` | `tbf verify rewind <tb> --sim <sim> --format json` |
| `tbf_slice` | `tbf verify slice <tb> --sig PATH --format json` |
| `tbf_fix` | `tbf verify fix <top> [--psl] [--prove] --format json` (proposal-only) |
| `tbf_formal` | `tbf verify formal --sim forkline --top ENT [--psl] [--prove] --format json` |
| `tbf_eq` | `tbf verify eq --ref A --impl B [--prove] --format json` |
| `tbf_signoff` | `tbf verify signoff [tb] [--dut PATH] [--stages ...] [--discover] [--affected-since REF] [--tag TAG] --format llm\|json` |

`tbf_run` always passes `--format llm`. `tbf_metamorphic` may omit `tb` and `sim` when the law does not need them. All tools accept `forkline` where supported (`tbf_cover` supports `nvc`, `fork`, `forkline`; `tbf_cdc`, `tbf_chaos`, `tbf_slice`, `tbf_fix`, `tbf_formal`, `tbf_eq` target `forkline`; `tbf_signoff` orchestrates all installed simulators sequentially).

### Path confinement

`--root` is resolved with `realpath` and must be a directory. Every path argument (`workdir`, `src` entries, `summary`, `script`, `dut`, `cobertura`, `merge` entries, `out`, `sdc`, `emit_tb`) is resolved the same way and must stay inside that root. A path that starts with `-` is rejected. When `workdir` is omitted, stateful tools use `<root>/build/mcp/<tool>/<tb>`.
