--------------------------------------------------------------------------------
-- logging_pkg.vhd
-- Thin vunit_lib forwarder for the one-argument logger calls used by
-- fpga-library benches. Not a copy of VUnit, and not logger_t.
-- info(msg) calls tbf_info, which prints
-- "TBF INFO <suite>.<test> @ <ns> ns  <msg>".
-- debug calls tbf_info. warning calls tbf_warn (counted, not a failure).
-- error and failure call tbf_fail, so the run exits non-zero with TBF FAIL
-- and the message on that line. path_offset, line_num, and file_name match
-- VUnit's defaults and do not change the tbf line.
-- Visible through vunit_context. Analyse into library vunit_lib before the
-- context file.
--------------------------------------------------------------------------------
package logging_pkg is
  type log_level_t is (trace, debug_lvl, pass, info_lvl, warning_lvl, error_lvl, failure_lvl);

  type logger_t is record
    id : natural;
  end record logger_t;

  constant default_logger : logger_t := (id => 0);

  impure function get_logger(name : string) return logger_t;

  procedure show(logger : logger_t; level : log_level_t);
  procedure hide(logger : logger_t; level : log_level_t);

  procedure debug(
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  );
  procedure debug(
    logger      : logger_t;
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  );

  procedure info(
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  );
  procedure info(
    logger      : logger_t;
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  );

  procedure warning(
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  );
  procedure warning(
    logger      : logger_t;
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  );

  procedure error(
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  );
  procedure error(
    logger      : logger_t;
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  );

  procedure failure(
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  );
  procedure failure(
    logger      : logger_t;
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  );
end package logging_pkg;

library tbf;
use tbf.tbf_pkg.all;

package body logging_pkg is

  impure function get_logger(name : string) return logger_t is
  begin
    return (id => name'length);
  end function get_logger;

  procedure show(logger : logger_t; level : log_level_t) is
  begin
    null;
  end procedure show;

  procedure hide(logger : logger_t; level : log_level_t) is
  begin
    null;
  end procedure hide;

  procedure debug(
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  ) is
  begin
    tbf_info(msg);
  end procedure debug;

  procedure debug(
    logger      : logger_t;
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  ) is
  begin
    tbf_info(msg);
  end procedure debug;

  procedure info(
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  ) is
  begin
    tbf_info(msg);
  end procedure info;

  procedure info(
    logger      : logger_t;
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  ) is
  begin
    tbf_info(msg);
  end procedure info;

  procedure warning(
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  ) is
  begin
    tbf_warn(msg);
  end procedure warning;

  procedure warning(
    logger      : logger_t;
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  ) is
  begin
    tbf_warn(msg);
  end procedure warning;

  procedure error(
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  ) is
  begin
    tbf_fail(msg);
  end procedure error;

  procedure error(
    logger      : logger_t;
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  ) is
  begin
    tbf_fail(msg);
  end procedure error;

  procedure failure(
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  ) is
  begin
    tbf_fail(msg);
  end procedure failure;

  procedure failure(
    logger      : logger_t;
    msg         : string;
    path_offset : natural := 0;
    line_num    : natural := 0;
    file_name   : string := ""
  ) is
  begin
    tbf_fail(msg);
  end procedure failure;

end package body logging_pkg;
