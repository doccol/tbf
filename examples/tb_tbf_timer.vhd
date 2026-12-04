--------------------------------------------------------------------------------
-- tb_tbf_timer.vhd
-- Wishbone BFM against timer_ctrl: reset defaults, register R/W, overflow IRQ
-- and W1C, a mid-run reset clearing IR/COUNT/o_IRQ, Ack only when both
-- CYC and STB are high, PWM0 high-time over one period, the divider
-- tick rate, and o_PWM1 staying low while PWM1 is disabled.
-- Clock period is 10 ns. g_FAULT = 0 passes.
-- g_FAULT = 1 expects 4 high clocks in pwm_duty (the DUT produces 3), so the
-- run stops on TBF FAIL tb_tbf_timer.pwm_duty.
-- Run: lib/tbf/run.sh ghdl tb_tbf_timer
--      lib/tbf/run.sh ghdl tb_tbf_timer g_FAULT=1
-- Watchdog bound is 200 us.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_wb_pkg.all;
use tbf.tbf_hal_pkg.all;

entity tb_tbf_timer is
  generic (
    g_FAULT : integer := 0
  );
end entity tb_tbf_timer;

architecture RTL of tb_tbf_timer is

  signal w_Clk  : std_logic := '0';
  signal w_Rst  : std_logic := '1';
  signal wb_m2s : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal wb_s2m : t_tbf_wb_s2m;
  signal w_IRQ  : std_logic;
  signal w_PWM0 : std_logic;
  signal w_PWM1 : std_logic;

