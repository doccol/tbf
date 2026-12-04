--------------------------------------------------------------------------------
-- init_mismatch.vhd
-- Seeded synth/sim mismatch: r is initialised to '1' in RTL, but the async
-- reset value is '0'. With rst and load held low, RTL simulation keeps the
-- initial '1'; synthesis drops the initial value and q comes up '0'.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

entity init_mismatch is
  port (
    clk  : in  std_logic;
    rst  : in  std_logic;
    load : in  std_logic;
    d    : in  std_logic;
    q    : out std_logic
  );
end entity init_mismatch;

architecture rtl of init_mismatch is
  signal r : std_logic := '1';
begin
  q <= r;

  -- Purpose: Async reset to '0'; otherwise load d when load is high.
  p_Reg : process (clk, rst) is
  begin
    if rst = '1' then
      r <= '0';
    elsif rising_edge(clk) then
      if load = '1' then
        r <= d;
      end if;
    end if;
  end process p_Reg;

end architecture rtl;
