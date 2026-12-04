library std;
use std.textio.all;
use work.tbf_cosim_pkg.all;

entity tb_cosim_keep is
  generic (g_N : natural := 200; g_REQ : string := "req.fifo"; g_RSP : string := "rsp.fifo");
end entity;

architecture sim of tb_cosim_keep is
begin
  process
    file f_req : text open write_mode is g_REQ;
    file f_rsp : text open read_mode is g_RSP;
    variable ok : integer := 0;
  begin
    for i in 1 to g_N loop
      if cosim_call_keep(f_rsp, f_req, "ADD " & integer'image(i) & " 1") = integer'image(i + 1) then
        ok := ok + 1;
      end if;
    end loop;
    assert ok = g_N report "round trips wrong: " & integer'image(ok) severity failure;
    report "COSIM-KEEP PASS roundtrips=" & integer'image(ok);
    report "bye: " & cosim_call_keep(f_rsp, f_req, "BYE");
    wait;
  end process;
end architecture;
