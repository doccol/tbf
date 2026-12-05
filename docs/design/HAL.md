# tbf HAL (`tbf_hal_pkg`)

L2, L3 and L4 are later sections of this document: [L2](#tbf-l2-doorbells-pipelined-windows-handles-tps-resetflow), [L3](#tbf-l3-cli-polish-elab-cache-shm-client-daemon-checkpoints), [L4](#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop).

The hardware-abstraction seam between portable tbf and the NVC fork. The
package specification is frozen; two bodies exist and the CLI compiles
exactly one:

| Body | When it is compiled | What it does |
|---|---|---|
| `src/tbf_hal_portable_body.vhd` | GHDL, Questa, stock NVC, and fork NVC when `--accel off` or `--tbf-abi` is absent | caps `0`, wall `0`, in-memory blobs plus `file of character` load/save. No C, no foreign attributes. |
| `src/tbf_hal_nvc_body.vhd` | Fork NVC with `--accel on`, or `auto` when the binary reports `--tbf-abi` | Thin VHPIDIRECT bindings to `tbf_abi_v1`. If a capability bit is 0, the call falls back to the portable backend. |

Until the fork exports `--tbf-abi` (Track B, F1), `auto` always selects the
portable body and prints a warning on fork NVC. GHDL, Questa and stock NVC
ignore `--accel on` (with a warning) and stay portable. A missing ABI is
never elaborated against the NVC body, so there is no missing-symbol crash.

The contract, capability bits, status codes and VHPIDIRECT signatures are
in [TBF_ABI.md](../reference/TBF_ABI.md).

`tbf_hal_has(bit_index)` tests one caps bit. Valid indices are 0 through 62
inclusive: `t_tbf_i64` is signed, so shifting `2**63` is a range error. Bits
63 and above return false.


## CLI

```
tbf run <tb> --sim ghdl|nvc|fork [--accel auto|on|off]
```

`TBF_ACCEL` is the same switch when the flag is omitted. `run.sh`
honours `TBF_ACCEL` the same way. The precompiled library cache key includes
the chosen body, so switching `--accel` does not reuse a stale `tbf` library.

## Checkpoints

`tbf_hal_checkpoint(tag, status)` and `tbf_checkpoint(tag[, slot])` are part
of the frozen HAL spec. The portable body returns `TBF_HAL_OK` (0) and
does not fork. The NVC body binds `tbf_ckpt_enter`. Without
`TBF_CKPT_IN`/`TBF_CKPT_OUT` the C entry is also a no-op and returns 0.
`CAP_CKPT` is Linux only. The Python driver is `tbf.ckpt.run_forkserver`.
The rig command is `checkpoint <tag> [dir]` (see [FLOW.md](../guides/hardware/FLOW.md) and
[HAL.md](#tbf-l3-cli-polish-elab-cache-shm-client-daemon-checkpoints)).

## Faults

`tbf_fault_load(spec_json)` is the stuck-at entry. The portable body returns
`TBF_HAL_ERR_CAP` and does not call C. The NVC body calls the `tbf_abi_v1`
symbol `tbf_fault_load` only when `TBF_CAP_FAULT` is set; otherwise it
returns `TBF_HAL_ERR_CAP` without the foreign call. `"*"` or `""` selects
`TBF_FAULT_SPEC` or `TBF_FAULT_CAMPAIGN`, which is what the C function
already does. `tbf fault` drives that path; `tbf mutate` edits VHDL instead.
See [HAL.md](#tbf-l4-shrink-fuzz-and-the-rest-of-the-search-loop).

## Blob arena (`tbf_blob_pkg`)

Byte blobs identified by a positive id, stored through the HAL. A 1518-byte
Ethernet frame can travel as `blob:<id>` on an RMII `tx` / `expect` command
instead of a hex script line. File load grows a scratch up to 2 MiB (not a fixed 64 KiB buffer),
and `tbf_blob_len` tracks ids past 1024 so F1 shm does not fall back to a
1-byte probe. The in-memory arena (stock NVC, GHDL, Questa and the fork
without shm) starts with 1024 entries and doubles when full, so one flow can
keep more than 1024 blobs live (`tb_tbf_blob_many` keeps 2500). F1 shm has no
free, so `tbf_blob_free` marks the id in the package: afterwards `tbf_blob_len`
returns 0 and `tbf_blob_get` returns `TBF_HAL_ERR_NOBLOB` (-5) on every HAL
until the id is written again. `tbf_blob_clear` does not mark old ids, so on F1
an id cleared that way and never rewritten can still read its old bytes. The warm rig adds:

```
blob load <id> <path>
blob save <id> <path>
```

`tbf_evt_post` takes an optional `blob_id` (default 0) and streams/flushes each event immediately to `tbf_events.jsonl` (one object per line: `t_ns`, `src`, `kind`, `value`, `blob_id`), so events drop at any time including early `stop_on_fail` aborts and handwritten benches. `tbf_evt_set_jsonl` redirects or disables (`""`) live streaming, `tbf_evt_flush` flushes/creates the live file (called by the rig on `endflow`), and `tbf_evt_dump_jsonl` writes a snapshot of the ring buffer. A non-zero `blob_id` is also appended to the existing `TBF EVT` stdout line.

Proof: `tb_tbf_hal` (caps, wall, bulk r/w, file I/O, missing-blob fail) and
`tb_tbf_blob` (1518-byte put/save/load and RMII loopback via `blob:<id>`).

On fork NVC, rigs that never call `tbf_hal_attach` auto-attach to a default
mapping named `tbf_hal`. That object is not unlinked when the simulator
exits, and F1 has no shm free, so `blob_bump` would otherwise grow across
runs until a later `tbf_blob_put` returns `TBF_HAL_ERR_NOSPACE` (-6).
`tbf run --sim fork` resets the default mapping's blob tables and bump
before the simulator process starts.


## tbf L2: doorbells, pipelined windows, handles, t_ps, reset_flow

This is the Track A L2 seam on top of the L1 HAL. The public log and JSON
`t_ns` fields stay integer nanoseconds.

### Doorbells

`tbf_ep_kick_sig` and `tbf_ep_done_sig` (and `tbf_evt_kick_sig`) are package
signals. A driver writes `'1'` then `'Z'` after 1 ps so concurrent pulses from
several processes resolve to `'1'`, not `'X'`. IEEE 1076-2008 10.5.2.2 forbids a
package procedure from assigning a package signal, so `tbf_ep_kick` /
`tbf_ep_done` / `tbf_evt_kick` take the signal as a formal. Concurrent
procedure calls in an architecture pass the package signal as the actual
(legal). `tbf_rig_run(script, tbf_ep_kick_sig, tbf_ep_done_sig)` pulses kick
after each `cmd`. Endpoint procedures take an `ep_done` formal and pulse it
when they drop busy. `tbf_evt_post` does not pulse; call `tbf_evt_kick`
from a process if you wait on `tbf_evt_kick_sig`.

`tbf_ep_wait_idle` / `tbf_ep_wait_all_idle` wait on `tbf_ep_done_sig`. The
`poll` parameter is kept for compatibility and is a missed-pulse fallback, not
the primary wake source. Endpoint *drivers* (`tbf_ep_uart_tx`, `tbf_ep_pin_drv`,
`tbf_ep_wb`, `tbf_ep_axis_src`, `tbf_ep_rmii_tx`) call `tbf_ep_wait_pending`,
which wakes on `tbf_ep_kick_sig` or `clk` and still returns on a rising clock
edge so pin updates stay synchronous. Endpoint *monitors* that sample every
clock (UART RX, pin mon, RMII RX) keep a clock loop.

Generated rigs go through these packages, so they pick up the doorbells with no
riggen change.

### `tbf_mon_window_pipe` and `tbf_mon_quiet_window`

`tbf_mon_window` still ignores a trigger while a window is running.
`tbf_mon_window_pipe` is an in-flight deadline FIFO (depth default 8, max
`c_tbf_mon_pipe_max` 16). Each rising trigger pushes a deadline; each rising
response pops the oldest. A late pop trips at the deadline; an early pop trips
at the response; a trigger that would overflow depth trips immediately.

`tbf_mon_quiet_window` (bit or vector): after a rising trigger, `sig` must stay
at its start value for `t_quiet`. A change before the window ends trips at the
change.

`examples/tb_tbf_mon_pipe.vhd` is an 8-in-flight self-check. `g_FAIL=1` is a
deliberate late-response fail; `g_FAIL=2` trips a quiet window.

`tbf_mon_disarm_all` disarms every registered monitor without clearing counts.

### Multi-instance `t_tbf_wbq` and `t_tbf_pool`

The protected types were already public. L2 adds handles:

- `tbf_wbq_open` returns `t_tbf_wbq_h` in `1..c_tbf_wbq_max` (8). Handle 0 is
  the existing `tbf_wbq` shared variable. Handle-first overloads of
  `tbf_wb_serve`, post/wait/write/read/expect/idle/pending/served sit beside
  the original no-handle API, which is unchanged.
- `tbf_pool_open` returns `t_tbf_pool_h`. Handle-first `tbf_spawn`,
  `tbf_worker_wait`, `tbf_worker_done`, `tbf_join`, `tbf_alive`,
  `tbf_tasks_running`, `tbf_task_result` use a formal named `pool` so they do
  not collide with the task handle `h`.

### Internal `t_ps`

`subtype t_ps is time` in `tbf_ctrl_pkg` (re-exported from `tbf_pkg` as a subtype, not an alias — an alias of a physical type also aliases its units and makes `1 ms` illegal on GHDL 6), plus
`tbf_to_ns` and `tbf_ps_frac`. Fail-log storage is `t_ps`. Printed lines and
JSON keep integer `t_ns` / `first_fail_ns`.

### `tbf_reset_flow`

`tbf_reset_pkg` is a hook registry. Hooks are `TBF_HOOK_MON_DISARM`,
`TBF_HOOK_RST_PULSE`, `TBF_HOOK_EP_CLEAR`, `TBF_HOOK_EVT_CLEAR`,
`TBF_HOOK_BLOB_CLEAR`. `tbf_reset_flow_register` appends; `tbf_reset_flow`
runs them in order. If none are registered, the default is **disarm every
monitor, then pulse rst**. That is the earlier fix: a sticky DUT bit must not
false-trip a monitor that `tbf_mon_reset` would have re-armed (see
`projects/de10_eth/tbf/eth_flows.py` `_reset`, which still disarms and
re-arms specific monitors around a KEY pulse). `tbf_reset` itself is still a
bare rst pulse. `tbf_mon_reset` is not a hook: it re-arms everything.

`examples/tb_tbf_l2.vhd` covers doorbells, handles, `t_ps`, and reset_flow.

## tbf L3: CLI polish, elab cache, shm client, daemon, checkpoints

This is the Track A L3 seam on top of L2. The public log and JSON
summary stay the same. Accelerators never change RTL verdicts.

### L3 CLI

`tbf run` resolves relative `--src`, `--workdir`, and `--handlers` against
the caller's current directory *before* it changes into the repo root.
The same applies to `tbf new --out`, `tbf riggen` yaml and `-o`,
`tbf configs` profile yaml, and `--entity` when it is a path to a VHDL
file. Relative paths no longer silently look under the repo root.

New and existing flags:

| Flag | Meaning |
|---|---|
| `--sim ghdl\|nvc\|fork\|questa` | Optional. Default: `TBF_SIM`, then `.tbf.yaml`, then `questa` (falls back to `nvc` with a stderr note when Questa is missing). Questa uses the portable HAL body. An explicit unavailable Questa exits 2. Questa runs are serialised (`-j1`) on Windows. |
| `--accel auto\|on\|off` | HAL body selection (env `TBF_ACCEL`). `auto` uses the NVC body only on fork NVC when `--tbf-abi` is present. |
| `--handlers FILE` | Repeatable. Extra co-sim handler modules, loaded after the stdlib set. Paths are resolved against the caller's cwd. The CLI does not chdir. |

`tbf configs run` also accepts `--sim questa`.

### Elaborated `work.<rig>` cache

`tbf/cache.py` now caches the elaborated work library under
`build/tbf-elab-cache/<sim>/<key[:16]>/`, keyed by simulator, version, HAL body,
tbf library digest, top name, generics, and testbench source bytes. A cache hit
copies the library into the run work directory (or reuses it when the key
matches) and only runs the already-elaborated design. `--no-cache` disables
both the tbf library cache and the elab cache. A previous `work` directory is
moved aside, never deleted.

Gate: a cached `tb_tbf_core` rerun on stock NVC reports `cache=hit` and a
median `wall_ms` under 50 ms on Linux (measured 33–37 ms). On Windows the
same test still requires `cache=hit` but allows up to 1000 ms, because process
startup alone is about 150 ms.

GHDL's `work-obj08.cf` records absolute source paths, so a cache entry is reused only while every recorded source file still exists. If a path has vanished (a pytest temporary directory, for example), tbf re-elaborates instead of reporting a false `cache=hit`. Installing a cached GHDL elaboration copies the whole cache directory, not only `work-obj08.cf`, so LLVM/GCC builds that emit `<top>` and `.o` files still run (mcode only needs the `.cf`).

### Shared-memory client and HAL bulk path

`tbf_cosim/shm.py` (`TbfShm`) talks the frozen `tbf_abi_v1` layout with
`multiprocessing.shared_memory`. Reads and writes use `numpy.frombuffer` when
numpy is available, otherwise the stdlib `struct` module. The client can
create a mapping or attach to one `tbf_shm_attach` already opened.

`tb_tbf_hal_bulk` writes and reads `g_N` (default 40 000) `f64` values through
`tbf_hal_write_f64` / `tbf_hal_read_f64`. Pytest reconstructs the unsigned
64-bit `tbf_hal_wall_ns` delta and requires it to be under 1 ms on fork NVC
with `--accel on` (best of five warmed runs under 1 ms; isolated median about 0.7–0.9 ms). Portable bodies (GHDL, stock
NVC, Questa) still check bit-exact values and skip the time gate.

`tb_tbf_tbv2` keeps the file-of-character path by default (identical verdicts
on every simulator). `tbf run` supplies `g_DATA_DIR` from `data/`
whenever a resolved source (the built-in bench or `--src`) declares that
generic, so the run does not depend on the VHDL default (a machine-specific path that
does not exist on every host). When `g_SHM_NAME` is set, it attaches to that mapping,
reads blob 1, and writes blob 2, so a Python peer can preload the golden and
check the rewrite. A warmed fork `--accel on` run measured **88 ms**
wall against about **280 ms** for the file path on the same binary.


### Warm daemon and streamable rig

`tbf_rig_pkg` accepts `capture [path]`, `if pass|fail <cmd>`, `py_hook <name> [args]` (a failed `capture` open or a nameless `py_hook` is a `tbf_fail` both at top level and inside `if`),
and `quit` on top of the existing script commands. `tbf daemon <tb> --sim S`
streams lines into a running rig (POSIX FIFO, with a script-file fallback).
`--src` and `-g` are accepted the same way as `tbf run`, so an external rig
(such as `tb_de10_eth_rig`) can be launched without being in `examples/`.
See [FLOW.md](../guides/hardware/FLOW.md). `examples/rig_stream.script` exercises the new commands.

### L3 checkpoints

`tbf_hal_checkpoint(tag, status)` / `tbf_checkpoint(tag)` live in `tbf_hal_pkg`.
The portable body is a no-op and returns status 0. The NVC body calls
`tbf_ckpt_enter` when `TBF_CAP_CKPT` is set (Linux fork NVC with
`TBF_CKPT_IN` / `TBF_CKPT_OUT` pipe fds). The forkserver parent does not
return to VHDL. A child returns its shm slot (0..7) and the rig command

```
checkpoint <tag> <dir>
```

then runs `<dir>/flow-<slot>.script`. `tbf/ckpt.py` is the pure-Python
orchestrator (F2 pipe protocol, no C). Gate: the real `de10_can` rig runs
the four GOOD flows from a post-boot checkpoint on fork Linux, with
identical verdicts to a sequential `run_flows` and 0 `LEAK` lines.

When a run elaborates in the work directory (`--no-cache`, or a cache miss that compiles in place), `workdir/.elab-key` is moved aside. Leaving that marker would make the next cached run skip `install_elab` and reuse the wrong work library.

## tbf L4: shrink, fuzz, and the rest of the search loop

This document tracks Track A L4. Shrink, fuzz, fault, and meta have landed.
Proof level for those: self-checking simulation. `tbf verify {fuzz,shrink,fault,metamorphic}`
accepts `--format human|llm|json` (default `human`). Metamorphic laws are documented in [VERIFY.md](../guides/VERIFY.md#tbf-n1-oracle-free-metamorphic-testing).

### `tbf verify shrink`

`tbf verify shrink` (alias: `tbf shrink`) is a pure-Python delta debugger for a failing rig script. A
**step** is one script op (`step`, `cmd`, `run`, `wait`, `arm`, `disarm`,
`expect_seq`, plus L1+ `blob`, `checkpoint`, `capture`, `py_hook`, `if`,
and `quit`). Unrecognised verbs are kept as opaque `raw` ops so a later
command still shrinks. The tuples are the same ones `Flow.ops` stores.

```bash
tbf verify shrink tb_de10_can_rig \
  --sim nvc --script fail.script --out build/tbf-shrink/shrunk \
  --workdir build/tbf-shrink --src tb_de10_can_rig.vhd -g g_DEBOUNCE=10
```

The original script must FAIL (exit 2 otherwise). Shrink writes
`<out>/shrunk.script` (`-o/--out`; the deprecated `--outdir` defaults to `<workdir>/shrunk`) and prints:

```text
tbf: shrink <n> -> <m> steps FAIL <tb> sim=<sim> trials=<k>
repro: tbf run ...
```

Candidates go in `workdir/shrink_try_<n>/`. A previous directory with that
name is moved aside, never deleted. A candidate stays only when that one-flow
script still FAILs. The result is 1-minimal: no single remaining op can be
dropped.

Gate (L4.1): a 200-op `de10_can` flow (197 padding `run 20` ops plus a planted
`hex10 expect 0 0xFFFF 1000`, HEX blank is `0xFFFF`) reduces to 5 ops or fewer
on stock NVC, and the reduced script still FAILs. Proof level: self-checking
simulation (`pytests/test_shrink.py`).

### `tbf verify fuzz`

`tbf verify fuzz` (alias: `tbf fuzz`) mutates a seed rig script and keeps a mutant when it hits a new
coverage bin. Kept mutants are added back to the seed pool so later tries
can chain off them, not only one hop from the original seeds. `--cover` on `tbf run` is nvc and fork only
(`statement,branch,toggle`, database `<top>.ncdb` in the run directory).
GHDL and Questa reject `--cover` with exit 2.

Fork NVC with `TBF_CAP_COV_SHM` writes `TBF_COV_DUMP` (`hier`, kind, tag,
count, tab-separated). That dump is preferred when it is non-empty. Stock
NVC has no shared-memory coverage; the same command exports `*.ncdb` with
`nvc --cover-export` (XML, then Cobertura). Bins are filtered by `--unit`
(default `can_ctrl`), so a hier path or a `can_ctrl.vhd` line both match.

```bash
tbf verify fuzz tb_de10_can_rig \
  --sim nvc --script seed.script --out build/tbf-fuzz/fuzz \
  --workdir build/tbf-fuzz --src tb_de10_can_rig.vhd -g g_DEBOUNCE=10
```

The seed script runs once. Each of `--iterations` (default 12) tries a
mutated copy of one seed flow under `workdir/fuzz_try_<n>/` (a taken name is
moved aside). A mutant may FAIL; error-path bins still count. Kept scripts
land in `<out>/kept_<n>.script` (`-o/--out`; the deprecated `--outdir` defaults to `<workdir>/fuzz`)
next to `fuzz_summary.json`. The line is:

```text
tbf: fuzz unit=<unit> baseline=<b>/<t> fuzz=<f>/<t2> kept=<k> iterations=<n> sim=<sim>
```

Exit 0 when `fuzz_hits > baseline_hits`.

Gate (L4.2): the four GOOD `de10_can` flows (`loopback`, `glitch_ignored`,
`echo`, `no_peer_error_passive`) are the seed. Twelve mutations on stock NVC
must raise the `can_ctrl` hit count. Proof level: self-checking simulation
(`pytests/test_fuzz.py`). The `.ncdb` fallback is enough; `TBF_COV_DUMP` is
optional.

### `tbf verify fault`

`tbf verify fault` (alias: `tbf fault`) asks fork NVC to stuck-at a net when `TBF_CAP_FAULT` is set.
The bench calls `tbf_fault_load("*")`. `"*"` or an empty string lets the C
function read `TBF_FAULT_SPEC` (or `TBF_FAULT_CAMPAIGN`). A spec looks like
`{"kind":"sa0","signal":"q"}`. `signal` is a path; the runtime matches it
case-insensitively, including a suffix of the hierarchical name. Stock
simulators have no fault capability. `tbf verify fault --mutate`, and the
alias `tbf mutate`, are the fallback: a pure-Python edit replaces the first assignment to the
signal with a constant (`x"00"` / `x"FF"` when that assignment is a vector)
and reruns without `TBF_FAULT_SPEC`.

```bash
tbf verify fault tb_tbf_fault_toy \
  --sim fork --signal q --value 0
tbf verify fault tb_tbf_fault_toy \
  --sim nvc --mutate --dut ./examples/dut/fault_toy.vhd
```

The line is:

```text
tbf: fault <KILL|SURVIVE|INVALID> mode=cap|mutate tb=<tb> sim=<sim>
```

`--campaign` turns the single fault into a bench adequacy campaign (many mutants, a score per bench, an unobserved-signal map). See [VERIFY.md](../guides/VERIFY.md#tbf-verify-fault---campaign).

`KILL` means the bench FAILs, `SURVIVE` means it PASSES, `INVALID` means the
run did not elaborate (exit 2). Exit status is 0 for `KILL` or `SURVIVE`,
and 2 for `INVALID`.

The comparable net is `examples/dut/fault_toy.vhd`: a clocked 8-bit `q`
loaded from `d`, plus an unused `spare` output. `examples/tb_tbf_fault_toy.vhd`
checks `q` only. A clean run PASSes. Stuck-at-0 on `q` KILLs. `tbf run`
resolves the bench from the `tb_tbf_fault_toy` case in `run.sh`.
It is not in `run_all.sh`.

Gate (L4.3): on that toy, fork `TBF_CAP_FAULT` sa0 of `q` and the mutate
fallback on `q` are both `KILL`. Proof level: self-checking simulation
(`pytests/test_fault.py`).

### `tbf gen regs`

`tbf gen regs` (alias: `tbf meta`) reads a `*.regs.yaml` Wishbone-style map and writes a
VHDL-2008 package and a Python module with the same addresses and field
constants. YAML is the loader `riggen` already uses (PyYAML when it imports,
otherwise the built-in subset).

```yaml
name: demo_regs
width: 32
bus: wishbone
registers:
  - name: CTRL
    addr: 0x00
    access: rw
    fields:
      - name: EN
        bit: 0
      - name: IE
        bit: 1
  - name: STATUS
    addr: 0x04
    access: ro
    fields:
      - name: READY
        bit: 0
  - name: DATA
    addr: 0x08
    access: rw
```

`name` is the map id. `width` is the data width (1..32, default 32). `addr`
is an integer or a `0x` hex scalar. `access` is `rw`, `ro`, or `wo`. A field
is one bit (`bit: N`), a range (`lo` / `hi`), or `bits: hi:lo` / `[hi, lo]`.
A register may omit `fields`; the whole word is the value. `reset` is the
power-on value (integer or `0x` hex, default 0) and must fit in `width` bits.
`tbf gen tb <dut.vhd> --regs <file>` writes `if tbf_run("reset_defaults")` and
expects that value on every `rw` and `ro` register. A `wo` register is not
read back. The example is `examples/regs/demo.regs.yaml`.

```bash
tbf gen regs ./examples/regs/demo.regs.yaml \
  --out build/regs
```

`--vhdl FILE` and `--python FILE` set the output paths. When `--out` (or the deprecated `--outdir`) is
given and those two are omitted, the files are `<out>/<name>_regs_pkg.vhd`
and `<out>/<name>_regs.py`. At least one of `--vhdl`, `--python`, and
`--out` is required. The command prints each path it wrote and exits 0.

The package is `work.<name>_pkg` (`demo_regs_pkg`). Each register address is
an integer constant `C_<REG>`. Each field adds `C_<REG>_<FIELD>_LO`, `_HI`,
and `_MASK` (integer, or `std_logic_vector` when the mask does not fit in a
VHDL integer). The Python module defines the same names as ints (`CTRL`,
`CTRL_EN_LO`, `CTRL_EN_MASK`, ...).

Round trip: `parse_vhdl_addrs` and `parse_python_addrs` scan those address
constants (field `_LO` / `_HI` / `_BIT` / `_MASK` names are skipped) and
return `{REG: addr}`.

File:line attribution: `line` on each register is the 1-based line of that
register's `name:` key (or the inline mapping that holds it). Every constant
comment is `-- <basename>:<line>`. The Python module sets
`LOCS = {"CTRL": ("demo.regs.yaml", <line>), ...}` and a `REGS` dict
(`addr`, `access`, `line`, `fields`) so a flow can look a name up.

Gate (L4.4): `pytests/test_meta.py` loads the demo map, checks CTRL / STATUS /
DATA at `0x00` / `0x04` / `0x08` in both outputs, checks `LOCS` and the VHDL
`<basename>:<line>` comments, and analyses the package with
`nvc --std=2008 -a`. Proof level: self-checking simulation.

### Cone and X-guard (summary v2)

`causal_cone` and `x_guard` are optional keys on `tbf_summary.json`. They are omitted when unknown (GHDL, stock NVC, or no dump). A key already written by VHDL or a previous merge is kept. `merge_runner_keys` does not drop either key.

When a key is missing, the merge attaches a sidecar if the file is present and the JSON matches the shapes below. Invalid JSON is ignored. Sidecar search order:

- cone: `<workdir>/tbf_cone.json`, else `$TBF_CONE_JSON_PATH` when that path exists
- x_guard: `<workdir>/tbf_xguard.json`, else `$TBF_XGUARD_JSON_PATH`

If `x_guard` is still missing, the first `TBF_XGUARD_TRIP` line is parsed (`parse_xguard_trip`). `merge_runner_keys(..., log_text=None)` uses that string when it is passed. When `log_text` is omitted, the merge scans `<workdir>/run.log`, `stdout.txt`, and `stderr.txt`.

`causal_cone` matches the fork `tbf_cone_dump` object:

- `signal` (string), `depth` (integer)
- `events[]`: `signal`, `process`, `file`, `line`, `old`, `new`, `time_fs`, `time_ps`, `delta`

`x_guard` is present only after a trip:

- `tripped` (`true`), `signal`, `time_fs`, `time_ps`, `delta`, `file`, `line`
- optional `drive_file`, `drive_line`

The stderr shape is `TBF_XGUARD_TRIP signal=... time_fs=... time_ps=... delta=... file=... line=...` with optional `drive_file=` / `drive_line=`.

`--format llm`:

- No cone and no trip: one `PASS` line, or the existing FAIL block (8–15 lines: failures, `recent:`, `repro:`, `summary:`, padding). Unchanged.
- `causal_cone` with events: a `cone:` section, up to three events, each `basename:line`, signal, `old->new`, `@<time_ps>ps d<delta>`. This replaces the `seed:` / `first_fail_ns:` / `runner:` padding. A FAIL that has only a cone stays within 15 lines.
- `x_guard` tripped: one `x_guard: <signal> @<time_ps>ps d<delta> <basename:line>` line.
- When a cone, a tripped x_guard, or a `counterfactual` object is present, 18 lines is the hard cap so `repro:` and `summary:` stay.
- Optional `counterfactual:` section (same 18-line cap) when the summary carries a counterfactual proof. See [VERIFY.md](../guides/VERIFY.md#tbf-verify-whatif).
- A PASS that carries a cone or a tripped x_guard stays `PASS` and may add those lines. It is not forced to FAIL.

Gate (L4.5): `pytests/test_cone_xguard.py` checks omit, cone render, x_guard render, sidecar attach, preserve-existing, and `parse_xguard_trip`. `pytests/test_tbf_cli_format.py` still bounds the canned FAIL and the live `tb_tbf_core` nvc llm run. No live fork cone bench. Proof level: self-checking unit tests of the renderer (the existing nvc format test is simulation-level).

### Portability contract

`pytests/test_portability_contract.py` runs one short matrix and requires the same VHDL verdict on every simulator that is installed among GHDL, stock NVC, fork NVC, and Questa. A simulator that `have()` does not see is skipped. The test is collected either way. If fewer than two of those four are present, the test skips. Questa is often absent on Linux and present on the Windows pytest / Run-TbfQuesta path; a missing Questa does not fail the gate.

Each `(sim, case)` uses its own `--workdir`. The cases are intended to be identical on all four sims:

- PASS: `tb_tbf_core`, `tb_tbf_trace`, `tb_tbf_blob`
- FAIL: the same three with `-g g_FAIL=1`

The fingerprint is taken from the summary, not from runner-only keys. It compares `failed` (`totals.failures > 0` or a non-zero `tbf` CLI exit), `totals.failures`, `totals.checks`, `totals.passed_tests`, `totals.tests` when that field is present, and `schema_version` (2). FAIL cases also compare the first failure's `test`, `what`, and a fixed prefix of `msg`. `t_ns` is ignored. `wall_ms`, `sim`, `sim_version`, `artifacts`, `repro_cmd`, and `runner` are not compared. PASS requires `failures=0` and CLI exit 0. FAIL requires `failures>=1` and a non-zero CLI exit (`tbf run --sim questa` reports the VHDL fail through the summary and the CLI exit; raw `vsim` exiting 0 is not the verdict).

On success the test prints one line, for example:

```text
PORTABILITY_GATE cases=6 sims=ghdl,nvc,fork identical=6 skipped=questa
```

`sims=` lists the simulators that ran. `skipped=` lists the ones that were not installed.

Gate (L4.6): that line, with `identical` equal to the case count. Proof level: self-checking simulation (identical verdicts on the sims that are present).

### `tbf verify metamorphic`

`tbf verify metamorphic` (N1) compares a baseline universe to perturbed
universes and asserts an invariance law with no golden reference model.
Laws: `dirty-reset`, `clock-skew`, `backpressure`, `generic-sweep`,
`cross-sim`, `rtl-vs-synth`. See [VERIFY.md](../guides/VERIFY.md#tbf-n1-oracle-free-metamorphic-testing).

```bash
tbf verify metamorphic tb_de10_can_rig \
  --sim nvc --law dirty-reset \
  --rig projects/de10_can/tbf/rig_can.yaml \
  --history no_peer_error_passive --flow loopback \
  -g g_DEBOUNCE=10 --format llm
```

