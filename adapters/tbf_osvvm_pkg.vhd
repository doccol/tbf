--------------------------------------------------------------------------------
-- tbf_osvvm_pkg.vhd
-- Optional bridge from OSVVM CoveragePkg / AlertLogPkg into tbf.
-- Not part of the tbf core: analyse into library tbf only when library osvvm
-- is already on the search path. The core never references this file.
-- tbf_osvvm_cov_to_tbf copies bin closure into coverage v2 (one integer bin
-- per OSVVM count-bin, sampled when Count >= AtLeast).
-- tbf_osvvm_alerts_to_tbf is one tbf check: GetAlertCount equals zero.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library osvvm;
use osvvm.CoveragePkg.all;
use osvvm.AlertLogPkg.all;

use work.tbf_pkg.all;
use work.tbf_rand_pkg.all;

package tbf_osvvm_pkg is
  procedure tbf_osvvm_cov_to_tbf (variable cov : inout CovPType; name : string);
  procedure tbf_osvvm_alerts_to_tbf (what : string := "osvvm_alerts");
end package tbf_osvvm_pkg;

package body tbf_osvvm_pkg is

  procedure tbf_osvvm_cov_to_tbf (variable cov : inout CovPType; name : string) is
    variable n    : integer;
    variable info : CovBinBaseType;
  begin
    n := cov.GetNumBins;
    for i in 1 to n loop
      info := cov.GetBinInfo(i);
      if info.Action = COV_COUNT and info.AtLeast > 0 then
        tbf_cp_bin(name, i, i);
      end if;
    end loop;
    for i in 1 to n loop
      info := cov.GetBinInfo(i);
      if info.Action = COV_COUNT and info.AtLeast > 0 and info.Count >= info.AtLeast then
        tbf_cp_sample(name, i);
      end if;
    end loop;
  end procedure tbf_osvvm_cov_to_tbf;

  procedure tbf_osvvm_alerts_to_tbf (what : string := "osvvm_alerts") is
    variable n : integer;
  begin
    n := GetAlertCount;
    check_eq(n, 0, what);
  end procedure tbf_osvvm_alerts_to_tbf;

end package body tbf_osvvm_pkg;
