# tbf verify formal

`tbf verify formal` is the canonical command. `tbf formal` is a justified alias of that command. It does not print a deprecation warning.

## `tbf gen psl`

`tbf gen psl rig.yaml` writes VHDL-2008 PSL comments (`-- psl ...`) for the rig monitors. `tbf gen rig rig.yaml --emit-psl` and `tbf riggen rig.yaml --emit-psl` write the same text. Without `--emit-psl`, `tbf gen rig` still writes the VHDL rig. `--check` still validates only when `--emit-psl` is absent.

Each clock used by a property gets one `-- psl default clock is rising_edge(clk);` line. Property names are the monitor names.

| Monitor | PSL |
|---|---|
| `forbid` | `assert always not (cond = '1');` when `cond` is a bare signal name (the `std_logic` overload). A comparison or other expression is wrapped as `not (cond)`. |
| `window` cycles | `assert always (rose(trigger) -> next[min to max] (response = '1'));` |
| `window` time | `t_min_ns` / `t_max_ns` become cycles from that clock's `period_ns` or `period_ps` (`ceil`, at least 1). With no period, the nanosecond bounds stay in a comment and the property uses `next[1 to 1]`. |
| `stable` | `assert always (qualifier = '1' -> stable(sig));` (holds for every cycle the qualifier is high). |
| `quiet_window` | `t_quiet_ns` (or `t_quiet` / `quiet_ns`) becomes N cycles the same way: `assert always (rose(trigger) -> next[1 to N] (stable(sig)));` |

`cycle_time` and `pulse_width` are skipped with a comment. A rig that only has those kinds still exits 0. The VHDL generator also emits `tbf_mon_quiet_window` for `quiet_window`. ghdl `--std=08 -fpsl` is the intended consumer; this command does not run SymbiYosys.

The positional argument is a `.sby` file, a Yosys witness (`.yw`), a `.vcd`, or an sby task directory. It is not a testbench. `--export-sim PATH` is the same kind of path and does not take `--sim` or a bench. When both are set, `--export-sim` wins.

Passing a `.sby` file (or `--run-sby` on a directory that contains one) runs SymbiYosys:

```text
sby -f --yosys "yosys -m ghdl" <file.sby>
```

The `sby` binary is found in this order: `TBF_SBY` (path to the binary), `OSS_CAD_SUITE` (install root; uses `<root>/bin/sby`), `sby` on `PATH`, then `/opt/oss-cad-suite/bin/sby`.

The process working directory stays put. `sby` is started with `cwd` set to the `.sby` file's parent. The default timeout is 120 seconds (`--timeout`), a shallow bound for development. `--depth` is recorded on the JSON result and is not written back into the `.sby` file; the proof uses the depth already in that file. On `FAIL`, the task directory `<stem>_<task>/` is read (`status`, `engine_*/trace.yw` or `trace.vcd`) and a replay is written under `-o/--out` (default `cex-out`): `cex.json`, `cex.script`, `rig.yaml`, and `tb_*_replay.vhd`. A `PASS` proof does not invent a counterexample. An existing trace (`--export-sim` or a `.yw` / `.vcd` / workdir argument) is exported without calling `sby`.

Replay benches report the failing step with `tbf_fail`, so GHDL, NVC, fork NVC, and Questa agree. The generated simulation does not use PSL. `--formal-vhd` supplies PSL comments only so the script can place an `expect` (for example `cmd ovf expect 1 1`). `--dut-entity` names the DUT. Repeatable `--dut-file` lists DUT sources in `rig.yaml`.

`--format human|llm|json` follows the other verify commands. `llm` is at most 15 lines. A failing proof looks like:

```text
formal: FAIL a_ovf_set at step 6
exported: cex-out/cex.script
bench: cex-out/tb_byte_fifo_replay.vhd
```

A passing proof is `formal: PASS <file.sby>`. An export of an existing trace is `formal: exported N cycles -> <script>`.

## Assume cross-check

