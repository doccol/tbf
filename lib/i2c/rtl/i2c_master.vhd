--------------------------------------------------------------------------------
-- i2c_master.vhd
-- Open-drain I2C master. o_Scl/o_Sda: '0' drive low, '1' release.
-- i_Div = clocks per quarter-bit (min 2). Stretch waits while SCL held low.
--
-- 0x00 CTRL  write [0] STA [1] STO [2] WR [3] RD [4] NACK
-- 0x04 STAT  [0] BUSY [1] RXACK (1=NACK) [2] DONE
-- 0x08 DIV
-- 0x0C ADDR  [7:1] 7-bit address  [0] R/W
-- 0x10 DATA  write TX, read RX
-- 0x14 IE    [0] done
-- 0x18 IR    W1C
-- i_Scl/i_Sda are 2FF-synchronized (they come from pins). CTRL writes are
-- ignored while BUSY (they would change the command of the transfer in
-- flight). DONE set in the same clock as an IR clear wins.
-- Single-master only: no arbitration-lost detection.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.wb_pkg.all;

entity i2c_master is
  port (
    -- Clock and reset
    i_Clk   : in  std_logic;
    i_Rst   : in  std_logic;  -- sync, active-high
    -- Wishbone (cyc/stb/we/ack)
    i_Cyc   : in  std_logic;
    i_Stb   : in  std_logic;
    i_We    : in  std_logic;
    i_Addr  : in  std_logic_vector(7 downto 0);
    i_WData : in  std_logic_vector(31 downto 0);
    o_RData : out std_logic_vector(31 downto 0);
    o_Ack   : out std_logic;
    o_IRQ   : out std_logic;
    -- Open-drain I2C (drive 0, release 1)
    i_Scl   : in  std_logic;
    o_Scl   : out std_logic;
    i_Sda   : in  std_logic;
    o_Sda   : out std_logic
  );
end entity i2c_master;

architecture RTL of i2c_master is
  type t_SM_Main is (
    s_Idle, s_Start, s_Addr, s_Ack_A,
    s_WBit, s_Ack_W, s_RBit, s_Ack_R, s_Stop
  );
  signal r_SM_Main : t_SM_Main := s_Idle;
  signal r_Div     : unsigned(15 downto 0) := to_unsigned(8, 16);
  signal r_Slv     : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Data    : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Shift   : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Bit_Idx : integer range 0 to 7 := 0;
  signal r_Phase   : integer range 0 to 3 := 0;
  signal r_Cnt     : unsigned(15 downto 0) := (others => '0');
  signal r_Cmd_STA : std_logic := '0';
  signal r_Cmd_STO : std_logic := '0';
  signal r_Cmd_WR  : std_logic := '0';
  signal r_Cmd_RD  : std_logic := '0';
  signal r_Cmd_NACK : std_logic := '0';
  signal r_Kick    : std_logic := '0';
  signal r_IR_Clr  : std_logic := '0';
  signal r_Busy    : std_logic := '0';
  signal r_RXACK   : std_logic := '0';
  signal r_Scl     : std_logic := '1';
  signal r_Sda     : std_logic := '1';
  signal r_IE      : std_logic := '0';
  signal r_IR      : std_logic := '0';
  signal r_Ack     : std_logic := '0';
  signal r_RData   : std_logic_vector(31 downto 0) := (others => '0');
  signal r_RX_Load : std_logic := '0';
  signal r_RX_Byte : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Scl_M   : std_logic := '1';  -- 2FF sync of the SCL pin
  signal r_Scl_S   : std_logic := '1';
  signal r_Sda_M   : std_logic := '1';  -- 2FF sync of the SDA pin
  signal r_Sda_S   : std_logic := '1';
