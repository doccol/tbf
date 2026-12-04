--------------------------------------------------------------------------------
-- tb_tbf_queue.vhd
-- Self-check for t_tbf_queue and t_tbf_sb. No functional clock; the watchdog
-- is the only time consumer.
-- g_FAIL = 0 passes.
-- g_FAIL = 1 scoreboard sees x"05" where x"04" was expected.
-- g_FAIL = 2 leaves one expectation and calls check_empty.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_queue_pkg.all;

entity tb_tbf_queue is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_queue;

architecture RTL of tb_tbf_queue is

  shared variable q  : t_tbf_queue;
  shared variable sb : t_tbf_sb;

begin

  tbf_watchdog(10 us);

  -- Purpose: Push and pop mixed widths, then a five-item scoreboard.
  p_Main : process
  begin
    tbf_init("tb_tbf_queue");

    tbf_test("queue_order");
    check_eq(q.is_empty, true, "start_empty");
    check_eq(q.size, 0, "start_size");
    q.push(x"AA");
    q.push(std_logic_vector'("1010"));
    q.push(x"1234");
    check_eq(q.size, 3, "size3");
    check_eq(q.is_empty, false, "not_empty");
    check_eq(q.total_pushed, 3, "pushed3");
    check_eq(q.pop, std_logic_vector'(x"AA"), "pop8");
    check_eq(q.peek, std_logic_vector'("1010"), "peek4");
    check_eq(q.size, 2, "size_after_peek");
    check_eq(q.pop, std_logic_vector'("1010"), "pop4");
    check_eq(q.pop, std_logic_vector'(x"1234"), "pop16");
    check_eq(q.is_empty, true, "drained");
    q.push(x"FF");
    check_eq(q.size, 1, "before_clear");
    q.clear;
    check_eq(q.is_empty, true, "cleared");
    check_eq(q.size, 0, "size_cleared");
    check_eq(q.total_pushed, 4, "pushed_kept");

    tbf_test("scoreboard_pass");
    sb.init("main");
    for i in 1 to 5 loop
      sb.expect(std_logic_vector(to_unsigned(i, 8)));
    end loop;
    check_eq(sb.pending, 5, "pending5");
    for i in 1 to 5 loop
      sb.actual(std_logic_vector(to_unsigned(i, 8)), "item");
    end loop;
    check_eq(sb.matched, 5, "matched5");
    check_eq(sb.mismatched, 0, "mismatched0");
    check_eq(sb.pending, 0, "pending0");
    sb.check_empty;

    if g_FAIL = 1 then
      tbf_test("scoreboard_mismatch");
      sb.init("main");
      sb.expect(x"04");
      sb.actual(x"05", "byte");
    elsif g_FAIL = 2 then
      tbf_test("scoreboard_leftover");
      sb.init("main");
      sb.expect(x"01");
      sb.check_empty("leftover");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
