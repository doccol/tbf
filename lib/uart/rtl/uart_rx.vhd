--------------------------------------------------------------------------------
-- uart_rx.vhd
-- 8N1 receiver. Framing error if stop != 1.
-- i_Div is clocks per bit, clamped min 4 (same as uart_tx).
-- Start detect uses a 2-FF pair (1 clock after the pin falls). Mid-start,
-- data and stop sample r_RX_Bit (second flop), not the first. The half-bit
-- wait is (DIV/2 - 2) so the mid-start sample sits near the centre of the bit
-- even at DIV=4 (24 MHz / 6 Mbps). DIV>=8 moves one clock earlier vs a plain
-- DIV/2-1 load; still well inside the bit.
-- Example: 50 MHz / 115200 baud => i_Div ~= 434.
--          24 MHz / 6 Mbps      => i_Div = 4.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.wb_pkg.all;

entity uart_rx is
  port (
    -- Clock and reset
    i_Clk       : in  std_logic;
    i_Rst       : in  std_logic;  -- sync, active-high
    i_Enable    : in  std_logic;
    i_Div       : in  unsigned(15 downto 0);
    i_RX_Serial : in  std_logic;
    o_RX_DV     : out std_logic;
    o_RX_Byte   : out std_logic_vector(7 downto 0);
    o_Frame_Err : out std_logic
  );
end entity uart_rx;

architecture RTL of uart_rx is
  type t_SM_Main is (s_Idle, s_RX_Start_Bit, s_RX_Data_Bits, s_RX_Stop_Bit);
  signal r_SM_Main   : t_SM_Main := s_Idle;
  signal r_Shift     : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Bit_Idx   : integer range 0 to 7 := 0;
  signal r_Clk_Count : unsigned(15 downto 0) := (others => '0');
  signal r_RX_Sync   : std_logic := '1';
  signal r_RX_Bit    : std_logic := '1';
  signal r_RX_DV     : std_logic := '0';
  signal r_RX_Byte   : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Frame_Err : std_logic := '0';
begin
  o_RX_DV     <= r_RX_DV;
  o_RX_Byte   <= r_RX_Byte;
  o_Frame_Err <= r_Frame_Err;

  -- Purpose: UART RX state machine. Sample mid-bit. Pulse o_RX_DV one clock.
  p_UART_RX : process (i_Clk)
    variable v_Div  : unsigned(15 downto 0);
    variable v_Half : unsigned(15 downto 0);
  begin
    if rising_edge(i_Clk) then
      -- Default: DV / framing error are pulses
      r_RX_DV     <= '0';
      r_Frame_Err <= '0';

      if i_Rst = '1' then
        r_SM_Main   <= s_Idle;
        r_Shift     <= (others => '0');
        r_Bit_Idx   <= 0;
        r_Clk_Count <= (others => '0');
        r_RX_Sync   <= '1';
        r_RX_Bit    <= '1';
        r_RX_Byte   <= (others => '0');
      else
        r_RX_Sync <= to_01_bit(i_RX_Serial);
        r_RX_Bit  <= r_RX_Sync;
        if i_Div < 4 then
          v_Div := to_unsigned(4, 16);
        else
          v_Div := i_Div;
        end if;
        v_Half := shift_right(v_Div, 1);

        if i_Enable = '0' then
          r_SM_Main <= s_Idle;
        else
          case r_SM_Main is
            when s_Idle =>
              -- Wait for start bit (line goes low). Detect is 1 clock late
              -- (2-FF); load half-2 so we sample near mid-bit (DIV=4 => 0).
              if r_RX_Bit = '1' and r_RX_Sync = '0' then
                r_Clk_Count <= v_Half - 2;
                r_SM_Main   <= s_RX_Start_Bit;
              end if;

            when s_RX_Start_Bit =>
              -- Check mid-start still low (reject glitch). Sample 2nd flop.
              if r_Clk_Count = 0 then
                if r_RX_Bit = '0' then
                  r_Clk_Count <= v_Div - 1;
                  r_Bit_Idx   <= 0;
                  r_SM_Main   <= s_RX_Data_Bits;
                else
                  r_SM_Main <= s_Idle;
                end if;
              else
                r_Clk_Count <= r_Clk_Count - 1;
              end if;

            when s_RX_Data_Bits =>
              -- Sample LSB first (settled r_RX_Bit, not the first sync flop)
              if r_Clk_Count = 0 then
                r_Shift     <= r_RX_Bit & r_Shift(7 downto 1);
                r_Clk_Count <= v_Div - 1;
                if r_Bit_Idx = 7 then
                  r_SM_Main <= s_RX_Stop_Bit;
                else
                  r_Bit_Idx <= r_Bit_Idx + 1;
                end if;
              else
                r_Clk_Count <= r_Clk_Count - 1;
              end if;

            when s_RX_Stop_Bit =>
              -- Stop must be 1; else pulse framing error with the byte
              if r_Clk_Count = 0 then
                r_RX_Byte <= r_Shift;
                r_RX_DV   <= '1';
                if r_RX_Bit = '0' then
                  r_Frame_Err <= '1';
                end if;
                r_SM_Main <= s_Idle;
              else
                r_Clk_Count <= r_Clk_Count - 1;
              end if;

            -- coverage off  (waiver: unreachable FSM recovery arm, all enum states decoded)
            when others =>
              r_SM_Main <= s_Idle;
            -- coverage on
          end case;
        end if;
      end if;
    end if;
  end process p_UART_RX;
end architecture RTL;
