# `tbf` Framework Analysis & Next-Gen Roadmap

## 1. Executive Architecture Analysis

`tbf` combines a **zero-bridge, dependency-free VHDL-2008 core** ([src/manifest.txt](../../src/manifest.txt)) with an **8-verb Python verification toolchain** ([py/tbf/cli.py](../../py/tbf/cli.py)).

### Where `tbf` Beats VUnit, OSVVM, UVVM, and cocotb

| Capability | VUnit | `tbf` |
|---|---|---|
| **Simulator Bridge Risk** | Pure VHDL + Python `runner_cfg` | Pure VHDL-2008 (`ieee` + `std` only); identical-verdict release gate across GHDL, stock NVC, fork NVC, and Questa ([py/tbf_cosim/sims.py](../../py/tbf_cosim/sims.py)) |
| **Diagnostics & AI Readiness** | Plain text logs + optional xUnit XML | Structured `tbf_summary.json` v2 with flight-recorder `recent_events`, bit-diff vector formatting (`f_bit_diff` in [src/tbf_pkg.vhd](../../src/tbf_pkg.vhd)), `<= 15`-line `--format llm`, causal cones, and `x_guard` ([py/tbf/cone.py](../../py/tbf/cone.py)) |
| **Incremental Re-Run Speed** | File-timestamp incremental compile | Elaboration caching (<50 ms NVC reruns in [py/tbf/cache.py](../../py/tbf/cache.py)), conservative AST + VHDL-closure verdict memoization ([py/tbf/memo.py](../../py/tbf/memo.py)), and Linux forkserver checkpoints ([py/tbf/ckpt.py](../../py/tbf/ckpt.py)) |
| **Advanced Verification** | None built-in | Mutation adequacy campaigns (`unchecked` / `unexercised` / `unobserved`), delta-debug `shrink`, coverage-guided `fuzz`, oracle-free `metamorphic` laws, `whatif` counterfactual fault search, `bisect` + hunk `ddmin`, `sby` formal CEX replay, and `--netlist` post-synth swap |
| **Python Co-Sim & HIL** | External / DIY | Lock-step `tbf_cosim` over FIFO/named-pipe/file/SHM + `tbf_flow` running identical flows in sim and over UDP HIL (`--board`, `--lockstep` MISR signatures, PCAPng) |
| **Cross-Sim Determinism** | Dependent on user code / OSVVM | Integer-only combined Lehmer PRNG ([src/tbf_rand_pkg.vhd](../../src/tbf_rand_pkg.vhd)) + strictly-later R1–R5 cross-process visibility rules ([src/tbf_task_pkg.vhd](../../src/tbf_task_pkg.vhd)) |

---

### Historical Friction Points vs. VUnit (Addressed in Phases 1–2)

1. **Manual Source Lists**:
   - Outside `examples/` and `run.sh`, users previously had to pass every RTL file in topological compile order (`--src pkg.vhd --src sub.vhd --src dut.vhd --src tb.vhd`).
   - *Addressed*: [py/tbf/workspace.py](../../py/tbf/workspace.py) adds declarative `.tbf.yaml` (`sources`, `libraries`, `sim`, `stop_time`) and an automatic VHDL unit/component/package DAG resolver.
2. **Legacy Testbenches**:
   - Plain VHDL `assert ... severity error` testbenches previously failed due to missing `tbf_summary.json`, and adding `tbf_init`/`tbf_finish` without `tbf` checks failed `no_checks`.
   - *Addressed*: [py/tbf/legacy.py](../../py/tbf/legacy.py) auto-detects plain VHDL-93/2008 testbenches (Tier-0 `--legacy`) and synthesizes schema-v2 `tbf_summary.json` from simulator transcripts; [src/tbf_pkg.vhd](../../src/tbf_pkg.vhd) adds lazy auto-initialization.
3. **Per-Test Filtering, Isolation & Sub-Test Parallelism**:
   - `tbf_test` was previously a sequential log marker only.
   - *Addressed*: `tbf_run("name")` in [src/tbf_pkg.vhd](../../src/tbf_pkg.vhd) paired with `tbf_run.cfg` supports `-k` / `<tb>::<pattern>`, `--list-tests`, `--isolate-tests`, and `--keep-going`.
