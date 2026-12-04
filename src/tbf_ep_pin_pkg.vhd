--------------------------------------------------------------------------------
-- tbf_ep_pin_pkg.vhd
-- Generic GPIO / pin-level endpoint (library tbf).
-- One concurrent procedure call is one process. Driver and monitor need
-- different endpoint names.
--
-- Driver commands (values: decimal, 0x hex, or 0b binary; durations support
-- unit suffixes fs/ps/ns/us/ms/s or integer ns):
--   set <val> [mask]           drive masked bits, others keep. Mask defaults
--                              to every bit. Posts <name>.set val=<vector>
--                              clipped to 31 bits (bit index i has weight 2^i).
--   pulse <val> <time> [mask]  drive, then restore those bits after time.
--                              Posts <name>.set with the restored vector.
--   glitch <time> [mask]       flip masked bits for time (0ns = delta), restore.
--   bounce <val> <edges> <min> <max> [mask] [seed]
--                              seeded switch chatter ending at val.
--   burst <val> <cnt> <hi> <lo> [mask]
--                              drive cnt pulses of val then idle.
--   wait <time>
-- Monitor samples pins on every rising clk (events b<i>_rise / b<i>_fall), and
-- wakes immediately on kick for async or clocked commands:
--   expect <val> <mask> <timeout>
--   expect_edge <bit> <rise|fall> <timeout>
--   expect_stable <mask> <time>
--   hold <val> <mask> <time> [strict|ignore_delta|warn_delta|clocked]
--   hold_then <from> <to> <mask> <min_time> <max_time> [mode]
--   expect_change <val> <mask> <max_time> [min_time]
--   expect_pulse <bit> <0|1> <min_time> <max_time> <wait_timeout> [mode]
-- Analyse after tbf_ep_pkg and tbf_seq_pkg.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

package tbf_ep_pin_pkg is

  procedure tbf_ep_pin_drv (
    name       : string;
    signal clk : in  std_logic;
    signal pins : inout std_logic_vector;
    signal ep_done : out std_logic
  );

  procedure tbf_ep_pin_mon (
    name       : string;
    signal clk : in  std_logic;
    signal pins : in  std_logic_vector;
    signal ep_done : out std_logic
  );

end package tbf_ep_pin_pkg;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library std;
use std.textio.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_seq_pkg.all;

