# Task guides

Purpose: short recipes for one job (a legacy bench, a VUnit bench, a failure, a time sequence). The worker-pool API is [TASKS.md](TASKS.md).

Read [QUICKSTART.md](../start/QUICKSTART.md) first for install and a first run; the full command reference is [CLI.md](../reference/CLI.md).

## 1. Zero-Touch Legacy VHDL in 30 Seconds

Drop into any directory with existing VHDL-93/2008 sources (`rtl/` and `tb/`) — even plain testbenches using `assert ... severity error` with zero `tbf` imports:

```bash
tbf gen init          # scans *.vhd, picks your installed sim, writes .tbf.yaml
tbf run               # auto-resolves dependency DAG, compiles, runs, shows failing card
tbf run --watch       # re-runs only DAG-affected testbenches as you edit VHDL
```

- **Human vs. tool output**: Terminal (`isatty`) runs default to `--format card` (source snippet + aligned bit-diff carets + protocol/timeout badges). Scripts and CI pipes default to one-line verdicts, or pass `--format json` / `--format junit` / `--format llm`.
- **No `.tbf.yaml` needed for single benches**: `tbf run path/to/tb_foo.vhd` discovers dependencies recursively or accepts explicit `--src` files.
- **Environment check**: Run `tbf env doctor` if a simulator, library path, `probe`, or wave viewer (`surfer` / `gtkwave`) is missing.

---

## 2. Switching from VUnit in 60 Seconds

Existing VUnit testbenches using `library vunit_lib; context vunit_lib.vunit_context;` compile and run **without rewriting your VHDL** (`adapters/vunit_compat/` is auto-injected into `vunit_lib` whenever a bench imports `vunit_lib`):

```bash
tbf run tb_my_unit --sim nvc          # zero VUnit Python runner needed; runner_cfg="" auto-injected
tbf run tb_my_unit --list-tests       # lists all `if run("...")` sub-tests
tbf run tb_my_unit::my_subtest        # re-runs one sub-test from cached elaboration
tbf run tb_my_unit --isolate-tests -j 8
```

- **What works out of the box**:
  - `run_pkg` (`runner`, `runner_cfg_default`, `test_runner_setup`, `test_runner_cleanup`, `while test_suite` / `run("...")`, `test_runner_watchdog`), `check_pkg` (`check`, `check_true`, `check_false`, `check_equal`, `check_relation`, `check_match`), and `logging_pkg`.
  - `data_types_context` (`queue_pkg`, `integer_array_pkg`) and `memory_pkg` (`new_memory`, `allocate`, `write_byte`/`word`, `read_byte`/`word`, permissions, expected-write checks).
  - `vunit_vc_context` (`com_pkg`, `axi_stream_pkg`, `bus_master_pkg`, and drop-in entity VCs `axi_stream_master`, `axi_stream_slave`, `axi_lite_master`, `wishbone_master`).
- **Measured conformance**: See [CONFORMANCE.md](../reference/CONFORMANCE.md#fpga-library-vunit-conformance-report) (77 / 82 pure-VUnit benches in `fpga-library` pass unchanged on NVC; 82 / 82 with `.tbf.yaml`).

---

## 3. AI-Assisted & Automated RTL Debugging

Use `tbf`'s token-bounded output, wave triage, and MCP server when pairing with LLMs or debugging intermittent RTL failures:

```bash
# Compact <=15-line LLM failure digest + structured tbf_summary.json (incl. compile_diagnostics on build errors)
tbf run tb_tbf_axil_slave -g g_FAIL=1 --sim nvc --format llm

# Stream full raw simulator/compiler output even in card mode (full build output is also saved to <workdir>/compile.log)
tbf run tb_my_dut --sim nvc -v


# Capture waveform + run root-cause triage (an optional probe tool when available, else a portable summary)
tbf run tb_tbf_timer -g g_FAULT=1 --sim nvc --triage --format card

# Targeted backward slice on a specific signal@time
tbf verify probe tb_tbf_timer --action why --sig w_irq --time 150ns --src examples/tb_tbf_timer.vhd --src lib/timer/rtl/timer_ctrl.vhd --workdir build/tbf-run/nvc/tb_tbf_timer

# Default pass/fail release gate (flake check + cross-sim verdict agreement)
tbf verify gate tb_tbf_core --repeat 2

# Counterfactual single-signal fault localization and script delta-debugging
tbf verify whatif tb_tbf_rig --sim nvc
tbf verify shrink tb_tbf_rig --sim nvc --script failing.script

# Expose tbf tools over stdio JSON-RPC (MCP) inside your project root
tbf-mcp --root .
```

---

## 4. Readable Time Sequences, Glitch Checks & Named Signal Catalogs

Verify state machines, hold times (`100ms`), and delta-cycle glitches across pins, Wishbone/AXI4-Lite/APB registers, or custom legacy BFMs (see [SEQUENCES.md](SEQUENCES.md)):

```bash
# Import constants/enums/registers from VHDL packages + CSV/YAML lists into stubs
tbf gen signals --rig rig.yaml --pkg rtl/fsm_ctrl_pkg.vhd --signals pins.csv --python build/my_signals.py --vhdl build/my_signals_pkg.vhd --list

# Wrap an untouched legacy testbench with delta-cycle + min-width glitch checks
tbf gen shadow tb_legacy.vhd -o tb_shadow.vhd --mon glitch:en_ok:u_dut.o_en:20ns:true

# Run flows with timing-aware failure cards and HTML signal-check reports
tbf flow flows.py --sim nvc --format card --html report.html
```

- **Strict glitch semantics by default**: 0 ns delta-cycle glitches fail with `[GLITCH]` unless explicitly relaxed via `mode="ignore_delta"`, `mode="warn_delta"`, or `mode="clocked"`.
- **Both authoring styles share one engine**: Handwritten VHDL (`tbf.tbf_seq_pkg` / `tbf.tbf_seq_enum_pkg`) runs on both NVC and GHDL, while Python `@flow` (`rig.signals(cat)`, `rig.watch(...)`, `sig.hold_then(...)`, `sig.expect_path(...)`) compiles natively with 64-bit time support.

