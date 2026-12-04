--------------------------------------------------------------------------------
-- spi_master.vhd
-- 8-bit SPI master, CPOL/CPHA 0-3, 4 chip-selects.
-- Half-period of SCLK = DIV clocks (min 1). Mode bits in CFG.
--
-- 0x00 CTRL  write [0] GO
-- 0x04 STAT  [0] BUSY [1] DONE
-- 0x08 DIV
-- 0x0C CFG   [0] CPOL [1] CPHA [3:2] CS
-- 0x10 DATA  write TX (starts), read RX
-- 0x14 IE
-- 0x18 IR    W1C
-- DIV, CFG and DATA writes are ignored while BUSY (they would otherwise
-- change MOSI, SCLK or CS in the middle of a frame). A completion in the
-- same clock as an IR clear wins (IR stays set).
-- CS stays asserted for one half-period after the last SCLK edge (hold time
-- for CPHA=1 slaves that sample on that edge).
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.wb_pkg.all;

entity spi_master is
  port (
    -- Clock and reset
    i_Clk      : in  std_logic;
    i_Rst      : in  std_logic;  -- sync, active-high
    -- Wishbone (cyc/stb/we/ack)
    i_Cyc      : in  std_logic;
    i_Stb      : in  std_logic;
    i_We       : in  std_logic;
    i_Addr     : in  std_logic_vector(7 downto 0);
    i_WData    : in  std_logic_vector(31 downto 0);
    o_RData    : out std_logic_vector(31 downto 0);
    o_Ack      : out std_logic;
    o_IRQ      : out std_logic;
    -- SPI pins
    o_SPI_Clk  : out std_logic;
    o_SPI_MOSI : out std_logic;
    i_SPI_MISO : in  std_logic;
    o_SPI_CS_n : out std_logic_vector(3 downto 0)
  );
end entity spi_master;

architecture RTL of spi_master is
  type t_SM_Main is (s_Idle, s_Run);
  signal r_SM_Main   : t_SM_Main := s_Idle;
  signal r_CPOL      : std_logic := '0';
  signal r_CPHA      : std_logic := '0';
  signal r_CS        : unsigned(1 downto 0) := (others => '0');
  signal r_Div       : unsigned(15 downto 0) := to_unsigned(4, 16);
  signal r_TX        : std_logic_vector(7 downto 0) := (others => '0');
  signal r_RX        : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Acc       : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Edge      : integer range 0 to 16 := 0;  -- 16 = CS hold after last edge
  signal r_Clk_Count : unsigned(15 downto 0) := (others => '0');
  signal r_SPI_Clk   : std_logic := '0';
  signal r_SPI_MOSI  : std_logic := '0';
  signal r_Go        : std_logic := '0';
  signal r_IR_Clr    : std_logic := '0';
  signal r_Busy      : std_logic := '0';
  signal r_IE        : std_logic := '0';
  signal r_IR        : std_logic := '0';
  signal r_Ack       : std_logic := '0';
  signal r_RData     : std_logic_vector(31 downto 0) := (others => '0');
