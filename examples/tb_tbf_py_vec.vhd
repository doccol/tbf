--------------------------------------------------------------------------------
-- tb_tbf_py_vec.vhd
-- Round-trip g_N reals through ECHO_REALS and g_N integers through ECHO_INTS.
-- Prints "PYVEC n=<n> sim_ok".
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_py_pkg.all;

entity tb_tbf_py_vec is
  generic (
    g_N             : natural := 40000;
    g_PY_MODE       : string := "";
    g_PY_REQ        : string := "";
    g_PY_RSP        : string := "";
    g_PY_POLL_LIMIT : integer := 0
  );
end entity tb_tbf_py_vec;

architecture RTL of tb_tbf_py_vec is
begin

  p_Main : process
    variable rv  : real_vector(0 to g_N - 1);
    variable iv  : integer_vector(0 to g_N - 1);
    variable gr  : real_vector(0 to g_N - 1);
    variable gi  : integer_vector(0 to g_N - 1);
    variable bad : integer;
    variable l   : line;
    variable img : line;
  begin
    tbf_init("tb_tbf_py_vec");
    py_init(g_PY_MODE, g_PY_REQ, g_PY_RSP, g_PY_POLL_LIMIT);
    tbf_test("vec");
    for i in 0 to g_N - 1 loop
      -- Integer-valued reals stay bit-identical through text on GHDL and NVC.
      rv(i) := real((i mod 200) - 100);
      iv(i) := i * 3 - 1000;
    end loop;
    gr := py_reals("ECHO_REALS", g_N, pa_reals(rv));
    gi := py_ints("ECHO_INTS", g_N, pa_ints(iv));
    bad := 0;
    if gr'length /= g_N then
      bad := bad + 1;
    else
      for i in 0 to g_N - 1 loop
        if gr(gr'left + i) /= rv(i) then
          bad := bad + 1;
        end if;
      end loop;
    end if;
    if gi'length /= g_N then
      bad := bad + 1;
    else
      for i in 0 to g_N - 1 loop
        if gi(gi'left + i) /= iv(i) then
          bad := bad + 1;
        end if;
      end loop;
    end if;
    check_eq(bad, 0, "vec mismatch");
    write(img, integer'image(g_N));
    write(l, string'("PYVEC n="));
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
