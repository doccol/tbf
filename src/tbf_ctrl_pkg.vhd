--------------------------------------------------------------------------------
-- tbf_ctrl_pkg.vhd
-- Shared bookkeeping for the tbf testbench layer (library tbf).
-- One protected object holds the suite name, the open test, check and failure
-- counts, a capped failure log, the current task context, and the fork/join
-- barrier. A failure copies the task name so a later clear cannot rename it.
-- init and begin_test reset the context to (id 0, empty name). An empty name
-- leaves the TBF FAIL line unchanged; a non-empty name inserts "task=<name> "
-- immediately before "seed=". JSON failures always include "task".
-- JSON is assembled in a textio line inside the protected body. The file
-- itself is written by tbf_finish, because a protected type cannot own a file.
-- Time is passed in by the caller. NVC rejects `now` as a default value.
-- Example: init("tb_timer", true, "tbf_summary.json") then begin_test/end_test.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;

package tbf_ctrl_pkg is

  -- Internal timestamps are picosecond-resolution VHDL time. External logs
  -- and JSON keep integer-nanosecond t_ns / first_fail_ns fields.
  subtype t_ps is time;
  -- Floor of t in nanoseconds. Values past integer'high ns saturate.
  function tbf_to_ns (t : t_ps) return integer;
  -- Remainder of |t| below 1 ns, in picoseconds (0..999).
  function tbf_ps_frac (t : t_ps) return natural;

  type t_tbf_ctrl is protected
    procedure init (suite : string; p_stop_on_fail : boolean; json_file : string; p_seed : integer := 1; p_allow_no_checks : boolean := false);
    procedure set_seed (s : integer);
    impure function seed return integer;
    impure function test_seed return integer;
    procedure begin_test (name : string; t : time);
    procedure end_test (t : time);
    procedure add_check;
    procedure add_fail (what, expected, actual, msg : string; t : time);
    impure function stop_on_fail return boolean;
    impure function fail_count return natural;
    impure function check_count return natural;
    impure function test_count return natural;
    impure function cur_test return string;
    procedure set_task (id : natural; name : string);
    impure function cur_task return string;
    impure function cur_task_id return natural;
    impure function suite_name return string;
    impure function json_file_name return string;
    impure function first_fail_ns return integer;
    procedure trace (msg : string; t : time);
    impure function trace_count return natural;
    impure function json return string;
    procedure fork (n : natural);
    procedure task_done;
    impure function tasks_pending return natural;
    impure function allow_no_checks return boolean;
    procedure add_warn;
    impure function warn_count return natural;
    -- Optional coverage array for tbf_summary.json. Empty clears it.
    -- tbf_rand_pkg fills this; the key is omitted while unset.
    procedure set_coverage (json_array : string);
    procedure sb_register (name : string; id : out natural);
    procedure sb_outstanding (id : natural; n : natural);
    procedure sb_drained (id : natural);
    procedure sb_opt_out (id : natural);
    impure function sb_pending_report return string;
    impure function is_inited return boolean;
    procedure set_stop_on_fail (p_stop : boolean);
    procedure set_allow_no_checks (p_allow : boolean);
    procedure set_filter (p_filter : string);
    impure function filter_str return string;
    procedure set_discover (p_disc : boolean);
    impure function discover_only return boolean;
    procedure set_data_dir (p_dir : string);
    impure function data_dir return string;
    impure function match_filter (p_name : string) return boolean;
  end protected t_tbf_ctrl;

  -- The shared variable is declared in tbf_pkg, which is analysed after this
  -- body. NVC rejects a protected object in the same package specification
  -- (IEEE 1076-2008 14.4.2: the body must already be elaborated).

end package tbf_ctrl_pkg;

