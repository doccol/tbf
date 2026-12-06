# Coming from VUnit

Bring an existing VUnit bench across without rewriting the VHDL or running Python `vunit`.
The `vunit_lib` shim and the optional OSVVM adapter sit under `adapters/` and are not part of library `tbf`.

The packages under `adapters/` are not part of the tbf core. Nothing in
`src` names `osvvm` or `vunit_lib`, and `run.sh` does not compile this
directory. `run_all.sh` runs the adapter pytest after the VHDL matrix (see `run_all.sh`). A bench that does not use the adapters builds and runs with the
core sources alone. The Questa bat compiles OSVVM only when `TBF_OSVVM_DIR`
or the install's `osvvm` folder is present ([QUESTA.md](../simulators/QUESTA.md)).

Analyse an adapter into library `tbf` only after its foreign library is on the
path (`osvvm` or `vunit_lib`). Questa 2025.2 is the portability target: VHDL-2008,
no VHDL-2019, no simulator-only extensions.

## OSVVM (`tbf_osvvm_pkg`)

`tbf_osvvm_cov_to_tbf(cov, name)` reads a `CovPType` model. Each count-bin with
`AtLeast > 0` becomes one coverage-v2 bin (`tbf_cp_bin` / `tbf_cp_sample` in
`tbf_rand_pkg`). A bin is hit when `Count >= AtLeast`. The first call publishes
the usual `coverage` array on `tbf_summary.json` (`docs/guides/RAND.md`).

`tbf_osvvm_alerts_to_tbf` is one `check_eq` of `GetAlertCount` against 0. A
non-zero count is a normal TBF FAIL line (`what` defaults to `osvvm_alerts`).
The default OSVVM `ERROR` stop count does not end the run, so tbf still records
the check. Raise the alert with `Alert` after `SetAlertStopCount` if you use
`FAILURE`.

`adapters/examples/tb_tbf_osvvm.vhd` covers three bins and checks alerts.
`g_FAIL=1` calls `Alert` so the run fails.

When `tbf run` detects `library osvvm;` in resolved sources, `tbf` automatically locates OSVVM (via `TBF_OSVVM_DIR`, `.tbf.yaml` `osvvm_dir:`, installed `vunit/vhdl/osvvm`, or sibling checkout) and compiles/caches library `osvvm` for NVC/GHDL/fork. If OSVVM sources ship inside the VUnit package (`vunit/vhdl/osvvm/`), compile order skips `*2019*` files, `AlertLogPkg_body_BVUL.vhd`, and `VendorCovApiPkg_Aldec.vhd` on GHDL and NVC. A minimal order that reaches `CoveragePkg` is: `NamePkg`, `OsvvmGlobalPkg`, `TranscriptPkg`, `TextUtilPkg`, `VendorCovApiPkg`, `ResolutionPkg`, `MessageListPkg`, `AlertLogPkg`, `NameStorePkg`, `SortListPkg_int`, `RandomBasePkg`, `RandomProcedurePkg`, `RandomPkg`, `CoveragePkg`.

## VUnit (`tbf_vunit_pkg`)

`tbf_vunit_init(suite)` calls `tbf_init` with `stop_on_fail => false` so a tbf
mismatch does not call `std.env.finish` before VUnit records the test.
`tbf_vunit_test` copies `running_test_case` (else `active_test_case`) into
`tbf_test`. `tbf_vunit_finish` calls VUnit `check(tbf_failures = 0)`. Call it
before `test_runner_cleanup`. Do not call `tbf_finish` in that path: `tbf_finish`
ends the simulation and VUnit never writes its result file.

`adapters/examples/tb_tbf_vunit.vhd` has tests `pass` and `fail`. The script is
`adapters/run_vunit.py` (NVC via `VUNIT_SIMULATOR=nvc`).

## VUnit compatibility shim (`vunit_lib`)

`adapters/vunit_compat/` is the reverse of `tbf_vunit_pkg`. It is library
`vunit_lib`, pure VHDL-2008, and it does not call Python `vunit`. A bench
writes the usual two lines:

```vhdl
library vunit_lib;
context vunit_lib.vunit_context;
```

