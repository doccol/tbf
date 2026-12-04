--------------------------------------------------------------------------------
-- tb_tbf_fault_toy.vhd
-- Clean load of fault_toy must PASS on ghdl, stock nvc, and fork NVC.
-- tbf_fault_load("*") applies TBF_FAULT_SPEC when the NVC body has
-- TBF_CAP_FAULT. A portable body returns TBF_HAL_ERR_CAP and the bench
-- continues. Not part of run_all.sh.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_hal_pkg.all;

entity tb_tbf_fault_toy is
end entity tb_tbf_fault_toy;

architecture sim of tb_tbf_fault_toy is

  signal w_Clk   : std_logic := '0';
  signal w_Rst   : std_logic := '1';
  signal w_En    : std_logic := '0';
  signal w_D     : std_logic_vector(7 downto 0) := x"00";
  signal w_Q     : std_logic_vector(7 downto 0);
  signal w_Spare : std_logic_vector(7 downto 0);

begin

  -- Purpose: Free-running 10 ns clock.
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  u_Dut : entity work.fault_toy
    port map (
      clk   => w_Clk,
      rst   => w_Rst,
      en    => w_En,
      d     => w_D,
      q     => w_Q,
      spare => w_Spare
    );

  tbf_watchdog(1 ms);

  -- Purpose: Reset, load x"A5", then x"5A", and check q.
  p_Main : process
    variable rc : integer;
  begin
    tbf_init("tb_tbf_fault_toy");
    rc := tbf_fault_load("*");
    if rc = TBF_HAL_ERR_CAP then
      null;
    end if;

    tbf_test("load_q");
    w_Rst <= '1';
    w_En  <= '0';
    w_D   <= x"00";
    await_cycles(w_Clk, 2);
    w_Rst <= '0';
    w_D   <= x"A5";
    w_En  <= '1';
    await_cycles(w_Clk, 1);
    w_En  <= '0';
    await_cycles(w_Clk, 1);
    check_eq(w_Q, std_logic_vector'(x"A5"), "q_a5");

    w_D  <= x"5A";
    w_En <= '1';
    await_cycles(w_Clk, 1);
    w_En <= '0';
    await_cycles(w_Clk, 1);
    check_eq(w_Q, std_logic_vector'(x"5A"), "q_5a");

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
