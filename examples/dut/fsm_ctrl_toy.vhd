--------------------------------------------------------------------------------
-- fsm_ctrl_toy.vhd
-- Wishbone + GPIO FSM controller DUT with injectable timing & glitch modes:
--   g_BUG = 0 : clean FSM (ST_IDLE -> ST_ARMED -> ST_ACTIVE -> ST_COOLDOWN -> ST_IDLE)
--   g_BUG = 1 : 0-ns delta-cycle hazard glitch on out_high_o mid-ACTIVE
--   g_BUG = 2 : real 1-cycle (10 ns @ 100 MHz) drop on out_high_o mid-ACTIVE
--   g_BUG = 3 : early drop (ACTIVE ends after 2 cycles instead of hold_cycles)
--   g_BUG = 4 : late drop (ACTIVE stretches to 20 cycles before COOLDOWN)
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.fsm_ctrl_pkg.all;

entity fsm_ctrl_toy is
  generic (
    g_BUG          : natural := 0;
    g_HOLD_DEFAULT : natural := 5
  );
  port (
    clk          : in  std_logic;
    rst          : in  std_logic;
    trig_i       : in  std_logic;
    wb_cyc_i     : in  std_logic;
    wb_stb_i     : in  std_logic;
    wb_we_i      : in  std_logic;
    wb_adr_i     : in  std_logic_vector(31 downto 0);
    wb_dat_i     : in  std_logic_vector(31 downto 0);
    wb_sel_i     : in  std_logic_vector(3 downto 0);
    wb_ack_o     : out std_logic;
    wb_dat_o     : out std_logic_vector(31 downto 0);
    state_o      : out std_logic_vector(1 downto 0);
    out_high_o   : out std_logic;
    busy_o       : out std_logic;
    done_pulse_o : out std_logic
  );
end entity fsm_ctrl_toy;

architecture rtl of fsm_ctrl_toy is
  signal state_q     : t_fsm_state := ST_IDLE;
  signal ctrl_en_q   : std_logic := '0';
  signal ctrl_go_q   : std_logic := '0';
  signal ctrl_mode_q : std_logic_vector(1 downto 0) := "00";
  signal hold_cfg_q  : unsigned(15 downto 0) := to_unsigned(g_HOLD_DEFAULT, 16);
  signal timer_q     : unsigned(15 downto 0) := (others => '0');
  signal out_q       : std_logic := '0';
  signal done_q      : std_logic := '0';
  signal ack_q       : std_logic := '0';
  signal rdata_q     : std_logic_vector(31 downto 0) := (others => '0');

  -- Used by g_BUG=1 to synthesize a genuine 0-ns delta-cycle combinational hazard
  signal haz_a_q     : std_logic := '0';
  signal haz_b_c     : std_logic := '1';
  signal haz_dip_c   : std_logic := '1';

  function f_state_slv (s : t_fsm_state) return std_logic_vector is
  begin
    case s is
      when ST_IDLE     => return "00";
      when ST_ARMED    => return "01";
      when ST_ACTIVE   => return "10";
      when ST_COOLDOWN => return "11";
    end case;
  end function f_state_slv;
begin
  haz_b_c    <= not haz_a_q;
  haz_dip_c  <= haz_a_q xor haz_b_c;
  out_high_o <= (out_q and haz_dip_c) when g_BUG = 1 else out_q;
  state_o    <= f_state_slv(state_q);
  busy_o     <= '0' when state_q = ST_IDLE else '1';
  done_pulse_o <= done_q;
  wb_ack_o   <= ack_q;
  wb_dat_o   <= rdata_q;

  process (clk) is
    variable addr_i     : integer;
    variable target_cyc : natural;
    variable status_v   : std_logic_vector(31 downto 0);
  begin
    if rising_edge(clk) then
      if rst = '1' then
        state_q     <= ST_IDLE;
        ctrl_en_q   <= '0';
        ctrl_go_q   <= '0';
        ctrl_mode_q <= "00";
        hold_cfg_q  <= to_unsigned(g_HOLD_DEFAULT, 16);
        timer_q     <= (others => '0');
        out_q       <= '0';
        done_q      <= '0';
        ack_q       <= '0';
        rdata_q     <= (others => '0');
        haz_a_q     <= '0';
      else
        ctrl_go_q <= '0';
        done_q    <= '0';
        ack_q     <= '0';

        -- Wishbone classic slave (1-cycle ack)
        if wb_cyc_i = '1' and wb_stb_i = '1' and ack_q = '0' then
          ack_q  <= '1';
          addr_i := to_integer(unsigned(wb_adr_i(7 downto 0)));
          if wb_we_i = '1' then
            case addr_i is
              when C_CTRL =>
                if wb_sel_i(0) = '1' then
                  ctrl_en_q   <= wb_dat_i(C_CTRL_EN_BIT);
                  ctrl_go_q   <= wb_dat_i(C_CTRL_GO_BIT);
                  ctrl_mode_q <= wb_dat_i(C_CTRL_MODE_HI downto C_CTRL_MODE_LO);
                end if;
              when C_HOLD_CYCLES =>
                hold_cfg_q <= unsigned(wb_dat_i(15 downto 0));
              when others =>
                null;
            end case;
          else
            rdata_q <= (others => '0');
            case addr_i is
              when C_CTRL =>
                rdata_q(C_CTRL_EN_BIT) <= ctrl_en_q;
                rdata_q(C_CTRL_MODE_HI downto C_CTRL_MODE_LO) <= ctrl_mode_q;
              when C_STATUS =>
                status_v := (others => '0');
                status_v(C_STATUS_STATE_HI downto C_STATUS_STATE_LO) := f_state_slv(state_q);
                status_v(C_STATUS_OUT_BIT) := out_q;
                rdata_q <= status_v;
              when C_HOLD_CYCLES =>
                rdata_q(15 downto 0) <= std_logic_vector(hold_cfg_q);
              when others =>
                rdata_q <= x"DEADBEEF";
            end case;
          end if;
        end if;

        -- Controller FSM
        case state_q is
          when ST_IDLE =>
            out_q   <= '0';
            timer_q <= (others => '0');
            if ctrl_en_q = '1' and (trig_i = '1' or ctrl_go_q = '1') then
              state_q <= ST_ARMED;
              timer_q <= (others => '0');
            end if;

          when ST_ARMED =>
            out_q <= '0';
            if timer_q >= 1 then
              state_q <= ST_ACTIVE;
              timer_q <= (others => '0');
              out_q   <= '1';
            else
              timer_q <= timer_q + 1;
            end if;

          when ST_ACTIVE =>
            target_cyc := to_integer(hold_cfg_q);
            if g_BUG = 3 and target_cyc > 2 then
              target_cyc := 2;
            elsif g_BUG = 4 then
              target_cyc := 20;
            end if;

            if g_BUG = 1 and timer_q = 1 then
              haz_a_q <= not haz_a_q;
            end if;

            if g_BUG = 2 and timer_q = 1 then
              out_q <= '0';
            else
              out_q <= '1';
            end if;

            if to_integer(timer_q) + 1 >= target_cyc then
              state_q <= ST_COOLDOWN;
              timer_q <= (others => '0');
              out_q   <= '0';
            else
              timer_q <= timer_q + 1;
            end if;

          when ST_COOLDOWN =>
            out_q <= '0';
            if timer_q >= 1 then
              state_q <= ST_IDLE;
              done_q  <= '1';
              timer_q <= (others => '0');
            else
              timer_q <= timer_q + 1;
            end if;
        end case;
      end if;
    end if;
  end process;
end architecture rtl;
