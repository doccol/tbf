# Generic profiles and sweeps

`tbf configs` resolves YAML profiles, checks generic names against a VHDL entity, and runs one elaboration per distinct `(sim, generics)` set.

```yaml
profiles:
  fast_sim: { g_CLK_HZ: 1000000, g_TIMEOUT_US: 10 }
  hw_exact: { extends: fast_sim, g_CLK_HZ: 50000000 }
sweep:
  g_A: [1, 2, 3]
  g_B: [false, true]
constraints:
  - "not (g_A == 3 and g_B == true)"
```

`extends` is a profile name or a list. Later profiles overwrite earlier keys. A cycle is an error. `expect_fail: true` on a profile marks a run that must fail (a deliberate `g_FAULT` check).

Constraints are boolean expressions over the generic names: comparisons, `and` / `or` / `not`, `in`, numbers, strings, and booleans. Calls and other syntax are rejected.

YAML is read with PyYAML when it imports. Otherwise a built-in subset handles nested maps, lists, scalars, `#` comments, and inline `[a, b]` / `{k: v}` values.

```bash
tbf configs show profiles.yaml hw_exact
tbf configs sweep profiles.yaml --entity dut.vhd --pairwise --format table
tbf configs run tb_tbf_fifo profiles.yaml --sim nvc --pairwise -j 4
```

`--full` expands the cartesian product. The default sweep is pairwise: a deterministic greedy all-pairs array (`--seed`, default 0). Pairs that no legal assignment can realize are dropped and reported by `pairwise_report`. Each run's key is `sha256(sim + sorted generics)[:12]`. Identical elaborations share one simulator invocation. The command exits 0 only when every row passes, or fails when `expect_fail` said it must.
