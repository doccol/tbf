library ieee;
use ieee.std_logic_1164.all;
library std;
use std.textio.all;
use work.tbf_cosim_pkg.all;

entity tb_cosim_fifo is
  generic (g_N : natural := 200; g_REQ : string := "req.fifo"; g_RSP : string := "rsp.fifo");
end entity;

architecture sim of tb_cosim_fifo is
begin
  process
    variable ok : integer := 0;
  begin
    report "hello: " & cosim_call_fifo(g_REQ, g_RSP, "PING from_vhdl");
    assert cosim_call_fifo(g_REQ, g_RSP, "ADD 40 2") = "42" report "ADD" severity failure;
    -- numpy FFT of a cosine: bin 3 magnitude is N/2 = 32 for N = 64
    assert cosim_call_fifo(g_REQ, g_RSP, "FFT 64 3") = "32.000000" report "FFT" severity failure;
    assert cosim_call_fifo(g_REQ, g_RSP, "MAC 1 2 3 ; 4 5 6") = "32" report "MAC" severity failure;
    for i in 1 to g_N loop
      if cosim_call_fifo(g_REQ, g_RSP, "ADD " & integer'image(i) & " 1") = integer'image(i + 1) then
        ok := ok + 1;
      end if;
    end loop;
    assert ok = g_N report "round trips wrong: " & integer'image(ok) severity failure;
    report "COSIM-FIFO PASS roundtrips=" & integer'image(ok + 4);
    report "bye: " & cosim_call_fifo(g_REQ, g_RSP, "BYE");
    wait;
  end process;
end architecture;
