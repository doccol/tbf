--------------------------------------------------------------------------------
-- tb_tbf_trace.vhd
-- Flight recorder: 40 traces inside one test, plus the automatic "test <name>"
-- entry. trace_count must be 41. g_FAIL = 1 then fails one check so the
-- summary records a failure and the ring's newest event is that FAIL line.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;

entity tb_tbf_trace is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_trace;

architecture sim of tb_tbf_trace is
begin

  p_Main : process
    function f_img (n : integer) return string is
      constant raw : string := integer'image(n);
    begin
      if raw'length > 0 and raw(raw'left) = ' ' then
        return raw(raw'left + 1 to raw'right);
      end if;
      return raw;
    end function f_img;
  begin
    tbf_init("tb_tbf_trace");
    tbf_test("ring");
    for i in 1 to 40 loop
      tbf_trace("evt " & f_img(i));
    end loop;
    check_eq(tbf_ctrl.trace_count, 41, "trace_count");
    if g_FAIL = 1 then
      check_eq(0, 1, "deliberate");
    end if;
    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
