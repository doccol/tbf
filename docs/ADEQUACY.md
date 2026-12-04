# tbf verify fault --campaign

`tbf verify fault <tb> --campaign` grades a bench instead of checking one fault. It writes many source mutants of one DUT file, runs every mutant through the normal `tbf run` path on each simulator, and reports a mutation score per bench, the survivors with `file:line`, and (on fork NVC) a map of DUT signals whose corruption no check notices. It is a flag under `verify fault`, not a new command. The MCP tool is `tbf_adequacy` ([MCP.md](MCP.md)).

```bash
tbf verify fault tb_tbf_timer --campaign \
  --with-tb tb_tbf_wb_tasks --dut lib/timer/rtl/timer_ctrl.vhd \
  --sim ghdl --sims ghdl,nvc,fork -j 2
tbf verify fault tb_tbf_fifo_rand --campaign \
  --dut lib/common/rtl/byte_fifo.vhd --sim nvc --ops rel,stuck --budget 20 --min-score 80
```

| Flag | Meaning |
| --- | --- |
| `--dut FILE` | VHDL file to mutate. It must be in each bench's source list (`run.sh` case or `--src`). Default `examples/dut/fault_toy.vhd`. |
| `--with-tb TB` | Another bench that uses the same DUT (repeatable). Scores are per bench, plus a combined score. |
| `--sims a,b` | Simulators to run. Every mutant must get the same verdict and class on all of them. Default: the single `--sim` (or the resolved default simulator); `all` runs every installed reference simulator. |
| `--ops` | Comma list of operators (below). Unknown names exit 2. Default: all. |
| `--budget N` | At most N mutants, sampled round-robin over operators with `--seed`. `0` (default) runs all. |
| `--no-signals` / `--seu K` | Skip the fork signal faults, or add K single-bit upsets per signal at random times. |
| `-j N`, `--timeout S` | Parallel runs (default 1) and the per-run cap in seconds (default 120). |
| `--min-score P` | Exit 1 when any bench/simulator score is below P percent. |

## Operators

Mutants are made from a VHDL token stream, so comments and strings are never edited. Only the architecture statement part is mutated: declarations, port maps and generic maps are skipped.

| Op | Edit |
| --- | --- |
| `rel` | In a condition: `<`↔`<=`, `>`↔`>=`, `=`↔`/=` (not compares against `'0'`/`'1'`). |
| `inv` | In a condition: `x = '1'`↔`x = '0'` (an inverted enable). |
| `rst` | `if rst = '1' then` becomes `if false then` (the reset branch is dropped). |
| `andor` | `and`↔`or`. Inside a chain such as `a and b and c` the two operands are parenthesised, `(a or b) and c`, because mixing `and` with `or` is illegal (LRM 9.1). |
| `const` | A decimal literal ±1 (never range bounds, widths after `,`, or time literals). |
| `case` | Two adjacent `when` choices are swapped (`others` is never moved). |
| `stuck` | In a process, `t <= expr;` becomes `t <= t;` for an architecture signal or an output port (a stuck register). |

## Verdicts and survivor classes

Each run is `KILL` (the bench fails), `SURVIVE` (it passes), `INVALID` (it does not analyse or elaborate, or a signal fault did not bind) or `TIMEOUT`. Two simulator conditions also make a run `INVALID`, in `--campaign` and `--mutate` alike: a refused license (`License checkout has been disallowed` and similar), and a static out-of-range index that Questa only warns about (`vopt-1152`) while GHDL and NVC reject it at analysis. A license refusal is retried three times with a back-off (10 s, 30 s, 60 s) and stays `INVALID` if it never clears; the logs of the refused attempt are moved aside. A Questa Starter license runs one session per machine, so run Questa campaigns with `-j 1` and nothing else using Questa at the same time. The score is `(KILL + TIMEOUT) / (runs that are not INVALID)`.

The campaign adds a passive process `p_tbf_obs` to the DUT copy (baseline and mutants alike). It writes every change of every output port to `tbf_obs.txt` with `std.textio`, so it is plain VHDL-2008 and the file is byte-identical on GHDL, NVC, fork NVC and Questa. A survivor is then:

- `unchecked`: the DUT outputs differ from the clean run but no check failed. This is a missing check.
- `unexercised`: the outputs are identical to the clean run. Either the mutant is equivalent, or the stimulus never propagates it to an output (for example a reset value that equals the initial value). Formal equivalence is not attempted.
- `unknown`: there was no observer output to compare.

## Signal faults (fork only)

On fork NVC with `--tbf-abi` (`TBF_CAP_FAULT`), each DUT output port and architecture signal of type `std_logic`, `std_logic_vector`, `unsigned` or `signed` gets stuck-at-0 and stuck-at-1 on every bit from time 0, through `TBF_FAULT_SPEC` and the bench's `tbf_fault_load("*")` call. Input ports are skipped: they are bench stimulus, and simulators collapse them into the bench's actual net, so a DUT-scoped path does not bind. A signal whose faults all survive is listed as `unobserved`. A fault whose path does not bind (`TBF_FAULT_BIND_ERR`, or no `TBF_FAULT_BIND` line) is `INVALID`, never `SURVIVE`.

The section degrades with a note in the report when no simulator has the capability (GHDL, stock NVC, Questa, a fork without `--tbf-abi`) or when the bench does not call `tbf_fault_load`. Source mutants still run everywhere. `tb_tbf_timer`, `tb_tbf_wb_tasks`, `tb_tbf_fifo_rand` and `tb_tbf_fault_toy` call `tbf_fault_load("*")`; on other simulators it returns `TBF_HAL_ERR_CAP` and does nothing.

