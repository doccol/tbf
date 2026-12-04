library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity bis_alu is
  port (
    a   : in  unsigned(7 downto 0);
    b   : in  unsigned(7 downto 0);
    sum : out unsigned(7 downto 0);
    dif : out unsigned(7 downto 0);
    mx  : out unsigned(7 downto 0);
    par : out std_logic
  );
end entity bis_alu;

architecture RTL of bis_alu is
begin
  -- region: sum
  sum <= a + b;

  -- region: dif
  dif <= a - b;

  -- region: max
  mx <= a when a >= b else b;

  -- region: parity
  par <= xor a;
end architecture RTL;
