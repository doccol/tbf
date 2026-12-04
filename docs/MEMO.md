# tbf verdict memo

The memo is off by default. `tbf run --memo` (or `TBF_MEMO=1`) reuses a stored verdict for one bench on one simulator when none of its keyed inputs changed. A hit prints `cache=memo`, replays the stored log, restores `tbf_summary.json` with `"cache": "memo"` (and `memo_created`), and returns the stored exit code. `--no-memo` always runs and overrides both the flag and the env var. Verdicts are per simulator: the primary key includes the simulator name, so a GHDL record never answers for NVC, fork NVC, or Questa.

`--seeds`, `--fault-check`, `--cover`, `--rewind`, `--netlist`, and `--pcapng` turn the memo off and print `tbf memo: off for <flag>`. Nightly and release gates should run with `--no-memo`.

## What is keyed

| Input | What is stored |
| --- | --- |
| VHDL closure | Light tokenizer: unit names used as identifiers, plus architectures and package bodies of included units. All bench extras (`--src`, handlers) are always included. When the `tbf` library cache did not build (`lib_proven` false), the whole manifest is hashed instead of the closure. |
| Runner files | `run.sh`, `src/manifest.txt`, `src/read_manifest.sh`, `py/pyproject.toml`. |
| Data | Every file under `data` (tree hash, 2000-file cap). |
| Generics | Values that are files or directories (a directory is hashed as a tree; a path-shaped value that is missing is keyed as `absent`). Other generic text is normalised with the repo root rewritten to `<ROOT>`. |
| Textio-style literals | String literals that look like file names are checked in the workdir, `data`, `examples`, and `tbf`. An absolute literal path is hashed too. |
| Environment | Every `TBF_*` variable and the simulator vars `GHDL`, `NVC`, `FORK_NVC`, `QUESTA_DIR`, `QDIR`, `NVC_LIBPATH`, `GHDL_PREFIX`, `MODELSIM`. Names starting with `TBF_MEMO` are excluded. |
| Simulator | Name, version line, HAL body, cover mode, and the binary path, mtime, and size. A fork NVC rebuilt with the same version string still misses. |
| Python | Interpreter version (`sys.version` first token). Function-level digests of the functions that actually ran, plus a module skeleton digest (function bodies replaced by `pass`), in the same spirit as pytest-testmon. Co-sim benches key the whole `tbf_cosim` package by file hash. |

The primary key is the simulator, the bench name, normalised generics, extra `--src` paths, and the HAL body. Static input hashes live inside each record. Workdir files the run itself rewrote (`tbf_summary.json`, a textio log) are outputs, not inputs; their keys are stored on the record and ignored on the next lookup.

## Why it is conservative

Any doubt raises `MemoUncertain` and the bench runs. The miss or the uncertainty is printed on stderr in human format (`tbf memo: uncertain ...` or `tbf memo: miss ...`). Corrupt store files are ignored.

