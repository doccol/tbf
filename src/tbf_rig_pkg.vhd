--------------------------------------------------------------------------------
-- tbf_rig_pkg.vhd
-- Warm-rig script runner. Reads a text script (one command per line) and
-- executes it: flow/step/cmd/run/wait/arm/disarm/expect_seq/endflow,
-- plus `blob load <id> <path>` and `blob save <id> <path>`.
-- Streamable commands: `capture [path]`, `if pass|fail <cmd...>`,
-- `py_hook <name> [args]`, `quit` (end a FIFO/stream). A FIFO stays open
-- until the writer sends `quit` or closes the pipe.
-- Analyse after tbf_blob_pkg, library tbf.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

package tbf_rig_pkg is
  procedure tbf_rig_run (script_file : string; signal ep_kick : out std_logic; signal ep_done : out std_logic);
end package tbf_rig_pkg;

library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_mon_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_blob_pkg.all;
use tbf.tbf_hal_pkg.all;

package body tbf_rig_pkg is

  -- c_Line / c_Tok hold a maximum standard Ethernet frame as hex (1518 bytes
  -- is 3036 hex characters) plus the cmd prefix.
  constant c_Line : natural := 8192;
  constant c_Toks : natural := 12;
  constant c_Tok  : natural := 4096;

  type t_toks is array (0 to c_Toks - 1) of string(1 to c_Tok);
  type t_lens is array (0 to c_Toks - 1) of natural;

  procedure p_line (s : string) is
    variable l : line;
  begin
    write(l, s);
    writeline(output, l);
  end procedure p_line;

  impure function f_nat (s : string; lineno : natural) return integer is
    variable v   : integer := 0;
    variable any : boolean := false;
  begin
    if s'length = 0 then
      tbf_fail("script line " & tbf_str(lineno) & ": bad integer");
      return 0;
    end if;
    for i in s'range loop
      if s(i) < '0' or s(i) > '9' then
        tbf_fail("script line " & tbf_str(lineno) & ": bad integer");
        return 0;
      end if;
      any := true;
      v := v * 10 + character'pos(s(i)) - character'pos('0');
    end loop;
    if not any then
      tbf_fail("script line " & tbf_str(lineno) & ": bad integer");
      return 0;
    end if;
    return v;
  end function f_nat;

  procedure p_tokens (
    buf    : string;
    blen   : natural;
    toks   : out t_toks;
    lens   : out t_lens;
    ntok   : out natural
  ) is
    variable i    : natural;
    variable n    : natural;
    variable k    : natural;
    variable q    : boolean;
  begin
    for t in 0 to c_Toks - 1 loop
      lens(t) := 0;
    end loop;
    i := 1;
    n := 0;
    while i <= blen and n < c_Toks loop
      while i <= blen and (buf(i) = ' ' or buf(i) = HT) loop
        i := i + 1;
      end loop;
      exit when i > blen;
      exit when buf(i) = '#';
      k := 0;
      if buf(i) = '"' then
        q := true;
        i := i + 1;
      else
        q := false;
      end if;
      while i <= blen loop
        if q then
          exit when buf(i) = '"';
        else
          exit when buf(i) = ' ' or buf(i) = HT;
        end if;
        if k < c_Tok then
          k := k + 1;
          toks(n)(k) := buf(i);
        end if;
        i := i + 1;
      end loop;
      if q and i <= blen and buf(i) = '"' then
        i := i + 1;
      end if;
      lens(n) := k;
      n := n + 1;
    end loop;
    ntok := n;
  end procedure p_tokens;

  function f_slice (toks : t_toks; lens : t_lens; idx : natural) return string is
  begin
    if lens(idx) = 0 then
      return "";
    end if;
    return toks(idx)(1 to lens(idx));
  end function f_slice;

  procedure p_join (toks : t_toks; lens : t_lens; ntok : natural; from_i : natural; acc : out string; alen : out natural) is
    variable p : natural := 0;
  begin
    for t in from_i to ntok - 1 loop
      if t > from_i then
        if p < acc'length then
          p := p + 1;
          acc(acc'left + p - 1) := ' ';
        end if;
      end if;
      for c in 1 to lens(t) loop
        if p < acc'length then
          p := p + 1;
          acc(acc'left + p - 1) := toks(t)(c);
        end if;
      end loop;
    end loop;
    alen := p;
  end procedure p_join;

  procedure tbf_rig_run (script_file : string; signal ep_kick : out std_logic; signal ep_done : out std_logic) is
    file f : text;
    variable st       : file_open_status;
    variable l        : line;
    variable buf      : string(1 to c_Line);
    variable blen     : natural;
    variable lineno   : natural := 0;
    variable toks     : t_toks;
    variable lens     : t_lens;
    variable ntok     : natural;
    variable cmd      : string(1 to c_Tok);
    variable flow     : string(1 to c_Tok);
    variable flow_n   : natural := 0;
    variable step_i   : natural := 0;
    variable t_start  : time := 0 ns;
    variable joined   : string(1 to c_Line);
    variable jlen     : natural;
    variable nsv      : integer;
    variable tv       : time;
    variable fails    : natural;
    variable result   : string(1 to 4);
    file capf         : text;
    variable capst    : file_open_status;
    variable capl     : line;
  begin
    file_open(st, f, script_file, read_mode);
    if st /= open_ok then
      tbf_fail("cannot open script " & script_file);
      return;
    end if;
    while not endfile(f) loop
      readline(f, l);
      lineno := lineno + 1;
      blen := 0;
      if l /= null then
        if l'length > 0 then
          blen := l'length;
          if blen > c_Line then
            blen := c_Line;
          end if;
          buf(1 to blen) := l.all(1 to blen);
        end if;
        deallocate(l);
      end if;
      p_tokens(buf, blen, toks, lens, ntok);
      next when ntok = 0;
      cmd(1 to lens(0)) := toks(0)(1 to lens(0));
      if lens(0) = 4 and cmd(1 to 4) = "flow" then
        if ntok < 2 then
          tbf_fail("script line " & tbf_str(lineno) & ": flow needs a name");
        else
          flow(1 to lens(1)) := toks(1)(1 to lens(1));
          flow_n := lens(1);
          tbf_test(flow(1 to flow_n));
          tbf_evt_clear;
          tbf_blob_clear;
          tbf_ep_clear_all;
          tbf_ep_done(ep_done);
          tbf_mon_reset;
          step_i := 0;
          t_start := now;
        end if;
      elsif lens(0) = 4 and cmd(1 to 4) = "step" then
        if ntok < 2 then
          tbf_fail("script line " & tbf_str(lineno) & ": step needs a name");
        else
          step_i := step_i + 1;
          tbf_evt_post("rig", "step", step_i);
          p_line("TBF STEP " & tbf_str(step_i) & " " & f_slice(toks, lens, 1) & " t_ns=" & tbf_str(now));
        end if;
      elsif lens(0) = 3 and cmd(1 to 3) = "cmd" then
        if ntok < 3 then
          tbf_fail("script line " & tbf_str(lineno) & ": cmd needs ep and op");
        else
          p_join(toks, lens, ntok, 2, joined, jlen);
          tbf_ep_cmd(f_slice(toks, lens, 1), joined(1 to jlen));
          tbf_ep_kick(ep_kick);
        end if;
      elsif lens(0) = 3 and cmd(1 to 3) = "run" then
        if ntok < 2 then
          tbf_fail("script line " & tbf_str(lineno) & ": run needs ns");
        elsif lens(1) = 0 then
          tbf_fail("script line " & tbf_str(lineno) & ": bad time");
        else
          tv := tbf_parse_time_str(f_slice(toks, lens, 1));
          wait for tv;
        end if;
      elsif lens(0) = 4 and cmd(1 to 4) = "wait" then
        if ntok < 3 then
          tbf_fail("script line " & tbf_str(lineno) & ": wait needs target and timeout");
        elsif lens(2) = 0 then
          tbf_fail("script line " & tbf_str(lineno) & ": bad time");
        else
          tv := tbf_parse_time_str(f_slice(toks, lens, 2));
          if lens(1) = 3 and toks(1)(1 to 3) = "all" then
            tbf_ep_wait_all_idle(tv);
          else
            tbf_ep_wait_idle(f_slice(toks, lens, 1), tv);
          end if;
        end if;
      elsif lens(0) = 3 and cmd(1 to 3) = "arm" then
        if ntok < 2 then
          tbf_fail("script line " & tbf_str(lineno) & ": arm needs a monitor");
        else
          tbf_mon_arm(f_slice(toks, lens, 1));
        end if;
      elsif lens(0) = 6 and cmd(1 to 6) = "disarm" then
        if ntok < 2 then
          tbf_fail("script line " & tbf_str(lineno) & ": disarm needs a monitor");
        else
          tbf_mon_disarm(f_slice(toks, lens, 1));
        end if;
      elsif lens(0) = 10 and cmd(1 to 10) = "expect_seq" then
        if ntok < 2 then
          tbf_fail("script line " & tbf_str(lineno) & ": expect_seq needs a list");
        elsif ntok >= 3 then
          if lens(2) = 0 then
            tbf_fail("script line " & tbf_str(lineno) & ": bad time");
          else
            tv := tbf_parse_time_str(f_slice(toks, lens, 2));
            tbf_evt_expect_seq(f_slice(toks, lens, 1), tv);
          end if;
        else
          tbf_evt_expect_seq(f_slice(toks, lens, 1));
        end if;
      elsif lens(0) = 7 and cmd(1 to 7) = "endflow" then
        fails := tbf_failures;
        if fails = 0 then
          result := "PASS";
        else
          result := "FAIL";
        end if;
        p_line("TBF FLOW " & flow(1 to flow_n) & " RESULT=" & result
          & " fails=" & tbf_str(fails)
          & " t_start_ns=" & tbf_str(t_start)
          & " t_end_ns=" & tbf_str(now));
        tbf_evt_dump;
        tbf_evt_flush;
      elsif lens(0) = 4 and cmd(1 to 4) = "blob" then
        if ntok < 3 then
          tbf_fail("script line " & tbf_str(lineno) & ": blob needs an op and arguments");
        elsif lens(1) = 4 and toks(1)(1 to 4) = "load" then
          if ntok < 4 then
            tbf_fail("script line " & tbf_str(lineno) & ": blob load needs id and path");
          else
            tbf_blob_load_at(f_nat(f_slice(toks, lens, 2), lineno), f_slice(toks, lens, 3));
          end if;
        elsif lens(1) = 4 and toks(1)(1 to 4) = "save" then
          if ntok < 4 then
            tbf_fail("script line " & tbf_str(lineno) & ": blob save needs id and path");
          else
            tbf_blob_save(f_nat(f_slice(toks, lens, 2), lineno), f_slice(toks, lens, 3));
          end if;
        else
          tbf_fail("script line " & tbf_str(lineno) & ": unknown blob op");
        end if;
      elsif lens(0) = 10 and cmd(1 to 10) = "checkpoint" then
        if ntok < 2 then
          tbf_fail("script line " & tbf_str(lineno) & ": checkpoint needs a tag");
        else
          tbf_hal_checkpoint(f_slice(toks, lens, 1), nsv);
          if nsv < 0 then
            tbf_fail("script line " & tbf_str(lineno) & ": checkpoint failed");
          elsif ntok >= 3 then
            tbf_rig_run(f_slice(toks, lens, 2) & "/flow-" & tbf_str(nsv) & ".script", ep_kick, ep_done);
          end if;
        end if;
      elsif lens(0) = 7 and cmd(1 to 7) = "capture" then
        p_line("TBF CAPTURE failures=" & tbf_str(tbf_failures)
          & " t_ns=" & tbf_str(now)
          & " flow=" & flow(1 to flow_n));
        if ntok >= 2 then
          file_open(capst, capf, f_slice(toks, lens, 1), write_mode);
          if capst /= open_ok then
            tbf_fail("script line " & tbf_str(lineno) & ": cannot write capture file");
          else
            write(capl, string'("failures="));
            write(capl, tbf_failures);
            write(capl, string'(" t_ns="));
            write(capl, now);
            write(capl, string'(" flow="));
            write(capl, flow(1 to flow_n));
            writeline(capf, capl);
            file_close(capf);
          end if;
        end if;
      elsif lens(0) = 7 and cmd(1 to 7) = "py_hook" then
        if ntok < 2 then
          tbf_fail("script line " & tbf_str(lineno) & ": py_hook needs a name");
        else
          p_join(toks, lens, ntok, 1, joined, jlen);
          p_line("TBF PY_HOOK " & joined(1 to jlen));
        end if;
      elsif lens(0) = 4 and cmd(1 to 4) = "quit" then
        exit;
      elsif lens(0) = 2 and cmd(1 to 2) = "if" then
        if ntok < 3 then
          tbf_fail("script line " & tbf_str(lineno) & ": if needs a predicate and a command");
        else
          -- Predicates: pass (no failures yet), fail (at least one).
          if (lens(1) = 4 and toks(1)(1 to 4) = "pass" and tbf_failures = 0)
            or (lens(1) = 4 and toks(1)(1 to 4) = "fail" and tbf_failures > 0)
          then
            -- Shift off "if <pred>" and re-tokenize as a new command by
            -- rewriting the buffer and jumping through a second dispatch
            -- via a small inner loop (one iteration).
            for t in 0 to ntok - 3 loop
              toks(t) := toks(t + 2);
              lens(t) := lens(t + 2);
            end loop;
            ntok := ntok - 2;
            -- Fall through is not possible; handle the common stream cmds here.
            cmd(1 to lens(0)) := toks(0)(1 to lens(0));
            if lens(0) = 7 and cmd(1 to 7) = "capture" then
              p_line("TBF CAPTURE failures=" & tbf_str(tbf_failures)
                & " t_ns=" & tbf_str(now)
                & " flow=" & flow(1 to flow_n));
              if ntok >= 2 then
                file_open(capst, capf, f_slice(toks, lens, 1), write_mode);
                if capst /= open_ok then
                  tbf_fail("script line " & tbf_str(lineno) & ": cannot write capture file");
                else
                  write(capl, string'("failures="));
                  write(capl, tbf_failures);
                  write(capl, string'(" t_ns="));
                  write(capl, now);
                  write(capl, string'(" flow="));
                  write(capl, flow(1 to flow_n));
                  writeline(capf, capl);
                  file_close(capf);
                end if;
              end if;
            elsif lens(0) = 7 and cmd(1 to 7) = "py_hook" then
              if ntok < 2 then
                tbf_fail("script line " & tbf_str(lineno) & ": py_hook needs a name");
              else
                p_join(toks, lens, ntok, 1, joined, jlen);
                p_line("TBF PY_HOOK " & joined(1 to jlen));
              end if;
            elsif lens(0) = 4 and cmd(1 to 4) = "quit" then
              exit;
            else
              tbf_fail("script line " & tbf_str(lineno) & ": if can wrap capture, py_hook, or quit");
            end if;
          end if;
        end if;
      else
        tbf_fail("script line " & tbf_str(lineno) & ": unknown command");
      end if;
    end loop;
    file_close(f);
  end procedure tbf_rig_run;

end package body tbf_rig_pkg;
