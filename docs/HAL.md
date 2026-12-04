# tbf HAL (`tbf_hal_pkg`)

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
in [TBF_ABI.md](TBF_ABI.md).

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
The rig command is `checkpoint <tag> [dir]` (see [FLOW.md](FLOW.md) and
[L3.md](L3.md)).

## Faults

`tbf_fault_load(spec_json)` is the stuck-at entry. The portable body returns
`TBF_HAL_ERR_CAP` and does not call C. The NVC body calls the `tbf_abi_v1`
symbol `tbf_fault_load` only when `TBF_CAP_FAULT` is set; otherwise it
returns `TBF_HAL_ERR_CAP` without the foreign call. `"*"` or `""` selects
`TBF_FAULT_SPEC` or `TBF_FAULT_CAMPAIGN`, which is what the C function
already does. `tbf fault` drives that path; `tbf mutate` edits VHDL instead.
See [L4.md](L4.md).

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

