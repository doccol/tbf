--------------------------------------------------------------------------------
-- tbf_spi_pkg.vhd
-- SPI pin procedures for the house master (lib/spi/rtl/spi_master.vhd) and
-- slave (spi_slave.vhd). 8-bit MSB first, one CS per call or per byte.
-- tbf_spi_slave answers a DUT master: it waits for CS low, drives MISO from
-- tx and records MOSI. Edges are taken from sclk in the delta after the pin
-- changes, so a half-period of one sysclk (DIV >= 1) is enough.
-- tbf_spi_master drives SCLK, MOSI and CS into a DUT slave and records MISO.
-- half_clks is the number of clk rises between SCLK edges (use >= 8 for the
-- house slave, which 2FF-syncs the pins). CPOL/CPHA select the sample edge.
-- Waits save and restore the task name. Mismatches go through check_eq.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_pkg.all;

package tbf_spi_pkg is

  procedure tbf_spi_slave (
    signal clk  : in  std_logic;
    signal sclk : in  std_logic;
    signal cs_n : in  std_logic;
    signal mosi : in  std_logic;
    signal miso : out std_logic;
    cpol        : std_logic;
    cpha        : std_logic;
    tx          : std_logic_vector;
    variable rx : out std_logic_vector;
    timeout_clks : natural := 20000
  );

  procedure tbf_spi_master (
    signal clk  : in  std_logic;
    signal sclk : out std_logic;
    signal mosi : out std_logic;
    signal miso : in  std_logic;
    signal cs_n : out std_logic;
    cpol        : std_logic;
    cpha        : std_logic;
    tx          : std_logic_vector;
    variable rx : out std_logic_vector;
    half_clks   : natural := 8
  );

  -- Slave model, then check_eq on the captured MOSI bytes.
  procedure tbf_spi_expect_mosi (
    signal clk  : in  std_logic;
    signal sclk : in  std_logic;
    signal cs_n : in  std_logic;
    signal mosi : in  std_logic;
    signal miso : out std_logic;
    cpol        : std_logic;
    cpha        : std_logic;
    tx          : std_logic_vector;
    expected    : std_logic_vector;
    what        : string := "mosi";
    timeout_clks : natural := 20000
  );

  -- Master BFM, then check_eq on the captured MISO bytes.
  procedure tbf_spi_expect_miso (
    signal clk  : in  std_logic;
    signal sclk : out std_logic;
    signal mosi : out std_logic;
    signal miso : in  std_logic;
    signal cs_n : out std_logic;
    cpol        : std_logic;
    cpha        : std_logic;
    tx          : std_logic_vector;
    expected    : std_logic_vector;
    what        : string := "miso";
    half_clks   : natural := 8
  );

end package tbf_spi_pkg;

