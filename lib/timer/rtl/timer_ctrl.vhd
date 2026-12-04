--------------------------------------------------------------------------------
-- timer_ctrl.vhd
-- Free-run counter, 2x PWM, input capture, quadrature decoder.
-- 0x00 CTRL   [0] EN [1] PWM0 [2] PWM1 [3] CAP [4] QDEC
-- 0x04 DIV    clocks per tick (min 1)
-- 0x08 PERIOD
-- 0x0C COUNT  read
-- 0x10 PWM0   duty (count < duty => 1)
-- 0x14 PWM1
-- 0x18 CAP    last capture
-- 0x1C QDEC   signed count
-- 0x20 IE     [0] overflow [1] capture
-- 0x24 IR     W1C
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.wb_pkg.all;

entity timer_ctrl is
  port (
    -- Clock and reset
    i_Clk    : in  std_logic;
    i_Rst    : in  std_logic;  -- sync, active-high
    -- Wishbone (cyc/stb/we/ack)
    i_Cyc    : in  std_logic;
    i_Stb    : in  std_logic;
    i_We     : in  std_logic;
    i_Addr   : in  std_logic_vector(7 downto 0);
    i_WData  : in  std_logic_vector(31 downto 0);
    o_RData  : out std_logic_vector(31 downto 0);
    o_Ack    : out std_logic;
    o_IRQ    : out std_logic;
    -- Pins
    o_PWM0   : out std_logic;
    o_PWM1   : out std_logic;
    i_Cap    : in  std_logic;
    i_QDEC_A : in  std_logic;
    i_QDEC_B : in  std_logic
  );
end entity timer_ctrl;

architecture RTL of timer_ctrl is
  signal r_En      : std_logic := '0';
  signal r_PWM0_En : std_logic := '0';
  signal r_PWM1_En : std_logic := '0';
  signal r_Cap_En  : std_logic := '0';
  signal r_QDEC_En : std_logic := '0';
  signal r_Div     : unsigned(15 downto 0) := to_unsigned(1, 16);
  signal r_Period  : unsigned(31 downto 0) := to_unsigned(100, 32);
  signal r_Count   : unsigned(31 downto 0) := (others => '0');
  signal r_Duty0   : unsigned(31 downto 0) := (others => '0');
  signal r_Duty1   : unsigned(31 downto 0) := (others => '0');
  signal r_Cap     : unsigned(31 downto 0) := (others => '0');
  signal r_QCnt    : signed(31 downto 0) := (others => '0');
  signal r_DivCnt  : unsigned(15 downto 0) := (others => '0');
  signal r_IE      : std_logic_vector(1 downto 0) := (others => '0');
  signal r_IR      : std_logic_vector(1 downto 0) := (others => '0');
  signal r_Ack     : std_logic := '0';
  signal r_RData   : std_logic_vector(31 downto 0) := (others => '0');

  signal r_Cap_S  : std_logic := '0';
  signal r_Cap_D  : std_logic := '0';
  signal r_QA     : std_logic := '0';
  signal r_QA_D   : std_logic := '0';
  signal r_QB     : std_logic := '0';
  signal r_QB_D   : std_logic := '0';
