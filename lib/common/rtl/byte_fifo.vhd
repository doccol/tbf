--------------------------------------------------------------------------------
-- byte_fifo.vhd
-- Synchronous 8-bit FIFO. Inferred array only.
-- g_DEPTH is the number of bytes (any positive integer). Pointers wrap.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity byte_fifo is
  generic (
    g_DEPTH : positive := 16
  );
  port (
    -- Clock and reset
    i_Clk      : in  std_logic;
    i_Rst      : in  std_logic;  -- sync, active-high
    -- Write
    i_Wr_En    : in  std_logic;
    i_Wr_Data  : in  std_logic_vector(7 downto 0);
    -- Read
    i_Rd_En    : in  std_logic;
    o_Rd_Data  : out std_logic_vector(7 downto 0);
    o_Empty    : out std_logic;
    o_Full     : out std_logic;
    o_Overflow : out std_logic;
    o_Level    : out unsigned(7 downto 0)
  );
end entity byte_fifo;

architecture RTL of byte_fifo is
  type t_Mem is array (0 to g_DEPTH - 1) of std_logic_vector(7 downto 0);
  signal r_Mem      : t_Mem := (others => (others => '0'));
  signal r_Wr_Ptr   : integer range 0 to g_DEPTH - 1 := 0;
  signal r_Rd_Ptr   : integer range 0 to g_DEPTH - 1 := 0;
  signal r_Count    : integer range 0 to g_DEPTH := 0;
  signal r_Empty    : std_logic := '1';
  signal r_Full     : std_logic := '0';
  signal r_Overflow : std_logic := '0';
begin
  o_Empty    <= r_Empty;
  o_Full     <= r_Full;
  o_Overflow <= r_Overflow;
  o_Rd_Data  <= r_Mem(r_Rd_Ptr);
  o_Level    <= to_unsigned(r_Count, 8);

  -- Purpose: Push / pop in one clock. Overflow latches until reset.
  p_FIFO : process (i_Clk)
    variable v_Next : integer range 0 to g_DEPTH;
  begin
    if rising_edge(i_Clk) then
      if i_Rst = '1' then
        r_Wr_Ptr   <= 0;
        r_Rd_Ptr   <= 0;
        r_Count    <= 0;
        r_Empty    <= '1';
        r_Full     <= '0';
        r_Overflow <= '0';
      else
        v_Next := r_Count;
        if i_Wr_En = '1' then
          if r_Count = g_DEPTH then
            r_Overflow <= '1';
          else
            r_Mem(r_Wr_Ptr) <= i_Wr_Data;
            if r_Wr_Ptr = g_DEPTH - 1 then
              r_Wr_Ptr <= 0;
            else
              r_Wr_Ptr <= r_Wr_Ptr + 1;
            end if;
            v_Next := v_Next + 1;
          end if;
        end if;
        if i_Rd_En = '1' and r_Count /= 0 then
          if r_Rd_Ptr = g_DEPTH - 1 then
            r_Rd_Ptr <= 0;
          else
            r_Rd_Ptr <= r_Rd_Ptr + 1;
          end if;
          v_Next := v_Next - 1;
        end if;
        r_Count <= v_Next;
        if v_Next = 0 then
          r_Empty <= '1';
        else
          r_Empty <= '0';
        end if;
        if v_Next = g_DEPTH then
          r_Full <= '1';
        else
          r_Full <= '0';
        end if;
      end if;
    end if;
  end process p_FIFO;
end architecture RTL;
