--------------------------------------------------------------------------------
-- tbf_probe_pkg.vhd
-- Optional adapter package (adapters/, not in src/manifest.txt).
-- Emits structured TBF PROBE markers that `probe` and `tbf verify probe`
-- consume without adding any VHPI/probe dependency to core `src/`.
--------------------------------------------------------------------------------
library tbf;
use tbf.tbf_pkg.all;

package tbf_probe_pkg is

  procedure tbf_probe_mark(
    constant tag  : in string;
    constant info : in string := ""
  );

  procedure tbf_probe_dump_on_fail(
    constant sig_path : in string;
    constant msg      : in string := ""
  );

end package tbf_probe_pkg;

package body tbf_probe_pkg is

  procedure tbf_probe_mark(
    constant tag  : in string;
    constant info : in string := ""
  ) is
  begin
    if info'length > 0 then
      tbf_info("TBF PROBE MARK tag=" & tag & " " & info);
    else
      tbf_info("TBF PROBE MARK tag=" & tag);
    end if;
  end procedure tbf_probe_mark;

  procedure tbf_probe_dump_on_fail(
    constant sig_path : in string;
    constant msg      : in string := ""
  ) is
  begin
    if msg'length > 0 then
      tbf_info("TBF PROBE SIGNAL path=" & sig_path & " " & msg);
    else
      tbf_info("TBF PROBE SIGNAL path=" & sig_path);
    end if;
  end procedure tbf_probe_dump_on_fail;

end package body tbf_probe_pkg;