begin
  o_Ack   <= r_Ack;
  o_RData <= r_RData;
  o_IRQ   <= '1' when (r_IR and r_IE) /= "00" else '0';
  o_PWM0  <= '1' when (r_PWM0_En = '1' and r_Count < r_Duty0) else '0';
  o_PWM1  <= '1' when (r_PWM1_En = '1' and r_Count < r_Duty1) else '0';

  -- Purpose: Tick counter, PWM compare is concurrent; capture and qdec here.
  p_Timer : process (i_Clk)
    variable v_Addr : std_logic_vector(7 downto 0);
    variable v_Rd   : std_logic_vector(31 downto 0);
    variable v_Tick : boolean;
    variable v_Old  : std_logic_vector(1 downto 0);
    variable v_New  : std_logic_vector(1 downto 0);
  begin
    if rising_edge(i_Clk) then
      r_Ack <= '0';

      if i_Rst = '1' then
        r_En      <= '0';
        r_PWM0_En <= '0';
        r_PWM1_En <= '0';
        r_Cap_En  <= '0';
        r_QDEC_En <= '0';
        r_Div     <= to_unsigned(1, 16);
        r_Period  <= to_unsigned(100, 32);
        r_Count   <= (others => '0');
        r_Duty0   <= (others => '0');
        r_Duty1   <= (others => '0');
        r_Cap     <= (others => '0');
        r_QCnt    <= (others => '0');
        r_DivCnt  <= (others => '0');
        r_IE      <= (others => '0');
        r_IR      <= (others => '0');
        r_Cap_S   <= '0';
        r_Cap_D   <= '0';
        r_QA      <= '0';
        r_QA_D    <= '0';
        r_QB      <= '0';
        r_QB_D    <= '0';
      else
        r_Cap_S <= to_01_bit(i_Cap);
        r_Cap_D <= r_Cap_S;
        r_QA    <= to_01_bit(i_QDEC_A);
        r_QA_D  <= r_QA;
        r_QB    <= to_01_bit(i_QDEC_B);
        r_QB_D  <= r_QB;

        v_Tick := false;
        if r_En = '1' then
          if r_DivCnt + 1 >= r_Div then
            r_DivCnt <= (others => '0');
            v_Tick   := true;
          else
            r_DivCnt <= r_DivCnt + 1;
          end if;
        else
          r_DivCnt <= (others => '0');
        end if;

        if v_Tick then
          if r_Period = 0 or r_Count + 1 >= r_Period then
            r_Count <= (others => '0');
            r_IR(0) <= '1';
          else
            r_Count <= r_Count + 1;
          end if;
        end if;

        if r_Cap_En = '1' and r_Cap_D = '0' and r_Cap_S = '1' then
          r_Cap   <= r_Count;
          r_IR(1) <= '1';
        end if;

        if r_QDEC_En = '1' then
          v_Old := r_QA_D & r_QB_D;
          v_New := r_QA & r_QB;
          -- Gray: 00->01->11->10->00 = +1, reverse = -1
          if (v_Old = "00" and v_New = "01") or
             (v_Old = "01" and v_New = "11") or
             (v_Old = "11" and v_New = "10") or
             (v_Old = "10" and v_New = "00") then
            r_QCnt <= r_QCnt + 1;
          elsif (v_Old = "00" and v_New = "10") or
                (v_Old = "10" and v_New = "11") or
                (v_Old = "11" and v_New = "01") or
                (v_Old = "01" and v_New = "00") then
            r_QCnt <= r_QCnt - 1;
          end if;
        end if;

        if i_Cyc = '1' and i_Stb = '1' and r_Ack = '0' then
          r_Ack  <= '1';
          v_Addr := i_Addr and x"FC";
          v_Rd   := (others => '0');
          if i_We = '1' then
            case v_Addr is
              when x"00" =>
                r_En      <= i_WData(0);
                r_PWM0_En <= i_WData(1);
                r_PWM1_En <= i_WData(2);
                r_Cap_En  <= i_WData(3);
                r_QDEC_En <= i_WData(4);
              when x"04" =>
                r_Div <= unsigned(i_WData(15 downto 0));
              when x"08" =>
                r_Period <= unsigned(i_WData);
              when x"10" =>
                r_Duty0 <= unsigned(i_WData);
              when x"14" =>
                r_Duty1 <= unsigned(i_WData);
              when x"20" =>
                r_IE <= i_WData(1 downto 0);
              when x"24" =>
                r_IR <= r_IR and not i_WData(1 downto 0);
              when others =>
                null;
            end case;
          else
            case v_Addr is
              when x"00" =>
                v_Rd(0) := r_En;
                v_Rd(1) := r_PWM0_En;
                v_Rd(2) := r_PWM1_En;
                v_Rd(3) := r_Cap_En;
                v_Rd(4) := r_QDEC_En;
              when x"04" =>
                v_Rd(15 downto 0) := std_logic_vector(r_Div);
              when x"08" =>
                v_Rd := std_logic_vector(r_Period);
              when x"0C" =>
                v_Rd := std_logic_vector(r_Count);
              when x"10" =>
                v_Rd := std_logic_vector(r_Duty0);
              when x"14" =>
                v_Rd := std_logic_vector(r_Duty1);
              when x"18" =>
                v_Rd := std_logic_vector(r_Cap);
              when x"1C" =>
                v_Rd := std_logic_vector(r_QCnt);
              when x"20" =>
                v_Rd(1 downto 0) := r_IE;
              when x"24" =>
                v_Rd(1 downto 0) := r_IR;
              when others =>
                null;
            end case;
            r_RData <= v_Rd;
          end if;
        end if;
      end if;
    end if;
  end process p_Timer;
end architecture RTL;
