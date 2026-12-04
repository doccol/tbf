# tbf verify bisect

`tbf verify bisect <tb> --sim SIM --good A [--bad B]` turns "this bench went red somewhere between A and B" into "commit X broke it, and these hunks of X are the smallest part of it that still breaks it". It runs in two phases.

1. **Commit phase.** It walks the first-parent path from `--good` to `--bad` (default `HEAD`) and binary-searches it, like `git bisect run`. The good end must PASS and the bad end must FAIL; otherwise it stops and says so.
2. **Hunk phase.** On the first bad commit it splits the diff against its first parent into hunks and runs `shrink.ddmin` over them. A subset is "interesting" when the bench still FAILs with only those hunks applied to the parent. The result is 1-minimal: dropping any single remaining hunk makes the failure go away (or stops the design compiling). Files are reduced first, then hunks inside the remaining files.

Pure Python plus git. It runs on Linux and Windows, and on every simulator that `tbf run` supports.

## Usage

```sh
# Bisect a bench that lives in the repo (the commit's own tbf runs it)
tbf verify bisect tb_tbf_timer --sim nvc --good v1.2 --bad HEAD

# Bisect a DUT with this tbf as a fixed harness, sources taken from each commit
tbf verify bisect tb_my_dut --sim ghdl,nvc --good A --bad B \
    --repo ../my-ip --src rtl/my_dut.vhd --src tb/tb_my_dut.vhd
```

| Flag | Meaning |
|---|---|
| `--sim` | `ghdl`, `nvc`, `fork` or `questa`; optional (default: `TBF_SIM`, `.tbf.yaml`, then `questa`, `nvc` if Questa is missing). `all` or a comma list bisects once per simulator and prints `cross-sim agreement: yes/NO`. |
| `--good`, `--bad` | Any git ref. `--good` must be an ancestor of `--bad`. |
| `--src REL` | Repo-relative source (repeatable). Turns on **harness mode**: the current tbf runs the bench with those files taken from each probed tree. Without `--src`, **commit mode** runs each commit's own `python -m tbf run <tb>` from that commit's `py`. |
| `--repo` | Git repo to bisect (default: the fpga-library that holds this tbf). |
| `-g NAME=VALUE` | Generics passed to every probe. |
| `--timeout S` | Seconds per probe (default 600). A timeout is SKIP. |
| `--repeat N` | Run each probe N times. Mixed PASS/FAIL is FLAKY. |
| `--no-hunks` | Stop after the commit phase. |
| `--keep-worktree` | Leave `build/bisect/<tb>-<sim>/wt` in place for inspection. |
| `-o DIR` | Report directory (default `build/bisect/<tb>-<sim>`). |
| `--format human\|llm\|json` | Output format. |

## Verdicts

Each probe is one `tbf run`. Exit code 0 is PASS, 1 is FAIL (the bench ran and a check failed, or the run itself crashed), and anything else, including 2 (analyse or elaborate failed) and a timeout, is SKIP. Phase 1 steps around SKIP commits like `git bisect skip`. If every commit between the last PASS and the first FAIL is SKIP, the status is `ambiguous` and the candidates are listed. In phase 2 a SKIP subset is "not interesting", so hunk sets that do not compile on their own are dropped and the minimal set keeps whatever they depend on (for example a new constant plus the line that uses it).

| Status | Meaning | Exit |
|---|---|---|
| `found` | First bad commit (and minimal hunks) found | 0 |
| `no-failure` | `--bad` passes, nothing to bisect | 1 |
| `good-fails` | `--good` already fails (always-failing bench) | 1 |
| `flaky` | An end point gave mixed PASS/FAIL under `--repeat` | 1 |
| `ambiguous` | Untestable commits hide the transition | 1 |
| `error` | Bad refs, `--good` not an ancestor, or an end point could not be tested | 2 |

With several simulators the exit code is 2 if any simulator errored, else 1 if they disagree or any did not find a commit, else 0.

## Worktree, caches and files

Everything happens in one disposable git worktree, `build/bisect/<tb>-<sim>/wt`, created detached at `--good` and moved with `git checkout --force` for each probe. Untracked files left behind by a probe are moved to `build/bisect/<tb>-<sim>/aside/`, never deleted. In the hunk phase the worktree sits at the parent commit and only the changed files are rewritten for each subset; a file a subset does not contain is moved aside.

