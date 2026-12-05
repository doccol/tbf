# tbf on Questa (Altera Starter FPGA Edition, Windows)

## Locating Questa

Both the `tbf` CLI and `questa/Run-TbfQuesta.bat` find Questa the same way:

1. `QUESTA_DIR`: the folder that contains `vsim.exe` (for example
   `C:\Users\<you>\altera_lite\questa_fse\win64`). The bat also accepts the
   legacy name `QDIR`.
2. Otherwise `vsim` on `PATH`.

There is no machine-specific default path. The license environment
(`SALT_LICENSE_SERVER`) belongs to your Questa install; the bat only sets it for
its own process when it is unset, and never edits it. Check detection with
`tbf env sims`.

```powershell
$env:QUESTA_DIR = "C:\Users\<you>\altera_lite\questa_fse\win64"
tbf run tb_tbf_core --sim questa
```

## Proven matrix

The bat compiles library `tbf` from `src/manifest.txt` (portable HAL
body) and then follows the current self-checking list (see `run_all.sh` for
the exact generics). Each bench has a passing run and at least one
deliberate-failure generic that must print a `TBF FAIL` line:

`tb_tbf_core`, `tb_tbf_queue`, `tb_tbf_wb`, `tb_tbf_vec`, `tb_tbf_tbv2`,
`tb_tbf_timer`, `tb_tbf_fifo`, `tb_tbf_rand`, `tb_tbf_fifo_rand`,
`tb_tbf_tasks`, `tb_tbf_wb_tasks`, `tb_tbf_tasks_stress`, `tb_tbf_task_attr`,
`tb_tbf_task_scan`, `tb_tbf_time`, `tb_tbf_trace`, `tb_tbf_finish_rules`,
`tb_tbf_axis`, `tb_tbf_sb`, `tb_tbf_cov`, `tb_tbf_uart`, `tb_tbf_spi`,
`tb_tbf_i2c`.

`tb_tbf_tbv2` reads TBV2 files (i8, i16, i32 frames, f64) through
`tbf_binio_pkg`. Questa `REAL` is ±1e308. `f_unpack_f64` clamps a finite
binary64 pattern above that magnitude to ±`real'high`, and `tbf_bv_check_f64`
compares those samples with the clamped value. The regression is the `clamp`
test in `tb_tbf_tbv2`. GHDL and NVC hold the full binary64 range, so the same
test does not clamp there.

Proven numbers, Questa 2025.2. The historical laptop phases are below. Detail
is in the run log named PROGRESS, outside this repo:

- Phase 3: 38/38 verdicts as intended, CLI 5/5.
- Phase 4, adapters skipped because the laptop had no OSVVM tree: 59/59 verdicts.
- Phase 4 with OSVVM (`TBF_OSVVM_DIR` pointing at the OSVVM sources shipped in
  the VUnit package): the 14 OSVVM files and the adapter compile with 0 errors,
  and all 61 of 61 verdicts are as intended (the two extra are `tb_tbf_osvvm`
  pass and fail). CLI 5/5, pytest 124 passed and 16 skipped (no nvc, GHDL or
  fork on the laptop).
- Phase 5 (event log, monitors, endpoints, rig), with OSVVM: 95 of 95 verdicts as
  intended, 0 compile failures, CLI 5/5, pytest 201 passed and 31 skipped
  (no nvc, GHDL or fork on the laptop; two test-only bounds were fixed, see
  PROGRESS). The `de10_can` system proof (`docs/guides/hardware/FLOW.md`) runs on GHDL, nvc
  and fork nvc through `tbf_flow`, not on Questa.

`pytests/test_questa_bat.py` keeps the bat's package list, testbench list and
deliberate-fail cases in step with `src/` and `run_all.sh`.

The Python co-sim part of the bat uses file mode. Named pipes (`WinPipeTransport`
in `py/tbf_cosim/server.py`) are the Windows `fifo` transport for GHDL, stock
NVC and the fork. Questa stays on file mode. `set TBF_PY_ONLY=1` runs only that
Python part. The `tbf` CLI (`tbf run --sim questa`) works on Windows too; the
bat is the release gate and does not call it. Optional OSVVM: `set TBF_OSVVM_DIR=<folder with OSVVM
sources, e.g. vunit\vhdl\osvvm>`. If that variable is unset, the bat uses the
Questa install's `osvvm` folder when one is present, otherwise it skips and
`summary.txt` records `adapters=skipped`.

First run on 2026-11-28 (CET) against the prototype tip `ac99d03`: 12 of 12 as
intended, no VHDL changes. `vcom -2008` of every tbf package then present, both
DUT files and all six testbenches gave 0 errors and 0 warnings.