4. **Generic-Driven Seeds Busting Elaboration Cache**:
   - Passing `-g g_SEED=<n>` forced a separate elaboration per seed when generics changed.
   - *Addressed*: `tbf_run.cfg` (`force_seed=1`) feeds seeds at runtime from a single cached elaboration when `g_SEED` is omitted.
5. **Bus BFM Coverage & Legacy Pin Ergonomics**:
   - *Addressed (AXI4-Lite + Wishbone + APB + Avalon-MM)*: Added flat-pin Wishbone overloads in [src/tbf_wb_pkg.vhd](../../src/tbf_wb_pkg.vhd), shipped 32-bit AXI4-Lite master BFM + multi-task queue owner ([src/tbf_axil_pkg.vhd](../../src/tbf_axil_pkg.vhd), [src/tbf_axilq_pkg.vhd](../../src/tbf_axilq_pkg.vhd), [examples/tb_tbf_axil.vhd](../../examples/tb_tbf_axil.vhd)), shipped the 32-bit APB master ([src/tbf_apb_pkg.vhd](../../src/tbf_apb_pkg.vhd), [examples/tb_tbf_apb.vhd](../../examples/tb_tbf_apb.vhd)), and shipped the 32-bit Avalon-MM master ([src/tbf_avmm_pkg.vhd](../../src/tbf_avmm_pkg.vhd), [examples/tb_tbf_avmm.vhd](../../examples/tb_tbf_avmm.vhd)).
6. **VUnit Adapter Summary & Reverse Shim**:
   - *Addressed (forward adapter)*: Split `tbf_write_summary` out of `tbf_finish` and wired [adapters/tbf_vunit_pkg.vhd](../../adapters/tbf_vunit_pkg.vhd) to write `tbf_summary.json`. The reverse `vunit_lib` shim in [adapters/vunit_compat/](../../adapters/vunit_compat/) provides `vunit_context`, `test_runner_setup`, `test_runner_cleanup`, `while test_suite` / `run("name")` forwarding to `tbf_run`, and `check` / `check_equal` forwarding to `check_true` / `check_eq`.

---

## 2. Non-Intrusive Legacy Testbench Adoption (4-Tier Ladder)

```mermaid
flowchart LR
    T0["Tier 0: Zero-Touch Runner (Shipped)<br/>Plain VHDL-93/2008 TB<br/>0 lines changed in TB"] --> T1["Tier 1: Sidecar Shadow TB (Shipped)<br/>Attach tbf_mon & scoreboards<br/>0 lines changed in TB"]
    T1 --> T2["Tier 2: Lazy Checks & Compat<br/>1-line check_eq (Shipped)<br/>vunit_lib shim (Shipped)"]
    T2 --> T3["Tier 3: Native tbf Bench (Shipped)<br/>tbf_run() + flat/record BFMs<br/>Full sub-test isolation"]
```

### Tier 0: Zero-Line-Change "Raw / Legacy" Runner Mode *(Shipped)*
`tbf run <tb>` runs unmodified legacy VHDL testbenches (`assert ... severity error|failure`, `std.env.finish`, `std.env.stop`, clock-quiescent `wait;`, `--stop-time`, or classic VHDL-93 `assert false report "End of simulation" severity failure;`):
- **Auto-detection in Python** ([py/tbf/legacy.py](../../py/tbf/legacy.py)): Inspects resolved VHDL files; when no `tbf` lifecycle package is referenced (or `--legacy` is passed), parses GHDL, NVC, and Questa diagnostics (`file:line`, `t_ns`, message) into a compliant schema-v2 `tbf_summary.json` (`"legacy": true`).
- **Immediate payoff**: Legacy testbenches gain `tbf` library/elab caching, `--memo`, `--affected-since`, `--format llm`, `tbf verify bisect`, `tbf verify fault --campaign`, `tbf verify metamorphic`, and `--netlist` **with zero VHDL edits**.

