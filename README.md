# tbf

Fast incremental VHDL-2008 test runner with a VUnit-compatible shim.
Write benches in plain VHDL with `check_*` calls; `tbf` resolves sources,
compiles, and runs one simulator (NVC, GHDL, or Questa). Plain VHDL and
VUnit benches run unmodified.

## Install

Python 3.11 or newer and at least one simulator. From the repo root:

```bash
# Linux / macOS
python3 -m venv venv
. venv/bin/activate
python -m pip install -e .
```

```powershell
# Windows (PowerShell)
py -m venv venv
venv\Scripts\Activate.ps1
python -m pip install -e .
```

This installs the `tbf`, `tbf-flow` and `tbf-mcp` commands and the bundled VHDL
sources. Add `.[test]` to also get pytest and PyYAML for the repo's own test
suite (`.[numpy]` adds NumPy for the co-sim examples). Check with
`tbf --version` and `tbf env sims`.

## Quickstart

`examples/tb_tbf_core.vhd` is a self-check with no extra DUT. This should
finish in well under a minute:

```bash
tbf env sims
tbf run tb_tbf_core --sim nvc
```

A pass ends with `tbf: PASS tb_tbf_core sim=nvc ...`. A deliberate failure
exits 1:

```bash
tbf run tb_tbf_core --sim nvc -g g_FAIL=1
```

## Tests

```bash
python -m pip install -e ".[test]"
PYTHONPATH=py python3 -m pytest -q ./pytests
```

Questa cases skip when Questa is not installed.

## Benchmark

On the 65-test synthetic rerun suite, measured in-tree
([docs/BENCHMARK.md](docs/BENCHMARK.md)):

| Mode (GHDL 4.1.0, Linux) | VUnit | tbf | Speedup |
|---|---:|---:|---:|
| Cold run | 36.32 s | 8.51 s | 4.3x |
| Warm rerun (`--memo`) | 34.10 s | 0.88 s | 38.7x |
| Incremental (`--affected-since`) | 34.10 s | 1.55 s | 22.0x |

NVC numbers are in the same document.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
Copyright 2026 Douglas Colling.

## Documentation

- [docs/QUICKSTART.md](docs/QUICKSTART.md): install, first run, your own project with `.tbf.yaml`.
- [docs/GUIDES.md](docs/GUIDES.md): short task guides (legacy VHDL, switching from VUnit, debugging, sequences).
- [docs/CLI.md](docs/CLI.md): command-line, simulator selection, output formats, repository layout.
- [docs/BENCHMARK.md](docs/BENCHMARK.md): incremental rerun comparison with VUnit.
- [docs/INDEX.md](docs/INDEX.md): map of every document.
