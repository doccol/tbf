--------------------------------------------------------------------------------
-- tb_tbf_i2c.vhd
-- House i2c_master over Wishbone, open-drain target from tbf_i2c_pkg.
-- g_FAIL = 0 passes: write 0x42, read 0x5A, absent-address NACK (RXACK = 1).
-- g_FAIL = 1 expects the wrong written byte.
-- g_FAIL = 2 addresses an absent target and expects ACK, so the NACK is a
-- TBF FAIL from check_eq.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_wb_pkg.all;
use tbf.tbf_i2c_pkg.all;

entity tb_tbf_i2c is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_i2c;

architecture RTL of tb_tbf_i2c is

  signal w_Clk   : std_logic := '0';
  signal w_Rst   : std_logic := '1';
  signal w_M2s   : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal w_S2m   : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;
  signal w_Irq   : std_logic;
  signal w_Scl_m : std_logic;
  signal w_Sda_m : std_logic;
  signal w_Scl   : std_logic;
  signal w_Sda   : std_logic;
  signal w_Done  : std_logic := '0';

  shared variable sv_Dev : t_tbf_i2c_dev;

  -- CTRL: [0] STA [1] STO [2] WR [3] RD [4] NACK
  constant c_STA_STO_WR      : natural := 7;
  constant c_STA_STO_RD_NACK : natural := 27;
  constant c_ADDR_WR         : natural := 16#A0#; -- 0x50 << 1
  constant c_ADDR_RD         : natural := 16#A1#;
  constant c_ADDR_ABSENT     : natural := 16#22#; -- 0x11 << 1

begin

  tbf_clk_gen(w_Clk, 10 ns);
  tbf_watchdog(5 ms);

  -- Pull-ups. Master drives '0' or releases ('Z'). The target drives '0' or 'H'.
  w_Scl <= 'H';
  w_Sda <= 'H';
  w_Scl <= '0' when w_Scl_m = '0' else 'Z';
  w_Sda <= '0' when w_Sda_m = '0' else 'Z';

  U : entity work.i2c_master
    port map (
      i_Clk   => w_Clk,
      i_Rst   => w_Rst,
      i_Cyc   => w_M2s.cyc,
      i_Stb   => w_M2s.stb,
      i_We    => w_M2s.we,
      i_Addr  => w_M2s.addr(7 downto 0),
      i_WData => w_M2s.wdata,
      o_RData => w_S2m.rdata,
      o_Ack   => w_S2m.ack,
      o_IRQ   => w_Irq,
      i_Scl   => w_Scl,
      o_Scl   => w_Scl_m,
      i_Sda   => w_Sda,
      o_Sda   => w_Sda_m
    );

  tbf_i2c_target(w_Scl, w_Sda, 16#50#, sv_Dev, w_Done);

  -- Purpose: Program the master and check write, read, and address NACK.
  p_Main : process
    variable v_d    : std_logic_vector(31 downto 0);
    variable v_exp  : std_logic_vector(7 downto 0);
    variable v_ack  : std_logic;
    variable v_n    : integer;

    procedure p_wait_idle is
    begin
      v_n := 0;
      loop
        tbf_wb_read(w_Clk, w_M2s, w_S2m, 16#04#, v_d, what => "stat");
        exit when v_d(0) = '1';
        v_n := v_n + 1;
        exit when v_n > 30;
      end loop;
      v_n := 0;
      loop
        tbf_wb_read(w_Clk, w_M2s, w_S2m, 16#04#, v_d, what => "stat");
        exit when v_d(0) = '0';
        v_n := v_n + 1;
        if v_n > 400 then
          tbf_fail("i2c busy");
          return;
        end if;
      end loop;
    end procedure p_wait_idle;
  begin
    tbf_init("tb_tbf_i2c");
    tbf_reset(w_Rst, w_Clk, 4, '1');
    tbf_test("setup");
    -- Four clocks per quarter-bit.
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#08#, 4, what => "div");

    tbf_test("write");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#0C#, c_ADDR_WR, what => "addr");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#10#, 16#42#, what => "tx");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#00#, c_STA_STO_WR, what => "ctrl");
    if g_FAIL = 1 then
      v_exp := x"00";
    else
      v_exp := x"42";
    end if;
    tbf_i2c_expect_write(w_Done, sv_Dev, 0, v_exp, what => "wr");
    p_wait_idle;
    tbf_wb_read(w_Clk, w_M2s, w_S2m, 16#04#, v_d, what => "stat");
    check_eq(v_d(1), '0', "rxack");

    tbf_test("read");
    sv_Dev.load(0, x"5A");
    sv_Dev.set_rptr(0);
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#0C#, c_ADDR_RD, what => "addr");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#00#, c_STA_STO_RD_NACK, what => "ctrl");
    tbf_i2c_expect_read(w_Done, sv_Dev, 0, x"5A", what => "rd");
    p_wait_idle;
    tbf_wb_read(w_Clk, w_M2s, w_S2m, 16#10#, v_d, what => "rx");
    check_eq(v_d(7 downto 0), x"5A", "rx byte");

    tbf_test("nack");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#0C#, c_ADDR_ABSENT, what => "addr");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#10#, 16#11#, what => "tx");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#00#, c_STA_STO_WR, what => "ctrl");
    p_wait_idle;
    tbf_wb_read(w_Clk, w_M2s, w_S2m, 16#04#, v_d, what => "stat");
    if g_FAIL = 2 then
      v_ack := '0';
    else
      v_ack := '1';
    end if;
    check_eq(v_d(1), v_ack, "rxack");

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
