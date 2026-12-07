# tbf LLM reference

Write a VHDL-2008 testbench that compiles against library `tbf` (`src`, analysed into `tbf`) with the bench in `work`. Call `tbf_init` once, then `tbf_test` / checks / `tbf_finish`.

```vhdl
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_pkg.all;
-- plus tbf.tbf_wb_pkg, tbf.tbf_seq_pkg, tbf.tbf_seq_enum_pkg, tbf.tbf_ep_axil_pkg, tbf.tbf_ep_apb_pkg, tbf.tbf_queue_pkg, tbf.tbf_rand_pkg, tbf.tbf_task_pkg, tbf.tbf_py_pkg as needed
```

The runner analyses `src` into library `tbf` in the order listed in `src/manifest.txt` (`@HAL_BODY@` is the portable or NVC HAL body) and the bench into `work`. `pip install -e .` from the repo root provides the `tbf` console script (`tbf --version` prints the version); `PYTHONPATH=py python -m tbf` works without installing. Public Python imports: `from tbf import run, RunResult, riggen, meta, shrink, fuzz, fault, whatif` and `from tbf_flow import flow, run_flows, run_board_flows, SignalCatalog, CustomTransport, UdpPeer, FakePeer, FlowResult, to_card, to_llm, to_html`. Keep `tbf` separate from `probe` at `tbf_abi_v1`.

From the repo root:

```bash
tbf run <tb> --sim nvc
tbf run <tb> --sim nvc --format llm
tbf run <tb> --sim nvc --src path/to/extra.vhd -g g_FAIL=0
tbf env doctor --format json
tbf flow <spec.py> --sim nvc --tb <tb> --format card --html report.html
./run.sh nvc <tb>
```

