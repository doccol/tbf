--------------------------------------------------------------------------------
-- tb_tbf_wave_bench.vhd
-- Signal-heavy synthetic benchmark (256 x 32-bit = 8,192 toggling flip-flops
-- over 20,000 clock cycles) to measure full --wave vs --wave-on-error=20us.
-- Fails at the final cycle when g_FAIL=1 so --wave-on-error flushes its ring.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;

entity tb_tbf_wave_bench is
  generic (
    g_CYCLES : positive := 20000;
    g_FAIL   : natural  := 1
  );
end entity tb_tbf_wave_bench;

architecture sim of tb_tbf_wave_bench is
  type t_reg_arr is array (0 to 255) of unsigned(31 downto 0);
  signal w_Clk  : std_logic := '0';
  signal r_Regs : t_reg_arr := (others => (others => '0'));
begin
  w_Clk <= not w_Clk after 5 ns;

  p_Toggle : process(w_Clk)
  begin
    if rising_edge(w_Clk) then
      for i in 0 to 255 loop
        r_Regs(i) <= (r_Regs(i) sll 1) xor to_unsigned(i * 16#9E37# + 1, 32);
      end loop;
    end if;
  end process p_Toggle;

  p_Main : process
  begin
    tbf_init("tb_tbf_wave_bench");
    for c in 1 to g_CYCLES loop
      wait until rising_edge(w_Clk);
    end loop;
    if g_FAIL = 1 then
      check_eq(to_integer(r_Regs(0)(7 downto 0)), -1, "end_of_soak_fault");
    else
      check_true(true, "soak_complete");
    end if;
    tbf_finish;
    wait;
  end process p_Main;
end architecture sim;
