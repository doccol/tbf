--------------------------------------------------------------------------------
-- tbf_seq_enum_pkg.vhd
-- VHDL-2008 generic sequence package for user FSM enumerated/discrete types
-- (library tbf). Prints real enum state names in failures and TBF MEAS lines.
-- Example:
--   function f_fsm_img (s : t_my_fsm) return string is
--   begin
--     return t_my_fsm'image(s);
--   end function;
--   package fsm_seq is new tbf.tbf_seq_enum_pkg
--     generic map (t_state => t_my_fsm, state_img => f_fsm_img);
--   fsm_seq.expect_path(r_state,
--     fsm_seq.t_state_vec'(ST_IDLE, ST_ACTIVE, ST_IDLE),
--     fsm_seq.t_time_vec'(0 ns, 100 ns, 0 ns),
--     fsm_seq.t_time_vec'(1 us, 500 ns, 0 ns), "fsm_flow",
--     glitch => TBF_GLITCH_STRICT);
-- Analyse after tbf_seq_pkg, library tbf.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

use work.tbf_pkg.all;
use work.tbf_seq_pkg.all;

package tbf_seq_enum_pkg is
  generic (
    type t_state;
    function state_img (s : t_state) return string
  );

  type t_state_vec is array (natural range <>) of t_state;
  type t_time_vec  is array (natural range <>) of time;

  procedure expect_hold (
    signal s   : in t_state;
    expected   : t_state;
    t_hold     : time;
    what       : string := "";
    glitch     : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch : time := 0 ns
  );

  procedure expect_change (
    signal s : in t_state;
    target   : t_state;
    t_max    : time;
    t_min    : time := 0 ns;
    what     : string := ""
  );

  procedure expect_transition (
    signal s : in t_state;
    from_val : t_state;
    to_val   : t_state;
    t_min    : time;
    t_max    : time;
    what     : string := "";
    glitch   : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  );

  procedure expect_path (
    signal s : in t_state;
    states   : t_state_vec;
    t_mins   : t_time_vec;
    t_maxs   : t_time_vec;
    what     : string := "";
    glitch   : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  );

end package tbf_seq_enum_pkg;