The commands are `run`, `signoff` (alias of `verify signoff`), `flow`, `daemon`, `gen {tb|shadow|rig|regs|psl|signals|init}`, `verify {fuzz|shrink|fault|metamorphic|whatif|rewind|formal|bisect|xsim|gate|signoff|probe|cdc|chaos|slice|diff|fix|mine|hw-replay|eq|close}`, `configs {show|sweep|run}`, `cosim serve`, and `env {sims|cache|sources|doctor|completion}`. Bare `tbf` / `tbf verify` print a project-aware quickstart with recommended commands, `TbfArgumentParser` / bench lookup print `Did you mean` typo hints, `--format card` appends `try next:` follow-up commands on failures, and `tbf env completion [bash|zsh|fish|powershell] [--install]` installs dynamic `<Tab>` completion. `tbf env cache --memo` lists verdict-memo key and record counts. A bare VHDL `assert`/`report` at severity error or failure that is not a tbf check fails the run unless you pass `--allow-assert` (or `TBF_ALLOW_ASSERT` / `allow_assert:` in `.tbf.yaml`). `<tb>` is positional; `--tb` and `--outdir` are deprecated aliases (`-o/--out` is the output flag). Old verbs `sims`, `cache`, `new`, `riggen`, `meta`, `shrink`, `fuzz`, `fault`, and `mutate` still work and print a deprecation note on stderr. `python -m tbf_flow` is `tbf flow`. `python -m tbf_cosim run` is unchanged. `tbf gen signals --rig rig.yaml --pkg pkg.vhd --signals sigs.csv --python out.py --vhdl out_pkg.vhd --list` generates typed Python signal stubs and NVC+GHDL VHDL helpers from `SignalCatalog`. `tbf gen psl rig.yaml` emits PSL comments for forbid, window, stable, and quiet_window monitors. `tbf gen rig rig.yaml --emit-psl` and `tbf riggen rig.yaml --emit-psl` emit that same text; without the flag, `gen rig` / `riggen` still emit VHDL (supporting `axil`/`apb`/`custom` legacy BFM endpoints, `glitch` monitors, external-name `taps:`, and preserved `-- tbf:user_decls_*` / `-- tbf:user_code_*` regions). See [VERIFY.md](../guides/VERIFY.md#tbf-verify-formal) and [SEQUENCES.md](../guides/SEQUENCES.md).

`tbf run --netlist ghdl|quartus` swaps the DUT for a post-synth netlist and lints per-entity line counts (`--bloat-limit`, `--bloat-fail`, `--netlist-entity`). See [VERIFY.md](../guides/VERIFY.md#tbf-n2-post-synthesis---netlist-and-the-bloat-linter). `tbf verify metamorphic --law dirty-reset|clock-skew|backpressure|generic-sweep|cross-sim|rtl-vs-synth` compares a baseline universe to perturbed ones with no golden model and accepts `--format human|llm|json`. See [VERIFY.md](../guides/VERIFY.md#tbf-n1-oracle-free-metamorphic-testing). `tbf verify whatif` (alias `tbf whatif`, not deprecated) searches the causal cone for one force that flips FAIL to PASS, and with `--sim forkline` delegates to `forkline why` CoW root-cause localization. See [VERIFY.md](../guides/VERIFY.md#tbf-verify-whatif). `tbf verify fault <tb> --campaign --dut FILE [--with-tb TB] [--sims a,b] [--ops ...] [--budget N] [--min-score P]` writes `campaign.json` and `campaign.html` with a mutation score per bench, `unchecked`/`unexercised` survivors and, on fork NVC, the `unobserved` signals; with `--sim forkline`, dispatches to native `forkline fault` / `forkline mutate` (plus `--elim-equiv` solver proving). `tbf verify fuzz --sim forkline` drives `forkline fuzz` with optional `--oracle nvc|ghdl` replay. `tbf verify cdc`, `chaos`, `slice`, `diff`, `fix`, `mine`, `hw-replay`, `eq`, and `close` expose Forkline CDC, CoW X-prop/RDW, backward causal slicing, golden/faulty timeline diff, CEGAR repair, invariant mining, silicon capture replay, equivalence checking, and SMT coverage closure (plus `tbf verify probe --sim forkline` native debug), each emitting compact `<=12`-line `--format llm` digests with RTL `file:line` and `src:` snippets where applicable. `tbf verify signoff [tb] [--dut FILE] [--stages ...] [--discover] [--affected-since REF] [--tag TAG] [--include-skipped]` runs sequential multi-stage sign-off (`run`+triage, `xsim`, `cdc`, `chaos`, `adequacy`, `formal`, optional `fuzz`) into `tbf_signoff.json` and a `<=15`-line `--format llm` digest (with localized RTL `file:line` + `src:`); in `.tbf.yaml` workspaces (supporting `signoff:`, `dut:`, `dut_top:`) it auto-resolves the VHDL DAG, infers a single DUT, and supports batch `--discover` / `--affected-since` via CLI or `tbf_signoff` MCP (`tbf_signoff_workspace.json`); compile/parse errors across NVC, GHDL, Questa, and Forkline normalize into `compile_diagnostics` (`file`, `line`, `col`, `code`, `snippet`, `hints`). See [VERIFY.md](../guides/VERIFY.md#tbf-verify-fault---campaign). `tbf verify cover --merge PATH ... [-o merged] [--cobertura PATH] [--html DIR] [--exclude-file PATH] [--per-file] [--relative DIR]` merges `.ncdb` databases on `nvc`/`fork` or `.fcov.json` databases on `forkline` (`forkline cov merge` / `cov report --cobertura`) and exports Cobertura XML (plus HTML on `nvc`/`fork`). `tbf run --rewind` and `tbf verify rewind` (alias `tbf rewind`, not deprecated) soak without waves and replay a failure with `fail.fst` and a cone path (or single-pass `--wave-on-error` + `forkline why` flight-recorder mode on `forkline`). See [VERIFY.md](../guides/VERIFY.md#tbf-rewind). `tbf verify bisect <tb> --sim SIM --good A --bad B` finds the first bad commit and the 1-minimal failing hunks (`--src REL` for harness mode, `--format llm|json`). See [VERIFY.md](../guides/VERIFY.md#tbf-verify-bisect). `tbf verify formal` (alias `tbf formal`, not deprecated) runs sby on a `.sby` file (or Forkline BMC/k-induction with `--sim forkline` / `--psl` / `--prove` / `--target`) and, on FAIL, exports a `tbf_fail` replay, or exports an existing `.yw` / `.vcd` / sby workdir via `--export-sim`. `--check-assumes FORMAL.vhd --trace PATH` evaluates PSL `assume` directives on a canned trace (no sby); a false assume exits 1, a vacuous `A -> B` exits 0 unless `--strict-vacuity`, and a missing signal is `skipped`. See [VERIFY.md](../guides/VERIFY.md#tbf-verify-formal). `tbf verify xsim RESULT RESULT [RESULT...]` compares JUnit XML or `tbf_summary.json` fingerprints (a file, or a directory that contains one). It checks verdict, failure count, and each failure's `test`, `what`, and an 80-character `msg` prefix. `wall_ms`, `sim`, and `sim_version` are not compared. A mismatch exits 1.


`run` flags that exist: `tb` (entity name, `.vhd` file path, `<tb>::<pattern>` sub-test filter, or `<glob>` such as `"tb_*"`), `--sim` (`ghdl`|`nvc`|`fork`|`questa`, plus optional candidate `forkline`; optional: default is env `TBF_SIM`, then `.tbf.yaml` `sim:`, then `questa`, falling back to `nvc` with a stderr note when Questa is missing; multi-simulator options such as `--sims` take one simulator by default and `all` opts in to every installed one), `--accel auto|on|off`, `-g`, `--src` (repeatable; optional when `.tbf.yaml` `sources:`/`libraries:` or workspace auto-DAG resolves `<tb>`), `--workdir`, `--handlers FILE` (repeatable co-sim handlers), `--no-cache`, `--format` (`human`|`llm`|`json`), `-k/--filter PATTERN` (glob/comma filter on `tbf_run("...")` sub-tests), `--list-tests` (list sub-tests in `<tb>` and exit), `--isolate-tests` (run each `tbf_run()` sub-test in its own parallel simulation from one elaboration), `--keep-going` (`stop_on_fail=0` via `tbf_run.cfg`), `--legacy` (Tier-0 plain VHDL runner; auto-enabled when no `tbf` lifecycle package is referenced), `--stop-time DURATION` (simulator stop-time ceiling, or `stop_time:` in `.tbf.yaml`), `--timeout SECONDS` (wall-clock cap; exits 2 on timeout, or `timeout_s:` in `.tbf.yaml`), `--cover`, `--cover-spec FILE`, `--cobertura PATH`, `--discover` (discover and run or `--list` workspace testbenches, writing `workspace_summary.json` and aggregating `--junit-xml` / `--cobertura`), `--tag TAG` (repeatable workspace tag filter), `--include-skipped` (include `skip: true` benches in workspace runs), `--seeds A..B[,N]` with `-j N` and `--seed-generic` (default `g_SEED`; also works with zero re-elaboration via `tbf_run.cfg` when the bench omits `g_SEED`), `--fault-check GEN=VAL` (repeatable; the variant must fail), `--netlist ghdl|quartus`, `--netlist-entity`, `--netlist-timing`, `--bloat-limit N`, `--bloat-fail`, `--rewind` (soak with `TBF_WAVE=0`, then elab-cache replay or Forkline single-pass flight recorder), `--wave [PATH]` (write a waveform; default `<workdir>/fail.fst`, `fail.ghw` on GHDL, `fail.vcd` on Questa), `--gui` (open Surfer or GTKWave near `first_fail_ns` when `causal_cone` is present, else time 0), `--memo` (off by default; reuse a stored verdict when no keyed input changed; `TBF_MEMO=1`; `TBF_MEMO_STATCACHE=0` disables the stat index), `--no-memo` (always run), `--affected-since REF` (skip a bench whose keyed repo files are untouched since `REF`), `--suite run_all` (run the `run_all.sh` case table; `--list` prints case ids). See [VERIFY.md](../guides/VERIFY.md#tbf-verdict-memo). Relative `--src`/`--workdir`/`--handlers` are resolved against the caller's cwd. The CLI does not change the process working directory; simulator subprocesses run with `cwd` set to the repo root. Subcommands: `new`, `sims`, `cache`, `daemon`. `checkpoint <tag> [dir]` is a rig-script command driven by `tbf.ckpt` (Linux `CAP_CKPT` only). `HOME` must be a real home (NVC). Pass with `tbf: PASS`. GHDL/NVC `tbf_finish` uses `std.env.finish(1)` on failure. Questa `vsim` still exits 0; judge `tbf_summary.json` (`totals.failures`, `RESULT`). `tbf-mcp` exposes 19 `--root`-confined tools (`tbf_run`, `tbf_whatif`, `tbf_shrink`, `tbf_metamorphic`, `tbf_fault`, `tbf_adequacy`, `tbf_discover`, `tbf_doctor`, `tbf_cover`, `tbf_probe`, `tbf_cdc`, `tbf_chaos`, `tbf_fuzz`, `tbf_rewind`, `tbf_slice`, `tbf_fix`, `tbf_formal`, `tbf_eq`, `tbf_signoff`) across all simulators including `forkline`.

`tbf run --wave [PATH]` asks the simulator for a waveform and records that path in `artifacts.wave_file` (the file itself when the simulator writes it). NVC and fork pass `--wave=PATH` (fork also keeps `--wave-on-error=20us` when waves are on). GHDL uses `--wave` for `.ghw`, `--vcd` for `.vcd`, and `--fst` for `.fst`. Questa records a VCD from the `vsim -do` script and is not required for the Linux run. `--gui` opens Surfer when `surfer` is on `PATH` (`surfer WAVE -C '...'`), otherwise GTKWave (`gtkwave -S tbf_gui.tcl WAVE`). With a `causal_cone`, the view is a 1 us window around `first_fail_ns` (clamped at 0) and the cone signals are added. Without a cone the view starts at time 0. A missing viewer, or no display, prints that command on stderr and does not change the run status. `TBF_WAVE_VIEWER=surfer|gtkwave` picks the viewer. `TBF_GUI_LAUNCH=0` prints the command and does not start the process. `--gui` without `--wave` still requests the default wave.

## Signatures (package declarations)

`tbf_pkg` (`tbf_init` is optional; calling any `check_*`, `tbf_run`, or `tbf_finish` auto-initializes from `tbf_run.cfg` when present):

```vhdl
procedure tbf_init (suite : string; stop_on_fail : boolean := true; json_file : string := "tbf_summary.json"; seed : integer := 1; allow_no_checks : boolean := false);
procedure tbf_set_seed (s : integer);
impure function tbf_seed return integer;
impure function tbf_test_seed return integer;
procedure tbf_test (name : string);
impure function tbf_run (name : string) return boolean;  -- filterable/isolatable sub-test block (`if tbf_run("x") then ... end if;`)
impure function tbf_data_dir return string;              -- data dir from tbf_run.cfg when set
procedure tbf_trace (msg : string);
procedure tbf_info (msg : string);
procedure tbf_warn (msg : string);
function tbf_str (v : integer) return string;          -- also std_logic, std_logic_vector, boolean, time, real
procedure tbf_fail (msg : string);
procedure tbf_write_summary;                           -- emit tbf_summary.json without calling std.env.finish
procedure tbf_finish;
-- check_eq(actual, expected, what := "") for slv/slv, slv/natural, unsigned/unsigned,
-- unsigned/natural, signed/signed, signed/integer, integer, std_logic, boolean, string, time.
procedure check_ne (actual : std_logic_vector; expected : std_logic_vector; what : string := "");
procedure check_ne (actual : integer; expected : integer; what : string := "");
procedure check_ne (actual : std_logic; expected : std_logic; what : string := "");
procedure check_true (cond : boolean; what : string := "");
procedure check_false (cond : boolean; what : string := "");
procedure check_near (actual : real; expected : real; tol : real; what : string := "");
procedure check_in_range (actual : integer; lo : integer; hi : integer; what : string := "");
procedure await_rising (signal clk : in std_logic);
procedure await_falling (signal clk : in std_logic);
procedure await_cycles (signal clk : in std_logic; n : natural);
procedure wait_until_eq (signal clk : in std_logic; signal s : in std_logic; value : std_logic; timeout : time; what : string := "");
procedure wait_until_eq (signal clk : in std_logic; signal s : in std_logic_vector; value : std_logic_vector; timeout : time; what : string := "");
procedure wait_until_eq (signal clk : in std_logic; signal s : in integer; value : integer; timeout : time; what : string := "");
procedure tbf_fork (n : natural);
procedure tbf_task_done;
procedure tbf_join (timeout : time; poll : time := 10 ns);
procedure tbf_await_test (signal clk : in std_logic; name : string);
procedure tbf_watchdog (limit : time);   -- concurrent: tbf_watchdog(2 ms);
procedure tbf_clk_gen (signal clk : out std_logic; period : time);
procedure tbf_reset (signal rst : out std_logic; signal clk : in std_logic; cycles : positive := 4; active : std_logic := '1');
-- tbf_reset_flow (tbf_reset_pkg): default disarms monitors first, then pulses rst.
-- subtype t_ps is time; tbf_to_ns, tbf_ps_frac (JSON t_ns stays integer ns).
```

`tbf_queue_pkg` protected `t_tbf_sb` (declare `shared variable sb : t_tbf_sb;`): `init(name)`, `expect(v)`, `actual(v, what := "")`, `check_empty(what := "")`, `no_drain_at_finish`, `matched`, `mismatched`, `pending`. Queue: `push`, `pop`, `peek`, `size`, `is_empty`, `clear`, `total_pushed`.

`tbf_wb_pkg`: records `t_tbf_wb_m2s` (`cyc,stb,we,addr,wdata,sel`) and `t_tbf_wb_s2m` (`ack,rdata`); idle constants `c_tbf_wb_idle`, `c_tbf_wb_s2m_idle`. `sel` is `std_logic_vector(3 downto 0)`, default `"1111"` on writes and reads. Flat-pin overloads (`tbf_wb_write(clk, cyc, stb, we, [sel,] addr, wdata, ack, reg_addr, data, ...)`, `tbf_wb_read`, `tbf_wb_expect`) accept unconstrained `addr`/`wdata`/`rdata` signals directly for legacy wiring without records. Bursts: `tbf_wb_write_burst` / `tbf_wb_read_burst` (`t_tbf_wb_data` or `integer_vector`) and `tbf_wb_burst`. `pipelined` defaults false (each beat held until its ack). Singles are always classic. `pipelined => true` is for a B4 slave. See `docs/guides/TASKS.md`.

```vhdl
procedure tbf_wb_write (signal clk : in std_logic; signal m2s : out t_tbf_wb_m2s; signal s2m : in t_tbf_wb_s2m; addr : natural; data : std_logic_vector(31 downto 0); timeout : natural := 64; what : string := "");
procedure tbf_wb_write (signal clk : in std_logic; signal m2s : out t_tbf_wb_m2s; signal s2m : in t_tbf_wb_s2m; addr : natural; data : natural; timeout : natural := 64; what : string := "");
procedure tbf_wb_read (signal clk : in std_logic; signal m2s : out t_tbf_wb_m2s; signal s2m : in t_tbf_wb_s2m; addr : natural; variable data : out std_logic_vector(31 downto 0); timeout : natural := 64; what : string := "");
procedure tbf_wb_expect (signal clk : in std_logic; signal m2s : out t_tbf_wb_m2s; signal s2m : in t_tbf_wb_s2m; addr : natural; expected : std_logic_vector(31 downto 0); mask : std_logic_vector(31 downto 0) := x"FFFFFFFF"; what : string := "");
procedure tbf_wb_expect (signal clk : in std_logic; signal m2s : out t_tbf_wb_m2s; signal s2m : in t_tbf_wb_s2m; addr : natural; expected : natural; mask : std_logic_vector(31 downto 0) := x"FFFFFFFF"; what : string := "");
```

`tbf_wbq_pkg` (one `tbf_wb_serve` driver): `tbf_wbq_write(clk, addr, data, timeout, sel)`, `tbf_wbq_read`, `tbf_wbq_expect`, `tbf_wbq_post_write/post_read` (optional `sel`, default `"1111"`), `tbf_wbq_post_write_burst` / `tbf_wbq_post_read_burst` / `tbf_wbq_write_burst` / `tbf_wbq_read_burst`, `tbf_wbq_wait(clk, txn)`, `tbf_wbq_idle`. The owner runs bursts classic (`pipelined` false).

`tbf_axil_pkg` (32-bit AXI4-Lite master): records `t_tbf_axil_m2s` / `t_tbf_axil_s2m` (`c_tbf_axil_idle`, `c_tbf_axil_s2m_idle`), response constants `c_axil_resp_okay`/`exokay`/`slverr`/`decerr`, `tbf_axil_write(clk, m2s, s2m, addr, data, wstrb := "1111", timeout := 64, what := "", exp_resp := c_axil_resp_okay)`, `tbf_axil_read`, `tbf_axil_expect`, plus flat-pin overloads (`awaddr`, `awvalid`, `awready`, `wdata`, `wstrb`, `wvalid`, `wready`, `bresp`, `bvalid`, `bready` / `araddr`, `arvalid`, `arready`, `rdata`, `rresp`, `rvalid`, `rready`) with unconstrained address widths. `tbf_axilq_pkg` (`tbf_axil_serve`, `tbf_axilq_write/read/expect/post_write/post_read/wait/idle`) provides the deterministic R4/R5 multi-task bus owner.

Also in library `tbf`: `tbf_axis_pkg` (`tbf_axis_send` / `tbf_axis_recv`, `throttle_pct` 0..99), `tbf_sb_pkg` (`t_sb_ooo`), `tbf_uart_pkg`, `tbf_spi_pkg`, `tbf_i2c_pkg`, `tbf_evt_pkg` (timestamped ring, `c_tbf_evt_cap` 4096: `tbf_evt_post`, `tbf_evt_count`, `tbf_evt_dropped`, `tbf_evt_get`, `tbf_evt_find`, `tbf_evt_expect_seq`, `tbf_evt_cursor_reset`, `tbf_evt_delta`, `tbf_evt_dump`, `tbf_evt_clear`). `tbf_mon_pkg` (observation monitors, one concurrent call each, armed by name: `tbf_mon_forbid`, `tbf_mon_window` (cycles or time), `tbf_mon_window_pipe` (in-flight deadline FIFO), `tbf_mon_quiet_window`, `tbf_mon_cycle_time`, `tbf_mon_stable`, `tbf_mon_pulse_width`, `tbf_mon_wb` (Wishbone X/U, handshake, ack timeout), `tbf_mon_axil` (AXI4-Lite ready/valid stability, X/U, stall timeout), `tbf_mon_axis` (AXI-Stream `tdata`/`tlast` stable while `tvalid` is held and `tready` is low, X/U on control, stall timeout); `tbf_mon_arm`/`tbf_mon_disarm`/`tbf_mon_checks`/`tbf_mon_trips`; a trip fails with `mon <name> <kind>: ... (tripped at <t> ns)`). `tbf_ep_pkg` (endpoint contract: `tbf_ep_cmd(name, line)` enqueues without blocking, an endpoint loops on `tbf_ep_pending`/`tbf_ep_take`, marks `tbf_ep_busy`, posts with `tbf_ep_post`; the rig waits with `tbf_ep_wait_idle`/`tbf_ep_wait_all_idle` (they wake on the `tbf_ep_done` doorbell); parse with `tbf_ep_token`/`tbf_ep_int`/`tbf_ep_bytes`). Flows: `docs/guides/hardware/FLOW.md` (endpoints `tbf_ep_uart_tx/rx`, `tbf_ep_wb`, `tbf_ep_axis_src/sink`, `tbf_ep_pin_drv/mon`, `tbf_ep_rmii_tx/rx`; `tbf_rig_run(script)`; Python `tbf_flow`: `@flow`, `run_flows`, `report.to_llm`; `tbf gen rig rig.yaml -o tb.vhd` (alias: `tbf riggen`) writes a rig from YAML (`instances`, `assign`, generic-based monitor windows); a passing endpoint expect counts as a check). `tbf_evt_dump` prints `TBF EVT t_ns=<ns> src=<s> kind=<k> val=<n>` for Python; the counts are not keys in `tbf_summary.json`. Coverage v2 procedures live in `tbf_rand_pkg` (`tbf_cp_bin`, `tbf_cx_def`, `tbf_cov_sample`, `tbf_cov_goal`, `tbf_cov_check`). Adapters under `adapters/` are optional (`docs/start/FROM_VUNIT.md`). `tbf new` is below.

`tbf_task_pkg`: `subtype t_tbf_task is natural`. Job record `t_tbf_job` is `id, kind, arg, arg2`.

```vhdl
procedure tbf_spawn (kind : natural; arg : integer; variable h : out t_tbf_task; name : string := ""; arg2 : integer := 0);
impure function tbf_spawn (kind : natural; arg : integer := 0; name : string := ""; arg2 : integer := 0) return t_tbf_task;
procedure tbf_spawn_after (delay : time; kind : natural; arg : integer; variable h : out t_tbf_task; name : string := ""; arg2 : integer := 0);
procedure tbf_kill (h : t_tbf_task);
procedure tbf_kill_all;
procedure tbf_join (signal clk : in std_logic; h : t_tbf_task; timeout : time := 1 ms);
procedure tbf_join_all (signal clk : in std_logic; timeout : time := 1 ms);
procedure tbf_settle;
procedure tbf_worker_wait (signal clk : in std_logic; variable job : out t_tbf_job);
procedure tbf_worker_done (job : t_tbf_job; result : integer := 0);
procedure tbf_tick (signal clk : in std_logic);
procedure tbf_ticks (signal clk : in std_logic; job : t_tbf_job; n : positive);
procedure tbf_task_here (job : t_tbf_job);
```

`tbf_rand_pkg` protected `t_tbf_rand`: `seed(s)`, `seed_from_suite`, `seed_from_test`, `next31`, `uniform(lo,hi)` (integer, unsigned, signed, slv), `chance`, `weighted`, `uniform_excl`, `normal`, `exponential`, `rand_slv(width)`, `rand_unsigned`, `rand_signed`. `t_tbf_randc`: `init(lo,hi,s:=1)`, `next_value`. `t_tbf_cov`: `add_bin(lo,hi,atleast:=1)`, `hit`, `all_covered`, `pick_uncovered`, `percent`.

`tbf_py_pkg`: `py_init(mode:="", req:="", rsp:="", poll_limit:=0)` (empty args read `tbf_py.cfg`), `py_close`, `pa_int/pa_real/pa_ints/pa_reals/pa_slv/pa_hex/pa_str`, `py_int/py_real/py_bool/py_str/py_raw/py_call(op, args:="")`, `py_ok`, `py_calls`, `py_last_error`. The `tbf run` runner starts the stdlib server when a source mentions `tbf_py_pkg`. `tbf_hal_pkg`: `tbf_hal_caps`, `tbf_hal_has(bit)`, `tbf_hal_wall_ns(lo,hi)`, `tbf_hal_write_u8/i32/f64`, `tbf_hal_read_*`, `tbf_hal_save_u8` / `tbf_hal_load_u8`. See [HAL.md](../design/HAL.md).
`tbf_blob_pkg`: `tbf_blob_put`, `tbf_blob_get`, `tbf_blob_load` / `tbf_blob_save`, `tbf_blob_is_ref` / `tbf_blob_ref_id` (`blob:<id>`). RMII `tx`/`expect` accept `blob:<id>`.
`tbf_evt_pkg`: `tbf_evt_post(..., blob_id:=0)` immediately streams and flushes each event to `tbf_events.jsonl` (`tbf_evt_set_jsonl` redirects or disables `""`, `tbf_evt_flush` flushes/creates the live file, `tbf_evt_dump_jsonl` writes a ring snapshot).
`tbf run --accel auto|on|off` (env `TBF_ACCEL`): selects the HAL body. `auto` uses the NVC body only on fork NVC when `--tbf-abi` is present.
`tbf_binio_pkg`: `tbf_bin_write_i32(path, integer_vector)`, `tbf_bin_read_i32`, `tbf_bin_count`.

## Rules

`stop_on_fail` defaults true: the first mismatch ends the run. Time limits are `time` (`2 us`, `1 ms`). `f_ns` saturates at `integer'high` and returns `-1` for negative time; do not pass a nanosecond count as `integer` into a `time` port. `await_*`, `wait_until_eq`, and `tbf_join` restore the task name. A raw `wait` drops it: call `tbf_task_here(job)` before the next check, or use `tbf_tick` / `tbf_ticks`. `tbf_settle` is `wait for 0 ns` then clears context; call it after an edge before reading `tbf_tasks_running` / `tbf_tasks_queued` (see `docs/guides/TASKS.md`). `tbf_finish` fails the run when zero checks were recorded (`what` `no_checks`) unless `allow_no_checks => true`, and fails each scoreboard that still has expected items (`what` `scoreboard_drain`) unless that board called `no_drain_at_finish` or `check_empty`.

`tbf_summary.json` schema v2 keys: `suite`, `seed`, `schema_version` (2), `tests[]` (`name`, `test_seed`, `status`, `checks`, `failures`, `t_start_ns`, `t_end_ns`), `failures[]` (`test`, `task`, `t_ns`, `what`, `expected`, `actual`, `msg`), `totals` (`tests`, `checks`, `failures`, `passed_tests`), `first_fail_ns` (`-1` if none), `recent_events[]` (`t_ns`, `test`, `task`, `msg`), `trace_total`, `warnings`. On compile/elaboration failures, `<workdir>/compile.log` preserves full compiler output, `artifacts.compile_log` points to it, `compile_diagnostics` (`stage`, `command`, `total_errors`, `cascade_count`, `diagnostics[]` with `file`, `line`, `col`, `message`, `notes`, `hints`, `related_decl`, `is_cascade`) is attached to `tbf_summary.json`, and `-v`/`--verbose` streams raw compiler output in `card` mode; simulator panics, assertions, segfaults, or aborts are classified as `stage: "sim_crash"` (`severity: "fatal"`, exit code `2`) rather than user VHDL errors. Optional, omitted when unknown: `causal_cone` (`signal`, `depth`, `events[]` with `signal`, `process`, `file`, `line`, `old`, `new`, `time_fs`, `time_ps`, `delta`) and `x_guard` (`tripped`, `signal`, `time_fs`, `time_ps`, `delta`, `file`, `line`, optional `drive_file` / `drive_line`). `--format llm` prints `cone:` (up to three events) and one `x_guard:` line only when those objects are present. An optional `counterfactual` object adds a `counterfactual:` section (a `PROVEN TRIGGER` or `NO TRIGGER` line, plus a tried-count line when interventions exist). Cone, x_guard, and counterfactual share the 18-line cap. A missing counterfactual adds no lines. A pass without cone, x_guard, or counterfactual stays one line. `counterfactual` keys: `proven`, `trigger`, `kind`, `fail_ns`, `window_ns`, `line`, `suspects`, `interventions[]` (`signal`, `kind`, `verdict`, `wall_s`), `mode` (`elab-cache`, `mutate`, or `none`), `shrink_script`, `wall_s`.

## Templates

```vhdl
-- template: tb_llm_wb
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_wb_pkg.all;
entity tb_llm_wb is
end entity tb_llm_wb;
architecture RTL of tb_llm_wb is
  signal w_Clk : std_logic := '0';
  signal w_M2s : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal w_S2m : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;
  signal r_Mem : std_logic_vector(31 downto 0) := (others => '0');
  signal r_Ack : std_logic := '0';
begin
  tbf_clk_gen(w_Clk, 10 ns);
  tbf_watchdog(100 us);
  p_Slave : process (w_Clk)
  begin
    if rising_edge(w_Clk) then
      r_Ack <= '0';
      if w_M2s.cyc = '1' and w_M2s.stb = '1' and r_Ack = '0' then
        if w_M2s.we = '1' then
          r_Mem <= w_M2s.wdata;
        end if;
        r_Ack <= '1';
      end if;
    end if;
  end process p_Slave;
  w_S2m.ack <= r_Ack;
  w_S2m.rdata <= r_Mem;
  p_Main : process
  begin
    tbf_init("tb_llm_wb");
    await_cycles(w_Clk, 2);
    tbf_test("write_read");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 0, x"A5A5A5A5");
    tbf_wb_expect(w_Clk, w_M2s, w_S2m, 0, x"A5A5A5A5", what => "mem");
    tbf_finish;
    wait;
  end process p_Main;
end architecture RTL;
```

```vhdl
-- template: tb_llm_rand
library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_queue_pkg.all;
use tbf.tbf_rand_pkg.all;
entity tb_llm_rand is
end entity tb_llm_rand;
architecture RTL of tb_llm_rand is
  shared variable sb : t_tbf_sb;
begin
  p_Main : process
    variable r : t_tbf_rand;
    variable b : std_logic_vector(7 downto 0);
  begin
    tbf_init("tb_llm_rand", seed => 1);
    sb.init("stream");
    tbf_test("echo");
    r.seed_from_test;
    for i in 1 to 4 loop
      b := r.rand_slv(8);
      sb.expect(b);
      sb.actual(b, "echo");
    end loop;
    sb.check_empty("stream");
    tbf_finish;
    wait;
  end process p_Main;
end architecture RTL;
```

```vhdl
-- template: tb_llm_py
library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_py_pkg.all;
entity tb_llm_py is
end entity tb_llm_py;
architecture RTL of tb_llm_py is
begin
  p_Main : process
  begin
    tbf_init("tb_llm_py");
    py_init;
    tbf_test("add");
    check_eq(py_int("ADD", pa_int(20) & pa_int(-5)), 15, "add");
    py_close;
    tbf_finish;
    wait;
  end process p_Main;
end architecture RTL;
```

## tbf configs

`python -m tbf configs show <file.yaml> <profile>` prints resolved generics (`extends`, later wins). `configs sweep <file.yaml> --entity FILE.vhd [--pairwise|--full] [--format json|table]` validates names and types, then prints the covering set. `configs run <tb> <file.yaml> --sim S [--pairwise|--full] [-j N]` runs `tbf run` once per distinct elaboration. A misspelled generic is rejected before any simulator starts. Profile `expect_fail: true` requires that row to fail. Details: [CLI.md](CLI.md#generic-profiles-and-sweeps).

## tbf new

`python -m tbf gen tb <dut.vhd> [--entity NAME] [--out DIR] [--force] [--regs FILE.regs.yaml]` (alias: `tbf new`) parses the entity and writes `tb_<entity>.vhd`. It maps every port, copies generic defaults onto the bench, recognises `i_Clk` / `clk` / `pclk` / `*_clk` / `*_aclk` / `*_pclk`, reset polarity from `i_Rst` vs `i_Rst_n` / `*_rstn` / `*_aresetn` / `presetn`, a Wishbone slave (`i_Cyc` or `cyc_i` style, plus `sel` / `err` / `stall` when present), an AXI4-Lite slave (`awaddr`/`awvalid`/`awready`/`wdata`/`wvalid`/`wready`/`bvalid`/`bready`/`araddr`/`arvalid`/`arready`/`rdata`/`rvalid`/`rready`), AXI-Stream `tvalid` / `tready` / `tdata` / `tlast` groups (`s_` / `m_` / `s_axis_` / `m_axis_`), an APB slave (`paddr`/`psel`/`penable`/`pwrite`/`pwdata`/`pready`/`prdata`, optional `pprot`/`pstrb`/`pslverr`), SPI (`sclk`/`mosi`/`miso`/`cs_n`, including `o_SPI_Clk` style), UART (`tx`/`rx`/`tx_serial`/`rx_serial`), I2C (`scl`/`sda` inout, or split `i_Scl`/`o_Scl`/`i_Sda`/`o_Sda`), and a dual-clock FIFO (`wr_clk`/`rd_clk` plus write and read enable and data). The bench calls `tbf_init`, `tbf_watchdog`, `tbf_clk_gen`, `tbf_reset` when a clock and reset exist, and inside `if tbf_run("sample") then ... end if;` drives one sample group: `tbf_wb_write` / `tbf_wb_expect`, `tbf_axil_write` / `tbf_axil_expect`, `tbf_apb_write` / `tbf_apb_expect`, `tbf_spi_master` or `tbf_spi_expect_mosi`, `tbf_uart_send` / `tbf_uart_expect`, `tbf_i2c_target` plus `tbf_i2c_expect_write`, or a dual-clock FIFO push/pop. AXI-Stream calls are added when those groups exist. Wishbone wins over AXI-Lite, then APB, SPI, UART, I2C, and the FIFO. A protocol is skipped when its `src/tbf_*_pkg.vhd` is not in the tree (the FIFO sample uses `tbf_pkg` only). `g_FAIL` defaults to 0; non-zero runs `check_eq(0, 1, "g_FAIL")`. With `--regs FILE.regs.yaml`, the bench also contains `if tbf_run("reset_defaults")` and expects each readable register's power-on `reset` (default 0) via `tbf_wb_expect` or `tbf_axil_expect` (`wo` is not read back). An existing file is left in place unless `--force`. The command prints a `tbf run` line with `use work.*` units, the DUT, and the new bench as `--src`.
