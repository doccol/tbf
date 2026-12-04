--------------------------------------------------------------------------------
-- tbf_pkg.vhd
-- Sequential test API on top of tbf_ctrl: lifecycle, checks, clock awaits,
-- fork/join, and a concurrent watchdog.
-- A check counts one evaluation. A mismatch records expected/actual text and,
-- when stop_on_fail is true (the default), ends the run immediately so a
-- wave-on-error window still contains the failing edge.
-- tbf_fmt(x"A5") with no metavalue is "0xa5 (165)". Widths under 4 bits are
-- "0b...". Equal-length vector mismatches append " [bits differing: 0]"
-- (index 0 is the LSB) to the actual text.
-- Call tbf_init once, then tbf_test / checks / tbf_finish.
-- await_rising, await_falling, await_cycles, wait_until_eq, tbf_join and
-- tbf_await_test save the task id and name, suspend, then restore them, so a
-- check or failure after the wait still reports task=<name>. Timeout paths
-- leave that context in place and do not clear it before the failure line.
-- tbf_test still clears the task through begin_test: that starts a new test.
-- Inside a task use tbf_tick / tbf_ticks (task package) instead, or call
-- tbf_task_here(job) after any raw wait.
-- The watchdog is a concurrent procedure call: tbf_watchdog(2 ms);
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;
use std.env.all;

library work;
use work.tbf_ctrl_pkg.all;

