# tbf hardware-in-the-loop and RMII PCAPng

Signature lockstep, simulation versus the board, is [below](#tbf-signature-lockstep-sim-vs-board).

Proof level for the Python and VHDL described here: self-checking
simulation on GHDL, stock NVC, fork NVC and Questa, plus a vendor-timing
and DE10-Lite hardware stage when `de10_eth_top` changes. Board tests
run on a DE10-Lite. Pass the board address with `--board <ip>`.

## Board runner

`tbf flow <spec> --board <ip> [--bind ADDR] [--min-timeout S]`
(`python -m tbf_flow` is the same command) uses `tbf_flow.board.UdpPeer`.
`--min-timeout` (default 0.25 s, also `UdpPeer(min_timeout_s=...)`) is
the floor on `expect` timeouts so a 2 ms simulation limit is not a false
miss caused by OS scheduling. `arp_retry_s` (default 0.2 s) is the
cold-ARP neighbour-table retry window. The ARP primer always uses a
throwaway socket; port 5000 is the DUT echo port and must not see the
1-byte probe.

Raw-frame flows (bad FCS, runt, oversize, wrong dest MAC, min IPG)
finish as SKIP. A board (or sim) run that contains only PASS and SKIP
exits 0; FAIL and LEAK still exit 1. The four UDP-drivable
`eth_flows.py` cases (`arp_reply`,
`udp_echo`, `udp_echo_max`, plus the silent `wrong_ip_dropped` /
`icmp_no_reply`) produce the same `FlowResult` / HTML shape as
`tbf flow --sim`.

## Hardware monitor twins

`lib/debug/rtl/dbg_chk_period.vhd` (ID `0xDB61C400`) and
`dbg_chk_timeout.vhd` (ID `0xDB61C500`) already mirrored
`tbf_mon_cycle_time` and `tbf_mon_window`. They are now instantiated in
`de10_eth_top` behind `g_HIL_MONITORS` (default true) on the UDP
Wishbone map:

| Address | Block | Role |
|---|---|---|
| `0x80000300` | `dbg_chk_period` | Period of `r_Alive_Cnt(15)` (2^16 sysclk cycles, 1.048576 ms at 62.5 MHz) |
| `0x80000320` | `dbg_chk_timeout` | Twin of `reply_latency`: sticky request from a rising CRS_DV until TXEN |
| `0x80000340` | `dbg_sig_misr` | Window signature of the Wishbone ack stream (`g_SIG_LOCKSTEP`); see [HIL.md](#tbf-signature-lockstep-sim-vs-board) |

Both checkers are clocked in the 62.5 MHz system domain. CRS_DV and TXEN
are two-flop synchronised from `ETH_REFCLK`. The default timeout HI is
100000 cycles (1.6 ms), matching the rig's 80000 cycles at 50 MHz.
Register offsets are the same for both blocks: ID, LO, HI, MIN, MAX,
EDGES, ERRORS, STATUS (write STATUS to clear).

`board.py` auto-detects the IDs over port 5002, programs LO/HI before
each flow, and merges ERRORS / MIN / MAX into the `FlowResult` event
list. A timeout violation fails the flow as `mon reply_latency`, the
same name the simulator uses, but only when the compiled flow still
has `reply_latency` armed and the on-chip HI is the default 1.6 ms
window. Flows that disarm the sim monitor (silent drops such as
`wrong_ip_dropped`) keep a PASS and still record the snapshot.
`chk_tight_window` programs HI=2 and judges STATUS itself; the
automatic snapshot does not override that verdict. `--no-hil-monitors`
skips this; `--hil-monitors` requires the checkers to be present
(fails if the bitfile is older). Programming writes STATUS twice so a
leftover `r_Reply_Req` (an unanswered CRS_DV, including host-OS
chatter on the NIC) that is acked by the programming replies cannot
leave a sticky ERRORS bit for the next flow.

The unified suite is `projects/de10_eth/tbf/mon_flows.py`:

- `chk_ids` — reads both IDs
- `chk_clean_echo` — programs the 1.6 ms window, runs a UDP echo, expects
  zero timeout errors and a period tick in range
- `chk_tight_window` — programs HI=2, runs an echo, expects ERRORS=1

The same compiled ops run under `tbf flow --sim nvc` (RMII frames) and
`tbf flow --board 192.168.1.50`.

## RMII PCAPng

Every frame posted by `tbf_ep_rmii_tx` / `tbf_ep_rmii_rx` is appended to
`tbf_rmii_frames.jsonl` in the simulator working directory (portable
VHDL-2008 text I/O, Ethernet payload without FCS, nanosecond
timestamps). `tbf run` writes `tbf_rmii.pcapng` next to that log when it
exists. `tbf run --pcapng PATH` and `tbf flow --pcapng PATH` select the
destination. The writer is `tbf.pcapng` (pure Python, SHB + Ethernet IDB
with nanosecond `if_tsresol` + EPB). `tshark` / Wireshark can read the
file. No `TBF_CAP_NET` is required.

## TBF_CAP_NET TAP / vcan (optional, deferred)

The NVC fork (`67023c9dc`, cap bit `0x100`) already implements
`tbf_net_load` / `tbf_net_write` / `tbf_net_read` for a PCAPng writer,
a UDP socket, and, on Linux only, best-effort TAP and SocketCAN. The
runtime never escalates privileges. When this process cannot create or
open a TAP or `vcan0`, it logs:

```
TBF_NET_NEED cap=CAP_NET_ADMIN cmd='ip link add vcan0 type vcan' also='ip tuntap add mode tap dev tbf0; ip link set tbf0 up'
```

and continues. Live TAP / vcan bridging of `de10_eth` flows to
`hw_netio.py` is deferred until a session has `CAP_NET_ADMIN`
(or an already-created `tbf0` / `vcan0` the process can open). The
portable `.pcapng` path above is the supported capture.

## tbf signature lockstep (sim vs board)

`tbf flow --board` normally compares only flow outcomes. A recorded comparison of two summary files, with no board and no socket, is `tbf flow --peer-report` in [FLOW.md](FLOW.md#peer-report-recorded). Signature lockstep
also compares the *internal* behaviour stream of the DUT: one CRC-32 word per
window of probe beats, computed by the same VHDL package in simulation and on
the FPGA. When the board and the simulation disagree, the host narrows the
mismatch down to the first divergent beat by re-running the flows on the board
with smaller windows, then starts `tbf verify rewind` in simulation with a
monitor that stops exactly at that beat.

Proof level for this page: self-checking simulation on GHDL, stock NVC, fork
NVC and Questa (`tb_tbf_sig`), the NVC de10_eth rig suite
(`pytests/test_soc_sig.py`), Quartus timing on the MAX10, and the DE10-Lite.

### Signature definition (one source)

`src/tbf_sig_pkg.vhd` holds pure, synthesizable functions. It is the
only implementation of the fold. `dbg_sig_misr` (on chip) and `tbf_mon_sig`
(simulation) both call it, and `tbf.sig` in Python is checked against both.

- **Beat:** one clock with the probe enable high. Beat `j` counts from 0 after
  CLEAR.
- **Beat bytes:** `ceil(width / 8)` bytes of the probe, little endian
  (`probe(7 downto 0)` first), zero-padded.
- **Window `k`:** beats `SKIP + k*W` to `SKIP + (k+1)*W - 1`. Its signature is
  zlib CRC-32 (reflected 0xEDB88320, init and final xor 0xFFFFFFFF) over the
  window's beat bytes, so it equals Python
  `zlib.crc32(b"".join(beats))`. FLUSH closes a partial window.
- **TOTAL:** `zlib.crc32` of every window signature as 4 little-endian bytes.
  A soak of any length is judged by this one word.
- **Event-relative windows:** windows count beats, not cycles, so different
  reset release times, PLL lock times and SDRAM refresh timing between the
  simulation and the board do not misalign them.

### On-chip block: `lib/debug/rtl/dbg_sig_misr.vhd`

Generics: `g_PROBE_W` (default 72), `g_WIN` (WIN after reset, 16),
`g_N_LOG2` (ring of N = 2^6 = 64 signatures), `g_ARM` (ARM after reset).
A three-stage pipeline (sample, fold, TOTAL) keeps a single CRC fold per
clock. The ring is an inferred RAM (M9K on the MAX10) holding the *first* N
windows after CLEAR, so a bisection run with SKIP always finds the first
divergent window. Later windows still update COUNT and TOTAL.

| Offset | Name | Access | Meaning |
|---|---|---|---|
| `0x00` | ID | RO | `0xDB61C600` |
| `0x04` | CTRL | RW | bit0 ARM; write bit1 = 1 pulses CLEAR, bit2 = 1 pulses FLUSH |
| `0x08` | WIN | RW | beats per window (0 acts as 1) |
| `0x0C` | SKIP | RW | beats ignored after CLEAR before window 0 |
| `0x10` | BEATS | RO | beats accepted since CLEAR (skipped beats included) |
| `0x14` | COUNT | RO | completed windows since CLEAR |
| `0x18` | TOTAL | RO | CRC-32 over all completed window signatures |
| `0x1C` | WIN_IDX | RW | window index read through WIN_SIG |
| `0x20` | WIN_SIG | RO | signature of window WIN_IDX (windows 0..N-1) |
| `0x24` | PERTURB | RW | bit31 enable, bits 30:0 beat index whose probe bit 0 is inverted (debug: proves localization on hardware) |
| `0x28` | INFO | RO | bits 15:0 N, bits 23:16 bytes per beat |

### de10_eth integration

`de10_eth_top` instantiates the block behind `g_SIG_LOCKSTEP` (default true)
at `0x80000340` (64 bytes) on the `udp_wb_bridge` Wishbone map, next to the
HIL monitor twins at `0x80000300` / `0x80000320` (see [HIL.md](#tbf-hardware-in-the-loop-and-rmii-pcapng)). With
`g_SIG_LOCKSTEP = false` the window is not acknowledged, like
`g_HIL_MONITORS = false`.

- **Probe:** one beat per Wishbone ack, 72 bits: `we & data & adr`, where
  data is the write data or the read data. Acks inside the debug page
  `0x800003xx` (HIL monitors and the SIG block itself) are not beats, so
  `board.py` can program and read the debug blocks without disturbing the
  stream. The probe is registered in the top (`r_Sig_En`, `r_Sig_Probe`).
- **Reset:** the block resets on PLL lock only (`r_Mem_Rst_S2`), so `KEY(0)`
  resets inside a flow do not clear it.
- **Simulation twin:** `projects/de10_eth/tbf/rig_eth.yaml` taps the same two
  registers by VHDL-2008 external name and attaches the monitor
  `{name: wb_sig, kind: sig, clk: sig_clk, en: sig_en, data: sig_probe, window: 16}`.

### Simulation monitor: `tbf_mon_sig`

`tbf_mon_sig(name, clk, en, probe, win, skip, stop)` in `tbf_mon_pkg` (riggen
monitor kind `sig`; the rig gains the generic `g_SIG_STOP : integer := -1`):

- Appends every beat to `tbf_sig_<name>.log` in the simulator working
  directory as `j=<j> t_ns=<ns> hex=<bytes>`. Python recomputes any window
  size and SKIP from this log, so one simulation serves every bisection step.
- Reports `TBF SIG name=<name> win=<k> sig=<hex> beat0=<j> t_ns=<ns>` for
  each complete window.
- With `g_SIG_STOP = b` it trips
  `mon <name> sig: lockstep divergence at beat b (window k)` at the
  simulation time of beat `b`. `tbf verify rewind` then replays with waves
  and the causal cone at that point.

### Board run

```
tbf flow projects/de10_eth/tbf/sig_flows.py --board 192.168.1.50 --only sig_traffic \
    --lockstep --lockstep-ref build/.../warm/tbf_sig_wb_sig.log
tbf flow sig_flows.py --board 192.168.1.50 --tb tb_de10_eth_rig --src rig.vhd ... \
    --lockstep --lockstep-sim nvc
```

- `--lockstep-ref LOG` uses an existing beat log. `--lockstep-sim SIM` runs
  the same flows in that simulator first (same `--tb`, `--src`, `-g`).
- `--lockstep-window W` (default 16) is the first window size. It is raised
  to `ceil(beats / N)` so the first run fits the ring.
- `--lockstep-name` (default `wb_sig`) selects the log
  `tbf_sig_<name>.log`.
- `--lockstep-perturb B` writes PERTURB on the board so beat `B` is
  corrupted. Use it to prove that localization works on real hardware.

`board.py` (`run_board_lockstep`) runs these steps:

1. Program CLEAR, WIN, SKIP and PERTURB, then ARM.
2. Run the flows.
3. FLUSH, then read BEATS, COUNT and TOTAL.
4. If TOTAL, COUNT and BEATS match the reference, report a MATCH.
5. Otherwise, read the stored windows and find the first mismatching window
   `k`. Set `SKIP += k*W` and `W = W // 8`, then repeat on the board until
   `W = 1`. The result is the first divergent beat index, after about
   `1 + log8(W)` board runs (`tbf.sig.localize`).
6. Start `tbf verify rewind <tb> -g g_SCRIPT=<warm.script> -g g_SIG_STOP=<beat>`
   in `--lockstep-sim`, or print that command when only `--lockstep-ref` was
   given.

The JSON output has a `lockstep` object with these fields: `match`, `beats_ref`,
`beats_board`, `windows`, `window`, `total_ref_hex`, `total_board_hex`,
`runs`, `localization` (one step per board run), `beat`, `beat_t_ns`,
`rewind` and `rewind_cmd`. A run that does not match exits 1.

#### Choosing flows

- Flows run in lockstep must not program the SIG block themselves. In
  `projects/de10_eth/tbf/sig_flows.py`, `sig_traffic` (97 beats) and
  `sig_soak_0`..`sig_soak_3` (4 x 160 beats; one 640-op flow outgrows the
  stock NVC default heap in the warm rig) only generate Wishbone traffic.
- `sig_selfcheck` arms the block itself and compares the on-chip window
  signatures with the Python reference, so run it *without* `--lockstep`.
- Registers whose value legitimately differs between the simulation and the
  board (free-running counters, receive counters that see host chatter,
  checker MIN/MAX) must not be read in lockstep flows, or must be moved into
  the debug page. That is the masking rule for this probe.

### Tests

- `examples/tb_tbf_sig.vhd` (run_all and the Questa gate, pass and
  `g_FAIL=1`): window signatures against embedded zlib golden values, the
  package model, SKIP, ring keeps first N, and a PERTURB at beat 37 that
  changes exactly window 4.
- `pytests/test_sig.py`: the Python model and bisection.
- `pytests/test_flow_lockstep.py`: board runner and CLI against a register
  model.
- `pytests/test_soc_sig.py` (NVC): the de10_eth rig. It checks that the tap
  equals the Python reference beat for beat, that `tbf_mon_sig` windows equal
  zlib, that the on-chip block in simulation equals the Python reference
  (`sig_selfcheck`), and that `g_SIG_STOP` trips at the exact beat time.

### Limits

- The de10_eth probe is the Wishbone transaction stream, so it observes
  everything the host drives and the read data. It doesn't observe purely
  internal state that never reaches the bus.
- PERTURB is a debug aid. Leave it at 0 for real comparisons.
- The beat log integer time saturates at 2^31 ns (2.1 s of simulated time).