### Tier 1: Zero-Touch Sidecar "Shadow Harness" (`tbf gen shadow`) *(Shipped)*
For legacy testbenches that cannot be edited, `tbf gen shadow <legacy_tb.vhd> -o tb_shadow.vhd` generates a thin wrapper entity instantiating `u_legacy : entity work.tb_legacy` alongside concurrent `tbf_mon_*` observers attached via VHDL-2008 external names (`<< signal .tb_shadow.u_legacy.u_dut.o_irq : std_logic >>`), keeping external names out of `src/`. The generator is [py/tbf/scaffold.py](../../py/tbf/scaffold.py); [pytests/test_shadow.py](../../pytests/test_shadow.py) covers it (tbf-c8).

### Tier 2: Lazy Auto-Init *(Shipped)* & Drop-In `vunit_lib` Compatibility Shim *(Shipped)*
1. **Lazy Initialization in `tbf_pkg` *(Shipped)***: Dropping `use tbf.tbf_pkg.all;` and `check_eq(...)` + `tbf_finish;` into an existing bench auto-initializes `tbf_ctrl` and reads `tbf_run.cfg` without requiring `tbf_init`.
2. **Forward VUnit Adapter Summary *(Shipped)***: `tbf_vunit_finish` in [adapters/tbf_vunit_pkg.vhd](../../adapters/tbf_vunit_pkg.vhd) calls `tbf_write_summary` before checking `tbf_failures = 0`.
3. **Reverse VUnit Shim (`adapters/vunit_compat/`) *(Shipped)***: Pure VHDL-2008 library `vunit_lib` provides `vunit_context`, `test_runner_setup`, `test_runner_cleanup`, `while test_suite` / `run("name")`, and `check` / `check_equal`. `run` calls `tbf_run` (and thus `tbf_test` when the filter matches), so `<tb>::<name>` and `--list-tests` see the same names. `check` calls `check_true`. `check_equal` calls `check_eq` (integer and `std_logic_vector`, plus the other `check_eq` shapes). A mismatch is a `TBF FAIL` line; `tbf_finish` writes `tbf_summary.json` and exits non-zero when `failures >= 1`. No Python `vunit`.

### Tier 3: Flat-Pin BFM Overloads for Legacy Wiring *(Shipped for Wishbone & AXI4-Lite)*
Flat-signal procedure overloads in [src/tbf_wb_pkg.vhd](../../src/tbf_wb_pkg.vhd) and [src/tbf_axil_pkg.vhd](../../src/tbf_axil_pkg.vhd) drive discrete DUT wires (with unconstrained address widths) directly without bundling signals into `m2s`/`s2m` records.

---

## 3. Runner, Cache & New-Test Ergonomics

### A. Declarative Workspace Discovery & Auto-DAG (`.tbf.yaml`) *(Shipped)*
Instead of maintaining an imperative `run.py` per repository, `.tbf.yaml` configures workspace globs and custom libraries declaratively ([py/tbf/workspace.py](../../py/tbf/workspace.py)):

```yaml
sim: ghdl
stop_time: 1ms
sources:
  - "rtl/**/*.vhd"
  - "tb/**/tb_*.vhd"
libraries:
  dsp_lib:
    - "ip/dsp/*.vhd"
```

- Resolves `entity`, `package`, `package body`, `use <lib>.<pkg>`, `entity <lib>.<ent>`, and VHDL-93 `component` instantiations in topological order.
- Supports `tbf run <tb>`, `tbf run path/to/tb.vhd`, `tbf run "tb_*"`, and `tbf run --list` / `--discover`.

### B. Zero-Generic Runtime Control (`tbf_run.cfg`) + `tbf_run("name")` *(Shipped)*
`tbf run` writes `tbf_run.cfg` into `workdir` before simulation, read once by `tbf_pkg`:

```text
suite=tb_timer
seed=42
force_seed=1
filter=overflow_*
stop_on_fail=0
```

> [!IMPORTANT]
> **Why `tbf_run.cfg` beats `runner_cfg` generics:**
> 1. **Zero entity generics**: New testbenches stay `entity tb_timer is end entity;`.
> 2. **100% Elaboration Cache Reuse**: `--seeds 1..100`, `-k "overflow_*"`, `--isolate-tests`, and `--keep-going` reuse the exact same cached elaboration.

