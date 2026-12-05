# LRM conformance pack

The [VUnit conformance report](#fpga-library-vunit-conformance-report) is a later section of this document.

The tbf invariant says GHDL, stock NVC, fork NVC and Questa give identical
verdicts. The conformance pack checks the VHDL-2008 language features tbf
benches lean on, against expected values computed in pure Python (never
taken from a simulator). It is also the qualification bench for a new or
upgraded simulator, such as the optional `forkline` candidate.

## What is in it

Four generated, self-checking benches in `examples/` (plain
VHDL-2008, `std` and `ieee` only, no `library tbf`):

| Bench | Cases | Covers |
|---|---|---|
| `tb_tbf_lrm_shift` | 86 | `sll srl sla sra rol ror` on `bit_vector` (`downto` and `to`), `unsigned`, `signed`, and `sll srl rol ror` on `std_logic_vector`; counts 3, -2 and 9 (past the length); two signal-path cases |
| `tb_tbf_lrm_image` | 26 | `'image` of enums (mixed-case declarations), `character`, `boolean`, `bit`, `std_logic`, `integer`; `'value`; `'succ 'pred 'pos 'val 'leftof 'rightof 'high 'low`; `to_string` |
| `tb_tbf_lrm_textio` | 26 | `hwrite`/`owrite` (padding, X/Z/U nibbles, 72 bits, case), `to_hstring`/`to_ostring`/`to_string`, and `write` with `justified`, `field`, `digits` and a time `unit` |
| `tb_tbf_lrm_trap` | 10 legal + 20 traps | `g_CASE=0` runs 10 legal operations. `g_CASE=1..10` run one illegal operation each (array index on a variable and a signal, `natural` underflow, length mismatch, divide and mod by zero, `'succ` past the last value, `'pred` before the first, `'val` out of range, subtype range). `g_CASE=11..20` repeat them in report-only processes (no textio), the shape a simulator's fast path may take |

Each table case runs in its own process at its own time slot (`<index+1> ns`),
so an unsupported construct kills only its own case and the output order is
the same on every simulator. Each case prints
`TBF EVT t_ns=<n> src=lrm kind=<case id> val=<value>` (spaces as `~`) and
`LRM CASE <id> PASS|FAIL`. The bench writes `tbf_summary.json` and calls
`std.env.finish(1)` on any failure. A trap case passes when the simulator
stops at the illegal operation: `LRM BEFORE <name>` is printed and
`LRM AFTER <name>` is not.

`python -m tbf.lrm_pack` regenerates the benches from the Python oracle in
`py/tbf/lrm_pack.py` (`gen`), checks the committed files are current
(`check`), and runs the pack (`run`):

```bash
# no --sims: the single default simulator (TBF_SIM, .tbf.yaml, questa -> nvc fallback)
# --sims all: every installed reference simulator (plus forkline when found)
python -m tbf.lrm_pack check
python -m tbf.lrm_pack run --sims ghdl,nvc,fork --json build-pack.json
FORKLINE=/path/to/forkline python -m tbf.lrm_pack run --sims ghdl,forkline
```

`run` exits 0 only when every selected simulator passes every
case, traps every trap case, and all reference simulators print identical
values. Candidate simulators (`forkline`) never change the exit code; their
red cases are listed as `candidate forkline RED <ref> <case> got=... exp=...`,
grouped by the forkline re-review finding they belong to (`C1` shifts, `C2`
runtime checks, `N1` `hwrite`/`owrite`, `N2` `write` justification, `N3`
`'image`; `NEW` marks cases that no review finding covers), followed by
`first divergence: <case>`. When a candidate stops part way, the runner
records that case as `abort` and reruns from the next case with `g_FIRST`.

A node-locked Questa license allows one session per machine. When `vsim`
reports that the license is busy, the runner waits and retries the same
run (5 s, doubling to 60 s, for up to `TBF_LICENSE_WAIT_S` seconds, default
1800) instead of recording a verdict. `questa/Run-TbfQuesta.bat` does the
same for every case (up to 180 retries, 10 s apart).

## Where it runs

- `run_all.sh` runs the four benches as passing benches and the 20 trap cases.
- `questa/Run-TbfQuesta.bat` compiles and runs them; trap cases use kind
  `trap` and write `lrm_after.txt` (must be empty).
- `pytests/test_lrm_pack.py` checks the oracle against hand-computed values,
  that the committed benches match the generator, the run_all/bat wiring,
  and runs the whole pack on every installed reference simulator
  (`questa` included when `vsim` is found, as in the bat's pytest step).
- `tbf verify metamorphic --law cross-sim --tb tb_tbf_lrm_shift --sims ghdl,forkline`
  names the first divergent case in the event stream (see `VERIFY.md`).

## Implementation-defined behaviour left out

`real'image`, `time'image` and other values the LRM leaves to the
implementation are not in the pack.

Integer overflow (`integer'high + 1`) is also left out. The LRM makes it an
error, and GHDL and both NVC builds stop there, but Questa 2025.2 wraps the
result to `integer'low` at run time with no diagnostic (`vcom
-intoverflowcheck` only checks at compile time). It cannot give the same
verdict on all four reference simulators.

`write(l, <boolean>)` is left out for the same reason: Questa 2025.2 writes
`TRUE`/`FALSE`, GHDL and NVC write `true`/`false` (`boolean'image` and
`to_string` are lowercase on all four and stay in the pack).

## Candidate Simulator Comparison (`ghdl` vs. `nvc` vs. `forkline`, Linux)

Measured end-to-end via `tbf run <tb> --sim <sim> --format json` (includes Python CLI startup + elab cache lookup/run on Linux; warm run repeats immediately into the same workdir):

| Testbench | `ghdl` (cold / warm) | `nvc` (cold / warm) | `forkline` (cold / warm) | Notes |
|---|---:|---:|---:|---|
| `tb_tbf_core` (self-check) | 785 ms / 701 ms | 673 ms / 710 ms | 895 ms / 787 ms (sim=4.8 ms, cow=18 B) | **PASS** on all 3 |
| `tb_tbf_timer` (Wishbone DUT RTL) | 586 ms / 459 ms | 491 ms / 399 ms | 667 ms / 567 ms (sim=13.5 ms, cow=468 B) | **PASS** on all 3 |
| `tb_tbf_mem` / `tb_tbf_axil_slave` | 824–904 ms / 778–826 ms | 696–724 ms / 671–679 ms | fails (`unresolved procedure call check_eq`) | Forkline caveat: protected-type method call resolution limitation |

> [!NOTE]
> **Full-design triage (`--triage`)**: With stock NVC (`nvc 1.24-devel`), `tbf run --triage` captures `fail.fst`, runs an optional probe tool when `--sig`/`causal_cone` is known (e.g., `tbf verify probe <tb> --action why --sig <SIG> --time <T>`), and otherwise attaches portable wave/hierarchy metadata. Fork NVC (`+probe-postnba` / `+probe-waveonerror` and `tbf_abi_v1`, not installed on this machine) additionally emits `.probe_assert` / `tbf_cone.json` automatically so `probe why auto` localizes RTL root causes with zero extra flags.


<!-- vunit-conformance:begin -->
## `fpga-library` VUnit Conformance Report

- **Simulator**: `nvc`
- **Pure-VUnit benches tested**: **80**
- **Passed unchanged**: **65 / 80**
- **Failed / partial**: **15**
- **OSVVM-dependent benches (out of scope for pure-VUnit shim)**: **26**

| Testbench | Path | Status | Note |
|---|---|---|---|
| `tb_bridge` | `lib/bridge/tb/tb_bridge.vhd` | **TIMEOUT** | exceeded 20s wall time |
| `tb_stack` | `lib/bus/tb/tb_stack.vhd` | **PASS** | PASS  tb_stack  (1 tests, 10 checks, nvc, 124 ms, cache=hit) |
| `tb_wb_arbiter` | `lib/bus/tb/tb_wb_arbiter.vhd` | **PASS** | PASS  tb_wb_arbiter  (1 tests, 0 checks, nvc, 78 ms, cache=hit) |
| `tb_wb_bus` | `lib/bus/tb/tb_wb_bus.vhd` | **PASS** | PASS  tb_wb_bus  (1 tests, 13 checks, nvc, 85 ms, cache=hit) |
| `tb_can_ack_miss` | `lib/can/tb/tb_can_ack_miss.vhd` | **PASS** | PASS  tb_can_ack_miss  (1 tests, 134 checks, nvc, 3399 ms, cache=hit) |
| `tb_can_arbitration` | `lib/can/tb/tb_can_arbitration.vhd` | **PASS** | PASS  tb_can_arbitration  (1 tests, 16 checks, nvc, 508 ms, cache=hit) |
| `tb_can_btl` | `lib/can/tb/tb_can_btl.vhd` | **PASS** | PASS  tb_can_btl  (1 tests, 6 checks, nvc, 99 ms, cache=hit) |
| `tb_can_busoff` | `lib/can/tb/tb_can_busoff.vhd` | **PASS** | PASS  tb_can_busoff  (1 tests, 137 checks, nvc, 4858 ms, cache=hit) |
| `tb_can_busoff_sticky` | `lib/can/tb/tb_can_busoff_sticky.vhd` | **PASS** | PASS  tb_can_busoff_sticky  (1 tests, 48 checks, nvc, 2848 ms, cache=hit) |
| `tb_can_crc` | `lib/can/tb/tb_can_crc.vhd` | **PASS** | PASS  tb_can_crc  (1 tests, 4 checks, nvc, 126 ms, cache=hit) |
| `tb_can_domtime` | `lib/can/tb/tb_can_domtime.vhd` | **PASS** | PASS  tb_can_domtime  (1 tests, 49 checks, nvc, 370 ms, cache=hit) |
| `tb_can_errkind` | `lib/can/tb/tb_can_errkind.vhd` | **PASS** | PASS  tb_can_errkind  (1 tests, 10 checks, nvc, 771 ms, cache=hit) |
| `tb_can_errors` | `lib/can/tb/tb_can_errors.vhd` | **PASS** | PASS  tb_can_errors  (1 tests, 3 checks, nvc, 418 ms, cache=hit) |
| `tb_can_filter` | `lib/can/tb/tb_can_filter.vhd` | **PASS** | PASS  tb_can_filter  (1 tests, 9 checks, nvc, 585 ms, cache=hit) |
| `tb_can_filter_rtr` | `lib/can/tb/tb_can_filter_rtr.vhd` | **PASS** | PASS  tb_can_filter_rtr  (1 tests, 61 checks, nvc, 1317 ms, cache=hit) |
| `tb_can_iso` | `lib/can/tb/tb_can_iso.vhd` | **TIMEOUT** | exceeded 20s wall time |
| `tb_can_listen` | `lib/can/tb/tb_can_listen.vhd` | **PASS** | PASS  tb_can_listen  (1 tests, 9 checks, nvc, 449 ms, cache=hit) |
| `tb_can_loopback` | `lib/can/tb/tb_can_loopback.vhd` | **PASS** | PASS  tb_can_loopback  (1 tests, 44 checks, nvc, 682 ms, cache=hit) |
| `tb_can_oneshot` | `lib/can/tb/tb_can_oneshot.vhd` | **PASS** | PASS  tb_can_oneshot  (1 tests, 20 checks, nvc, 950 ms, cache=hit) |
| `tb_can_overflow` | `lib/can/tb/tb_can_overflow.vhd` | **PASS** | PASS  tb_can_overflow  (1 tests, 52 checks, nvc, 663 ms, cache=hit) |
| `tb_can_regs` | `lib/can/tb/tb_can_regs.vhd` | **PASS** | PASS  tb_can_regs  (1 tests, 7 checks, nvc, 358 ms, cache=hit) |
| `tb_can_sleep` | `lib/can/tb/tb_can_sleep.vhd` | **PASS** | PASS  tb_can_sleep  (1 tests, 7 checks, nvc, 371 ms, cache=hit) |
| `tb_can_twonode` | `lib/can/tb/tb_can_twonode.vhd` | **PASS** | PASS  tb_can_twonode  (1 tests, 2 checks, nvc, 1540 ms, cache=hit) |
| `tb_async_fifo` | `lib/common/tb/tb_async_fifo.vhd` | **PASS** | PASS  tb_async_fifo  (1 tests, 192 checks, nvc, 257 ms, cache=hit) |
| `tb_dp_ram` | `lib/common/tb/tb_dp_ram.vhd` | **PASS** | PASS  tb_dp_ram  (1 tests, 0 checks, nvc, 225 ms, cache=hit) |
| `tb_io_sync` | `lib/common/tb/tb_io_sync.vhd` | **PASS** | PASS  tb_io_sync  (1 tests, 0 checks, nvc, 289 ms, cache=hit) |
| `tb_vu_dbg_spi_wb` | `lib/debug/verif/tb_vu_dbg_spi_wb.vhd` | **PASS** | PASS  tb_vu_dbg_spi_wb  (3 tests, 98 checks, nvc, 3061 ms, cache=miss) |
| `tb_vu_dbg_vga_grab` | `lib/debug/verif/tb_vu_dbg_vga_grab.vhd` | **TIMEOUT** | exceeded 20s wall time |
| `tb_eth_crc32` | `lib/eth/tb/tb_eth_crc32.vhd` | **PASS** | PASS  tb_eth_crc32  (1 tests, 62 checks, nvc, 238 ms, cache=hit) |
| `tb_eth_error` | `lib/eth/tb/tb_eth_error.vhd` | **TIMEOUT** | exceeded 20s wall time |
| `tb_eth_mac_rx` | `lib/eth/tb/tb_eth_mac_rx.vhd` | **PASS** | PASS  tb_eth_mac_rx  (1 tests, 917 checks, nvc, 556 ms, cache=hit) |
| `tb_eth_mac_tx` | `lib/eth/tb/tb_eth_mac_tx.vhd` | **PASS** | PASS  tb_eth_mac_tx  (1 tests, 1918 checks, nvc, 366 ms, cache=hit) |
| `tb_eth_overload` | `lib/eth/tb/tb_eth_overload.vhd` | **PASS** | PASS  tb_eth_overload  (1 tests, 60 checks, nvc, 7430 ms, cache=hit) |
| `tb_eth_soak` | `lib/eth/tb/tb_eth_soak.vhd` | **FAIL** | FAIL  tb_eth_soak  @ 0 ns  (nvc, 349 ms, cache=hit, seed=1) |
| `tb_eth_tx_stress` | `lib/eth/tb/tb_eth_tx_stress.vhd` | **TIMEOUT** | exceeded 20s wall time |
| `tb_la_test_src` | `lib/eth/tb/tb_la_test_src.vhd` | **PASS** | PASS  tb_la_test_src  (3 tests, 1963 checks, nvc, 470 ms, cache=hit) |
| `tb_mdio_master` | `lib/eth/tb/tb_mdio_master.vhd` | **PASS** | PASS  tb_mdio_master  (1 tests, 9 checks, nvc, 339 ms, cache=hit) |
| `tb_net_io` | `lib/eth/tb/tb_net_io.vhd` | **PASS** | PASS  tb_net_io  (1 tests, 896 checks, nvc, 940 ms, cache=hit) |
| `tb_ptp_clock` | `lib/eth/tb/tb_ptp_clock.vhd` | **PASS** | PASS  tb_ptp_clock  (5 tests, 37 checks, nvc, 7204 ms, cache=hit) |
| `tb_ptp_core` | `lib/eth/tb/tb_ptp_core.vhd` | **PASS** | PASS  tb_ptp_core  (4 tests, 1039 checks, nvc, 1165 ms, cache=miss) |
| `tb_ptp_guard` | `lib/eth/tb/tb_ptp_guard.vhd` | **TIMEOUT** | exceeded 20s wall time |
| `tb_ptp_rmii_ts` | `lib/eth/tb/tb_ptp_rmii_ts.vhd` | **PASS** | PASS  tb_ptp_rmii_ts  (5 tests, 68 checks, nvc, 4448 ms, cache=hit) |
| `tb_ptp_udp` | `lib/eth/tb/tb_ptp_udp.vhd` | **PASS** | PASS  tb_ptp_udp  (6 tests, 3532 checks, nvc, 1270 ms, cache=miss) |
| `tb_rmii_monitor` | `lib/eth/tb/tb_rmii_monitor.vhd` | **FAIL** | FAIL  tb_rmii_monitor.rx_good  @ 13768 ns  (nvc, 642 ms, cache=hit, seed=1) |
| `tb_rmii_phy_if` | `lib/eth/tb/tb_rmii_phy_if.vhd` | **PASS** | PASS  tb_rmii_phy_if  (10 tests, 5395 checks, nvc, 3244 ms, cache=hit) |
| `tb_rmii_rx` | `lib/eth/tb/tb_rmii_rx.vhd` | **PASS** | PASS  tb_rmii_rx  (1 tests, 1 checks, nvc, 835 ms, cache=hit) |
| `tb_rmii_tx` | `lib/eth/tb/tb_rmii_tx.vhd` | **PASS** | PASS  tb_rmii_tx  (1 tests, 1 checks, nvc, 315 ms, cache=hit) |
| `tb_rmii_tx_lost` | `lib/eth/tb/tb_rmii_tx_lost.vhd` | **PASS** | PASS  tb_rmii_tx_lost  (2 tests, 67 checks, nvc, 165 ms, cache=hit) |
| `tb_udp_cap` | `lib/eth/tb/tb_udp_cap.vhd` | **PASS** | PASS  tb_udp_cap  (9 tests, 2290 checks, nvc, 1320 ms, cache=miss) |
| `tb_udp_cap_rle` | `lib/eth/tb/tb_udp_cap_rle.vhd` | **PASS** | PASS  tb_udp_cap_rle  (6 tests, 8601 checks, nvc, 1100 ms, cache=miss) |
| `tb_udp_cap_trig` | `lib/eth/tb/tb_udp_cap_trig.vhd` | **PASS** | PASS  tb_udp_cap_trig  (7 tests, 877 checks, nvc, 113 ms, cache=hit) |
| `tb_udp_echo` | `lib/eth/tb/tb_udp_echo.vhd` | **PASS** | PASS  tb_udp_echo  (1 tests, 1 checks, nvc, 1844 ms, cache=hit) |
| `tb_udp_echo_shortreply` | `lib/eth/tb/tb_udp_echo_shortreply.vhd` | **PASS** | PASS  tb_udp_echo_shortreply  (8 tests, 38 checks, nvc, 843 ms, cache=hit) |
| `tb_udp_tx` | `lib/eth/tb/tb_udp_tx.vhd` | **PASS** | PASS  tb_udp_tx  (1 tests, 5290 checks, nvc, 277 ms, cache=hit) |
| `tb_udp_uart_tun` | `lib/eth/tb/tb_udp_uart_tun.vhd` | **PASS** | PASS  tb_udp_uart_tun  (12 tests, 1015 checks, nvc, 7525 ms, cache=miss) |
| `tb_udp_wb_bridge` | `lib/eth/tb/tb_udp_wb_bridge.vhd` | **PASS** | PASS  tb_udp_wb_bridge  (1 tests, 1 checks, nvc, 6002 ms, cache=hit) |
| `tb_fft1024` | `lib/fft/tb/tb_fft1024.vhd` | **FAIL** | cause: ** Error: (init): generic TB_PATH of top-level entity must have default value or be specified using -gNAME=VALUE |
| `tb_peak_detect` | `lib/fft/tb/tb_peak_detect.vhd` | **PASS** | PASS  tb_peak_detect  (1 tests, 14434 checks, nvc, 1735 ms, cache=miss) |
| `tb_gpio` | `lib/gpio/tb/tb_gpio.vhd` | **PASS** | PASS  tb_gpio  (1 tests, 8 checks, nvc, 233 ms, cache=hit) |
| `tb_i2c` | `lib/i2c/tb/tb_i2c.vhd` | **PASS** | PASS  tb_i2c  (1 tests, 70 checks, nvc, 111 ms, cache=hit) |
| `tb_i2s_rx` | `lib/i2s/tb/tb_i2s_rx.vhd` | **PASS** | PASS  tb_i2s_rx  (1 tests, 1220 checks, nvc, 1648 ms, cache=miss) |
| `tb_jtag_uart_sim` | `lib/jtag_uart/tb/tb_jtag_uart_sim.vhd` | **PASS** | PASS  tb_jtag_uart_sim  (1 tests, 0 checks, nvc, 148 ms, cache=hit) |
| `tb_lab_pkg` | `lib/lab_pkg/tb/tb_lab_pkg.vhd` | **PASS** | PASS  tb_lab_pkg  (1 tests, 0 checks, nvc, 117 ms, cache=hit) |
| `tb_sdram_ctrl_fv` | `lib/mem/sdram/verify/tb/tb_sdram_ctrl_fv.vhd` | **TIMEOUT** | exceeded 20s wall time |
| `tb_sdram_wb32` | `lib/mem/tb/tb_sdram_wb32.vhd` | **TIMEOUT** | exceeded 20s wall time |
| `tb_wb_ram` | `lib/mem/tb/tb_wb_ram.vhd` | **FAIL** | cause: Process (init) at lib/mem/rtl/wb_rom.vhd:76 |
| `tb_dc_window` | `lib/radar/tb/tb_dc_window.vhd` | **FAIL** | cause: ** Error: (init): generic TB_PATH of top-level entity must have default value or be specified using -gNAME=VALUE |
| `tb_speed_calc` | `lib/radar/tb/tb_speed_calc.vhd` | **PASS** | PASS  tb_speed_calc  (2 tests, 4168 checks, nvc, 406 ms, cache=miss) |
| `tb_riscv_alu` | `lib/riscv/tb/tb_riscv_alu.vhd` | **PASS** | PASS  tb_riscv_alu  (1 tests, 1 checks, nvc, 97 ms, cache=hit) |
| `tb_spi` | `lib/spi/tb/tb_spi.vhd` | **PASS** | PASS  tb_spi  (1 tests, 34 checks, nvc, 89 ms, cache=hit) |
| `tb_change` | `lib/stream/tb/tb_change.vhd` | **PASS** | PASS  tb_change  (1 tests, 127 checks, nvc, 406 ms, cache=hit) |
| `tb_tdc_channel` | `lib/tdc/tb/tb_tdc_channel.vhd` | **FAIL** | cause: ** Error: design unit TDC_DELAY_LINE not found in library WORK |
| `tb_tdc_rate` | `lib/tdc/tb/tb_tdc_rate.vhd` | **PASS** | PASS  tb_tdc_rate  (5 tests, 6690 checks, nvc, 3728 ms, cache=miss) |
| `tb_tdc_stream` | `lib/tdc/tb/tb_tdc_stream.vhd` | **PASS** | PASS  tb_tdc_stream  (6 tests, 2324 checks, nvc, 1735 ms, cache=miss) |
| `tb_tdc_subsys` | `lib/tdc/tb/tb_tdc_subsys.vhd` | **FAIL** | cause: ** Error: design unit TDC_DELAY_LINE not found in library WORK |
| `tb_tdoa_xcorr` | `lib/tdoa/tb/tb_tdoa_xcorr.vhd` | **PASS** | PASS  tb_tdoa_xcorr  (1 tests, 18 checks, nvc, 1239 ms, cache=hit) |
| `tb_timer` | `lib/timer/tb/tb_timer.vhd` | **PASS** | PASS  tb_timer  (1 tests, 5 checks, nvc, 92 ms, cache=hit) |
| `tb_trace` | `lib/trace/tb/tb_trace.vhd` | **PASS** | PASS  tb_trace  (1 tests, 167 checks, nvc, 98 ms, cache=hit) |
| `tb_uart` | `lib/uart/tb/tb_uart.vhd` | **PASS** | PASS  tb_uart  (1 tests, 291 checks, nvc, 396 ms, cache=hit) |
| `tb_vga_timing` | `lib/vga_timing/tb/tb_vga_timing.vhd` | **PASS** | PASS  tb_vga_timing  (1 tests, 3 checks, nvc, 13152 ms, cache=hit) |
<!-- vunit-conformance:end -->
