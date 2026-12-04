--------------------------------------------------------------------------------
-- Tiny what-if bench around udp_cap_rle. g_STUCK/=0 holds i_Enable low.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_hal_pkg.all;

entity tb_tbf_rle_whatif is
  generic (
    g_STUCK : integer := 1
  );
end entity tb_tbf_rle_whatif;

architecture sim of tb_tbf_rle_whatif is
  signal w_Clk     : std_logic := '0';
  signal w_Rst     : std_logic := '1';
  signal w_En      : std_logic := '0';
  signal w_Clr     : std_logic := '0';
  signal w_Valid   : std_logic := '0';
  signal w_Sample  : std_logic_vector(7 downto 0) := (others => '0');
  signal w_Time    : unsigned(63 downto 0) := (others => '0');
  signal w_Flush   : std_logic := '0';
  signal w_Stop    : std_logic := '0';
  signal w_Space   : std_logic := '1';
  signal w_Wr      : std_logic;
  signal w_Byte    : std_logic_vector(7 downto 0);
  signal w_RecTime : unsigned(63 downto 0);
  signal w_Drop    : std_logic;
  signal w_Samp    : std_logic;
  signal w_Pending : std_logic;
begin
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  u_Dut : entity work.udp_cap_rle
    port map (
      i_Clk       => w_Clk,
      i_Rst       => w_Rst,
      i_Enable    => w_En,
      i_Clr       => w_Clr,
      i_Valid     => w_Valid,
      i_Sample    => w_Sample,
      i_Time      => w_Time,
      i_Flush     => w_Flush,
      i_Stop      => w_Stop,
      i_Space_Ge2 => w_Space,
      o_Wr_En     => w_Wr,
      o_Byte      => w_Byte,
      o_Rec_Time  => w_RecTime,
      o_Drop      => w_Drop,
      o_Samp      => w_Samp,
      o_Pending   => w_Pending
    );

  tbf_watchdog(1 ms);

  p_Main : process
    variable rc : integer;
  begin
    tbf_init("tb_tbf_rle_whatif");
    rc := tbf_fault_load("*");
    if rc = TBF_HAL_ERR_CAP then
      null;
    end if;

    tbf_test("sample");
    w_Rst <= '1';
    w_En  <= '0';
    await_cycles(w_Clk, 2);
    w_Rst <= '0';
    await_cycles(w_Clk, 1);
    if g_STUCK = 0 then
      w_En <= '1';
    else
      w_En <= '0';
    end if;
    await_cycles(w_Clk, 1);
    w_Sample <= x"A5";
    w_Valid  <= '1';
    await_cycles(w_Clk, 1);
    wait for 1 ns;
    check_eq(w_Pending, '1', "pending");
    w_Valid <= '0';
    await_cycles(w_Clk, 1);

    tbf_finish;
    wait;
  end process p_Main;
end architecture sim;