begin
  o_Ack      <= r_Ack;
  o_RData    <= r_RData;
  o_SPI_Clk  <= r_SPI_Clk;
  o_SPI_MOSI <= r_SPI_MOSI;
  o_IRQ      <= r_IR and r_IE;

  -- Purpose: Assert one CS while a byte is in flight.
  p_CS : process (r_CS, r_Busy)
    variable v_CS : std_logic_vector(3 downto 0);
  begin
    v_CS := (others => '1');
    if r_Busy = '1' then
      v_CS(to_integer(r_CS)) := '0';
    end if;
    o_SPI_CS_n <= v_CS;
  end process p_CS;

  -- Purpose: Wishbone register file. Pulse r_Go / r_IR_Clr into the engine.
  p_Host : process (i_Clk)
    variable v_Addr : std_logic_vector(7 downto 0);
    variable v_Rd   : std_logic_vector(31 downto 0);
  begin
    if rising_edge(i_Clk) then
      r_Go     <= '0';
      r_IR_Clr <= '0';
      r_Ack    <= '0';

      if i_Rst = '1' then
        r_CPOL  <= '0';
        r_CPHA  <= '0';
        r_CS    <= (others => '0');
        r_Div   <= to_unsigned(4, 16);
        r_TX    <= (others => '0');
        r_IE    <= '0';
        r_RData <= (others => '0');
      else
        if i_Cyc = '1' and i_Stb = '1' and r_Ack = '0' then
          r_Ack  <= '1';
          v_Addr := i_Addr and x"FC";
          v_Rd   := (others => '0');
          if i_We = '1' then
            case v_Addr is
              when x"00" =>
                if i_WData(0) = '1' and r_Busy = '0' then
                  r_Go <= '1';
                end if;
              when x"08" =>
                if r_Busy = '0' then
                  r_Div <= unsigned(i_WData(15 downto 0));
                end if;
              when x"0C" =>
                if r_Busy = '0' then
                  r_CPOL <= i_WData(0);
                  r_CPHA <= i_WData(1);
                  r_CS   <= unsigned(i_WData(3 downto 2));
                end if;
              when x"10" =>
                if r_Busy = '0' then
                  r_TX <= i_WData(7 downto 0);
                  r_Go <= '1';
                end if;
              when x"14" =>
                r_IE <= i_WData(0);
              when x"18" =>
                if i_WData(0) = '1' then
                  r_IR_Clr <= '1';
                end if;
              when others =>
                null;
            end case;
          else
            case v_Addr is
              when x"04" =>
                v_Rd(0) := r_Busy;
                v_Rd(1) := r_IR;
              when x"08" =>
                v_Rd(15 downto 0) := std_logic_vector(r_Div);
              when x"0C" =>
                v_Rd(0) := r_CPOL;
                v_Rd(1) := r_CPHA;
                v_Rd(3 downto 2) := std_logic_vector(r_CS);
              when x"10" =>
                v_Rd(7 downto 0) := r_RX;
              when x"14" =>
                v_Rd(0) := r_IE;
              when x"18" =>
                v_Rd(0) := r_IR;
              when others =>
                null;
            end case;
            r_RData <= v_Rd;
          end if;
        end if;
      end if;
    end if;
  end process p_Host;

  -- Purpose: 16 half-edges of SCLK; sample MOSI/MISO by CPHA.
  p_SPI : process (i_Clk)
    variable v_Half : unsigned(15 downto 0);
    variable v_Bit  : integer;
    variable v_MISO : std_logic;
    variable v_Acc  : std_logic_vector(7 downto 0);
  begin
    if rising_edge(i_Clk) then
      if i_Rst = '1' then
        r_SM_Main  <= s_Idle;
        r_Acc      <= (others => '0');
        r_RX       <= (others => '0');
        r_SPI_Clk  <= '0';
        r_SPI_MOSI <= '0';
        r_Busy     <= '0';
        r_IR       <= '0';
        r_Edge     <= 0;
      else
        if r_Div = 0 then
          v_Half := to_unsigned(1, 16);
        else
          v_Half := r_Div;
        end if;
        v_MISO := to_01_bit(i_SPI_MISO);
        -- IR clear first so a completion in the same clock wins
        if r_IR_Clr = '1' then
          r_IR <= '0';
        end if;

        case r_SM_Main is
          when s_Idle =>
            -- Idle clock = CPOL. Start on GO / DATA write.
            r_Busy    <= '0';
            r_SPI_Clk <= r_CPOL;
            if r_Go = '1' then
              r_Busy      <= '1';
              r_Acc       <= (others => '0');
              r_Edge      <= 0;
              r_Clk_Count <= v_Half - 1;
              r_SPI_Clk   <= r_CPOL;
              r_SPI_MOSI  <= r_TX(7);
              r_SM_Main   <= s_Run;
            end if;

          when s_Run =>
            -- 16 half-edges: leading samples CPHA=0, trailing CPHA=1.
            r_Busy <= '1';
            v_Bit  := r_Edge / 2;
            if v_Bit > 7 then
              v_Bit := 7;
            end if;
            r_SPI_MOSI <= r_TX(7 - v_Bit);
            if r_Clk_Count = 0 and r_Edge = 16 then
              -- CS hold half-period done: end of frame
              r_RX      <= r_Acc;
              r_Busy    <= '0';
              r_IR      <= '1';
              r_SM_Main <= s_Idle;
            elsif r_Clk_Count = 0 then
              v_Acc := r_Acc;
              if (r_Edge mod 2) = 0 then
                r_SPI_Clk <= not r_CPOL;
                if r_CPHA = '0' then
                  v_Acc(7 - v_Bit) := v_MISO;
                end if;
              else
                r_SPI_Clk <= r_CPOL;
                if r_CPHA = '1' then
                  v_Acc(7 - v_Bit) := v_MISO;
                end if;
              end if;
              r_Acc       <= v_Acc;
              r_Edge      <= r_Edge + 1;
              r_Clk_Count <= v_Half - 1;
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
  end process p_SPI;
end architecture RTL;
