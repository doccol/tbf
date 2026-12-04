# LRM conformance pack

The tbf invariant says GHDL, stock NVC, fork NVC and Questa give identical
verdicts. The conformance pack checks the VHDL-2008 language features tbf
benches lean on, against expected values computed in pure Python (never
taken from a simulator). It is also the qualification bench for a new or
upgraded simulator, such as the optional `forkline` candidate.

## What is in it

Four generated, self-checking benches in `examples/` (plain
VHDL-2008, `std` and `ieee` only, no `library tbf`):

| Bench | Cases | Covers |
|---|---|---|
| `tb_tbf_lrm_shift` | 86 | `sll srl sla sra rol ror` on `bit_vector` (`downto` and `to`), `unsigned`, `signed`, and `sll srl rol ror` on `std_logic_vector`; counts 3, -2 and 9 (past the length); two signal-path cases |
| `tb_tbf_lrm_image` | 26 | `'image` of enums (mixed-case declarations), `character`, `boolean`, `bit`, `std_logic`, `integer`; `'value`; `'succ 'pred 'pos 'val 'leftof 'rightof 'high 'low`; `to_string` |
| `tb_tbf_lrm_textio` | 26 | `hwrite`/`owrite` (padding, X/Z/U nibbles, 72 bits, case), `to_hstring`/`to_ostring`/`to_string`, and `write` with `justified`, `field`, `digits` and a time `unit` |
| `tb_tbf_lrm_trap` | 10 legal + 20 traps | `g_CASE=0` runs 10 legal operations. `g_CASE=1..10` run one illegal operation each (array index on a variable and a signal, `natural` underflow, length mismatch, divide and mod by zero, `'succ` past the last value, `'pred` before the first, `'val` out of range, subtype range). `g_CASE=11..20` repeat them in report-only processes (no textio), the shape a simulator's fast path may take |

Each table case runs in its own process at its own time slot (`<index+1> ns`),
so an unsupported construct kills only its own case and the output order is
the same on every simulator. Each case prints
`TBF EVT t_ns=<n> src=lrm kind=<case id> val=<value>` (spaces as `~`) and
`LRM CASE <id> PASS|FAIL`. The bench writes `tbf_summary.json` and calls
`std.env.finish(1)` on any failure. A trap case passes when the simulator
stops at the illegal operation: `LRM BEFORE <name>` is printed and
`LRM AFTER <name>` is not.

`python -m tbf.lrm_pack` regenerates the benches from the Python oracle in
`py/tbf/lrm_pack.py` (`gen`), checks the committed files are current
(`check`), and runs the pack (`run`):

```bash
# no --sims: the single default simulator (TBF_SIM, .tbf.yaml, questa -> nvc fallback)
# --sims all: every installed reference simulator (plus forkline when found)
python -m tbf.lrm_pack check
python -m tbf.lrm_pack run --sims ghdl,nvc,fork --json build-pack.json
FORKLINE=/path/to/forkline python -m tbf.lrm_pack run --sims ghdl,forkline
```

`run` exits 0 only when every selected simulator passes every
case, traps every trap case, and all reference simulators print identical
values. Candidate simulators (`forkline`) never change the exit code; their
red cases are listed as `candidate forkline RED <ref> <case> got=... exp=...`,
grouped by the forkline re-review finding they belong to (`C1` shifts, `C2`
runtime checks, `N1` `hwrite`/`owrite`, `N2` `write` justification, `N3`
`'image`; `NEW` marks cases that no review finding covers), followed by
`first divergence: <case>`. When a candidate stops part way, the runner
records that case as `abort` and reruns from the next case with `g_FIRST`.

A node-locked Questa license allows one session per machine. When `vsim`
reports that the license is busy, the runner waits and retries the same
run (5 s, doubling to 60 s, for up to `TBF_LICENSE_WAIT_S` seconds, default
1800) instead of recording a verdict. `questa/Run-TbfQuesta.bat` does the
same for every case (up to 180 retries, 10 s apart).

## Where it runs

- `run_all.sh` runs the four benches as passing benches and the 20 trap cases.
- `questa/Run-TbfQuesta.bat` compiles and runs them; trap cases use kind
  `trap` and write `lrm_after.txt` (must be empty).
- `pytests/test_lrm_pack.py` checks the oracle against hand-computed values,
  that the committed benches match the generator, the run_all/bat wiring,
  and runs the whole pack on every installed reference simulator
  (`questa` included when `vsim` is found, as in the bat's pytest step).
- `tbf verify metamorphic --law cross-sim --tb tb_tbf_lrm_shift --sims ghdl,forkline`
  names the first divergent case in the event stream (see `METAMORPHIC.md`).

## Implementation-defined behaviour left out

`real'image`, `time'image` and other values the LRM leaves to the
implementation are not in the pack.

Integer overflow (`integer'high + 1`) is also left out. The LRM makes it an
error, and GHDL and both NVC builds stop there, but Questa 2025.2 wraps the
result to `integer'low` at run time with no diagnostic (`vcom
-intoverflowcheck` only checks at compile time). It cannot give the same
verdict on all four reference simulators.

`write(l, <boolean>)` is left out for the same reason: Questa 2025.2 writes
`TRUE`/`FALSE`, GHDL and NVC write `true`/`false` (`boolean'image` and
`to_string` are lowercase on all four and stay in the pack).