| Testbench | Passing run | Deliberate-fail run |
|---|---|---|
| `tb_tbf_core` | PASS, 18 checks | `TBF FAIL ...deliberate_fail @ 120 ns  demo_byte: expected 0xa4 (164), got 0xa5 (165) [bits differing: 0]` |
| `tb_tbf_queue` | PASS, 24 checks | `...scoreboard_mismatch @ 0 ns  main:byte: expected 0x04 (4), got 0x05 (5) [bits differing: 0]` |
| `tb_tbf_wb` | PASS, 5 checks | `...ack_timeout @ 95 ns  check: wb ack timeout at addr 0x00000000` |
| `tb_tbf_vec` | PASS, 190 checks (FIR/DFT/sine/LFSR goldens, binary round trip, 65536-word copy) | `...golden @ 0 ns  fir[10]: expected 1581, got 1580` |
| `tb_tbf_timer` | PASS, 24 checks | `...pwm_duty @ 1026 ns  o_PWM0 high clocks per period: expected 4, got 3` |
| `tb_tbf_fifo` | PASS, 202 checks | `...stream @ 955 ns  fifo:fifo read data: expected 0x25 (37), got 0x24 (36) [bits differing: 0]` |

The failure text matches GHDL and NVC. Questa adds a second line
`Time: ... Iteration: 0  Instance: /tb_...`. `tbf_summary.json` has the same
shape. The FIFO fault shows at 955 ns here and 965 ns on NVC/GHDL (same
expected/actual; the 37th item is sampled one cycle earlier). Later per-bench
check counts are not repeated here.

## How to run the bat

From the repo root (standalone) or as `lib\tbf\questa\Run-TbfQuesta.bat` in a
host checkout; the bat detects the layout from its own location:

```bat
questa\Run-TbfQuesta.bat
```

It exits non-zero when any verdict differs from the intended one, so it can be
used as a release gate.

It writes only under `<repo>\build\questa` (an old one is moved aside, never
deleted). `set TBF_PY_ONLY=1` first runs only the Python co-sim part. Results:
`build\questa\results\summary.txt`, `matrix.csv`, one folder per case with
`transcript.log`, `stdout.txt` and `tbf_summary.json`, plus `results.zip`.

## Setup rules that matter

- **`vmap -c` in a clean work dir.** The script and `QuestaSim.compile` run
  `vmap -c` first, which copies the vendor `modelsim.ini` into the work dir, so
  the following `vmap tbf ...` / `vmap work ...` edit a local ini instead of
  failing or touching the install. The Python side skips `vmap -c` when the
  work dir already has a `modelsim.ini`. Do not pass `-modelsimini`: Questa
  2025.2 has wrapped that path in braces and failed with vsim-7.
- **Quote generics in cmd.exe.** cmd treats an unquoted `=` as a separator:
  `-gg_FAIL=1` became a stray `1` and vsim looked for `work.1` ("Error loading
  design"). The bat quotes every generic (`"-gg_FAIL=1"`). The Python side uses
  `Popen` with a list and passes them unquoted.
- **Judge from the summary, not the exit code.** `std.env.finish(1)` ends the
  run under `-onfinish exit`, but vsim's process exit code stays 0. Use the
  `TBF SUMMARY` / `TBF RESULT` line or `tbf_summary.json`, never `%ERRORLEVEL%`.

## Questa behaviour to remember

- String generics (`g_DATA_DIR`) work with forward slashes.
- `file of character` binary IO, `integer_vector` / `real_vector`, protected
  types, a shared protected variable in `tbf_pkg`, the concurrent
  `tbf_watchdog`, and records as Wishbone buses all compile and run cleanly.
- A pure function result that is only assigned (`sink := f_slv_of(...)`) was
  removed by the optimiser; keep side-effecting helpers as procedures.
- Generic packages (the typed queue, still spec-only) have not been run on
  Questa; the core avoids them.
- No SystemVerilog `randomize` / `randcase`: Questa Altera Starter has no
  `svverification` license. Constrained random stays VHDL-only
  (`tbf_rand_pkg`, optionally OSVVM).
- VHDL-2019 is not portable across Questa Starter, GHDL and NVC; tbf stays on
  VHDL-2008.
- Command-line `vsim` prefixes transcript and stdout lines with `# `.
  `tbf_flow.runner.parse_run` strips that prefix, and the runners also
  read `transcript.log` in the work dir when stdout has no `TBF EVT` /
  `TBF FLOW` lines, so those lines still parse. They do not concatenate
  stdout with the transcript when both already have the same records:
  that doubled the Questa event stream (exact 2x counts) and failed the
  cross-sim law. Without the prefix strip, cross-sim saw empty Questa
  streams (PASS with 0 events) and flow universes came back `ERROR`
  (`NOT_RUN`).

## Default simulator and the one-session license

Questa is tbf's default simulator (`--sim`, `TBF_SIM`, `.tbf.yaml`; see
[CLI.md](../reference/CLI.md#default-simulator)). Questa Starter allows one `vsim` session at a time, so tbf runs
`--seeds`, `configs run`, `--suite` and campaigns on Questa at `-j1` on Windows
(`TBF_QUESTA_SINGLE=1` forces that elsewhere, `0` lifts it). Do not run two
Questa jobs side by side by hand either; a result that shows
`License checkout has been disallowed` is invalid and must be rerun.

## Known transient

`pytests/test_bisect.py::test_rel_src_bisect[questa]` failed once on Windows
with `git checkout --detach ...: fatal: update_ref failed for ref 'HEAD':
couldn't set 'HEAD'` during a full run. It passed in the next phase of the
same gate, in the host gate, and 3 of 3 isolated reruns, so it is a transient
git/filesystem lock on the throwaway worktree, not a bisect bug. If it recurs,
rerun the test alone before treating it as a regression.
