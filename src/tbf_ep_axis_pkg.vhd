--------------------------------------------------------------------------------
-- tbf_ep_axis_pkg.vhd
-- AXI-Stream source and sink endpoints (library tbf).
-- One concurrent procedure call is one process. Give the source and the sink
-- different endpoint names.
--
-- tdata's port width is the beat width and must be a multiple of 8, at most
-- 32 bits (beats travel through tbf_axis_send / tbf_axis_recv as integers).
-- A hex byte string is one frame. Bytes are grouped into beats of
-- tdata'length/8 bytes. The first byte is the most significant lane of the
-- first beat. A last beat that is not full is zero-padded in the least
-- significant lanes (no tkeep). Example, 32-bit tdata, "0102030405":
--   beat 0 = 01020304, beat 1 = 05000000, tlast on beat 1.
--
-- Source commands:
--   send <hexbytes> [throttle_pct]   one frame, then posts <name>.frame val=beats
--   gap <cycles>                     tvalid low for that many rising edges
-- Sink commands:
--   expect <hexbytes> <timeout_ns>   one frame; mismatch or timeout calls
--                                    tbf_fail naming the endpoint and beat index,
--                                    then posts <name>.frame val=beats
--   expect_none <ns>                 tbf_fail if tvalid is high in that window
-- Throttle rng is seeded from tbf_seed on the first command.
-- Analyse after tbf_ep_pkg and tbf_axis_pkg.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package tbf_ep_axis_pkg is

  procedure tbf_ep_axis_src (
    name           : string;
    signal clk     : in  std_logic;
    signal tvalid  : out std_logic;
    signal tready  : in  std_logic;
    signal tdata   : out std_logic_vector;
    signal tlast   : out std_logic;
    signal ep_done : out std_logic;
    throttle_pct   : natural := 0
  );

  procedure tbf_ep_axis_sink (
    name           : string;
    signal clk     : in  std_logic;
    signal tvalid  : in  std_logic;
    signal tready  : out std_logic;
    signal tdata   : in  std_logic_vector;
    signal tlast   : in  std_logic;
    signal ep_done : out std_logic;
    throttle_pct   : natural := 0;
    timeout_cycles : natural := 100000
  );

end package tbf_ep_axis_pkg;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_rand_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_axis_pkg.all;

