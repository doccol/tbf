library std;
use std.textio.all;
use work.tbf_cosim_pkg.all;

entity tb_cosim_file is
  generic (g_N : natural := 200; g_REQ : string := "req.txt"; g_RSP : string := "rsp.txt");
end entity;

architecture sim of tb_cosim_file is
begin
  process
    variable ok : integer := 0;
    variable seq : positive := 1;
    impure function call (msg : string) return string is
      variable r : string(1 to 64);
    begin
      seq := seq + 1;
      return cosim_call_file(g_REQ, g_RSP, msg, seq - 1);
    end function;
  begin
    report "hello: " & call("PING from_vhdl");
    assert call("FFT 64 3") = "32.000000" report "FFT" severity failure;
    for i in 1 to g_N loop
      if call("ADD " & integer'image(i) & " 1") = integer'image(i + 1) then
        ok := ok + 1;
      end if;
    end loop;
    assert ok = g_N report "round trips wrong: " & integer'image(ok) severity failure;
    report "COSIM-FILE PASS roundtrips=" & integer'image(ok + 2);
    report "bye: " & call("BYE");
    wait;
  end process;
end architecture;
