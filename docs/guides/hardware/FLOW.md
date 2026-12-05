# tbf-flow: system flows on a native VHDL rig

Phase 5 of tbf. A flow is a short list of steps written in Python (or a YAML table). Python never touches a clock edge. It compiles the flows to a text script, the VHDL rig reads that script at run time and runs everything natively, and Python parses what the rig printed. No simulator bridge, no recompile per flow. Proof level reached for everything here: self-checking simulation on GHDL, stock NVC, fork NVC (and Questa, see `docs/simulators/QUESTA.md`). There is no timing or hardware stage for testbench code.

## Layers

| Layer | Where | What |
|---|---|---|
| Event log | `src/tbf_evt_pkg.vhd` | timestamped ring, `TBF EVT t_ns=.. src=.. kind=.. val=..` (Python strips Questa's `# ` prefix and also reads `transcript.log`) |
| Monitors | `src/tbf_mon_pkg.vhd` | forbid, window, cycle_time, stable, pulse_width, Wishbone `tbf_mon_wb`, AXI4-Lite `tbf_mon_axil`, AXI-Stream `tbf_mon_axis`, armed by name |
| Endpoint contract | `src/tbf_ep_pkg.vhd` | command FIFO per endpoint, busy/idle, event posting |
| Endpoints | `src/tbf_ep_uart_pkg.vhd`, `tbf_ep_wb_pkg.vhd`, `tbf_ep_axis_pkg.vhd`, `tbf_ep_pin_pkg.vhd`, `tbf_ep_rmii_pkg.vhd` | the wire side of UART, Wishbone, AXI-Stream, plain pins and PHY-side RMII |
| Rig | `src/tbf_rig_pkg.vhd` | script reader and `RIG_RESET` between flows |
| Python | `py/tbf_flow/` | DSL, YAML tables, codecs, runner, reports; `tbf flow` / `python -m tbf_flow` |
| Configs | `py/tbf/configs/` | generic profiles, pairwise sweeps (`tbf configs`) |

See [SEQUENCES.md](../SEQUENCES.md) for the complete guide to handwritten VHDL sequences, Python signal catalogs, delta-cycle glitch detection, and legacy BFM reuse.

## CLI

`tbf flow <spec> (--sim <sim> | --board <ip>) [--tb <tb>] [--only NAME] [--format human|llm|json|card] [--html PATH]`
runs a YAML flow table or a Python module (`make_flows()`, `FLOWS`, or `@flow`
functions). `--format card` renders timing-aware failure cards (`[GLITCH]`/`[TIMING]`), `--html PATH` writes the timing & signal-check HTML report, and `tbf gen signals` generates Python/VHDL signal helpers. A `make_flows()` or `FLOWS` dict is the name-to-flow mapping; the
CLI uses the values (not `list(dict)`, which would be the names). `python -m tbf_flow` is the same command. `--tb` is required unless
the spec names the testbench (`TB` / `TOP` in Python, `tb:` / `top:` in YAML).
`--board <ip>` uses a UDP board peer instead of a simulator. `--min-timeout`
sets the expect floor on a real socket (default 0.25 s). On-chip
`dbg_chk_period` / `dbg_chk_timeout` twins are programmed over
`udp_wb_bridge` (port 5002) unless `--no-hil-monitors` is passed; see
[HIL.md](HIL.md). `--lockstep` (with `--lockstep-ref LOG` or
`--lockstep-sim SIM`) also compares on-chip `dbg_sig_misr` window
signatures with the simulation and bisects the first divergent beat; see
[HIL.md](HIL.md#tbf-signature-lockstep-sim-vs-board). `tbf run --pcapng PATH` and `tbf flow --pcapng PATH`
write a Wireshark `.pcapng` from the RMII endpoint's portable frame log
(`tbf_rmii_frames.jsonl`). `tbf gen rig rig.yaml -o tb.vhd`
(alias: `tbf riggen`) writes a rig from YAML.

### Peer report (recorded)

`tbf flow --peer-report --sim-summary SIM.json --peer-summary PEER.json [--out card.json] [--format human|llm|json]`

compares a recorded simulation summary with a recorded peer summary. This path reads the two JSON files only. It does not start a simulator, open a socket, or contact a board. No spec path is required.

A summary is a list of `{ "name", "status", optional "fail_ns" or "t_ns", optional "detail" }`, or an object whose `flows`, `checks`, or `results` field is that list. A lockstep `report.as_dict()` with no such list is one row named `lockstep` (`PASS` when `match` is true). Rows align by `name`. A name present on only one side is `mismatch`. `timing` means both sides are PASS, or both are FAIL with the same `detail`, and the recorded times differ. Every other disagreement is `mismatch`.

The card JSON is `{ "rows": [{ "name", "result", "sim", "peer" }], "match", "timing", "mismatch" }` with `result` one of `match`, `mismatch`, or `timing`. `--format llm` lists each mismatch and a one-line match summary. The process exits 0 when every row is `match` or `timing`, and 1 when any row is `mismatch`.

## The script

One command per line, `#` starts a comment, blanks separate tokens, a token in double quotes may hold blanks. A line is at most 8192 characters and a token at most 4096, enough for a maximum standard Ethernet frame as hex.

| Command | Effect |
|---|---|
| `flow <name>` | begin a flow: `RIG_RESET` (`tbf_test(name)`, clear the event ring, clear every endpoint queue, re-arm every monitor and zero its counts) |
| `step <name>` | post `rig.step` (value = step index from 1) and print `TBF STEP <idx> <name> t_ns=<t>` |
| `cmd <ep> <op> <args...>` | `tbf_ep_cmd(ep, "op args...")`, non-blocking |
| `run <ns>` | wait that much simulated time |
| `wait <ep|all> <timeout_ns>` | `tbf_ep_wait_idle` / `tbf_ep_wait_all_idle` (doorbell `tbf_ep_done`; `poll` is a fallback) |
| `arm <mon>` / `disarm <mon>` | arm or disarm a monitor by name |
| `expect_seq "<src.kind, ...>" [within_ns]` | `tbf_evt_expect_seq` from the start of the flow |
| `endflow` | print `TBF FLOW <name> RESULT=PASS fails=<n> t_start_ns=<t> t_end_ns=<t>`, then the `TBF EVT` dump of that flow, and flush live `tbf_events.jsonl` (`tbf_evt_post` already streams every step/monitor/endpoint event as it happens) |
| `blob load <id> <path>` | load a binary file into blob id `<id>` (see [HAL.md](../../design/HAL.md)) |
| `blob save <id> <path>` | write blob `<id>` to a binary file |
| `checkpoint <tag> [dir]` | call `tbf_hal_checkpoint`; a forkserver child then runs `<dir>/flow-<slot>.script`. Portable / no-pipe is a no-op (slot 0) |
| `capture [path]` | print `TBF CAPTURE failures=<n> t_ns=<t> flow=<name>` and optionally write the same line to `path` |
| `if pass\|fail <cmd>` | run `capture`, `py_hook`, or `quit` only when the predicate matches the current failure count |
| `py_hook <name> [args]` | print `TBF PY_HOOK <name> [args]` for a warm daemon or other peer to observe |
| `quit` | stop reading the script (ends a FIFO stream) |

`tbf daemon <tb> --sim S [--script FILE|--workdir DIR]` keeps a warm rig and streams those lines. On POSIX it uses a FIFO so the elaborated design stays up; otherwise it writes a temporary script and relies on the elab cache.

An unknown command calls `tbf_fail` with the line number. The first failure ends the simulation with the usual `TBF FAIL` line (stop_on_fail stays on), so a failing flow has a `TBF STEP` line and no `TBF FLOW` line. The rig is a testbench that calls `tbf_rig_run(script_file)` from its main process after `tbf_init` and before `tbf_finish`. Monitors and endpoints are instantiated by that testbench. `examples/tb_tbf_rig.vhd` is the small reference rig (generics `g_SCRIPT`, `g_LEAK`). Pass the script as an absolute path: `run.sh nvc tb_tbf_rig g_SCRIPT=/abs/rig_demo.script`.

`examples/rig_demo.script` runs 30 flows in one process. `rig_guard_fail.script` trips the `guard` window in its 3rd flow. `rig_leak.script` with `g_LEAK=1` plants a state leak that fails only when the flow follows another one.

## Endpoints

An endpoint is one or more concurrent procedure calls sharing a name. Commands are text lines, numbers decimal or `0x`, byte strings hex. Every endpoint posts `name.kind` events. Python codecs own framing, CRC and pretty printing; the VHDL stays at the wire.

| Package | Procedures | Commands |
|---|---|---|
| `tbf_ep_uart_pkg` | `tbf_ep_uart_tx(name, clk, tx, bit_time, parity, stop_bits)`, `tbf_ep_uart_rx(name, clk, rx, bit_time, ...)` (two names, e.g. `uart0_tx`, `uart0_rx`) | tx: `tx <hex>`, `gap <ns>`, `tx_bad_stop <hexbyte>`. rx (always listening, posts `.rx` per byte and `.frame_err`): `expect <hex> <timeout_ns>`, `expect_none <ns>`, `flush` |
| `tbf_ep_wb_pkg` / `tbf_ep_axil_pkg` / `tbf_ep_apb_pkg` | `tbf_ep_wb`, `tbf_ep_axil`, `tbf_ep_apb` | `write <addr> <data> [sel/strb]`, `read <addr>`, `expect <addr> <data> [mask]`, `rmw`, `poll`, `hold_reg`, `wait <cycles>`; posts `.write`, `.read` |
| `tbf_ep_axis_pkg` | `tbf_ep_axis_src(name, clk, tvalid, tready, tdata, tlast, throttle_pct)`, `tbf_ep_axis_sink(..., timeout_cycles)` | src: `send <hex> [throttle_pct]`, `gap <cycles>`. sink: `expect <hex> <timeout_ns>`, `expect_none <ns>`. tdata is 8, 16, 24 or 32 bits; the first byte is the most significant lane of the first beat, a short last beat is zero padded |
| `tbf_ep_pin_pkg` | `tbf_ep_pin_drv(name, clk, pins)`, `tbf_ep_pin_mon(name, clk, pins)` | drv: `set`, `pulse`, `glitch`, `bounce`, `burst`, `wait`. mon: `expect`, `expect_edge`, `expect_stable`, `hold`, `hold_then`, `expect_change`, `expect_pulse` (modes: `strict`\|`ignore_delta`\|`warn_delta`\|`clocked`) |
| `tbf_ep_rmii_pkg` | `tbf_ep_rmii_tx(name, clk, rxd, crs_dv, ipg_dibits)`, `tbf_ep_rmii_rx(name, clk, txd, tx_en)` (two names, e.g. `phy_tx`, `phy_rx`). 50 MHz REF_CLK, 2-bit dibits LSB-first. The transmitter drives the DUT's RXD/CRS_DV; the receiver samples TXD/TX_EN. Python packs Ethernet / ARP / IPv4 / UDP / ICMP; the VHDL adds preamble, SFD and FCS and does not pad | tx: `tx <hex>`, `tx_bad_crc <hex>`, `gap <dibits>`. rx (always listening, posts `.sfd` at the SFD, `.frame` val=payload bytes, `.crc_err`, `.preamble_err`): `expect <hex> <timeout_ns>` (payload without preamble/SFD/FCS; a bad CRC or preamble fails), `expect_none <ns>`, `flush`. `tbf riggen` type `rmii` |

## Python

```python
from tbf_flow.flow import flow
from tbf_flow.runner import run_flows
from tbf_flow import report

@flow(name="ptp_guard")
def ptp_guard(rig):
    rig.mon.disarm("other")
    with rig.step("send request"):
        rig.ep("dev").cmd("work", 3)
        rig.wait("dev", 500)
    rig.expect_sequence(["rig.step", "dev.done"], within_ns=2000)
    rig.check_delta("rig.step", "dev.done", 20, 100, "latency")   # checked by Python on the event list

results = run_flows([ptp_guard], "tb_tbf_rig", "nvc", workdir, generics={"g_LEAK": "0"})
print(report.to_llm(results))
```

- `rig.step(name)` posts the step and waits for all endpoints at its end. `rig.parallel()` enqueues everything in the block back to back and waits once after it. `rig.watch(*mons)` arms monitors for the block and disarms them in reverse on exit. `rig.signals(cat)` binds a `SignalCatalog` (imported from VHDL packages, CSV/TSV/YAML signal lists, `*.regs.yaml`, or `rig.yaml`), `rig.assign(...)` coalesces multi-signal updates per pin endpoint, and `rig.include(...)` composes reusable sub-flows.
- `run_flows` writes one script, runs it in one warm simulator process and parses the result lines (including `TBF MEAS` records into `FlowResult.measurements`). With `isolate=True` (default) every flow that did not finish after a failed warm run is re-run alone in a fresh process. A flow that fails warm but passes alone gets the verdict `LEAK` (a state leak, not a design bug). Failing alone too is `FAIL`. `check_delta` post-checks run only on a flow that passed, in the warm run and in the isolated rerun alike, so a real VHDL or monitor failure keeps its own `fail_line` and `fail_ns` instead of being replaced by a `missing event` post-check message. The child simulator process gets `HOME` from the environment; if it is unset, `tbf_flow` fills it from `os.path.expanduser("~")` on POSIX and leaves it unset on Windows.
- `report.to_llm`, `report.to_card` (`[GLITCH]`/`[TIMING]` triage), `report.to_mermaid(result)`, and `report.to_html(results)` (verdicts, steps, **timing & signal checks** table, and Mermaid diagrams) share the same `FlowResult` model.
- YAML test tables (`tbf_flow.tables.load_table`) support `params:` row expansion, `watch:`/`during:` scopes, and unit strings (`100ms`, `500us`).
- `tbf_flow.codecs` has `Packet` with `uint`, `bytes_`, `length`, `crc16_field`, `crc32`/`ip_checksum` helpers, `bad_crc=True` and `override_<field>=` fault hooks, `pretty()`. `tbf_flow.codecs.protocols` has `UdpWbWrite`, `UdpWbRead`, `UdpUartFrame`, `PtpReq`, `PtpResp` examples.

Tests: `pytests/test_rig_script.py` (30 flows warm, guard trip at the exact ns, leak only warm), `pytests/test_flow_engine.py` (compile, parse, isolate retry, reports, tables), `pytests/test_flow_e2e.py` (DSL to real rig on NVC and GHDL), `pytests/test_seq_and_signals.py` (VHDL/Python sequences, glitch detection, custom BFMs, SignalCatalog, AXIL/APB, 64-bit times), `pytests/test_flow_codecs.py`, `pytests/test_flow_review_fixes.py` (post-check guard, HTML row classes, no hardcoded `HOME`).

`tbf shrink` delta-debugs a failing rig script down to a 1-minimal op list (one step is one script op). It reuses this runner: a candidate is kept only when a one-flow script of those ops still FAILs. See [HAL.md](../../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop).

`tbf fuzz` mutates those same flows and keeps a script when `tbf run --cover` hits a new `can_ctrl` bin. Fork NVC can feed it a `TBF_COV_DUMP` file; stock NVC uses the `.ncdb` export. `--cover` is nvc and fork only. See [HAL.md](../../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop).

`tbf fault` stuck-ats a net on fork NVC (`TBF_CAP_FAULT`) or, with `--mutate` / `tbf mutate`, by rewriting one VHDL assignment. See [HAL.md](../../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop).

`tbf meta demo.regs.yaml --outdir DIR` turns a Wishbone-style `*.regs.yaml` map into `<name>_regs_pkg.vhd` and `<name>_regs.py`. Address constants match the YAML. VHDL comments and the Python `LOCS` dict carry `<basename>:<line>` for each register. See [HAL.md](../../design/HAL.md#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop).

## Generating a rig (`tbf riggen`)

A rig for a new DUT is a short `rig.yaml`. `tbf gen rig rig.yaml -o tb_rig.vhd` (alias: `tbf riggen`) writes the VHDL testbench (clocks, resets, signals, DUT instance, endpoints, monitors, event taps, the `g_SCRIPT` runner) while preserving `-- tbf:user_decls_begin/end` and `-- tbf:user_code_begin/end` blocks across regenerations. `--check` only validates the file. `--emit-psl` writes the same PSL text as `tbf gen psl` instead of VHDL. `riggen.sources(yaml)` lists all required files (`vhdl_pkgs`, custom BFM `files`, `instances`, `dut.files`) for `tbf run --src`. See [VERIFY.md](../VERIFY.md#tbf-verify-formal) and [SEQUENCES.md](../SEQUENCES.md).

Keys: `rig`, `dut` (entity, files, generics), `clocks`, `resets`, `signals`, `map` (DUT port to signal), `endpoints` (`pin_drv`, `pin_mon`, `uart`, `wb`, `axil`, `apb`, `axis_src`, `axis_sink`, `rmii`, `custom`), `monitors` (incl. `glitch`), `taps`, `instances`, `assign`, `regs`, `vhdl_pkgs`, `signals_file`, `signal_list`, `user_use`.

- `clocks`: each clock has `period_ns` (default 10) or `period_ps`, optional `ppm`, and optional `phase_ps`. Do not set both period keys. The generator emits `tbf_clk_gen(name, N ps)`. A non-zero `phase_ps` wraps that call in a process that `wait`s for the phase first (for a small offset between clocks). Existing period_ns rigs are unchanged.

- `instances`: more entities on the same rig (a second controller on a bus). Each has `name`, `entity`, `files`, optional `generics`, and a `map` from its ports to signals or expressions such as `pw_m2s.addr(7 downto 0)`. Its files are compiled before the DUT files by `sources()`.
- `assign`: concurrent VHDL statements for glue (`"can_bus <= can_tx and peer_tx"`).
- Window monitors take a number or an expression over the rig generics for `min_cycles` / `max_cycles` (`"g_DEBOUNCE + 20000"`), so one rig serves a generic sweep.
- Every DUT generic you list is a rig generic of the same name; `tbf_flow.run_flows(generics=...)` or `-g` overrides it. Example: `examples/rig_toy.yaml` with its DUT `examples/dut/rig_toy.vhd` and flows `examples/rig_toy.script`. The DUT entity is read from the VHDL, so an input port with no default and no `map` entry is an error.

`tbf_flow.runner.run_flows(..., src=[...])` forwards extra source files, so a generated rig runs through the same warm-run and isolate-retry path.

## Endpoint expects are checks

A passing `expect`, `expect_edge`, `expect_stable`, `expect_none` on the pin, Wishbone, UART, AXI-Stream and RMII endpoints counts as a check. A flow whose only assertions are endpoint expects no longer ends with `test ran 0 checks`. `pin_drv` starts at its signal's initial level (it used to drive all zeros at time zero, which pulled an active-low KEY low).

## Worked system proof: `de10_can_top`

`projects/de10_can/tbf/rig_can.yaml` puts the real DE10-Lite top on a rig: KEY and SW from pin drivers, HEX and LEDR on pin monitors, and a second `can_ctrl` on the same CAN wire, programmed through a Wishbone endpoint. `projects/de10_can/tbf/can_flows.py` holds the flows:

| Flow | What it proves |
|---|---|
| `loopback` | KEY1 press in loopback sends ID 0x100: HEX shows 100, LEDR TX-success and SW0 lights |
| `glitch_ignored` | A low pulse shorter than the debounce sends nothing; a full press still sends |
| `echo` | The peer sends 0x050; HEX shows 050; the top echoes 0x051 and the peer reads ID, DLC and data back |
| `no_peer_error_passive` | With nobody to ack, the top reaches error passive, sets the sticky error LED and never goes bus-off |
| `no_peer_armed` | The same stimulus with the `no_err_passive` monitor armed trips it at the exact ns |

Monitors on the rig: `no_busoff`, `no_err_passive` (forbid), `send_latency` (key press to TX success within `g_DEBOUNCE + 20000` clocks). `make_flows(deb)` scales press and glitch lengths, so one set of flows runs for `g_DEBOUNCE` 4, 10, 100 and 1000. A top built with the wrong debounce is caught (two mutation checks in `pytests/test_soc_can.py`). Proof level: self-checking simulation on ghdl, nvc and fork nvc; no vendor timing or hardware.

## Worked system proof: `de10_eth_top`

`projects/de10_eth/tbf/rig_eth.yaml` puts the real DE10-Lite Ethernet top on a rig: KEY and SW from pin drivers, HEX and LEDR on pin monitors, a PHY-side RMII endpoint on the LAN8720 pins, a Clause-22 MDIO model, and the behavioural SDRAM model. The sim PLL replaces the Intel wrapper. `projects/de10_eth/tbf/eth_flows.py` holds the flows:

| Flow | What it proves |
|---|---|
| `arp_reply` | After reset, HEX shows PHY ID `0007C0F1`; a who-has 192.168.1.50 is answered with an ARP reply from 02:00:00:00:00:01 |
| `udp_echo` | UDP port 5000 echoes `HELLO DE10` and an 18-byte minimum payload, checksums and MAC/IP swapped |
| `udp_echo_max` | A 1472-byte payload (maximum standard frame) is echoed |
| `back_to_back` | Two short frames at minimum IPG: the first is echoed; a later frame after TX idle is still echoed |
| `bad_crc_dropped` | An ARP with inverted FCS is dropped; `no_tx_while_idle` stays quiet |
| `runt_dropped` | A 42-byte ARP (no pad to 60) is dropped |
| `oversize_dropped` | A 1519-byte frame (legal max is 1518 after FCS strip) is dropped |
| `wrong_mac_dropped` / `wrong_ip_dropped` | UDP to another MAC or to 192.168.1.51 is dropped |
| `icmp_no_reply` | An ICMP echo is not answered (the design has no ping responder) |
| `bad_crc_armed` | The same bad-FCS ARP with `reply_latency` left armed trips the window monitor |

Monitors on the rig: `no_user_err` and `no_underrun` (forbid on LEDR3/LEDR4), `reply_latency` (CRS_DV to TX_EN within 80000 REF_CLK cycles), `no_tx_while_idle` (forbid TX_EN; armed only on the drop flows). A bad FCS sets the sticky user LED; those flows disarm `no_user_err`. Reset clears the sticky bits before the next flow re-arms the forbid monitors. `g_POLL_CYCLES` 500, 2000 and 4000 still reach the PHY ID and pass ARP plus echo. Proof level: self-checking simulation on ghdl, nvc and fork nvc; no vendor timing or hardware.

Not covered: hardware-in-the-loop.



## Hardware-in-the-loop and RMII PCAPng

`--board <ip>` runs the same compiled `eth_flows.py` ops over a userspace
UDP socket. Pin endpoints are ignored; raw-frame cases finish as SKIP.
The CLI exits 0 when every result is PASS or SKIP; FAIL, LEAK, and any
other non-PASS/non-SKIP status still exit 1. The JSON report's `failed`
field follows the same rule, and `skipped` is the SKIP count.
`UdpPeer.arp_lookup` uses a throwaway socket so the DUT echo port cannot
pollute the flow receive buffer, and retries the neighbour table for
`arp_retry_s` (default 0.2 s).

When the programmed bitfile includes `g_HIL_MONITORS` (the default),
`dbg_chk_timeout` at `0x80000320` is the silicon twin of the
`reply_latency` window monitor and `dbg_chk_period` at `0x80000300`
watches a 2^16-cycle heartbeat. `board.py` programs LO/HI before each
flow and merges violation flags into the same `FlowResult` / HTML report
as simulation. The dedicated suite is `projects/de10_eth/tbf/mon_flows.py`.
Details and the address map are in [HIL.md](HIL.md).

`tbf_ep_rmii_tx` / `tbf_ep_rmii_rx` also append every posted frame (no
FCS) to `tbf_rmii_frames.jsonl` in the simulator working directory.
`tbf run` writes `tbf_rmii.pcapng` from that log when it is present,
or to `--pcapng PATH`. The path is pure VHDL-2008 plus Python and does
not need `TBF_CAP_NET`. Linux TAP / vcan bridging through the NVC fork
(`TBF_CAP_NET`, cap `0x100`) is optional, never escalates privileges,
and is deferred when `CAP_NET_ADMIN` is missing; see [HIL.md](HIL.md).
