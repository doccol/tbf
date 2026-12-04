--------------------------------------------------------------------------------
-- uart_ctrl.vhd
-- 8N1 UART with RX/TX FIFOs. Wishbone 1-wait (cyc/stb/we/ack).
-- g_FIFO = depth in bytes (example 16).
--
-- 0x00 CTRL  [0] TXEN [1] RXEN
-- 0x04 STAT  [0] RXNE [1] TXNF [2] FE [3] RXOV [4] TXBUSY
--             FE / RXOV are sticky; cleared by writing 1 to IR[2] / IR[3].
-- 0x08 DIV   clocks per bit
-- 0x0C TX    write byte
-- 0x10 RX    read byte
-- 0x14 IE
-- 0x18 IR    W1C  [0] RX [1] TX done [2] FE [3] OV (RX byte dropped, FIFO full)
--             An event in the same clock as a W1C write wins (stays set).
-- CTRL.TXEN gates the start of the next FIFO byte; a frame in progress
-- always completes.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity uart_ctrl is
  generic (
    g_FIFO : positive := 16
  );
  port (
    -- Clock and reset
    i_Clk     : in  std_logic;
    i_Rst     : in  std_logic;  -- sync, active-high
    -- Wishbone (cyc/stb/we/ack)
    i_Cyc     : in  std_logic;
    i_Stb     : in  std_logic;
    i_We      : in  std_logic;
    i_Addr    : in  std_logic_vector(7 downto 0);
    i_WData   : in  std_logic_vector(31 downto 0);
    o_RData   : out std_logic_vector(31 downto 0);
    o_Ack     : out std_logic;
    o_IRQ     : out std_logic;
    -- Serial
    o_UART_TX : out std_logic;
    i_UART_RX : in  std_logic
  );
end entity uart_ctrl;

architecture RTL of uart_ctrl is
  signal r_TXEN     : std_logic := '1';
  signal r_RXEN     : std_logic := '1';
  signal r_Div      : unsigned(15 downto 0) := to_unsigned(16, 16);
  signal r_IE       : std_logic_vector(3 downto 0) := (others => '0');
  signal r_IR       : std_logic_vector(3 downto 0) := (others => '0');
  signal r_FE_Lat   : std_logic := '0';
  signal r_OV_Lat   : std_logic := '0';
  signal r_Ack      : std_logic := '0';
  signal r_RData    : std_logic_vector(31 downto 0) := (others => '0');

  signal r_TX_FIFO_WE : std_logic := '0';
  signal r_TX_FIFO_RE : std_logic := '0';
  signal w_TX_FIFO_D  : std_logic_vector(7 downto 0);
  signal w_TX_Empty   : std_logic;
  signal w_TX_Full    : std_logic;
  signal r_TX_Start   : std_logic := '0';
  signal w_TX_Busy    : std_logic;
  signal w_TX_Done    : std_logic;
  signal r_TX_Hold    : std_logic := '0';

  signal r_RX_FIFO_WE : std_logic := '0';
  signal r_RX_FIFO_RE : std_logic := '0';
  signal w_RX_Byte    : std_logic_vector(7 downto 0);
  signal w_RX_Rd      : std_logic_vector(7 downto 0);
  signal w_RX_Empty   : std_logic;
  signal w_RX_Full    : std_logic;
  signal w_RX_DV      : std_logic;
  signal w_RX_FE      : std_logic;