At the end the worktree is moved to `aside/wt-<stamp>-<id>` and `git worktree prune` drops its registration. Its `build/tbf-cache` and `build/tbf-elab-cache` are first moved to `build/bisect/<tb>-<sim>/cache/` and moved back into the next run's worktree, so the analysed tbf library and elaborations are reused across runs (both caches are keyed by content, so a probe that changes `src` simply misses). In harness mode the probes use this tbf's own `build/tbf-elab-cache`, so unchanged trees hit the cache too.

The run writes:

- `report.json`: status, refs, every probe with its verdict, wall time and detail line, the minimal hunks, `phase1_s`, `phase2_s`, `probe_count` and `phase2_probes`.
- `minimal.patch`: a unified diff of only the minimal hunks against the first bad commit's parent. `git apply` it on the parent to reproduce; the human output prints a `repro:` line.

## Python API

```python
from tbf.bisect_dd import run_bisect
res = run_bisect("tb_bisect_demo", "nvc", "A", "B", repo=Path("../ip"),
                 rel_src=["rtl/dut.vhd", "tb/tb.vhd"])
print(res.status, res.first_bad, [h.describe() for h in res.minimal])
```

`run_bisect(..., probe=fn)` takes any `fn(worktree: Path) -> Probe`, so the same search can drive a board run or a custom script.

## Limits

- Only the first-parent path is searched; a regression that enters through a merge is reported as that merge commit, and its hunks are taken against the first parent.
- Commit mode needs each probed commit to have a working `python -m tbf run`; older commits without it are SKIP.
- The hunk phase uses line hunks from Python's `difflib`, which can split or group lines differently from `git diff`. Each subset is still a valid file.
- ddmin is quadratic in the worst case. In practice one breaking hunk costs about log2(hunks) probes and two or three jointly needed hunks cost tens of probes (table below). Use `--no-hunks` for very large commits.
- A flaky bench should be bisected with `--repeat`; a FLAKY probe in the middle of the range is treated as SKIP.

## Evaluation (2026-12-01)

Planted regressions in scratch histories, run on Linux (GHDL, stock NVC, fork NVC) and in `pytests/test_bisect.py` on Windows (fork NVC and Questa 2025.2).

| Scenario | What was planted | Result on ghdl, nvc, fork |
|---|---|---|
| S1 | 20 commits; bad commit has 5 hunks over 2 files, 1 breaks the bench | first bad commit and the 1 hunk found; 6 + 4 probes |
| S2 | 20 commits; 6 hunks, the break needs a new constant plus its use (the use alone does not compile) | both hunks found; 2 SKIP subsets dropped; 6 + 8 probes |
| S3 | 40 commits; 14 hunks over 4 files (incl. a non-breaking semantic change and a new file), 1 breaks | 1 hunk found; 8 + 7 probes |
| S4 | 16 commits; an uncompilable commit sits at the bisect midpoint | stepped around the SKIP, right commit; 7 + 1 probes |
| S5 | the first bad commit also does not compile | `ambiguous`, candidates = that commit and the next |
| S6 | no failure | `no-failure` (exit 1) after 2 probes |
| S7 | bench already fails at `--good` | `good-fails` (exit 1) after 1 probe |
| S8 | flaky bench (`--repeat 3`, every 2nd FAIL flipped) | `flaky` (exit 1) |
| CM | commit mode on a clone of fpga-library: 12 commits, `timer_ctrl.vhd` off-by-one in a 4-hunk commit, `tb_tbf_timer` | right commit and hunk |
| CM-100 | commit mode, 100 commits, bad at 73 with 5 hunks over 3 files (nvc) | right commit and hunk; 9 + 5 probes, 4.8 s wall |

Accuracy: 31 of 31 runs right (24 harness-mode, 3 commit-mode, 3 more for S4 with the SKIP moved to the midpoint, and CM-100). Wall time per bisect: harness mode median 1.3 s, max 4.1 s; commit mode 3.9 to 4.4 s for 12 commits, including a cold tbf library cache. The `minimal.patch` from CM-100 applied on the parent reproduced the FAIL.

ddmin probe counts for the hunk phase (fake verdicts, 20 random trials each, all 720 answers exact):

| Hunks | 1 needed (median/max) | 2 needed | 3 needed |
|---|---|---|---|
| 10 | 5 / 6 | 20 / 24 | 29 / 42 |
| 50 | 8 / 10 | 34 / 40 | 54 / 78 |
| 200 | 11 / 15 | 50 / 57 | 91 / 105 |