package body tbf_spi_pkg is

  function f_01 (s : std_logic) return std_logic is
  begin
    if s = '1' or s = 'H' then
      return '1';
    end if;
    return '0';
  end function f_01;

  function f_byte (v : std_logic_vector; n : natural) return std_logic_vector is
    variable hi : integer;
    variable b  : std_logic_vector(7 downto 0);
  begin
    hi := v'left - n * 8;
    b := v(hi downto hi - 7);
    return b;
  end function f_byte;

  procedure p_put_byte (
    variable v : inout std_logic_vector;
    n          : natural;
    b          : std_logic_vector(7 downto 0)
  ) is
    variable hi : integer;
  begin
    hi := v'left - n * 8;
    v(hi downto hi - 7) := b;
  end procedure p_put_byte;

  procedure p_restore (id : natural; variable saved : inout line) is
  begin
    if saved = null then
      tbf_ctrl.set_task(id, "");
    else
      tbf_ctrl.set_task(id, saved.all);
      deallocate(saved);
    end if;
  end procedure p_restore;

  procedure p_wait_clk (signal clk : in std_logic; n : natural) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    for i in 1 to n loop
      wait until rising_edge(clk);
    end loop;
    p_restore(id, saved);
  end procedure p_wait_clk;

  procedure p_wake (
    signal clk  : in std_logic;
    signal sclk : in std_logic;
    signal cs_n : in std_logic
  ) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    wait on clk, sclk, cs_n;
    p_restore(id, saved);
  end procedure p_wake;

  procedure p_need (
    v    : std_logic_vector;
    name : string
  ) is
  begin
    assert v'length > 0 and (v'length mod 8) = 0
      report "tbf_spi " & name & ": need a multiple of 8 bits"
      severity failure;
  end procedure p_need;

  procedure tbf_spi_slave (
    signal clk  : in  std_logic;
    signal sclk : in  std_logic;
    signal cs_n : in  std_logic;
    signal mosi : in  std_logic;
    signal miso : out std_logic;
    cpol        : std_logic;
    cpha        : std_logic;
    tx          : std_logic_vector;
    variable rx : out std_logic_vector;
    timeout_clks : natural := 20000
  ) is
    variable v_bytes : natural;
    variable v_tx    : std_logic_vector(tx'length - 1 downto 0);
    variable v_acc   : std_logic_vector(rx'length - 1 downto 0);
    variable v_txb   : std_logic_vector(7 downto 0);
    variable v_rxb   : std_logic_vector(7 downto 0);
    variable v_bit   : natural;
    variable v_prev  : std_logic;
    variable v_left  : natural;
    variable v_lead  : boolean;
    variable v_pol   : std_logic;
  begin
    p_need(tx, "tx");
    p_need(rx, "rx");
    assert tx'length = rx'length
      report "tbf_spi_slave: tx and rx length differ" severity failure;
    v_tx := tx;
    v_bytes := v_tx'length / 8;
    v_pol := f_01(cpol);
    v_acc := (others => '0');
    miso <= '0';

    for bi in 0 to v_bytes - 1 loop
      v_txb := f_byte(v_tx, bi);
      v_rxb := (others => '0');
      v_left := timeout_clks;

      if bi > 0 then
        while f_01(cs_n) = '0' loop
          p_wake(clk, sclk, cs_n);
          if rising_edge(clk) then
            v_left := v_left - 1;
            if v_left = 0 then
              tbf_fail("spi slave CS stay timeout");
              return;
            end if;
          end if;
        end loop;
      end if;

      while f_01(cs_n) /= '0' loop
        p_wake(clk, sclk, cs_n);
        if rising_edge(clk) then
          v_left := v_left - 1;
          if v_left = 0 then
            tbf_fail("spi slave CS timeout");
            return;
          end if;
        end if;
      end loop;

      -- CPHA=0: first MISO bit is valid before the leading edge.
      if f_01(cpha) = '0' then
        miso <= v_txb(7);
      end if;
      v_prev := f_01(sclk);
      v_bit := 0;

      while v_bit < 8 loop
        p_wake(clk, sclk, cs_n);
        if rising_edge(clk) then
          v_left := v_left - 1;
          if v_left = 0 then
            tbf_fail("spi slave SCLK timeout");
            return;
          end if;
        end if;
        if f_01(cs_n) /= '0' then
          tbf_fail("spi slave CS rose mid-byte");
          return;
        end if;
        if f_01(sclk) /= v_prev then
          v_lead := v_prev = v_pol;
          v_prev := f_01(sclk);
          if v_lead then
            if f_01(cpha) = '0' then
              v_rxb(7 - v_bit) := f_01(mosi);
              v_bit := v_bit + 1;
            else
              miso <= v_txb(7 - v_bit);
            end if;
          else
            if f_01(cpha) = '0' then
              if v_bit < 8 then
                miso <= v_txb(7 - v_bit);
              end if;
            else
              v_rxb(7 - v_bit) := f_01(mosi);
              v_bit := v_bit + 1;
            end if;
          end if;
        end if;
      end loop;
      p_put_byte(v_acc, bi, v_rxb);
    end loop;
    rx := v_acc;
    miso <= '0';
  end procedure tbf_spi_slave;

  procedure p_shift_byte (
    signal clk  : in  std_logic;
    signal sclk : out std_logic;
    signal mosi : out std_logic;
    signal miso : in  std_logic;
    cpol        : std_logic;
    cpha        : std_logic;
    txb         : std_logic_vector(7 downto 0);
    variable rxb : out std_logic_vector(7 downto 0);
    half_clks   : natural
  ) is
    variable v_pol : std_logic;
  begin
    v_pol := f_01(cpol);
    rxb := (others => '0');
    for bitn in 0 to 7 loop
      if f_01(cpha) = '0' then
        mosi <= txb(7 - bitn);
        p_wait_clk(clk, half_clks);
        sclk <= not v_pol;
        p_wait_clk(clk, half_clks);
        rxb(7 - bitn) := f_01(miso);
        sclk <= v_pol;
      else
        sclk <= not v_pol;
        mosi <= txb(7 - bitn);
        p_wait_clk(clk, half_clks);
        sclk <= v_pol;
        p_wait_clk(clk, half_clks);
        rxb(7 - bitn) := f_01(miso);
      end if;
    end loop;
  end procedure p_shift_byte;

  procedure tbf_spi_master (
    signal clk  : in  std_logic;
    signal sclk : out std_logic;
    signal mosi : out std_logic;
    signal miso : in  std_logic;
    signal cs_n : out std_logic;
    cpol        : std_logic;
    cpha        : std_logic;
    tx          : std_logic_vector;
    variable rx : out std_logic_vector;
    half_clks   : natural := 8
  ) is
    variable v_bytes : natural;
    variable v_tx    : std_logic_vector(tx'length - 1 downto 0);
    variable v_acc   : std_logic_vector(rx'length - 1 downto 0);
    variable v_rxb   : std_logic_vector(7 downto 0);
    variable v_half  : natural;
  begin
    p_need(tx, "tx");
    p_need(rx, "rx");
    assert tx'length = rx'length
      report "tbf_spi_master: tx and rx length differ" severity failure;
    v_tx := tx;
    v_bytes := v_tx'length / 8;
    if half_clks < 1 then
      v_half := 1;
    else
      v_half := half_clks;
    end if;
    v_acc := (others => '0');
    sclk <= f_01(cpol);
    mosi <= '0';
    cs_n <= '1';
    p_wait_clk(clk, v_half);

    for bi in 0 to v_bytes - 1 loop
      cs_n <= '0';
      p_wait_clk(clk, v_half);
      p_shift_byte(clk, sclk, mosi, miso, cpol, cpha, f_byte(v_tx, bi), v_rxb, v_half);
      p_put_byte(v_acc, bi, v_rxb);
      p_wait_clk(clk, v_half);
      cs_n <= '1';
      sclk <= f_01(cpol);
      mosi <= '0';
      p_wait_clk(clk, v_half);
    end loop;
    rx := v_acc;
  end procedure tbf_spi_master;

  procedure tbf_spi_expect_mosi (
    signal clk  : in  std_logic;
    signal sclk : in  std_logic;
    signal cs_n : in  std_logic;
    signal mosi : in  std_logic;
    signal miso : out std_logic;
    cpol        : std_logic;
    cpha        : std_logic;
    tx          : std_logic_vector;
    expected    : std_logic_vector;
    what        : string := "mosi";
    timeout_clks : natural := 20000
  ) is
    variable rx : std_logic_vector(expected'length - 1 downto 0);
  begin
    tbf_spi_slave(clk, sclk, cs_n, mosi, miso, cpol, cpha, tx, rx, timeout_clks);
    check_eq(rx, expected, what);
  end procedure tbf_spi_expect_mosi;

  procedure tbf_spi_expect_miso (
    signal clk  : in  std_logic;
    signal sclk : out std_logic;
    signal mosi : out std_logic;
    signal miso : in  std_logic;
    signal cs_n : out std_logic;
    cpol        : std_logic;
    cpha        : std_logic;
    tx          : std_logic_vector;
    expected    : std_logic_vector;
    what        : string := "miso";
    half_clks   : natural := 8
  ) is
    variable rx : std_logic_vector(expected'length - 1 downto 0);
  begin
    tbf_spi_master(clk, sclk, mosi, miso, cs_n, cpol, cpha, tx, rx, half_clks);
    check_eq(rx, expected, what);
  end procedure tbf_spi_expect_miso;

end package body tbf_spi_pkg;
