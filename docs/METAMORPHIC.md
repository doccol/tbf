# tbf N1: oracle-free metamorphic testing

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

## Laws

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

## Python API

```python
from tbf.metamorphic import (
    run_dirty_reset, run_clock_skew, run_backpressure,
    run_generic_sweep, run_cross_sim,
)
```

`from tbf import metamorphic` is `run_law`. Tests live in
`pytests/test_metamorphic.py`. Production proofs live in `test_metamorphic_can.py`, `test_metamorphic_fifo.py`,
`test_metamorphic_eth.py`, `test_metamorphic_rle.py`, and `test_metamorphic_cross.py`.

## Gate

Each law has a passing case on a correct DUT and a mutant or seeded bug
that the law catches without a golden model. Identical verdicts on GHDL,
stock NVC, fork NVC, and Questa 2025.2 where those sims are installed.

## de10_can dirty-reset

`--history glitch_ignored` or `--history no_peer_error_passive` followed by
`--flow loopback_rearm`. That probe disarms the forbid monitors, pulses KEY0,
waits until LEDR7 (error-passive) is clear, re-arms, then runs the usual
loopback checks. A sticky TEC/REC mutant in `can_bsp` (the reset branch
does not clear the counters) leaves LEDR7 set and the probe fails.

## async_fifo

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

## de10_eth clock-skew

`tbf verify metamorphic --law clock-skew --rig projects/de10_eth/tbf/rig_eth.yaml --clock eth_refclk --period-ps 20000 --flow arp_reply --flow udp_echo`.
`clk50` stays 20 ns. Full periods 19996/20004 ps are ±200 ppm of 20 ns.

## udp_cap_rle

`lib/eth/tb/tb_tbf_rle_meta.vhd` feeds 40 known samples and posts the
decoded `rle.out` stream. The stop-closed run is the baseline. Mid-run
plus final `i_Flush`, `g_STALL` on `i_Valid`, and a one-cycle `i_Stop`
while `i_Space_Ge2` is low must conserve that stream.

Mutants:

- Flush: the close condition ignores `i_Flush`. A stop-closed run still
  passes; a flush-only close fails and the law fails.
- Stop-arm: `r_Stop_Arm` is never set. A held `i_Stop` still passes; a
  one-cycle STOP while the write port is blocked loses the last run.

## Cross-sim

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

