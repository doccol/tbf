# tbf N2: post-synthesis `--netlist` and the bloat linter

`tbf run --netlist ghdl` synthesises the DUT with
`ghdl --synth --std=08 --out=vhdl`, caches the VHDL netlist, swaps it in
place of the DUT RTL, and runs the **same unmodified testbench** on NVC,
GHDL, or Questa. Packages such as `wb_pkg.vhd` stay at the front of the
source list. Proof level: self-checking simulation of the post-synth
netlist (not vendor timing, and not hardware).

```bash
tbf run tb_tbf_timer --sim nvc --netlist ghdl
tbf run tb_tbf_timer --sim ghdl --netlist ghdl --format json
tbf run tb_tbf_timer --sim nvc --netlist ghdl --bloat-fail
```

`--netlist` lives on the shared `add_run_args()` mixin, so `tbf run`,
`tbf daemon`, and `tbf verify *` all accept it, along with `--format`.
`--netlist-entity` selects the synthesis top when the source list has more
than one RTL unit (default: the last non-package, non-testbench file).
`--netlist quartus` is reserved for a MAX 10 gate-level + SDF path on
machines that have Quartus; it is capability-gated and not required to
import or run the rest of tbf.

The netlist is cached under `build/tbf-netlist-cache/<key[:16]>/<entity>_synth.vhd`,
keyed by backend, entity, GHDL version, DUT generics, and the SHA-256 of
the RTL + package bytes. Override the cache root with `$TBF_NETLIST_CACHE`.
A run writes `tbf_netlist.json` next to `tbf_summary.json` and, on a
passing or failing TBF run, attaches the same object as a `netlist` key
in the summary.

`tbf env doctor` reports `netlist.ghdl` and `netlist.quartus` availability.

## Bloat linter

After synthesis, tbf counts lines per entity in the netlist (entity
declaration plus every architecture of that entity). A compact breakdown
is printed to stderr:

```
tbf: netlist=ghdl entity=timer_ctrl cache=miss lines=1117 bloat=ok limit=50000 timer_ctrl=1117
```

The default limit is 50,000 lines (`--bloat-limit`, or `$TBF_BLOAT_LIMIT`;
`0` disables flagging). That limit lets `timer_ctrl` (~1.1k lines) pass
and flags `can_bsp`, whose GHDL netlist is about 430k lines because of a
dynamic-mux explosion. `--bloat-fail` turns a warning into exit 2 so the
explosion cannot land as a silent, 177-second compile in a later PR.

The linter does not need a testbench: `tbf.netlist.apply_netlist()` and
`lint_bloat()` are the Python entry points used by the tests.

## Tier 2: `--netlist quartus`

On a machine with Quartus Lite (set `QUARTUS_ROOTDIR` or put the Quartus
`bin64` directory on `PATH`), `tbf run --netlist quartus`
writes a temporary MAX 10 project (`10M50DAF484C7G` by default;
`$TBF_QUARTUS_FAMILY` / `$TBF_QUARTUS_DEVICE` override), runs
`quartus_map` (or `quartus_syn`), then
`quartus_eda --simulation --tool=questasim --format=vhdl`. The `.vho`
replaces the DUT RTL. Vendor VHDL from `quartus/eda/sim_lib` (`altera`,
`fiftyfivenm`) is compiled before the testbench so NVC, fork NVC, or
Questa can elaborate the netlist. GHDL is not supported for
`--netlist quartus`: GHDL 6 (and 5.1) rejects Intel's
`fiftyfivenm_atoms.vhd` because architectures declare signals before
the `VITAL_Level0` attribute (`first declaration must be the VITAL
attribute specification`). `-frelaxed` and `-fsynopsys` do not disable
that check. `tbf run --sim ghdl --netlist quartus` exits 2 with that
reason before `quartus_map` runs. `fiftyfivenm_atoms.vhd` is analysed
before `fiftyfivenm_components.vhd` because the components package uses
`work.fiftyfivenm_atom_pack`. NVC analyses the 1993 vendor
models with `--std=2008` (plus `--relaxed`)
so they share `STD.STANDARD` with the 2008 testbench and tbf library;
mixing 1993- and 2008-analysed units is a fatal NVC error. `--relaxed`
is an NVC *analysis* option and must be placed after `-a`; as a global
option it is a fatal "unrecognised global option". NVC also
adds the work directory to the library search path (`-L .`)
so those vendor libraries are visible at elaborate and run;
`install_elab` copies them out of the elab cache alongside `work`.
Questa still compiles the vendor files with `-93` and the testbench
with `-2008`. Tools are found via `$QUARTUS_ROOTDIR` and
well-known install paths; they do not have to be on `PATH`.

`--netlist-timing` runs `quartus_fit` and `quartus_sta` first, then EDA
with `--functional=off`. Quartus 25.1std Lite still emits a **functional**
`.vho` for MAX 10 (warning 10905: SDF is not supported for this device).
If an `.sdo` is produced, it is cached next to the netlist and Questa is
invoked with `-sdfmax`. Physical synthesis is forced OFF (KDB 355940). Every DUT port is assigned `VIRTUAL_PIN ON` so Quartus does not insert device I/O pads (`fiftyfivenm_io_ibuf` / `fiftyfivenm_io_obuf`). A top-level compile of `timer_ctrl` for the 10M50DAF484C7G package produced those pads, and fork NVC then timed out on the first Wishbone ack in `reset_defaults`. Quartus still emits those I/O primitives in the `.vho` even for virtual pins, so tbf collapses each `fiftyfivenm_io_ibuf` / `fiftyfivenm_io_obuf` to a direct `o <= i` assignment before caching the netlist.

Project work happens under `$TBF_NETLIST_CACHE` (default
`build/tbf-netlist-cache`).

## `rtl-vs-synth`

`tbf verify metamorphic <tb> --law rtl-vs-synth --sim nvc` runs the same
unmodified testbench on RTL (U0) and on `--netlist ghdl` (U1) and diffs
`TBF EVT` traces bit-for-bit, ignoring timestamps. `tb_tbf_timer` passes.
A seeded mutant, `tb_tbf_init_mismatch`, initialises `r` to `'1'` while
the async reset value is `'0'`. With reset held low, RTL keeps the
initial value; the GHDL netlist drops signal initialisers to model FPGA
power-up, the check fails, and the law reports FAIL (the mutant is
killed). GHDL often moves the initialiser onto a generated register
(for example `n10`); tbf strips every `signal ... :=` and will also
re-strip a cache hit that still has one, so a stale `.ok` cache cannot
hide the mutant.

```bash
tbf verify metamorphic tb_tbf_timer \
  --sim nvc --law rtl-vs-synth --format json
tbf verify metamorphic tb_tbf_init_mismatch \
  --sim nvc --law rtl-vs-synth   # exits 1: the init/reset mutant is killed
```
