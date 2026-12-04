--------------------------------------------------------------------------------
-- tbf_ep_wb_pkg.vhd
-- Wishbone endpoint (library tbf). One concurrent procedure call is one
-- process: it polls tbf_ep_pending on clk, drives the master BFM, and posts
-- name.write / name.read. Idle leaves m2s at c_tbf_wb_idle.
-- Commands: write, read, expect, rmw, poll, hold_reg, burst_w, burst_r, wait.
-- Analyse after tbf_ep_pkg, tbf_seq_pkg, and tbf_wb_pkg.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.tbf_wb_pkg.all;

package tbf_ep_wb_pkg is

  procedure tbf_ep_wb(
    name            : string;
    signal clk      : in  std_logic;
    signal m2s      : out t_tbf_wb_m2s;
    signal s2m      : in  t_tbf_wb_s2m;
    signal ep_done  : out std_logic;
    timeout_cycles  : natural := 64
  );

end package tbf_ep_wb_pkg;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_seq_pkg.all;
use tbf.tbf_wb_pkg.all;

package body tbf_ep_wb_pkg is

  function f_digit(c : character) return integer is
  begin
    case c is
      when '0' to '9' => return character'pos(c) - character'pos('0');
      when 'a' to 'f' => return character'pos(c) - character'pos('a') + 10;
      when 'A' to 'F' => return character'pos(c) - character'pos('A') + 10;
      when others     => return -1;
    end case;
  end function f_digit;

  -- Token n as 32 bits. Decimal or 0x. Absent token yields zeros and
  -- missing true. A bad token calls tbf_fail.
  procedure p_u32(
    line    : string;
    n       : natural;
    r       : out std_logic_vector(31 downto 0);
    missing : out boolean
  ) is
    constant tok : string := tbf_ep_token(line, n);
    variable u   : unsigned(31 downto 0) := (others => '0');
    variable d   : integer;
    variable s   : integer;
  begin
    missing := tok'length = 0;
    if missing then
      r := std_logic_vector(u);
      return;
    end if;
    if tok'length > 2 and tok(tok'left) = '0'
       and (tok(tok'left + 1) = 'x' or tok(tok'left + 1) = 'X') then
      for i in tok'left + 2 to tok'right loop
        d := f_digit(tok(i));
        if d < 0 then
          tbf_fail("tbf_ep_wb: bad hex token '" & tok & "'");
          r := std_logic_vector(u);
          return;
        end if;
        u := u(27 downto 0) & to_unsigned(d, 4);
      end loop;
      r := std_logic_vector(u);
      return;
    end if;
    s := tok'left;
    for i in s to tok'right loop
      d := f_digit(tok(i));
      if d < 0 or d > 9 then
        tbf_fail("tbf_ep_wb: bad decimal token '" & tok & "'");
        r := std_logic_vector(u);
        return;
      end if;
      u := resize(u * 10 + d, 32);
    end loop;
    r := std_logic_vector(u);
  end procedure p_u32;

  procedure p_take(name : string; variable cmd : out string) is
    constant s : string := tbf_ep_take(name);
  begin
    cmd := (cmd'range => ' ');
    if s'length >= cmd'length then
      cmd(cmd'left to cmd'right) := s(s'left to s'left + cmd'length - 1);
    elsif s'length > 0 then
      cmd(cmd'left to cmd'left + s'length - 1) := s;
    end if;
  end procedure p_take;

  procedure p_burst_w(
    name           : string;
    signal clk     : in  std_logic;
    signal m2s     : out t_tbf_wb_m2s;
    signal s2m     : in  t_tbf_wb_s2m;
    addr           : natural;
    cmd            : string;
    timeout_cycles : natural;
    variable words : inout t_tbf_wb_data
  ) is
    constant hx : std_logic_vector := tbf_ep_bytes(cmd, 2);
    variable nwords : natural;
  begin
    if hx'length = 0 or hx'length mod 32 /= 0 or hx'length / 32 > words'length then
      tbf_fail(name & " burst_w: hex words must be 8 digits each, at most 16");
      return;
    end if;
    nwords := hx'length / 32;
    for i in 0 to nwords - 1 loop
      words(words'left + i) := hx(hx'left - 32 * i downto hx'left - 32 * i - 31);
    end loop;
    tbf_wb_write_burst(clk, m2s, s2m, addr, words(words'left to words'left + nwords - 1),
                       "1111", timeout_cycles, name);
    for i in 0 to nwords - 1 loop
      tbf_ep_post(name, "write", to_integer(signed(words(words'left + i))));
    end loop;
  end procedure p_burst_w;

  procedure tbf_ep_wb(
    name            : string;
    signal clk      : in  std_logic;
    signal m2s      : out t_tbf_wb_m2s;
    signal s2m      : in  t_tbf_wb_s2m;
    signal ep_done  : out std_logic;
    timeout_cycles  : natural := 64
  ) is
    constant c_pad : natural := 256;
    variable cmd    : string(1 to c_pad);
    variable addr_v : std_logic_vector(31 downto 0);
    variable data_v : std_logic_vector(31 downto 0);
    variable mask_v : std_logic_vector(31 downto 0);
    variable wval_v : std_logic_vector(31 downto 0);
    variable sel_v  : std_logic_vector(3 downto 0);
    variable got    : std_logic_vector(31 downto 0);
    variable miss   : boolean;
    variable hit    : boolean;
    variable ok_h   : boolean;
    variable nwords : natural;
    variable cycles : integer;
    variable t_dur  : time;
    variable t_int  : time;
    variable t_start : time;
    variable t_end  : time;
    variable rem_t  : time;
    variable words  : t_tbf_wb_data(0 to 15);
  begin
    m2s <= c_tbf_wb_idle;
    loop
      tbf_ep_wait_pending(name, clk);
      if tbf_ep_pending(name) > 0 then
        tbf_ep_busy(name, true);
        cmd := (others => ' ');
        p_take(name, cmd);
        if tbf_ep_token(cmd, 0) = "write" then
          p_u32(cmd, 1, addr_v, miss);
          p_u32(cmd, 2, data_v, miss);
          p_u32(cmd, 3, got, miss);
          sel_v := got(3 downto 0);
          if miss then
            sel_v := "1111";
          end if;
          tbf_wb_write(clk, m2s, s2m, to_integer(unsigned(addr_v)), data_v,
                       timeout_cycles, name, sel_v);
          tbf_ep_post(name, "write", to_integer(signed(data_v)));
        elsif tbf_ep_token(cmd, 0) = "read" then
          p_u32(cmd, 1, addr_v, miss);
          tbf_wb_read(clk, m2s, s2m, to_integer(unsigned(addr_v)), got,
                      timeout_cycles, name);
          tbf_ep_post(name, "read", to_integer(signed(got)));
        elsif tbf_ep_token(cmd, 0) = "expect" then
          p_u32(cmd, 1, addr_v, miss);
          p_u32(cmd, 2, data_v, miss);
          p_u32(cmd, 3, mask_v, miss);
          if miss then
            mask_v := (others => '1');
          end if;
          tbf_wb_read(clk, m2s, s2m, to_integer(unsigned(addr_v)), got,
                      timeout_cycles, name);
          tbf_ep_post(name, "read", to_integer(signed(got)));
          if (got and mask_v) /= (data_v and mask_v) then
            tbf_seq_emit_meas("reg_expect", name, "0x" & tbf_ep_hex(data_v and mask_v), "0x" & tbf_ep_hex(got and mask_v), 0, false);
            tbf_fail(name & " expect addr 0x" & tbf_ep_hex(addr_v)
                     & " expected 0x" & tbf_ep_hex(data_v and mask_v)
                     & " actual 0x" & tbf_ep_hex(got and mask_v));
          else
            check_true(true, name & " expect");
            tbf_seq_emit_meas("reg_expect", name, "0x" & tbf_ep_hex(data_v and mask_v), "0x" & tbf_ep_hex(got and mask_v), 0, true);
          end if;
        elsif tbf_ep_token(cmd, 0) = "rmw" then
          p_u32(cmd, 1, addr_v, miss);
          p_u32(cmd, 2, data_v, miss);
          p_u32(cmd, 3, mask_v, miss);
          if miss then
            mask_v := (others => '1');
          end if;
          p_u32(cmd, 4, got, miss);
          sel_v := got(3 downto 0);
          if miss then
            sel_v := "1111";
          end if;
          tbf_wb_read(clk, m2s, s2m, to_integer(unsigned(addr_v)), got,
                      timeout_cycles, name);
          wval_v := (got and not mask_v) or (data_v and mask_v);
          tbf_wb_write(clk, m2s, s2m, to_integer(unsigned(addr_v)), wval_v,
                       timeout_cycles, name, sel_v);
          tbf_ep_post(name, "write", to_integer(signed(wval_v)));
        elsif tbf_ep_token(cmd, 0) = "poll" then
          p_u32(cmd, 1, addr_v, miss);
          p_u32(cmd, 2, data_v, miss);
          p_u32(cmd, 3, mask_v, miss);
          if miss then
            mask_v := (others => '1');
          end if;
          t_dur := tbf_ep_time(cmd, 4, 1 us);
          t_int := tbf_ep_time(cmd, 5, 0 ns);
          t_start := now;
          t_end := now + t_dur;
          hit := false;
          loop
            tbf_wb_read(clk, m2s, s2m, to_integer(unsigned(addr_v)), got,
                        timeout_cycles, name);
            if (got and mask_v) = (data_v and mask_v) then
              hit := true;
              exit;
            end if;
            exit when now >= t_end;
            if t_int > 0 ns then
              rem_t := t_end - now;
              if t_int < rem_t then
                rem_t := t_int;
              end if;
              wait for rem_t;
            else
              wait until rising_edge(clk);
            end if;
          end loop;
          tbf_ep_post(name, "read", to_integer(signed(got)));
          if not hit then
            tbf_seq_emit_meas("reg_poll", name, "0x" & tbf_ep_hex(data_v and mask_v), "timeout", 0, false);
            tbf_fail(name & " poll timeout addr 0x" & tbf_ep_hex(addr_v)
                     & " expected 0x" & tbf_ep_hex(data_v and mask_v)
                     & " actual 0x" & tbf_ep_hex(got and mask_v));
          else
            check_true(true, name & " poll");
            tbf_seq_emit_meas("reg_poll", name, tbf_time_tok(t_dur), tbf_time_tok(now - t_start), 0, true);
          end if;
        elsif tbf_ep_token(cmd, 0) = "hold_reg" then
          p_u32(cmd, 1, addr_v, miss);
          p_u32(cmd, 2, data_v, miss);
          p_u32(cmd, 3, mask_v, miss);
          if miss then
            mask_v := (others => '1');
          end if;
          t_dur := tbf_ep_time(cmd, 4, 100 ns);
          t_int := tbf_ep_time(cmd, 5, 0 ns);
          t_start := now;
          t_end := now + t_dur;
          ok_h := true;
          loop
            tbf_wb_read(clk, m2s, s2m, to_integer(unsigned(addr_v)), got,
                        timeout_cycles, name);
            if (got and mask_v) /= (data_v and mask_v) then
              ok_h := false;
              tbf_seq_emit_meas("reg_hold", name, tbf_time_tok(t_dur), tbf_time_tok(now - t_start), 1, false);
              tbf_fail(name & " hold_reg mismatch addr 0x" & tbf_ep_hex(addr_v)
                       & " expected 0x" & tbf_ep_hex(data_v and mask_v)
                       & " actual 0x" & tbf_ep_hex(got and mask_v));
              exit;
            end if;
            exit when now >= t_end;
            if t_int > 0 ns then
              rem_t := t_end - now;
              if t_int < rem_t then
                rem_t := t_int;
              end if;
              wait for rem_t;
            else
              wait until rising_edge(clk);
            end if;
          end loop;
          if ok_h then
            tbf_ep_post(name, "read", to_integer(signed(got)));
            check_true(true, name & " hold_reg");
            tbf_seq_emit_meas("reg_hold", name, tbf_time_tok(t_dur), tbf_time_tok(t_dur), 0, true);
          end if;
        elsif tbf_ep_token(cmd, 0) = "burst_w" then
          p_u32(cmd, 1, addr_v, miss);
          p_burst_w(name, clk, m2s, s2m, to_integer(unsigned(addr_v)),
                    cmd, timeout_cycles, words);
        elsif tbf_ep_token(cmd, 0) = "burst_r" then
          p_u32(cmd, 1, addr_v, miss);
          nwords := tbf_ep_int(cmd, 2);
          if nwords > 16 then
            tbf_fail(name & " burst_r: at most 16 words");
          elsif nwords > 0 then
            tbf_wb_read_burst(clk, m2s, s2m, to_integer(unsigned(addr_v)),
                              words(0 to nwords - 1), "1111", timeout_cycles, name);
            for i in 0 to nwords - 1 loop
              tbf_ep_post(name, "read", to_integer(signed(words(i))));
            end loop;
          end if;
        elsif tbf_ep_token(cmd, 0) = "wait" then
          cycles := tbf_ep_int(cmd, 1);
          for i in 1 to cycles loop
            wait until rising_edge(clk);
          end loop;
          m2s <= c_tbf_wb_idle;
        else
          tbf_fail(name & " unknown command '" & tbf_ep_token(cmd, 0) & "'");
        end if;
        tbf_ep_busy(name, false);
        tbf_ep_done(ep_done);
      end if;
    end loop;
  end procedure tbf_ep_wb;

end package body tbf_ep_wb_pkg;
