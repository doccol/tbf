--------------------------------------------------------------------------------
-- tbf_i2c_pkg.vhd
-- I2C target (7-bit address) for a single-master open-drain bus, plus
-- one-line checks of the bytes that target captured or drove.
-- The target is a concurrent procedure: it releases SDA as 'H' (pull-up) and
-- drives '0' for ACK and zero data bits. Wire the master as '0' or 'Z' onto
-- the same resolved net, with an 'H' pull-up.
-- A matching address is ACKed. Any other address is NACKed and the data
-- phase is skipped. One data byte per transaction, matching i2c_master.
-- Writes append into a 16-byte log. Reads come from a 16-byte memory the
-- test loads, and the driven byte is logged.
-- tbf_i2c_expect_write / tbf_i2c_expect_read wait for that byte (task name
-- saved and restored around the wait, same idea as tbf_wb_pkg.p_wait_ack)
-- then check_eq. The target procedure itself does not call set_task: it is
-- a second process, and the task name is a single shared slot.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_pkg.all;

package tbf_i2c_pkg is

  -- 16 entries. Methods return one byte; nothing here builds a big array.
  constant c_tbf_i2c_depth : natural := 16;

  type t_tbf_i2c_dev is protected
    procedure load (index : natural; data : std_logic_vector(7 downto 0));
    procedure set_rptr (index : natural);
    procedure note_write (data : std_logic_vector(7 downto 0));
    procedure note_read (data : std_logic_vector(7 downto 0));
    impure function mem (index : natural) return std_logic_vector;
    impure function rptr return natural;
    impure function wr (index : natural) return std_logic_vector;
    impure function rd (index : natural) return std_logic_vector;
    impure function n_wr return natural;
    impure function n_rd return natural;
  end protected t_tbf_i2c_dev;

  -- addr7 is the 7-bit target address. done pulses for one 1 ns after each
  -- address phase (ACK or NACK) and after the data byte of a matched target.
  procedure tbf_i2c_target (
    signal scl  : in    std_logic;
    signal sda  : inout std_logic;
    constant addr7 : in natural;
    variable dev   : inout t_tbf_i2c_dev;
    signal done : out   std_logic
  );

  procedure tbf_i2c_expect_write (
    signal done : in std_logic;
    variable dev : inout t_tbf_i2c_dev;
    index    : natural;
    expected : std_logic_vector(7 downto 0);
    timeout  : time := 2 ms;
    what     : string := "i2c write"
  );

  procedure tbf_i2c_expect_read (
    signal done : in std_logic;
    variable dev : inout t_tbf_i2c_dev;
    index    : natural;
    expected : std_logic_vector(7 downto 0);
    timeout  : time := 2 ms;
    what     : string := "i2c read"
  );

end package tbf_i2c_pkg;

