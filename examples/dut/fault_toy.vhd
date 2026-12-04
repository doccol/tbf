--------------------------------------------------------------------------------
-- fault_toy.vhd
-- Clocked, reset-synchronous 8-bit register. q loads d when en = '1'.
-- spare is a second register the fault toy testbench never checks.
-- The first assignment to q is the data load, so a source mutation of q
-- replaces that load and leaves the reset assignment alone.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

entity fault_toy is
  port (
    clk   : in  std_logic;
    rst   : in  std_logic;
    en    : in  std_logic;
    d     : in  std_logic_vector(7 downto 0);
    q     : out std_logic_vector(7 downto 0);
    spare : out std_logic_vector(7 downto 0)
  );
end entity fault_toy;

architecture rtl of fault_toy is
  signal spare_q : std_logic_vector(7 downto 0) := x"00";
begin

  spare <= spare_q;

  -- Purpose: Load q from d, and keep a spare register the bench ignores.
  p_Regs : process (clk) is
  begin
    if rising_edge(clk) then
      if en = '1' and rst = '0' then
        q <= d;
      elsif rst = '1' then
        q <= x"00";
      end if;
      if rst = '1' then
        spare_q <= x"00";
      else
        spare_q <= not spare_q;
      end if;
    end if;
  end process p_Regs;

end architecture rtl;
