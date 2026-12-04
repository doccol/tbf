--------------------------------------------------------------------------------
-- spi_slave.vhd
-- 8-bit SPI slave, Motorola mode 0 (CPOL=0, CPHA=0), MSB first.
-- SCK/CS/MOSI are 2FF-synced into i_Clk. Edges are taken from the 2FF output
-- in this process (no extra registered pulse hop) so MISO updates 2-3 sysclk
-- after the pin (3 when SCK is synchronous to i_Clk). SCK <= clk/8 gives a
-- full clock of setup; at clk/6 (50% duty) the margin is under one clock.
-- Example: 24 MHz sysclk, CH347 SCK = 3.75 MHz (clock index 4) → ~468 kB/s.
--
-- TX: i_Tx_Valid / i_Tx_Byte / o_Tx_Ready (Ready is a 1-clock pulse when a
-- byte is accepted). No data → shift 0x00 (host ignores). A FIFO byte loaded
-- into the shifter but not yet clocked is kept across CS high so a CS gap
-- does not drop a prefetched byte. Mid-byte CS abort discards the partial.
-- MISO idles 0 while CS is high (no 'Z').
--
-- RX bytes are presented on o_Rx_Valid / o_Rx_Byte (optional; MOSI unused
-- by the change-stream packer).
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use work.wb_pkg.all;

entity spi_slave is
  port (
    -- Clock and reset
    i_Clk : in  std_logic;
    i_Rst : in  std_logic;  -- sync, active-high
    -- SPI pins (SCK from the host master)
    i_SPI_Clk  : in  std_logic;
    i_SPI_MOSI : in  std_logic;
    o_SPI_MISO : out std_logic;
    i_SPI_CS_n : in  std_logic;  -- active low
    -- TX byte (from FIFO)
    i_Tx_Valid : in  std_logic;
    i_Tx_Byte  : in  std_logic_vector(7 downto 0);
    o_Tx_Ready : out std_logic;  -- pulse: shifter took i_Tx_Byte
    -- RX byte (optional)
    o_Rx_Valid : out std_logic;
    o_Rx_Byte  : out std_logic_vector(7 downto 0)
  );
end entity spi_slave;

architecture RTL of spi_slave is
  signal r_SCK0 : std_logic := '0';
  signal r_SCK1 : std_logic := '0';
  signal r_SCK  : std_logic := '0';  -- previous 2FF (edge vs r_SCK1)
  signal r_CS0  : std_logic := '1';
  signal r_CS1  : std_logic := '1';
  signal r_CS   : std_logic := '1';
  signal r_MO0  : std_logic := '0';
  signal r_MO1  : std_logic := '0';

  signal r_Active    : std_logic := '0';
  signal r_Shift     : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Held      : std_logic := '0';  -- r_Shift is an unsent FIFO byte
  signal r_RX        : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Bit       : integer range 0 to 7 := 0;
  signal r_Seen_Lead : std_logic := '0';  -- a leading SCK has been seen this byte
  signal r_Byte_Done : std_logic := '0';
  signal r_Tx_Ready  : std_logic := '0';
  signal r_Rx_Valid  : std_logic := '0';
  signal r_Rx_Byte   : std_logic_vector(7 downto 0) := (others => '0');
begin
  o_SPI_MISO <= r_Shift(7) when r_Active = '1' else '0';
  o_Tx_Ready <= r_Tx_Ready;
  o_Rx_Valid <= r_Rx_Valid;
  o_Rx_Byte  <= r_Rx_Byte;

  -- Purpose: 2FF pins and mode-0 byte engine in one process so MISO moves
  -- on the same clock the 2FF output changes (not one hop later).
  p_SPI : process (i_Clk)
    variable v_SCK_Rise : std_logic;
    variable v_SCK_Fall : std_logic;
    variable v_CS_Fall  : std_logic;
    variable v_CS       : std_logic;

    procedure load_tx is
    begin
      if i_Tx_Valid = '1' then
        r_Shift    <= i_Tx_Byte;
        r_Held     <= '1';
        r_Tx_Ready <= '1';
      else
        r_Shift <= (others => '0');
        r_Held  <= '0';
      end if;
    end procedure;
  begin
    if rising_edge(i_Clk) then
      r_Tx_Ready <= '0';
      r_Rx_Valid <= '0';

      v_SCK_Rise := '0';
      v_SCK_Fall := '0';
      v_CS_Fall  := '0';
      if r_SCK1 = '1' and r_SCK = '0' then
        v_SCK_Rise := '1';
      end if;
      if r_SCK1 = '0' and r_SCK = '1' then
        v_SCK_Fall := '1';
      end if;
      if r_CS1 = '0' and r_CS = '1' then
        v_CS_Fall := '1';
      end if;
      v_CS := r_CS1;

      r_SCK0 <= to_01_bit(i_SPI_Clk);
      r_SCK1 <= r_SCK0;
      r_SCK  <= r_SCK1;
      r_CS0  <= to_01_bit(i_SPI_CS_n);
      r_CS1  <= r_CS0;
      r_CS   <= r_CS1;
      r_MO0  <= to_01_bit(i_SPI_MOSI);
      r_MO1  <= r_MO0;

      if i_Rst = '1' then
        r_SCK0      <= '0';
        r_SCK1      <= '0';
        r_SCK       <= '0';
        r_CS0       <= '1';
        r_CS1       <= '1';
        r_CS        <= '1';
        r_MO0       <= '0';
        r_MO1       <= '0';
        r_Active    <= '0';
        r_Shift     <= (others => '0');
        r_Held      <= '0';
        r_RX        <= (others => '0');
        r_Bit       <= 0;
        r_Seen_Lead <= '0';
        r_Byte_Done <= '0';
        r_Rx_Byte   <= (others => '0');
      elsif v_CS = '1' then
        -- CS high: abort the bit counter. Keep an unsent prefetched byte
        -- (no leading edge yet). After any leading SCK, the byte is in
        -- flight and must not be replayed.
        r_Active    <= '0';
        r_Byte_Done <= '0';
        if r_Seen_Lead = '1' then
          r_Shift <= (others => '0');
          r_Held  <= '0';
        end if;
        r_Bit       <= 0;
        r_Seen_Lead <= '0';
      elsif v_CS_Fall = '1' then
        -- First MISO bit must be valid before the first leading SCK edge.
        r_Active    <= '1';
        r_Bit       <= 0;
        r_Seen_Lead <= '0';
        r_Byte_Done <= '0';
        r_RX        <= (others => '0');
        if r_Held = '0' then
          load_tx;
        end if;
      elsif r_Active = '1' then
        if v_SCK_Rise = '1' then
          -- Sample MOSI on rising SCK (CPHA=0).
          r_Seen_Lead     <= '1';
          r_RX(7 - r_Bit) <= r_MO1;
          if r_Bit = 7 then
            r_Rx_Byte   <= r_RX(7 downto 1) & r_MO1;
            r_Rx_Valid  <= '1';
            r_Byte_Done <= '1';
            r_Held      <= '0';  -- this byte has been fully clocked
          end if;
        elsif v_SCK_Fall = '1' then
          -- Change MISO on falling SCK. After bit 7, load the next byte.
          if r_Byte_Done = '1' then
            r_Byte_Done <= '0';
            r_Bit       <= 0;
            r_Seen_Lead <= '0';
            r_RX        <= (others => '0');
            load_tx;
          else
            r_Shift <= r_Shift(6 downto 0) & '0';
            r_Bit   <= r_Bit + 1;
          end if;
        end if;
      end if;
    end if;
  end process p_SPI;
end architecture RTL;