## Output and exit status

`<workdir>/campaign.json` (schema `tbf.adequacy/1`) and a self-contained `campaign.html` hold the baselines, every mutant with its edits and per-bench/per-simulator results, `scores`, `by_op`, `combined`, `agreement`, `survivors`, `signals` and `unobserved`. Default workdir is `build/tbf-adequacy/<tb>`. The first output line is the report path, then:

```text
tbf: adequacy report build/tbf-adequacy/tb_tbf_timer/campaign.json
tbf: adequacy tb=tb_tbf_timer sim=nvc score=64/161 (39.8%) survivors=97 unchecked=2 unexercised=95 invalid=1 timeout=0
tbf: adequacy agree=162/162
tbf: adequacy unobserved tb=tb_tbf_timer sim=fork signals=o_PWM1, r_Cap, r_QCnt, ...
```

Exit status is `0`, `1` when any mutant's verdicts disagree across simulators or a score is below `--min-score`, and `2` when no baseline passes or no mutant was generated.

## E1 evaluation (2026-12-01)

Linux: GHDL, stock NVC 1.23.0 and fork NVC 67023c9dc (`+tbf-abi`), `-j 2`. Windows: Questa Starter 2025.2 (`-j 1`, one session per machine) and the Windows fork 67023c9dc (`-j 2`). All runs use the benches with the `o_PWM1` check below.

| DUT / benches | Mutants | Score (`tb_tbf_timer` / `tb_tbf_wb_tasks`) | Per-mutant agreement | Wall time |
| --- | --- | --- | --- | --- |
| `timer_ctrl` / `tb_tbf_timer`, `tb_tbf_wb_tasks` | 162 (1 INVALID: `r_IR(1)` → `r_IR(2)` is out of range) | 66/161 (41.0%) / 36/161 (22.4%) on every simulator | 162/162 on GHDL, NVC, fork (Linux and Windows) and Questa | box 125 s (972 runs plus 112 signal faults); Windows fork 393 s; Questa 65 min |
| `byte_fifo` / `tb_tbf_fifo_rand` | 46 | 38/46 (82.6%) on every simulator | 46/46 on all five | box 17 s; Windows fork 50 s; Questa 8 min |

Signal faults (fork only) are identical on Linux and Windows: `tb_tbf_timer` kills 36/56, `tb_tbf_wb_tasks` 22/56, `tb_tbf_fifo_rand` 12/16. Findings:

- Survivors pointed at a real missing check. `inv001` and `andor002` on `o_PWM1` survived `tb_tbf_timer` as `unchecked` (`o_PWM1` went high at 305 ns while PWM1 was disabled). The bench now checks `o_PWM1` in `register_rw`; both mutants are killed on all simulators, the clean RTL still passes, and `o_PWM1` left the unobserved list (score 64/161 before, 66/161 after).
- The unobserved map shows that `tb_tbf_timer` never drives capture or quadrature inputs (`r_Cap`, `r_QCnt`, `r_QA*`, `r_QB*`), that `tb_tbf_wb_tasks` never looks at PWM, capture or QDEC, and that `tb_tbf_fifo_rand` never checks `o_Level`. The 8 `unchecked` survivors of `tb_tbf_wb_tasks` change `o_IRQ`, `o_Ack` timing or read data without failing a check; `tb_tbf_timer` kills 5 of them, and `stuck008`, `stuck015` and `andor020` survive both benches (they are `unexercised` in `tb_tbf_timer`).
- All 8 `byte_fifo` survivors are `unexercised`: the single power-on reset hits registers that already hold their reset values.
- A first prototype flipped one `and` in a chain. GHDL and Questa reject the result (`vcom-1627`), while stock NVC 1.23.0 and fork 67023c9dc accept mixed `and`/`or` without parentheses, so 10 verdicts split. The operator now parenthesises; the NVC leniency is a portability hazard for any RTL that only ever sees NVC.
- A first Questa run at `-j 2` agreed on only 139/162 timer mutants: 35 Questa runs were refused a license while another Questa session ran, and the refusal counted as `KILL`. Questa also only warned (`vopt-1152`) about `r_IR(2)` and ran it. Both now count as `INVALID` (see above), and the rerun agrees on every mutant.

A follow-up (2026-12-01, after all five ideas landed on main) added the
missing checks for the three mutants that had still survived both timer
benches: `stuck008` (reset did not clear `r_Count`), `stuck015` (reset
did not clear `r_IR`, so writing IE raised `o_IRQ` immediately) and
`andor020` (the Wishbone qualifier `i_Cyc and i_Stb` became `or`, so the
timer Acked CYC-only RAM cycles). `tb_tbf_timer` is now 24 checks,
`tb_tbf_wb_tasks` 25. A mid-run reset with COUNT already non-zero and IR
still set, plus an explicit CYC-without-STB / STB-without-CYC probe and
a `w_Tim_Ack` guard on RAM cycles, kills all three on both benches.
Box rerun (GHDL, NVC, fork, `-j 2`): `tb_tbf_timer` 69/161 (42.9%),
`tb_tbf_wb_tasks` 42/161 (26.1%), agreement 162/162, 170 s. The timer
bench has no remaining `unchecked` survivors. `const010` and `rel005`
are still `unchecked` on `tb_tbf_wb_tasks` only.
