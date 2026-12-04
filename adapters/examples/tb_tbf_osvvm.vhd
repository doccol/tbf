--------------------------------------------------------------------------------
-- tb_tbf_osvvm.vhd
-- OSVVM coverage and alerts folded into tbf. g_FAIL=1 raises an OSVVM alert
-- so tbf_osvvm_alerts_to_tbf prints a TBF FAIL line.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library osvvm;
use osvvm.CoveragePkg.all;
use osvvm.AlertLogPkg.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_osvvm_pkg.all;

entity tb_tbf_osvvm is
  generic (g_FAIL : integer := 0);
end entity tb_tbf_osvvm;

architecture sim of tb_tbf_osvvm is
begin
  main : process
    variable cov : CovPType;
  begin
    tbf_init("tb_tbf_osvvm");
    tbf_test("cov");
    cov.AddBins(GenBin(0, 2));
    cov.ICover(0);
    cov.ICover(1);
    cov.ICover(2);
    tbf_osvvm_cov_to_tbf(cov, "osvvm_point");
    check_eq(1, 1, "alive");
    if g_FAIL /= 0 then
      Alert("deliberate");
    end if;
    tbf_osvvm_alerts_to_tbf("osvvm_alerts");
    tbf_finish;
    wait;
  end process main;
end architecture sim;
