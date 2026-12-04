library ieee;
use ieee.std_logic_1164.all;

entity rig_toy is
  generic (
    g_DELAY  : natural := 3;
    g_INVERT : boolean := false
  );
  port (
    clk    : in  std_logic;
    rst    : in  std_logic;
    din    : in  std_logic_vector(3 downto 0);
    dout   : out std_logic_vector(3 downto 0);
    strobe : out std_logic
  );
end entity rig_toy;

architecture rtl of rig_toy is
  signal sh     : std_logic_vector(63 downto 0) := (others => '0');
  signal din0_q : std_logic := '0';
  signal left   : natural := 0;
  signal stb    : std_logic := '0';
begin
  dout <= sh(g_DELAY * 4 - 1 downto (g_DELAY - 1) * 4) when g_DELAY > 0 else sh(3 downto 0);
  strobe <= stb;

  process (clk) is
    variable v : std_logic_vector(3 downto 0);
  begin
    if rising_edge(clk) then
      if rst = '1' then
        sh <= (others => '0');
        din0_q <= '0';
        left <= 0;
        stb <= '0';
      else
        v := din;
        if g_INVERT then
          v := not din;
        end if;
        sh <= sh(59 downto 0) & v;
        if left = 0 then
          if din(0) = '1' and din0_q = '0' then
            stb <= '1';
            left <= 2;
          end if;
        else
          stb <= '1';
          if left > 1 then
            left <= left - 1;
          elsif din(0) = '0' then
            stb <= '0';
            left <= 0;
          end if;
        end if;
        din0_q <= din(0);
      end if;
    end if;
  end process;
end architecture rtl;
