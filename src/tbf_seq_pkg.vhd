--------------------------------------------------------------------------------
-- tbf_seq_pkg.vhd
-- Native readable sequential timing, glitch-checking, and physical stimulus API
-- (library tbf). Works in handwritten VHDL testbenches, VUnit-compat benches,
-- or rigs. Catches 0 ns delta-cycle glitches by default (TBF_GLITCH_STRICT),
-- classifies delta vs. real-time glitches in failure diagnostics, and emits
-- TBF MEAS records for HTML/card sequence reports.
-- Analyse after tbf_pkg, library tbf.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_pkg.all;

package tbf_seq_pkg is

  type t_tbf_glitch_mode is (
    TBF_GLITCH_STRICT,
    TBF_GLITCH_IGNORE_DELTA,
    TBF_GLITCH_WARN_DELTA
  );

  function tbf_time_tok (t : time) return string;

  procedure tbf_seq_emit_meas (
    op       : string;
    target   : string;
    expected : string;
    actual   : string;
    glitches : natural;
    ok       : boolean
  );

  -- Temporal hold checks (continuous event-driven watching, catching delta & real glitches).
  procedure tbf_expect_hold (
    signal sig      : in std_logic;
    expected        : std_logic;
    t_hold          : time;
    what            : string := "";
    glitch          : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch      : time := 0 ns
  );

  procedure tbf_expect_hold (
    signal sig      : in std_logic_vector;
    expected        : std_logic_vector;
    t_hold          : time;
    what            : string := "";
    glitch          : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch      : time := 0 ns
  );

  procedure tbf_expect_hold (
    signal sig      : in unsigned;
    expected        : unsigned;
    t_hold          : time;
    what            : string := "";
    glitch          : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch      : time := 0 ns
  );

  procedure tbf_expect_hold (
    signal sig      : in integer;
    expected        : integer;
    t_hold          : time;
    what            : string := "";
    glitch          : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch      : time := 0 ns
  );

  procedure tbf_expect_hold (
    signal sig      : in boolean;
    expected        : boolean;
    t_hold          : time;
    what            : string := "";
    glitch          : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch      : time := 0 ns
  );

  -- Clock-sampled hold checks (ignores combinational intra-cycle settling).
  procedure tbf_expect_hold_clk (
    signal clk : in std_logic;
    signal sig : in std_logic;
    expected   : std_logic;
    cycles     : positive;
    what       : string := ""
  );

  procedure tbf_expect_hold_clk (
    signal clk : in std_logic;
    signal sig : in std_logic_vector;
    expected   : std_logic_vector;
    cycles     : positive;
    what       : string := ""
  );

  -- Bounded wait for signal to reach target within [t_min, t_max].
  procedure tbf_expect_change (
    signal sig : in std_logic;
    target     : std_logic;
    t_max      : time;
    t_min      : time := 0 ns;
    what       : string := ""
  );

  procedure tbf_expect_change (
    signal sig : in std_logic_vector;
    target     : std_logic_vector;
    t_max      : time;
    t_min      : time := 0 ns;
    what       : string := ""
  );

  procedure tbf_expect_change (
    signal sig : in integer;
    target     : integer;
    t_max      : time;
    t_min      : time := 0 ns;
    what       : string := ""
  );

  procedure tbf_expect_change (
    signal sig : in boolean;
    target     : boolean;
    t_max      : time;
    t_min      : time := 0 ns;
    what       : string := ""
  );

  -- Hold at from_val cleanly for at least t_min, then transition to to_val by t_max.
  procedure tbf_expect_transition (
    signal sig : in std_logic;
    from_val   : std_logic;
    to_val     : std_logic;
    t_min      : time;
    t_max      : time;
    what       : string := "";
    glitch     : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  );

  procedure tbf_expect_transition (
    signal sig : in std_logic_vector;
    from_val   : std_logic_vector;
    to_val     : std_logic_vector;
    t_min      : time;
    t_max      : time;
    what       : string := "";
    glitch     : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  );

  procedure tbf_expect_transition (
    signal sig : in integer;
    from_val   : integer;
    to_val     : integer;
    t_min      : time;
    t_max      : time;
    what       : string := "";
    glitch     : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  );

  -- Wait up to t_wait for level, then verify pulse width lies in [t_min, t_max].
  procedure tbf_expect_pulse (
    signal sig : in std_logic;
    level      : std_logic := '1';
    t_min      : time;
    t_max      : time;
    t_wait     : time := 1 ms;
    what       : string := "";
    glitch     : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  );

  -- Stimulus primitives.
  procedure tbf_drive_pulse (
    signal s : inout std_logic;
    val      : std_logic;
    width    : time
  );

  procedure tbf_drive_pulse (
    signal s : inout std_logic_vector;
    val      : std_logic_vector;
    width    : time
  );

  procedure tbf_drive_glitch (
    signal s : inout std_logic;
    width    : time := 0 ns
  );

  procedure tbf_drive_glitch (
    signal s : inout std_logic_vector;
    width    : time := 0 ns
  );

  procedure tbf_drive_bounce (
    signal s  : inout std_logic;
    final_val : std_logic;
    edges     : positive := 5;
    t_min     : time := 10 ns;
    t_max     : time := 100 ns;
    seed      : integer := 1
  );

  procedure tbf_drive_burst (
    signal s : out std_logic;
    count    : positive;
    t_high   : time;
    t_low    : time;
    idle     : std_logic := '0'
  );