```vhdl
p_Main : process
begin
  tbf_init("tb_timer");
  if tbf_run("reset_defaults") then
    tbf_reset_flow(w_Rst, w_Clk);
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#08#, 100, what => "PERIOD");
  end if;

  if tbf_run("overflow_irq") then
    tbf_reset_flow(w_Rst, w_Clk);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#08#, 8);
    wait_until_eq(w_Clk, w_IRQ, '1', 2 us, "o_IRQ");
  end if;
  tbf_finish;
end process;
```

```bash
tbf run tb_timer::overflow_irq            # Run one sub-test from cached elab
tbf run tb_timer --list-tests             # List tbf_run() sub-tests
tbf run tb_timer --isolate-tests -j 8     # Run every tbf_run() in parallel
tbf run tb_timer --keep-going             # Collect all failures past first mismatch
tbf run "tb_*" --affected-since main -j 8 # Workspace-wide parallel regression
```

### C. Next-Step Enhancements *(Phases 3–4)*
1. **Protocol Auto-Wiring & Register Reset Checks (`tbf gen tb`)**:
   - AXI4-Lite slave scaffolding is shipped in [py/tbf/scaffold.py](../../py/tbf/scaffold.py). `--regs <dut.regs.yaml>` writes a `reset_defaults` block from the regs map (shipped). APB, SPI, UART, I2C, and dual-clock FIFO sample transactions are shipped (tbf-c22). A protocol whose `tbf_*_pkg` is not in the tree is skipped.
2. **One-Line Bus Protocol Monitors (`tbf_mon_wb`, `tbf_mon_axil`, `tbf_mon_axis`)**:
   - `tbf_mon_wb`, `tbf_mon_axil` and `tbf_mon_axis` are in [src/tbf_mon_pkg.vhd](../../src/tbf_mon_pkg.vhd): X/U on control lines, handshake stability while a request or valid is held (`tdata`/`tlast` stable while `tvalid='1' and tready='0'`), and a stall timeout.
3. **Additional Bus BFMs**:
   - [src/tbf_apb_pkg.vhd](../../src/tbf_apb_pkg.vhd) shipped in tbf-c14 (32-bit APB master, record and flat pins, [examples/tb_tbf_apb.vhd](../../examples/tb_tbf_apb.vhd)). [src/tbf_avmm_pkg.vhd](../../src/tbf_avmm_pkg.vhd) shipped in tbf-c16 (32-bit Avalon-MM master, record and flat pins, [examples/tb_tbf_avmm.vhd](../../examples/tb_tbf_avmm.vhd)).
4. **Waveform Triage (`--wave` / `--gui`)**:
   - `--wave [PATH]` and `--gui` shipped in tbf-c23: a waveform artifact, plus Surfer/GTKWave auto-focus on `causal_cone` nets around `first_fail_ns`. `--junit-xml` / `--format junit` shipped in tbf-c9.

---

## 4. Implementation Status & Roadmap

