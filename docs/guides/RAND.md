# tbf_rand_pkg

Constrained random for plain VHDL-2008. The package is part of the tbf core (`src/tbf_rand_pkg.vhd`).
It does not call `ieee.math_real.uniform`.

An optional `tbf_osvvm_pkg` adapter is shipped under `adapters/` and documented in [FROM_VUNIT.md](../start/FROM_VUNIT.md). It is not part of `run.sh`. Coverage v2 (below) is integer-only.

## Generator

`t_tbf_rand` is a combined Lehmer generator (L'Ecuyer 1988): two Schrage steps, integer only.
The same seed produces the same stream on GHDL, NVC and Questa. It is not cryptographic.
The period is about 2**61.

`tbf_init` stores the suite seed (default 1). That integer is:

- `seed=` on the `TBF SUMMARY` line
- `seed=` and `test_seed=` on every `TBF FAIL` line
- `"seed"` at the top of `tbf_summary.json`, and `"test_seed"` on each `tests[]` row

`test_seed` is a portable mix of the suite seed and the current test name. The same pair always
yields the same integer. No test is open: `tbf_test_seed` returns the suite seed.

To reproduce a failure, read `seed` and `test_seed` from the fail line or the JSON file and pass
the suite seed back in:

```bash
./run.sh ghdl tb_tbf_rand g_SEED=1
./run.sh ghdl tb_tbf_fifo_rand g_SEED=42
```

```vhdl
tbf_init("tb_demo", seed => 42);   -- or tbf_set_seed(42) later
tbf_test("stream");
r.seed_from_test;                  -- seed(tbf_test_seed); last_seed returns that value
-- r.seed_from_suite;              -- seed(tbf_seed)
```

`last_seed` is the integer last passed to `seed`. It is 1 before any `seed` call.

## API

```vhdl
shared variable r  : t_tbf_rand;
shared variable rc : t_tbf_randc;
shared variable cv : t_tbf_cov;
```

A process-local variable is enough when only one process draws from it.

| Call | Result |
|---|---|
| `r.seed(s)` | Reseed. Eight warm-up draws are discarded. The bit buffer for `rand_slv` is cleared. |
| `r.next31` | Uniform integer in `0 .. 2**31-2` (0 .. 2147483561). |
| `r.uniform(lo, hi)` | Unbiased integer in `lo .. hi` inclusive. `hi - lo` must be below `2**31-1`. |
| `r.chance(p)` | True with about `p` percent (`uniform(0, 99) < p`). |
| `r.weighted(w)` | Index into `w`, probability proportional to the weight. `w` is a `t_tbf_int_vec`. |
| `r.uniform_excl(lo, hi, excl)` | Uniform in the range, skipping the listed values. |
| `r.normal(mean, sigma)` | Box-Muller normal, `real`. |
| `r.exponential(mean)` | Exponential, `real`. |
| `r.draws` | Count of `next31` calls since the last `seed` (warm-up is not counted). |
| `r.rand_slv(width)` | `std_logic_vector`. LSB first, 31 bits per `next31` draw. |
| `r.rand_unsigned(width)` | `unsigned(rand_slv(width))`. |
| `r.rand_signed(width)` | `signed(rand_slv(width))`. |
| `r.uniform(lo, hi)` | Same length `unsigned`, `signed`, or `std_logic_vector` (treated as unsigned). Inclusive. |
| `rc.init(lo, hi, s)` | Cyclic permutation of `lo .. hi`. `hi - lo < 1048576`. |
| `rc.next_value` | Next value in the cycle. The cycle refills in a new order. |
| `rc.cycles` | How many cycles have been started. |
| `cv.add_bin(lo, hi, atleast)` | One bin. Default `atleast` is 1. At most 256 bins. |
| `cv.hit(v)` | Count `v` in every bin that contains it. |
| `cv.pick_uncovered(rnd)` | A value inside a bin that is still short of `atleast`. |
| `cv.all_covered` / `cv.percent` | Closure. `percent` is covered bins over bin count. |

Vector `uniform` uses the integer generator when the length is 30 or less, or when an unsigned
span `hi - lo` fits in 30 bits. Wider ranges use rejection.

## Example

```vhdl
r.seed_from_test;

v := r.uniform(0, 255);
if r.chance(20) then
  v := r.uniform_excl(0, 15, (3, 5, 7));
end if;
k := r.weighted((60, 40));                 -- 0 write, 1 idle
x := r.normal(10.0, 2.0);
e := r.exponential(4.0);

-- rejection is the constraint solver
loop
  v := r.uniform(0, 99);
  exit when (v mod 2 = 0) and (v mod 3 /= 0);
end loop;

b := r.rand_slv(8);
u := r.uniform(to_unsigned(2, 8), to_unsigned(9, 8));

rc.init(0, 15, tbf_test_seed);
v := rc.next_value;                        -- each of 0..15 once per cycle

cv.add_bin(0, 63, 1);
cv.add_bin(64, 127, 1);
if not cv.all_covered then
  v := cv.pick_uncovered(r.next31);
  cv.hit(v);
end if;
```

`examples/tb_tbf_rand.vhd` locks the integer stream to `data/golden_randsig.txt` and checks the
vector helpers. `examples/tb_tbf_fifo_rand.vhd` drives `byte_fifo` with a weighted write/read pair,
a scoreboard, and four data bins closed by `pick_uncovered`.

```bash
./run.sh ghdl tb_tbf_rand
./run.sh ghdl tb_tbf_rand g_FAIL=1
./run.sh ghdl tb_tbf_fifo_rand
./run.sh ghdl tb_tbf_fifo_rand g_FAULT=1
```

`g_FAIL=1` on `tb_tbf_rand` fails the uniform bound. `g_FAULT=1` on the FIFO example expects
`byte+1` for the 37th push, so the log contains `TBF FAIL tb_tbf_fifo_rand.stream`, `seed=42`
(the default `g_SEED`), and `fifo`.

## Coverage v2

Named coverpoints and one 2D cross sit beside `t_tbf_cov`. Bins are integer ranges. The first matching
range wins, so overlapping ranges count once. Add every bin before `tbf_cx_def`. A cross bin is one
pair of bin indices (the product). `tbf_cx_ignore` drops a pair from that product: it is not a bin and
a sample of that pair does not count. At most 8 coverpoints, 32 bins each, 4 crosses, and 256 cross
cells.

`tbf_cov_sample` hits both coverpoints and every cross of that pair (either argument order).
`tbf_cp_sample` hits one coverpoint and does not update a cross. Closure is covered bins over bins.
`tbf_cov_pct` is that ratio as an integer percent (100 when there are no bins). `tbf_cov_bins` and
`tbf_cov_hit` are the two counts.

`tbf_cov_goal(name, pct)` is opt-in. `tbf_cov_check` runs `check_true` for each name that has a goal.
The check name is the coverpoint or cross name, so a miss prints `TBF FAIL <suite>.<test> ... <name>`.
The goal is reached when `hit * 100 >= goal * bins`. A goal above 100 cannot pass.

The first registered coverpoint publishes a `coverage` array on `tbf_summary.json`. Each object is
`{name, kind, bins, hit, pct, goal, missed}` with `kind` of `point` or `cross`. `missed` lists
zero-hit bins as `{lo, hi}` pairs, at most 8. `missed_more` is true when that list was cut. A
closed point has `"missed": []`. For a cross, `lo` and `hi` are the two bin indices. `pct` is one
decimal place. `goal` is 0 until `tbf_cov_goal`. Runs that never register a coverpoint leave the
summary unchanged (no `coverage` key). `t_tbf_cov` is not part of that array.

```vhdl
for i in 0 to 7 loop
  tbf_cp_bin("opcode", i, i);
end loop;
tbf_cp_bin("length", 0, 15);     -- small
tbf_cp_bin("length", 16, 63);    -- medium
tbf_cp_bin("length", 64, 255);   -- large
tbf_cx_def("opcode_x_length", "opcode", "length");
tbf_cx_ignore("opcode_x_length", 0, 2);
tbf_cov_sample("opcode", op, "length", len);
tbf_cov_goal("opcode_x_length", 100);
tbf_cov_check;
```

`examples/tb_tbf_cov.vhd` closes the cross with `randc` over the 23 pairs that remain after the ignore,
drawing the length with `uniform` inside the bin. `g_FAIL=1` sets the opcode goal to 101.

```bash
./run.sh ghdl tb_tbf_cov
./run.sh ghdl tb_tbf_cov g_FAIL=1
```

## Coverage campaign

`tbf verify cover <tb> --sim SIM` runs the bench once per seed and reads coverage v2 from each
`tbf_summary.json`. The default seeds are `1` through `--max-seeds` (default 8). `--seeds` accepts
the same `A..B` and comma list as `tbf run --seeds`, still capped by `--max-seeds`. Each seed is
`tbf run <tb> -g g_SEED=<n>` (plus the other `-g` and `--src` you passed) in `<workdir>/cover_<n>/`.
Memo stays off: every run is started with `--no-memo`.

Hit counts are not summed. Each seed starts from reset, and a bin is closed when any seed hits it.
Merged `missed` is the intersection of the per-seed `missed` ranges after `lo`/`hi` are ordered.
Merged `hit` is `bins` minus the length of that list. `pct` stays one decimal place. `goal` is the
maximum goal seen for that name. If any seed sets `missed_more`, the merge does not treat the point
as fully closed.

The campaign stops when every row meets `hit * 100 >= goal * bins` and `missed` is empty. A goal of
0 does not require an empty `missed` list. Otherwise it runs until the seed cap and exits 1. The
merged array, the seeds that ran, and `repro_cmd` for the last seed are written to
`<workdir>/tbf_summary.json` and `<workdir>/cover_summary.json`.

`--format llm` prints one `PASS ... cover ...` line when the goals are met. On failure it names each
open coverpoint and prints `to hit: <name> <lo>..<hi>` for each missed bin. A goal that stays open
with no missed bin (every bin was hit, but the goal is above 100) prints
`to hit: <name> goal <goal> unmet (hit <hit>/<bins>)`.

## Limits

- `t_tbf_cov` is still a flat bin list. Crosses are the v2 registry, not that protected type.
- A cross is two coverpoints. There is no 3D cross and no `RandCovPoint` on the v2 model.
- Not a cryptographic RNG. Do not use it for keys or nonces.
- Coverage-driven stimulus for the flat list is `pick_uncovered` plus a rejection loop you write.
- `normal` and `exponential` use `math_real` `log`, `sqrt`, `cos` and `math_pi` on top of the integer generator. The integer stream stays bit-identical; real rounding can still differ in the last bits across simulators. The self-check only bounds the sample mean.
- Integer `uniform` rejects modulo bias. The span must fit the documented limits.
- `tbf_osvvm_pkg` copies an OSVVM `CovPType` into coverage v2. See [FROM_VUNIT.md](../start/FROM_VUNIT.md). Use OSVVM directly when a 2D integer cross is not enough.
