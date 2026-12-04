--------------------------------------------------------------------------------
-- tbf_py_state_pkg.vhd
-- Protected configuration and counters for the Python co-sim channel.
-- The shared variable lives in tbf_py_pkg, analysed after this body.
-- NVC rejects a protected object in the same package specification
-- (IEEE 1076-2008 14.4.2: the body must already be elaborated).
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

package tbf_py_state_pkg is

  type t_py_state is protected
    procedure configure(
      mode       : string;
      req        : string;
      rsp        : string;
      poll_limit : integer
    );
    impure function ready return boolean;
    procedure set_ready(v : boolean);
    impure function mode return string;
    impure function req_path return string;
    impure function rsp_path return string;
    impure function poll_limit return integer;
    -- Next request sequence number, starting at 1.
    impure function take_seq return integer;
    procedure set_error(s : string);
    impure function last_error return string;
    procedure set_ok(v : boolean);
    impure function ok return boolean;
    procedure add_call;
    impure function calls return natural;
    -- Scratch used while a reply token is decoded. Not part of the call API.
    procedure slv_reset;
    procedure slv_ok(v : std_logic_vector);
    procedure slv_err(msg : string);
    impure function slv_bad return boolean;
    impure function slv_len return integer;
    impure function slv_bits return std_logic_vector;
    impure function slv_why return string;
    procedure set_str_ok(v : boolean);
    impure function str_ok return boolean;
  end protected t_py_state;

end package tbf_py_state_pkg;

package body tbf_py_state_pkg is

  type t_py_state is protected body

    type t_str is access string;
    type t_slv_acc is access std_logic_vector;

    variable v_mode  : t_str := null;
    variable v_req   : t_str := null;
    variable v_rsp   : t_str := null;
    variable v_err   : t_str := null;
    variable v_poll  : integer := 2000000;
    variable v_seq   : integer := 1;
    variable v_ready : boolean := false;
    variable v_ok    : boolean := true;
    variable v_calls : natural := 0;
    variable v_slv     : t_slv_acc := null;
    variable v_slv_bad : boolean := true;
    variable v_note    : t_str := null;
    variable v_str_ok  : boolean := true;

    procedure p_free(variable p : inout t_str) is
    begin
      if p /= null then
        deallocate(p);
        p := null;
      end if;
    end procedure p_free;

    procedure p_set(variable p : inout t_str; s : string) is
    begin
      p_free(p);
      if s'length > 0 then
        p := new string'(s);
      end if;
    end procedure p_set;

    procedure configure(
      mode       : string;
      req        : string;
      rsp        : string;
      poll_limit : integer
    ) is
    begin
      p_set(v_mode, mode);
      p_set(v_req, req);
      p_set(v_rsp, rsp);
      v_poll := poll_limit;
      v_seq := 1;
      v_ready := false;
      v_ok := true;
      v_calls := 0;
      p_free(v_err);
    end procedure configure;

    impure function ready return boolean is
    begin
      return v_ready;
    end function ready;

    procedure set_ready(v : boolean) is
    begin
      v_ready := v;
    end procedure set_ready;

    impure function mode return string is
      variable empty : string(1 to 0);
    begin
      if v_mode = null then
        return empty;
      end if;
      return v_mode.all;
    end function mode;

    impure function req_path return string is
      variable empty : string(1 to 0);
    begin
      if v_req = null then
        return empty;
      end if;
      return v_req.all;
    end function req_path;

    impure function rsp_path return string is
      variable empty : string(1 to 0);
    begin
      if v_rsp = null then
        return empty;
      end if;
      return v_rsp.all;
    end function rsp_path;

    impure function poll_limit return integer is
    begin
      return v_poll;
    end function poll_limit;

    impure function take_seq return integer is
      variable n : integer;
    begin
      n := v_seq;
      v_seq := v_seq + 1;
      return n;
    end function take_seq;

    procedure set_error(s : string) is
    begin
      p_set(v_err, s);
    end procedure set_error;

    impure function last_error return string is
      variable empty : string(1 to 0);
    begin
      if v_err = null then
        return empty;
      end if;
      return v_err.all;
    end function last_error;

    procedure set_ok(v : boolean) is
    begin
      v_ok := v;
    end procedure set_ok;

    impure function ok return boolean is
    begin
      return v_ok;
    end function ok;

    procedure add_call is
    begin
      v_calls := v_calls + 1;
    end procedure add_call;

    impure function calls return natural is
    begin
      return v_calls;
    end function calls;

    procedure slv_reset is
    begin
      v_slv_bad := true;
      p_free(v_note);
      if v_slv /= null then
        deallocate(v_slv);
        v_slv := null;
      end if;
    end procedure slv_reset;

    procedure slv_ok(v : std_logic_vector) is
    begin
      if v_slv /= null then
        deallocate(v_slv);
        v_slv := null;
      end if;
      v_slv := new std_logic_vector'(v);
      v_slv_bad := false;
    end procedure slv_ok;

    procedure slv_err(msg : string) is
    begin
      v_slv_bad := true;
      p_set(v_note, msg);
    end procedure slv_err;

    impure function slv_bad return boolean is
    begin
      return v_slv_bad;
    end function slv_bad;

    impure function slv_len return integer is
    begin
      if v_slv = null then
        return 0;
      end if;
      return v_slv.all'length;
    end function slv_len;

    impure function slv_bits return std_logic_vector is
      variable empty : std_logic_vector(0 downto 1);
    begin
      if v_slv = null then
        return empty;
      end if;
      return v_slv.all;
    end function slv_bits;

    impure function slv_why return string is
      variable empty : string(1 to 0);
    begin
      if v_note = null then
        return empty;
      end if;
      return v_note.all;
    end function slv_why;

    procedure set_str_ok(v : boolean) is
    begin
      v_str_ok := v;
    end procedure set_str_ok;

    impure function str_ok return boolean is
    begin
      return v_str_ok;
    end function str_ok;

  end protected body t_py_state;

end package body tbf_py_state_pkg;
