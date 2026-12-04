--------------------------------------------------------------------------------
-- tb_tbf_py_bench.vhd
-- g_N calls of ADD. Prints "PYBENCH calls=<n> sim_ok". The harness times it.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_py_pkg.all;

entity tb_tbf_py_bench is
  generic (
    g_N             : natural := 100;
    g_PY_MODE       : string := "";
    g_PY_REQ        : string := "";
    g_PY_RSP        : string := "";
    g_PY_POLL_LIMIT : integer := 0
  );
end entity tb_tbf_py_bench;

architecture RTL of tb_tbf_py_bench is
begin

  p_Main : process
    variable l : line;
    variable img : line;
  begin
    tbf_init("tb_tbf_py_bench");
    py_init(g_PY_MODE, g_PY_REQ, g_PY_RSP, g_PY_POLL_LIMIT);
    tbf_test("add");
    for i in 1 to g_N loop
      check_eq(py_int("ADD", pa_int(i) & pa_int(1)), i + 1, "add");
    end loop;
    write(img, integer'image(integer(py_calls)));
    write(l, string'("PYBENCH calls="));
    if img /= null and img'length > 0 and img.all(img'left) = ' ' then
      write(l, img.all(img'left + 1 to img'right));
    elsif img /= null then
      write(l, img.all);
    end if;
    write(l, string'(" sim_ok"));
    writeline(output, l);
    if img /= null then
      deallocate(img);
    end if;
    py_close;
    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
