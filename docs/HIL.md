# tbf hardware-in-the-loop and RMII PCAPng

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
| `0x80000340` | `dbg_sig_misr` | Window signature of the Wishbone ack stream (`g_SIG_LOCKSTEP`); see [LOCKSTEP.md](LOCKSTEP.md) |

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
`hw_netio.py` is deferred until a box session has `CAP_NET_ADMIN`
(or an already-created `tbf0` / `vcan0` the process can open). The
portable `.pcapng` path above is the supported capture.
