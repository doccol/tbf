--------------------------------------------------------------------------------
-- tb_tbf_axis.vhd
-- Source BFM -> 8-deep register-slice FIFO -> sink BFM.
-- 20 frames at throttle 0, then 20 at 50 percent, both sides.
-- g_FAIL 1 flips one beat in the slice. g_FAIL 2 clears the first tlast.
-- g_FAIL 3 asks the source for throttle 100, which must fail, not hang.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_rand_pkg.all;
use tbf.tbf_axis_pkg.all;

entity tb_tbf_axis is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_axis;

architecture sim of tb_tbf_axis is

  constant c_Depth : natural := 8;
  constant c_W     : natural := 16;

  type t_beat is record
    d    : std_logic_vector(c_W - 1 downto 0);
    last : std_logic;
  end record;
  type t_mem is array (0 to c_Depth - 1) of t_beat;

  signal w_Clk     : std_logic := '0';
  signal w_Go      : std_logic := '0';
  signal w_SrcDone : std_logic := '0';
  signal w_SnkDone : std_logic := '0';

  signal w_S_Tvalid : std_logic := '0';
  signal w_S_Tready : std_logic := '0';
  signal w_S_Tlast  : std_logic := '0';
  signal w_S_Tdata  : std_logic_vector(c_W - 1 downto 0) := (others => '0');

  signal w_M_Tvalid : std_logic := '0';
  signal w_M_Tready : std_logic := '0';
  signal w_M_Tlast  : std_logic := '0';
  signal w_M_Tdata  : std_logic_vector(c_W - 1 downto 0) := (others => '0');

  shared variable sb : t_tbf_axis_sb;

begin

  tbf_clk_gen(w_Clk, 10 ns);
  tbf_watchdog(50 ms);

  -- One-beat-visible register slice in front of an 8-deep buffer.
  p_Slice : process
    variable mem     : t_mem := (others => (d => (others => '0'), last => '0'));
    variable v_wr    : natural range 0 to c_Depth - 1 := 0;
    variable v_rd    : natural range 0 to c_Depth - 1 := 0;
    variable v_cnt   : natural range 0 to c_Depth := 0;
    variable v_fault : boolean := false;
    variable v_in    : boolean;
    variable v_out   : boolean;
    variable v_beat  : t_beat;
  begin
    w_S_Tready <= '1';
    w_M_Tvalid <= '0';
    w_M_Tlast  <= '0';
    w_M_Tdata  <= (others => '0');
    wait until rising_edge(w_Clk);
    loop
      v_in := w_S_Tvalid = '1' and w_S_Tready = '1';
      v_out := w_M_Tvalid = '1' and w_M_Tready = '1';
      if v_out then
        v_cnt := v_cnt - 1;
        if v_rd = c_Depth - 1 then
          v_rd := 0;
        else
          v_rd := v_rd + 1;
        end if;
      end if;
      if v_in then
        v_beat.d := w_S_Tdata;
        v_beat.last := w_S_Tlast;
        if g_FAIL = 1 and not v_fault then
          v_beat.d(0) := not v_beat.d(0);
          v_fault := true;
        elsif g_FAIL = 2 and not v_fault and v_beat.last = '1' then
          v_beat.last := '0';
          v_fault := true;
        end if;
        mem(v_wr) := v_beat;
        if v_wr = c_Depth - 1 then
          v_wr := 0;
        else
          v_wr := v_wr + 1;
        end if;
        v_cnt := v_cnt + 1;
      end if;
      if v_cnt < c_Depth then
        w_S_Tready <= '1';
      else
        w_S_Tready <= '0';
      end if;
      if v_cnt > 0 then
        w_M_Tvalid <= '1';
        w_M_Tdata  <= mem(v_rd).d;
        w_M_Tlast  <= mem(v_rd).last;
      else
        w_M_Tvalid <= '0';
        w_M_Tlast  <= '0';
      end if;
      wait until rising_edge(w_Clk);
    end loop;
  end process p_Slice;

  p_Src : process
    variable rng : t_tbf_rand;
    variable iv  : integer_vector(0 to 7);
    variable n   : integer;
    variable pct : natural;
  begin
    wait until w_Go = '1';
    rng.seed(tbf_test_seed);
    for ph in 0 to 1 loop
      if ph = 0 then
        pct := 0;
      elsif g_FAIL = 3 then
        pct := 100;
      else
        pct := 50;
      end if;
      for k in 1 to 20 loop
        n := rng.uniform(1, 8);
        for i in 0 to n - 1 loop
          iv(i) := rng.uniform(0, 1000);
        end loop;
        sb.push(iv(0 to n - 1));
        tbf_axis_send(w_Clk, w_S_Tvalid, w_S_Tready, w_S_Tdata, w_S_Tlast,
          iv(0 to n - 1), rng, pct);
      end loop;
    end loop;
    w_SrcDone <= '1';
    wait;
  end process p_Src;

  p_Snk : process
    variable rng    : t_tbf_rand;
    variable got    : integer_vector(0 to 63);
    variable nbeats : natural;
    variable pct    : natural;
  begin
    wait until w_Go = '1';
    rng.seed(tbf_test_seed + 97);
    for ph in 0 to 1 loop
      if ph = 0 then
        pct := 0;
      else
        pct := 50;
      end if;
      for k in 1 to 20 loop
        tbf_axis_recv(w_Clk, w_M_Tvalid, w_M_Tready, w_M_Tdata, w_M_Tlast,
          got, nbeats, rng, pct);
        sb.compare(got(0 to nbeats - 1), "frame");
      end loop;
    end loop;
    sb.check_empty("axis");
    w_SnkDone <= '1';
    wait;
  end process p_Snk;

  p_Main : process
  begin
    tbf_init("tb_tbf_axis");
    tbf_test("loopback");
    sb.init("axis");
    w_Go <= '1';
    wait until w_SrcDone = '1' and w_SnkDone = '1';
    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
