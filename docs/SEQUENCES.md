# Time Sequences, Glitch Verification, Pluggable Transports & Signal Catalog

`tbf` provides native VHDL-2008 and Python DSL abstractions for **readable sequential test flows**, **time-bounded transitions & glitch detection**, **reusing legacy TB modules/BFMs**, and **named signals across buses and pins** with zero external dependencies and zero simulator bridges.

---

## 1. Quick Overview: Choosing Your Authoring Style

All authoring styles compile down to or execute directly inside native VHDL-2008, preserving identical failure semantics (`TBF FAIL`, `TBF MEAS`, exit codes, waveforms) across simulators:

| Style | Best For | Key Packages / APIs |
|---|---|---|
| **Python (`tbf_flow`)** | Readable system tests, register + pin orchestration, parameterized sweeps, CI HTML reports | `@flow`, `rig.signals(cat)`, `rig.watch(...)`, `rig.assign(...)`, `rig.include(...)` |
| **Handwritten VHDL** | Standalone VHDL benches without `tbf_rig_pkg` scripts; works identically on **NVC and GHDL** | `tbf.tbf_seq_pkg`, `tbf.tbf_seq_enum_pkg` |
| **YAML Test Tables** | Data-driven regression matrices, parameterized corner sweeps | `tbf_flow.tables.load_table` (`params:`, `watch:`, `step_timeout: 500us`) |
| **Shadow Monitors** | Untouched legacy VHDL testbenches using external names | `tbf gen shadow --mon glitch:... --mon pulse_width:...` |

---

## 2. Glitch Semantics (Delta-Cycle Strict by Default)

State-machine outputs and handshake lines often contain **0 ns delta-cycle glitches** (combinational hazards resolved in zero simulation time) as well as real short glitches (`< min_width`).

By default, `tbf` treats any delta-cycle excursion as a failure (**`strict`**):

| Mode | 0 ns Delta-Cycle Glitch | Real Glitch (`< min_width` or premature drop) | Where Used |
|---|---|---|---|
| `"strict"` (default) | **FAIL** (`[GLITCH]` badge) | **FAIL** | `tbf_expect_hold`, `pin_mon`, `tbf_mon_glitch` (`TBF_GLITCH_STRICT`) |
| `"ignore_delta"` | Ignored silently | **FAIL** | `tbf_expect_hold`, `hold`, `hold_then`, `expect_pulse` |
| `"warn_delta"` | `TBF WARN` + event posted; check passes | **FAIL** | `tbf_expect_hold`, `hold` (`TBF_GLITCH_WARN`) |
| `"clocked"` | Ignored between `rising_edge(clk)` | **FAIL** if wrong on `rising_edge(clk)` | `tbf_expect_hold_clk`, `hold(..., mode="clocked")` |

When a glitch or timing check runs, endpoints and sequence procedures emit structured measurement records:

```text
TBF MEAS op=pulse target=mon0 expected=40ns..70ns actual=50ns glitches=0 status=PASS t_ns=135
```

---

## 3. Unified Signal Catalog & `tbf gen signals`

Stop hardcoding raw bus addresses or bit offsets (`0x0010[3:1]`) inside tests. `SignalCatalog` imports symbolic names, constants, bitfields, and enums from:

1. **VHDL packages** (`tbf_flow.parse_vhdl_package` / `rig.yaml` `vhdl_pkgs:`):
   - Extracts `constant` values (`16#...#`, `2#...#`, `x"..."`, `to_unsigned(...)`, arithmetic), enums (`type t_fsm_state is (...);`), records, and inferred `C_<REG>` + `_LO`/`_HI`/`_BIT`/`_MASK` register bitfields.
2. **CSV / TSV / YAML signal lists** (`tbf_flow.parse_signal_list` / `signals_file:` / `signal_list:`):
   - Supports flexible `loc` syntax: `bit 4`, `[3:1]`, `3 downto 1`, `0x0010[3:1]`, `C_CTRL[3:2]`, `C_CTRL.EN`.
3. **Register maps (`*.regs.yaml`)** (`add_regs` / `regs:` in `rig.yaml`).
4. **DUT entity ports & rig `map:`** (`SignalCatalog.from_rig("rig.yaml")` or `add_entity(...)`).

### Generating Typed Python Stubs & VHDL Helpers

```bash
tbf gen signals \
  --rig rig.yaml \
  --pkg rtl/fsm_ctrl_pkg.vhd \
  --signals board_signals.csv \
  --python build/my_signals.py \
  --vhdl build/my_signals_pkg.vhd \
  --pkg-name my_signals_pkg \
  --list
```

- **Python (`my_signals.py`)**: Provides enum constants, `SIGNALS`, `load_catalog()`, and a `Signals(SignalNamespace)` class for autocomplete.
- **VHDL (`my_signals_pkg.vhd`)**: Pure VHDL-2008 helper package (`C_<SIG>_ADDR`, `_LO`, `_HI`, `_MASK`, `get_<sig>`, `set_<sig>`), compatible with both **NVC and GHDL**.

---

## 4. Python Sequence DSL (`tbf_flow`)

```python
from tbf_flow import SignalCatalog, flow, run_flows, to_card, to_html

CAT = SignalCatalog.from_rig("rig_fsm.yaml")

def arm_and_trigger(rig):
    s = rig.signals(CAT)
    with rig.step("configure"):
        s.HOLD_CYCLES.write(5)
        s.CTRL.EN.set(1)               # RMWs bit 0 of C_CTRL over Wishbone/AXIL/APB
        rig.assign(trig_i=True)        # atomic multi-bit batch write per pin_drv endpoint
        rig.run("15ns")
        rig.assign(trig_i=False)

@flow("fsm_nominal", step_timeout_ns="200ms")
def fsm_nominal(rig):
    s = rig.signals(CAT)
    with rig.watch("out_glitch"):      # auto-arms on entry, disarms in reverse on exit
        rig.include(arm_and_trigger)
        with rig.step("verify_pulse_and_fsm"):
            s.out_high_o.expect_pulse(1, "40ns", "70ns", within="100ns", mode="strict")
            s.state_o.expect("ST_IDLE", within="100ns")
```

