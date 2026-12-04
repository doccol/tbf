# tbf feasibility probes (weak spots vs cocotb)

Not part of the tbf core and not wired into any CI. Analysis: `../docs/WEAKSPOTS.md`.
Run everything on GHDL, stock NVC and the fork NVC: `./run_probes.sh`.

| Dir | Probe |
|---|---|
| `cosim/` | textio request/response to Python over named pipes (`run_fifo.sh`) and over polled plain files (`run_file.sh`); `tb_cosim_tbf` makes tbf checks against live NumPy values (used by the pytest wrapper) |
| `ffi/` | C function from VHDL through VHPIDIRECT (`run_ffi.sh`): NVC yes, GHDL mcode no |
| `tasks/` | worker pool and command queue: dynamic spawn, queue, kill, join, reuse (`run_tasks.sh <sim> [g_FAIL]`) |
| `rand/` | native constrained-random package, cross-simulator golden (`run_rand.sh <sim> [g_FAIL]`), speed comparison with OSVVM |
| `pytest/` | pytest wrapper: builds and runs on every simulator found, reads `tbf_summary.json`, in-process Python co-sim handlers |

Fork NVC path and the isolated HOME are fixed at the top of each script. Scripts write only to `mktemp` dirs.