package body tbf_ep_pin_pkg is

  impure function f_digit (c : character) return integer is
  begin
    case c is
      when '0' to '9' => return character'pos(c) - character'pos('0');
      when 'a' to 'f' => return character'pos(c) - character'pos('a') + 10;
      when 'A' to 'F' => return character'pos(c) - character'pos('A') + 10;
      when others     => return -1;
    end case;
  end function f_digit;

  -- Decimal / 0x via tbf_ep_int. 0b is local so tbf_ep_pkg stays unchanged.
  impure function f_pin_int (line : string; n : natural; dflt : integer := 0) return integer is
    constant tok : string := tbf_ep_token(line, n);
    variable v   : integer := 0;
    variable d   : integer;
  begin
    if tok'length = 0 then
      return dflt;
    end if;
    if tok'length > 2 and tok(tok'left) = '0' and (tok(tok'left + 1) = 'b' or tok(tok'left + 1) = 'B') then
      for i in tok'left + 2 to tok'right loop
        d := f_digit(tok(i));
        if d < 0 or d > 1 then
          tbf_fail("tbf_ep_pin: bad binary token '" & tok & "'");
          return dflt;
        end if;
        v := v * 2 + d;
      end loop;
      return v;
    end if;
    return tbf_ep_int(line, n, dflt);
  end function f_pin_int;

  impure function f_has_tok (line : string; n : natural) return boolean is
    constant tok : string := tbf_ep_token(line, n);
  begin
    return tok'length > 0;
  end function f_has_tok;

  function f_bit (v : integer; idx : integer) return std_logic is
    variable u : unsigned(30 downto 0);
  begin
    if idx < 0 or idx > 30 or v < 0 then
      return '0';
    end if;
    u := to_unsigned(v, 31);
    return u(idx);
  end function f_bit;

  function f_vec_int (pins : std_logic_vector) return integer is
    variable u : unsigned(30 downto 0) := (others => '0');
  begin
    for i in pins'range loop
      if i >= 0 and i <= 30 and pins(i) = '1' then
        u(i) := '1';
      end if;
    end loop;
    return to_integer(u);
  end function f_vec_int;

  function f_match (pins : std_logic_vector; val : integer; mask : integer) return boolean is
  begin
    for i in pins'range loop
      if i >= 0 and i <= 30 and f_bit(mask, i) = '1' then
        if pins(i) /= '0' and pins(i) /= '1' then
          return false;
        end if;
        if pins(i) /= f_bit(val, i) then
          return false;
        end if;
      end if;
    end loop;
    return true;
  end function f_match;

  procedure p_apply (
    variable cur : inout std_logic_vector;
    val          : integer;
    mask         : integer;
    use_mask     : boolean
  ) is
  begin
    for i in cur'range loop
      if not use_mask or (i >= 0 and i <= 30 and f_bit(mask, i) = '1') then
        if i >= 0 and i <= 30 then
          cur(i) := f_bit(val, i);
        else
          cur(i) := '0';
        end if;
      end if;
    end loop;
  end procedure p_apply;

  function f_glitch_mode (line : string; n : natural) return natural is
    constant tok : string := tbf_ep_token(line, n);
  begin
    if tok = "ignore_delta" then
      return 1;
    elsif tok = "warn_delta" then
      return 2;
    elsif tok = "clocked" then
      return 3;
    end if;
    return 0;
  end function f_glitch_mode;

  function f_inv_sl (v : std_logic) return std_logic is
  begin
    if v = '0' or v = 'L' then
      return '1';
    end if;
    return '0';
  end function f_inv_sl;

  procedure tbf_ep_pin_drv (
    name        : string;
    signal clk  : in  std_logic;
    signal pins : inout std_logic_vector;
    signal ep_done : out std_logic
  ) is
    variable cmd      : line;
    variable op       : line;
    variable val      : integer;
    variable mask     : integer;
    variable use_mask : boolean;
    variable t_dur    : time;
    variable t_lo     : time;
    variable t_hi     : time;
    variable edges    : integer;
    variable cnt      : integer;
    variable seed_v   : integer;
    variable q_s      : integer;
    variable r_s      : integer;
    variable span     : integer;
    variable unit_t   : time;
    variable dt       : time;
    variable step     : integer;
    variable cur_v    : std_logic_vector(pins'range);
    variable saved    : std_logic_vector(pins'range);
    variable hold     : std_logic_vector(pins'range) := (others => '0');
  begin
    -- Start at the signal's own initial level ('1' only; U, X, Z read as 0), so
    -- an active-low pin declared "11" is not pulled low at time zero.
    for i in pins'range loop
      if pins(i) = '1' or pins(i) = 'H' then
        hold(i) := '1';
      end if;
    end loop;
    pins <= hold;
    loop
      tbf_ep_wait_pending(name, clk);
      if tbf_ep_pending(name) > 0 then
        tbf_ep_busy(name, true);
        if cmd /= null then
          deallocate(cmd);
        end if;
        cmd := new string'(tbf_ep_take(name));
        if op /= null then
          deallocate(op);
        end if;
        op := new string'(tbf_ep_token(cmd.all, 0));
        if op.all = "set" then
          val := f_pin_int(cmd.all, 1, 0);
          use_mask := f_has_tok(cmd.all, 2);
          mask := f_pin_int(cmd.all, 2, 0);
          p_apply(hold, val, mask, use_mask);
          pins <= hold;
          tbf_ep_post(name, "set", f_vec_int(hold));
        elsif op.all = "pulse" then
          val := f_pin_int(cmd.all, 1, 0);
          t_dur := tbf_ep_time(cmd.all, 2, 0 ns);
          use_mask := f_has_tok(cmd.all, 3);
          mask := f_pin_int(cmd.all, 3, 0);
          saved := hold;
          p_apply(hold, val, mask, use_mask);
          pins <= hold;
          if t_dur > 0 ns then
            wait for t_dur;
          end if;
          if use_mask then
            for i in hold'range loop
              if i >= 0 and i <= 30 and f_bit(mask, i) = '1' then
                hold(i) := saved(i);
              end if;
            end loop;
          else
            hold := saved;
          end if;
          pins <= hold;
          tbf_ep_post(name, "set", f_vec_int(hold));
        elsif op.all = "glitch" then
          t_dur := tbf_ep_time(cmd.all, 1, 0 ns);
          use_mask := f_has_tok(cmd.all, 2);
          mask := f_pin_int(cmd.all, 2, 0);
          saved := hold;
          for i in hold'range loop
            if not use_mask or (i >= 0 and i <= 30 and f_bit(mask, i) = '1') then
              hold(i) := f_inv_sl(hold(i));
            end if;
          end loop;
          pins <= hold;
          if t_dur <= 0 ns then
            wait for 0 ns;
          else
            wait for t_dur;
          end if;
          hold := saved;
          pins <= hold;
          tbf_ep_post(name, "glitch", f_vec_int(hold));
          wait for 0 ns;
        elsif op.all = "bounce" then
          val := f_pin_int(cmd.all, 1, 0);
          edges := tbf_ep_int(cmd.all, 2, 5);
          if edges < 1 then
            edges := 1;
          end if;
          t_lo := tbf_ep_time(cmd.all, 3, 10 ns);
          t_hi := tbf_ep_time(cmd.all, 4, 100 ns);
          use_mask := f_has_tok(cmd.all, 5);
          mask := f_pin_int(cmd.all, 5, 0);
          seed_v := tbf_ep_int(cmd.all, 6, 1);
          if seed_v <= 0 then
            seed_v := 1;
          end if;
          seed_v := seed_v mod 2147483647;
          if seed_v = 0 then
            seed_v := 1;
          end if;
          span := 0;
          unit_t := 1 ns;
          if t_hi > t_lo then
            if (t_hi - t_lo) >= 1 sec then
              unit_t := 1 ms;
              span := integer((t_hi - t_lo) / 1 ms);
            else
              unit_t := 1 ns;
              span := integer((t_hi - t_lo) / 1 ns);
            end if;
          end if;
          cur_v := hold;
          p_apply(cur_v, val, mask, use_mask);
          -- Start from inverted target on masked bits
          for i in cur_v'range loop
            if not use_mask or (i >= 0 and i <= 30 and f_bit(mask, i) = '1') then
              cur_v(i) := f_inv_sl(cur_v(i));
            end if;
          end loop;
          for e in 1 to edges loop
            if e = edges then
              p_apply(cur_v, val, mask, use_mask);
            else
              for i in cur_v'range loop
                if not use_mask or (i >= 0 and i <= 30 and f_bit(mask, i) = '1') then
                  cur_v(i) := f_inv_sl(cur_v(i));
                end if;
              end loop;
            end if;
            hold := cur_v;
            pins <= hold;
            q_s := seed_v / 127773;
            r_s := seed_v mod 127773;
            seed_v := 16807 * r_s - 2836 * q_s;
            if seed_v <= 0 then
              seed_v := seed_v + 2147483647;
            end if;
            if span > 0 then
              step := seed_v mod (span + 1);
            else
              step := 0;
            end if;
            dt := t_lo + step * unit_t;
            if dt <= 0 ns then
              wait for 0 ns;
            else
              wait for dt;
            end if;
          end loop;
          p_apply(hold, val, mask, use_mask);
          pins <= hold;
          tbf_ep_post(name, "bounce", f_vec_int(hold));
          wait for 0 ns;
        elsif op.all = "burst" then
          val := f_pin_int(cmd.all, 1, 1);
          cnt := tbf_ep_int(cmd.all, 2, 1);
          t_hi := tbf_ep_time(cmd.all, 3, 10 ns);
          t_lo := tbf_ep_time(cmd.all, 4, 10 ns);
          use_mask := f_has_tok(cmd.all, 5);
          mask := f_pin_int(cmd.all, 5, 0);
          saved := hold;
          for i in 1 to cnt loop
            p_apply(hold, val, mask, use_mask);
            pins <= hold;
            if t_hi > 0 ns then
              wait for t_hi;
            else
              wait for 0 ns;
            end if;
            if use_mask then
              for b in hold'range loop
                if b >= 0 and b <= 30 and f_bit(mask, b) = '1' then
                  hold(b) := saved(b);
                end if;
              end loop;
            else
              hold := saved;
            end if;
            pins <= hold;
            if i < cnt then
              if t_lo > 0 ns then
                wait for t_lo;
              else
                wait for 0 ns;
              end if;
            end if;
          end loop;
          tbf_ep_post(name, "burst", f_vec_int(hold));
          wait for 0 ns;
        elsif op.all = "wait" then
          t_dur := tbf_ep_time(cmd.all, 1, 0 ns);
          if t_dur > 0 ns then
            wait for t_dur;
          end if;
        else
          tbf_fail(name & " unknown command '" & op.all & "'");
        end if;
        tbf_ep_busy(name, false);
        tbf_ep_done(ep_done);
      end if;
    end loop;
  end procedure tbf_ep_pin_drv;

  procedure tbf_ep_pin_mon (
    name        : string;
    signal clk  : in  std_logic;
    signal pins : in  std_logic_vector;
    signal ep_done : out std_logic
  ) is
    variable prev     : std_logic_vector(pins'range);
    variable cmd      : line;
    variable op       : line;
    variable val      : integer;
    variable from_v   : integer;
    variable to_v     : integer;
    variable mask     : integer;
    variable t_dur    : time;
    variable t_min    : time;
    variable t_max    : time;
    variable t_wait   : time;
    variable t_start  : time;
    variable t_end    : time;
    variable t_hold_e : time;
    variable t_drop   : time;
    variable rem_t    : time;
    variable mode     : natural;
    variable bitn     : integer;
    variable lvl_i    : integer;
    variable lvl_sl   : std_logic;
    variable opp_sl   : std_logic;
    variable edge     : line;
    variable lim      : time;
    variable hit      : boolean;
    variable ok_hold  : boolean;
    variable recov    : boolean;
    variable dc       : natural;
    variable glitches : natural;
    variable act_i    : integer;
    variable act_sl   : std_logic;
    variable snap     : std_logic_vector(pins'range);

    procedure p_sample is
      variable vi : integer;
    begin
      vi := f_vec_int(pins);
      for i in pins'range loop
        if pins(i) /= prev(i) then
          if prev(i) /= '1' and pins(i) = '1' then
            tbf_ep_post(name, "b" & integer'image(i) & "_rise", vi);
          elsif prev(i) /= '0' and pins(i) = '0' then
            tbf_ep_post(name, "b" & integer'image(i) & "_fall", vi);
          elsif pins(i) = '1' then
            tbf_ep_post(name, "b" & integer'image(i) & "_rise", vi);
          elsif pins(i) = '0' then
            tbf_ep_post(name, "b" & integer'image(i) & "_fall", vi);
          end if;
        end if;
      end loop;
      prev := pins;
    end procedure p_sample;

  begin
    prev := pins;
    loop
      if tbf_ep_pending(name) = 0 then
        wait on clk, tbf_ep_kick_sig;
        if rising_edge(clk) then
          p_sample;
        end if;
      end if;
      if tbf_ep_pending(name) > 0 then
        tbf_ep_busy(name, true);
        if cmd /= null then
          deallocate(cmd);
        end if;
        cmd := new string'(tbf_ep_take(name));
        if op /= null then
          deallocate(op);
        end if;
        op := new string'(tbf_ep_token(cmd.all, 0));
        if op.all = "expect" then
          val := f_pin_int(cmd.all, 1, 0);
          mask := f_pin_int(cmd.all, 2, 0);
          t_dur := tbf_ep_time(cmd.all, 3, 0 ns);
          t_start := now;
          lim := now + t_dur;
          hit := false;
          loop
            if f_match(pins, val, mask) then
              hit := true;
              exit;
            end if;
            exit when now >= lim;
            wait until rising_edge(clk) for (lim - now);
            if rising_edge(clk) then
              p_sample;
            end if;
          end loop;
          if not hit then
            tbf_seq_emit_meas("expect", name, integer'image(val), "timeout", 0, false);
            tbf_fail(name & " expect timeout expected=" & integer'image(val)
              & " mask=" & integer'image(mask)
              & " actual=" & integer'image(f_vec_int(pins)));
          else
            check_true(true, name & " expect");
            tbf_seq_emit_meas("expect", name, integer'image(val), tbf_time_tok(now - t_start), 0, true);
          end if;
        elsif op.all = "expect_edge" then
          bitn := f_pin_int(cmd.all, 1, 0);
          if edge /= null then
            deallocate(edge);
          end if;
          edge := new string'(tbf_ep_token(cmd.all, 2));
          t_dur := tbf_ep_time(cmd.all, 3, 0 ns);
          if bitn < pins'low or bitn > pins'high then
            tbf_fail(name & " expect_edge bit " & integer'image(bitn) & " out of range");
          elsif edge.all /= "rise" and edge.all /= "fall" then
            tbf_fail(name & " expect_edge wants rise or fall, got '" & edge.all & "'");
          else
            lim := now + t_dur;
            hit := false;
            loop
              exit when now >= lim;
              wait until rising_edge(clk) for (lim - now);
              if rising_edge(clk) then
                if (edge.all = "rise" and prev(bitn) /= '1' and pins(bitn) = '1')
                   or (edge.all = "fall" and prev(bitn) /= '0' and pins(bitn) = '0') then
                  hit := true;
                end if;
                p_sample;
              end if;
              exit when hit;
            end loop;
            if not hit then
              tbf_fail(name & " expect_edge timeout bit=" & integer'image(bitn)
                & " " & edge.all
                & " actual=" & integer'image(f_vec_int(pins)));
            else
              check_true(true, name & " expect_edge");
            end if;
          end if;
        elsif op.all = "expect_stable" then
          mask := f_pin_int(cmd.all, 1, 0);
          t_dur := tbf_ep_time(cmd.all, 2, 0 ns);
          snap := pins;
          lim := now + t_dur;
          hit := true;
          while now < lim loop
            wait until rising_edge(clk) for (lim - now);
            if rising_edge(clk) then
              p_sample;
              for i in pins'range loop
                if i >= 0 and i <= 30 and f_bit(mask, i) = '1' then
                  if pins(i) /= snap(i) then
                    hit := false;
                  end if;
                end if;
              end loop;
              if not hit then
                tbf_fail(name & " expect_stable violated mask=" & integer'image(mask)
                  & " actual=" & integer'image(f_vec_int(pins)));
                exit;
              end if;
            end if;
          end loop;
          if hit then
            check_true(true, name & " expect_stable");
          end if;
        elsif op.all = "hold" then
          val := f_pin_int(cmd.all, 1, 0);
          mask := f_pin_int(cmd.all, 2, 0);
          t_dur := tbf_ep_time(cmd.all, 3, 0 ns);
          mode := f_glitch_mode(cmd.all, 4);
          t_start := now;
          t_end := now + t_dur;
          glitches := 0;
          ok_hold := true;
          if not f_match(pins, val, mask) then
            ok_hold := false;
            tbf_seq_emit_meas("hold", name, tbf_time_tok(t_dur), "0ns", 1, false);
            tbf_fail(name & " hold expected=" & integer'image(val)
              & " at start, actual=" & integer'image(f_vec_int(pins)));
          elsif mode = 3 then
            while now < t_end loop
              wait until rising_edge(clk) for (t_end - now);
              if rising_edge(clk) then
                p_sample;
                if not f_match(pins, val, mask) then
                  t_drop := now;
                  glitches := 1;
                  ok_hold := false;
                  tbf_seq_emit_meas("hold", name, tbf_time_tok(t_dur), tbf_time_tok(t_drop - t_start), glitches, false);
                  tbf_fail(name & " hold clocked mismatch at " & tbf_str(t_drop)
                    & " ns (expected=" & integer'image(val) & " actual=" & integer'image(f_vec_int(pins)) & ")");
                  exit;
                end if;
              end if;
            end loop;
          else
            while now < t_end loop
              rem_t := t_end - now;
              wait on pins, clk for rem_t;
              if rising_edge(clk) then
                p_sample;
              end if;
              if f_match(pins, val, mask) then
                exit when now >= t_end;
              else
                t_drop := now;
                act_i := f_vec_int(pins);
                recov := false;
                dc := 0;
                for d in 1 to 16 loop
                  wait for 0 ns;
                  if f_match(pins, val, mask) then
                    recov := true;
                    dc := d;
                    exit;
                  end if;
                end loop;
                if recov then
                  glitches := glitches + 1;
                  if mode = 0 then
                    ok_hold := false;
                    tbf_seq_emit_meas("hold", name, tbf_time_tok(t_dur), tbf_time_tok(t_drop - t_start), glitches, false);
                    tbf_fail(name & " hold delta-cycle glitch (0 ns, " & integer'image(dc)
                      & " deltas; held " & tbf_str(t_drop - t_start) & " / " & tbf_str(t_dur) & " ns)");
                    exit;
                  elsif mode = 2 then
                    tbf_warn(name & " hold delta-cycle glitch (" & integer'image(dc) & " deltas at " & tbf_str(t_drop) & " ns)");
                    tbf_ep_post(name, "delta_glitch", integer(dc));
                  else
                    tbf_ep_post(name, "delta_glitch", integer(dc));
                  end if;
                else
                  glitches := glitches + 1;
                  ok_hold := false;
                  tbf_seq_emit_meas("hold", name, tbf_time_tok(t_dur), tbf_time_tok(t_drop - t_start), glitches, false);
                  tbf_fail(name & " hold glitch/drop to " & integer'image(act_i)
                    & " at " & tbf_str(t_drop) & " ns (held "
                    & tbf_str(t_drop - t_start) & " / " & tbf_str(t_dur) & " ns)");
                  exit;
                end if;
              end if;
            end loop;
          end if;
          if ok_hold then
            check_true(true, name & " hold");
            tbf_seq_emit_meas("hold", name, tbf_time_tok(t_dur), tbf_time_tok(t_dur), glitches, true);
          end if;
        elsif op.all = "hold_then" then
          from_v := f_pin_int(cmd.all, 1, 0);
          to_v := f_pin_int(cmd.all, 2, 0);
          mask := f_pin_int(cmd.all, 3, 0);
          t_min := tbf_ep_time(cmd.all, 4, 0 ns);
          t_max := tbf_ep_time(cmd.all, 5, 0 ns);
          mode := f_glitch_mode(cmd.all, 6);
          t_start := now;
          t_hold_e := now + t_min;
          t_end := now + t_max;
          glitches := 0;
          ok_hold := true;
          if not f_match(pins, from_v, mask) then
            ok_hold := false;
            tbf_seq_emit_meas("hold_then", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "0ns", 1, false);
            tbf_fail(name & " hold_then expected start=" & integer'image(from_v)
              & " actual=" & integer'image(f_vec_int(pins)));
          else
            while now < t_hold_e loop
              rem_t := t_hold_e - now;
              wait on pins, clk for rem_t;
              if rising_edge(clk) then
                p_sample;
              end if;
              if f_match(pins, from_v, mask) then
                exit when now >= t_hold_e;
              elsif mode = 3 then
                if not rising_edge(clk) then
                  next;
                end if;
                ok_hold := false;
                tbf_seq_emit_meas("hold_then", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 1, false);
                tbf_fail(name & " hold_then early change at " & tbf_str(now - t_start) & " ns (min " & tbf_str(t_min) & " ns)");
                exit;
              else
                t_drop := now;
                act_i := f_vec_int(pins);
                recov := false;
                dc := 0;
                for d in 1 to 16 loop
                  wait for 0 ns;
                  if f_match(pins, from_v, mask) then
                    recov := true;
                    dc := d;
                    exit;
                  end if;
                end loop;
                if recov then
                  glitches := glitches + 1;
                  if mode = 0 then
                    ok_hold := false;
                    tbf_seq_emit_meas("hold_then", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
                    tbf_fail(name & " hold_then delta-cycle glitch during min hold (0 ns, "
                      & integer'image(dc) & " deltas at " & tbf_str(t_drop) & " ns)");
                    exit;
                  end if;
                else
                  glitches := glitches + 1;
                  ok_hold := false;
                  tbf_seq_emit_meas("hold_then", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
                  if f_match(pins, to_v, mask) then
                    tbf_fail(name & " hold_then early transition to " & integer'image(to_v)
                      & " after " & tbf_str(t_drop - t_start) & " ns (min " & tbf_str(t_min) & " ns)");
                  else
                    tbf_fail(name & " hold_then glitch to " & integer'image(act_i)
                      & " at " & tbf_str(t_drop) & " ns during min hold");
                  end if;
                  exit;
                end if;
              end if;
            end loop;
            if ok_hold then
              while not f_match(pins, to_v, mask) loop
                if now >= t_end then
                  ok_hold := false;
                  tbf_seq_emit_meas("hold_then", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", glitches, false);
                  tbf_fail(name & " hold_then transition timeout expected=" & integer'image(to_v)
                    & " within " & tbf_str(t_max) & " ns actual=" & integer'image(f_vec_int(pins)));
                  exit;
                end if;
                wait on pins, clk for (t_end - now);
                if rising_edge(clk) then
                  p_sample;
                end if;
                if f_match(pins, to_v, mask) then
                  exit;
                elsif not f_match(pins, from_v, mask) and mode /= 3 then
                  t_drop := now;
                  act_i := f_vec_int(pins);
                  recov := false;
                  dc := 0;
                  for d in 1 to 16 loop
                    wait for 0 ns;
                    if f_match(pins, from_v, mask) or f_match(pins, to_v, mask) then
                      recov := true;
                      dc := d;
                      exit;
                    end if;
                  end loop;
                  if recov and f_match(pins, to_v, mask) then
                    exit;
                  elsif recov then
                    glitches := glitches + 1;
                    if mode = 0 then
                      ok_hold := false;
                      tbf_seq_emit_meas("hold_then", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
                      tbf_fail(name & " hold_then delta-cycle glitch at " & tbf_str(t_drop) & " ns");
                      exit;
                    end if;
                  else
                    glitches := glitches + 1;
                    ok_hold := false;
                    tbf_seq_emit_meas("hold_then", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
                    tbf_fail(name & " hold_then unexpected value " & integer'image(act_i)
                      & " while awaiting " & integer'image(to_v));
                    exit;
                  end if;
                end if;
              end loop;
            end if;
          end if;
          if ok_hold then
            check_true(true, name & " hold_then");
            tbf_seq_emit_meas("hold_then", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), glitches, true);
          end if;
        elsif op.all = "expect_change" then
          val := f_pin_int(cmd.all, 1, 0);
          mask := f_pin_int(cmd.all, 2, 0);
          t_max := tbf_ep_time(cmd.all, 3, 0 ns);
          t_min := tbf_ep_time(cmd.all, 4, 0 ns);
          t_start := now;
          t_end := now + t_max;
          hit := true;
          while not f_match(pins, val, mask) loop
            if now >= t_end then
              hit := false;
              tbf_seq_emit_meas("change", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", 0, false);
              tbf_fail(name & " expect_change timeout expected=" & integer'image(val)
                & " mask=" & integer'image(mask)
                & " actual=" & integer'image(f_vec_int(pins)));
              exit;
            end if;
            wait on pins, clk for (t_end - now);
            if rising_edge(clk) then
              p_sample;
            end if;
          end loop;
          if hit then
            if now - t_start < t_min then
              tbf_seq_emit_meas("change", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, false);
              tbf_fail(name & " expect_change early after " & tbf_str(now - t_start) & " ns (min " & tbf_str(t_min) & " ns)");
            else
              check_true(true, name & " expect_change");
              tbf_seq_emit_meas("change", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), 0, true);
            end if;
          end if;
        elsif op.all = "expect_pulse" then
          bitn := f_pin_int(cmd.all, 1, 0);
          lvl_i := f_pin_int(cmd.all, 2, 1);
          t_min := tbf_ep_time(cmd.all, 3, 0 ns);
          t_max := tbf_ep_time(cmd.all, 4, 0 ns);
          t_wait := tbf_ep_time(cmd.all, 5, 1 ms);
          mode := f_glitch_mode(cmd.all, 6);
          if lvl_i = 0 then
            lvl_sl := '0';
            opp_sl := '1';
          else
            lvl_sl := '1';
            opp_sl := '0';
          end if;
          if bitn < pins'low or bitn > pins'high then
            tbf_fail(name & " expect_pulse bit " & integer'image(bitn) & " out of range");
          else
            t_end := now + t_wait;
            hit := true;
            while pins(bitn) /= lvl_sl loop
              if now >= t_end then
                hit := false;
                tbf_seq_emit_meas("pulse", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", 0, false);
                tbf_fail(name & " expect_pulse start timeout bit=" & integer'image(bitn));
                exit;
              end if;
              wait on pins, clk for (t_end - now);
              if rising_edge(clk) then
                p_sample;
              end if;
            end loop;
            if hit then
              t_start := now;
              t_hold_e := now + t_min;
              t_end := now + t_max;
              glitches := 0;
              ok_hold := true;
              while now < t_hold_e loop
                wait on pins, clk for (t_hold_e - now);
                if rising_edge(clk) then
                  p_sample;
                end if;
                if pins(bitn) = lvl_sl then
                  exit when now >= t_hold_e;
                else
                  t_drop := now;
                  act_sl := pins(bitn);
                  recov := false;
                  dc := 0;
                  for d in 1 to 16 loop
                    wait for 0 ns;
                    if pins(bitn) = lvl_sl then
                      recov := true;
                      dc := d;
                      exit;
                    end if;
                  end loop;
                  if recov then
                    glitches := glitches + 1;
                    if mode = 0 then
                      ok_hold := false;
                      tbf_seq_emit_meas("pulse", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
                      tbf_fail(name & " expect_pulse delta-cycle glitch (0 ns, " & integer'image(dc) & " deltas)");
                      exit;
                    end if;
                  else
                    glitches := glitches + 1;
                    ok_hold := false;
                    tbf_seq_emit_meas("pulse", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(t_drop - t_start), glitches, false);
                    tbf_fail(name & " expect_pulse short pulse " & tbf_str(t_drop - t_start)
                      & " ns (min " & tbf_str(t_min) & " ns, got " & tbf_str(act_sl) & ")");
                    exit;
                  end if;
                end if;
              end loop;
              if ok_hold then
                while pins(bitn) /= opp_sl loop
                  if now >= t_end then
                    ok_hold := false;
                    tbf_seq_emit_meas("pulse", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), "timeout", glitches, false);
                    tbf_fail(name & " expect_pulse longer than " & tbf_str(t_max) & " ns");
                    exit;
                  end if;
                  wait on pins, clk for (t_end - now);
                  if rising_edge(clk) then
                    p_sample;
                  end if;
                end loop;
              end if;
              if ok_hold then
                check_true(true, name & " expect_pulse");
                tbf_seq_emit_meas("pulse", name, tbf_time_tok(t_min) & ".." & tbf_time_tok(t_max), tbf_time_tok(now - t_start), glitches, true);
              end if;
            end if;
          end if;
        else
          tbf_fail(name & " unknown command '" & op.all & "'");
        end if;
        tbf_ep_busy(name, false);
        tbf_ep_done(ep_done);
      end if;
    end loop;
  end procedure tbf_ep_pin_mon;

end package body tbf_ep_pin_pkg;