| Phase | Deliverable | Status |
|---|---|---|
| **Phase 1: Non-Intrusive Foundation** | Tier-0 `--legacy` plain VHDL runner ([py/tbf/legacy.py](../../py/tbf/legacy.py)), `--stop-time`, lazy `tbf_ctrl` auto-init, `tbf_write_summary` split for [adapters/tbf_vunit_pkg.vhd](../../adapters/tbf_vunit_pkg.vhd) | **Shipped** |
| **Phase 2: Workspace DAG & Sub-Test Runner** | `.tbf.yaml` + multi-library VHDL auto-DAG ([py/tbf/workspace.py](../../py/tbf/workspace.py)), `tbf_run.cfg` runtime channel, `tbf_run("name")`, `-k` / `<tb>::<pat>`, `--list-tests`, `--isolate-tests`, `--keep-going`, zero-re-elab `--seeds` | **Shipped** |
| **Phase 2b: Bus Ergonomics & AXI4-Lite** | Flat-pin Wishbone overloads ([src/tbf_wb_pkg.vhd](../../src/tbf_wb_pkg.vhd)), 32-bit AXI4-Lite BFM + R4/R5 multi-task queue ([src/tbf_axil_pkg.vhd](../../src/tbf_axil_pkg.vhd), [src/tbf_axilq_pkg.vhd](../../src/tbf_axilq_pkg.vhd)), `tbf gen tb` AXI4-Lite scaffolding | **Shipped** |
| **Phase 3: VUnit Compat & Shadow Harness** | Reverse `vunit_lib` shim (`adapters/vunit_compat/`: context, setup, cleanup, `while test_suite` / `run` → `tbf_run`, `check` / `check_equal` → tbf checks). `tbf gen shadow` shipped (tbf-c8, [py/tbf/scaffold.py](../../py/tbf/scaffold.py)). `--junit-xml` shipped (tbf-c9). | **Shipped** |
| **Phase 4: Protocol Monitors & Wave Triage** | `tbf_mon_wb`, `tbf_mon_axil` and `tbf_mon_axis` shipped in `tbf_mon_pkg`. `--regs`-aware `tbf gen tb` shipped. `tbf gen tb` APB / SPI / UART / I2C / dual-clock FIFO samples shipped (tbf-c22). `tbf_apb_pkg` shipped (tbf-c14). `tbf_avmm_pkg` shipped (tbf-c16). `--wave` / `--gui` shipped (tbf-c23). | **Shipped** |
| **Phase 5: Wave 3 (Standalone / Compete)** | 65-test rerun benchmark vs. VUnit ([BENCHMARK.md](../BENCHMARK.md): **4.3x** cold, **38.7x** warm `--memo` on GHDL); `vunit_compat` expanded (`runner_cfg_default`, `test_runner_watchdog`, `logging_pkg`, `check_relation`, `check_match`, `queue_pkg`, `integer_array_pkg`, real `byte_fifo` bench); `tbf run --repeat` + JUnit flake properties + `tbf verify gate`; `tbf_mem_pkg` + `tbf_axil_slave_pkg` + `tbf_axi4_slave_pkg`; `tbf_csv_pkg`, `tbf_json_pkg`, `tbf_gen_queue_pkg`, `tbf_dsp_pkg`. | **Shipped** |
| **v1.0 Release (Pillars 1–5)** | **P1:** Zero-arg `tbf run`, zero-flag VUnit auto-shim on DAG runs, TTY `--format card`, DAG-filtered `--watch`, actionable `tbf env doctor`, `ForklineSim`. **P2:** `data_types_context`, `memory_pkg`, VUnit entity VCs (`axi_stream_master`/`slave`, `axi_lite_master`, `wishbone_master`), **65/80** `fpga-library` VUnit conformance ([VUNIT_CONFORMANCE.md](../VUNIT_CONFORMANCE.md)). **P3:** `tbf run --triage` native `probe` bridge + `forkline` benchmarks ([BENCHMARK.md](../BENCHMARK.md)). **P4:** Modularized `py/tbf/commands/`, root `pyproject.toml`, AXI4 WRAP / narrow-unaligned / `ooo_mode` ([src/tbf_axi4_slave_pkg.vhd](../../src/tbf_axi4_slave_pkg.vhd)). **P5:** 3-minute [GUIDES.md](../GUIDES.md) & v1.0.0 release gate. | **Shipped** |
| **Sequence, Glitch & Signal Catalog** | Handwritten VHDL temporal & enum sequences ([tbf_seq_pkg.vhd](../../src/tbf_seq_pkg.vhd), [tbf_seq_enum_pkg.vhd](../../src/tbf_seq_enum_pkg.vhd)), delta-cycle glitch detection (`tbf_mon_glitch`, `pin_mon` async holds/pulses, `tbf gen shadow` glitch/pulse/stable monitors), 64-bit time parsing, `tbf_ep_axil`/`tbf_ep_apb` + `rmw`/`poll`/`hold_reg`, custom legacy BFM reuse (`type: custom` + preserved user blocks), pluggable `Transport` registry (`PinTransport`, `RegBusTransport`, `PacketTransport`, `CustomTransport`), unified `SignalCatalog` (`tbf gen signals`), YAML `params:`/`watch:` tables, and timing-aware `--format card` / `--html` reports ([SEQUENCES.md](../SEQUENCES.md)). | **Shipped** |
