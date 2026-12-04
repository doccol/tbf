# tbf documentation index

Every document in `docs/`, grouped by what you want to do. Terminology used
throughout: a **bench** is one VHDL testbench entity (`tb_*`), a **test** is one
named case inside it (`if tbf_run("name") then` or `tbf_test("name")`), and a
**check** is one `check_*` / `expect` call. Commands are shown as `tbf ...`
after `pip install -e .` ([QUICKSTART.md](QUICKSTART.md#install)).

## Getting started

| Document | What it covers |
|---|---|
| [../README.md](../README.md) | Pitch, install, 5-minute example |
| [QUICKSTART.md](QUICKSTART.md) | Install (Windows and Linux/macOS), simulator discovery, first run, your own project with `.tbf.yaml`, test selection |
| [GUIDES.md](GUIDES.md) | Short task guides: legacy VHDL, switching from VUnit, AI-assisted debugging, time sequences |

QUICKSTART is the linear first read; GUIDES are independent recipes to pick from afterwards.

## User guide

| Document | What it covers |
|---|---|
| [LLM_REFERENCE.md](LLM_REFERENCE.md) | Compact API for writing a bench (checks, BFMs, commands); the quickest reference for people and LLMs |
| [CONFIGS.md](CONFIGS.md) | Generic profiles, sweeps and pairwise runs (`tbf configs`) |
| [RAND.md](RAND.md) | Constrained random and coverage (`tbf_rand_pkg`) |
| [TASKS.md](TASKS.md) | Dynamic tasks, worker pool and the shared Wishbone owner |
| [SEQUENCES.md](SEQUENCES.md) | Time sequences, glitch checks, pluggable transports, signal catalog |
| [FLOW.md](FLOW.md) | System flows on a native VHDL rig (`tbf flow`, endpoints, warm rig) |
| [ADAPTERS.md](ADAPTERS.md) | Optional OSVVM / VUnit adapters and the `vunit_lib` shim |
| [MEMO.md](MEMO.md) | Verdict memo and test impact analysis (`--memo`, `--affected-since`) |
| [QUESTA.md](QUESTA.md) | Running on Questa Starter (Windows): locating Questa, the bat, license rules |
| [MCP.md](MCP.md) | `tbf-mcp`, the stdio MCP server |

## Reference

| Document | What it covers |
|---|---|
| [CLI.md](CLI.md) | Command line, default simulator, output formats, `tbf_summary.json`, seeds, repository layout and files |
| [SPEC.md](SPEC.md) | Design and rationale of the framework (normative behaviour, portability matrix). Read this to understand *why*; use LLM_REFERENCE for *how* |
| [HAL.md](HAL.md) | The HAL seam between portable tbf and fork NVC |
| [TBF_ABI.md](TBF_ABI.md) | Frozen `tbf_abi_v1` contract with fork NVC |
| [L2.md](L2.md) | L2 layer on the HAL: doorbells, pipelined windows, handles, `t_ps`, `reset_flow` |
| [L3.md](L3.md) | L3 layer: CLI polish, elab cache, shm client, daemon, checkpoints |
| [L4.md](L4.md) | L4 layer: `gen tb`, `gen regs`, shrink, fuzz, fault (the search loop) |

L2, L3 and L4 are successive layers on top of the HAL (each builds on the previous one), not alternative versions.

## Advanced: co-simulation, verification and hardware

| Document | What it covers |
|---|---|
| [COSIM_GUIDE.md](COSIM_GUIDE.md) | Calling Python from a bench: user guide with examples and pytest |
| [COSIM.md](COSIM.md) | Co-sim wire protocol (normative); read only when implementing a transport |
| [METAMORPHIC.md](METAMORPHIC.md) | Oracle-free metamorphic laws (`tbf verify metamorphic`) |
| [ADEQUACY.md](ADEQUACY.md) | Mutation campaigns and bench adequacy (`tbf verify fault --campaign`) |
| [WHATIF.md](WHATIF.md) | Counterfactual fault localisation (`tbf verify whatif`) |
| [REWIND.md](REWIND.md) | Soak and replay (`tbf verify rewind`, `tbf run --rewind`) |
| [BISECT.md](BISECT.md) | Commit and hunk bisection (`tbf verify bisect`) |
| [FORMAL.md](FORMAL.md) | SymbiYosys checks and counterexample replay (`tbf verify formal`) |
| [NETLIST.md](NETLIST.md) | Post-synthesis `--netlist` runs and the bloat linter |
| [HIL.md](HIL.md) | Hardware-in-the-loop and RMII PCAPng |
| [LOCKSTEP.md](LOCKSTEP.md) | Signature lockstep, simulation vs board |
| [CONFORMANCE.md](CONFORMANCE.md) | LRM conformance pack across simulators |

## Project and internal

Measurements, reviews and planning. Not needed to use tbf.

| Document | What it covers |
|---|---|
| [BENCHMARK.md](BENCHMARK.md) | Incremental rerun benchmark, tbf vs VUnit |
| [VUNIT_CONFORMANCE.md](VUNIT_CONFORMANCE.md) | Pure-VUnit benches from `fpga-library` run through tbf |
| [project/ROADMAP.md](project/ROADMAP.md) | Architecture analysis, implementation status and roadmap (forward-looking) |
| [project/WEAKSPOTS.md](project/WEAKSPOTS.md) | Analysis of three weak spots against cocotb and how they were closed (historical design record) |
