--------------------------------------------------------------------------------
-- tb_tbf_ep_pin.vhd
-- pin_drv drives an 8-bit pin bus. A tiny DUT delays pins(0) by 3 clocks onto
-- pins_out(0) and counts rising pulses onto pins_out(3 downto 1).
-- pin_mon watches pins_out.
-- g_FAIL=1 expect times out, g_FAIL=2 expect_stable is violated,
-- g_FAIL=3 expect_edge never comes.
-- idle_pins starts at "10"; the driver must keep that level until a command.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_ep_pin_pkg.all;

entity tb_tbf_ep_pin is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_ep_pin;

architecture sim of tb_tbf_ep_pin is
  signal clk      : std_logic := '0';
  signal pins     : std_logic_vector(7 downto 0) := (others => '0');
  signal pins_out : std_logic_vector(7 downto 0) := (others => '0');
  signal idle_pins : std_logic_vector(1 downto 0) := "10";
begin

  tbf_clk_gen(clk, 10 ns);
  tbf_watchdog(5 ms);

  tbf_ep_pin_drv("pin_drv", clk, pins, tbf_ep_done_sig);
  tbf_ep_pin_mon("pin_mon", clk, pins_out, tbf_ep_done_sig);
  tbf_ep_pin_drv("pin_idle", clk, idle_pins, tbf_ep_done_sig);

  -- pins(0) delayed 3 clocks; rising edges counted on pins_out(3 downto 1).
  p_Dut : process (clk)
    variable cnt  : unsigned(2 downto 0) := (others => '0');
    variable prev : std_logic := '0';
    variable dly  : std_logic_vector(2 downto 0) := "000";
  begin
    if rising_edge(clk) then
      if prev = '0' and pins(0) = '1' then
        cnt := cnt + 1;
      end if;
      prev := pins(0);
      dly := dly(1 downto 0) & pins(0);
      pins_out <= (others => '0');
      pins_out(0) <= dly(2);
      pins_out(3 downto 1) <= std_logic_vector(cnt);
    end if;
  end process p_Dut;

  p_Main : process
  begin
    tbf_init("tb_tbf_ep_pin");
    tbf_test("pin");
    tbf_evt_clear;
    tbf_ep_clear_all;

    if g_FAIL = 1 then
      tbf_ep_cmd("pin_mon", "expect 255 255 200");
      tbf_ep_wait_idle("pin_mon", 5 us);
    elsif g_FAIL = 2 then
      tbf_ep_cmd("pin_drv", "set 1");
      tbf_ep_cmd("pin_mon", "expect_stable 1 800");
      tbf_ep_wait_idle("pin_drv", 2 us);
      tbf_ep_cmd("pin_drv", "set 0");
      tbf_ep_wait_idle("pin_mon", 5 us);
    elsif g_FAIL = 3 then
      tbf_ep_cmd("pin_mon", "expect_edge 0 rise 200");
      tbf_ep_wait_idle("pin_mon", 5 us);
    else
      -- the signal's initial level survives until the first command
      wait for 35 ns;
      check_eq(idle_pins, std_logic_vector'("10"), "init_level_kept");
      -- set, then the delayed mirror and the pulse counter settle
      tbf_ep_cmd("pin_drv", "set 0x01");
      tbf_ep_cmd("pin_mon", "expect 0x03 0x0F 2000");
      tbf_ep_wait_all_idle(5 us);
      check_eq(pins, std_logic_vector'(x"01"), "set_pins");

      -- masked set keeps bit 0, drives bit 2
      tbf_ep_cmd("pin_drv", "set 0b00000100 0b00000100");
      tbf_ep_wait_idle("pin_drv", 2 us);
      check_eq(pins, std_logic_vector'(x"05"), "masked_set");

      -- pulse bit 0 low, then restore. Fall then rise on pins_out(0).
      tbf_ep_cmd("pin_mon", "expect_edge 0 fall 5000");
      tbf_ep_cmd("pin_mon", "expect_edge 0 rise 5000");
      tbf_ep_cmd("pin_mon", "expect_stable 0x0F 200");
      tbf_ep_cmd("pin_drv", "pulse 0 400 1");
      tbf_ep_wait_all_idle(20 us);
      check_eq(pins, std_logic_vector'(x"05"), "pulse_restored");
      check_eq(pins_out(0), '1', "mirror_high");
      check_eq(pins_out(3 downto 1), std_logic_vector'("010"), "pulse_count");

      tbf_evt_cursor_reset;
      tbf_evt_expect_seq(
        "pin_drv.set, pin_mon.b1_rise, pin_mon.b0_rise, pin_drv.set, pin_mon.b0_fall, pin_mon.b0_rise",
        20 us);

      tbf_ep_cmd("pin_drv", "wait 50");
      tbf_ep_wait_idle("pin_drv", 2 us);
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
