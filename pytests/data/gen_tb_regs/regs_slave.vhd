-- Fixture for `tbf gen tb --regs`. Power-on values match regs_slave.regs.yaml.
-- STATUS is read/write so the scaffold sample write to 16#04# still passes.
library ieee;
use ieee.std_logic_1164.all;

entity regs_slave is
  port (
    clk     : in  std_logic;
    rst     : in  std_logic;
    cyc_i   : in  std_logic;
    stb_i   : in  std_logic;
    we_i    : in  std_logic;
    addr_i  : in  std_logic_vector(7 downto 0);
    wdata_i : in  std_logic_vector(31 downto 0);
    rdata_o : out std_logic_vector(31 downto 0);
    ack_o   : out std_logic
  );
end entity regs_slave;

architecture rtl of regs_slave is
  signal r_Ctrl   : std_logic_vector(31 downto 0) := x"00000011";
  signal r_Status : std_logic_vector(31 downto 0) := x"000000A5";
  signal r_Data   : std_logic_vector(31 downto 0) := x"00000100";
  signal r_Flags  : std_logic_vector(31 downto 0) := x"80000000";
  signal r_Count  : std_logic_vector(31 downto 0) := (others => '0');
  signal r_Ack    : std_logic := '0';
  signal r_RData  : std_logic_vector(31 downto 0) := (others => '0');
begin
  ack_o   <= r_Ack;
  rdata_o <= r_RData;

  process (clk)
    variable v_Addr : std_logic_vector(7 downto 0);
    variable v_Rd   : std_logic_vector(31 downto 0);
  begin
    if rising_edge(clk) then
      r_Ack <= '0';
      if rst = '1' then
        r_Ctrl   <= x"00000011";
        r_Status <= x"000000A5";
        r_Data   <= x"00000100";
        r_Flags  <= x"80000000";
        r_Count  <= (others => '0');
        r_RData  <= (others => '0');
      elsif cyc_i = '1' and stb_i = '1' and r_Ack = '0' then
        r_Ack  <= '1';
        v_Addr := addr_i and x"FC";
        v_Rd   := (others => '0');
        if we_i = '1' then
          case v_Addr is
            when x"00" =>
              r_Ctrl <= wdata_i;
            when x"04" =>
              r_Status <= wdata_i;
            when x"10" =>
              r_Flags <= wdata_i;
            when others =>
              null;
          end case;
        else
          case v_Addr is
            when x"00" =>
              v_Rd := r_Ctrl;
            when x"04" =>
              v_Rd := r_Status;
            when x"08" =>
              v_Rd := r_Data;
            when x"10" =>
              v_Rd := r_Flags;
            when x"14" =>
              v_Rd := r_Count;
            when others =>
              null;
          end case;
          r_RData <= v_Rd;
        end if;
      end if;
    end if;
  end process;
end architecture rtl;