begin

  tbf_clk_gen(w_Clk, 10 ns);

  tbf_watchdog(200 us);

  -- Purpose: timer_ctrl on the tbf Wishbone records. Address is the low byte.
  u_Timer : entity work.timer_ctrl
    port map (
      i_Clk    => w_Clk,
      i_Rst    => w_Rst,
      i_Cyc    => wb_m2s.cyc,
      i_Stb    => wb_m2s.stb,
      i_We     => wb_m2s.we,
      i_Addr   => wb_m2s.addr(7 downto 0),
      i_WData  => wb_m2s.wdata,
      o_RData  => wb_s2m.rdata,
      o_Ack    => wb_s2m.ack,
      o_IRQ    => w_IRQ,
      o_PWM0   => w_PWM0,
      o_PWM1   => w_PWM1,
      i_Cap    => '0',
      i_QDEC_A => '0',
      i_QDEC_B => '0'
    );

  -- Purpose: Register checks, overflow IRQ, PWM duty, and divider rate.
  p_Main : process
    -- Fault hook: no-op unless fork NVC has TBF_CAP_FAULT and TBF_FAULT_SPEC is set.
    variable v_FaultRc : integer;
    variable v_Data : std_logic_vector(31 downto 0);
    variable v_High : integer;
    variable v_Want : integer;
  begin
    tbf_init("tb_tbf_timer");
    v_FaultRc := tbf_fault_load("*");
    tbf_info("period_ns " & tbf_str(10 ns) & " div " & tbf_str(4) & " en " & tbf_str('1')
      & " vec " & tbf_str(x"0A") & " ok " & tbf_str(true) & " gain " & tbf_str(1.5));
    tbf_reset(w_Rst, w_Clk, 5);
    await_cycles(w_Clk, 1);

    tbf_test("reset_defaults");
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#00#, 0, what => "CTRL");
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#04#, 1, what => "DIV");
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#08#, 100, what => "PERIOD");
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#0C#, 0, what => "COUNT");
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#20#, 0, what => "IE");
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#24#, 0, what => "IR");

    tbf_test("register_rw");
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#08#, 16#0000_012C#);
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#08#, 16#0000_012C#, what => "PERIOD");
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, 16#0000_12AB#);
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#04#, 16#0000_12AB#, x"0000FFFF", "DIV");
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#10#, 16#0000_0007#);
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#10#, 16#0000_0007#, what => "PWM0");
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#14#, 16#0000_0009#);
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#14#, 16#0000_0009#, what => "PWM1");
    -- Found by verify fault --campaign (inv001, andor002): PWM1 is disabled
    -- here with COUNT 0 < duty 9, so o_PWM1 must stay low.
    check_eq(w_PWM1, '0', "o_PWM1 low while PWM1 disabled");
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#20#, 3);
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#20#, 3, x"00000003", "IE");

    tbf_test("overflow_irq");
    tbf_reset(w_Rst, w_Clk, 2);
    await_cycles(w_Clk, 1);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, 1);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#08#, 8);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#20#, 1);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#00#, 1);
    wait_until_eq(w_Clk, w_IRQ, '1', 2 us, "o_IRQ");
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#24#, 1, what => "IR");
    -- Stop the counter so the next period cannot set IR again before W1C is checked.
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#00#, 0);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#24#, 1);
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#24#, 0, what => "IR");
    await_cycles(w_Clk, 3);
    check_eq(w_IRQ, '0', "o_IRQ");

    tbf_test("reset_clears_irq");
    -- Found by verify fault --campaign (stuck008, stuck015): reset must
    -- clear COUNT and IR. After overflow, COUNT has started the next
    -- period and o_IRQ is still high; a reset then has to drop o_IRQ
    -- even once IE is written again, and COUNT must read as 0.
    tbf_reset(w_Rst, w_Clk, 2);
    await_cycles(w_Clk, 1);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, 1);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#08#, 16);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#20#, 1);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#00#, 1);
    wait_until_eq(w_Clk, w_IRQ, '1', 2 us, "o_IRQ");
    await_cycles(w_Clk, 5);
    check_eq(w_IRQ, '1', "o_IRQ still high before reset");
    tbf_reset(w_Rst, w_Clk, 2);
    await_cycles(w_Clk, 1);
    check_eq(w_IRQ, '0', "o_IRQ low after reset");
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#0C#, 0, what => "COUNT");
    tbf_wb_expect(w_Clk, wb_m2s, wb_s2m, 16#24#, 0, what => "IR");
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#20#, 1);
    check_eq(w_IRQ, '0', "o_IRQ still low after IE, IR was cleared");

    tbf_test("cyc_stb_both");
    -- Found by verify fault --campaign (andor020): the access qualifier
    -- is CYC and STB and not a lone or of them, so o_Ack stays low when
    -- only one of the two is high.
    wb_m2s <= (cyc => '1', stb => '0', we => '0', addr => (others => '0'),
               wdata => (others => '0'), sel => (others => '0'));
    await_cycles(w_Clk, 3);
    check_eq(wb_s2m.ack, '0', "o_Ack low with CYC and not STB");
    wb_m2s <= (cyc => '0', stb => '1', we => '0', addr => (others => '0'),
               wdata => (others => '0'), sel => (others => '0'));
    await_cycles(w_Clk, 3);
    check_eq(wb_s2m.ack, '0', "o_Ack low with STB and not CYC");
    wb_m2s <= c_tbf_wb_idle;
    await_cycles(w_Clk, 1);

    tbf_test("pwm_duty");
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#00#, 0);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, 1);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#08#, 10);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#10#, 3);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#00#, 3);
    wait until falling_edge(w_PWM0);
    wait until rising_edge(w_PWM0);
    v_High := 0;
    for i in 1 to 10 loop
      wait until rising_edge(w_Clk);
      wait for 1 ns;
      if w_PWM0 = '1' then
        v_High := v_High + 1;
      end if;
    end loop;
    if g_FAULT = 1 then
      v_Want := 4;
    else
      v_Want := 3;
    end if;
    check_eq(v_High, v_Want, "o_PWM0 high clocks per period");

    tbf_test("div_rate");
    tbf_reset(w_Rst, w_Clk, 2);
    await_cycles(w_Clk, 1);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, 4);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#08#, 1000);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#00#, 1);
    await_cycles(w_Clk, 40);
    tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#0C#, v_Data);
    check_in_range(to_integer(unsigned(v_Data)), 8, 11, "COUNT after 40 clk at DIV=4");

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
