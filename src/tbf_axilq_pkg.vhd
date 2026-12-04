--------------------------------------------------------------------------------
-- tbf_axilq_pkg.vhd
-- Single AXI4-Lite master owner for multi-task testbenches (library tbf).
-- Tasks and the main process enqueue; one dedicated process serves the pins:
--   p_AXIL : process begin tbf_axil_serve(w_Clk, axil_m2s, axil_s2m); end process;
-- Follows R4/R5 cross-simulator determinism rules (strictly-later submit/done
-- visibility, deterministic (submit_time, submitter_id, seq) ordering, and
-- task-context restoration across waits).
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_pkg.all;
use work.tbf_axil_pkg.all;

package tbf_axilq_ctrl_pkg is

  type t_tbf_axilq is protected
    procedure submit (
      p_write    : boolean;
      p_addr     : natural;
      p_wdata    : std_logic_vector(31 downto 0);
      p_wstrb    : std_logic_vector(3 downto 0);
      p_prot     : std_logic_vector(2 downto 0);
      p_timeout  : natural;
      p_sid      : natural;
      p_sname    : string;
      p_t        : time;
      p_txn      : out natural
    );
    procedure take (
      p_t        : time;
      p_txn      : out natural;
      p_write    : out boolean;
      p_addr     : out natural;
      p_wdata    : out std_logic_vector(31 downto 0);
      p_wstrb    : out std_logic_vector(3 downto 0);
      p_prot     : out std_logic_vector(2 downto 0);
      p_timeout  : out natural;
      p_sid      : out natural
    );
    procedure complete (
      p_txn      : natural;
      p_rdata    : std_logic_vector(31 downto 0);
      p_resp     : std_logic_vector(1 downto 0);
      p_ok       : boolean;
      p_t        : time
    );
    impure function is_done (p_txn : natural; p_t : time) return boolean;
    impure function rdata (p_txn : natural) return std_logic_vector;
    impure function resp (p_txn : natural) return std_logic_vector;
    impure function ok (p_txn : natural) return boolean;
    impure function submitter_id (p_txn : natural) return natural;
    impure function submitter_name (p_txn : natural) return string;
    impure function pending return natural;
    impure function total_served return natural;
    impure function idle (p_t : time) return boolean;
  end protected t_tbf_axilq;

end package tbf_axilq_ctrl_pkg;

