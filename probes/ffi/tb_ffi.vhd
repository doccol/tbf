library std;
use std.standard.all;
entity tb_ffi is end entity;
architecture sim of tb_ffi is
  function tbf_c_mac (a, b, acc : integer) return integer;
  attribute foreign of tbf_c_mac : function is "VHPIDIRECT tbf_c_mac";
  function tbf_c_mac (a, b, acc : integer) return integer is
  begin
    assert false report "VHPIDIRECT not bound" severity failure;
    return 0;
  end function;
begin
  process
    variable acc : integer := 0;
  begin
    for i in 1 to 10 loop
      acc := tbf_c_mac(i, i, acc);
    end loop;
    assert acc = 385 report "mac wrong " & integer'image(acc) severity failure;
    report "FFI PASS acc=" & integer'image(acc);
    wait;
  end process;
end architecture;
