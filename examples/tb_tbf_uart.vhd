--------------------------------------------------------------------------------
-- tb_tbf_uart.vhd
-- House uart_ctrl (Wishbone + FIFOs + uart_tx/uart_rx). g_FAIL 0 passes.
-- g_FAIL 1 expects the wrong byte on the TX line. g_FAIL 2 drives a stop bit
-- of 0 into RX, checks STAT.FE, then the BFM reports that stop bit.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_wb_pkg.all;
use tbf.tbf_uart_pkg.all;

entity tb_tbf_uart is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_uart;

architecture RTL of tb_tbf_uart is

  constant c_Clk   : time := 10 ns;
  constant c_Div   : natural := 16;
  constant c_Bit   : time := c_Clk * c_Div;
  constant c_Frame : time := c_Bit * 24;

  signal w_Clk  : std_logic := '0';
  signal w_Rst  : std_logic := '1';
  signal w_M2s  : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal w_S2m  : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;
  signal w_Tx     : std_logic;
  signal w_Rx     : std_logic;
  signal w_RxMain : std_logic := '1';
  signal w_RxBad  : std_logic := '1';
  signal w_BadGo : std_logic := '0';
  signal w_Bad2  : std_logic := '0';

begin

  tbf_clk_gen(w_Clk, c_Clk);
  tbf_watchdog(2 ms);

  -- i_WData is the BFM's wdata as-is, mapped straight from the record so it
  -- arrives in the same delta as stb (a concurrent copy would lag one delta).
  -- uart_ctrl's TX FIFO samples i_WData on the clock after it accepts the
  -- write (registered write enable). That is still inside the classic cycle
  -- because tbf_wb_write holds stb and wdata until it sees the ack.
  w_Rx    <= w_RxBad when g_FAIL = 2 else w_RxMain;

  U_UART : entity work.uart_ctrl
    generic map (
      g_FIFO => 16
    )
    port map (
      i_Clk     => w_Clk,
      i_Rst     => w_Rst,
      i_Cyc     => w_M2s.cyc,
      i_Stb     => w_M2s.stb,
      i_We      => w_M2s.we,
      i_Addr    => w_M2s.addr(7 downto 0),
      i_WData   => w_M2s.wdata,
      o_RData   => w_S2m.rdata,
      o_Ack     => w_S2m.ack,
      o_IRQ     => open,
      o_UART_TX => w_Tx,
      i_UART_RX => w_Rx
    );

  -- Purpose: Two frames with stop held at 0, gated so main can read FE
  -- between them. The second frame is what tbf_uart_expect reports.
  p_Bad : process
  begin
    wait until w_BadGo = '1';
    tbf_uart_send(w_RxBad, x"5A", c_Bit, UART_PARITY_NONE, 1, '0');
    wait until w_Bad2 = '1';
    tbf_uart_send(w_RxBad, x"5A", c_Bit, UART_PARITY_NONE, 1, '0');
    wait;
  end process p_Bad;

  p_Main : process
    constant c_tx : integer_vector := (16#55#, 16#A5#);
    constant c_rx : integer_vector := (16#12#, 16#34#);
    variable v_stat : std_logic_vector(31 downto 0);
    variable v_exp  : std_logic_vector(7 downto 0);
    variable v_seen : boolean;

  begin
    tbf_init("tb_tbf_uart");
    tbf_reset(w_Rst, w_Clk, 4, '1');
    tbf_test("uart");

    if g_FAIL = 2 then
      w_BadGo <= '1';
      v_seen := false;
      for i in 1 to 80 loop
        tbf_wb_read(w_Clk, w_M2s, w_S2m, 16#04#, v_stat, what => "stat");
        if v_stat(2) = '1' then
          v_seen := true;
          exit;
        end if;
        await_cycles(w_Clk, c_Div);
      end loop;
      check_eq(v_seen, true, "fe");
      tbf_wb_expect(w_Clk, w_M2s, w_S2m, 16#10#, 16#5A#, x"000000FF", "rx_fe_byte");
      w_Bad2 <= '1';
      tbf_uart_expect(w_Rx, x"5A", c_Bit, c_Frame, what => "framing");
    else
      tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#08#, c_Div, what => "div");
      tbf_wb_expect(w_Clk, w_M2s, w_S2m, 16#08#, c_Div, x"0000FFFF", "div_rb");
      tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#00#, 3, what => "ctrl");
      tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#0C#, c_tx(0), what => "tx0");

      v_exp := std_logic_vector(to_unsigned(c_tx(0), 8));
      if g_FAIL = 1 then
        v_exp := x"00";
      end if;
      tbf_uart_expect(w_Tx, v_exp, c_Bit, c_Frame, what => "tx_byte");

      if g_FAIL = 0 then
        tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#0C#, c_tx(1), what => "tx1");
        tbf_uart_expect(
          w_Tx, std_logic_vector(to_unsigned(c_tx(1), 8)),
          c_Bit, c_Frame, what => "tx_byte1"
        );
        tbf_uart_send(w_RxMain, c_rx, c_Bit);
        for n in c_rx'range loop
          v_seen := false;
          for i in 1 to 80 loop
            tbf_wb_read(w_Clk, w_M2s, w_S2m, 16#04#, v_stat, what => "stat");
            if v_stat(0) = '1' then
              v_seen := true;
              exit;
            end if;
            await_cycles(w_Clk, c_Div);
          end loop;
          check_eq(v_seen, true, "rxne");
          check_eq(v_stat(2), '0', "fe");
          tbf_wb_expect(
            w_Clk, w_M2s, w_S2m, 16#10#, c_rx(n), x"000000FF", "rx_byte"
          );
        end loop;
      end if;
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