package body tbf_seq_enum_pkg is

  constant c_Delta_Limit : positive := 16;

  function f_lbl (what : string; dflt : string) return string is
  begin
    if what'length = 0 then
      return dflt;
    end if;
    return what;
  end function f_lbl;

  function f_t (t : time) return string is
  begin
    return tbf_str(t) & " ns";
  end function f_t;

  procedure expect_hold (
    signal s   : in t_state;
    expected   : t_state;
    t_hold     : time;
    what       : string := "";
    glitch     : t_tbf_glitch_mode := TBF_GLITCH_STRICT;
    min_glitch : time := 0 ns
  ) is
    constant lbl      : string := f_lbl(what, "fsm_hold");
    constant t_start  : time := now;
    constant t_end    : time := now + t_hold;
    variable glitches : natural := 0;
    variable rem_t    : time;
    variable sub_t    : time;
    variable t_drop   : time;
    variable recov    : boolean;
    variable dc       : natural;
    variable act_v    : t_state;
  begin
    if s /= expected then
      tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), "0ns", 1, false);
      tbf_fail("seq " & lbl & ": expected state " & state_img(expected)
        & " at start of hold, got " & state_img(s));
      return;
    end if;
    while now < t_end loop
      rem_t := t_end - now;
      wait on s for rem_t;
      if s = expected then
        exit when now >= t_end;
      else
        t_drop := now;
        act_v := s;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if s = expected then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch to " & state_img(act_v)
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
              wait on s for sub_t;
            end if;
            if s = expected and (now - t_drop) < min_glitch then
              glitches := glitches + 1;
              next;
            end if;
          end if;
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_drop - t_start), glitches, false);
          tbf_fail("seq " & lbl & ": glitch/drop from " & state_img(expected)
            & " to " & state_img(act_v) & " at " & f_t(t_drop)
            & " (held " & f_t(t_drop - t_start) & " / " & f_t(t_hold) & ")");
          return;
        end if;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold", lbl, tbf_time_tok(t_hold), tbf_time_tok(t_hold), glitches, true);
  end procedure expect_hold;

  procedure expect_change (
    signal s : in t_state;
    target   : t_state;
    t_max    : time;
    t_min    : time := 0 ns;
    what     : string := ""
  ) is
    constant lbl     : string := f_lbl(what, "fsm_change");
    constant t_start : time := now;
    constant t_end   : time := now + t_max;
    variable rem_t   : time;
  begin
    while s /= target loop
      if now >= t_end then
        tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", 0, false);
        tbf_fail("seq " & lbl & ": target state " & state_img(target)
          & " not reached within " & f_t(t_max) & " (actual " & state_img(s) & ")");
        return;
      end if;
      rem_t := t_end - now;
      wait on s for rem_t;
    end loop;
    if now - t_start < t_min then
      tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, false);
      tbf_fail("seq " & lbl & ": reached state " & state_img(target) & " early after "
        & f_t(now - t_start) & " (min " & f_t(t_min) & ")");
      return;
    end if;
    check_true(true, lbl);
    tbf_seq_emit_meas("change", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, true);
  end procedure expect_change;

  procedure expect_transition (
    signal s : in t_state;
    from_val : t_state;
    to_val   : t_state;
    t_min    : time;
    t_max    : time;
    what     : string := "";
    glitch   : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  ) is
    constant lbl      : string := f_lbl(what, "fsm_transition");
    constant t_start  : time := now;
    constant t_hold_e : time := now + t_min;
    constant t_max_e  : time := now + t_max;
    variable glitches : natural := 0;
    variable rem_t    : time;
    variable t_drop   : time;
    variable recov    : boolean;
    variable dc       : natural;
    variable act_v    : t_state;
  begin
    if s /= from_val then
      tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "0ns", 1, false);
      tbf_fail("seq " & lbl & ": expected start state " & state_img(from_val)
        & ", got " & state_img(s));
      return;
    end if;
    while now < t_hold_e loop
      rem_t := t_hold_e - now;
      wait on s for rem_t;
      if s = from_val then
        exit when now >= t_hold_e;
      else
        t_drop := now;
        act_v := s;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if s = from_val then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch during state " & state_img(from_val)
              & " (0 ns, " & tbf_str(integer(dc)) & " deltas at " & f_t(t_drop) & ")");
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
            tbf_fail("seq " & lbl & ": left state " & state_img(from_val)
              & " to " & state_img(to_val) & " early after " & f_t(t_drop - t_start)
              & " (min " & f_t(t_min) & ")");
          else
            tbf_fail("seq " & lbl & ": unexpected state " & state_img(act_v)
              & " while holding " & state_img(from_val));
          end if;
          return;
        end if;
      end if;
    end loop;
    while s /= to_val loop
      if now >= t_max_e then
        tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", glitches, false);
        tbf_fail("seq " & lbl & ": transition " & state_img(from_val) & "->"
          & state_img(to_val) & " not seen within " & f_t(t_max));
        return;
      end if;
      rem_t := t_max_e - now;
      wait on s for rem_t;
      if s = to_val then
        exit;
      elsif s /= from_val then
        t_drop := now;
        act_v := s;
        recov := false;
        dc := 0;
        for d in 1 to c_Delta_Limit loop
          wait for 0 ns;
          if s = from_val or s = to_val then
            recov := true;
            dc := d;
            exit;
          end if;
        end loop;
        if recov and s = to_val then
          exit;
        elsif recov then
          glitches := glitches + 1;
          if glitch = TBF_GLITCH_STRICT then
            tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
            tbf_fail("seq " & lbl & ": delta-cycle glitch at " & f_t(t_drop)
              & " while awaiting " & state_img(to_val));
            return;
          end if;
        else
          glitches := glitches + 1;
          tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
          tbf_fail("seq " & lbl & ": illegal intermediate state " & state_img(act_v)
            & " between " & state_img(from_val) & " and " & state_img(to_val));
          return;
        end if;
      end if;
    end loop;
    check_true(true, lbl);
    tbf_seq_emit_meas("hold_then", lbl, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), glitches, true);
  end procedure expect_transition;

  procedure expect_path (
    signal s : in t_state;
    states   : t_state_vec;
    t_mins   : t_time_vec;
    t_maxs   : t_time_vec;
    what     : string := "";
    glitch   : t_tbf_glitch_mode := TBF_GLITCH_STRICT
  ) is
    constant lbl    : string := f_lbl(what, "fsm_path");
    constant t0     : time := now;
    constant fail0  : natural := tbf_failures;
    variable n_step : natural;
    variable t_lo   : time;
    variable t_hi   : time;
  begin
    if states'length = 0 then
      return;
    end if;
    if s /= states(states'left) then
      tbf_seq_emit_meas("fsm_path", lbl, state_img(states(states'left)), state_img(s), 1, false);
      tbf_fail("seq " & lbl & ": path expected initial state "
        & state_img(states(states'left)) & ", got " & state_img(s));
      return;
    end if;
    if states'length >= 2 then
      n_step := states'length - 1;
      for k in 0 to n_step - 1 loop
        if k < t_mins'length then
          t_lo := t_mins(t_mins'left + k);
        else
          t_lo := 0 ns;
        end if;
        if k < t_maxs'length then
          t_hi := t_maxs(t_maxs'left + k);
        else
          t_hi := 1 ms;
        end if;
        expect_transition(
          s,
          states(states'left + k),
          states(states'left + k + 1),
          t_lo,
          t_hi,
          lbl & "[" & state_img(states(states'left + k)) & "->" & state_img(states(states'left + k + 1)) & "]",
          glitch
        );
        if tbf_failures > fail0 then
          return;
        end if;
      end loop;
    end if;
    if t_mins'length >= states'length then
      t_lo := t_mins(t_mins'left + states'length - 1);
      if t_lo > 0 ns then
        expect_hold(s, states(states'right), t_lo, lbl & "[" & state_img(states(states'right)) & "]", glitch);
        if tbf_failures > fail0 then
          return;
        end if;
      end if;
    end if;
    tbf_seq_emit_meas("fsm_path", lbl, state_img(states(states'right)), tbf_time_tok(now - t0), 0, true);
  end procedure expect_path;

end package body tbf_seq_enum_pkg;