package body tbf_axilq_ctrl_pkg is

  type t_tbf_axilq is protected body

    type t_slv32_arr is array (natural range <>) of std_logic_vector(31 downto 0);
    type t_slv32_acc is access t_slv32_arr;
    type t_slv4_arr  is array (natural range <>) of std_logic_vector(3 downto 0);
    type t_slv4_acc  is access t_slv4_arr;
    type t_slv3_arr  is array (natural range <>) of std_logic_vector(2 downto 0);
    type t_slv3_acc  is access t_slv3_arr;
    type t_slv2_arr  is array (natural range <>) of std_logic_vector(1 downto 0);
    type t_slv2_acc  is access t_slv2_arr;
    type t_nat_arr   is array (natural range <>) of natural;
    type t_nat_acc   is access t_nat_arr;
    type t_bool_arr  is array (natural range <>) of boolean;
    type t_bool_acc  is access t_bool_arr;
    type t_time_arr  is array (natural range <>) of time;
    type t_time_acc  is access t_time_arr;
    type t_str       is access string;
    type t_str_arr   is array (natural range <>) of t_str;
    type t_str_acc   is access t_str_arr;

    variable v_cap     : natural := 0;
    variable v_next    : natural := 1;
    variable v_open    : natural := 0;
    variable v_served  : natural := 0;
    variable v_last    : time := time'low;
    variable v_seq_cap : natural := 0;

    variable v_write  : t_bool_acc  := null;
    variable v_addr   : t_nat_acc   := null;
    variable v_wdata  : t_slv32_acc := null;
    variable v_wstrb  : t_slv4_acc  := null;
    variable v_prot   : t_slv3_acc  := null;
    variable v_tout   : t_nat_acc   := null;
    variable v_sid    : t_nat_acc   := null;
    variable v_seq    : t_nat_acc   := null;
    variable v_sub_t  : t_time_acc  := null;
    variable v_taken  : t_bool_acc  := null;
    variable v_done   : t_bool_acc  := null;
    variable v_done_t : t_time_acc  := null;
    variable v_rdata  : t_slv32_acc := null;
    variable v_resp   : t_slv2_acc  := null;
    variable v_ok     : t_bool_acc  := null;
    variable v_name   : t_str_acc   := null;
    variable v_sse    : t_nat_acc   := null;

    function f_img (n : integer) return string is
      constant raw : string := integer'image(n);
    begin
      if raw'length > 0 and raw(raw'left) = ' ' then
        return raw(raw'left + 1 to raw'right);
      end if;
      return raw;
    end function f_img;

    procedure p_check (p_txn : natural) is
    begin
      assert p_txn >= 1 and p_txn < v_next
        report "tbf_axilq: invalid txn " & f_img(p_txn)
        severity failure;
    end procedure p_check;

    procedure p_grow is
      variable ncap    : natural;
      variable nw      : t_bool_acc;
      variable na      : t_nat_acc;
      variable nwd     : t_slv32_acc;
      variable nws     : t_slv4_acc;
      variable np      : t_slv3_acc;
      variable nt      : t_nat_acc;
      variable nsi     : t_nat_acc;
      variable nsq     : t_nat_acc;
      variable nst     : t_time_acc;
      variable ntk     : t_bool_acc;
      variable ndn     : t_bool_acc;
      variable ndt     : t_time_acc;
      variable nrd     : t_slv32_acc;
      variable nrp     : t_slv2_acc;
      variable nok     : t_bool_acc;
      variable nnm     : t_str_acc;
    begin
      if v_next <= v_cap then
        return;
      end if;
      if v_cap = 0 then
        ncap := 32;
      else
        ncap := v_cap * 2;
      end if;
      nw  := new t_bool_arr(0 to ncap);
      na  := new t_nat_arr(0 to ncap);
      nwd := new t_slv32_arr(0 to ncap);
      nws := new t_slv4_arr(0 to ncap);
      np  := new t_slv3_arr(0 to ncap);
      nt  := new t_nat_arr(0 to ncap);
      nsi := new t_nat_arr(0 to ncap);
      nsq := new t_nat_arr(0 to ncap);
      nst := new t_time_arr(0 to ncap);
      ntk := new t_bool_arr(0 to ncap);
      ndn := new t_bool_arr(0 to ncap);
      ndt := new t_time_arr(0 to ncap);
      nrd := new t_slv32_arr(0 to ncap);
      nrp := new t_slv2_arr(0 to ncap);
      nok := new t_bool_arr(0 to ncap);
      nnm := new t_str_arr(0 to ncap);
      for i in 0 to ncap loop
        nw(i)  := false;
        na(i)  := 0;
        nwd(i) := (others => '0');
        nws(i) := "0000";
        np(i)  := "000";
        nt(i)  := 0;
        nsi(i) := 0;
        nsq(i) := 0;
        nst(i) := time'high;
        ntk(i) := false;
        ndn(i) := false;
        ndt(i) := time'high;
        nrd(i) := (others => '0');
        nrp(i) := "00";
        nok(i) := false;
        nnm(i) := null;
      end loop;
      if v_cap > 0 then
        for i in 0 to v_cap loop
          nw(i)  := v_write(i);
          na(i)  := v_addr(i);
          nwd(i) := v_wdata(i);
          nws(i) := v_wstrb(i);
          np(i)  := v_prot(i);
          nt(i)  := v_tout(i);
          nsi(i) := v_sid(i);
          nsq(i) := v_seq(i);
          nst(i) := v_sub_t(i);
          ntk(i) := v_taken(i);
          ndn(i) := v_done(i);
          ndt(i) := v_done_t(i);
          nrd(i) := v_rdata(i);
          nrp(i) := v_resp(i);
          nok(i) := v_ok(i);
          nnm(i) := v_name(i);
          v_name(i) := null;
        end loop;
        deallocate(v_write);
        deallocate(v_addr);
        deallocate(v_wdata);
        deallocate(v_wstrb);
        deallocate(v_prot);
        deallocate(v_tout);
        deallocate(v_sid);
        deallocate(v_seq);
        deallocate(v_sub_t);
        deallocate(v_taken);
        deallocate(v_done);
        deallocate(v_done_t);
        deallocate(v_rdata);
        deallocate(v_resp);
        deallocate(v_ok);
        deallocate(v_name);
      end if;
      v_write  := nw;
      v_addr   := na;
      v_wdata  := nwd;
      v_wstrb  := nws;
      v_prot   := np;
      v_tout   := nt;
      v_sid    := nsi;
      v_seq    := nsq;
      v_sub_t  := nst;
      v_taken  := ntk;
      v_done   := ndn;
      v_done_t := ndt;
      v_rdata  := nrd;
      v_resp   := nrp;
      v_ok     := nok;
      v_name   := nnm;
      v_cap    := ncap;
    end procedure p_grow;

    procedure p_next_seq (p_sid : natural; variable p_s : out natural) is
      variable ncap : natural;
      variable ns   : t_nat_acc;
    begin
      if v_sse = null or p_sid > v_seq_cap then
        ncap := 16;
        while ncap <= p_sid loop
          ncap := ncap * 2;
        end loop;
        ns := new t_nat_arr(0 to ncap);
        for i in 0 to ncap loop
          ns(i) := 0;
        end loop;
        if v_sse /= null then
          for i in 0 to v_seq_cap loop
            ns(i) := v_sse(i);
          end loop;
          deallocate(v_sse);
        end if;
        v_sse := ns;
        v_seq_cap := ncap;
      end if;
      v_sse(p_sid) := v_sse(p_sid) + 1;
      p_s := v_sse(p_sid);
    end procedure p_next_seq;

    procedure submit (
      p_write    : boolean;
      p_addr     : natural;
      p_wdata    : std_logic_vector(31 downto 0);
      p_wstrb    : std_logic_vector(3 downto 0);
      p_prot     : std_logic_vector(2 downto 0);
      p_timeout  : natural;
      p_sid      : natural;
      p_sname    : string;
      p_t        : time;
      p_txn      : out natural
    ) is
      variable id  : natural;
      variable seq : natural;
    begin
      p_grow;
      id := v_next;
      v_next := v_next + 1;
      p_next_seq(p_sid, seq);
      v_write(id)  := p_write;
      v_addr(id)   := p_addr;
      v_wdata(id)  := p_wdata;
      v_wstrb(id)  := p_wstrb;
      v_prot(id)   := p_prot;
      v_tout(id)   := p_timeout;
      v_sid(id)    := p_sid;
      v_seq(id)    := seq;
      v_sub_t(id)  := p_t;
      v_taken(id)  := false;
      v_done(id)   := false;
      v_done_t(id) := time'high;
      v_rdata(id)  := (others => '0');
      v_resp(id)   := "00";
      v_ok(id)     := false;
      v_name(id)   := new string'(p_sname);
      v_open       := v_open + 1;
      p_txn        := id;
    end procedure submit;

    procedure take (
      p_t        : time;
      p_txn      : out natural;
      p_write    : out boolean;
      p_addr     : out natural;
      p_wdata    : out std_logic_vector(31 downto 0);
      p_wstrb    : out std_logic_vector(3 downto 0);
      p_prot     : out std_logic_vector(2 downto 0);
      p_timeout  : out natural;
      p_sid      : out natural
    ) is
      variable best : natural := 0;
    begin
      p_txn := 0;
      p_write := false;
      p_addr := 0;
      p_wdata := (others => '0');
      p_wstrb := "0000";
      p_prot := "000";
      p_timeout := 0;
      p_sid := 0;
      if v_open = 0 then
        return;
      end if;
      for i in 1 to v_next - 1 loop
        if not v_taken(i) and v_sub_t(i) < p_t then
          if best = 0 then
            best := i;
          elsif v_sub_t(i) < v_sub_t(best) then
            best := i;
          elsif v_sub_t(i) = v_sub_t(best) and v_sid(i) < v_sid(best) then
            best := i;
          elsif v_sub_t(i) = v_sub_t(best) and v_sid(i) = v_sid(best)
                and v_seq(i) < v_seq(best) then
            best := i;
          end if;
        end if;
      end loop;
      if best = 0 then
        return;
      end if;
      v_taken(best) := true;
      p_txn     := best;
      p_write   := v_write(best);
      p_addr    := v_addr(best);
      p_wdata   := v_wdata(best);
      p_wstrb   := v_wstrb(best);
      p_prot    := v_prot(best);
      p_timeout := v_tout(best);
      p_sid     := v_sid(best);
    end procedure take;

    procedure complete (
      p_txn      : natural;
      p_rdata    : std_logic_vector(31 downto 0);
      p_resp     : std_logic_vector(1 downto 0);
      p_ok       : boolean;
      p_t        : time
    ) is
    begin
      p_check(p_txn);
      v_rdata(p_txn)  := p_rdata;
      v_resp(p_txn)   := p_resp;
      v_ok(p_txn)     := p_ok;
      v_done(p_txn)   := true;
      v_done_t(p_txn) := p_t;
      if v_open > 0 then
        v_open := v_open - 1;
      end if;
      v_served := v_served + 1;
      v_last   := p_t;
    end procedure complete;

    impure function is_done (p_txn : natural; p_t : time) return boolean is
    begin
      p_check(p_txn);
      return v_done(p_txn) and v_done_t(p_txn) < p_t;
    end function is_done;

    impure function rdata (p_txn : natural) return std_logic_vector is
    begin
      p_check(p_txn);
      return v_rdata(p_txn);
    end function rdata;

    impure function resp (p_txn : natural) return std_logic_vector is
    begin
      p_check(p_txn);
      return v_resp(p_txn);
    end function resp;

    impure function ok (p_txn : natural) return boolean is
    begin
      p_check(p_txn);
      return v_ok(p_txn);
    end function ok;

    impure function submitter_id (p_txn : natural) return natural is
    begin
      p_check(p_txn);
      return v_sid(p_txn);
    end function submitter_id;

    impure function submitter_name (p_txn : natural) return string is
      impure function f_copy_nm return string is
        constant c_N : natural := v_name(p_txn).all'length;
        variable r   : string(1 to c_N);
      begin
        r := v_name(p_txn).all;
        return r;
      end function f_copy_nm;
    begin
      p_check(p_txn);
      if v_name(p_txn) = null or v_name(p_txn).all'length = 0 then
        return "";
      end if;
      return f_copy_nm;
    end function submitter_name;

    impure function pending return natural is
    begin
      return v_open;
    end function pending;

    impure function total_served return natural is
    begin
      return v_served;
    end function total_served;

    impure function idle (p_t : time) return boolean is
    begin
      return v_open = 0 and v_last < p_t;
    end function idle;

  end protected body t_tbf_axilq;