package body tbf_ep_axis_pkg is

  constant c_MaxBeats : natural := 64;

  type t_str is access string;

  impure function f_digit (c : character) return integer is
  begin
    case c is
      when '0' to '9' => return character'pos(c) - character'pos('0');
      when 'a' to 'f' => return character'pos(c) - character'pos('a') + 10;
      when 'A' to 'F' => return character'pos(c) - character'pos('A') + 10;
      when others     => return -1;
    end case;
  end function f_digit;

  -- Pack hex token tok into integer beats. First byte is the MSB lane.
  -- Incomplete last beat is zero-padded on the LSB side. nbeats is iv'length
  -- used; unused lanes stay 0. On a bad token nbeats comes back 0.
  procedure p_pack (
    tok    : string;
    bpb    : natural;
    width  : natural;
    variable iv     : out integer_vector;
    variable nbeats : out natural
  ) is
    variable nbytes : natural;
    variable sl     : std_logic_vector(31 downto 0);
    variable bi     : natural;
    variable bv     : integer;
    variable hi, lo : integer;
    variable nb     : natural;
  begin
    nbeats := 0;
    for i in iv'range loop
      iv(i) := 0;
    end loop;
    if tok'length = 0 then
      tbf_fail("axis frame hex is empty");
      return;
    end if;
    if tok'length mod 2 /= 0 then
      tbf_fail("axis frame hex length is not a whole number of bytes");
      return;
    end if;
    nbytes := tok'length / 2;
    nb := (nbytes + bpb - 1) / bpb;
    if nb > iv'length then
      tbf_fail("axis frame longer than " & integer'image(iv'length) & " beats");
      return;
    end if;
    for i in 0 to nb - 1 loop
      sl := (others => '0');
      for b in 0 to bpb - 1 loop
        bi := i * bpb + b;
        if bi < nbytes then
          hi := f_digit(tok(tok'left + 2 * bi));
          lo := f_digit(tok(tok'left + 2 * bi + 1));
          if hi < 0 or lo < 0 then
            tbf_fail("axis frame bad hex '" & tok & "'");
            hi := 0;
            lo := 0;
          end if;
          bv := hi * 16 + lo;
          sl(31 - 8 * b downto 24 - 8 * b) := std_logic_vector(to_unsigned(bv, 8));
        end if;
      end loop;
      iv(i) := to_integer(signed(sl(31 downto 32 - width)));
    end loop;
    nbeats := nb;
  end procedure p_pack;

  procedure tbf_ep_axis_src (
    name           : string;
    signal clk     : in  std_logic;
    signal tvalid  : out std_logic;
    signal tready  : in  std_logic;
    signal tdata   : out std_logic_vector;
    signal tlast   : out std_logic;
    signal ep_done : out std_logic;
    throttle_pct   : natural := 0
  ) is
    variable rng     : t_tbf_rand;
    variable seeded  : boolean := false;
    variable cmd     : t_str;
    variable op      : t_str;
    variable bpb     : natural;
    variable thr     : natural;
    variable nbeats  : natural;
    variable iv      : integer_vector(0 to c_MaxBeats - 1);
    variable gap_n   : integer;
  begin
    tvalid <= '0';
    tlast  <= '0';
    tdata  <= (tdata'range => '0');
    if tdata'length mod 8 /= 0 or tdata'length = 0 or tdata'length > 32 then
      tbf_fail(name & " tdata width must be 8, 16, 24 or 32");
      wait;
    end if;
    bpb := tdata'length / 8;
    loop
      tbf_ep_wait_pending(name, clk);
      if tbf_ep_pending(name) > 0 then
        if not seeded then
          rng.seed(tbf_seed);
          seeded := true;
        end if;
        tbf_ep_busy(name, true);
        if cmd /= null then
          deallocate(cmd);
        end if;
        cmd := new string'(tbf_ep_take(name));
        if op /= null then
          deallocate(op);
        end if;
        op := new string'(tbf_ep_token(cmd.all, 0));
        if op.all = "send" then
          p_pack(tbf_ep_token(cmd.all, 1), bpb, tdata'length, iv, nbeats);
          thr := tbf_ep_int(cmd.all, 2, throttle_pct);
          tbf_axis_send(clk, tvalid, tready, tdata, tlast,
                        iv(0 to nbeats - 1), rng, thr);
          tbf_ep_post(name, "frame", nbeats);
        elsif op.all = "gap" then
          gap_n := tbf_ep_int(cmd.all, 1, 0);
          tvalid <= '0';
          tlast  <= '0';
          for i in 1 to gap_n loop
            wait until rising_edge(clk);
          end loop;
        else
          tbf_fail(name & " unknown command '" & op.all & "'");
        end if;
        tbf_ep_busy(name, false);
        tbf_ep_done(ep_done);
      end if;
    end loop;
  end procedure tbf_ep_axis_src;

  procedure tbf_ep_axis_sink (
    name           : string;
    signal clk     : in  std_logic;
    signal tvalid  : in  std_logic;
    signal tready  : out std_logic;
    signal tdata   : in  std_logic_vector;
    signal tlast   : in  std_logic;
    signal ep_done : out std_logic;
    throttle_pct   : natural := 0;
    timeout_cycles : natural := 100000
  ) is
    variable rng      : t_tbf_rand;
    variable seeded   : boolean := false;
    variable cmd      : t_str;
    variable op       : t_str;
    variable bpb      : natural;
    variable nbeats   : natural;
    variable iv       : integer_vector(0 to c_MaxBeats - 1);
    variable per      : time;
    variable v_n      : natural;
    variable v_cyc    : natural;
    variable v_beat   : integer;
    variable tmo_ns   : integer;
    variable cyc      : natural;
    variable win      : time;
    variable t0       : time;
    variable saw      : std_logic;
  begin
    tready <= '0';
    if tdata'length mod 8 /= 0 or tdata'length = 0 or tdata'length > 32 then
      tbf_fail(name & " tdata width must be 8, 16, 24 or 32");
      wait;
    end if;
    bpb := tdata'length / 8;
    wait until rising_edge(clk);
    t0 := now;
    wait until rising_edge(clk);
    per := now - t0;
    if per = 0 ns then
      per := 1 ns;
    end if;
    loop
      wait until rising_edge(clk);
      if tbf_ep_pending(name) > 0 then
        if not seeded then
          rng.seed(tbf_seed);
          seeded := true;
        end if;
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
          if tbf_ep_token(cmd.all, 2) = "" then
            tbf_fail(name & " expect needs timeout_ns");
          end if;
          p_pack(tbf_ep_token(cmd.all, 1), bpb, tdata'length, iv, nbeats);
          tmo_ns := tbf_ep_int(cmd.all, 2, 0);
          cyc := tmo_ns / (per / 1 ns);
          if cyc < 1 then
            cyc := 1;
          end if;
          if cyc > timeout_cycles then
            cyc := timeout_cycles;
          end if;
          -- Same ready throttle as tbf_axis_recv. A miss or a timeout names
          -- this endpoint and the beat index we were on.
          v_n := 0;
          v_cyc := 0;
          tready <= '0';
          wait until rising_edge(clk);
          v_cyc := 1;
          loop
            while throttle_pct > 0 and rng.chance(throttle_pct) loop
              tready <= '0';
              wait until rising_edge(clk);
              v_cyc := v_cyc + 1;
              if v_cyc >= cyc then
                tbf_fail(name & " expect beat " & integer'image(v_n) & " timeout");
              end if;
            end loop;
            tready <= '1';
            wait until rising_edge(clk);
            v_cyc := v_cyc + 1;
            if tvalid = '1' then
              v_beat := to_integer(signed(tdata));
              if v_n >= nbeats then
                tbf_fail(name & " expect beat " & integer'image(v_n) & " extra data");
              elsif v_beat /= iv(v_n) then
                tbf_fail(name & " expect beat " & integer'image(v_n)
                  & " got " & tbf_ep_hex(std_logic_vector(to_signed(v_beat, tdata'length)))
                  & " wanted " & tbf_ep_hex(std_logic_vector(to_signed(iv(v_n), tdata'length))));
              end if;
              v_n := v_n + 1;
              if tlast = '1' then
                tready <= '0';
                if v_n /= nbeats then
                  tbf_fail(name & " expect beat " & integer'image(v_n) & " early tlast");
                end if;
                exit;
              end if;
            end if;
            if v_cyc >= cyc then
              tready <= '0';
              tbf_fail(name & " expect beat " & integer'image(v_n) & " timeout");
            end if;
          end loop;
          tbf_ep_post(name, "frame", nbeats);
          tready <= '0';
          check_true(true, name & " expect");
        elsif op.all = "expect_none" then
          tmo_ns := tbf_ep_int(cmd.all, 1, 0);
          win := tmo_ns * 1 ns;
          t0 := now;
          tready <= '0';
          while now - t0 < win loop
            wait until rising_edge(clk) for win - (now - t0);
            exit when now - t0 >= win;
            saw := tvalid;
            if saw = '1' then
              tbf_fail(name & " expect_none saw tvalid");
            end if;
          end loop;
          if saw /= '1' then
            check_true(true, name & " expect_none");
          end if;
        else
          tbf_fail(name & " unknown command '" & op.all & "'");
        end if;
        tbf_ep_busy(name, false);
        tbf_ep_done(ep_done);
      end if;
    end loop;
  end procedure tbf_ep_axis_sink;

end package body tbf_ep_axis_pkg;
