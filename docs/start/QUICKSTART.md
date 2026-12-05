# Quickstart

From install to your own project in a few minutes. Commands run from the repo
root unless stated otherwise. `build/` is simulator output; do not commit it.

## Install

Python 3.11 or newer is required. Install once into a virtual environment:

```powershell
# Windows (PowerShell). Use the py launcher; python3 is often the Store stub.
py -m venv venv
venv\Scripts\Activate.ps1
python -m pip install -e .
```

```bash
# Linux / macOS
python3 -m venv venv
. venv/bin/activate
python -m pip install -e .
```

This is the only install path: the root `pyproject.toml` (package `tbf-vhdl`)
installs the `tbf`, `tbf-flow` and `tbf-mcp` commands, the Python packages
`tbf`, `tbf_flow` and `tbf_cosim`, and the bundled VHDL sources (`src/`,
`adapters/vunit_compat/`). Optional extras:

- `python -m pip install -e ".[test]"` adds pytest and PyYAML for the repo's own test suite.
- `python -m pip install -e ".[numpy]"` adds NumPy (only the NumPy co-sim examples need it).

Without installing, `python -m tbf` works from a checkout with `PYTHONPATH=py`
(`$env:PYTHONPATH="py"` in PowerShell).

```powershell
tbf --version
tbf env sims
```

`tbf env sims` lists the simulators it found and ends with a `default` line.
Simulators are found as follows:

| Simulator | Found via |
|---|---|
| `questa` | `QUESTA_DIR` (folder containing `vsim`), else `vsim` on `PATH` |
| `nvc` | `NVC`, else `nvc` on `PATH` |
| `fork` (fork NVC with `tbf_abi_v1`) | `TBF_FORK_NVC`; there is no default path |
| `ghdl` | `GHDL`, else `ghdl` on `PATH` |

The examples below pass `--sim nvc`. Without `--sim`, tbf uses `TBF_SIM`, then
`sim:` in `.tbf.yaml`, then Questa, falling back to an installed simulator
([CLI.md](../reference/CLI.md#default-simulator)). Questa specifics: [QUESTA.md](../simulators/QUESTA.md).

## Run an example

`examples/tb_tbf_core.vhd` is a self-check with no extra DUT. A pass ends with
`tbf: PASS tb_tbf_core sim=nvc ...`; the summary is
`build/tbf-run/nvc/tb_tbf_core/tbf_summary.json`.

```powershell
tbf run tb_tbf_core --sim nvc
tbf run tb_tbf_core --sim nvc -g g_FAIL=1    # deliberate failure, exit 1
```

## Plain VHDL (`--legacy`)

`examples/tb_legacy_assert.vhd` never references the `tbf` packages, so the
runner treats it as a Tier-0 bench and writes a schema-v2 `tbf_summary.json`
with `"legacy": true`. `--legacy` forces that mode. `assert ... severity error`
is a failure. `std.env.finish`, `std.env.stop` and
`assert false report "End of simulation" severity failure` are clean stops.
`--stop-time` (or `stop_time:` in `.tbf.yaml`) bounds a free-running clock.

```powershell
tbf run tb_legacy_assert --sim nvc --legacy
```

## Your own project (`.tbf.yaml`)

`.tbf.yaml` in the project root sets `sim:`, optional `stop_time:`, `sources:`
globs (library `work`) and optional `libraries:` (other VHDL library names
mapped to globs). `tbf run <tb>` then resolves the dependency order, including
VHDL-93 component instantiations, with no `--src` list. `tbf gen init` writes a
starter file by scanning the directory.

Create a folder `tbf-qs` (anywhere, outside this repo) with two files.

`tbf-qs/.tbf.yaml`:

```yaml
sim: nvc
stop_time: 1ms
sources:
  - rtl/*.vhd
```

`tbf-qs/rtl/tb_ws_add.vhd`:

```vhdl
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_pkg.all;

entity tb_ws_add is
end entity;

architecture sim of tb_ws_add is
  signal a, b, y : unsigned(7 downto 0) := (others => '0');
begin
  y <= a + b;
  process
  begin
    tbf_init("tb_ws_add");
    if tbf_run("add") then
      a <= to_unsigned(12, 8);
      b <= to_unsigned(30, 8);
      wait for 10 ns;
      check_eq(to_integer(y), 42, "sum");
    end if;
    tbf_finish;
    wait;
  end process;
end architecture;
```

Then, from inside `tbf-qs`:

```powershell
tbf run --list
tbf run tb_ws_add
```

`--list` prints `tb_ws_add`. The run uses `sim: nvc` from the file and writes
`build/tbf-run/nvc/tb_ws_add/tbf_summary.json` under `tbf-qs`. To run from
elsewhere, point `TBF_PROJECT_ROOT` at the folder
(`$env:TBF_PROJECT_ROOT="C:\path\to\tbf-qs"` in PowerShell,
`TBF_PROJECT_ROOT=/path/to/tbf-qs tbf run tb_ws_add` in bash).

A bench must end with `tbf_finish`. If it never gets there, the run fails with
`no_summary`.

## Select tests

`examples/tb_tbf_axil.vhd` wraps each test in `if tbf_run("name") then`. The
runner writes `tbf_run.cfg` and runs only the names you ask for.

```powershell
tbf run tb_tbf_axil --sim nvc --list-tests
tbf run tb_tbf_axil::flat_pins --sim nvc
tbf run tb_tbf_axil -k "flat_*" --sim nvc
```

`--list-tests` prints `record_api`, `flat_pins` and `task_queue`.
`tb_tbf_axil::flat_pins` and `-k "flat_*"` run only `flat_pins`. A pattern that
matches nothing fails with `filter_empty`.

## Foreign asserts

A bare VHDL `assert`/`report` at `severity error` or `failure` that is not a
tbf check fails a tbf bench (`foreign_assert` in the summary). For benches that
use `severity error` as a log message, opt out with `--allow-assert`,
`TBF_ALLOW_ASSERT=1` or `allow_assert: true` in `.tbf.yaml`.

## Next

- [GUIDES.md](../guides/GUIDES.md): task guides (legacy VHDL, VUnit, debugging, sequences).
- [LLM_REFERENCE.md](../reference/LLM_REFERENCE.md): compact API for writing a bench.
- [CLI.md](../reference/CLI.md): full command-line reference.
- [README.md](../README.md): every document.