package body tbf_i2c_pkg is

  type t_tbf_i2c_dev is protected body
    type t_arr is array (0 to c_tbf_i2c_depth - 1) of std_logic_vector(7 downto 0);
    variable v_mem  : t_arr := (others => (others => '0'));
    variable v_wr   : t_arr := (others => (others => '0'));
    variable v_rd   : t_arr := (others => (others => '0'));
    variable v_rptr : natural := 0;
    variable v_nwr  : natural := 0;
    variable v_nrd  : natural := 0;

    function f_idx (index : natural) return natural is
    begin
      if index >= c_tbf_i2c_depth then
        return c_tbf_i2c_depth - 1;
      end if;
      return index;
    end function f_idx;

    procedure load (index : natural; data : std_logic_vector(7 downto 0)) is
    begin
      v_mem(f_idx(index)) := data;
    end procedure load;

    procedure set_rptr (index : natural) is
    begin
      v_rptr := f_idx(index);
    end procedure set_rptr;

    procedure note_write (data : std_logic_vector(7 downto 0)) is
      variable i : natural;
    begin
      i := f_idx(v_nwr);
      v_wr(i) := data;
      v_mem(i) := data;
      if v_nwr < c_tbf_i2c_depth then
        v_nwr := v_nwr + 1;
      end if;
    end procedure note_write;

    procedure note_read (data : std_logic_vector(7 downto 0)) is
      variable i : natural;
    begin
      i := f_idx(v_nrd);
      v_rd(i) := data;
      if v_nrd < c_tbf_i2c_depth then
        v_nrd := v_nrd + 1;
      end if;
      if v_rptr + 1 < c_tbf_i2c_depth then
        v_rptr := v_rptr + 1;
      end if;
    end procedure note_read;

    impure function mem (index : natural) return std_logic_vector is
    begin
      return v_mem(f_idx(index));
    end function mem;

    impure function rptr return natural is
    begin
      return v_rptr;
    end function rptr;

    impure function wr (index : natural) return std_logic_vector is
    begin
      return v_wr(f_idx(index));
    end function wr;

    impure function rd (index : natural) return std_logic_vector is
    begin
      return v_rd(f_idx(index));
    end function rd;

    impure function n_wr return natural is
    begin
      return v_nwr;
    end function n_wr;

    impure function n_rd return natural is
    begin
      return v_nrd;
    end function n_rd;
  end protected body t_tbf_i2c_dev;

  -- Suspend, then put the caller's task name back. Used only from the expect
  -- helpers (the test process). The target procedure must not call this.
  procedure p_wait_done (
    signal done : in std_logic;
    timeout : time
  ) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    wait until rising_edge(done) for timeout;
    if saved = null then
      tbf_ctrl.set_task(id, "");
    else
      tbf_ctrl.set_task(id, saved.all);
      deallocate(saved);
    end if;
  end procedure p_wait_done;

  procedure p_pulse (signal done : out std_logic) is
  begin
    done <= '1';
    wait for 1 ns;
    done <= '0';
  end procedure p_pulse;

  -- Name scl in the condition. 'H' is the released open-drain level.
  procedure p_scl_high (signal scl : in std_logic) is
  begin
    wait until scl = '1' or scl = 'H';
  end procedure p_scl_high;

  procedure p_scl_low (signal scl : in std_logic) is
  begin
    wait until scl = '0' or scl = 'L';
  end procedure p_scl_low;

  procedure p_ack (
    signal scl : in std_logic;
    signal sda : inout std_logic;
    constant ack : in boolean
  ) is
  begin
    if ack then
      sda <= '0';
    else
      sda <= 'H';
    end if;
    p_scl_high(scl);
    p_scl_low(scl);
    sda <= 'H';
  end procedure p_ack;

  procedure p_sample_byte (
    signal scl : in std_logic;
    signal sda : in std_logic;
    variable b : out std_logic_vector(7 downto 0)
  ) is
  begin
    for i in 7 downto 0 loop
      p_scl_high(scl);
      b(i) := to_x01(sda);
      p_scl_low(scl);
    end loop;
  end procedure p_sample_byte;

  procedure p_drive_byte (
    signal scl : in std_logic;
    signal sda : inout std_logic;
    constant b : in std_logic_vector(7 downto 0)
  ) is
  begin
    for i in 7 downto 0 loop
      if b(i) = '0' then
        sda <= '0';
      else
        sda <= 'H';
      end if;
      p_scl_high(scl);
      p_scl_low(scl);
    end loop;
    sda <= 'H';
  end procedure p_drive_byte;

  procedure tbf_i2c_target (
    signal scl  : in    std_logic;
    signal sda  : inout std_logic;
    constant addr7 : in natural;
    variable dev   : inout t_tbf_i2c_dev;
    signal done : out   std_logic
  ) is
    variable v_byte : std_logic_vector(7 downto 0);
    variable v_adr  : std_logic_vector(6 downto 0);
    variable v_mine : std_logic_vector(6 downto 0);
  begin
    sda  <= 'H';
    done <= '0';
    v_mine := std_logic_vector(to_unsigned(addr7 mod 128, 7));
    loop
      -- START: SDA falls while SCL is high. A level check would also match
      -- a zero bit and the first half of STOP.
      wait until falling_edge(sda) and (scl = '1' or scl = 'H');
      p_scl_low(scl);
      p_sample_byte(scl, sda, v_byte);
      v_adr := v_byte(7 downto 1);
      if v_adr = v_mine then
        p_ack(scl, sda, true);
        if v_byte(0) = '0' then
          p_sample_byte(scl, sda, v_byte);
          dev.note_write(v_byte);
          p_ack(scl, sda, true);
        else
          v_byte := dev.mem(dev.rptr);
          p_drive_byte(scl, sda, v_byte);
          dev.note_read(v_byte);
          -- Master ACK or NACK. Sample and ignore.
          p_scl_high(scl);
          p_scl_low(scl);
        end if;
      else
        p_ack(scl, sda, false);
      end if;
      p_pulse(done);
    end loop;
  end procedure tbf_i2c_target;

  procedure tbf_i2c_expect_write (
    signal done : in std_logic;
    variable dev : inout t_tbf_i2c_dev;
    index    : natural;
    expected : std_logic_vector(7 downto 0);
    timeout  : time := 2 ms;
    what     : string := "i2c write"
  ) is
  begin
    if dev.n_wr <= index then
      p_wait_done(done, timeout);
    end if;
    if dev.n_wr <= index then
      tbf_fail(what & " timeout");
      return;
    end if;
    check_eq(dev.wr(index), expected, what);
  end procedure tbf_i2c_expect_write;

  procedure tbf_i2c_expect_read (
    signal done : in std_logic;
    variable dev : inout t_tbf_i2c_dev;
    index    : natural;
    expected : std_logic_vector(7 downto 0);
    timeout  : time := 2 ms;
    what     : string := "i2c read"
  ) is
  begin
    if dev.n_rd <= index then
      p_wait_done(done, timeout);
    end if;
    if dev.n_rd <= index then
      tbf_fail(what & " timeout");
      return;
    end if;
    check_eq(dev.rd(index), expected, what);
  end procedure tbf_i2c_expect_read;

end package body tbf_i2c_pkg;