`--check-assumes FORMAL.vhd` reads PSL `assume` directives from that file and evaluates them on a real trace. It does not run `sby` and does not need a `.sby` file. Pass the trace as `--trace PATH` or as the positional path. `PATH` is a `.vcd`, a `.yw`, an sby task directory, or JSON: `{"steps":[{"i_Rst":"1"}, ...]}` or a bare list of those cycle objects.

A violation is a cycle where the assume is false. The proof is then over-constrained relative to that traffic, and the command exits 1. Human output looks like:

```text
assumes: 1 hold, 0 violate, 0 vacuous, 0 skipped
assume_init_reset: hold
```

`always` means every cycle. Without `always`, the property is checked only at cycle 0. That is the `assume_init_reset` form `init = '1' -> i_Rst = '1'`. `init` is a normal signal. The checker does not invent it; put `init` in the trace. If it is absent, the assume is `skipped`.

An `A -> B` assume (with or without `always`) whose antecedent is never true on the checked cycles is `vacuous`. Vacuity is reported and still exits 0. `--strict-vacuity` makes vacuity exit 1.

A signal that is missing from a checked cycle skips that assume (`skipped`, not a failure). Lookup is the exact name, then one case-insensitive match. Formal names are not aliased onto DUT ports (`ovf` is not `o_Overflow`).

The expression subset is comparisons (`SIG = '0'`, `SIG /= '1'`, `SIG = "bits"`, and `SIG < 8`), `not`, `and`, `or`, parentheses, and `->`. Anything else is `skipped` as unsupported.

When `--check-assumes` is set, that mode owns the command. `--export-sim` is a separate export path.

Exit status for this mode:

- `0` when every assume holds, is vacuous (unless `--strict-vacuity`), or is skipped
- `1` when any assume is violated, or when any assume is vacuous under `--strict-vacuity`
- `2` when the VHDL file or the trace is missing or unreadable

Exit status:

- `0` when sby returns PASS, or when an export has no `failed_assert`
- `1` when a counterexample was exported from a failing proof, or when an existing trace names a failed assertion
- `2` on usage errors, a missing `sby` binary, a timeout, or an sby status other than PASS or FAIL

See [LLM_REFERENCE.md](LLM_REFERENCE.md).

## Done gate

A planted overflow bug drops `r_Overflow <= '1'` on a write while the FIFO is full (the statement becomes `null`). That mutant is not production RTL. SymbiYosys BMC depth 12 with `smtbmc yices` fails property `a_ovf_set` at step 6 in under a second. `tbf formal` auto-exports `cex.script` (a `flow cex` script with `cmd ovf expect`) and `tb_*_replay.vhd` (`g_DEPTH` 4, verdict via `tbf_fail`). `tbf run` of that replay bench against the mutant FAILs under NVC, GHDL, and Questa. The live sby export is covered by `test_byte_fifo_overflow_bug_exports_and_fails_on_nvc_and_ghdl`. A frozen copy of the exported script and bench lives in `pytests/data/byte_fifo_ovf/` so `test_byte_fifo_overflow_fixture_fails_under_sim` can replay the same stimulus on NVC, GHDL, and Questa without sby (the laptop gate has Questa but not sby). The same bench against the good `byte_fifo` PASSes, because overflow is set. Reset in `rig.yaml` is a `pin_drv` so `cmd rst set` in the script drives the counterexample. `sim/formal.sh` runs every `lib/**/formal/*.sby` job (26 listed), one solver at a time. Light jobs are capped at 600 seconds and about 3.5 GiB (`TBF_SBY_MEM_KB`, default 3670016). Unsubstituted templates and the documented `can_cover` capacity limit are skipped and are not failures (`TBF_SBY_RUN_CAPACITY_LIMIT=1` forces `can_cover`). `can_prio` is uncapped by default (1800 s wall). `sim/formal.sh --list` prints those paths and does not call `sby`. The suite `sby` is invoked by path. Its wrapper selects the matching Yosys GHDL plugin for that process. The shell PATH is left alone so `tbf run --sim ghdl` stays on GHDL 5.