begin
  o_Ack   <= r_Ack;
  o_RData <= r_RData;
  o_IRQ   <= '1' when (r_IR and r_IE) /= "0000" else '0';

  U_TXF : entity work.byte_fifo
    generic map (g_DEPTH => g_FIFO)
    port map (
      i_Clk      => i_Clk,
      i_Rst      => i_Rst,
      i_Wr_En    => r_TX_FIFO_WE,
      i_Wr_Data  => i_WData(7 downto 0),
      i_Rd_En    => r_TX_FIFO_RE,
      o_Rd_Data  => w_TX_FIFO_D,
      o_Empty    => w_TX_Empty,
      o_Full     => w_TX_Full,
      o_Overflow => open,
      o_Level    => open
    );

  U_RXF : entity work.byte_fifo
    generic map (g_DEPTH => g_FIFO)
    port map (
      i_Clk      => i_Clk,
      i_Rst      => i_Rst,
      i_Wr_En    => r_RX_FIFO_WE,
      i_Wr_Data  => w_RX_Byte,
      i_Rd_En    => r_RX_FIFO_RE,
      o_Rd_Data  => w_RX_Rd,
      o_Empty    => w_RX_Empty,
      o_Full     => w_RX_Full,
      o_Overflow => open,  -- sticky; ctrl derives its own RX drop event
      o_Level    => open
    );

  U_TX : entity work.uart_tx
    port map (
      i_Clk       => i_Clk,
      i_Rst       => i_Rst,
      i_Enable    => '1',  -- gated by p_Host (r_TXEN) so a started byte is never lost
      i_Div       => r_Div,
      i_TX_Byte   => w_TX_FIFO_D,
      i_TX_DV     => r_TX_Start,
      o_Busy      => w_TX_Busy,
      o_TX_Done   => w_TX_Done,
      o_TX_Serial => o_UART_TX
    );

  U_RX : entity work.uart_rx
    port map (
      i_Clk       => i_Clk,
      i_Rst       => i_Rst,
      i_Enable    => r_RXEN,
      i_Div       => r_Div,
      i_RX_Serial => i_UART_RX,
      o_RX_DV     => w_RX_DV,
      o_RX_Byte   => w_RX_Byte,
      o_Frame_Err => w_RX_FE
    );

  -- Purpose: Wishbone register file, FIFO kicks, IRQ bits.
  p_Host : process (i_Clk)
    variable v_Addr : std_logic_vector(7 downto 0);
    variable v_Rd   : std_logic_vector(31 downto 0);
    variable v_Ev   : std_logic_vector(3 downto 0);
    variable v_Clr  : std_logic_vector(3 downto 0);
  begin
    if rising_edge(i_Clk) then
      r_TX_FIFO_WE <= '0';
      r_TX_FIFO_RE <= '0';
      r_RX_FIFO_RE <= '0';
      r_TX_Start   <= '0';
      r_RX_FIFO_WE <= '0';
      r_Ack        <= '0';

      if i_Rst = '1' then
        r_TXEN    <= '1';
        r_RXEN    <= '1';
        r_Div     <= to_unsigned(16, 16);
        r_IE      <= (others => '0');
        r_IR      <= (others => '0');
        r_FE_Lat  <= '0';
        r_OV_Lat  <= '0';
        r_TX_Hold <= '0';
        r_RData   <= (others => '0');
      else
        -- Events this clock (they win over a W1C clear in the same clock)
        v_Ev  := (others => '0');
        v_Clr := (others => '0');
        if w_RX_DV = '1' then
          r_RX_FIFO_WE <= '1';
          v_Ev(0)      := '1';
          if w_RX_FE = '1' then
            v_Ev(2) := '1';
          end if;
        end if;
        -- Overflow event: a write attempt while full is dropped by the FIFO
        -- (byte_fifo's own o_Overflow is sticky until reset, so not used)
        if r_RX_FIFO_WE = '1' and w_RX_Full = '1' then
          v_Ev(3) := '1';
        end if;
        if w_TX_Done = '1' then
          v_Ev(1)   := '1';
          r_TX_Hold <= '0';
        end if;

        if r_TX_Hold = '0' and w_TX_Empty = '0' and w_TX_Busy = '0' and r_TXEN = '1' then
          r_TX_FIFO_RE <= '1';
          r_TX_Start   <= '1';
          r_TX_Hold    <= '1';
        end if;

        if i_Cyc = '1' and i_Stb = '1' and r_Ack = '0' then
          r_Ack  <= '1';
          v_Addr := i_Addr and x"FC";
          v_Rd   := (others => '0');
          if i_We = '1' then
            case v_Addr is
              when x"00" =>
                r_TXEN <= i_WData(0);
                r_RXEN <= i_WData(1);
              when x"08" =>
                r_Div <= unsigned(i_WData(15 downto 0));
              when x"0C" =>
                if w_TX_Full = '0' then
                  r_TX_FIFO_WE <= '1';
                end if;
              when x"14" =>
                r_IE <= i_WData(3 downto 0);
              when x"18" =>
                v_Clr := i_WData(3 downto 0);
              when others =>
                null;
            end case;
          else
            case v_Addr is
              when x"00" =>
                v_Rd(0) := r_TXEN;
                v_Rd(1) := r_RXEN;
              when x"04" =>
                v_Rd(0) := not w_RX_Empty;
                v_Rd(1) := not w_TX_Full;
                v_Rd(2) := r_FE_Lat;
                v_Rd(3) := r_OV_Lat;
                v_Rd(4) := w_TX_Busy or r_TX_Hold;
              when x"08" =>
                v_Rd(15 downto 0) := std_logic_vector(r_Div);
              when x"10" =>
                v_Rd(7 downto 0) := w_RX_Rd;
                if w_RX_Empty = '0' then
                  r_RX_FIFO_RE <= '1';
                end if;
              when x"14" =>
                v_Rd(3 downto 0) := r_IE;
              when x"18" =>
                v_Rd(3 downto 0) := r_IR;
              when others =>
                null;
            end case;
            r_RData <= v_Rd;
          end if;
        end if;

        r_IR <= (r_IR and not v_Clr) or v_Ev;
        r_FE_Lat <= (r_FE_Lat and not v_Clr(2)) or v_Ev(2);
        r_OV_Lat <= (r_OV_Lat and not v_Clr(3)) or v_Ev(3);
      end if;
    end if;
  end process p_Host;
end architecture RTL;
