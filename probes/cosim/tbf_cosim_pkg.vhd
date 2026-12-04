--------------------------------------------------------------------------------
-- tbf_cosim_pkg.vhd  (feasibility probe, not part of the tbf core)
-- Request/response channel to an external process over plain VHDL-2008 textio.
-- Two transports, selected by the generic-free procedures:
--   cosim_call_fifo : open/close a named pipe per message (Linux/macOS)
--   cosim_call_file : numbered plain files, polled (any OS, any simulator)
-- Simulation time does not advance while the call blocks, so the exchange is
-- lock-step and deterministic.
--------------------------------------------------------------------------------
library std;
use std.textio.all;

package tbf_cosim_pkg is
  impure function cosim_call_fifo (req_path, rsp_path, msg : string) return string;
  impure function cosim_call_file (req_path, rsp_path, msg : string; seq : positive) return string;
  -- Persistent handles: declare the files in the testbench and pass them in.
  impure function cosim_call_keep (file fr : text; file fw : text; msg : string) return string;
end package tbf_cosim_pkg;

package body tbf_cosim_pkg is

  impure function cosim_call_fifo (req_path, rsp_path, msg : string) return string is
    file f_req : text;
    file f_rsp : text;
    variable l : line;
    variable st : file_open_status;
  begin
    file_open(st, f_req, req_path, write_mode);
    assert st = open_ok report "cosim: cannot open " & req_path severity failure;
    write(l, msg);
    writeline(f_req, l);
    file_close(f_req);
    file_open(st, f_rsp, rsp_path, read_mode);
    assert st = open_ok report "cosim: cannot open " & rsp_path severity failure;
    readline(f_rsp, l);
    file_close(f_rsp);
    return l.all;
  end function;

  impure function cosim_call_file (req_path, rsp_path, msg : string; seq : positive) return string is
    file f_req : text;
    file f_rsp : text;
    variable l : line;
    variable st : file_open_status;
    variable got : integer;
    variable ch : character;
    variable ok : boolean;
  begin
    -- Write request as one line "<seq> <msg>" (the server waits for the newline).
    file_open(st, f_req, req_path, write_mode);
    assert st = open_ok report "cosim: cannot open " & req_path severity failure;
    write(l, integer'image(seq) & " " & msg);
    writeline(f_req, l);
    file_close(f_req);
    -- The server publishes the response with an atomic rename. Poll until the
    -- sequence number matches. This is a busy wait in wall-clock time only.
    loop
      file_open(st, f_rsp, rsp_path, read_mode);
      if st = open_ok then
        if not endfile(f_rsp) then
          readline(f_rsp, l);
          file_close(f_rsp);
          read(l, got, ok);
          if ok and got = seq then
            read(l, ch);  -- the separating blank
            return l.all;
          end if;
        else
          file_close(f_rsp);
        end if;
      end if;
    end loop;
  end function;

  impure function cosim_call_keep (file fr : text; file fw : text; msg : string) return string is
    variable l : line;
  begin
    write(l, msg);
    writeline(fw, l);
    readline(fr, l);
    return l.all;
  end function;

end package body tbf_cosim_pkg;
