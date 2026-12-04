# Incremental Rerun Benchmark (`tbf` vs. VUnit)

Side-by-side wall-clock comparison on the 65-test synthetic rerun suite (`case_01`..`case_64` + `token`):
- **`tbf`**: `examples/tb_tbf_rerun_suite.vhd` via `scripts/bench_rerun.py`
- **VUnit**: `adapters/examples/tb_vunit_rerun_suite.vhd` via `adapters/examples/run_rerun_suite.py`

## Measured Results (GHDL 4.1.0 mcode, Linux)

| Mode | VUnit (`run_rerun_suite.py`) | `tbf` (`bench_rerun.py`) | Speedup |
|---|---:|---:|---:|
| **Cold run** (fresh workdir) | 36.32 s | 8.51 s | **4.3x** |
| **Warm rerun** (no source changes, `--memo`) | 34.10 s | 0.88 s | **38.7x** |
| **Incremental** (`--affected-since`) | 34.10 s | 1.55 s | **22.0x** |

## Measured Results (NVC 1.24-devel, Linux)

| Mode | VUnit (`-p 1`) | VUnit (`-p 4`) | `tbf` (`bench_rerun.py`) | Speedup vs. `-p 1` / `-p 4` |
|---|---:|---:|---:|---:|
| **Cold run** (fresh workdir) | 10.54 s | 6.43 s | 4.85 s | **2.2x** / **1.3x** |
| **Warm rerun** (`--memo`) | 8.92 s | 5.23 s | 0.60 s | **14.9x** / **8.7x** |
| **Incremental** (`--affected-since`) | 8.92 s | 5.23 s | 1.01 s | **8.8x** / **5.2x** |

## Output & Debug Triage Benchmark (NVC 1.24-devel, warm elab)

Measured with `scripts/bench_debug_triage.py` on planted failures:

| Case | Tool | Wall (ms) | Lines | Bytes | Est. Tokens | Bit-Diff | Flight Rec. | JSON | FST |
|---|---|---:|---:|---:|---:|:---:|:---:|:---:|:---:|
| `byte_fifo` (`g_FAULT=1`) | `tbf --format llm --wave` | 337.5 | 10 | 618 | 154 | yes | yes | yes | yes |
| `axil_slave` (`g_FAIL=1`) | `tbf --format llm --wave` | 358.1 | 8 | 558 | 140 | yes | yes | yes | yes |
| `axil_slave` (same mismatch) | VUnit (default output) | 453.5 | 38 | 3914 | 978 | no | no | no | no |

On the same 32-bit mismatch, `tbf --format llm --wave` produces **7.0x fewer tokens** (`140` vs. `978`) in **less wall time** (`358 ms` vs. `454 ms`) while also emitting exact differing bit indices, a flight-recorder event timeline, a copy-paste `repro:` command, `tbf_summary.json`, and `fail.fst`.

## Reproduce

```bash
# tbf cold / warm --memo / --affected-since
python scripts/bench_rerun.py

# VUnit cold + warm rerun (requires vunit_hdl)
VUNIT_SIMULATOR=ghdl python adapters/examples/run_rerun_suite.py -o build/vunit_out --minimal
VUNIT_SIMULATOR=ghdl python adapters/examples/run_rerun_suite.py -o build/vunit_out --minimal
```

## Candidate Simulator Comparison (`ghdl` vs. `nvc` vs. `forkline`, Linux)

Measured end-to-end via `tbf run <tb> --sim <sim> --format json` (includes Python CLI startup + elab cache lookup/run on Linux; warm run repeats immediately into the same workdir):

| Testbench | `ghdl` (cold / warm) | `nvc` (cold / warm) | `forkline` (cold / warm) | Notes |
|---|---:|---:|---:|---|
| `tb_tbf_core` (self-check) | 785 ms / 701 ms | 673 ms / 710 ms | 895 ms / 787 ms (sim=4.8 ms, cow=18 B) | **PASS** on all 3 |
| `tb_tbf_timer` (Wishbone DUT RTL) | 586 ms / 459 ms | 491 ms / 399 ms | 667 ms / 567 ms (sim=13.5 ms, cow=468 B) | **PASS** on all 3 |
| `tb_tbf_mem` / `tb_tbf_axil_slave` | 824–904 ms / 778–826 ms | 696–724 ms / 671–679 ms | fails (`unresolved procedure call check_eq`) | Forkline caveat: protected-type method call resolution limitation |

> [!NOTE]
> **Full-design triage (`--triage`)**: With stock NVC (`nvc 1.24-devel`), `tbf run --triage` captures `fail.fst`, runs `doccol/probe` when `--sig`/`causal_cone` is known (e.g., `tbf verify probe <tb> --action why --sig <SIG> --time <T>`), and otherwise attaches portable wave/hierarchy metadata. Fork NVC (`+probe-postnba` / `+probe-waveonerror` and `tbf_abi_v1`, not installed on this box) additionally emits `.probe_assert` / `tbf_cone.json` automatically so `probe why auto` localizes RTL root causes with zero extra flags.