- Tool errors (exit 2) are never stored. Only exit 0 and 1 are written, and only when the Python tracer was installed.
- A run is stored only when the bench itself wrote `tbf_summary.json` (sidecars are moved aside before every run). An exit 1 without a bench summary, such as a refused Questa license or `Error loading design`, prints `tbf memo: not stored (no bench verdict ...)`. Records are marked `bench_verdict`; a record without that mark never hits.
- The library is built before the lookup, so an unused but broken package still fails every bench.
- Duplicate unit names include every file that defines that name.
- An extended identifier in a unit definition (`\name\`) is uncertain and the bench runs.
- Closure files are whole-file hashes, so a comment edit in a keyed VHDL file reruns.
- A generic directory with more than 2000 files, or a directory where a file was expected, is uncertain.
- An input that changes while the bench runs is not stored. After the run, every keyed file outside the workdir is checked: an mtime at or after the run start (plus 100 ms for coarse file-system clocks) counts as changed, an mtime in the 2 s before that is rehashed and compared, and a file that appeared or vanished counts as changed. A traced Python file with an mtime at or after tracer start makes the record uncertain. Both print `tbf memo: not stored (...)`.

## Known limits

These inputs are outside the key:

- A simulator's own installed libraries changed without touching the binary.
- System libraries.
- A file the bench opens through a computed path that is not a generic and not a string literal matching the file-name pattern.
- Python site-packages other than the interpreter version. The tracer only watches `py`.

- File content is trusted from the stat index only when device, inode (file id), size, mtime and change time all match. Windows has no change time, so on Windows a rewrite that keeps the same size and restores the same mtime on the same file id is not seen. Set `TBF_MEMO_STATCACHE=0` to hash every file every time.
- A `tbf` package reached through a symlinked directory whose path contains none of the names at the top of `py` is not traced.

Known cost: a single `tbf run --memo` that misses builds the key and the record in the same process as the run. On Windows that is about +10% on a fast bench (0.1 s on a 1.1 s fork NVC run); on Linux about +4 to +5%. A miss inside `--suite` stays within a few percent on every simulator because the key and the record are built beside the runs.

The workdir must be tool-owned. A file already in the workdir that the run does not rewrite stays in the key; a file the run rewrites is dropped as an output.

## `--affected-since REF`

Per bench, `tbf run` skips with `tbf: SKIP <tb> sim=<sim> unaffected since REF` when `git diff REF` plus untracked files (`git ls-files --others --exclude-standard`) do not touch any keyed repo file. Python files come from the bench's last memo record for that primary key; if there is no record, every `tbf` and `tbf_cosim` module is treated as keyed. A hit prints the first few paths on stderr and the bench runs. Git failure is uncertain and the bench runs.

`REF` must have been green. The check does not see env or simulator changes. Use `--memo` for those.

## `tbf run --suite run_all`

`tbf run --suite run_all --sim S [--memo] [--affected-since REF] [-j N] [--list]` runs the `run_all.sh` case table through `tbf run`: pass cases, generic pass cases (`PASSG`), deliberate-fail cases with expected text (and `task=` on the task benches), golden `RANDSIG` / `TASKSIG` lines, the LRM runtime traps (`LRM_TRAPS`: `tb_tbf_lrm_trap g_CASE=N` must exit non-zero, print `LRM BEFORE <name>` and not `LRM AFTER <name>`; a trap run writes no bench verdict, so it is never memoized), and the three warm-rig cases (`rig_demo.script` with 30 `TBF FLOW` lines, `rig_guard_fail.script`, `rig_leak.script`). Each case is judged the same way `run_all.sh` judges it. Questa prefixes transcript and stdout lines with `# `; the suite strips that prefix before matching golden `RANDSIG`/`TASKSIG` lines, `TBF FLOW` lines, and `LRM BEFORE`/`LRM AFTER` (without this, `tb_tbf_rand` and `tb_tbf_tasks` were judged FAIL on Questa even though `tbf: PASS`). A skip counts as ok. The summary is `build/tbf-suite/<sim>/suite_summary.json`. `--list` prints the case ids and does not run them. Exit status is 0 when every case is ok, else 1.

Questa Starter uses an uncounted nodelocked license that allows one session per machine. Run the Questa suite with `-j 1` and not alongside any other Questa job, or cases fail with `License checkout has been disallowed`.

## Store

Records live at `build/tbf-memo/<sim>/<key>.json`, where `<key>` is the first 24 hex characters of the primary key. `TBF_MEMO_DIR` overrides the directory. Each file keeps the last 4 records for that bench shape. `tbf` never deletes a key file; it only rewrites that key's list. `tbf env cache --memo` prints the directory and, per simulator, key count, record count, and bytes.

Python digests are cached by content hash under `build/tbf-memo/.pydigest/<hh>/<hash>.json` (or under `TBF_MEMO_DIR/.pydigest`).

## Keeping a miss cheap

A miss must not cost much more than a plain run. Three caches and one pipeline do that:

- Stat index (`.statidx.json` in the memo dir), as in git's index. Each entry stores device, inode, size, mtime, change time and the SHA-256. A file is rehashed unless all of these match. A file whose mtime or change time is within 2 s of the moment it was hashed is never indexed, so a same-tick rewrite cannot hide behind a stale entry, even one that restores the old mtime (`cp -p`, `tar x`) within one coarse change-time tick. On Windows the change time is not available (stored as 0), so only the mtime half of this guard applies there.
- Digest pack (`.pydigest.pack`): per path, the content hash plus the Python function digests and the VHDL unit scan. An entry is used only when its content hash equals the file's current hash.
- An in-process realpath cache, and a path pre-filter so the tracer never calls the file system for standard-library modules.
- `--suite` pipeline: a probe thread keys the next cases while the current ones run. On a miss the child runs with the parent's key and prints its trace and result on one marker line, and a single saver thread in the parent applies the same checks (Python changed during run, inputs changed during run, bench verdict) and writes the record.

The index and pack are written only when they changed. Deleting them (or the whole memo dir) is always safe.

## Evaluation (replay of 20 main commits)

Method: for each of the last 20 commits before the memo branch (529deac..85b047d, base 5388d7b), every `run_all.sh` case plus five extra benches (226 to 228 cases per commit over GHDL and stock NVC) ran at that commit under this branch's tracer and key code. The lookup used the records from earlier commits. Records were updated only on a miss and only under the production rules (bench verdict present, no input changed during the run). Every case was also simulated, so each hit could be checked against the real verdict.

| Measure | Result |
| --- | --- |
| False skips (hit whose stored verdict differs from the real one) | 0 of 4552 case runs |
| Hits / reruns | 2044 / 2508 (rerun ratio 0.55) |
| Commits fully skippable | 8 of 20; one more 222 of 228 |
| Gross skippable simulation wall time | 44.0% |
| Net suite wall time saved (box, -j 2) | GHDL 41.0%, NVC 38.8%, both 40.1% |
| Net suite wall time saved (fork NVC, Windows) | 36.0% |

Suite cost per mode (`tbf run --suite run_all -j 2`, 112 cases before the LRM pack was added, medians; a miss is a warm all-miss run after a `TBF_*` change):

| Simulator | Plain | All miss | All hit |
| --- | --- | --- | --- |
| GHDL (box, 5 runs) | 15.17 s | 15.34 s (+1.1%) | 0.88 s |
| NVC (box, 12 runs) | 10.53 s | 10.90 s (+3.5%) | 0.86 s |
| fork NVC (Windows, shared machine, 1 run) | 70.5 s | 71.5 s (+1.4%) | 12.0 s |

The net figures are 20 x (per-commit skippable fraction x hit cost + rest x miss cost) against 20 plain suites. The 11 rerun commits changed Python that every bench loads (`cli.py` skeletons, `build_parser`, `_cmd_run`, `run.sh`, `pyproject.toml`), so every bench reran there; the saving comes from the other nine.

A single `tbf run --memo` miss costs more than a suite miss, because the key and the record are built in the same process as the run instead of beside it. On `tb_tbf_core`, one of the fastest benches: GHDL +5.4% and NVC +3.8% on Linux, and about +10% (0.1 s on a 1.1 s run) for fork NVC on Windows, where file opens are slow.

No commit in the window changed a verdict, so 14 synthetic mutations were replayed against records taken at 85b047d. Every verdict change was rerun and caught: DUT bug in `byte_fifo` (14 of 14), `spi_pkg` behaviour (6 of 6), golden `RANDSIG` (2 of 2), a `tbv2` data byte (2 of 2), a rig script flow (2 of 2), a Python verdict change (142 of 142), and a textio literal file (2 of 2). A comment in `rmii_pkg` reran 14 benches with no verdict change (whole-file hashes). A new `TBF_*` variable reran everything. A body edit in a function the run never calls reran nothing; a body edit in `tbf_cosim/shm.py` reran only the 6 co-sim cases. Adding a new function to a loaded module reran everything (skeleton change).

The first Questa measurement was invalid: other jobs held the one-session license, and 29 of 109 cases failed with `License checkout has been disallowed`. The second memo pass replayed those 29 failures, which found the bug fixed by the bench-verdict rule above.
