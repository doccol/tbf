--------------------------------------------------------------------------------
-- tb_tbf_finish_rules.vhd
-- g_CASE 0 pass, 1 no checks, 2 no checks opted out, 3 undrained scoreboard,
-- 4 undrained but opted out, 5 check_empty already reported the leftover.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_queue_pkg.all;

entity tb_tbf_finish_rules is
  generic (
    g_CASE : natural := 0
  );
end entity tb_tbf_finish_rules;

architecture sim of tb_tbf_finish_rules is

  signal w_Clk : std_logic := '0';
  shared variable sb : t_tbf_sb;

begin

  tbf_clk_gen(w_Clk, 10 ns);

  process
  begin
    case g_CASE is
      when 0 =>
        tbf_init("tb_tbf_finish_rules");
        tbf_test("pass");
        tbf_info("n=" & tbf_str(7) & " sl=" & tbf_str('1') & " vec=" & tbf_str(x"0A")
          & " b=" & tbf_str(true) & " t=" & tbf_str(10 ns) & " r=" & tbf_str(1.25));
        tbf_warn("heads up");
        check_eq(tbf_str(7), "7", "str_int");
        check_eq(tbf_str(10 ns), "10", "str_time");
        sb.init("pass");
        sb.expect(x"A5");
        sb.actual(x"A5");
        sb.check_empty;
      when 1 =>
        tbf_init("tb_tbf_finish_rules");
      when 2 =>
        tbf_init("tb_tbf_finish_rules", allow_no_checks => true);
      when 3 =>
        tbf_init("tb_tbf_finish_rules");
        tbf_test("leftover");
        check_true(true, "anchor");
        sb.init("main");
        sb.expect(x"11");
        sb.expect(x"22");
      when 4 =>
        tbf_init("tb_tbf_finish_rules");
        tbf_test("opt_out");
        check_true(true, "anchor");
        sb.init("main");
        sb.no_drain_at_finish;
        sb.expect(x"11");
        sb.expect(x"22");
      when 5 =>
        tbf_init("tb_tbf_finish_rules");
        tbf_test("already");
        sb.init("main");
        sb.expect(x"11");
        sb.expect(x"22");
        sb.check_empty;
      when others =>
        tbf_init("tb_tbf_finish_rules", allow_no_checks => true);
    end case;
    tbf_finish;
    wait;
  end process;

end architecture sim;