package tbf_pkg is

  -- Lives here so the protected body in tbf_ctrl_pkg is elaborated first.
  shared variable tbf_ctrl : t_tbf_ctrl;

  -- Re-export of tbf_ctrl_pkg timestamps. Internal values are t_ps; printed
  -- and JSON t_ns fields stay integer nanoseconds.
  -- Use a subtype, not an alias: IEEE 1076-2008 6.6 says an alias of a
  -- physical type also aliases its units, so `use tbf_pkg.all` would make
  -- `ms`/`ns`/`ps` conflict with STANDARD on GHDL 6 ("no declaration for
  -- ms (due to conflicts)"). A subtype declaration does not.
  subtype t_ps is work.tbf_ctrl_pkg.t_ps;
  alias tbf_to_ns is work.tbf_ctrl_pkg.tbf_to_ns[t_ps return integer];
  alias tbf_ps_frac is work.tbf_ctrl_pkg.tbf_ps_frac[t_ps return natural];

  procedure tbf_init (
    suite           : string;
    stop_on_fail    : boolean := true;
    json_file       : string := "tbf_summary.json";
    seed            : integer := 1;
    allow_no_checks : boolean := false
  );
  procedure tbf_set_seed (s : integer);
  impure function tbf_seed return integer;
  impure function tbf_test_seed return integer;
  procedure tbf_test (name : string);
  impure function tbf_run (name : string) return boolean;
  impure function tbf_data_dir return string;
  procedure tbf_trace (msg : string);
  procedure tbf_info (msg : string);
  procedure tbf_warn (msg : string);
  function tbf_str (v : integer) return string;
  function tbf_str (v : std_logic) return string;
  function tbf_str (v : std_logic_vector) return string;
  function tbf_str (v : boolean) return string;
  function tbf_str (v : time) return string;
  function tbf_str (v : real) return string;
  procedure tbf_task_none;
  impure function tbf_current_task return string;
  procedure tbf_fail (msg : string);
  procedure tbf_write_summary;
  procedure tbf_finish;
  impure function tbf_failures return natural;

  function tbf_fmt (v : std_logic_vector) return string;

  procedure check_eq (actual : std_logic_vector; expected : std_logic_vector; what : string := "");
  procedure check_eq (actual : std_logic_vector; expected : natural; what : string := "");
  procedure check_eq (actual : unsigned; expected : unsigned; what : string := "");
  procedure check_eq (actual : unsigned; expected : natural; what : string := "");
  procedure check_eq (actual : signed; expected : signed; what : string := "");
  procedure check_eq (actual : signed; expected : integer; what : string := "");
  procedure check_eq (actual : integer; expected : integer; what : string := "");
  procedure check_eq (actual : std_logic; expected : std_logic; what : string := "");
  procedure check_eq (actual : boolean; expected : boolean; what : string := "");
  procedure check_eq (actual : string; expected : string; what : string := "");
  procedure check_eq (actual : time; expected : time; what : string := "");
  -- Don't-care compare (ieee.numeric_std.std_match): '-' in expected matches
  -- any 0/1/L/H bit; widths must agree. Any U/X/Z/W in actual fails.
  procedure check_match (actual : std_logic_vector; expected : std_logic_vector; what : string := "");
  procedure check_match (actual : unsigned; expected : unsigned; what : string := "");
  procedure check_match (actual : std_logic; expected : std_logic; what : string := "");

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

  procedure wait_until_eq (
    signal clk : in std_logic;
    signal s   : in std_logic;
    value      : std_logic;
    timeout    : time;
    what       : string := ""
  );
  procedure wait_until_eq (
    signal clk : in std_logic;
    signal s   : in std_logic_vector;
    value      : std_logic_vector;
    timeout    : time;
    what       : string := ""
  );
  procedure wait_until_eq (
    signal clk : in std_logic;
    signal s   : in integer;
    value      : integer;
    timeout    : time;
    what       : string := ""
  );

  procedure tbf_fork (n : natural);
  procedure tbf_task_done;
  procedure tbf_join (timeout : time; poll : time := 10 ns);
  procedure tbf_await_test (signal clk : in std_logic; name : string);
  procedure tbf_watchdog (limit : time);
  procedure tbf_clk_gen (signal clk : out std_logic; period : time);
  procedure tbf_reset (
    signal rst : out std_logic;
    signal clk : in std_logic;
    cycles     : positive := 4;
    active     : std_logic := '1'
  );

end package tbf_pkg;

package body tbf_pkg is

  function f_img (n : integer) return string is
    constant raw : string := integer'image(n);
  begin
    if raw'length > 0 and raw(raw'left) = ' ' then
      return raw(raw'left + 1 to raw'right);
    end if;
    return raw;
  end function f_img;

  function f_trim (s : string) return string is
  begin
    if s'length > 0 and s(s'left) = ' ' then
      return s(s'left + 1 to s'right);
    end if;
    return s;
  end function f_trim;

  function f_ns_img (t : time) return string is
    variable whole  : integer;
    variable frac   : integer;
    variable n      : integer;
    variable body9  : string(1 to 9);
  begin
    if t < 0 ns then
      return "-" & f_ns_img(-t);
    end if;
    whole := integer(t / 1 sec);
    frac := integer((t - whole * 1 sec) / 1 ns);
    if whole = 0 then
      return f_img(frac);
    end if;
    n := frac;
    for i in 9 downto 1 loop
      body9(i) := character'val(character'pos('0') + (n mod 10));
      n := n / 10;
    end loop;
    return f_img(whole) & body9;
  end function f_ns_img;

  function f_is_01 (v : std_logic_vector) return boolean is
  begin
    for i in v'range loop
      if v(i) /= '0' and v(i) /= '1' then
        return false;
      end if;
    end loop;
    return true;
  end function f_is_01;

  function f_hex (v : std_logic_vector) return string is
    constant c_Hex : string := "0123456789abcdef";
    constant c_Nibs : natural := (v'length + 3) / 4;
    variable b : std_logic_vector(v'length - 1 downto 0);
    variable padded : std_logic_vector(c_Nibs * 4 - 1 downto 0) := (others => '0');
    variable s : string(1 to c_Nibs);
    variable nibble : natural;
    variable bad : boolean;
    variable bit_i : natural;
  begin
    if v'length = 0 then
      return "";
    end if;
    b := v;
    padded(b'length - 1 downto 0) := b;
    for k in 0 to c_Nibs - 1 loop
      bad := false;
      nibble := 0;
      for bit in 3 downto 0 loop
        bit_i := (c_Nibs - 1 - k) * 4 + bit;
        if padded(bit_i) /= '0' and padded(bit_i) /= '1' then
          bad := true;
        elsif padded(bit_i) = '1' then
          nibble := nibble + 2 ** bit;
        end if;
      end loop;
      if bad then
        s(k + 1) := 'X';
      else
        s(k + 1) := c_Hex(nibble + 1);
      end if;
    end loop;
    return s;
  end function f_hex;

  function tbf_fmt (v : std_logic_vector) return string is
    variable b : std_logic_vector(v'length - 1 downto 0);
    variable bits : string(1 to v'length);
  begin
    if v'length = 0 then
      return "0x";
    end if;
    b := v;
    if v'length < 4 then
      for i in b'range loop
        bits(b'high - i + 1) := std_logic'image(b(i))(2);
      end loop;
      return "0b" & bits;
    end if;
    if v'length <= 31 and f_is_01(b) then
      return "0x" & f_hex(b) & " (" & f_img(to_integer(unsigned(b))) & ")";
    end if;
    return "0x" & f_hex(b);
  end function tbf_fmt;

  impure function f_bit_diff (actual, expected : std_logic_vector) return string is
    variable a : std_logic_vector(actual'length - 1 downto 0);
    variable e : std_logic_vector(expected'length - 1 downto 0);
    variable l : line;
    variable any : boolean := false;
    variable s : line;

    -- Nested so r can be constrained from s'length without a sequential
    -- block, and without a function formal of mode inout (GHDL rejects both).
    impure function take_s return string is
      constant n : natural := s'length;
      variable r : string(1 to n);
    begin
      if s = null or n = 0 then
        if s /= null then
          deallocate(s);
          s := null;
        end if;
        return "";
      end if;
      r := s.all;
      deallocate(s);
      s := null;
      return r;
    end function take_s;
  begin
    if actual'length /= expected'length or actual'length = 0 then
      return "";
    end if;
    a := actual;
    e := expected;
    for i in a'high downto 0 loop
      if a(i) /= e(i) then
        if any then
          write(l, string'(","));
        end if;
        any := true;
        write(l, f_img(i));
      end if;
    end loop;
    if not any or l = null then
      return "";
    end if;
    write(s, string'(" [bits differing: "));
    write(s, l.all);
    write(s, string'("]"));
    deallocate(l);
    return take_s;
  end function f_bit_diff;

  function f_with_width (v : std_logic_vector) return string is
  begin
    return tbf_fmt(v) & " [width " & f_img(v'length) & "]";
  end function f_with_width;

  function f_sl (v : std_logic) return string is
  begin
    return std_logic'image(v);
  end function f_sl;

  function f_bool (v : boolean) return string is
  begin
    if v then
      return "true";
    end if;
    return "false";
  end function f_bool;

  function f_fits (n : natural; len : natural) return boolean is
  begin
    if len >= 31 then
      return true;
    end if;
    if len = 0 then
      return false;
    end if;
    return n < 2 ** len;
  end function f_fits;

  procedure p_parse_int (s : string; val : out integer; ok : out boolean) is
    constant c_Len : natural := s'length;
    variable txt   : string(1 to c_Len);
    variable idx   : positive := 1;
    variable neg   : boolean := false;
    variable acc   : integer := 0;
    variable d     : integer;
    variable any_d : boolean := false;
  begin
    val := 0;
    ok := false;
    if c_Len = 0 then
      return;
    end if;
    txt := s;
    if txt(1) = '-' then
      neg := true;
      idx := 2;
    elsif txt(1) = '+' then
      idx := 2;
    end if;
    while idx <= c_Len loop
      if txt(idx) < '0' or txt(idx) > '9' then
        return;
      end if;
      d := character'pos(txt(idx)) - character'pos('0');
      if acc > (integer'high - d) / 10 then
        return;
      end if;
      acc := acc * 10 + d;
      any_d := true;
      idx := idx + 1;
    end loop;
    if not any_d then
      return;
    end if;
    if neg then
      val := -acc;
    else
      val := acc;
    end if;
    ok := true;
  end procedure p_parse_int;

  procedure p_apply_cfg_kv (k : string; v : string; explicit_seed : boolean) is
    variable parsed : integer;
    variable good   : boolean;
  begin
    if k = "force_seed" then
      p_parse_int(v, parsed, good);
      if good then
        tbf_ctrl.set_seed(parsed);
      end if;
    elsif k = "seed" then
      if not explicit_seed then
        p_parse_int(v, parsed, good);
        if good then
          tbf_ctrl.set_seed(parsed);
        end if;
      end if;
    elsif k = "stop_on_fail" then
      if v = "0" or v = "false" or v = "FALSE" then
        tbf_ctrl.set_stop_on_fail(false);
      elsif v = "1" or v = "true" or v = "TRUE" then
        tbf_ctrl.set_stop_on_fail(true);
      end if;
    elsif k = "allow_no_checks" then
      if v = "0" or v = "false" or v = "FALSE" then
        tbf_ctrl.set_allow_no_checks(false);
      elsif v = "1" or v = "true" or v = "TRUE" then
        tbf_ctrl.set_allow_no_checks(true);
      end if;
    elsif k = "filter" then
      tbf_ctrl.set_filter(v);
    elsif k = "discover" then
      if v = "1" or v = "true" or v = "TRUE" then
        tbf_ctrl.set_discover(true);
        tbf_ctrl.set_allow_no_checks(true);
      end if;
    elsif k = "data_dir" then
      tbf_ctrl.set_data_dir(v);
    end if;
  end procedure p_apply_cfg_kv;

  procedure p_parse_cfg_line (raw_line : string; explicit_seed : boolean) is
    constant c_Len : natural := raw_line'length;
    variable txt   : string(1 to c_Len);
    variable stop  : natural := c_Len;
    variable eq_i  : natural := 0;
  begin
    if c_Len = 0 then
      return;
    end if;
    txt := raw_line;
    while stop >= 1 and (txt(stop) = character'val(13) or txt(stop) = character'val(10)) loop
      stop := stop - 1;
    end loop;
    if stop = 0 or txt(1) = '#' then
      return;
    end if;
    for i in 1 to stop loop
      if txt(i) = '=' then
        eq_i := i;
        exit;
      end if;
    end loop;
    if eq_i <= 1 then
      return;
    end if;
    if eq_i = stop then
      p_apply_cfg_kv(txt(1 to eq_i - 1), "", explicit_seed);
    else
      p_apply_cfg_kv(txt(1 to eq_i - 1), txt(eq_i + 1 to stop), explicit_seed);
    end if;
  end procedure p_parse_cfg_line;

  procedure p_apply_run_cfg (explicit_seed : boolean) is
    file f      : text;
    variable st : file_open_status;
    variable l  : line;
  begin
    file_open(st, f, "tbf_run.cfg", read_mode);
    if st /= open_ok then
      return;
    end if;
    while not endfile(f) loop
      readline(f, l);
      if l /= null then
        p_parse_cfg_line(l.all, explicit_seed);
        deallocate(l);
      end if;
    end loop;
    file_close(f);
  end procedure p_apply_run_cfg;

  impure function f_cfg_suite return string is
    file f      : text;
    variable st : file_open_status;
    variable l  : line;

    function f_extract_suite (s : string) return string is
      constant c_N : natural := s'length;
      variable t   : string(1 to c_N);
      variable hi  : natural := c_N;
    begin
      if c_N <= 6 then
        return "";
      end if;
      t := s;
      while hi >= 1 and (t(hi) = character'val(13) or t(hi) = character'val(10)) loop
        hi := hi - 1;
      end loop;
      if hi > 6 and t(1 to 6) = "suite=" then
        return t(7 to hi);
      end if;
      return "";
    end function f_extract_suite;

    impure function f_take_suite return string is
      constant c_S : string := f_extract_suite(l.all);
    begin
      deallocate(l);
      l := null;
      return c_S;
    end function f_take_suite;
  begin
    file_open(st, f, "tbf_run.cfg", read_mode);
    if st /= open_ok then
      return "auto";
    end if;
    while not endfile(f) loop
      readline(f, l);
      if l /= null then
        if f_extract_suite(l.all) /= "" then
          file_close(f);
          return f_take_suite;
        end if;
        deallocate(l);
      end if;
    end loop;
    file_close(f);
    return "auto";
  end function f_cfg_suite;

  procedure p_ensure_ready is
  begin
    if not tbf_ctrl.is_inited then
      tbf_ctrl.init(f_cfg_suite, true, "tbf_summary.json", 1, false);
      p_apply_run_cfg(false);
    end if;
  end procedure p_ensure_ready;

  procedure tbf_write_summary is
    file f : text;
    variable l : line;
    variable st : file_open_status;
    variable content : line;
    variable result : string(1 to 4);

    procedure p_finish_rules is
      variable raw : line;
      variable namelen : integer;
      variable nleft : integer;
      variable ch : character;
      variable good : boolean;
      variable nm : line;
    begin
      raw := new string'(tbf_ctrl.sb_pending_report);
      while raw /= null loop
        read(raw, namelen, good);
        if not good then
          exit;
        end if;
        read(raw, nleft, good);
        if not good then
          exit;
        end if;
        read(raw, ch, good);
        if not good then
          exit;
        end if;
        if namelen > 0 then
          nm := new string(1 to namelen);
          for i in 1 to namelen loop
            read(raw, nm(i), good);
            if not good then
              nm(i) := '?';
            end if;
          end loop;
          tbf_ctrl.add_fail(
            "scoreboard_drain", "", "",
            "scoreboard " & nm.all & ": " & f_img(nleft)
              & " expected items never seen at finish",
            now);
          deallocate(nm);
        end if;
      end loop;
      if raw /= null then
        deallocate(raw);
      end if;
      if tbf_ctrl.filter_str /= "" and tbf_ctrl.test_count = 0
         and tbf_ctrl.fail_count = 0 and not tbf_ctrl.discover_only then
        tbf_ctrl.add_fail(
          "filter_empty", "", "",
          "no test matched filter '" & tbf_ctrl.filter_str & "'",
          now);
      end if;
      if tbf_ctrl.check_count = 0 and tbf_ctrl.fail_count = 0
         and not tbf_ctrl.allow_no_checks then
        tbf_ctrl.add_fail("no_checks", "", "", "test ran 0 checks", now);
      end if;
    end procedure p_finish_rules;
  begin
    p_ensure_ready;
    p_finish_rules;
    tbf_ctrl.end_test(now);
    if tbf_ctrl.fail_count = 0 then
      result := "PASS";
    else
      result := "FAIL";
    end if;
    write(l, string'("TBF SUMMARY suite="));
    write(l, tbf_ctrl.suite_name);
    write(l, string'(" seed="));
    write(l, f_img(tbf_ctrl.seed));
    write(l, string'(" tests="));
    write(l, f_img(tbf_ctrl.test_count));
    write(l, string'(" checks="));
    write(l, f_img(tbf_ctrl.check_count));
    write(l, string'(" failures="));
    write(l, f_img(tbf_ctrl.fail_count));
    write(l, string'(" RESULT="));
    write(l, result);
    writeline(output, l);
    if tbf_ctrl.fail_count > 0 then
      write(l, string'("TBF RESULT FAIL"));
      writeline(output, l);
    end if;
    content := new string'(tbf_ctrl.json);
    file_open(st, f, tbf_ctrl.json_file_name, write_mode);
    if st = open_ok then
      write(l, content.all);
      writeline(f, l);
      file_close(f);
    else
      report "TBF could not open JSON file " & tbf_ctrl.json_file_name severity error;
    end if;
    deallocate(content);
  end procedure tbf_write_summary;

  procedure tbf_finish is
  begin
    tbf_write_summary;
    if tbf_ctrl.fail_count > 0 then
      std.env.finish(1);
    else
      std.env.finish(0);
    end if;
  end procedure tbf_finish;

  procedure tbf_after_fail is
  begin
    if tbf_ctrl.stop_on_fail then
      tbf_finish;
    end if;
  end procedure tbf_after_fail;

  procedure tbf_init (
    suite           : string;
    stop_on_fail    : boolean := true;
    json_file       : string := "tbf_summary.json";
    seed            : integer := 1;
    allow_no_checks : boolean := false
  ) is
  begin
    tbf_ctrl.init(suite, stop_on_fail, json_file, seed, allow_no_checks);
    p_apply_run_cfg(seed /= 1);
  end procedure tbf_init;

  procedure tbf_set_seed (s : integer) is
  begin
    p_ensure_ready;
    tbf_ctrl.set_seed(s);
  end procedure tbf_set_seed;

  impure function tbf_seed return integer is
  begin
    p_ensure_ready;
    return tbf_ctrl.seed;
  end function tbf_seed;

  impure function tbf_test_seed return integer is
  begin
    p_ensure_ready;
    return tbf_ctrl.test_seed;
  end function tbf_test_seed;

  procedure tbf_test (name : string) is
  begin
    p_ensure_ready;
    tbf_ctrl.begin_test(name, now);
    tbf_ctrl.trace("test " & name, now);
  end procedure tbf_test;

  impure function tbf_run (name : string) return boolean is
    variable l : line;
  begin
    p_ensure_ready;
    tbf_ctrl.end_test(now);
    if tbf_ctrl.discover_only then
      write(l, string'("TBF DISCOVER "));
      write(l, name);
      writeline(output, l);
      return false;
    end if;
    if not tbf_ctrl.match_filter(name) then
      return false;
    end if;
    tbf_test(name);
    return true;
  end function tbf_run;

  impure function tbf_data_dir return string is
  begin
    p_ensure_ready;
    return tbf_ctrl.data_dir;
  end function tbf_data_dir;

  procedure tbf_trace (msg : string) is
  begin
    p_ensure_ready;
    tbf_ctrl.trace(msg, now);
  end procedure tbf_trace;

  procedure p_note (kind : string; msg : string) is
    variable l : line;
  begin
    p_ensure_ready;
    write(l, string'("TBF "));
    write(l, kind);
    write(l, string'(" "));
    write(l, tbf_ctrl.suite_name);
    write(l, string'("."));
    write(l, tbf_ctrl.cur_test);
    write(l, string'(" @ "));
    write(l, f_ns_img(now));
    write(l, string'(" ns  "));
    write(l, msg);
    writeline(output, l);
    tbf_ctrl.trace(kind & " " & msg, now);
  end procedure p_note;

  procedure tbf_info (msg : string) is
  begin
    p_note("INFO", msg);
  end procedure tbf_info;

  procedure tbf_warn (msg : string) is
  begin
    p_ensure_ready;
    tbf_ctrl.add_warn;
    p_note("WARN", msg);
  end procedure tbf_warn;

  function tbf_str (v : integer) return string is
  begin
    return f_img(v);
  end function tbf_str;

  function tbf_str (v : std_logic) return string is
  begin
    return std_logic'image(v);
  end function tbf_str;

  function tbf_str (v : std_logic_vector) return string is
  begin
    return tbf_fmt(v);
  end function tbf_str;

  function tbf_str (v : boolean) return string is
  begin
    return f_trim(boolean'image(v));
  end function tbf_str;

  function tbf_str (v : time) return string is
  begin
    return f_ns_img(v);
  end function tbf_str;

  function tbf_str (v : real) return string is
  begin
    return f_trim(real'image(v));
  end function tbf_str;

  procedure tbf_task_none is
  begin
    tbf_ctrl.set_task(0, "");
  end procedure tbf_task_none;

  impure function tbf_current_task return string is
  begin
    return tbf_ctrl.cur_task;
  end function tbf_current_task;

  procedure tbf_fail (msg : string) is
  begin
    p_ensure_ready;
    tbf_ctrl.add_fail("", "", msg, "", now);
    tbf_after_fail;
  end procedure tbf_fail;

  impure function tbf_failures return natural is
  begin
    return tbf_ctrl.fail_count;
  end function tbf_failures;

  procedure p_add_check is
  begin
    p_ensure_ready;
    tbf_ctrl.add_check;
  end procedure p_add_check;

  procedure check_eq (actual : std_logic_vector; expected : std_logic_vector; what : string := "") is
  begin
    p_add_check;
    if actual'length /= expected'length then
      tbf_ctrl.add_fail(what, f_with_width(expected), f_with_width(actual), "", now);
      tbf_after_fail;
    elsif actual /= expected then
      tbf_ctrl.add_fail(what, tbf_fmt(expected), tbf_fmt(actual) & f_bit_diff(actual, expected), "", now);
      tbf_after_fail;
    end if;
  end procedure check_eq;

  procedure check_eq (actual : std_logic_vector; expected : natural; what : string := "") is
    variable exp_s : line;
    variable act_s : line;
  begin
    p_add_check;
    -- numeric_std "=" (unsigned, natural) handles any width, including 32+
    -- bit buses; a 31-bit to_integer limit used to fail every wide compare.
    if f_is_01(actual) and actual'length > 0 and f_fits(expected, actual'length)
       and unsigned(actual) = expected then
      return;
    end if;
    if f_fits(expected, actual'length) and actual'length > 0 then
      write(exp_s, tbf_fmt(std_logic_vector(to_unsigned(expected, actual'length))));
    else
      write(exp_s, f_img(expected));
    end if;
    write(act_s, tbf_fmt(actual));
    if f_is_01(actual) and actual'length > 0
       and f_fits(expected, actual'length) then
      write(act_s, f_bit_diff(actual, std_logic_vector(to_unsigned(expected, actual'length))));
    end if;
    tbf_ctrl.add_fail(what, exp_s.all, act_s.all, "", now);
    deallocate(exp_s);
    deallocate(act_s);
    tbf_after_fail;
  end procedure check_eq;

  procedure check_eq (actual : unsigned; expected : unsigned; what : string := "") is
  begin
    p_add_check;
    if actual'length /= expected'length then
      tbf_ctrl.add_fail(what, f_with_width(std_logic_vector(expected)), f_with_width(std_logic_vector(actual)), "", now);
      tbf_after_fail;
    elsif actual /= expected then
      tbf_ctrl.add_fail(
        what,
        tbf_fmt(std_logic_vector(expected)),
        tbf_fmt(std_logic_vector(actual)) & f_bit_diff(std_logic_vector(actual), std_logic_vector(expected)),
        "",
        now
      );
      tbf_after_fail;
    end if;
  end procedure check_eq;

  procedure check_eq (actual : unsigned; expected : natural; what : string := "") is
  begin
    check_eq(std_logic_vector(actual), expected, what);
  end procedure check_eq;

  procedure check_eq (actual : signed; expected : signed; what : string := "") is
    variable act_txt : line;
  begin
    p_add_check;
    if actual'length /= expected'length then
      tbf_ctrl.add_fail(what, f_with_width(std_logic_vector(expected)), f_with_width(std_logic_vector(actual)), "", now);
      tbf_after_fail;
    elsif actual /= expected then
      write(act_txt, tbf_fmt(std_logic_vector(actual)));
      write(act_txt, f_bit_diff(std_logic_vector(actual), std_logic_vector(expected)));
      tbf_ctrl.add_fail(what, tbf_fmt(std_logic_vector(expected)), act_txt.all, "", now);
      deallocate(act_txt);
      tbf_after_fail;
    end if;
  end procedure check_eq;

  procedure check_eq (actual : signed; expected : integer; what : string := "") is
    variable ok : boolean;
  begin
    p_add_check;
    ok := false;
    -- numeric_std "=" (signed, integer) is width-independent (32+ bits ok).
    if f_is_01(std_logic_vector(actual)) and actual'length > 0 then
      if actual = expected then
        ok := true;
      end if;
    end if;
    if ok then
      return;
    end if;
    if f_is_01(std_logic_vector(actual)) and actual'length > 0 and actual'length <= 31 then
      tbf_ctrl.add_fail(what, f_img(expected), f_img(to_integer(actual)), "", now);
    else
      tbf_ctrl.add_fail(what, f_img(expected), tbf_fmt(std_logic_vector(actual)), "", now);
    end if;
    tbf_after_fail;
  end procedure check_eq;

  procedure check_eq (actual : integer; expected : integer; what : string := "") is
  begin
    p_add_check;
    if actual /= expected then
      tbf_ctrl.add_fail(what, f_img(expected), f_img(actual), "", now);
      tbf_after_fail;
    end if;
  end procedure check_eq;

  procedure check_eq (actual : std_logic; expected : std_logic; what : string := "") is
  begin
    p_add_check;
    if actual /= expected then
      tbf_ctrl.add_fail(what, f_sl(expected), f_sl(actual), "", now);
      tbf_after_fail;
    end if;
  end procedure check_eq;

  procedure check_eq (actual : boolean; expected : boolean; what : string := "") is
  begin
    p_add_check;
    if actual /= expected then
      tbf_ctrl.add_fail(what, f_bool(expected), f_bool(actual), "", now);
      tbf_after_fail;
    end if;
  end procedure check_eq;

  procedure check_eq (actual : string; expected : string; what : string := "") is
  begin
    p_add_check;
    if actual /= expected then
      tbf_ctrl.add_fail(what, expected, actual, "", now);
      tbf_after_fail;
    end if;
  end procedure check_eq;

  procedure check_eq (actual : time; expected : time; what : string := "") is
  begin
    p_add_check;
    if actual /= expected then
      tbf_ctrl.add_fail(what, time'image(expected), time'image(actual), "", now);
      tbf_after_fail;
    end if;
  end procedure check_eq;

  procedure check_match (actual : std_logic_vector; expected : std_logic_vector; what : string := "") is
  begin
    p_add_check;
    if actual'length /= expected'length then
      tbf_ctrl.add_fail(what, f_with_width(expected), f_with_width(actual), "", now);
      tbf_after_fail;
    elsif not std_match(actual, expected) then
      tbf_ctrl.add_fail(what, tbf_fmt(expected), tbf_fmt(actual), "", now);
      tbf_after_fail;
    end if;
  end procedure check_match;

  procedure check_match (actual : unsigned; expected : unsigned; what : string := "") is
  begin
    check_match(std_logic_vector(actual), std_logic_vector(expected), what);
  end procedure check_match;

  procedure check_match (actual : std_logic; expected : std_logic; what : string := "") is
  begin
    p_add_check;
    if not std_match(actual, expected) then
      tbf_ctrl.add_fail(what, f_sl(expected), f_sl(actual), "", now);
      tbf_after_fail;
    end if;
  end procedure check_match;

  procedure check_ne (actual : std_logic_vector; expected : std_logic_vector; what : string := "") is
  begin
    p_add_check;
    if actual'length = expected'length and actual = expected then
      tbf_ctrl.add_fail(what, "/= " & tbf_fmt(expected), tbf_fmt(actual), "", now);
      tbf_after_fail;
    elsif actual'length /= expected'length then
      return;
    end if;
  end procedure check_ne;

  procedure check_ne (actual : integer; expected : integer; what : string := "") is
  begin
    p_add_check;
    if actual = expected then
      tbf_ctrl.add_fail(what, "/= " & f_img(expected), f_img(actual), "", now);
      tbf_after_fail;
    end if;
  end procedure check_ne;

  procedure check_ne (actual : std_logic; expected : std_logic; what : string := "") is
  begin
    p_add_check;
    if actual = expected then
      tbf_ctrl.add_fail(what, "/= " & f_sl(expected), f_sl(actual), "", now);
      tbf_after_fail;
    end if;
  end procedure check_ne;

  procedure check_true (cond : boolean; what : string := "") is
  begin
    p_add_check;
    if not cond then
      tbf_ctrl.add_fail(what, "true", "false", "", now);
      tbf_after_fail;
    end if;
  end procedure check_true;

  procedure check_false (cond : boolean; what : string := "") is
  begin
    p_add_check;
    if cond then
      tbf_ctrl.add_fail(what, "false", "true", "", now);
      tbf_after_fail;
    end if;
  end procedure check_false;

  procedure check_near (actual : real; expected : real; tol : real; what : string := "") is
    variable d : real;
  begin
    p_add_check;
    if actual > expected then
      d := actual - expected;
    else
      d := expected - actual;
    end if;
    if d > tol then
      tbf_ctrl.add_fail(what, real'image(expected), real'image(actual), "", now);
      tbf_after_fail;
    end if;
  end procedure check_near;

  procedure check_in_range (actual : integer; lo : integer; hi : integer; what : string := "") is
  begin
    p_add_check;
    if actual < lo or actual > hi then
      tbf_ctrl.add_fail(what, f_img(lo) & " .. " & f_img(hi), f_img(actual), "", now);
      tbf_after_fail;
    end if;
  end procedure check_in_range;

  -- Put back the task that was current before a wait. Another worker may have
  -- overwritten the shared context while this process was suspended.
  procedure p_restore_task (id : natural; variable saved : inout line) is
  begin
    if saved = null then
      tbf_ctrl.set_task(id, "");
    else
      tbf_ctrl.set_task(id, saved.all);
      deallocate(saved);
    end if;
  end procedure p_restore_task;

  procedure p_edge_keep_task (signal clk : in std_logic) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    wait until rising_edge(clk);
    p_restore_task(id, saved);
  end procedure p_edge_keep_task;

  procedure p_fall_keep_task (signal clk : in std_logic) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    wait until falling_edge(clk);
    p_restore_task(id, saved);
  end procedure p_fall_keep_task;

  procedure p_wait_keep_task (delay : time) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    wait for delay;
    p_restore_task(id, saved);
  end procedure p_wait_keep_task;

  procedure await_rising (signal clk : in std_logic) is
  begin
    p_edge_keep_task(clk);
  end procedure await_rising;

  procedure await_falling (signal clk : in std_logic) is
  begin
    p_fall_keep_task(clk);
  end procedure await_falling;

  procedure await_cycles (signal clk : in std_logic; n : natural) is
  begin
    for i in 1 to n loop
      p_edge_keep_task(clk);
    end loop;
  end procedure await_cycles;

  procedure wait_until_eq (
    signal clk : in std_logic;
    signal s   : in std_logic;
    value      : std_logic;
    timeout    : time;
    what       : string := ""
  ) is
    variable t0 : time;
  begin
    t0 := now;
    loop
      if s = value then
        return;
      end if;
      if now - t0 >= timeout then
        tbf_ctrl.add_fail(what, f_sl(value), f_sl(s), "", now);
        tbf_after_fail;
        return;
      end if;
      p_edge_keep_task(clk);
    end loop;
  end procedure wait_until_eq;

  procedure wait_until_eq (
    signal clk : in std_logic;
    signal s   : in std_logic_vector;
    value      : std_logic_vector;
    timeout    : time;
    what       : string := ""
  ) is
    variable t0 : time;
  begin
    t0 := now;
    loop
      if s'length = value'length and s = value then
        return;
      end if;
      if now - t0 >= timeout then
        tbf_ctrl.add_fail(what, tbf_fmt(value), tbf_fmt(s), "", now);
        tbf_after_fail;
        return;
      end if;
      p_edge_keep_task(clk);
    end loop;
  end procedure wait_until_eq;

  procedure wait_until_eq (
    signal clk : in std_logic;
    signal s   : in integer;
    value      : integer;
    timeout    : time;
    what       : string := ""
  ) is
    variable t0 : time;
  begin
    t0 := now;
    loop
      if s = value then
        return;
      end if;
      if now - t0 >= timeout then
        tbf_ctrl.add_fail(what, f_img(value), f_img(s), "", now);
        tbf_after_fail;
        return;
      end if;
      p_edge_keep_task(clk);
    end loop;
  end procedure wait_until_eq;

  procedure tbf_fork (n : natural) is
  begin
    tbf_ctrl.fork(n);
  end procedure tbf_fork;

  procedure tbf_task_done is
  begin
    tbf_ctrl.task_done;
  end procedure tbf_task_done;

  procedure tbf_join (timeout : time; poll : time := 10 ns) is
    variable t0 : time;
  begin
    t0 := now;
    loop
      exit when tbf_ctrl.tasks_pending = 0;
      if now - t0 >= timeout then
        tbf_fail("tbf_join timeout, tasks still pending");
        return;
      end if;
      p_wait_keep_task(poll);
    end loop;
  end procedure tbf_join;

  procedure tbf_await_test (signal clk : in std_logic; name : string) is
  begin
    loop
      exit when tbf_ctrl.cur_test = name;
      p_edge_keep_task(clk);
    end loop;
  end procedure tbf_await_test;

  procedure tbf_watchdog (limit : time) is
  begin
    wait for limit;
    tbf_fail("watchdog expired after " & f_ns_img(limit) & " ns");
    tbf_finish;
  end procedure tbf_watchdog;

  procedure tbf_clk_gen (signal clk : out std_logic; period : time) is
  begin
    loop
      clk <= '0';
      wait for period / 2;
      clk <= '1';
      wait for period / 2;
    end loop;
  end procedure tbf_clk_gen;

  procedure tbf_reset (
    signal rst : out std_logic;
    signal clk : in std_logic;
    cycles     : positive := 4;
    active     : std_logic := '1'
  ) is
  begin
    rst <= active;
    for i in 1 to cycles loop
      wait until rising_edge(clk);
    end loop;
    rst <= not active;
  end procedure tbf_reset;

end package body tbf_pkg;