package body tbf_ctrl_pkg is

  type t_tbf_ctrl is protected body

    type t_str is access string;

    type t_fail_rec is record
      test     : t_str;
      task     : t_str;
      t_ns     : t_ps;
      what     : t_str;
      expected : t_str;
      actual   : t_str;
      msg      : t_str;
    end record;

    type t_fail_arr is array (natural range <>) of t_fail_rec;
    type t_fail_ptr is access t_fail_arr;

    type t_test_rec is record
      name      : t_str;
      status    : t_str;
      checks    : natural;
      failures  : natural;
      t_start   : time;
      t_end     : time;
      test_seed : integer;
    end record;

    type t_test_arr is array (natural range <>) of t_test_rec;
    type t_test_ptr is access t_test_arr;

    constant c_Fail_Cap   : natural := 256;
    constant c_Trace_Cap  : natural := 32;
    constant c_Trace_Msg  : natural := 120;
    constant c_Sb_Cap     : natural := 32;

    type t_trace_rec is record
      t_stamp : time;
      test    : t_str;
      task    : t_str;
      msg     : t_str;
    end record;

    type t_trace_arr is array (0 to c_Trace_Cap - 1) of t_trace_rec;

    variable v_suite     : t_str := null;
    variable v_json_name : t_str := null;
    variable v_cur       : t_str := null;
    variable v_seed      : integer := 1;
    variable v_cur_test_seed : integer := 1;
    variable v_stop      : boolean := true;
    variable v_checks    : natural := 0;
    variable v_fails     : natural := 0;
    variable v_tests_n   : natural := 0;
    variable v_passed    : natural := 0;
    variable v_first     : time := 0 ns;
    variable v_has_first : boolean := false;
    variable v_open      : boolean := false;
    variable v_cur_checks : natural := 0;
    variable v_cur_fails  : natural := 0;
    variable v_t_start    : time := 0 ns;
    variable v_fail_log   : t_fail_ptr := null;
    variable v_fail_used  : natural := 0;
    variable v_rows       : t_test_ptr := null;
    variable v_row_used   : natural := 0;
    variable v_fork_n     : natural := 0;
    variable v_fork_done  : natural := 0;
    variable v_task       : t_str := null;
    variable v_task_id    : natural := 0;
    variable v_trace      : t_trace_arr;
    variable v_trace_n    : natural := 0;
    variable v_trace_total : natural := 0;
    variable v_js : line;
    variable v_allow_none : boolean := false;
    variable v_warns      : natural := 0;
    variable v_cov        : t_str := null;
    variable v_inited     : boolean := false;
    variable v_filter     : t_str := null;
    variable v_discover   : boolean := false;
    variable v_data_dir   : t_str := null;

    type t_sb_rec is record
      name    : t_str;
      npend   : natural;
      drained : boolean;
      opt_out : boolean;
    end record;

    type t_sb_arr is array (0 to c_Sb_Cap - 1) of t_sb_rec;

    variable v_sb   : t_sb_arr;
    variable v_sb_n : natural := 0;

    procedure p_free (variable p : inout t_str) is
    begin
      if p /= null then
        deallocate(p);
        p := null;
      end if;
    end procedure p_free;

    procedure p_free_trace (idx : natural) is
    begin
      p_free(v_trace(idx).test);
      p_free(v_trace(idx).task);
      p_free(v_trace(idx).msg);
    end procedure p_free_trace;

    function f_head (s : string; n : natural) return string is
      variable tmp : string(1 to s'length);
    begin
      if s'length = 0 or n = 0 then
        return "";
      end if;
      tmp := s;
      if tmp'length <= n then
        return tmp;
      end if;
      return tmp(1 to n);
    end function f_head;

    impure function f_copy (s : string) return t_str is
    begin
      return new string'(s);
    end function f_copy;

    function f_img (n : integer) return string is
      constant raw : string := integer'image(n);
    begin
      if raw'length > 0 and raw(raw'left) = ' ' then
        return raw(raw'left + 1 to raw'right);
      end if;
      return raw;
    end function f_img;

    -- Nanoseconds as a decimal string. Seconds and the remainder are each
    -- converted while they still fit in a 32-bit integer, so a wait past
    -- 2.147 s does not overflow integer(t / 1 ns).
    function f_ns_img (t : time) return string is
      variable whole  : integer;
      variable rem_ns : integer;
      variable n      : integer;
      variable body9  : string(1 to 9);
    begin
      if t < 0 ns then
        return "-" & f_ns_img(-t);
      end if;
      whole := integer(t / 1 sec);
      rem_ns := integer((t - whole * 1 sec) / 1 ns);
      if whole = 0 then
        return f_img(rem_ns);
      end if;
      n := rem_ns;
      for i in 9 downto 1 loop
        body9(i) := character'val(character'pos('0') + (n mod 10));
        n := n / 10;
      end loop;
      return f_img(whole) & body9;
    end function f_ns_img;

    -- Safe only inside 0 .. integer'high ns. Larger values stay out of integer().
    function f_ns (t : time) return integer is
    begin
      if t < 0 ns then
        return -1;
      end if;
      if t > integer'high * 1 ns then
        return integer'high;
      end if;
      return integer(t / 1 ns);
    end function f_ns;

    procedure p_write_acc (variable l : inout line; variable p : inout t_str) is
    begin
      if p /= null then
        write(l, p.all);
      end if;
    end procedure p_write_acc;

    procedure p_say (s : string) is
      variable l : line;
    begin
      write(l, s);
      writeline(output, l);
    end procedure p_say;

    procedure p_grow_fails is
      variable nptr : t_fail_ptr;
      variable ncap : natural;
    begin
      if v_fail_log = null then
        v_fail_log := new t_fail_arr(0 to 7);
        return;
      end if;
      if v_fail_used <= v_fail_log'high then
        return;
      end if;
      ncap := v_fail_log'length * 2;
      if ncap > c_Fail_Cap then
        ncap := c_Fail_Cap;
      end if;
      if ncap <= v_fail_log'length then
        return;
      end if;
      nptr := new t_fail_arr(0 to ncap - 1);
      for i in v_fail_log'range loop
        nptr(i) := v_fail_log(i);
        v_fail_log(i).test := null;
        v_fail_log(i).task := null;
        v_fail_log(i).what := null;
        v_fail_log(i).expected := null;
        v_fail_log(i).actual := null;
        v_fail_log(i).msg := null;
      end loop;
      deallocate(v_fail_log);
      v_fail_log := nptr;
    end procedure p_grow_fails;

    procedure p_grow_rows is
      variable nptr : t_test_ptr;
    begin
      if v_rows = null then
        v_rows := new t_test_arr(0 to 7);
        return;
      end if;
      if v_row_used <= v_rows'high then
        return;
      end if;
      nptr := new t_test_arr(0 to v_rows'length * 2 - 1);
      for i in v_rows'range loop
        nptr(i) := v_rows(i);
        v_rows(i).name := null;
        v_rows(i).status := null;
      end loop;
      deallocate(v_rows);
      v_rows := nptr;
    end procedure p_grow_rows;

    procedure p_json_ch (c : character) is
      constant c_Hex : string := "0123456789abcdef";
      variable p : natural;
    begin
      p := character'pos(c);
      if c = '"' then
        write(v_js, string'("\"""));
      elsif c = '\' then
        write(v_js, string'("\\"));
      elsif c = character'val(10) then
        write(v_js, string'("\n"));
      elsif c = character'val(13) then
        write(v_js, string'("\r"));
      elsif c = character'val(9) then
        write(v_js, string'("\t"));
      elsif p < 32 then
        write(v_js, string'("\u00"));
        write(v_js, c_Hex(p / 16 + 1));
        write(v_js, c_Hex((p mod 16) + 1));
      else
        write(v_js, c);
      end if;
    end procedure p_json_ch;

    procedure p_json_str (s : string) is
    begin
      write(v_js, string'(""""));
      for i in s'range loop
        p_json_ch(s(i));
      end loop;
      write(v_js, string'(""""));
    end procedure p_json_str;

    -- Portable mix of the suite seed and the open test name. Every step stays
    -- inside -2**31+1 .. 2**31-1 so GHDL, NVC and Questa see the same integer.
    impure function test_seed return integer is
      variable h : integer;
    begin
      if not v_open or v_cur = null then
        return v_seed;
      end if;
      h := v_seed;
      if h < 0 then
        h := -h;
      end if;
      if h = 0 then
        h := 1;
      end if;
      for i in v_cur.all'range loop
        h := h rem 67108879;
        h := h * 31 + character'pos(v_cur.all(i));
        if h <= 0 then
          h := h + 2147483562;
        end if;
      end loop;
      if h < 1 then
        h := 1;
      end if;
      return h;
    end function test_seed;

    procedure set_seed (s : integer) is
    begin
      v_seed := s;
    end procedure set_seed;

    impure function seed return integer is
    begin
      return v_seed;
    end function seed;

    procedure init (suite : string; p_stop_on_fail : boolean; json_file : string; p_seed : integer := 1; p_allow_no_checks : boolean := false) is
    begin
      p_free(v_suite);
      p_free(v_json_name);
      p_free(v_cur);
      p_free(v_filter);
      p_free(v_data_dir);
      v_discover := false;
      v_inited := true;
      v_suite := f_copy(suite);
      v_json_name := f_copy(json_file);
      v_seed := p_seed;
      v_cur_test_seed := seed;
      v_stop := p_stop_on_fail;
      v_checks := 0;
      v_fails := 0;
      v_tests_n := 0;
      v_passed := 0;
      v_first := 0 ns;
      v_has_first := false;
      v_open := false;
      v_cur_checks := 0;
      v_cur_fails := 0;
      v_t_start := 0 ns;
      v_fail_used := 0;
      v_row_used := 0;
      v_fork_n := 0;
      v_fork_done := 0;
      p_free(v_task);
      v_task_id := 0;
      for i in v_trace'range loop
        p_free_trace(i);
        v_trace(i).t_stamp := 0 ns;
      end loop;
      v_trace_n := 0;
      v_trace_total := 0;
      v_allow_none := p_allow_no_checks;
      v_warns := 0;
      for i in v_sb'range loop
        p_free(v_sb(i).name);
        v_sb(i).npend := 0;
        v_sb(i).drained := false;
        v_sb(i).opt_out := false;
      end loop;
      v_sb_n := 0;
      if v_fail_log /= null then
        for i in v_fail_log'range loop
          p_free(v_fail_log(i).test);
          p_free(v_fail_log(i).task);
          p_free(v_fail_log(i).what);
          p_free(v_fail_log(i).expected);
          p_free(v_fail_log(i).actual);
          p_free(v_fail_log(i).msg);
        end loop;
      end if;
      if v_rows /= null then
        for i in v_rows'range loop
          p_free(v_rows(i).name);
          p_free(v_rows(i).status);
        end loop;
      end if;
    end procedure init;

    procedure p_ensure_init is
    begin
      if not v_inited then
        init("auto", true, "tbf_summary.json", 1, false);
      end if;
    end procedure p_ensure_init;

    procedure end_test (t : time) is
    begin
      if not v_open then
        return;
      end if;
      v_open := false;
      p_grow_rows;
      if v_cur = null then
        v_rows(v_row_used).name := f_copy("");
      else
        v_rows(v_row_used).name := f_copy(v_cur.all);
      end if;
      v_rows(v_row_used).checks := v_cur_checks;
      v_rows(v_row_used).failures := v_cur_fails;
      v_rows(v_row_used).t_start := v_t_start;
      v_rows(v_row_used).t_end := t;
      v_rows(v_row_used).test_seed := v_cur_test_seed;
      if v_cur_fails > 0 then
        v_rows(v_row_used).status := f_copy("FAIL");
        p_say("[FAIL] " & v_rows(v_row_used).name.all & " (" & f_img(v_cur_checks)
              & " checks, " & f_img(v_cur_fails) & " failures)");
      else
        v_rows(v_row_used).status := f_copy("PASS");
        v_passed := v_passed + 1;
        p_say("[PASS] " & v_rows(v_row_used).name.all & " (" & f_img(v_cur_checks) & " checks)");
      end if;
      v_row_used := v_row_used + 1;
    end procedure end_test;

    procedure begin_test (name : string; t : time) is
    begin
      p_ensure_init;
      if v_open then
        end_test(t);
      end if;
      p_free(v_cur);
      v_cur := f_copy(name);
      p_free(v_task);
      v_task_id := 0;
      v_open := true;
      v_cur_checks := 0;
      v_cur_fails := 0;
      v_t_start := t;
      v_tests_n := v_tests_n + 1;
      v_cur_test_seed := test_seed;
      if v_suite = null then
        p_say("--- TEST " & "." & name & " (test_seed=" & f_img(v_cur_test_seed) & ")");
      else
        p_say("--- TEST " & v_suite.all & "." & name & " (test_seed=" & f_img(v_cur_test_seed) & ")");
      end if;
    end procedure begin_test;

    procedure add_check is
    begin
      p_ensure_init;
      v_checks := v_checks + 1;
      if v_open then
        v_cur_checks := v_cur_checks + 1;
      end if;
    end procedure add_check;

    procedure trace (msg : string; t : time) is
      variable idx : natural;
    begin
      p_ensure_init;
      idx := v_trace_n;
      p_free_trace(idx);
      v_trace(idx).t_stamp := t;
      if v_cur = null then
        v_trace(idx).test := f_copy("");
      else
        v_trace(idx).test := f_copy(v_cur.all);
      end if;
      if v_task = null then
        v_trace(idx).task := f_copy("");
      else
        v_trace(idx).task := f_copy(v_task.all);
      end if;
      v_trace(idx).msg := f_copy(f_head(msg, c_Trace_Msg));
      if v_trace_n = c_Trace_Cap - 1 then
        v_trace_n := 0;
      else
        v_trace_n := v_trace_n + 1;
      end if;
      v_trace_total := v_trace_total + 1;
    end procedure trace;

    impure function trace_count return natural is
    begin
      return v_trace_total;
    end function trace_count;

    procedure add_fail (what, expected, actual, msg : string; t : time) is
      variable l : line;
      variable v_what : line;
      variable v_ns : time;
    begin
      p_ensure_init;
      v_ns := t;
      if not v_has_first then
        v_first := v_ns;
        v_has_first := true;
      end if;
      v_fails := v_fails + 1;
      if v_open then
        v_cur_fails := v_cur_fails + 1;
      end if;
      if v_fail_used < c_Fail_Cap then
        p_grow_fails;
        if v_fail_log /= null and v_fail_used <= v_fail_log'high then
          if v_cur = null then
            v_fail_log(v_fail_used).test := f_copy("");
          else
            v_fail_log(v_fail_used).test := f_copy(v_cur.all);
          end if;
          if v_task_id = 0 or v_task = null then
            v_fail_log(v_fail_used).task := f_copy("");
          else
            v_fail_log(v_fail_used).task := f_copy(v_task.all);
          end if;
          v_fail_log(v_fail_used).t_ns := v_ns;
          v_fail_log(v_fail_used).what := f_copy(what);
          v_fail_log(v_fail_used).expected := f_copy(expected);
          v_fail_log(v_fail_used).actual := f_copy(actual);
          v_fail_log(v_fail_used).msg := f_copy(msg);
          v_fail_used := v_fail_used + 1;
        end if;
      end if;
      if what = "" then
        write(v_what, string'("check"));
      else
        write(v_what, what);
      end if;
      write(l, string'("TBF FAIL "));
      p_write_acc(l, v_suite);
      write(l, string'("."));
      p_write_acc(l, v_cur);
      write(l, string'(" @ "));
      write(l, f_ns_img(v_ns));
      write(l, string'(" ns  "));
      if v_task_id /= 0 and v_task /= null and v_task.all'length > 0 then
        write(l, string'("task="));
        write(l, v_task.all);
        write(l, string'(" "));
      end if;
      write(l, string'("seed="));
      write(l, f_img(v_seed));
      write(l, string'(" test_seed="));
      write(l, f_img(test_seed));
      write(l, string'("  "));
      write(l, v_what.all);
      trace("FAIL " & what, v_ns);
      if expected = "" then
        write(l, string'(": "));
        write(l, actual);
      else
        write(l, string'(": expected "));
        write(l, expected);
        write(l, string'(", got "));
        write(l, actual);
      end if;
      if msg /= "" then
        write(l, string'("  -- "));
        write(l, msg);
      end if;
      report l.all severity error;
      deallocate(l);
      if v_what /= null then
        deallocate(v_what);
      end if;
    end procedure add_fail;

    impure function stop_on_fail return boolean is
    begin
      return v_stop;
    end function stop_on_fail;

    impure function fail_count return natural is
    begin
      return v_fails;
    end function fail_count;

    impure function check_count return natural is
    begin
      return v_checks;
    end function check_count;

    impure function test_count return natural is
    begin
      return v_tests_n;
    end function test_count;

    impure function cur_test return string is
    begin
      if v_cur = null then
        return "";
      end if;
      return v_cur.all;
    end function cur_test;

    procedure set_task (id : natural; name : string) is
    begin
      p_free(v_task);
      v_task_id := id;
      if id = 0 then
        v_task := null;
      else
        v_task := f_copy(name);
      end if;
    end procedure set_task;

    impure function cur_task return string is
    begin
      if v_task = null then
        return "";
      end if;
      return v_task.all;
    end function cur_task;

    impure function cur_task_id return natural is
    begin
      return v_task_id;
    end function cur_task_id;

    impure function suite_name return string is
    begin
      if v_suite = null then
        return "";
      end if;
      return v_suite.all;
    end function suite_name;

    impure function json_file_name return string is
    begin
      if v_json_name = null then
        return "";
      end if;
      return v_json_name.all;
    end function json_file_name;

    impure function first_fail_ns return integer is
    begin
      if not v_has_first then
        return -1;
      end if;
      return f_ns(v_first);
    end function first_fail_ns;

    impure function json return string is
      variable nshow : natural;
      variable idx   : natural;
    begin
      if v_js /= null then
        deallocate(v_js);
      end if;
      write(v_js, string'("{"));
      write(v_js, LF);
      write(v_js, string'("  ""suite"": "));
      if v_suite = null then
        p_json_str("");
      else
        p_json_str(v_suite.all);
      end if;
      write(v_js, string'(","));
      write(v_js, LF);
      write(v_js, string'("  ""seed"": "));
      write(v_js, f_img(v_seed));
      write(v_js, string'(","));
      write(v_js, LF);
      write(v_js, string'("  ""schema_version"": 2,"));
      write(v_js, LF);
      write(v_js, string'("  ""tests"": ["));
      write(v_js, LF);
      for i in 0 to v_row_used - 1 loop
        write(v_js, string'("    {""name"": "));
        p_json_str(v_rows(i).name.all);
        write(v_js, string'(", ""test_seed"": "));
        write(v_js, f_img(v_rows(i).test_seed));
        write(v_js, string'(", ""status"": "));
        p_json_str(v_rows(i).status.all);
        write(v_js, string'(", ""checks"": "));
        write(v_js, f_img(v_rows(i).checks));
        write(v_js, string'(", ""failures"": "));
        write(v_js, f_img(v_rows(i).failures));
        write(v_js, string'(", ""t_start_ns"": "));
        write(v_js, f_ns_img(v_rows(i).t_start));
        write(v_js, string'(", ""t_end_ns"": "));
        write(v_js, f_ns_img(v_rows(i).t_end));
        write(v_js, string'("}"));
        if i /= v_row_used - 1 then
          write(v_js, string'(","));
        end if;
        write(v_js, LF);
      end loop;
      write(v_js, string'("  ],"));
      write(v_js, LF);
      write(v_js, string'("  ""failures"": ["));
      write(v_js, LF);
      for i in 0 to v_fail_used - 1 loop
        write(v_js, string'("    {""test"": "));
        p_json_str(v_fail_log(i).test.all);
        write(v_js, string'(", ""task"": "));
        if v_fail_log(i).task = null then
          p_json_str("");
        else
          p_json_str(v_fail_log(i).task.all);
        end if;
        write(v_js, string'(", ""t_ns"": "));
        write(v_js, f_ns_img(v_fail_log(i).t_ns));
        write(v_js, string'(", ""what"": "));
        p_json_str(v_fail_log(i).what.all);
        write(v_js, string'(", ""expected"": "));
        p_json_str(v_fail_log(i).expected.all);
        write(v_js, string'(", ""actual"": "));
        p_json_str(v_fail_log(i).actual.all);
        write(v_js, string'(", ""msg"": "));
        p_json_str(v_fail_log(i).msg.all);
        write(v_js, string'("}"));
        if i /= v_fail_used - 1 then
          write(v_js, string'(","));
        end if;
        write(v_js, LF);
      end loop;
      write(v_js, string'("  ],"));
      write(v_js, LF);
      write(v_js, string'("  ""totals"": {""tests"": "));
      write(v_js, f_img(v_tests_n));
      write(v_js, string'(", ""checks"": "));
      write(v_js, f_img(v_checks));
      write(v_js, string'(", ""failures"": "));
      write(v_js, f_img(v_fails));
      write(v_js, string'(", ""passed_tests"": "));
      write(v_js, f_img(v_passed));
      write(v_js, string'("},"));
      write(v_js, LF);
      write(v_js, string'("  ""first_fail_ns"": "));
      if v_has_first then
        write(v_js, f_ns_img(v_first));
      else
        write(v_js, string'("-1"));
      end if;
      write(v_js, string'(","));
      write(v_js, LF);
      write(v_js, string'("  ""recent_events"": ["));
      write(v_js, LF);
      nshow := v_trace_total;
      if nshow > c_Trace_Cap then
        nshow := c_Trace_Cap;
        idx := v_trace_n;
      else
        idx := 0;
      end if;
      for k in 0 to nshow - 1 loop
        write(v_js, string'("    {""t_ns"": "));
        write(v_js, f_ns_img(v_trace(idx).t_stamp));
        write(v_js, string'(", ""test"": "));
        if v_trace(idx).test = null then
          p_json_str("");
        else
          p_json_str(v_trace(idx).test.all);
        end if;
        write(v_js, string'(", ""task"": "));
        if v_trace(idx).task = null then
          p_json_str("");
        else
          p_json_str(v_trace(idx).task.all);
        end if;
        write(v_js, string'(", ""msg"": "));
        if v_trace(idx).msg = null then
          p_json_str("");
        else
          p_json_str(v_trace(idx).msg.all);
        end if;
        write(v_js, string'("}"));
        if k /= nshow - 1 then
          write(v_js, string'(","));
        end if;
        write(v_js, LF);
        if idx = c_Trace_Cap - 1 then
          idx := 0;
        else
          idx := idx + 1;
        end if;
      end loop;
      write(v_js, string'("  ],"));
      write(v_js, LF);
      write(v_js, string'("  ""trace_total"": "));
      write(v_js, f_img(v_trace_total));
      write(v_js, string'(","));
      write(v_js, LF);
      write(v_js, string'("  ""warnings"": "));
      write(v_js, f_img(v_warns));
      if v_cov /= null then
        write(v_js, string'(","));
        write(v_js, LF);
        write(v_js, string'("  ""coverage"": "));
        write(v_js, v_cov.all);
      end if;
      write(v_js, LF);
      write(v_js, string'("}"));
      write(v_js, LF);
      if v_js = null then
        return "";
      end if;
      return v_js.all;
    end function json;

    procedure fork (n : natural) is
    begin
      v_fork_n := n;
      v_fork_done := 0;
    end procedure fork;

    procedure task_done is
    begin
      v_fork_done := v_fork_done + 1;
    end procedure task_done;

    impure function tasks_pending return natural is
    begin
      if v_fork_done >= v_fork_n then
        return 0;
      end if;
      return v_fork_n - v_fork_done;
    end function tasks_pending;

    impure function allow_no_checks return boolean is
    begin
      return v_allow_none;
    end function allow_no_checks;

    procedure add_warn is
    begin
      v_warns := v_warns + 1;
    end procedure add_warn;

    procedure set_coverage (json_array : string) is
    begin
      p_free(v_cov);
      if json_array'length > 0 then
        v_cov := f_copy(json_array);
      end if;
    end procedure set_coverage;

    impure function warn_count return natural is
    begin
      return v_warns;
    end function warn_count;

    procedure sb_register (name : string; id : out natural) is
    begin
      if v_sb_n >= c_Sb_Cap then
        id := 0;
        return;
      end if;
      id := v_sb_n;
      p_free(v_sb(id).name);
      if name'length = 0 then
        v_sb(id).name := f_copy("sb" & f_img(id));
      else
        v_sb(id).name := f_copy(name);
      end if;
      v_sb(id).npend := 0;
      v_sb(id).drained := false;
      v_sb(id).opt_out := false;
      v_sb_n := v_sb_n + 1;
    end procedure sb_register;

    procedure sb_outstanding (id : natural; n : natural) is
    begin
      if id >= v_sb_n then
        return;
      end if;
      v_sb(id).npend := n;
      v_sb(id).drained := false;
    end procedure sb_outstanding;

    procedure sb_drained (id : natural) is
    begin
      if id >= v_sb_n then
        return;
      end if;
      v_sb(id).drained := true;
    end procedure sb_drained;

    procedure sb_opt_out (id : natural) is
    begin
      if id >= v_sb_n then
        return;
      end if;
      v_sb(id).opt_out := true;
    end procedure sb_opt_out;

    impure function sb_pending_report return string is
      variable l : line;

      impure function f_take return string is
        impure function f_copy_free return string is
          constant c_N : natural := l'length;
          variable r : string(1 to c_N);
        begin
          r := l.all;
          deallocate(l);
          l := null;
          return r;
        end function f_copy_free;
      begin
        if l = null then
          return "";
        end if;
        if l'length = 0 then
          deallocate(l);
          l := null;
          return "";
        end if;
        return f_copy_free;
      end function f_take;
    begin
      for i in 0 to v_sb_n - 1 loop
        if v_sb(i).name /= null and not v_sb(i).drained and not v_sb(i).opt_out
           and v_sb(i).npend > 0 then
          write(l, f_img(v_sb(i).name.all'length));
          write(l, string'(" "));
          write(l, f_img(v_sb(i).npend));
          write(l, string'(" "));
          write(l, v_sb(i).name.all);
          write(l, LF);
        end if;
      end loop;
      return f_take;
    end function sb_pending_report;

    impure function is_inited return boolean is
    begin
      return v_inited;
    end function is_inited;

    procedure set_stop_on_fail (p_stop : boolean) is
    begin
      p_ensure_init;
      v_stop := p_stop;
    end procedure set_stop_on_fail;

    procedure set_allow_no_checks (p_allow : boolean) is
    begin
      p_ensure_init;
      v_allow_none := p_allow;
    end procedure set_allow_no_checks;

    procedure set_filter (p_filter : string) is
    begin
      p_ensure_init;
      p_free(v_filter);
      if p_filter'length > 0 then
        v_filter := f_copy(p_filter);
      end if;
    end procedure set_filter;

    impure function filter_str return string is
      impure function f_copy_flt return string is
        constant c_N : natural := v_filter.all'length;
        variable r   : string(1 to c_N);
      begin
        r := v_filter.all;
        return r;
      end function f_copy_flt;
    begin
      if v_filter = null or v_filter.all'length = 0 then
        return "";
      end if;
      return f_copy_flt;
    end function filter_str;

    procedure set_discover (p_disc : boolean) is
    begin
      p_ensure_init;
      v_discover := p_disc;
    end procedure set_discover;

    impure function discover_only return boolean is
    begin
      return v_discover;
    end function discover_only;

    procedure set_data_dir (p_dir : string) is
    begin
      p_ensure_init;
      p_free(v_data_dir);
      if p_dir'length > 0 then
        v_data_dir := f_copy(p_dir);
      end if;
    end procedure set_data_dir;

    impure function data_dir return string is
      impure function f_copy_dir return string is
        constant c_N : natural := v_data_dir.all'length;
        variable r   : string(1 to c_N);
      begin
        r := v_data_dir.all;
        return r;
      end function f_copy_dir;
    begin
      if v_data_dir = null or v_data_dir.all'length = 0 then
        return "";
      end if;
      return f_copy_dir;
    end function data_dir;

    function f_glob_one (p_pat : string; p_txt : string) return boolean is
      constant c_PLen : natural := p_pat'length;
      constant c_TLen : natural := p_txt'length;
      variable pat    : string(1 to c_PLen);
      variable txt    : string(1 to c_TLen);
      variable pi     : positive := 1;
      variable ti     : positive := 1;
      variable star_p : natural := 0;
      variable star_t : natural := 0;
    begin
      pat := p_pat;
      txt := p_txt;
      while ti <= c_TLen loop
        if pi <= c_PLen and (pat(pi) = '?' or pat(pi) = txt(ti)) then
          pi := pi + 1;
          ti := ti + 1;
        elsif pi <= c_PLen and pat(pi) = '*' then
          star_p := pi;
          star_t := ti;
          pi := pi + 1;
        elsif star_p /= 0 then
          pi := star_p + 1;
          star_t := star_t + 1;
          ti := star_t;
        else
          return false;
        end if;
      end loop;
      while pi <= c_PLen and pat(pi) = '*' loop
        pi := pi + 1;
      end loop;
      return pi > c_PLen;
    end function f_glob_one;

    function f_match_csv (p_flt : string; p_name : string) return boolean is
      constant c_FLen : natural := p_flt'length;
      variable flt     : string(1 to c_FLen);
      variable start_i : positive := 1;
      variable stop_i  : natural;
      variable a       : positive;
      variable b       : natural;
    begin
      flt := p_flt;
      while start_i <= c_FLen loop
        stop_i := start_i;
        while stop_i <= c_FLen and flt(stop_i) /= ',' loop
          stop_i := stop_i + 1;
        end loop;
        a := start_i;
        b := stop_i - 1;
        while a <= b and flt(a) = ' ' loop
          a := a + 1;
        end loop;
        while b >= a and flt(b) = ' ' loop
          b := b - 1;
        end loop;
        if a <= b and f_glob_one(flt(a to b), p_name) then
          return true;
        end if;
        start_i := stop_i + 1;
      end loop;
      return false;
    end function f_match_csv;

    impure function match_filter (p_name : string) return boolean is
    begin
      if v_filter = null or v_filter.all'length = 0 then
        return true;
      end if;
      return f_match_csv(v_filter.all, p_name);
    end function match_filter;

  end protected body t_tbf_ctrl;

  function tbf_to_ns (t : t_ps) return integer is
  begin
    if t < 0 ns then
      return -tbf_to_ns(-t);
    end if;
    if t >= integer'high * 1 ns then
      return integer'high;
    end if;
    return integer(t / 1 ns);
  end function tbf_to_ns;

  function tbf_ps_frac (t : t_ps) return natural is
    variable u : t_ps;
  begin
    u := t;
    if u < 0 ns then
      u := -u;
    end if;
    return integer((u - (u / 1 ns) * 1 ns) / 1 ps);
  end function tbf_ps_frac;

end package body tbf_ctrl_pkg;
