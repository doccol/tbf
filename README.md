# tbf

Native VHDL-2008 testbench framework with a Python command line. Write benches
in plain VHDL with `check_*` calls; `tbf` resolves sources, compiles, runs one
simulator (Questa, NVC, fork NVC or GHDL) and writes a machine-readable
`tbf_summary.json`. Plain VHDL and VUnit benches run unmodified.

tbf's own release gate requires identical verdicts on GHDL, stock NVC, fork
NVC and Questa (pytest `--tbf-sims`, `questa/Run-TbfQuesta.bat`); a normal
run uses one simulator.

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

## 5-minute example

```bash
tbf env sims                                 # which simulators were found, and the default
tbf run tb_tbf_core --sim nvc                # ends with: tbf: PASS tb_tbf_core sim=nvc ...
tbf run tb_tbf_core --sim nvc -g g_FAIL=1    # deliberate failure: TBF FAIL line, exit 1
tbf run tb_tbf_axil --sim nvc --list-tests   # tests inside one bench
tbf run tb_tbf_axil::flat_pins --sim nvc     # run one test
```

A bench looks like this:

```vhdl
tbf_init("tb_ws_add");
if tbf_run("add") then
  a <= to_unsigned(12, 8);
  b <= to_unsigned(30, 8);
  wait for 10 ns;
  check_eq(to_integer(y), 42, "sum");
end if;
tbf_finish;
```

Exit codes: 0 pass, 1 fail, 2 tool error.

## Documentation

- [docs/start/QUICKSTART.md](docs/start/QUICKSTART.md): install, first run, your own project with `.tbf.yaml`.
- [docs/start/FROM_VUNIT.md](docs/start/FROM_VUNIT.md): bring an existing VUnit bench onto tbf.
- [docs/guides/](docs/guides/): recipes and feature guides.
- [docs/reference/](docs/reference/): command line, bench API, ABI, and conformance.
- [docs/README.md](docs/README.md): every document, and who it is for.
- [CHANGELOG.md](CHANGELOG.md): release history.

## Licence

Licensed under either of

- Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE))
- MIT license ([LICENSE-MIT](LICENSE-MIT))

at your option. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Copyright 2026
Douglas Colling.
