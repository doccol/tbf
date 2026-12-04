--------------------------------------------------------------------------------
-- tb_tbf_spi.vhd
-- House spi_master over Wishbone, answered by tbf_spi_slave, modes 0-3.
-- House spi_slave (mode 0) driven by tbf_spi_master.
-- g_FAIL = 0 passes.
-- g_FAIL = 1 expects the wrong MOSI byte from the master.
-- g_FAIL = 2 expects the wrong MISO byte from the slave.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_wb_pkg.all;
use tbf.tbf_spi_pkg.all;

entity tb_tbf_spi is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_spi;

architecture RTL of tb_tbf_spi is

  signal w_Clk  : std_logic := '0';
  signal w_Rst  : std_logic := '1';
  signal w_M2s  : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal w_S2m  : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;

  signal w_M_Sclk : std_logic;
  signal w_M_Mosi : std_logic;
  signal w_M_Miso : std_logic := '0';
  signal w_M_Cs   : std_logic_vector(3 downto 0);

  signal w_S_Sclk : std_logic := '0';
  signal w_S_Mosi : std_logic := '0';
  signal w_S_Miso : std_logic;
  signal w_S_Cs   : std_logic := '1';
  signal w_Tx_V   : std_logic := '0';
  signal w_Tx_B   : std_logic_vector(7 downto 0) := (others => '0');
  signal w_Rx_V   : std_logic;
  signal w_Rx_B   : std_logic_vector(7 downto 0);
  signal r_Rx     : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Rx_V   : std_logic := '0';

  signal w_Arm  : std_logic := '0';
  signal w_Done : std_logic := '0';
  signal w_Cpol : std_logic := '0';
  signal w_Cpha : std_logic := '0';
  signal w_Bad  : std_logic := '0';

begin

  -- Purpose: Free-running 10 ns clock.
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  tbf_watchdog(2 ms);

  u_master : entity work.spi_master
    port map (
      i_Clk      => w_Clk,
      i_Rst      => w_Rst,
      i_Cyc      => w_M2s.cyc,
      i_Stb      => w_M2s.stb,
      i_We       => w_M2s.we,
      i_Addr     => w_M2s.addr(7 downto 0),
      i_WData    => w_M2s.wdata,
      o_RData    => w_S2m.rdata,
      o_Ack      => w_S2m.ack,
      o_IRQ      => open,
      o_SPI_Clk  => w_M_Sclk,
      o_SPI_MOSI => w_M_Mosi,
      i_SPI_MISO => w_M_Miso,
      o_SPI_CS_n => w_M_Cs
    );

  u_slave : entity work.spi_slave
    port map (
      i_Clk      => w_Clk,
      i_Rst      => w_Rst,
      i_SPI_Clk  => w_S_Sclk,
      i_SPI_MOSI => w_S_Mosi,
      o_SPI_MISO => w_S_Miso,
      i_SPI_CS_n => w_S_Cs,
      i_Tx_Valid => w_Tx_V,
      i_Tx_Byte  => w_Tx_B,
      o_Tx_Ready => open,
      o_Rx_Valid => w_Rx_V,
      o_Rx_Byte  => w_Rx_B
    );

  -- Purpose: Hold the slave RX byte. o_Rx_Valid is only one clock wide.
  p_Rx : process (w_Clk)
  begin
    if rising_edge(w_Clk) then
      if w_Rst = '1' then
        r_Rx   <= (others => '0');
        r_Rx_V <= '0';
      elsif w_Rx_V = '1' then
        r_Rx   <= w_Rx_B;
        r_Rx_V <= '1';
      end if;
    end if;
  end process p_Rx;

  -- Purpose: Answer the DUT master while the stimulus process posts DATA.
  p_Slave_Bfm : process
    variable v_exp : std_logic_vector(7 downto 0);
  begin
    w_M_Miso <= '0';
    loop
      wait until rising_edge(w_Clk) and w_Arm = '1';
      v_exp := x"A5";
      if w_Bad = '1' then
        v_exp := x"00";
      end if;
      tbf_spi_expect_mosi(
        w_Clk, w_M_Sclk, w_M_Cs(0), w_M_Mosi, w_M_Miso,
        w_Cpol, w_Cpha, x"5A", v_exp, "mosi");
      w_Done <= '1';
      wait until w_Arm = '0';
      w_Done <= '0';
    end loop;
  end process p_Slave_Bfm;

  -- Purpose: Program the master, check MOSI and the returned MISO byte,
  -- then clock one byte into the house slave.
  p_Main : process
    variable v_d     : std_logic_vector(31 downto 0);
    variable v_guard : natural;

    procedure p_wait_arm_done is
      variable id    : natural;
      variable saved : line;
    begin
      id := tbf_ctrl.cur_task_id;
      saved := new string'(tbf_ctrl.cur_task);
      wait until w_Done = '1';
      if saved = null then
        tbf_ctrl.set_task(id, "");
      else
        tbf_ctrl.set_task(id, saved.all);
        deallocate(saved);
      end if;
    end procedure p_wait_arm_done;

  begin
    tbf_init("tb_tbf_spi");
    w_Rst <= '1';
    await_cycles(w_Clk, 4);
    w_Rst <= '0';
    await_cycles(w_Clk, 2);

    if g_FAIL /= 2 then
      tbf_test("master_bytes");
      tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#08#, 2);
      for v_mode in 0 to 3 loop
        w_Cpol <= '1' when (v_mode mod 2) = 1 else '0';
        w_Cpha <= '1' when (v_mode / 2) = 1 else '0';
        w_Bad  <= '1' when g_FAIL = 1 and v_mode = 0 else '0';
        await_cycles(w_Clk, 1);
        tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#0C#, v_mode);
        w_Arm <= '1';
        tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#10#, 16#A5#);
        p_wait_arm_done;
        w_Arm <= '0';
        await_cycles(w_Clk, 1);
        v_guard := 0;
        loop
          tbf_wb_read(w_Clk, w_M2s, w_S2m, 16#04#, v_d);
          exit when v_d(0) = '0';
          v_guard := v_guard + 1;
          if v_guard > 80 then
            tbf_fail("spi master busy");
            exit;
          end if;
        end loop;
        tbf_wb_read(w_Clk, w_M2s, w_S2m, 16#10#, v_d);
        check_eq(v_d(7 downto 0), std_logic_vector'(x"5A"), "master_rx");
      end loop;
    end if;

    if g_FAIL /= 1 then
      tbf_test("slave_byte");
      w_Tx_B <= x"3C";
      w_Tx_V <= '1';
      await_cycles(w_Clk, 2);
      if g_FAIL = 2 then
        tbf_spi_expect_miso(
          w_Clk, w_S_Sclk, w_S_Mosi, w_S_Miso, w_S_Cs,
          '0', '0', x"96", x"00", "miso");
      else
        tbf_spi_expect_miso(
          w_Clk, w_S_Sclk, w_S_Mosi, w_S_Miso, w_S_Cs,
          '0', '0', x"96", x"3C", "miso");
        check_eq(r_Rx, std_logic_vector'(x"96"), "slave_rx");
        check_eq(r_Rx_V = '1', true, "slave_rx_valid");
      end if;
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
