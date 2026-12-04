--------------------------------------------------------------------------------
-- tb_tbf_init_mismatch.vhd
-- Holds rst low and expects q = '1' from the RTL initial value. A
-- post-synth netlist that drops the initial value fails this check.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;

entity tb_tbf_init_mismatch is
end entity tb_tbf_init_mismatch;

architecture sim of tb_tbf_init_mismatch is

  signal w_Clk  : std_logic := '0';
  signal w_Rst  : std_logic := '0';
  signal w_Load : std_logic := '0';
  signal w_D    : std_logic := '0';
  signal w_Q    : std_logic;

begin

  -- Purpose: Free-running 10 ns clock.
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  u_Dut : entity work.init_mismatch
    port map (
      clk  => w_Clk,
      rst  => w_Rst,
      load => w_Load,
      d    => w_D,
      q    => w_Q
    );

  tbf_watchdog(1 ms);

  -- Purpose: Never assert reset; check the power-up value after a few clocks.
  p_Main : process
  begin
    tbf_init("tb_tbf_init_mismatch");
    tbf_test("powerup_is_one");
    w_Rst  <= '0';
    w_Load <= '0';
    w_D    <= '0';
    await_cycles(w_Clk, 4);
    check_eq(w_Q, '1', "q_powerup");
    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
