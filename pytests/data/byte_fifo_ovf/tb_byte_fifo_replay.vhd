-- Replay of planted_bmc/engine_0/trace.yw failed_assert=a_ovf_set fail_step=6
-- Verdict is tbf_fail / tbf_finish. No PSL is required.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_pkg.all;

entity tb_byte_fifo_replay is
end entity;

architecture sim of tb_byte_fifo_replay is
  constant c_period : time := 10 ns;
  signal clk : std_logic := '0';
  signal i_Rd_En : std_logic := '0';
  signal i_Rst : std_logic := '0';
  signal i_Track : std_logic := '0';
  signal i_Wr_Data : std_logic_vector(7 downto 0) := (others => '0');
  signal i_Wr_En : std_logic := '0';
  signal full : std_logic := '0';
  signal ovf : std_logic := '0';
  signal empty : std_logic := '0';
  signal o_Rd_Data : std_logic_vector(7 downto 0);
  signal o_Level : unsigned(7 downto 0);
  type t_stim is record
    i_Rd_En : std_logic;
    i_Rst : std_logic;
    i_Track : std_logic;
    i_Wr_Data : std_logic_vector(7 downto 0);
    i_Wr_En : std_logic;
  end record;
  type t_stim_vec is array (natural range <>) of t_stim;
  constant c_stim : t_stim_vec(0 to 6) := (
    0 => (i_Rd_En => '0', i_Rst => '1', i_Track => '0', i_Wr_Data => "00000000", i_Wr_En => '0'),
    1 => (i_Rd_En => '0', i_Rst => '0', i_Track => '1', i_Wr_Data => "00000000", i_Wr_En => '1'),
    2 => (i_Rd_En => '0', i_Rst => '0', i_Track => '1', i_Wr_Data => "00000000", i_Wr_En => '1'),
    3 => (i_Rd_En => '0', i_Rst => '0', i_Track => '0', i_Wr_Data => "00000000", i_Wr_En => '1'),
    4 => (i_Rd_En => '0', i_Rst => '0', i_Track => '0', i_Wr_Data => "00000000", i_Wr_En => '1'),
    5 => (i_Rd_En => '0', i_Rst => '0', i_Track => '0', i_Wr_Data => "00000000", i_Wr_En => '1'),
    6 => (i_Rd_En => '0', i_Rst => '0', i_Track => '0', i_Wr_Data => "00000000", i_Wr_En => '0')
  );
begin
  clk_gen : process
  begin
    clk <= '0';
    wait for c_period / 2;
    loop
      clk <= '1';
      wait for c_period / 2;
      clk <= '0';
      wait for c_period / 2;
    end loop;
  end process;

  u_dut : entity work.byte_fifo
    generic map (g_DEPTH => 4)
    port map (
      i_Clk => clk,
      i_Rst => i_Rst,
      i_Wr_En => i_Wr_En,
      i_Wr_Data => i_Wr_Data,
      i_Rd_En => i_Rd_En,
      o_Rd_Data => o_Rd_Data,
      o_Empty => empty,
      o_Full => full,
      o_Overflow => ovf,
      o_Level => o_Level
    );

  stim_p : process
  begin
    tbf_init("tb_byte_fifo_replay");
    -- Cycle 0 is applied at time 0, before the first rising edge.
    i_Rd_En <= c_stim(0).i_Rd_En;
    i_Rst <= c_stim(0).i_Rst;
    i_Track <= c_stim(0).i_Track;
    i_Wr_Data <= c_stim(0).i_Wr_Data;
    i_Wr_En <= c_stim(0).i_Wr_En;
    for i in c_stim'range loop
      wait until rising_edge(clk);
      if i < c_stim'high then
        i_Rd_En <= c_stim(i + 1).i_Rd_En;
        i_Rst <= c_stim(i + 1).i_Rst;
        i_Track <= c_stim(i + 1).i_Track;
        i_Wr_Data <= c_stim(i + 1).i_Wr_Data;
        i_Wr_En <= c_stim(i + 1).i_Wr_En;
      end if;
    end loop;
    wait for c_period;
    tbf_finish;
    wait;
  end process;

  -- Translated next-consequent. Sampled on the edge; checked on the following edge.
  check_p : process (clk)
    variable ante : boolean := false;
    variable which : integer := 0;
  begin
    if rising_edge(clk) then
      if ante then
        if which = 1 then
          check_eq(ovf, '1', "a_ovf_set");
        end if;
        if which = 2 then
          check_eq(ovf, '1', "a_ovf_sticky");
        end if;
        if which = 3 then
          check_eq(empty, '1', "a_rst");
        end if;
        ante := false;
      end if;
      if i_Rst = '0' and i_Wr_En = '1' and full = '1' then
        ante := true;
        which := 1;  -- a_ovf_set
      end if;
      if i_Rst = '0' and ovf = '1' then
        ante := true;
        which := 2;  -- a_ovf_sticky
      end if;
      if i_Rst = '1' then
        ante := true;
        which := 3;  -- a_rst
      end if;
    end if;
  end process;
end architecture sim;