end package body tbf_axilq_ctrl_pkg;

--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_pkg.all;
use work.tbf_axil_pkg.all;
use work.tbf_axilq_ctrl_pkg.all;

package tbf_axilq_pkg is

  shared variable tbf_axilq : t_tbf_axilq;

  procedure tbf_axil_serve (
    signal clk : in  std_logic;
    signal m2s : out t_tbf_axil_m2s;
    signal s2m : in  t_tbf_axil_s2m
  );

  procedure tbf_axilq_post_write (
    addr          : natural;
    data          : std_logic_vector(31 downto 0);
    variable txn  : out natural;
    timeout       : natural := 64;
    wstrb         : std_logic_vector(3 downto 0) := "1111";
    prot          : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_axilq_post_write (
    addr          : natural;
    data          : natural;
    variable txn  : out natural;
    timeout       : natural := 64;
    wstrb         : std_logic_vector(3 downto 0) := "1111";
    prot          : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_axilq_post_read (
    addr          : natural;
    variable txn  : out natural;
    timeout       : natural := 64;
    prot          : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_axilq_wait (
    signal clk : in std_logic;
    txn        : natural;
    timeout    : time := 1 ms
  );

  procedure tbf_axilq_idle (
    signal clk : in std_logic;
    timeout    : time := 1 ms
  );

  procedure tbf_axilq_write (
    signal clk : in std_logic;
    addr       : natural;
    data       : std_logic_vector(31 downto 0);
    timeout    : natural := 64;
    wstrb      : std_logic_vector(3 downto 0) := "1111";
    exp_resp   : std_logic_vector(1 downto 0) := c_axil_resp_okay
  );

  procedure tbf_axilq_write (
    signal clk : in std_logic;
    addr       : natural;
    data       : natural;
    timeout    : natural := 64;
    wstrb      : std_logic_vector(3 downto 0) := "1111";
    exp_resp   : std_logic_vector(1 downto 0) := c_axil_resp_okay
  );

  procedure tbf_axilq_read (
    signal clk    : in  std_logic;
    addr          : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout       : natural := 64;
    exp_resp      : std_logic_vector(1 downto 0) := c_axil_resp_okay
  );

  procedure tbf_axilq_expect (
    signal clk : in std_logic;
    addr       : natural;
    expected   : std_logic_vector(31 downto 0);
    mask       : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what       : string := "";
    timeout    : natural := 64
  );

  procedure tbf_axilq_expect (
    signal clk : in std_logic;
    addr       : natural;
    expected   : natural;
    mask       : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what       : string := "";
    timeout    : natural := 64
  );

  impure function tbf_axilq_pending return natural;
  impure function tbf_axilq_served return natural;

end package tbf_axilq_pkg;

package body tbf_axilq_pkg is

  function f_hex8 (n : natural) return string is
    constant c_Hex : string := "0123456789ABCDEF";
    variable v : natural := n;
    variable s : string(1 to 8);
  begin
    for i in 8 downto 1 loop
      s(i) := c_Hex((v mod 16) + 1);
      v := v / 16;
    end loop;
    return s;
  end function f_hex8;

  function f_what (addr : natural; what : string) return string is
  begin
    if what'length = 0 then
      return "axilq[0x" & f_hex8(addr) & "]";
    end if;
    return what;
  end function f_what;

  procedure p_edge_keep_task (signal clk : in std_logic) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    wait until rising_edge(clk);
    if saved = null then
      tbf_ctrl.set_task(id, "");
    else
      tbf_ctrl.set_task(id, saved.all);
      deallocate(saved);
    end if;
  end procedure p_edge_keep_task;

  procedure tbf_axil_serve (
    signal clk : in  std_logic;
    signal m2s : out t_tbf_axil_m2s;
    signal s2m : in  t_tbf_axil_s2m
  ) is
    variable v_txn     : natural;
    variable v_write   : boolean;
    variable v_addr    : natural;
    variable v_wdata   : std_logic_vector(31 downto 0);
    variable v_wstrb   : std_logic_vector(3 downto 0);
    variable v_prot    : std_logic_vector(2 downto 0);
    variable v_timeout : natural;
    variable v_sid     : natural;
    variable v_rdata   : std_logic_vector(31 downto 0);
    variable v_resp    : std_logic_vector(1 downto 0);
    variable v_ok      : boolean;
  begin
    m2s <= c_tbf_axil_idle;
    loop
      tbf_axilq.take(now, v_txn, v_write, v_addr, v_wdata, v_wstrb, v_prot, v_timeout, v_sid);
      if v_txn = 0 then
        wait until rising_edge(clk);
      else
        if v_write then
          v_rdata := (others => '0');
          tbf_axil_txn_write(clk, m2s, s2m, v_addr, v_wdata, v_wstrb, v_prot, v_timeout, false, v_resp, v_ok);
        else
          tbf_axil_txn_read(clk, m2s, s2m, v_addr, v_prot, v_timeout, false, v_rdata, v_resp, v_ok);
        end if;
        tbf_axilq.complete(v_txn, v_rdata, v_resp, v_ok, now);
        if not v_ok then
          tbf_ctrl.set_task(tbf_axilq.submitter_id(v_txn), tbf_axilq.submitter_name(v_txn));
          if v_write then
            tbf_fail("axil write timeout at addr 0x" & f_hex8(v_addr));
          else
            tbf_fail("axil read timeout at addr 0x" & f_hex8(v_addr));
          end if;
          tbf_task_none;
        end if;
      end if;
    end loop;
  end procedure tbf_axil_serve;

  procedure tbf_axilq_post_write (
    addr          : natural;
    data          : std_logic_vector(31 downto 0);
    variable txn  : out natural;
    timeout       : natural := 64;
    wstrb         : std_logic_vector(3 downto 0) := "1111";
    prot          : std_logic_vector(2 downto 0) := "000"
  ) is
  begin
    tbf_axilq.submit(
      true, addr, data, wstrb, prot, timeout,
      tbf_ctrl.cur_task_id, tbf_ctrl.cur_task, now, txn
    );
  end procedure tbf_axilq_post_write;

  procedure tbf_axilq_post_write (
    addr          : natural;
    data          : natural;
    variable txn  : out natural;
    timeout       : natural := 64;
    wstrb         : std_logic_vector(3 downto 0) := "1111";
    prot          : std_logic_vector(2 downto 0) := "000"
  ) is
  begin
    tbf_axilq_post_write(addr, std_logic_vector(to_unsigned(data, 32)), txn, timeout, wstrb, prot);
  end procedure tbf_axilq_post_write;

  procedure tbf_axilq_post_read (
    addr          : natural;
    variable txn  : out natural;
    timeout       : natural := 64;
    prot          : std_logic_vector(2 downto 0) := "000"
  ) is
  begin
    tbf_axilq.submit(
      false, addr, (others => '0'), "0000", prot, timeout,
      tbf_ctrl.cur_task_id, tbf_ctrl.cur_task, now, txn
    );
  end procedure tbf_axilq_post_read;

  procedure tbf_axilq_wait (
    signal clk : in std_logic;
    txn        : natural;
    timeout    : time := 1 ms
  ) is
    variable t0 : time := now;
  begin
    loop
      exit when tbf_axilq.is_done(txn, now);
      if now - t0 >= timeout then
        tbf_fail("tbf_axilq_wait timeout");
        return;
      end if;
      p_edge_keep_task(clk);
    end loop;
  end procedure tbf_axilq_wait;

  procedure tbf_axilq_idle (
    signal clk : in std_logic;
    timeout    : time := 1 ms
  ) is
    variable t0 : time := now;
  begin
    loop
      exit when tbf_axilq.idle(now);
      if now - t0 >= timeout then
        tbf_fail("tbf_axilq_idle timeout");
        return;
      end if;
      p_edge_keep_task(clk);
    end loop;
  end procedure tbf_axilq_idle;

  procedure tbf_axilq_write (
    signal clk : in std_logic;
    addr       : natural;
    data       : std_logic_vector(31 downto 0);
    timeout    : natural := 64;
    wstrb      : std_logic_vector(3 downto 0) := "1111";
    exp_resp   : std_logic_vector(1 downto 0) := c_axil_resp_okay
  ) is
    variable txn : natural;
  begin
    tbf_axilq_post_write(addr, data, txn, timeout, wstrb);
    tbf_axilq_wait(clk, txn);
    if tbf_axilq.ok(txn) and tbf_axilq.resp(txn) /= exp_resp then
      check_eq(tbf_axilq.resp(txn), exp_resp, f_what(addr, "") & ".bresp");
    end if;
  end procedure tbf_axilq_write;

  procedure tbf_axilq_write (
    signal clk : in std_logic;
    addr       : natural;
    data       : natural;
    timeout    : natural := 64;
    wstrb      : std_logic_vector(3 downto 0) := "1111";
    exp_resp   : std_logic_vector(1 downto 0) := c_axil_resp_okay
  ) is
  begin
    tbf_axilq_write(clk, addr, std_logic_vector(to_unsigned(data, 32)), timeout, wstrb, exp_resp);
  end procedure tbf_axilq_write;

  procedure tbf_axilq_read (
    signal clk    : in  std_logic;
    addr          : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout       : natural := 64;
    exp_resp      : std_logic_vector(1 downto 0) := c_axil_resp_okay
  ) is
    variable txn : natural;
  begin
    data := (others => 'X');
    tbf_axilq_post_read(addr, txn, timeout);
    tbf_axilq_wait(clk, txn);
    if tbf_axilq.ok(txn) then
      data := tbf_axilq.rdata(txn);
      if tbf_axilq.resp(txn) /= exp_resp then
        check_eq(tbf_axilq.resp(txn), exp_resp, f_what(addr, "") & ".rresp");
      end if;
    end if;
  end procedure tbf_axilq_read;

  procedure tbf_axilq_expect (
    signal clk : in std_logic;
    addr       : natural;
    expected   : std_logic_vector(31 downto 0);
    mask       : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what       : string := "";
    timeout    : natural := 64
  ) is
    variable got : std_logic_vector(31 downto 0);
  begin
    tbf_axilq_read(clk, addr, got, timeout);
    check_eq(got and mask, expected and mask, f_what(addr, what));
  end procedure tbf_axilq_expect;

  procedure tbf_axilq_expect (
    signal clk : in std_logic;
    addr       : natural;
    expected   : natural;
    mask       : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what       : string := "";
    timeout    : natural := 64
  ) is
  begin
    tbf_axilq_expect(clk, addr, std_logic_vector(to_unsigned(expected, 32)), mask, what, timeout);
  end procedure tbf_axilq_expect;

  impure function tbf_axilq_pending return natural is
  begin
    return tbf_axilq.pending;
  end function tbf_axilq_pending;

  impure function tbf_axilq_served return natural is
  begin
    return tbf_axilq.total_served;
  end function tbf_axilq_served;

end package body tbf_axilq_pkg;
