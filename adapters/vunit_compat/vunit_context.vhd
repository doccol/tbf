--------------------------------------------------------------------------------
-- vunit_context.vhd
-- VHDL-2008 vunit_lib shim: package run_pkg and context vunit_context.
-- No Python vunit. check and check_equal are check_pkg.vhd; this context
-- makes them visible. They call tbf check_true and check_eq.
-- info, debug, warning, error, and failure are logging_pkg.vhd. info and
-- debug call tbf_info. warning calls tbf_warn. error and failure call
-- tbf_fail (TBF FAIL, non-zero exit).
-- test_runner_setup calls tbf_init (allow_no_checks). Its default
-- runner_cfg is runner_cfg_default (VUnit's string). Passing "" still
-- skips the trace.
-- while test_suite / if run("name") forwards each name through tbf_run,
-- which calls tbf_test when the tbf_run.cfg filter matches. The first
-- test_suite iteration only records names and returns false from run(), so
-- an if/elsif chain is visible; later iterations call tbf_run for one name
-- at a time. --list-tests reads the TBF DISCOVER lines tbf_run prints.
-- A bench that never calls run() still gets one test, "main", at cleanup.
-- test_runner_cleanup calls tbf_finish (summary JSON + finish). A check
-- failure is a TBF FAIL; tbf_finish then exits non-zero when failures >= 1.
-- test_runner_watchdog(runner, timeout) is the concurrent VUnit watchdog.
-- If phase is still before cleanup when timeout elapses, it tbf_fails with
-- "Test runner timeout after <time>." and tbf_finish while the sim runs.
-- Analyse into library vunit_lib. tbf run does that for sources under a
-- vunit_compat directory, packages (check_pkg, logging_pkg, run_pkg) before
-- this context.
-- --src takes one file per flag.
--------------------------------------------------------------------------------
package run_pkg is
  type runner_phase_t is (
    runner_phase_entry,
    runner_phase_setup,
    runner_phase_cleanup,
    runner_phase_exit
  );

  type runner_t is record
    phase : runner_phase_t;
  end record;

  -- VUnit run_types_pkg. Visible through vunit_context.
  constant runner_cfg_default : string :=
    "enabled_test_cases : __all__, output path : , active python runner : false";

  -- Visible through vunit_context, same call shape as VUnit:
  -- test_runner_setup(runner, runner_cfg);
  -- while test_suite loop
  --   if run("name") then ... end if;
  -- end loop;
  -- test_runner_cleanup(runner);
  -- test_runner_watchdog(runner, timeout);
  signal runner : runner_t := (phase => runner_phase_entry);

  procedure test_runner_setup(
    signal runner : inout runner_t;
    constant runner_cfg : in string := runner_cfg_default
  );

  procedure test_runner_cleanup(signal runner : inout runner_t);

  -- Mode in: runner_t is unresolved and the test process already drives it.
  -- do_runner_cleanup matches VUnit; fpga-library benches omit it.
  procedure test_runner_watchdog(
    signal runner : in runner_t;
    constant timeout : in time;
    constant do_runner_cleanup : boolean := true
  );

  impure function test_suite return boolean;

  impure function run(name : string) return boolean;

  function output_path(runner_cfg : string) return string;
  function tb_path(runner_cfg : string) return string;
  function active_python_runner(runner_cfg : string) return boolean;
end package run_pkg;

library tbf;
use tbf.tbf_pkg.all;

package body run_pkg is

  type t_phase is (ph_idle, ph_scan, ph_exec, ph_done);
  type t_run_action is (run_record, run_execute, run_skip);

  type t_shim_state is protected
    procedure mark_setup;
    impure function setup_done return boolean;
    impure function saw_run return boolean;
    impure function test_start_time return time;
    impure function suite_continue return boolean;
    impure function classify(name : string) return t_run_action;
  end protected t_shim_state;

  type t_shim_state is protected body
    type t_str_acc is access string;
    type t_name_node;
    type t_name_ptr is access t_name_node;
    type t_name_node is record
      val : t_str_acc;
      nxt : t_name_ptr;
    end record;

    variable v_setup      : boolean := false;
    variable v_saw        : boolean := false;
    variable v_phase      : t_phase := ph_idle;
    variable v_head       : t_name_ptr := null;
    variable v_tail       : t_name_ptr := null;
    variable v_n          : natural := 0;
    variable v_idx        : natural := 0;
    variable v_calls      : natural := 0;
    variable v_test_start : time := 0 ns;

    procedure mark_setup is
    begin
      v_setup := true;
      v_test_start := now;
    end procedure mark_setup;

    impure function setup_done return boolean is
    begin
      return v_setup;
    end function setup_done;

    impure function saw_run return boolean is
    begin
      return v_saw;
    end function saw_run;

    impure function test_start_time return time is
    begin
      return v_test_start;
    end function test_start_time;

    procedure remember(name : string) is
      variable p    : t_name_ptr;
      variable node : t_name_ptr;
    begin
      p := v_head;
      while p /= null loop
        if p.val /= null and p.val.all = name then
          return;
        end if;
        p := p.nxt;
      end loop;
      node := new t_name_node;
      node.val := new string'(name);
      node.nxt := null;
      if v_tail = null then
        v_head := node;
      else
        v_tail.nxt := node;
      end if;
      v_tail := node;
      v_n := v_n + 1;
    end procedure remember;

    impure function active_is(name : string) return boolean is
      variable p : t_name_ptr;
      variable i : natural;
    begin
      p := v_head;
      i := 0;
      while p /= null loop
        if i = v_idx then
          if p.val = null then
            return false;
          end if;
          return p.val.all = name;
        end if;
        i := i + 1;
        p := p.nxt;
      end loop;
      return false;
    end function active_is;

    -- One extra true return after setup walks the loop with run() false so
    -- every if/elsif name is recorded. Each later true return activates one
    -- recorded name. The cap stops a bench that never finishes the loop.
    impure function suite_continue return boolean is
    begin
      v_calls := v_calls + 1;
      if v_calls > 256 then
        v_phase := ph_done;
        return false;
      end if;
      if v_phase = ph_idle then
        v_phase := ph_scan;
        return true;
      elsif v_phase = ph_scan then
        if v_n = 0 then
          v_phase := ph_done;
          return false;
        end if;
        v_phase := ph_exec;
        v_idx := 0;
        return true;
      elsif v_phase = ph_exec then
        v_idx := v_idx + 1;
        if v_idx >= v_n then
          v_phase := ph_done;
          return false;
        end if;
        return true;
      end if;
      return false;
    end function suite_continue;

    impure function classify(name : string) return t_run_action is
    begin
      v_saw := true;
      if v_phase = ph_scan then
        remember(name);
        return run_record;
      elsif v_phase = ph_exec then
        if active_is(name) then
          v_test_start := now;
          return run_execute;
        end if;
        return run_skip;
      end if;
      v_test_start := now;
      return run_execute;
    end function classify;
  end protected body t_shim_state;

  shared variable runner_state : t_shim_state;

  function norm_str(s : string) return string is
    variable r : string(1 to s'length);
    variable p : integer := 1;
  begin
    for i in s'range loop
      r(p) := s(i);
      p := p + 1;
    end loop;
    return r;
  end function norm_str;

  function to_lower_str(s : string) return string is
    variable n : string(1 to s'length) := norm_str(s);
    variable r : string(1 to n'length);
    variable c : character;
  begin
    for i in n'range loop
      c := n(i);
      if c >= 'A' and c <= 'Z' then
        r(i) := character'val(character'pos(c) + 32);
      else
        r(i) := c;
      end if;
    end loop;
    return r;
  end function to_lower_str;

  function trim_spaces(s : string) return string is
    variable n  : string(1 to s'length) := norm_str(s);
    variable lo : integer := 1;
    variable hi : integer := n'length;
  begin
    if n'length = 0 then
      return "";
    end if;
    while lo <= hi and (n(lo) = ' ' or n(lo) = ht) loop
      lo := lo + 1;
    end loop;
    while hi >= lo and (n(hi) = ' ' or n(hi) = ht) loop
      hi := hi - 1;
    end loop;
    if lo > hi then
      return "";
    end if;
    return n(lo to hi);
  end function trim_spaces;

  function unescape_cfg(s : string) return string is
    variable n   : string(1 to s'length) := norm_str(s);
    variable buf : string(1 to s'length);
    variable o   : natural := 0;
    variable i   : integer := 1;
  begin
    while i <= n'length loop
      if i < n'length and ((n(i) = ',' and n(i + 1) = ',') or (n(i) = ':' and n(i + 1) = ':')) then
        o := o + 1;
        buf(o) := n(i);
        i := i + 2;
      else
        o := o + 1;
        buf(o) := n(i);
        i := i + 1;
      end if;
    end loop;
    if o = 0 then
      return "";
    end if;
    return buf(1 to o);
  end function unescape_cfg;

  function ensure_trailing_slash(s : string) return string is
    variable n : string(1 to s'length) := norm_str(s);
  begin
    if n'length = 0 then
      return "./";
    end if;
    if n(n'length) = '/' or n(n'length) = '\' then
      return n;
    end if;
    return n & "/";
  end function ensure_trailing_slash;

  function nonempty_or(s : string; fallback : string) return string is
  begin
    if s'length > 0 then
      return s;
    end if;
    return fallback;
  end function nonempty_or;

  function cfg_get(runner_cfg : string; key : string; fallback : string) return string is
    constant target    : string := to_lower_str(trim_spaces(key));
    variable cfg       : string(1 to runner_cfg'length) := norm_str(runner_cfg);
    variable i         : integer := 1;
    variable ent_start : integer := 1;
    variable ent_end   : integer;
    variable colon_pos : integer;
    variable k         : integer;
  begin
    if cfg'length = 0 then
      return fallback;
    end if;
    while ent_start <= cfg'length + 1 loop
      i := ent_start;
      ent_end := cfg'length;
      while i <= cfg'length loop
        if cfg(i) = ',' then
          if i < cfg'length and cfg(i + 1) = ',' then
            i := i + 2;
            next;
          end if;
          ent_end := i - 1;
          exit;
        end if;
        i := i + 1;
      end loop;

      if ent_end >= ent_start then
        colon_pos := 0;
        k := ent_start;
        while k <= ent_end loop
          if cfg(k) = ':' then
            if k < ent_end and cfg(k + 1) = ':' then
              k := k + 2;
              next;
            end if;
            colon_pos := k;
            exit;
          end if;
          k := k + 1;
        end loop;
        if colon_pos > ent_start then
          if to_lower_str(trim_spaces(unescape_cfg(cfg(ent_start to colon_pos - 1)))) = target then
            return nonempty_or(
              trim_spaces(unescape_cfg(cfg(colon_pos + 1 to ent_end))),
              fallback
            );
          end if;
        end if;
      end if;

      if ent_end = cfg'length then
        exit;
      end if;
      ent_start := ent_end + 2;
    end loop;
    return fallback;
  end function cfg_get;

  procedure test_runner_setup(
    signal runner : inout runner_t;
    constant runner_cfg : in string := runner_cfg_default
  ) is
  begin
    runner.phase <= runner_phase_setup;
    -- allow_no_checks: a setup/cleanup bench with no run() has zero checks.
    tbf_init("vunit_compat", allow_no_checks => true);
    if runner_cfg'length > 0 then
      tbf_trace(runner_cfg);
    end if;
    runner_state.mark_setup;
  end procedure test_runner_setup;

  procedure test_runner_cleanup(signal runner : inout runner_t) is
  begin
    runner.phase <= runner_phase_cleanup;
    if runner_state.setup_done = false then
      tbf_init("vunit_compat", allow_no_checks => true);
      tbf_fail("test_runner_cleanup before test_runner_setup");
    elsif runner_state.saw_run = false then
      tbf_test("main");
    end if;
    runner.phase <= runner_phase_exit;
    tbf_finish;
  end procedure test_runner_cleanup;

  procedure test_runner_watchdog(
    signal runner : in runner_t;
    constant timeout : in time;
    constant do_runner_cleanup : boolean := true
  ) is
    variable v_rem : time;
  begin
    -- Concurrent call: tracks remaining budget relative to the active run()
    -- start time so multi-test benches receive up to ``timeout`` per test.
    loop
      v_rem := timeout - (now - runner_state.test_start_time);
      if v_rem <= 0 ns then
        exit;
      end if;
      wait until runner.phase = runner_phase_cleanup
              or runner.phase = runner_phase_exit
              for v_rem;
      if runner.phase = runner_phase_cleanup
         or runner.phase = runner_phase_exit then
        return;
      end if;
      if now - runner_state.test_start_time >= timeout then
        exit;
      end if;
    end loop;
    tbf_fail("Test runner timeout after " & time'image(timeout) & ".");
    -- tbf_fail already finishes when stop_on_fail is set. If the sim is
    -- still running, finish so the timeout is a non-zero exit.
    if do_runner_cleanup then
      tbf_finish;
    end if;
  end procedure test_runner_watchdog;

  impure function test_suite return boolean is
  begin
    return runner_state.suite_continue;
  end function test_suite;

  impure function run(name : string) return boolean is
  begin
    if runner_state.classify(name) = run_execute then
      return tbf_run(name);
    end if;
    return false;
  end function run;

  function output_path(runner_cfg : string) return string is
  begin
    return ensure_trailing_slash(cfg_get(runner_cfg, "output path", "./"));
  end function output_path;

  function tb_path(runner_cfg : string) return string is
  begin
    return ensure_trailing_slash(cfg_get(runner_cfg, "tb path", "./"));
  end function tb_path;

  function active_python_runner(runner_cfg : string) return boolean is
  begin
    return to_lower_str(cfg_get(runner_cfg, "active python runner", "false")) = "true";
  end function active_python_runner;

end package body run_pkg;

context vunit_context is
  library vunit_lib;
  use vunit_lib.run_pkg.all;
  use vunit_lib.check_pkg.all;
  use vunit_lib.logging_pkg.all;
  use vunit_lib.queue_pkg.all;
  use vunit_lib.integer_array_pkg.all;
end context vunit_context;