`vunit_context` makes `runner`, `test_runner_setup`, `test_runner_cleanup`,
`test_runner_watchdog`, `output_path`, `tb_path`, `active_python_runner`,
`test_suite`, `run`, `check`, and `check_equal` visible. `tbf` automatically
injects `runner_cfg` (`tb path`, `output path`, `active python runner`) and
`tb_path` generics when declared by the entity. `test_runner_setup` calls
`tbf_init` with `allow_no_checks => true`; `test_runner_watchdog` tracks the
timeout budget per active `run()` branch. `while test_suite` walks
every `run("name")` in the loop, including an `if` / `elsif` chain.
`run("name")` calls `tbf_run`, which calls `tbf_test` when the name matches
the `tbf_run.cfg` filter, so `tbf run <tb>::<name>` runs that branch and
`--list-tests` lists every name. A bench that never calls `run` still records
one test, `main`, from `test_runner_cleanup`. Cleanup calls `tbf_finish`,
which writes `tbf_summary.json` and `std.env.finish`. Cleanup before setup is
a `TBF FAIL`.

`check(expr, msg)` calls `check_true` (boolean) or `check_eq` against `'1'`
(`std_logic`). `check_equal(got, expected, msg)` calls `check_eq` for integer
and `std_logic_vector`, and for the other `check_eq` shapes (`unsigned`,
`signed`, `std_logic`, `boolean`, `string`, `time`). A mismatch prints a
`TBF FAIL` line. `tbf_finish` writes `tbf_summary.json` and exits non-zero
when `failures >= 1`. That finish runs immediately when `stop_on_fail` is set,
and from `test_runner_cleanup` otherwise.

`tbf run --src` analyses every file into `work` except sources whose path has
a `vunit_compat` directory: those are analysed into library `vunit_lib`.
`check_pkg` is `check_pkg.vhd`. `logging_pkg` is `logging_pkg.vhd`. Package
`run_pkg` and context `vunit_context` share `vunit_context.vhd`. Packages are
analysed before the context, so pass `logging_pkg.vhd` before
`vunit_context.vhd`. `--src` takes one file per flag. There is no `work`
alias. `runner_cfg` defaults to
`""` on `tb_vunit_compat_min` so the bench elaborates without a Python runner.

`tb_vunit_compat_min` has tests `pass` and `fail`. `pass` calls `check` and
`check_equal` (integer and `std_logic_vector`). `fail` is a deliberate
`check_equal` mismatch. `::pass` runs the passing branch only. The bench with
no filter runs both and fails.

```bash
tbf run tb_vunit_compat_min::pass --sim nvc \
  --src adapters/vunit_compat/check_pkg.vhd \
  --src adapters/vunit_compat/logging_pkg.vhd \
  --src adapters/vunit_compat/queue_pkg.vhd \
  --src adapters/vunit_compat/integer_array_pkg.vhd \
  --src adapters/vunit_compat/vunit_context.vhd \
  --src adapters/examples/tb_vunit_compat_min.vhd
tbf run tb_vunit_compat_min --list-tests --sim ghdl \
  --src adapters/vunit_compat/check_pkg.vhd \
  --src adapters/vunit_compat/logging_pkg.vhd \
  --src adapters/vunit_compat/queue_pkg.vhd \
  --src adapters/vunit_compat/integer_array_pkg.vhd \
  --src adapters/vunit_compat/vunit_context.vhd \
  --src adapters/examples/tb_vunit_compat_min.vhd
python -m pytest pytests/test_vunit_compat.py -k check_equal
```

The same `::pass` command with `--sim ghdl` is the other Linux check. Questa
is the laptop bat (`questa/Run-TbfQuesta.bat`); this shim is not on that list.

## probe

`adapters/tbf_probe_pkg.vhd` provides optional lightweight marker procedures
(`tbf_probe_mark`, `tbf_probe_dump_on_fail`) that emit `TBF PROBE MARK` /
`TBF PROBE SIGNAL` log lines with no `probe` library dependency. The probe tree
itself exposes the foreign VHDL API (`probe_pkg`: force, deposit, expect) for
designs that already link library `probe`. Probe reads `tbf_summary.json` and
waveforms (`probe run-nvc`, `probe triage`) even without a tbf package.