end package tbf_seq_pkg;

package body tbf_seq_pkg is

  constant c_Delta_Limit : positive := 16;

  function f_lbl (what : string; dflt : string) return string is
  begin
    if what'length = 0 then
      return dflt;
    end if;
    return what;
  end function f_lbl;

  function f_san (s : string) return string is
    variable r : string(1 to s'length);
  begin
    if s'length = 0 then
      return "-";
    end if;
    r := s;
    for i in r'range loop
      if r(i) = ' ' or r(i) = ht then
        r(i) := '_';
      end if;
    end loop;
    return r;
  end function f_san;

  function f_t (t : time) return string is
  begin
    return tbf_str(t) & " ns";
  end function f_t;

  function tbf_time_tok (t : time) return string is
    variable w_s : integer;
    variable r_t : time;
  begin
    if t = 0 ns then
      return "0ns";
    end if;
    w_s := integer(t / 1 sec);
    r_t := t - w_s * 1 sec;
    if r_t = 0 ns then
      return tbf_str(w_s) & "s";
    end if;
    if t >= 1 ms and t < 1000 sec then
      if t = integer(t / 1 ms) * 1 ms then
        return tbf_str(integer(t / 1 ms)) & "ms";
      end if;
    end if;
    if t >= 1 us and t < 1000 ms then
      if t = integer(t / 1 us) * 1 us then
        return tbf_str(integer(t / 1 us)) & "us";
      end if;
    end if;
    if t >= 1 ns and r_t = integer(r_t / 1 ns) * 1 ns then
      return tbf_str(t) & "ns";
    end if;
    if t >= 1 ps and t < 1 ms then
      if t = integer(t / 1 ps) * 1 ps then
        return tbf_str(integer(t / 1 ps)) & "ps";
      end if;
    end if;
    return tbf_str(t) & "ns";
  end function tbf_time_tok;

  procedure tbf_seq_emit_meas (
    op       : string;
    target   : string;
    expected : string;
    actual   : string;
    glitches : natural;
    ok       : boolean
  ) is
    variable l : line;
  begin
    write(l, string'("TBF MEAS op="));
    write(l, f_san(op));
    write(l, string'(" target="));
    write(l, f_san(target));
    write(l, string'(" expected="));
    write(l, f_san(expected));
    write(l, string'(" actual="));
    write(l, f_san(actual));
    write(l, string'(" glitches="));
    write(l, tbf_str(integer(glitches)));
    if ok then
      write(l, string'(" status=PASS"));
    else
      write(l, string'(" status=FAIL"));
    end if;
    write(l, string'(" t_ns="));
    write(l, tbf_str(now));
    writeline(output, l);
  end procedure tbf_seq_emit_meas;

  function f_inv_sl (v : std_logic) return std_logic is
  begin
    if v = '0' or v = 'L' then
      return '1';
    end if;
    return '0';
  end function f_inv_sl;

  -- Generic hold core for std_logic
  procedure tbf_expect_hold (
    signal sig      : in std_logic;
    expected        : std_logic;
    t_hold          : time;
    what            : string := "";
    glitch          : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch      : time := 0 ns
  ) is
    constant lbl      : string := f_lbl(what, "hold");
    constant t_start  : time := now;
    constant t_end    : time := now + t_hold;
    variable glitches : natural := 0;
    variable t_drop   : time;
    variable rem_t    : time;
    variable sub_t    : time;
    variable recov    : boolean;
    variable dc       : natural;
    variable act_ch   : std_logic;
  begin
    if sig /= expected then
      tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), "0ns", 1, false);
      tbf_fail("seq " & lbl & ": expected " & tbf_str(expected)
        & " at start of hold, got " & tbf_str(sig));
      return;
    end if;
    while now < t_end loop
      rem_t := t_end - now;
      wait on sig for rem_t;
      if sig = expected then
        exit when now >= t_end;
      else
        t_drop := now;
        act_ch := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = expected then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch to " & tbf_str(act_ch)
              & " (0 ns, " & tbf_str(integer(dc)) & " deltas; held "
              & f_t(t_drop - t_start) & " / " & f_t(t_hold) & ")");
            return;
          elsif glitch = TBF_GLITCH_WARN_DELTA then
            tbf_warn("seq " & lbl & ": delta-cycle glitch (" & tbf_str(integer(dc))
              & " deltas at " & f_t(t_drop) & ")");
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          else
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          end if;
        else
          if min_glitch > 0 ns and now < t_end then
            sub_t := t_end - now;
            if min_glitch < sub_t then
              sub_t := min_glitch;
            end if;
            if sub_t > 0 ns then
              wait on sig for sub_t;
            end if;
            if sig = expected and (now - t_drop) < min_glitch then
              glitches := glitches + 1;
              next;
            end if;
          end if;
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
          tbf_fail("seq " & lbl & ": glitch/drop to " & tbf_str(act_ch)
            & " at " & f_t(t_drop) & " (held " & f_t(t_drop - t_start)
            & " / " & f_t(t_hold) & ")");
          return;
        end if;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_hold), glitches, true);
  end procedure tbf_expect_hold;

  procedure tbf_expect_hold (
    signal sig      : in std_logic_vector;
    expected        : std_logic_vector;
    t_hold          : time;
    what            : string := "";
    glitch          : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch      : time := 0 ns
  ) is
    constant lbl      : string := f_lbl(what, "hold");
    constant t_start  : time := now;
    constant t_end    : time := now + t_hold;
    variable glitches : natural := 0;
    variable t_drop   : time;
    variable rem_t    : time;
    variable sub_t    : time;
    variable recov    : boolean;
    variable dc       : natural;
    variable act_v    : std_logic_vector(sig'range);
  begin
    if sig'length /= expected'length or sig /= expected then
      tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), "0ns", 1, false);
      tbf_fail("seq " & lbl & ": expected " & tbf_str(expected)
        & " at start of hold, got " & tbf_str(sig));
      return;
    end if;
    while now < t_end loop
      rem_t := t_end - now;
      wait on sig for rem_t;
      if sig = expected then
        exit when now >= t_end;
      else
        t_drop := now;
        act_v := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = expected then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch to " & tbf_str(act_v)
              & " (0 ns, " & tbf_str(integer(dc)) & " deltas; held "
              & f_t(t_drop - t_start) & " / " & f_t(t_hold) & ")");
            return;
          elsif glitch = TBF_GLITCH_WARN_DELTA then
            tbf_warn("seq " & lbl & ": delta-cycle glitch (" & tbf_str(integer(dc))
              & " deltas at " & f_t(t_drop) & ")");
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          else
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          end if;
        else
          if min_glitch > 0 ns and now < t_end then
            sub_t := t_end - now;
            if min_glitch < sub_t then
              sub_t := min_glitch;
            end if;
            if sub_t > 0 ns then
              wait on sig for sub_t;
            end if;
            if sig = expected and (now - t_drop) < min_glitch then
              glitches := glitches + 1;
              next;
            end if;
          end if;
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
          tbf_fail("seq " & lbl & ": glitch/drop to " & tbf_str(act_v)
            & " at " & f_t(t_drop) & " (held " & f_t(t_drop - t_start)
            & " / " & f_t(t_hold) & ")");
          return;
        end if;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_hold), glitches, true);
  end procedure tbf_expect_hold;

  procedure tbf_expect_hold (
    signal sig      : in unsigned;
    expected        : unsigned;
    t_hold          : time;
    what            : string := "";
    glitch          : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch      : time := 0 ns
  ) is
    constant lbl      : string := f_lbl(what, "hold");
    constant t_start  : time := now;
    constant t_end    : time := now + t_hold;
    variable glitches : natural := 0;
    variable t_drop   : time;
    variable rem_t    : time;
    variable sub_t    : time;
    variable recov    : boolean;
    variable dc       : natural;
    variable act_v    : unsigned(sig'range);
  begin
    if sig'length /= expected'length or sig /= expected then
      tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), "0ns", 1, false);
      tbf_fail("seq " & lbl & ": expected " & tbf_str(std_logic_vector(expected))
        & " at start of hold, got " & tbf_str(std_logic_vector(sig)));
      return;
    end if;
    while now < t_end loop
      rem_t := t_end - now;
      wait on sig for rem_t;
      if sig = expected then
        exit when now >= t_end;
      else
        t_drop := now;
        act_v := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = expected then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch to " & tbf_str(std_logic_vector(act_v))
              & " (0 ns, " & tbf_str(integer(dc)) & " deltas; held "
              & f_t(t_drop - t_start) & " / " & f_t(t_hold) & ")");
            return;
          elsif glitch = TBF_GLITCH_WARN_DELTA then
            tbf_warn("seq " & lbl & ": delta-cycle glitch (" & tbf_str(integer(dc))
              & " deltas at " & f_t(t_drop) & ")");
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          else
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          end if;
        else
          if min_glitch > 0 ns and now < t_end then
            sub_t := t_end - now;
            if min_glitch < sub_t then
              sub_t := min_glitch;
            end if;
            if sub_t > 0 ns then
              wait on sig for sub_t;
            end if;
            if sig = expected and (now - t_drop) < min_glitch then
              glitches := glitches + 1;
              next;
            end if;
          end if;
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
          tbf_fail("seq " & lbl & ": glitch/drop to " & tbf_str(std_logic_vector(act_v))
            & " at " & f_t(t_drop) & " (held " & f_t(t_drop - t_start)
            & " / " & f_t(t_hold) & ")");
          return;
        end if;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_hold), glitches, true);
  end procedure tbf_expect_hold;

  procedure tbf_expect_hold (
    signal sig      : in integer;
    expected        : integer;
    t_hold          : time;
    what            : string := "";
    glitch          : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch      : time := 0 ns
  ) is
    constant lbl      : string := f_lbl(what, "hold");
    constant t_start  : time := now;
    constant t_end    : time := now + t_hold;
    variable glitches : natural := 0;
    variable t_drop   : time;
    variable rem_t    : time;
    variable sub_t    : time;
    variable recov    : boolean;
    variable dc       : natural;
    variable act_v    : integer;
  begin
    if sig /= expected then
      tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), "0ns", 1, false);
      tbf_fail("seq " & lbl & ": expected " & tbf_str(expected)
        & " at start of hold, got " & tbf_str(sig));
      return;
    end if;
    while now < t_end loop
      rem_t := t_end - now;
      wait on sig for rem_t;
      if sig = expected then
        exit when now >= t_end;
      else
        t_drop := now;
        act_v := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = expected then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch to " & tbf_str(act_v)
              & " (0 ns, " & tbf_str(integer(dc)) & " deltas; held "
              & f_t(t_drop - t_start) & " / " & f_t(t_hold) & ")");
            return;
          elsif glitch = TBF_GLITCH_WARN_DELTA then
            tbf_warn("seq " & lbl & ": delta-cycle glitch (" & tbf_str(integer(dc))
              & " deltas at " & f_t(t_drop) & ")");
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          else
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          end if;
        else
          if min_glitch > 0 ns and now < t_end then
            sub_t := t_end - now;
            if min_glitch < sub_t then
              sub_t := min_glitch;
            end if;
            if sub_t > 0 ns then
              wait on sig for sub_t;
            end if;
            if sig = expected and (now - t_drop) < min_glitch then
              glitches := glitches + 1;
              next;
            end if;
          end if;
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
          tbf_fail("seq " & lbl & ": glitch/drop to " & tbf_str(act_v)
            & " at " & f_t(t_drop) & " (held " & f_t(t_drop - t_start)
            & " / " & f_t(t_hold) & ")");
          return;
        end if;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_hold), glitches, true);
  end procedure tbf_expect_hold;

  procedure tbf_expect_hold (
    signal sig      : in boolean;
    expected        : boolean;
    t_hold          : time;
    what            : string := "";
    glitch          : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch      : time := 0 ns
  ) is
    constant lbl      : string := f_lbl(what, "hold");
    constant t_start  : time := now;
    constant t_end    : time := now + t_hold;
    variable glitches : natural := 0;
    variable t_drop   : time;
    variable rem_t    : time;
    variable sub_t    : time;
    variable recov    : boolean;
    variable dc       : natural;
    variable act_v    : boolean;
  begin
    if sig /= expected then
      tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), "0ns", 1, false);
      tbf_fail("seq " & lbl & ": expected " & tbf_str(expected)
        & " at start of hold, got " & tbf_str(sig));
      return;
    end if;
    while now < t_end loop
      rem_t := t_end - now;
      wait on sig for rem_t;
      if sig = expected then
        exit when now >= t_end;
      else
        t_drop := now;
        act_v := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = expected then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch to " & tbf_str(act_v)
              & " (0 ns, " & tbf_str(integer(dc)) & " deltas; held "
              & f_t(t_drop - t_start) & " / " & f_t(t_hold) & ")");
            return;
          elsif glitch = TBF_GLITCH_WARN_DELTA then
            tbf_warn("seq " & lbl & ": delta-cycle glitch (" & tbf_str(integer(dc))
              & " deltas at " & f_t(t_drop) & ")");
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          else
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          end if;
        else
          if min_glitch > 0 ns and now < t_end then
            sub_t := t_end - now;
            if min_glitch < sub_t then
              sub_t := min_glitch;
            end if;
            if sub_t > 0 ns then
              wait on sig for sub_t;
            end if;
            if sig = expected and (now - t_drop) < min_glitch then
              glitches := glitches + 1;
              next;
            end if;
          end if;
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
          tbf_fail("seq " & lbl & ": glitch/drop to " & tbf_str(act_v)
            & " at " & f_t(t_drop) & " (held " & f_t(t_drop - t_start)
            & " / " & f_t(t_hold) & ")");
          return;
        end if;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_hold), glitches, true);
  end procedure tbf_expect_hold;

  procedure tbf_expect_hold_clk (
    signal clk : in std_logic;
    signal sig : in std_logic;
    expected   : std_logic;
    cycles     : positive;
    what       : string := ""
  ) is
    constant lbl : string := f_lbl(what, "hold_clk");
  begin
    for c in 1 to cycles loop
      wait until rising_edge(clk);
      if sig /= expected then
        tbf_seq_emit_meas("hold_clk", lbl, tbf_str(integer(cycles)) & "cyc", tbf_str(integer(c - 1)) & "cyc", 1, false);
        tbf_fail("seq " & lbl & ": expected " & tbf_str(expected)
          & " on clk edge " & tbf_str(integer(c)) & "/" & tbf_str(integer(cycles))
          & ", got " & tbf_str(sig));
        return;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold_clk", lbl, tbf_str(integer(cycles)) & "cyc", tbf_str(integer(cycles)) & "cyc", 0, true);
  end procedure tbf_expect_hold_clk;

  procedure tbf_expect_hold_clk (
    signal clk : in std_logic;
    signal sig : in std_logic_vector;
    expected   : std_logic_vector;
    cycles     : positive;
    what       : string := ""
  ) is
    constant lbl : string := f_lbl(what, "hold_clk");
  begin
    for c in 1 to cycles loop
      wait until rising_edge(clk);
      if sig'length /= expected'length or sig /= expected then
        tbf_seq_emit_meas("hold_clk", lbl, tbf_str(integer(cycles)) & "cyc", tbf_str(integer(c - 1)) & "cyc", 1, false);
        tbf_fail("seq " & lbl & ": expected " & tbf_str(expected)
          & " on clk edge " & tbf_str(integer(c)) & "/" & tbf_str(integer(cycles))
          & ", got " & tbf_str(sig));
        return;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold_clk", lbl, tbf_str(integer(cycles)) & "cyc", tbf_str(integer(cycles)) & "cyc", 0, true);
  end procedure tbf_expect_hold_clk;

  procedure tbf_expect_change (
    signal sig : in std_logic;
    target     : std_logic;
    t_max      : time;
    t_min      : time := 0 ns;
    what       : string := ""
  ) is
    constant lbl     : string := f_lbl(what, "change");
    constant t_start : time := now;
    constant t_end   : time := now + t_max;
    variable rem_t   : time;
  begin
    while sig /= target loop
      if now >= t_end then
        tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", 0, false);
        tbf_fail("seq " & lbl & ": target " & tbf_str(target) & " not reached within " & f_t(t_max)
          & " (actual " & tbf_str(sig) & ")");
        return;
      end if;
      rem_t := t_end - now;
      wait on sig for rem_t;
    end loop;
    if now - t_start < t_min then
      tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, false);
      tbf_fail("seq " & lbl & ": reached " & tbf_str(target) & " early after "
        & f_t(now - t_start) & " (min " & f_t(t_min) & ")");
      return;
    end if;
    check_true(true, lbl);
    tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, true);
  end procedure tbf_expect_change;

  procedure tbf_expect_change (
    signal sig : in std_logic_vector;
    target     : std_logic_vector;
    t_max      : time;
    t_min      : time := 0 ns;
    what       : string := ""
  ) is
    constant lbl     : string := f_lbl(what, "change");
    constant t_start : time := now;
    constant t_end   : time := now + t_max;
    variable rem_t   : time;
  begin
    while sig'length /= target'length or sig /= target loop
      if now >= t_end then
        tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", 0, false);
        tbf_fail("seq " & lbl & ": target " & tbf_str(target) & " not reached within " & f_t(t_max)
          & " (actual " & tbf_str(sig) & ")");
        return;
      end if;
      rem_t := t_end - now;
      wait on sig for rem_t;
    end loop;
    if now - t_start < t_min then
      tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, false);
      tbf_fail("seq " & lbl & ": reached " & tbf_str(target) & " early after "
        & f_t(now - t_start) & " (min " & f_t(t_min) & ")");
      return;
    end if;
    check_true(true, lbl);
    tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, true);
  end procedure tbf_expect_change;

  procedure tbf_expect_change (
    signal sig : in integer;
    target     : integer;
    t_max      : time;
    t_min      : time := 0 ns;
    what       : string := ""
  ) is
    constant lbl     : string := f_lbl(what, "change");
    constant t_start : time := now;
    constant t_end   : time := now + t_max;
    variable rem_t   : time;
  begin
    while sig /= target loop
      if now >= t_end then
        tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", 0, false);
        tbf_fail("seq " & lbl & ": target " & tbf_str(target) & " not reached within " & f_t(t_max)
          & " (actual " & tbf_str(sig) & ")");
        return;
      end if;
      rem_t := t_end - now;
      wait on sig for rem_t;
    end loop;
    if now - t_start < t_min then
      tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, false);
      tbf_fail("seq " & lbl & ": reached " & tbf_str(target) & " early after "
        & f_t(now - t_start) & " (min " & f_t(t_min) & ")");
      return;
    end if;
    check_true(true, lbl);
    tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, true);
  end procedure tbf_expect_change;

  procedure tbf_expect_change (
    signal sig : in boolean;
    target     : boolean;
    t_max      : time;
    t_min      : time := 0 ns;
    what       : string := ""
  ) is
    constant lbl     : string := f_lbl(what, "change");
    constant t_start : time := now;
    constant t_end   : time := now + t_max;
    variable rem_t   : time;
  begin
    while sig /= target loop
      if now >= t_end then
        tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", 0, false);
        tbf_fail("seq " & lbl & ": target " & tbf_str(target) & " not reached within " & f_t(t_max)
          & " (actual " & tbf_str(sig) & ")");
        return;
      end if;
      rem_t := t_end - now;
      wait on sig for rem_t;
    end loop;
    if now - t_start < t_min then
      tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, false);
      tbf_fail("seq " & lbl & ": reached " & tbf_str(target) & " early after "
        & f_t(now - t_start) & " (min " & f_t(t_min) & ")");
      return;
    end if;
    check_true(true, lbl);
    tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, true);
  end procedure tbf_expect_change;

  procedure tbf_expect_transition (
    signal sig : in std_logic;
    from_val   : std_logic;
    to_val     : std_logic;
    t_min      : time;
    t_max      : time;
    what       : string := "";
    glitch     : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  ) is
    constant lbl      : string := f_lbl(what, "transition");
    constant t_start  : time := now;
    constant t_hold_e : time := now + t_min;
    constant t_max_e  : time := now + t_max;
    variable glitches : natural := 0;
    variable rem_t    : time;
    variable t_drop   : time;
    variable recov    : boolean;
    variable dc       : natural;
    variable act_ch   : std_logic;
  begin
    if sig /= from_val then
      tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "0ns", 1, false);
      tbf_fail("seq " & lbl & ": expected start value " & tbf_str(from_val) & ", got " & tbf_str(sig));
      return;
    end if;
    -- Phase 1: hold from_val cleanly until t_hold_e
    while now < t_hold_e loop
      rem_t := t_hold_e - now;
      wait on sig for rem_t;
      if sig = from_val then
        exit when now >= t_hold_e;
      else
        t_drop := now;
        act_ch := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = from_val then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch during min hold (0 ns, "
              & tbf_str(integer(dc)) & " deltas at " & f_t(t_drop) & ")");
            return;
          elsif glitch = TBF_GLITCH_WARN_DELTA then
            tbf_warn("seq " & lbl & ": delta-cycle glitch (" & tbf_str(integer(dc)) & " deltas)");
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          else
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          end if;
        else
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
          if act_ch = to_val then
            tbf_fail("seq " & lbl & ": early transition to " & tbf_str(to_val) & " after "
              & f_t(t_drop - t_start) & " (min " & f_t(t_min) & ")");
          else
            tbf_fail("seq " & lbl & ": glitch to " & tbf_str(act_ch) & " at "
              & f_t(t_drop) & " during min hold");
          end if;
          return;
        end if;
      end if;
    end loop;
    -- Phase 2: wait for direct transition from from_val to to_val by t_max_e
    while sig /= to_val loop
      if now >= t_max_e then
        tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", glitches, false);
        tbf_fail("seq " & lbl & ": transition to " & tbf_str(to_val)
          & " not seen within " & f_t(t_max) & " (stuck at " & tbf_str(sig) & ")");
        return;
      end if;
      rem_t := t_max_e - now;
      wait on sig for rem_t;
      if sig = to_val then
        exit;
      elsif sig /= from_val then
        t_drop := now;
        act_ch := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = from_val or sig = to_val then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov and sig = to_val then
          exit;
        elsif recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch at " & f_t(t_drop)
              & " while awaiting " & tbf_str(to_val));
            return;
          end if;
        else
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
          tbf_fail("seq " & lbl & ": unexpected value " & tbf_str(act_ch)
            & " while awaiting transition to " & tbf_str(to_val));
          return;
        end if;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), glitches, true);
  end procedure tbf_expect_transition;

  procedure tbf_expect_transition (
    signal sig : in std_logic_vector;
    from_val   : std_logic_vector;
    to_val     : std_logic_vector;
    t_min      : time;
    t_max      : time;
    what       : string := "";
    glitch     : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  ) is
    constant lbl      : string := f_lbl(what, "transition");
    constant t_start  : time := now;
    constant t_hold_e : time := now + t_min;
    constant t_max_e  : time := now + t_max;
    variable glitches : natural := 0;
    variable rem_t    : time;
    variable t_drop   : time;
    variable recov    : boolean;
    variable dc       : natural;
    variable act_v    : std_logic_vector(sig'range);
  begin
    if sig'length /= from_val'length or sig /= from_val then
      tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "0ns", 1, false);
      tbf_fail("seq " & lbl & ": expected start value " & tbf_str(from_val) & ", got " & tbf_str(sig));
      return;
    end if;
    while now < t_hold_e loop
      rem_t := t_hold_e - now;
      wait on sig for rem_t;
      if sig = from_val then
        exit when now >= t_hold_e;
      else
        t_drop := now;
        act_v := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = from_val then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch during min hold (0 ns, "
              & tbf_str(integer(dc)) & " deltas at " & f_t(t_drop) & ")");
            return;
          elsif glitch = TBF_GLITCH_WARN_DELTA then
            tbf_warn("seq " & lbl & ": delta-cycle glitch (" & tbf_str(integer(dc)) & " deltas)");
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          else
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          end if;
        else
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
          if act_v = to_val then
            tbf_fail("seq " & lbl & ": early transition to " & tbf_str(to_val) & " after "
              & f_t(t_drop - t_start) & " (min " & f_t(t_min) & ")");
          else
            tbf_fail("seq " & lbl & ": glitch to " & tbf_str(act_v) & " at "
              & f_t(t_drop) & " during min hold");
          end if;
          return;
        end if;
      end if;
    end loop;
    while sig /= to_val loop
      if now >= t_max_e then
        tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", glitches, false);
        tbf_fail("seq " & lbl & ": transition to " & tbf_str(to_val)
          & " not seen within " & f_t(t_max) & " (stuck at " & tbf_str(sig) & ")");
        return;
      end if;
      rem_t := t_max_e - now;
      wait on sig for rem_t;
      if sig = to_val then
        exit;
      elsif sig /= from_val then
        t_drop := now;
        act_v := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = from_val or sig = to_val then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov and sig = to_val then
          exit;
        elsif recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch at " & f_t(t_drop)
              & " while awaiting " & tbf_str(to_val));
            return;
          end if;
        else
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
          tbf_fail("seq " & lbl & ": unexpected value " & tbf_str(act_v)
            & " while awaiting transition to " & tbf_str(to_val));
          return;
        end if;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), glitches, true);
  end procedure tbf_expect_transition;

  procedure tbf_expect_transition (
    signal sig : in integer;
    from_val   : integer;
    to_val     : integer;
    t_min      : time;
    t_max      : time;
    what       : string := "";
    glitch     : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  ) is
    constant lbl      : string := f_lbl(what, "transition");
    constant t_start  : time := now;
    constant t_hold_e : time := now + t_min;
    constant t_max_e  : time := now + t_max;
    variable glitches : natural := 0;
    variable rem_t    : time;
    variable t_drop   : time;
    variable recov    : boolean;
    variable dc       : natural;
    variable act_v    : integer;
  begin
    if sig /= from_val then
      tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "0ns", 1, false);
      tbf_fail("seq " & lbl & ": expected start value " & tbf_str(from_val) & ", got " & tbf_str(sig));
      return;
    end if;
    while now < t_hold_e loop
      rem_t := t_hold_e - now;
      wait on sig for rem_t;
      if sig = from_val then
        exit when now >= t_hold_e;
      else
        t_drop := now;
        act_v := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = from_val then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch during min hold (0 ns, "
              & tbf_str(integer(dc)) & " deltas at " & f_t(t_drop) & ")");
            return;
          elsif glitch = TBF_GLITCH_WARN_DELTA then
            tbf_warn("seq " & lbl & ": delta-cycle glitch (" & tbf_str(integer(dc)) & " deltas)");
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          else
            tbf_trace("seq delta_glitch " & tbf_str(integer(dc)) & " deltas");
          end if;
        else
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
          if act_v = to_val then
            tbf_fail("seq " & lbl & ": early transition to " & tbf_str(to_val) & " after "
              & f_t(t_drop - t_start) & " (min " & f_t(t_min) & ")");
          else
            tbf_fail("seq " & lbl & ": glitch to " & tbf_str(act_v) & " at "
              & f_t(t_drop) & " during min hold");
          end if;
          return;
        end if;
      end if;
    end loop;
    while sig /= to_val loop
      if now >= t_max_e then
        tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", glitches, false);
        tbf_fail("seq " & lbl & ": transition to " & tbf_str(to_val)
          & " not seen within " & f_t(t_max) & " (stuck at " & tbf_str(sig) & ")");
        return;
      end if;
      rem_t := t_max_e - now;
      wait on sig for rem_t;
      if sig = to_val then
        exit;
      elsif sig /= from_val then
        t_drop := now;
        act_v := sig;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if sig = from_val or sig = to_val then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov and sig = to_val then
          exit;
        elsif recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch at " & f_t(t_drop)
              & " while awaiting " & tbf_str(to_val));
            return;
          end if;
        else
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
          tbf_fail("seq " & lbl & ": unexpected value " & tbf_str(act_v)
            & " while awaiting transition to " & tbf_str(to_val));
          return;
        end if;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), glitches, true);
  end procedure tbf_expect_transition;

  procedure tbf_expect_pulse (
    signal sig : in std_logic;
    level      : std_logic := '1';
    t_min      : time;
    t_max      : time;
    t_wait     : time := 1 ms;
    what       : string := "";
    glitch     : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  ) is
    constant lbl   : string := f_lbl(what, "pulse");
    constant t_lim : time := now + t_wait;
    variable rem_t : time;
  begin
    while sig /= level loop
      if now >= t_lim then
        tbf_seq_emit_meas("pulse", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", 0, false);
        tbf_fail("seq " & lbl & ": pulse start (" & tbf_str(level) & ") not seen within " & f_t(t_wait));
        return;
      end if;
      rem_t := t_lim - now;
      wait on sig for rem_t;
    end loop;
    tbf_expect_transition(sig, level, f_inv_sl(level), t_min, t_max, lbl, glitch);
  end procedure tbf_expect_pulse;

  procedure tbf_drive_pulse (
    signal s : inout std_logic;
    val      : std_logic;
    width    : time
  ) is
    variable orig : std_logic;
  begin
    orig := s;
    s <= val;
    if width <= 0 ns then
      wait for 0 ns;
    else
      wait for width;
    end if;
    s <= orig;
    wait for 0 ns;
  end procedure tbf_drive_pulse;

  procedure tbf_drive_pulse (
    signal s : inout std_logic_vector;
    val      : std_logic_vector;
    width    : time
  ) is
    variable orig : std_logic_vector(s'range);
  begin
    orig := s;
    s <= val;
    if width <= 0 ns then
      wait for 0 ns;
    else
      wait for width;
    end if;
    s <= orig;
    wait for 0 ns;
  end procedure tbf_drive_pulse;

  procedure tbf_drive_glitch (
    signal s : inout std_logic;
    width    : time := 0 ns
  ) is
    variable orig : std_logic;
  begin
    orig := s;
    s <= f_inv_sl(orig);
    if width <= 0 ns then
      wait for 0 ns;
    else
      wait for width;
    end if;
    s <= orig;
    wait for 0 ns;
  end procedure tbf_drive_glitch;

  procedure tbf_drive_glitch (
    signal s : inout std_logic_vector;
    width    : time := 0 ns
  ) is
    variable orig : std_logic_vector(s'range);
    variable inv  : std_logic_vector(s'range);
  begin
    orig := s;
    for i in orig'range loop
      inv(i) := f_inv_sl(orig(i));
    end loop;
    s <= inv;
    if width <= 0 ns then
      wait for 0 ns;
    else
      wait for width;
    end if;
    s <= orig;
    wait for 0 ns;
  end procedure tbf_drive_glitch;

  procedure tbf_drive_bounce (
    signal s  : inout std_logic;
    final_val : std_logic;
    edges     : positive := 5;
    t_min     : time := 10 ns;
    t_max     : time := 100 ns;
    seed      : integer := 1
  ) is
    variable lcg     : integer := seed;
    variable q_s     : integer;
    variable r_s     : integer;
    variable span    : integer := 0;
    variable unit_t  : time := 1 ns;
    variable dt      : time;
    variable cur     : std_logic := f_inv_sl(final_val);
    variable step    : integer;
  begin
    if lcg <= 0 then
      lcg := 1;
    end if;
    lcg := lcg mod 2147483647;
    if lcg = 0 then
      lcg := 1;
    end if;
    if t_max > t_min then
      if (t_max - t_min) >= 1 sec then
        unit_t := 1 ms;
        span := integer((t_max - t_min) / 1 ms);
      else
        unit_t := 1 ns;
        span := integer((t_max - t_min) / 1 ns);
      end if;
    end if;
    for e in 1 to edges loop
      if e = integer(edges) then
        cur := final_val;
      else
        cur := f_inv_sl(cur);
      end if;
      s <= cur;
      q_s := lcg / 127773;
      r_s := lcg mod 127773;
      lcg := 16807 * r_s - 2836 * q_s;
      if lcg <= 0 then
        lcg := lcg + 2147483647;
      end if;
      if span > 0 then
        step := lcg mod (span + 1);
      else
        step := 0;
      end if;
      dt := t_min + step * unit_t;
      if dt <= 0 ns then
        wait for 0 ns;
      else
        wait for dt;
      end if;
    end loop;
    s <= final_val;
    wait for 0 ns;
  end procedure tbf_drive_bounce;

  procedure tbf_drive_burst (
    signal s : out std_logic;
    count    : positive;
    t_high   : time;
    t_low    : time;
    idle     : std_logic := '0'
  ) is
    constant active : std_logic := f_inv_sl(idle);
  begin
    for i in 1 to count loop
      s <= active;
      wait for t_high;
      s <= idle;
      if i < integer(count) then
        wait for t_low;
      end if;
    end loop;
    wait for 0 ns;
  end procedure tbf_drive_burst;

end package body tbf_seq_pkg;
