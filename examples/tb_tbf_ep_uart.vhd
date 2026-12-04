--------------------------------------------------------------------------------
-- tb_tbf_ep_uart.vhd
-- Loopback of tbf_ep_uart_tx into tbf_ep_uart_rx (8N1, bit_time 100 ns).
-- g_FAIL = 1: expect a byte that was not sent.
-- g_FAIL = 2: expect times out because nothing is sent.
-- g_FAIL = 3: expect_none while a byte is on the wire.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_ep_uart_pkg.all;

entity tb_tbf_ep_uart is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_ep_uart;

architecture sim of tb_tbf_ep_uart is
  signal clk : std_logic := '0';
  signal ser : std_logic := '1';
begin

  p_Clk : tbf_clk_gen(clk, 10 ns);

  p_Tx : tbf_ep_uart_tx("uart0_tx", clk, ser, 100 ns, tbf_ep_done_sig);
  p_Rx : tbf_ep_uart_rx("uart0_rx", clk, ser, 100 ns, tbf_ep_done_sig);

  p_Main : process
    variable t : time;
    variable src, kind : string(1 to 24);
    variable value : integer;
  begin
    tbf_init("tb_tbf_ep_uart");
    tbf_test("uart");
    tbf_evt_clear;
    tbf_ep_clear_all;

    if g_FAIL = 1 then
      tbf_ep_cmd("uart0_tx", "tx 55");
      tbf_ep_cmd("uart0_rx", "expect 00 20000");
    elsif g_FAIL = 2 then
      tbf_ep_cmd("uart0_rx", "expect 55 1000");
    elsif g_FAIL = 3 then
      tbf_ep_cmd("uart0_tx", "tx 55");
      tbf_ep_cmd("uart0_rx", "expect_none 5000");
    else
      tbf_ep_cmd("uart0_tx", "tx 55aa");
      tbf_ep_cmd("uart0_tx", "gap 400");
      tbf_ep_cmd("uart0_tx", "tx_bad_stop ff");
      tbf_ep_cmd("uart0_tx", "gap 3000");
      tbf_ep_cmd("uart0_rx", "expect 55aaff 50000");
      tbf_ep_cmd("uart0_rx", "expect_none 1000");
      tbf_ep_cmd("uart0_rx", "flush");
    end if;

    tbf_ep_wait_all_idle(100 us);

    if g_FAIL = 0 then
      check_eq(tbf_evt_count, 7, "evt_count");
      tbf_evt_get(0, t, src, kind, value);
      check_eq(value, 16#55#, "evt0");
      tbf_evt_get(6, t, src, kind, value);
      check_eq(value, 0, "frame_err_val");
      tbf_evt_expect_seq(
        "uart0_tx.tx, uart0_rx.rx, uart0_tx.tx, uart0_rx.rx, uart0_tx.tx, uart0_rx.rx, uart0_rx.frame_err",
        100 us
      );
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
