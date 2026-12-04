library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_pkg.all;

entity tb_bisect_demo is
end entity tb_bisect_demo;

architecture TB of tb_bisect_demo is
  signal a, b, sum, dif, mx : unsigned(7 downto 0) := (others => '0');
  signal par : std_logic;
begin
  u_dut : entity work.bis_alu
    port map (a => a, b => b, sum => sum, dif => dif, mx => mx, par => par);

  p_Main : process
  begin
    tbf_init("tb_bisect_demo", seed => 1);
    tbf_test("alu");
    for i in 0 to 15 loop
      a <= to_unsigned(i * 13 mod 256, 8);
      b <= to_unsigned(i * 7 mod 256, 8);
      wait for 1 ns;
      check_eq(sum, to_unsigned((i * 13 + i * 7) mod 256, 8), "sum");
      check_eq(dif, to_unsigned((i * 13 - i * 7) mod 256, 8), "dif");
      check_eq(mx, to_unsigned(i * 13 mod 256, 8), "max");
    end loop;
    tbf_finish;
    wait;
  end process p_Main;
end architecture TB;
