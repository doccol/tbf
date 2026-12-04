--------------------------------------------------------------------------------
-- tbf_uart_pkg.vhd
-- Line BFM for 8-bit UART frames. LSB first. Samples at mid-bit.
-- Parity is none, even, or odd. One or two stop bits. The house PHY is 8N1;
-- parity and the extra stop bit are only on this side of the wire.
-- Every wait saves and restores the task name, same idea as p_wait_ack.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_pkg.all;

package tbf_uart_pkg is

  type t_tbf_uart_parity is (UART_PARITY_NONE, UART_PARITY_EVEN, UART_PARITY_ODD);

  procedure tbf_uart_send (
    signal ser   : out std_logic;
    data          : std_logic_vector(7 downto 0);
    bit_time      : time;
    parity        : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits     : natural := 1;
    stop_level    : std_logic := '1'
  );

  procedure tbf_uart_send (
    signal ser   : out std_logic;
    data          : integer_vector;
    bit_time      : time;
    parity        : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits     : natural := 1;
    stop_level    : std_logic := '1'
  );

  procedure tbf_uart_expect (
    signal ser   : in std_logic;
    expected      : std_logic_vector(7 downto 0);
    bit_time      : time;
    timeout       : time;
    parity        : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits     : natural := 1;
    what          : string := "uart"
  );

  procedure tbf_uart_expect (
    signal ser   : in std_logic;
    expected      : integer_vector;
    bit_time      : time;
    timeout       : time;
    parity        : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits     : natural := 1;
    what          : string := "uart"
  );

end package tbf_uart_pkg;

package body tbf_uart_pkg is

  procedure p_wait (delay : time) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    wait for delay;
    if saved = null then
      tbf_ctrl.set_task(id, "");
    else
      tbf_ctrl.set_task(id, saved.all);
      deallocate(saved);
    end if;
  end procedure p_wait;

  -- Purpose: Block until the line falls, or until timeout. Restores the task.
  procedure p_wait_fall (
    signal ser    : in std_logic;
    timeout        : time;
    variable seen  : out boolean
  ) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    if ser /= '0' then
      wait until ser = '0' for timeout;
    end if;
    if saved = null then
      tbf_ctrl.set_task(id, "");
    else
      tbf_ctrl.set_task(id, saved.all);
      deallocate(saved);
    end if;
    seen := ser = '0';
  end procedure p_wait_fall;

  function f_parity_bit (
    data   : std_logic_vector(7 downto 0);
    parity : t_tbf_uart_parity
  ) return std_logic is
    variable v_xor : std_logic := '0';
  begin
    for i in data'range loop
      v_xor := v_xor xor data(i);
    end loop;
    if parity = UART_PARITY_ODD then
      return not v_xor;
    end if;
    return v_xor;
  end function f_parity_bit;

  function f_suffix (what : string; tail : string) return string is
  begin
    if what'length = 0 then
      return tail;
    end if;
    return what & "/" & tail;
  end function f_suffix;

  procedure p_need_shape (stop_bits : natural; bit_time : time) is
  begin
    if bit_time <= 0 ns then
      tbf_fail("uart bit_time must be positive");
    end if;
    if stop_bits /= 1 and stop_bits /= 2 then
      tbf_fail("uart stop_bits must be 1 or 2");
    end if;
  end procedure p_need_shape;

  procedure tbf_uart_send (
    signal ser   : out std_logic;
    data          : std_logic_vector(7 downto 0);
    bit_time      : time;
    parity        : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits     : natural := 1;
    stop_level    : std_logic := '1'
  ) is
  begin
    p_need_shape(stop_bits, bit_time);
    -- One idle bit so the next start is a falling edge.
    ser <= '1';
    p_wait(bit_time);
    ser <= '0';
    p_wait(bit_time);
    for i in 0 to 7 loop
      ser <= data(i);
      p_wait(bit_time);
    end loop;
    if parity /= UART_PARITY_NONE then
      ser <= f_parity_bit(data, parity);
      p_wait(bit_time);
    end if;
    for i in 1 to stop_bits loop
      ser <= stop_level;
      p_wait(bit_time);
    end loop;
    ser <= '1';
  end procedure tbf_uart_send;

  procedure tbf_uart_send (
    signal ser   : out std_logic;
    data          : integer_vector;
    bit_time      : time;
    parity        : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits     : natural := 1;
    stop_level    : std_logic := '1'
  ) is
  begin
    for i in data'range loop
      if data(i) < 0 or data(i) > 255 then
        tbf_fail("uart byte out of 0..255");
      else
        tbf_uart_send(
          ser, std_logic_vector(to_unsigned(data(i), 8)),
          bit_time, parity, stop_bits, stop_level
        );
      end if;
    end loop;
  end procedure tbf_uart_send;

  procedure tbf_uart_expect (
    signal ser   : in std_logic;
    expected      : std_logic_vector(7 downto 0);
    bit_time      : time;
    timeout       : time;
    parity        : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits     : natural := 1;
    what          : string := "uart"
  ) is
    variable v_seen : boolean;
    variable v_got  : std_logic_vector(7 downto 0);
    variable v_bit  : std_logic;
    variable v_par  : std_logic;
  begin
    p_need_shape(stop_bits, bit_time);
    p_wait_fall(ser, timeout, v_seen);
    if not v_seen then
      tbf_fail(f_suffix(what, "start timeout"));
      return;
    end if;
    -- Mid-start. The fall we just saw is the start edge.
    p_wait(bit_time / 2);
    v_bit := ser;
    check_eq(v_bit, '0', f_suffix(what, "start"));
    for i in 0 to 7 loop
      p_wait(bit_time);
      v_got(i) := ser;
    end loop;
    check_eq(v_got, expected, what);
    if parity /= UART_PARITY_NONE then
      p_wait(bit_time);
      v_par := ser;
      check_eq(v_par, f_parity_bit(expected, parity), f_suffix(what, "parity"));
    end if;
    for i in 1 to stop_bits loop
      p_wait(bit_time);
      v_bit := ser;
      check_eq(v_bit, '1', f_suffix(what, "stop"));
    end loop;
  end procedure tbf_uart_expect;

  procedure tbf_uart_expect (
    signal ser   : in std_logic;
    expected      : integer_vector;
    bit_time      : time;
    timeout       : time;
    parity        : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits     : natural := 1;
    what          : string := "uart"
  ) is
  begin
    for i in expected'range loop
      if expected(i) < 0 or expected(i) > 255 then
        tbf_fail(f_suffix(what, "expected byte out of 0..255"));
      else
        tbf_uart_expect(
          ser, std_logic_vector(to_unsigned(expected(i), 8)),
          bit_time, timeout, parity, stop_bits, f_suffix(what, tbf_str(i))
        );
      end if;
    end loop;
  end procedure tbf_uart_expect;

end package body tbf_uart_pkg;