begin
  o_Ack   <= r_Ack;
  o_RData <= r_RData;
  o_Scl   <= r_Scl;
  o_Sda   <= r_Sda;
  o_IRQ   <= r_IR and r_IE;

  -- Purpose: Wishbone register file. Pulse r_Kick / r_IR_Clr into the engine.
  p_Host : process (i_Clk)
    variable v_Addr : std_logic_vector(7 downto 0);
    variable v_Rd   : std_logic_vector(31 downto 0);
  begin
    if rising_edge(i_Clk) then
      r_Kick   <= '0';
      r_IR_Clr <= '0';
      r_Ack    <= '0';

      if i_Rst = '1' then
        r_Div      <= to_unsigned(8, 16);
        r_Slv      <= (others => '0');
        r_Data     <= (others => '0');
        r_IE       <= '0';
        r_Cmd_STA  <= '0';
        r_Cmd_STO  <= '0';
        r_Cmd_WR   <= '0';
        r_Cmd_RD   <= '0';
        r_Cmd_NACK <= '0';
        r_RData    <= (others => '0');
      else
        if r_RX_Load = '1' then
          r_Data <= r_RX_Byte;
        end if;

        if i_Cyc = '1' and i_Stb = '1' and r_Ack = '0' then
          r_Ack  <= '1';
          v_Addr := i_Addr and x"FC";
          v_Rd   := (others => '0');
          if i_We = '1' then
            case v_Addr is
              when x"00" =>
                if r_Busy = '0' then
                  r_Cmd_STA  <= i_WData(0);
                  r_Cmd_STO  <= i_WData(1);
                  r_Cmd_WR   <= i_WData(2);
                  r_Cmd_RD   <= i_WData(3);
                  r_Cmd_NACK <= i_WData(4);
                  r_Kick     <= '1';
                end if;
              when x"08" =>
                r_Div <= unsigned(i_WData(15 downto 0));
              when x"0C" =>
                r_Slv <= i_WData(7 downto 0);
              when x"10" =>
                r_Data <= i_WData(7 downto 0);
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
                v_Rd(1) := r_RXACK;
                v_Rd(2) := r_IR;
              when x"08" =>
                v_Rd(15 downto 0) := std_logic_vector(r_Div);
              when x"0C" =>
                v_Rd(7 downto 0) := r_Slv;
              when x"10" =>
                v_Rd(7 downto 0) := r_Data;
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

  -- Purpose: Quarter-bit engine, stretch, START/STOP/ADDR/DATA/ACK.
  p_I2C : process (i_Clk)
    variable v_Tick : boolean;
    variable v_Q    : unsigned(15 downto 0);
    variable v_Scl  : std_logic;
    variable v_Sda  : std_logic;
  begin
    if rising_edge(i_Clk) then
      r_RX_Load <= '0';

      if i_Rst = '1' then
        r_SM_Main  <= s_Idle;
        r_Busy     <= '0';
        r_RXACK    <= '0';
        r_Scl      <= '1';
        r_Sda      <= '1';
        r_IR       <= '0';
        r_Phase    <= 0;
        r_Bit_Idx  <= 0;
        r_RX_Byte  <= (others => '0');
        r_Scl_M    <= '1';
        r_Scl_S    <= '1';
        r_Sda_M    <= '1';
        r_Sda_S    <= '1';
      else
        r_Scl_M <= to_01_bit(i_Scl);
        r_Scl_S <= r_Scl_M;
        r_Sda_M <= to_01_bit(i_Sda);
        r_Sda_S <= r_Sda_M;
        if r_Div < 2 then
          v_Q := to_unsigned(2, 16);
        else
          v_Q := r_Div;
        end if;
        v_Scl := r_Scl_S;
        v_Sda := r_Sda_S;
        -- IR clear first so a completion in the same clock wins
        if r_IR_Clr = '1' then
          r_IR <= '0';
        end if;

        v_Tick := false;
        if r_Busy = '1' then
          -- Stretch: hold while we have released SCL and the slave keeps it low.
          if r_Scl = '1' and v_Scl = '0' then
            null;
          elsif r_Cnt = 0 then
            r_Cnt  <= v_Q - 1;
            v_Tick := true;
          else
            r_Cnt <= r_Cnt - 1;
          end if;
        end if;

        if v_Tick then
          case r_SM_Main is
            when s_Start =>
              -- START: SDA falls while SCL is high, then SCL low.
              case r_Phase is
                when 0 => r_Scl <= '1'; r_Sda <= '1'; r_Phase <= 1;
                when 1 => r_Scl <= '1'; r_Sda <= '0'; r_Phase <= 2;
                when 2 => r_Scl <= '0'; r_Sda <= '0'; r_Phase <= 3;
                when 3 =>
                  r_Scl     <= '0';
                  r_Phase   <= 0;
                  r_Shift   <= r_Slv;
                  r_Bit_Idx <= 7;
                  r_SM_Main <= s_Addr;
              end case;

            when s_Addr | s_WBit =>
              -- Drive MSB first; stretch wait in phase 2.
              case r_Phase is
                when 0 =>
                  r_Scl   <= '0';
                  r_Sda   <= r_Shift(7);
                  r_Phase <= 1;
                when 1 =>
                  r_Scl   <= '0';
                  r_Phase <= 2;
                when 2 =>
                  r_Scl <= '1';
                  if v_Scl = '1' then
                    r_Phase <= 3;
                  end if;
                when 3 =>
                  r_Scl   <= '0';
                  r_Shift <= r_Shift(6 downto 0) & '0';
                  r_Phase <= 0;
                  if r_Bit_Idx = 0 then
                    if r_SM_Main = s_Addr then
                      r_SM_Main <= s_Ack_A;
                    else
                      r_SM_Main <= s_Ack_W;
                    end if;
                  else
                    r_Bit_Idx <= r_Bit_Idx - 1;
                  end if;
              end case;

            when s_Ack_A | s_Ack_W =>
              -- Release SDA, sample ACK (0) / NACK (1).
              case r_Phase is
                when 0 => r_Scl <= '0'; r_Sda <= '1'; r_Phase <= 1;
                when 1 => r_Scl <= '0'; r_Phase <= 2;
                when 2 =>
                  r_Scl <= '1';
                  if v_Scl = '1' then
                    r_RXACK <= v_Sda;
                    r_Phase <= 3;
                  end if;
                when 3 =>
                  r_Scl   <= '0';
                  r_Phase <= 0;
                  if r_RXACK = '1' then
                    if r_Cmd_STO = '1' then
                      r_SM_Main <= s_Stop;
                    else
                      r_SM_Main <= s_Idle;
                      r_Busy    <= '0';
                      r_IR      <= '1';
                    end if;
                  elsif r_SM_Main = s_Ack_A and r_Cmd_WR = '1' then
                    r_Shift   <= r_Data;
                    r_Bit_Idx <= 7;
                    r_SM_Main <= s_WBit;
                  elsif r_SM_Main = s_Ack_A and r_Cmd_RD = '1' then
                    r_Shift   <= (others => '0');
                    r_Bit_Idx <= 7;
                    r_SM_Main <= s_RBit;
                  elsif r_Cmd_STO = '1' then
                    r_SM_Main <= s_Stop;
                  else
                    r_SM_Main <= s_Idle;
                    r_Busy    <= '0';
                    r_IR      <= '1';
                  end if;
              end case;

            when s_RBit =>
              -- Master releases SDA; sample in phase 2.
              case r_Phase is
                when 0 => r_Scl <= '0'; r_Sda <= '1'; r_Phase <= 1;
                when 1 => r_Scl <= '0'; r_Phase <= 2;
                when 2 =>
                  r_Scl <= '1';
                  if v_Scl = '1' then
                    r_Shift <= r_Shift(6 downto 0) & v_Sda;
                    r_Phase <= 3;
                  end if;
                when 3 =>
                  r_Scl   <= '0';
                  r_Phase <= 0;
                  if r_Bit_Idx = 0 then
                    r_RX_Byte <= r_Shift;
                    r_RX_Load <= '1';
                    r_SM_Main <= s_Ack_R;
                  else
                    r_Bit_Idx <= r_Bit_Idx - 1;
                  end if;
              end case;

            when s_Ack_R =>
              -- ACK (drive 0) or NACK (release) after a read byte.
              case r_Phase is
                when 0 =>
                  r_Scl <= '0';
                  if r_Cmd_NACK = '1' then
                    r_Sda <= '1';
                  else
                    r_Sda <= '0';
                  end if;
                  r_Phase <= 1;
                when 1 => r_Scl <= '0'; r_Phase <= 2;
                when 2 =>
                  r_Scl <= '1';
                  if v_Scl = '1' then
                    r_Phase <= 3;
                  end if;
                when 3 =>
                  r_Scl   <= '0';
                  r_Sda   <= '1';
                  r_Phase <= 0;
                  if r_Cmd_STO = '1' then
                    r_SM_Main <= s_Stop;
                  else
                    r_SM_Main <= s_Idle;
                    r_Busy    <= '0';
                    r_IR      <= '1';
                  end if;
              end case;

            when s_Stop =>
              -- STOP: SDA rises while SCL is high.
              case r_Phase is
                when 0 => r_Scl <= '0'; r_Sda <= '0'; r_Phase <= 1;
                when 1 => r_Scl <= '1'; r_Sda <= '0'; r_Phase <= 2;
                when 2 => r_Scl <= '1'; r_Sda <= '1'; r_Phase <= 3;
                when 3 =>
                  r_Scl     <= '1';
                  r_Sda     <= '1';
                  r_SM_Main <= s_Idle;
                  r_Busy    <= '0';
                  r_IR      <= '1';
              end case;

            -- coverage off  (waiver: only s_Idle lands here, and s_Idle never ticks: BUSY=0)
            when others =>
              null;
            -- coverage on
          end case;
        end if;

        if r_Kick = '1' and r_Busy = '0' then
          r_Busy  <= '1';
          r_IR    <= '0';
          r_RXACK <= '0';
          r_Cnt   <= v_Q - 1;
          r_Phase <= 0;
          if r_Cmd_STA = '1' then
            r_SM_Main <= s_Start;
          elsif r_Cmd_WR = '1' then
            r_Shift   <= r_Data;
            r_Bit_Idx <= 7;
            r_SM_Main <= s_WBit;
          elsif r_Cmd_RD = '1' then
            r_Shift   <= (others => '0');
            r_Bit_Idx <= 7;
            r_SM_Main <= s_RBit;
          elsif r_Cmd_STO = '1' then
            r_SM_Main <= s_Stop;
          else
            r_Busy <= '0';
          end if;
        end if;
      end if;
    end if;
  end process p_I2C;
end architecture RTL;
