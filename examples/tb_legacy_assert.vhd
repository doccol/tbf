--------------------------------------------------------------------------------
-- tb_legacy_assert.vhd
-- Plain VHDL-2008 assert bench. It does not reference the tbf packages, so
-- the runner classifies it as a legacy bench.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity tb_legacy_assert is
end entity tb_legacy_assert;

architecture sim of tb_legacy_assert is
  signal a : unsigned(7 downto 0) := (others => '0');
  signal b : unsigned(7 downto 0) := (others => '0');
  signal y : unsigned(7 downto 0);
begin
  y <= a + b;

  process
  begin
    a <= to_unsigned(12, 8);
    b <= to_unsigned(30, 8);
    wait for 10 ns;
    assert y = to_unsigned(42, 8) report "legacy adder mismatch" severity error;
    finish;
    wait;
  end process;
end architecture sim;
