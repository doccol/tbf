--------------------------------------------------------------------------------
-- uart_tx.vhd
-- 8N1 transmitter. LSB first. Bit time = i_Div clocks, clamped min 4
-- (same as uart_rx; do not run TX at 2 while RX is at 4).
-- Example: 50 MHz / 115200 baud => i_Div ~= 434.
--          24 MHz / 6 Mbps      => i_Div = 4.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity uart_tx is
  port (
    -- Clock and reset
    i_Clk    : in  std_logic;
    i_Rst    : in  std_logic;  -- sync, active-high
    i_Enable : in  std_logic;
    i_Div    : in  unsigned(15 downto 0);
    i_TX_Byte : in  std_logic_vector(7 downto 0);
    i_TX_DV   : in  std_logic;
    o_Busy    : out std_logic;
    o_TX_Done : out std_logic;
    o_TX_Serial : out std_logic
  );
end entity uart_tx;

architecture RTL of uart_tx is
  type t_SM_Main is (s_Idle, s_TX_Bit);
  signal r_SM_Main  : t_SM_Main := s_Idle;
  signal r_Shift    : std_logic_vector(9 downto 0) := (others => '1');
  signal r_Bit_Idx  : integer range 0 to 15 := 0;
  signal r_Clk_Count : unsigned(15 downto 0) := (others => '0');
  signal r_Busy     : std_logic := '0';
  signal r_TX_Done  : std_logic := '0';
  -- exemplar translate_off
  -- One-cycle delay of the architectural state. The assertions below use it
  -- as the induction hypothesis that ties r_SM_Main to r_Clk_Count: a bit
  -- either steps the counter or reloads it to the clamped divisor minus one.
  -- Quartus honors this translate_off (exemplar is a documented prefix, same
  -- directive as the pragma-prefixed form) and drops the block. ghdl --synth
  -- does not, so the helper asserts stay in the formal netlist.
  signal d_valid : std_logic := '0';
  signal d_rst   : std_logic := '1';
  signal d_sm    : t_SM_Main := s_Idle;
  signal d_cnt   : unsigned(15 downto 0) := (others => '0');
  signal d_idx   : integer range 0 to 15 := 0;
  signal d_div   : unsigned(15 downto 0) := (others => '0');
  -- exemplar translate_on
begin
  o_Busy      <= r_Busy;
  o_TX_Done   <= r_TX_Done;
  o_TX_Serial <= r_Shift(0);

  -- Purpose: Shift start+data+stop, one bit every i_Div clocks.
  p_UART_TX : process (i_Clk)
    variable v_Div : unsigned(15 downto 0);
    -- exemplar translate_off
    variable v_Prev_Div : unsigned(15 downto 0);
    variable v_Mask : std_logic_vector(9 downto 0);
    -- exemplar translate_on
  begin
    if rising_edge(i_Clk) then
      -- exemplar translate_off
      -- Helper invariants for k-induction. NVC coverage skips this block;
      -- ghdl --synth keeps the assertions in the formal netlist.
      -- coverage off
      if i_Rst = '0' and r_SM_Main = s_Idle then
        assert r_Busy = '0' and r_Shift(0) = '1';
      end if;
      if i_Rst = '0' and r_SM_Main = s_TX_Bit then
        v_Mask := std_logic_vector(shift_left(to_unsigned(16#3FF#, 10), r_Bit_Idx));
        assert r_Busy = '1';
        assert r_Bit_Idx <= 9;
        assert (r_Shift and v_Mask) = v_Mask;
      end if;
      if r_TX_Done = '1' then
        assert r_Busy = '0' and r_Shift(0) = '1';
      end if;
      if d_valid = '1' and d_rst = '0' and d_sm = s_TX_Bit then
        if d_div < 4 then
          v_Prev_Div := to_unsigned(4, 16);
        else
          v_Prev_Div := d_div;
        end if;
        if d_cnt = 0 then
          assert r_Clk_Count = v_Prev_Div - 1;
          if d_idx = 0 then
            assert r_SM_Main = s_Idle;
            assert r_Busy = '0';
            assert r_TX_Done = '1';
          else
            assert r_SM_Main = s_TX_Bit;
            assert r_Bit_Idx = d_idx - 1;
            assert r_Busy = '1';
          end if;
        else
          assert r_Clk_Count = d_cnt - 1;
          assert r_SM_Main = s_TX_Bit;
          assert r_Bit_Idx = d_idx;
          assert r_Busy = '1';
          assert r_TX_Done = '0';
        end if;
      end if;
      -- coverage on
      -- exemplar translate_on

      -- Default: done is a pulse
      r_TX_Done <= '0';

      if i_Rst = '1' then
        r_SM_Main   <= s_Idle;
        r_Shift     <= (others => '1');
        r_Bit_Idx   <= 0;
        r_Clk_Count <= (others => '0');
        r_Busy      <= '0';
      else
        if i_Div < 4 then
          v_Div := to_unsigned(4, 16);
        else
          v_Div := i_Div;
        end if;

        case r_SM_Main is
          when s_Idle =>
            -- Line idle high. Load start, data, stop on DV.
            r_Busy     <= '0';
            r_Shift(0) <= '1';
            if i_Enable = '1' and i_TX_DV = '1' then
              r_Shift     <= '1' & i_TX_Byte & '0';
              r_Bit_Idx   <= 9;
              r_Clk_Count <= v_Div - 1;
              r_Busy      <= '1';
              r_SM_Main   <= s_TX_Bit;
            end if;

          when s_TX_Bit =>
            -- Hold current bit for one bit time, then shift.
            r_Busy <= '1';
            if r_Clk_Count = 0 then
              r_Shift     <= '1' & r_Shift(9 downto 1);
              r_Clk_Count <= v_Div - 1;
              if r_Bit_Idx = 0 then
                r_SM_Main <= s_Idle;
                r_Busy    <= '0';
                r_TX_Done <= '1';
              else
                r_Bit_Idx <= r_Bit_Idx - 1;
              end if;
            else
              r_Clk_Count <= r_Clk_Count - 1;
            end if;

          -- coverage off  (waiver: unreachable FSM recovery arm, all enum states decoded)
          when others =>
            r_SM_Main <= s_Idle;
          -- coverage on
        end case;
      end if;
      -- exemplar translate_off
      -- Sample the state this edge consumed, so the next edge can check the step.
      -- coverage off
      d_valid <= '1';
      d_rst   <= i_Rst;
      d_sm    <= r_SM_Main;
      d_cnt   <= r_Clk_Count;
      d_idx   <= r_Bit_Idx;
      if i_Div < 4 then
        d_div <= to_unsigned(4, 16);
      else
        d_div <= i_Div;
      end if;
      -- coverage on
      -- exemplar translate_on
    end if;
  end process p_UART_TX;
end architecture RTL;