### Fluent `SignalHandle` & `Rig` Methods

- **Drive**: `sig.set(val)`, `sig.write(val, rmw=False)`, `sig.pulse(val, dur)`, `sig.glitch(dur="0ns")`, `sig.bounce(val, edges=5, min_time="10ns", max_time="100ns", seed=1)`, `sig.burst(val=1, count=3, hi="10ns", lo="10ns")`, `rig.assign(a=1, b="RUN")`.
- **Verify**: `sig.expect(val, within="1ms")`, `sig.expect_rise(within="1ms")`, `sig.expect_fall(within="1ms")`, `sig.hold(val, dur, mode="strict")`, `sig.hold_then(from_val, to_val, min_time, max_time, mode="strict")`, `sig.expect_pulse(level, min_time, max_time, within="1ms", mode="strict")`, `sig.expect_path([(state, min_t, max_t), ...])`.
- **Durations**: `rig.run(...)`, `rig.wait(...)`, and `expect_sequence(..., within_ns=...)` accept integer ns **or** compact/human unit strings (`"100ms"`, `"20 us"`, `"2500ms"` — backed by 64-bit VHDL `time` parsing).

### YAML Test Tables (`params:` & `watch:`)

```yaml
tb: rig_fsm_ctrl
flows:
  - name: cfg_sweep
    step_timeout: 500us
    params:
      - {tag: five_cyc, cycles: "0x00000005", hold_t: "40ns"}
      - {tag: six_cyc,  cycles: "0x00000006", hold_t: "50ns"}
    steps:
      - step: write_cfg
        cmd: [wb0, write, "0x00000008", "{cycles}"]
      - watch: [out_glitch]
        steps:
          - step: trigger
            cmd: [wb0, write, "0x00000000", "0x00000003"]
          - step: verify_hold
            cmd: [mon0, hold_then, "0x4", "0x0", "0x4", "{hold_t}", "90ns"]
```

---

## 5. Native Handwritten VHDL Sequences (`tbf_seq_pkg` & `tbf_seq_enum_pkg`)

For handwritten testbenches without Python or `tbf_rig_pkg` (works on **NVC and GHDL**):

```vhdl
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_seq_pkg.all;
use work.fsm_ctrl_pkg.all;

package fsm_seq_enum is new tbf.tbf_seq_enum_pkg
  generic map (
    t_state   => t_fsm_state,
    state_img => fsm_state_img
  );
```

Key subprograms:
- `tbf_expect_hold(sig, expected, dur, msg, mode => TBF_GLITCH_STRICT)`
- `tbf_expect_hold_clk(clk, sig, expected, dur, msg)`
- `tbf_expect_change(sig, target, max_time, min_time => 0 ns, msg)`
- `tbf_expect_transition(sig, from_val, to_val, min_hold, max_time, msg, mode => TBF_GLITCH_STRICT)`
- `tbf_expect_pulse(sig, level, min_w, max_w, msg, wait_timeout => 1 ms, mode => TBF_GLITCH_STRICT)`
- `tbf_drive_pulse`, `tbf_drive_glitch`, `tbf_drive_bounce`, `tbf_drive_burst`
- Typed enum twins (`fsm_seq_enum.tbf_expect_state`, `.tbf_expect_hold`, `.tbf_expect_transition`) printing readable state names (`ST_ACTIVE`) in failures and `TBF MEAS`.

---

## 6. Pluggable Transports & Legacy TB Module Reuse

- **Built-in Transports**:
  - `PinTransport` (`pin`, `pin_drv`, `pin_mon`) -> `tbf_ep_pin_drv` / `tbf_ep_pin_mon`
  - `RegBusTransport` (`wb`, `axil`, `apb`, `reg`) -> `tbf_ep_wb` / `tbf_ep_axil` / `tbf_ep_apb` (`write`, `read`, `expect`, `rmw`, `poll`, `hold_reg`)
  - `PacketTransport` (`uart`, `axis`, `rmii`) -> wire framing endpoints + `tbf_flow.codecs.Packet`
  - `CustomTransport` -> template or Python-callable command formatter (`register_transport("my_bus", CustomTransport(...))`)
- **Custom Legacy BFM Endpoints (`rig.yaml`)**:
  Declare `type: custom` endpoints with `files:`, `use:`, `signals:`, and `call:` / `process:`. User edits inside `-- tbf:user_decls_begin/end` and `-- tbf:user_code_begin/end` are preserved across `tbf gen rig` / `riggen.write_rig` regenerations.
- **Shadow Glitch Monitors (`tbf gen shadow`)**:
  Wrap unmodified legacy testbenches with `--mon glitch:<name>:<sig>:<min_width>`, `--mon pulse_width:<name>:<sig>:<min>:<max>`, `--mon stable:<name>:<sig>:<qual>`, or `--mon window:<name>:<trig>:<resp>:<min>:<max>`.

---

## 7. Timing Reports & Failure Cards

```bash
tbf flow spec.yaml --sim nvc --format card --html report.html
```

- `--format card` renders per-flow summaries highlighting `[GLITCH]` and `[TIMING]` failures along with failing `TBF MEAS` rows and reproduction commands.
- `--html report.html` generates a self-contained HTML page with verdicts, step timings, a **timing & signal checks** table (amber `.GLITCH` / red `.FAIL` highlighting), and Mermaid sequence diagrams.
