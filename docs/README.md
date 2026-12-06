# tbf documentation

## Where to start

Install tbf and run one bench: [QUICKSTART.md](start/QUICKSTART.md).
Already have a VUnit bench: [FROM_VUNIT.md](start/FROM_VUNIT.md).
One job, one recipe: [GUIDES.md](guides/GUIDES.md).
A command or a flag: [CLI.md](reference/CLI.md).

A **bench** is one VHDL testbench entity (`tb_*`), a **test** is one named case inside it, and a **check** is one `check_*` / `expect` call.

## Documents

- [start/QUICKSTART.md](start/QUICKSTART.md) — for someone installing tbf and running a first bench on Windows or Linux.
- [start/FROM_VUNIT.md](start/FROM_VUNIT.md) — for someone bringing a VUnit bench, or an OSVVM coverage model, onto tbf.
- [guides/GUIDES.md](guides/GUIDES.md) — for someone who wants a short recipe: legacy VHDL, a VUnit switch, a failure, or a time sequence.
- [guides/TASKS.md](guides/TASKS.md) — for someone writing dynamic tasks on the worker pool and the shared Wishbone owner.
- [guides/RAND.md](guides/RAND.md) — for someone drawing constrained-random stimulus and coverage.
- [guides/SEQUENCES.md](guides/SEQUENCES.md) — for someone writing time sequences, glitch checks, and a named signal catalog.
- [guides/VERIFY.md](guides/VERIFY.md) — for someone reusing verdicts or localising a failure (memo, mutation, what-if, rewind, bisect, formal, netlist).
- [guides/COSIM.md](guides/COSIM.md) — for someone calling Python from a bench, or implementing the co-sim wire protocol.
- [guides/hardware/README.md](guides/hardware/README.md) — for someone moving a flow off the simulator and onto a board.
- [guides/hardware/FLOW.md](guides/hardware/FLOW.md) — for someone writing system flows on the native VHDL rig.
- [guides/hardware/HIL.md](guides/hardware/HIL.md) — for someone running hardware-in-the-loop, RMII PCAPng, or signature lockstep.
- [reference/CLI.md](reference/CLI.md) — for someone looking up a command, a flag, an output format, or the repository layout.
- [reference/LLM_REFERENCE.md](reference/LLM_REFERENCE.md) — for a person or an LLM writing a bench against the VHDL API.
- [reference/TBF_ABI.md](reference/TBF_ABI.md) — for someone checking or implementing the frozen `tbf_abi_v1` contract with fork NVC.
- [reference/CONFORMANCE.md](reference/CONFORMANCE.md) — for someone reading the LRM pack or the VUnit compatibility sweep.
- [simulators/QUESTA.md](simulators/QUESTA.md) — for someone running on Questa Starter on Windows.
- [design/SPEC.md](design/SPEC.md) — for someone who wants the design rationale and the normative behaviour.
- [design/HAL.md](design/HAL.md) — for someone working on the HAL seam or the L2, L3, and L4 layers.
- [CHANGELOG.md](../CHANGELOG.md) — release history.
