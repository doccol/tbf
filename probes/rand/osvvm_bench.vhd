-- Comparison probe: 1M RandInt draws with OSVVM RandomPkg (not part of tbf).
library osvvm;
use osvvm.RandomPkg.all;
entity osvvm_bench is end entity;
architecture sim of osvvm_bench is
begin
  process
    variable rv : RandomPType;
    variable k, v : integer := 0;
  begin
    rv.InitSeed(99);
    for i in 1 to 1000000 loop
      v := rv.RandInt(0, 255);
      k := k + (v mod 2);
    end loop;
    report "OSVVM parity_sum=" & integer'image(k);
    wait;
  end process;
end architecture;
