# tbf verify whatif

`tbf verify whatif` is the canonical command. `tbf whatif` is a justified alias of that command. It does not print a deprecation warning.

The command reads `causal_cone` from `--summary` or from `<workdir>/tbf_summary.json`. Repeatable `--signal` adds suspects after the cone order. It tries `sa0` and `sa1`. `hold` in `--kinds` is mapped onto `sa0` or `sa1` from the cone value for that signal. The default window is `--window-ns 1000`.

On `fork`, a search uses `TBF_CAP_FAULT` and elab-cached reruns. Without that capability, `--dut` enables the source-mutation fallback. The run writes a `counterfactual` object into `<workdir>/tbf_summary.json`. `--format llm` prints a `counterfactual:` block, for example:

```text
PROVEN TRIGGER: forcing en=1 @40ns flips FAIL->PASS
```

Optional `--script` exports `<workdir>/shrunk.script` through `tbf shrink`.

Exit status:

- `0` when a single-signal force is proven
- `1` when a search ran and no trigger flipped FAIL to PASS
- `2` when there are no suspects (`mode` is `none`), or when the search raises `ValueError` (`tbf: whatif: ...` on stderr)

Windows, stock NVC, GHDL, and Questa degrade to elab-cached reruns or the mutate fallback. Soak-and-replay with waves is [REWIND.md](REWIND.md) (`tbf verify rewind`, alias `tbf rewind`), not this command.

See also [L4.md](L4.md) and [LLM_REFERENCE.md](LLM_REFERENCE.md).

Path matching is suffix and case-insensitive. A short DUT port name such as `en` can bind the wrong net. Prefer the testbench driver, for example `w_En`.

The N3 done gate covers two stuck-enable seeds. After an elab-cache warmup on the Linux fork, `tbf verify whatif` isolates `w_En` `sa1` in under 1 s for:

- a mutant of `examples/tb_tbf_fault_toy.vhd` that never raises `w_En`
- `examples/tb_tbf_rle_whatif.vhd` with `g_STUCK=1` around `udp_cap_rle`

Interventions run in-process (`python -m tbf` is not respawned per child). On Windows, the same isolation is required, but four cached fork launches are each about 0.3 s of nvc, so the wall-clock budget is 5 s rather than 1 s.

`--script` writes `<workdir>/shrunk.script` through `tbf shrink`. That portable script is expected to FAIL identically on GHDL and Questa (`tb_tbf_rig` plus `examples/rig_guard_fail.script` is the checked export).
