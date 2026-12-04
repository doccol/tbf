--------------------------------------------------------------------------------
-- tbf_wbq_pkg.vhd
-- One Wishbone master for many tasks (library tbf).
-- Tasks and the main process only enqueue. One process owns the bus:
--   p_WB : process begin tbf_wb_serve(w_Clk, wb_m2s, wb_s2m); end process;
-- Submitter identity is tbf_ctrl.cur_task_id / cur_task. This package does
-- not use the task pool.
--
-- Visibility (wake order on one edge is not the same on every simulator):
--   R4. A transaction submitted at time T is taken only when now > T.
--       Among eligible rows the owner picks the lowest
--       (submit_time, submitter id, per-submitter sequence).
--       A completion at time T is visible (is_done, tbf_wbq_wait, idle)
--       only when now > T. The result is stored at T.
--       A blocking call therefore costs the ack cycles plus about two edges.
--       Posted calls do not wait, so the owner pipelines them back to back.
--   R5. tbf_wbq_wait and tbf_wbq_idle restore the caller's task context
--       after every wake, including the wake that observes completion.
--       check_eq in the same activation (tbf_wbq_expect) therefore names
--       the caller. An ack timeout attributes the failure to the submitter,
--       then clears the context.
-- Pass time in explicitly. NVC rejects `now` as a default.
-- The protected type lives in tbf_wbq_ctrl_pkg. The shared variable lives
-- in the following package, after that body.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

use work.tbf_wb_pkg.all;

package tbf_wbq_ctrl_pkg is

  type t_tbf_wbq is protected
    procedure submit(
      is_write       : boolean;
      addr           : natural;
      data           : t_tbf_wb_data;
      sel            : std_logic_vector(3 downto 0);
      timeout        : natural;
      submitter_id   : natural;
      submitter_name : string;
      t              : time;
      txn            : out natural
    );
    -- txn 0 when nothing with submit_time < t is waiting.
    -- data is beat 0. The rest is copied with copy_wdata.
    procedure take(
      t              : time;
      txn            : out natural;
      is_write       : out boolean;
      addr           : out natural;
      data           : out std_logic_vector(31 downto 0);
      sel            : out std_logic_vector(3 downto 0);
      blen           : out natural;
      timeout        : out natural;
      submitter_id   : out natural
    );
    procedure copy_wdata(txn : natural; variable dst : out t_tbf_wb_data);
    procedure store_rdata(txn : natural; data : t_tbf_wb_data);
    procedure copy_rdata(txn : natural; variable dst : out t_tbf_wb_data);
    procedure complete(
      txn   : natural;
      rdata : std_logic_vector(31 downto 0);
      ok    : boolean;
      t     : time
    );
    -- True only when the transaction completed at a time strictly before t.
    impure function is_done(txn : natural; t : time) return boolean;
    impure function rdata(txn : natural) return std_logic_vector;
    impure function ok(txn : natural) return boolean;
    impure function submitter_name(txn : natural) return string;
    impure function pending return natural;
    impure function total_served return natural;
    -- pending = 0 and the last completion is strictly before t.
    impure function idle(t : time) return boolean;
  end protected t_tbf_wbq;

end package tbf_wbq_ctrl_pkg;

package body tbf_wbq_ctrl_pkg is

  type t_tbf_wbq is protected body

    type t_slv_arr is array (natural range <>) of std_logic_vector(31 downto 0);
    type t_slv_acc is access t_slv_arr;
    type t_nat_arr is array (natural range <>) of natural;
    type t_nat_acc is access t_nat_arr;
    type t_bool_arr is array (natural range <>) of boolean;
    type t_bool_acc is access t_bool_arr;
    type t_time_arr is array (natural range <>) of time;
    type t_time_acc is access t_time_arr;
    type t_str is access string;
    type t_str_arr is array (natural range <>) of t_str;
    type t_str_acc is access t_str_arr;
    type t_data_acc is access t_tbf_wb_data;
    type t_data_arr is array (natural range <>) of t_data_acc;
    type t_data_aacc is access t_data_arr;
    type t_sel_arr is array (natural range <>) of std_logic_vector(3 downto 0);
    type t_sel_acc is access t_sel_arr;

    variable v_cap     : natural := 0;
    variable v_next    : natural := 1;
    variable v_open    : natural := 0;
    variable v_served  : natural := 0;
    variable v_last    : time := time'low;
    variable v_seq_cap : natural := 0;

    variable v_write  : t_bool_acc := null;
    variable v_addr   : t_nat_acc := null;
    variable v_wdata  : t_slv_acc := null;
    variable v_tout   : t_nat_acc := null;
    variable v_sid    : t_nat_acc := null;
    variable v_seq    : t_nat_acc := null;
    variable v_sub_t  : t_time_acc := null;
    variable v_taken  : t_bool_acc := null;
    variable v_done   : t_bool_acc := null;
    variable v_done_t : t_time_acc := null;
    variable v_rdata  : t_slv_acc := null;
    variable v_ok     : t_bool_acc := null;
    variable v_name   : t_str_acc := null;
    variable v_sel    : t_sel_acc := null;
    variable v_blen   : t_nat_acc := null;
    variable v_words  : t_data_aacc := null;
    variable v_rwords : t_data_aacc := null;
    variable v_sse    : t_nat_acc := null;

    function f_img(n : integer) return string is
      constant raw : string := integer'image(n);
    begin
      if raw'length > 0 and raw(raw'left) = ' ' then
        return raw(raw'left + 1 to raw'right);
      end if;
      return raw;
    end function f_img;

    procedure p_check(txn : natural) is
    begin
      assert txn >= 1 and txn < v_next
        report "tbf_wbq: invalid txn " & f_img(txn)
        severity failure;
    end procedure p_check;

    procedure p_blank(i : natural) is
    begin
      v_write(i) := false;
      v_addr(i) := 0;
      v_wdata(i) := (others => '0');
      v_tout(i) := 0;
      v_sid(i) := 0;
      v_seq(i) := 0;
      v_sub_t(i) := time'high;
      v_taken(i) := false;
      v_done(i) := false;
      v_done_t(i) := time'high;
      v_rdata(i) := (others => '0');
      v_ok(i) := false;
      v_name(i) := null;
      v_sel(i) := "0000";
      v_blen(i) := 0;
      v_words(i) := null;
      v_rwords(i) := null;
    end procedure p_blank;

    procedure p_grow(ncap : natural) is
      variable write2  : t_bool_acc;
      variable addr2   : t_nat_acc;
      variable wdata2  : t_slv_acc;
      variable tout2   : t_nat_acc;
      variable sid2    : t_nat_acc;
      variable seq2    : t_nat_acc;
      variable subt2   : t_time_acc;
      variable taken2  : t_bool_acc;
      variable done2   : t_bool_acc;
      variable donet2  : t_time_acc;
      variable rdata2  : t_slv_acc;
      variable ok2     : t_bool_acc;
      variable name2   : t_str_acc;
      variable sel2    : t_sel_acc;
      variable blen2   : t_nat_acc;
      variable words2  : t_data_aacc;
      variable rwords2 : t_data_aacc;
      variable old_cap : natural;
    begin
      old_cap := v_cap;
      write2 := new t_bool_arr(0 to ncap);
      addr2 := new t_nat_arr(0 to ncap);
      wdata2 := new t_slv_arr(0 to ncap);
      tout2 := new t_nat_arr(0 to ncap);
      sid2 := new t_nat_arr(0 to ncap);
      seq2 := new t_nat_arr(0 to ncap);
      subt2 := new t_time_arr(0 to ncap);
      taken2 := new t_bool_arr(0 to ncap);
      done2 := new t_bool_arr(0 to ncap);
      donet2 := new t_time_arr(0 to ncap);
      rdata2 := new t_slv_arr(0 to ncap);
      ok2 := new t_bool_arr(0 to ncap);
      name2 := new t_str_arr(0 to ncap);
      sel2 := new t_sel_arr(0 to ncap);
      blen2 := new t_nat_arr(0 to ncap);
      words2 := new t_data_arr(0 to ncap);
      rwords2 := new t_data_arr(0 to ncap);
      for i in 0 to old_cap loop
        write2(i) := v_write(i);
        addr2(i) := v_addr(i);
        wdata2(i) := v_wdata(i);
        tout2(i) := v_tout(i);
        sid2(i) := v_sid(i);
        seq2(i) := v_seq(i);
        subt2(i) := v_sub_t(i);
        taken2(i) := v_taken(i);
        done2(i) := v_done(i);
        donet2(i) := v_done_t(i);
        rdata2(i) := v_rdata(i);
        ok2(i) := v_ok(i);
        name2(i) := v_name(i);
        sel2(i) := v_sel(i);
        blen2(i) := v_blen(i);
        words2(i) := v_words(i);
        rwords2(i) := v_rwords(i);
      end loop;
      deallocate(v_write);
      deallocate(v_addr);
      deallocate(v_wdata);
      deallocate(v_tout);
      deallocate(v_sid);
      deallocate(v_seq);
      deallocate(v_sub_t);
      deallocate(v_taken);
      deallocate(v_done);
      deallocate(v_done_t);
      deallocate(v_rdata);
      deallocate(v_ok);
      deallocate(v_name);
      deallocate(v_sel);
      deallocate(v_blen);
      deallocate(v_words);
      deallocate(v_rwords);
      v_write := write2;
      v_addr := addr2;
      v_wdata := wdata2;
      v_tout := tout2;
      v_sid := sid2;
      v_seq := seq2;
      v_sub_t := subt2;
      v_taken := taken2;
      v_done := done2;
      v_done_t := donet2;
      v_rdata := rdata2;
      v_ok := ok2;
      v_name := name2;
      v_sel := sel2;
      v_blen := blen2;
      v_words := words2;
      v_rwords := rwords2;
      v_cap := ncap;
      for i in old_cap + 1 to v_cap loop
        p_blank(i);
      end loop;
    end procedure p_grow;

    procedure p_init is
    begin
      if v_write /= null then
        return;
      end if;
      v_cap := 8;
      v_write := new t_bool_arr(0 to v_cap);
      v_addr := new t_nat_arr(0 to v_cap);
      v_wdata := new t_slv_arr(0 to v_cap);
      v_tout := new t_nat_arr(0 to v_cap);
      v_sid := new t_nat_arr(0 to v_cap);
      v_seq := new t_nat_arr(0 to v_cap);
      v_sub_t := new t_time_arr(0 to v_cap);
      v_taken := new t_bool_arr(0 to v_cap);
      v_done := new t_bool_arr(0 to v_cap);
      v_done_t := new t_time_arr(0 to v_cap);
      v_rdata := new t_slv_arr(0 to v_cap);
      v_ok := new t_bool_arr(0 to v_cap);
      v_name := new t_str_arr(0 to v_cap);
      v_sel := new t_sel_arr(0 to v_cap);
      v_blen := new t_nat_arr(0 to v_cap);
      v_words := new t_data_arr(0 to v_cap);
      v_rwords := new t_data_arr(0 to v_cap);
      for i in 0 to v_cap loop
        p_blank(i);
      end loop;
      v_seq_cap := 8;
      v_sse := new t_nat_arr(0 to v_seq_cap);
      for i in 0 to v_seq_cap loop
        v_sse(i) := 0;
      end loop;
    end procedure p_init;

    procedure p_grow_seq(ncap : natural) is
      variable sse2 : t_nat_acc;
      variable oldc : natural;
    begin
      oldc := v_seq_cap;
      sse2 := new t_nat_arr(0 to ncap);
      for i in 0 to oldc loop
        sse2(i) := v_sse(i);
      end loop;
      for i in oldc + 1 to ncap loop
        sse2(i) := 0;
      end loop;
      deallocate(v_sse);
      v_sse := sse2;
      v_seq_cap := ncap;
    end procedure p_grow_seq;

    procedure submit(
      is_write       : boolean;
      addr           : natural;
      data           : t_tbf_wb_data;
      sel            : std_logic_vector(3 downto 0);
      timeout        : natural;
      submitter_id   : natural;
      submitter_name : string;
      t              : time;
      txn            : out natural
    ) is
      variable id : natural;
      variable n  : natural;
    begin
      p_init;
      if v_next > v_cap then
        p_grow(v_cap * 2);
      end if;
      if submitter_id > v_seq_cap then
        p_grow_seq(submitter_id * 2);
      end if;
      id := v_next;
      v_next := v_next + 1;
      n := data'length;
      v_write(id) := is_write;
      v_addr(id) := addr;
      v_sel(id) := sel;
      v_blen(id) := n;
      if n = 0 then
        v_words(id) := null;
        v_wdata(id) := (others => '0');
      else
        v_words(id) := new t_tbf_wb_data(0 to n - 1);
        for i in 0 to n - 1 loop
          if data'ascending then
            v_words(id)(i) := data(data'left + i);
          else
            v_words(id)(i) := data(data'left - i);
          end if;
        end loop;
        v_wdata(id) := v_words(id)(0);
      end if;
      v_tout(id) := timeout;
      v_sid(id) := submitter_id;
      v_seq(id) := v_sse(submitter_id);
      v_sse(submitter_id) := v_sse(submitter_id) + 1;
      v_sub_t(id) := t;
      v_taken(id) := false;
      v_done(id) := false;
      v_done_t(id) := time'high;
      v_rdata(id) := (others => 'X');
      v_ok(id) := false;
      if submitter_name'length = 0 then
        v_name(id) := null;
      else
        v_name(id) := new string'(submitter_name);
      end if;
      v_open := v_open + 1;
      txn := id;
    end procedure submit;

    impure function f_before(a : natural; b : natural) return boolean is
    begin
      if v_sub_t(a) < v_sub_t(b) then
        return true;
      elsif v_sub_t(a) > v_sub_t(b) then
        return false;
      elsif v_sid(a) < v_sid(b) then
        return true;
      elsif v_sid(a) > v_sid(b) then
        return false;
      end if;
      return v_seq(a) < v_seq(b);
    end function f_before;

    procedure copy_wdata(txn : natural; variable dst : out t_tbf_wb_data) is
    begin
      p_init;
      p_check(txn);
      for i in 0 to dst'length - 1 loop
        if dst'ascending then
          dst(dst'left + i) := v_words(txn)(i);
        else
          dst(dst'left - i) := v_words(txn)(i);
        end if;
      end loop;
    end procedure copy_wdata;

    procedure store_rdata(txn : natural; data : t_tbf_wb_data) is
      variable n : natural;
    begin
      p_init;
      p_check(txn);
      n := data'length;
      if v_rwords(txn) /= null then
        deallocate(v_rwords(txn));
      end if;
      if n = 0 then
        v_rwords(txn) := null;
        return;
      end if;
      v_rwords(txn) := new t_tbf_wb_data(0 to n - 1);
      for i in 0 to n - 1 loop
        if data'ascending then
          v_rwords(txn)(i) := data(data'left + i);
        else
          v_rwords(txn)(i) := data(data'left - i);
        end if;
      end loop;
      v_rdata(txn) := v_rwords(txn)(0);
    end procedure store_rdata;

    procedure copy_rdata(txn : natural; variable dst : out t_tbf_wb_data) is
    begin
      p_init;
      p_check(txn);
      for i in 0 to dst'length - 1 loop
        if dst'ascending then
          dst(dst'left + i) := v_rwords(txn)(i);
        else
          dst(dst'left - i) := v_rwords(txn)(i);
        end if;
      end loop;
    end procedure copy_rdata;

    procedure take(
      t              : time;
      txn            : out natural;
      is_write       : out boolean;
      addr           : out natural;
      data           : out std_logic_vector(31 downto 0);
      sel            : out std_logic_vector(3 downto 0);
      blen           : out natural;
      timeout        : out natural;
      submitter_id   : out natural
    ) is
      variable best : natural := 0;
    begin
      p_init;
      txn := 0;
      is_write := false;
      addr := 0;
      data := (others => '0');
      sel := "0000";
      blen := 0;
      timeout := 0;
      submitter_id := 0;
      for i in 1 to v_next - 1 loop
        if (not v_taken(i)) and (not v_done(i)) and v_sub_t(i) < t then
          if best = 0 or f_before(i, best) then
            best := i;
          end if;
        end if;
      end loop;
      if best = 0 then
        return;
      end if;
      v_taken(best) := true;
      txn := best;
      is_write := v_write(best);
      addr := v_addr(best);
      data := v_wdata(best);
      sel := v_sel(best);
      blen := v_blen(best);
      timeout := v_tout(best);
      submitter_id := v_sid(best);
    end procedure take;

    procedure complete(
      txn   : natural;
      rdata : std_logic_vector(31 downto 0);
      ok    : boolean;
      t     : time
    ) is
    begin
      p_init;
      p_check(txn);
      if v_done(txn) then
        return;
      end if;
      v_done(txn) := true;
      v_done_t(txn) := t;
      v_rdata(txn) := rdata;
      v_ok(txn) := ok;
      v_last := t;
      if v_open > 0 then
        v_open := v_open - 1;
      end if;
      v_served := v_served + 1;
    end procedure complete;

    impure function is_done(txn : natural; t : time) return boolean is
    begin
      p_init;
      p_check(txn);
      return v_done(txn) and v_done_t(txn) < t;
    end function is_done;

    impure function rdata(txn : natural) return std_logic_vector is
    begin
      p_init;
      p_check(txn);
      return v_rdata(txn);
    end function rdata;

    impure function ok(txn : natural) return boolean is
    begin
      p_init;
      p_check(txn);
      return v_ok(txn);
    end function ok;

    impure function submitter_name(txn : natural) return string is
    begin
      p_init;
      p_check(txn);
      if v_name(txn) = null then
        return "";
      end if;
      return v_name(txn).all;
    end function submitter_name;

    impure function pending return natural is
    begin
      p_init;
      return v_open;
    end function pending;

    impure function total_served return natural is
    begin
      p_init;
      return v_served;
    end function total_served;

    impure function idle(t : time) return boolean is
    begin
      p_init;
      return v_open = 0 and v_last < t;
    end function idle;

  end protected body t_tbf_wbq;

end package body tbf_wbq_ctrl_pkg;

--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_pkg.all;
use work.tbf_wb_pkg.all;
use work.tbf_wbq_ctrl_pkg.all;

package tbf_wbq_pkg is

  shared variable tbf_wbq : t_tbf_wbq;

  -- Never returns. The only driver of m2s.
  procedure tbf_wb_serve(
    signal clk : in  std_logic;
    signal m2s : out t_tbf_wb_m2s;
    signal s2m : in  t_tbf_wb_s2m
  );

  procedure tbf_wbq_post_write(
    addr    : natural;
    data    : std_logic_vector(31 downto 0);
    variable txn : out natural;
    timeout : natural := 64;
    sel     : std_logic_vector(3 downto 0) := "1111"
  );

  procedure tbf_wbq_post_write(
    addr    : natural;
    data    : natural;
    variable txn : out natural;
    timeout : natural := 64;
    sel     : std_logic_vector(3 downto 0) := "1111"
  );

  procedure tbf_wbq_post_read(
    addr    : natural;
    variable txn : out natural;
    timeout : natural := 64;
    sel     : std_logic_vector(3 downto 0) := "1111"
  );

  procedure tbf_wbq_post_write_burst(
    addr    : natural;
    data    : t_tbf_wb_data;
    variable txn : out natural;
    sel     : std_logic_vector(3 downto 0) := "1111";
    timeout : natural := 64
  );

  procedure tbf_wbq_post_read_burst(
    addr    : natural;
    n       : natural;
    variable txn : out natural;
    sel     : std_logic_vector(3 downto 0) := "1111";
    timeout : natural := 64
  );

  procedure tbf_wbq_wait(
    signal clk : in std_logic;
    txn        : natural;
    timeout    : time := 1 ms
  );

  impure function tbf_wbq_data(txn : natural) return std_logic_vector;

  procedure tbf_wbq_write(
    signal clk : in std_logic;
    addr       : natural;
    data       : std_logic_vector(31 downto 0);
    timeout    : natural := 64;
    sel        : std_logic_vector(3 downto 0) := "1111"
  );

  procedure tbf_wbq_write(
    signal clk : in std_logic;
    addr       : natural;
    data       : natural;
    timeout    : natural := 64;
    sel        : std_logic_vector(3 downto 0) := "1111"
  );

  procedure tbf_wbq_read(
    signal clk : in std_logic;
    addr       : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout    : natural := 64;
    sel        : std_logic_vector(3 downto 0) := "1111"
  );

  procedure tbf_wbq_write_burst(
    signal clk : in std_logic;
    addr       : natural;
    data       : t_tbf_wb_data;
    sel        : std_logic_vector(3 downto 0) := "1111";
    timeout    : natural := 64
  );

  procedure tbf_wbq_write_burst(
    signal clk : in std_logic;
    addr       : natural;
    data       : integer_vector;
    sel        : std_logic_vector(3 downto 0) := "1111";
    timeout    : natural := 64
  );

  procedure tbf_wbq_read_burst(
    signal clk : in std_logic;
    addr       : natural;
    variable data : out t_tbf_wb_data;
    sel        : std_logic_vector(3 downto 0) := "1111";
    timeout    : natural := 64
  );

  procedure tbf_wbq_expect(
    signal clk : in std_logic;
    addr       : natural;
    expected   : std_logic_vector(31 downto 0);
    mask       : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what       : string := ""
  );

  procedure tbf_wbq_expect(
    signal clk : in std_logic;
    addr       : natural;
    expected   : natural;
    mask       : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what       : string := ""
  );

  procedure tbf_wbq_idle(
    signal clk : in std_logic;
    timeout    : time := 1 ms
  );

  impure function tbf_wbq_pending return natural;
  impure function tbf_wbq_served return natural;

  -- Multi-instance handles. Handle 0 is the existing shared variable tbf_wbq.
  -- tbf_wbq_open allocates 1..c_tbf_wbq_max. Existing no-handle calls are
  -- unchanged and use handle 0.
  constant c_tbf_wbq_max : natural := 8;
  subtype t_tbf_wbq_h is natural range 0 to c_tbf_wbq_max;
  impure function tbf_wbq_open return t_tbf_wbq_h;

  procedure tbf_wb_serve(
    h : t_tbf_wbq_h;
    signal clk : in  std_logic;
    signal m2s : out t_tbf_wb_m2s;
    signal s2m : in  t_tbf_wb_s2m
  );
  procedure tbf_wbq_post_write(
    h       : t_tbf_wbq_h;
    addr    : natural;
    data    : std_logic_vector(31 downto 0);
    variable txn : out natural;
    timeout : natural := 64;
    sel     : std_logic_vector(3 downto 0) := "1111"
  );
  procedure tbf_wbq_post_read(
    h       : t_tbf_wbq_h;
    addr    : natural;
    variable txn : out natural;
    timeout : natural := 64;
    sel     : std_logic_vector(3 downto 0) := "1111"
  );
  procedure tbf_wbq_wait(
    h          : t_tbf_wbq_h;
    signal clk : in std_logic;
    txn        : natural;
    timeout    : time := 1 ms
  );
  impure function tbf_wbq_data(h : t_tbf_wbq_h; txn : natural) return std_logic_vector;
  procedure tbf_wbq_write(
    h          : t_tbf_wbq_h;
    signal clk : in std_logic;
    addr       : natural;
    data       : std_logic_vector(31 downto 0);
    timeout    : natural := 64;
    sel        : std_logic_vector(3 downto 0) := "1111"
  );
  procedure tbf_wbq_read(
    h          : t_tbf_wbq_h;
    signal clk : in std_logic;
    addr       : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout    : natural := 64;
    sel        : std_logic_vector(3 downto 0) := "1111"
  );
  procedure tbf_wbq_expect(
    h          : t_tbf_wbq_h;
    signal clk : in std_logic;
    addr       : natural;
    expected   : std_logic_vector(31 downto 0);
    mask       : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what       : string := ""
  );
  procedure tbf_wbq_idle(
    h          : t_tbf_wbq_h;
    signal clk : in std_logic;
    timeout    : time := 1 ms
  );
  impure function tbf_wbq_pending(h : t_tbf_wbq_h) return natural;
  impure function tbf_wbq_served(h : t_tbf_wbq_h) return natural;

end package tbf_wbq_pkg;

package body tbf_wbq_pkg is

  function f_hex8(n : natural) return string is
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

  function f_what(addr : natural; what : string) return string is
  begin
    if what'length = 0 then
      return "wb[0x" & f_hex8(addr) & "]";
    end if;
    return what;
  end function f_what;

  procedure p_submit(
    variable q        : inout t_tbf_wbq;
    is_write : boolean;
    addr     : natural;
    data     : t_tbf_wb_data;
    sel      : std_logic_vector(3 downto 0);
    timeout  : natural;
    variable txn : out natural
  ) is
  begin
    q.submit(
      is_write, addr, data, sel, timeout,
      tbf_ctrl.cur_task_id, tbf_ctrl.cur_task, now, txn
    );
  end procedure p_submit;

  procedure p_submit(
    is_write : boolean;
    addr     : natural;
    data     : t_tbf_wb_data;
    sel      : std_logic_vector(3 downto 0);
    timeout  : natural;
    variable txn : out natural
  ) is
  begin
    p_submit(tbf_wbq, is_write, addr, data, sel, timeout, txn);
  end procedure p_submit;

  -- Purpose: Run one queued access. Burst length 1 is a single beat.
  procedure p_serve_one(
    variable q          : inout t_tbf_wbq;
    signal clk : in  std_logic;
    signal m2s : out t_tbf_wb_m2s;
    signal s2m : in  t_tbf_wb_s2m;
    txn        : natural;
    is_write   : boolean;
    addr       : natural;
    sel        : std_logic_vector(3 downto 0);
    blen       : natural;
    timeout    : natural;
    sid        : natural
  ) is
    variable v_w  : t_tbf_wb_data(0 to blen - 1);
    variable v_r  : t_tbf_wb_data(0 to blen - 1);
    variable v_ok : boolean;
    variable v_z  : std_logic_vector(31 downto 0);
  begin
    if blen = 0 then
      v_z := (others => '0');
      q.complete(txn, v_z, true, now);
      return;
    end if;
    for i in v_w'range loop
      v_w(i) := (others => '0');
    end loop;
    q.copy_wdata(txn, v_w);
    tbf_wb_burst(clk, m2s, s2m, is_write, addr, v_w, sel, timeout, false, v_r, v_ok);
    if v_ok then
      q.store_rdata(txn, v_r);
      q.complete(txn, v_r(0), true, now);
    else
      tbf_ctrl.set_task(sid, q.submitter_name(txn));
      tbf_fail("wb ack timeout at addr 0x" & f_hex8(addr));
      tbf_task_none;
      v_z := (others => 'X');
      q.complete(txn, v_z, false, now);
    end if;
  end procedure p_serve_one;

  -- Purpose: Put the caller's task context back after a wait.
  procedure p_restore(id : natural; variable name : inout line) is
  begin
    if id = 0 then
      tbf_task_none;
    elsif name = null then
      tbf_ctrl.set_task(id, "");
    else
      tbf_ctrl.set_task(id, name.all);
    end if;
  end procedure p_restore;

  procedure tbf_wb_serve(
    signal clk : in  std_logic;
    signal m2s : out t_tbf_wb_m2s;
    signal s2m : in  t_tbf_wb_s2m
  ) is
    variable v_txn  : natural;
    variable v_wr   : boolean;
    variable v_addr : natural;
    variable v_data : std_logic_vector(31 downto 0);
    variable v_sel  : std_logic_vector(3 downto 0);
    variable v_blen : natural;
    variable v_to   : natural;
    variable v_sid  : natural;
  begin
    m2s <= c_tbf_wb_idle;
    loop
      tbf_wbq.take(now, v_txn, v_wr, v_addr, v_data, v_sel, v_blen, v_to, v_sid);
      if v_txn = 0 then
        wait until rising_edge(clk);
      else
        -- Purpose: One pipelined access (length 1 is a single beat). The
        -- owner does not keep a task name across edges; on stall it stamps
        -- the submitter, then clears that context.
        p_serve_one(tbf_wbq, clk, m2s, s2m, v_txn, v_wr, v_addr, v_sel, v_blen, v_to, v_sid);
      end if;
    end loop;
  end procedure tbf_wb_serve;

  procedure tbf_wbq_post_write(
    addr    : natural;
    data    : std_logic_vector(31 downto 0);
    variable txn : out natural;
    timeout : natural := 64;
    sel     : std_logic_vector(3 downto 0) := "1111"
  ) is
    variable v_w : t_tbf_wb_data(0 to 0);
  begin
    v_w(0) := data;
    p_submit(true, addr, v_w, sel, timeout, txn);
  end procedure tbf_wbq_post_write;

  procedure tbf_wbq_post_write(
    addr    : natural;
    data    : natural;
    variable txn : out natural;
    timeout : natural := 64;
    sel     : std_logic_vector(3 downto 0) := "1111"
  ) is
  begin
    tbf_wbq_post_write(addr, std_logic_vector(to_unsigned(data, 32)), txn, timeout, sel);
  end procedure tbf_wbq_post_write;

  procedure tbf_wbq_post_read(
    addr    : natural;
    variable txn : out natural;
    timeout : natural := 64;
    sel     : std_logic_vector(3 downto 0) := "1111"
  ) is
    variable v_w : t_tbf_wb_data(0 to 0);
  begin
    v_w(0) := (others => '0');
    p_submit(false, addr, v_w, sel, timeout, txn);
  end procedure tbf_wbq_post_read;

  procedure tbf_wbq_wait(
    signal clk : in std_logic;
    txn        : natural;
    timeout    : time := 1 ms
  ) is
    constant c_t0 : time := now;
    variable v_id : natural;
    variable v_nm : line;
  begin
    v_id := tbf_ctrl.cur_task_id;
    write(v_nm, tbf_ctrl.cur_task);
    loop
      exit when tbf_wbq.is_done(txn, now);
      if now - c_t0 >= timeout then
        p_restore(v_id, v_nm);
        tbf_fail("tbf_wbq_wait timeout");
        deallocate(v_nm);
        return;
      end if;
      wait until rising_edge(clk);
      p_restore(v_id, v_nm);
    end loop;
    p_restore(v_id, v_nm);
    deallocate(v_nm);
  end procedure tbf_wbq_wait;

  impure function tbf_wbq_data(txn : natural) return std_logic_vector is
  begin
    return tbf_wbq.rdata(txn);
  end function tbf_wbq_data;

  procedure tbf_wbq_write(
    signal clk : in std_logic;
    addr       : natural;
    data       : std_logic_vector(31 downto 0);
    timeout    : natural := 64;
    sel        : std_logic_vector(3 downto 0) := "1111"
  ) is
    variable v_txn : natural;
  begin
    tbf_wbq_post_write(addr, data, v_txn, timeout, sel);
    tbf_wbq_wait(clk, v_txn, 1 ms);
  end procedure tbf_wbq_write;

  procedure tbf_wbq_write(
    signal clk : in std_logic;
    addr       : natural;
    data       : natural;
    timeout    : natural := 64;
    sel        : std_logic_vector(3 downto 0) := "1111"
  ) is
  begin
    tbf_wbq_write(clk, addr, std_logic_vector(to_unsigned(data, 32)), timeout, sel);
  end procedure tbf_wbq_write;

  procedure tbf_wbq_read(
    signal clk : in std_logic;
    addr       : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout    : natural := 64;
    sel        : std_logic_vector(3 downto 0) := "1111"
  ) is
    variable v_txn : natural;
  begin
    data := (others => 'X');
    tbf_wbq_post_read(addr, v_txn, timeout, sel);
    tbf_wbq_wait(clk, v_txn, 1 ms);
    data := tbf_wbq.rdata(v_txn);
  end procedure tbf_wbq_read;

  procedure tbf_wbq_post_write_burst(
    addr    : natural;
    data    : t_tbf_wb_data;
    variable txn : out natural;
    sel     : std_logic_vector(3 downto 0) := "1111";
    timeout : natural := 64
  ) is
  begin
    p_submit(true, addr, data, sel, timeout, txn);
  end procedure tbf_wbq_post_write_burst;

  procedure tbf_wbq_post_read_burst(
    addr    : natural;
    n       : natural;
    variable txn : out natural;
    sel     : std_logic_vector(3 downto 0) := "1111";
    timeout : natural := 64
  ) is
    variable v_w : t_tbf_wb_data(0 to n - 1);
  begin
    for i in v_w'range loop
      v_w(i) := (others => '0');
    end loop;
    p_submit(false, addr, v_w, sel, timeout, txn);
  end procedure tbf_wbq_post_read_burst;

  procedure tbf_wbq_write_burst(
    signal clk : in std_logic;
    addr       : natural;
    data       : t_tbf_wb_data;
    sel        : std_logic_vector(3 downto 0) := "1111";
    timeout    : natural := 64
  ) is
    variable v_txn : natural;
  begin
    tbf_wbq_post_write_burst(addr, data, v_txn, sel, timeout);
    tbf_wbq_wait(clk, v_txn, 1 ms);
  end procedure tbf_wbq_write_burst;

  procedure tbf_wbq_write_burst(
    signal clk : in std_logic;
    addr       : natural;
    data       : integer_vector;
    sel        : std_logic_vector(3 downto 0) := "1111";
    timeout    : natural := 64
  ) is
    variable v_w : t_tbf_wb_data(0 to data'length - 1);
  begin
    for i in 0 to data'length - 1 loop
      if data'ascending then
        v_w(i) := std_logic_vector(to_signed(data(data'left + i), 32));
      else
        v_w(i) := std_logic_vector(to_signed(data(data'left - i), 32));
      end if;
    end loop;
    tbf_wbq_write_burst(clk, addr, v_w, sel, timeout);
  end procedure tbf_wbq_write_burst;

  procedure tbf_wbq_read_burst(
    signal clk : in std_logic;
    addr       : natural;
    variable data : out t_tbf_wb_data;
    sel        : std_logic_vector(3 downto 0) := "1111";
    timeout    : natural := 64
  ) is
    variable v_txn : natural;
  begin
    tbf_wbq_post_read_burst(addr, data'length, v_txn, sel, timeout);
    tbf_wbq_wait(clk, v_txn, 1 ms);
    tbf_wbq.copy_rdata(v_txn, data);
  end procedure tbf_wbq_read_burst;

  procedure tbf_wbq_expect(
    signal clk : in std_logic;
    addr       : natural;
    expected   : std_logic_vector(31 downto 0);
    mask       : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what       : string := ""
  ) is
    variable v_data : std_logic_vector(31 downto 0);
  begin
    tbf_wbq_read(clk, addr, v_data);
    check_eq(v_data and mask, expected and mask, f_what(addr, what));
  end procedure tbf_wbq_expect;

  procedure tbf_wbq_expect(
    signal clk : in std_logic;
    addr       : natural;
    expected   : natural;
    mask       : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what       : string := ""
  ) is
  begin
    tbf_wbq_expect(clk, addr, std_logic_vector(to_unsigned(expected, 32)), mask, what);
  end procedure tbf_wbq_expect;

  procedure tbf_wbq_idle(
    signal clk : in std_logic;
    timeout    : time := 1 ms
  ) is
    constant c_t0 : time := now;
    variable v_id : natural;
    variable v_nm : line;
  begin
    v_id := tbf_ctrl.cur_task_id;
    write(v_nm, tbf_ctrl.cur_task);
    loop
      exit when tbf_wbq.idle(now);
      if now - c_t0 >= timeout then
        p_restore(v_id, v_nm);
        tbf_fail("tbf_wbq_idle timeout");
        deallocate(v_nm);
        return;
      end if;
      wait until rising_edge(clk);
      p_restore(v_id, v_nm);
    end loop;
    p_restore(v_id, v_nm);
    deallocate(v_nm);
  end procedure tbf_wbq_idle;

  impure function tbf_wbq_pending return natural is
  begin
    return tbf_wbq.pending;
  end function tbf_wbq_pending;

  impure function tbf_wbq_served return natural is
  begin
    return tbf_wbq.total_served;
  end function tbf_wbq_served;


  shared variable tbf_wbq_1 : t_tbf_wbq;
  shared variable tbf_wbq_2 : t_tbf_wbq;
  shared variable tbf_wbq_3 : t_tbf_wbq;
  shared variable tbf_wbq_4 : t_tbf_wbq;
  shared variable tbf_wbq_5 : t_tbf_wbq;
  shared variable tbf_wbq_6 : t_tbf_wbq;
  shared variable tbf_wbq_7 : t_tbf_wbq;
  shared variable tbf_wbq_8 : t_tbf_wbq;

  type t_wbq_dir is protected
    impure function alloc return natural;
  end protected t_wbq_dir;

  type t_wbq_dir is protected body
    variable v_n : natural := 0;
    impure function alloc return natural is
    begin
      if v_n >= c_tbf_wbq_max then
        tbf_fail("tbf_wbq_open: no free handle (c_tbf_wbq_max exhausted)");
        return 0;
      end if;
      v_n := v_n + 1;
      return v_n;
    end function alloc;
  end protected body t_wbq_dir;

  shared variable g_wbq_dir : t_wbq_dir;

  impure function tbf_wbq_open return t_tbf_wbq_h is
  begin
    return g_wbq_dir.alloc;
  end function tbf_wbq_open;

  procedure p_serve_loop(
    variable q          : inout t_tbf_wbq;
    signal clk : in  std_logic;
    signal m2s : out t_tbf_wb_m2s;
    signal s2m : in  t_tbf_wb_s2m
  ) is
    variable v_txn  : natural;
    variable v_wr   : boolean;
    variable v_addr : natural;
    variable v_data : std_logic_vector(31 downto 0);
    variable v_sel  : std_logic_vector(3 downto 0);
    variable v_blen : natural;
    variable v_to   : natural;
    variable v_sid  : natural;
  begin
    m2s <= c_tbf_wb_idle;
    loop
      q.take(now, v_txn, v_wr, v_addr, v_data, v_sel, v_blen, v_to, v_sid);
      if v_txn = 0 then
        wait until rising_edge(clk);
      else
        p_serve_one(q, clk, m2s, s2m, v_txn, v_wr, v_addr, v_sel, v_blen, v_to, v_sid);
      end if;
    end loop;
  end procedure p_serve_loop;

  procedure tbf_wb_serve(
    h : t_tbf_wbq_h;
    signal clk : in  std_logic;
    signal m2s : out t_tbf_wb_m2s;
    signal s2m : in  t_tbf_wb_s2m
  ) is
  begin
    case h is
      when 0 => p_serve_loop(tbf_wbq,   clk, m2s, s2m);
      when 1 => p_serve_loop(tbf_wbq_1, clk, m2s, s2m);
      when 2 => p_serve_loop(tbf_wbq_2, clk, m2s, s2m);
      when 3 => p_serve_loop(tbf_wbq_3, clk, m2s, s2m);
      when 4 => p_serve_loop(tbf_wbq_4, clk, m2s, s2m);
      when 5 => p_serve_loop(tbf_wbq_5, clk, m2s, s2m);
      when 6 => p_serve_loop(tbf_wbq_6, clk, m2s, s2m);
      when 7 => p_serve_loop(tbf_wbq_7, clk, m2s, s2m);
      when 8 => p_serve_loop(tbf_wbq_8, clk, m2s, s2m);
    end case;
  end procedure tbf_wb_serve;

  procedure p_post_write_h(
    variable q        : inout t_tbf_wbq;
    addr     : natural;
    data     : std_logic_vector(31 downto 0);
    variable txn : out natural;
    timeout  : natural;
    sel      : std_logic_vector(3 downto 0)
  ) is
    variable v_w : t_tbf_wb_data(0 to 0);
  begin
    v_w(0) := data;
    p_submit(q, true, addr, v_w, sel, timeout, txn);
  end procedure p_post_write_h;

  procedure p_post_read_h(
    variable q        : inout t_tbf_wbq;
    addr     : natural;
    variable txn : out natural;
    timeout  : natural;
    sel      : std_logic_vector(3 downto 0)
  ) is
    variable v_w : t_tbf_wb_data(0 to 0);
  begin
    v_w(0) := (others => '0');
    p_submit(q, false, addr, v_w, sel, timeout, txn);
  end procedure p_post_read_h;

  procedure p_wait_h(
    variable q          : inout t_tbf_wbq;
    signal clk : in std_logic;
    txn        : natural;
    timeout    : time
  ) is
    constant c_t0 : time := now;
    variable v_id : natural;
    variable v_nm : line;
  begin
    v_id := tbf_ctrl.cur_task_id;
    write(v_nm, tbf_ctrl.cur_task);
    loop
      exit when q.is_done(txn, now);
      if now - c_t0 >= timeout then
        p_restore(v_id, v_nm);
        tbf_fail("tbf_wbq_wait timeout");
        deallocate(v_nm);
        return;
      end if;
      wait until rising_edge(clk);
      p_restore(v_id, v_nm);
    end loop;
    p_restore(v_id, v_nm);
    deallocate(v_nm);
  end procedure p_wait_h;

  procedure tbf_wbq_post_write(
    h       : t_tbf_wbq_h;
    addr    : natural;
    data    : std_logic_vector(31 downto 0);
    variable txn : out natural;
    timeout : natural := 64;
    sel     : std_logic_vector(3 downto 0) := "1111"
  ) is
  begin
    case h is
      when 0 => p_post_write_h(tbf_wbq,   addr, data, txn, timeout, sel);
      when 1 => p_post_write_h(tbf_wbq_1, addr, data, txn, timeout, sel);
      when 2 => p_post_write_h(tbf_wbq_2, addr, data, txn, timeout, sel);
      when 3 => p_post_write_h(tbf_wbq_3, addr, data, txn, timeout, sel);
      when 4 => p_post_write_h(tbf_wbq_4, addr, data, txn, timeout, sel);
      when 5 => p_post_write_h(tbf_wbq_5, addr, data, txn, timeout, sel);
      when 6 => p_post_write_h(tbf_wbq_6, addr, data, txn, timeout, sel);
      when 7 => p_post_write_h(tbf_wbq_7, addr, data, txn, timeout, sel);
      when 8 => p_post_write_h(tbf_wbq_8, addr, data, txn, timeout, sel);
    end case;
  end procedure tbf_wbq_post_write;

  procedure tbf_wbq_post_read(
    h       : t_tbf_wbq_h;
    addr    : natural;
    variable txn : out natural;
    timeout : natural := 64;
    sel     : std_logic_vector(3 downto 0) := "1111"
  ) is
  begin
    case h is
      when 0 => p_post_read_h(tbf_wbq,   addr, txn, timeout, sel);
      when 1 => p_post_read_h(tbf_wbq_1, addr, txn, timeout, sel);
      when 2 => p_post_read_h(tbf_wbq_2, addr, txn, timeout, sel);
      when 3 => p_post_read_h(tbf_wbq_3, addr, txn, timeout, sel);
      when 4 => p_post_read_h(tbf_wbq_4, addr, txn, timeout, sel);
      when 5 => p_post_read_h(tbf_wbq_5, addr, txn, timeout, sel);
      when 6 => p_post_read_h(tbf_wbq_6, addr, txn, timeout, sel);
      when 7 => p_post_read_h(tbf_wbq_7, addr, txn, timeout, sel);
      when 8 => p_post_read_h(tbf_wbq_8, addr, txn, timeout, sel);
    end case;
  end procedure tbf_wbq_post_read;

  procedure tbf_wbq_wait(
    h          : t_tbf_wbq_h;
    signal clk : in std_logic;
    txn        : natural;
    timeout    : time := 1 ms
  ) is
  begin
    case h is
      when 0 => p_wait_h(tbf_wbq,   clk, txn, timeout);
      when 1 => p_wait_h(tbf_wbq_1, clk, txn, timeout);
      when 2 => p_wait_h(tbf_wbq_2, clk, txn, timeout);
      when 3 => p_wait_h(tbf_wbq_3, clk, txn, timeout);
      when 4 => p_wait_h(tbf_wbq_4, clk, txn, timeout);
      when 5 => p_wait_h(tbf_wbq_5, clk, txn, timeout);
      when 6 => p_wait_h(tbf_wbq_6, clk, txn, timeout);
      when 7 => p_wait_h(tbf_wbq_7, clk, txn, timeout);
      when 8 => p_wait_h(tbf_wbq_8, clk, txn, timeout);
    end case;
  end procedure tbf_wbq_wait;

  impure function tbf_wbq_data(h : t_tbf_wbq_h; txn : natural) return std_logic_vector is
  begin
    case h is
      when 0 => return tbf_wbq.rdata(txn);
      when 1 => return tbf_wbq_1.rdata(txn);
      when 2 => return tbf_wbq_2.rdata(txn);
      when 3 => return tbf_wbq_3.rdata(txn);
      when 4 => return tbf_wbq_4.rdata(txn);
      when 5 => return tbf_wbq_5.rdata(txn);
      when 6 => return tbf_wbq_6.rdata(txn);
      when 7 => return tbf_wbq_7.rdata(txn);
      when 8 => return tbf_wbq_8.rdata(txn);
    end case;
  end function tbf_wbq_data;

  procedure tbf_wbq_write(
    h          : t_tbf_wbq_h;
    signal clk : in std_logic;
    addr       : natural;
    data       : std_logic_vector(31 downto 0);
    timeout    : natural := 64;
    sel        : std_logic_vector(3 downto 0) := "1111"
  ) is
    variable txn : natural;
  begin
    tbf_wbq_post_write(h, addr, data, txn, timeout, sel);
    tbf_wbq_wait(h, clk, txn);
  end procedure tbf_wbq_write;

  procedure tbf_wbq_read(
    h          : t_tbf_wbq_h;
    signal clk : in std_logic;
    addr       : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout    : natural := 64;
    sel        : std_logic_vector(3 downto 0) := "1111"
  ) is
    variable txn : natural;
  begin
    tbf_wbq_post_read(h, addr, txn, timeout, sel);
    tbf_wbq_wait(h, clk, txn);
    data := tbf_wbq_data(h, txn);
  end procedure tbf_wbq_read;

  procedure tbf_wbq_expect(
    h          : t_tbf_wbq_h;
    signal clk : in std_logic;
    addr       : natural;
    expected   : std_logic_vector(31 downto 0);
    mask       : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what       : string := ""
  ) is
    variable got : std_logic_vector(31 downto 0);
  begin
    tbf_wbq_read(h, clk, addr, got);
    check_eq(got and mask, expected and mask, f_what(addr, what));
  end procedure tbf_wbq_expect;

  procedure p_idle_h(
    variable q          : inout t_tbf_wbq;
    signal clk : in std_logic;
    timeout    : time
  ) is
    constant c_t0 : time := now;
    variable v_id : natural;
    variable v_nm : line;
  begin
    v_id := tbf_ctrl.cur_task_id;
    write(v_nm, tbf_ctrl.cur_task);
    loop
      exit when q.idle(now);
      if now - c_t0 >= timeout then
        p_restore(v_id, v_nm);
        tbf_fail("tbf_wbq_idle timeout");
        deallocate(v_nm);
        return;
      end if;
      wait until rising_edge(clk);
      p_restore(v_id, v_nm);
    end loop;
    p_restore(v_id, v_nm);
    deallocate(v_nm);
  end procedure p_idle_h;

  procedure tbf_wbq_idle(
    h          : t_tbf_wbq_h;
    signal clk : in std_logic;
    timeout    : time := 1 ms
  ) is
  begin
    case h is
      when 0 => p_idle_h(tbf_wbq,   clk, timeout);
      when 1 => p_idle_h(tbf_wbq_1, clk, timeout);
      when 2 => p_idle_h(tbf_wbq_2, clk, timeout);
      when 3 => p_idle_h(tbf_wbq_3, clk, timeout);
      when 4 => p_idle_h(tbf_wbq_4, clk, timeout);
      when 5 => p_idle_h(tbf_wbq_5, clk, timeout);
      when 6 => p_idle_h(tbf_wbq_6, clk, timeout);
      when 7 => p_idle_h(tbf_wbq_7, clk, timeout);
      when 8 => p_idle_h(tbf_wbq_8, clk, timeout);
    end case;
  end procedure tbf_wbq_idle;

  impure function tbf_wbq_pending(h : t_tbf_wbq_h) return natural is
  begin
    case h is
      when 0 => return tbf_wbq.pending;
      when 1 => return tbf_wbq_1.pending;
      when 2 => return tbf_wbq_2.pending;
      when 3 => return tbf_wbq_3.pending;
      when 4 => return tbf_wbq_4.pending;
      when 5 => return tbf_wbq_5.pending;
      when 6 => return tbf_wbq_6.pending;
      when 7 => return tbf_wbq_7.pending;
      when 8 => return tbf_wbq_8.pending;
    end case;
  end function tbf_wbq_pending;

  impure function tbf_wbq_served(h : t_tbf_wbq_h) return natural is
  begin
    case h is
      when 0 => return tbf_wbq.total_served;
      when 1 => return tbf_wbq_1.total_served;
      when 2 => return tbf_wbq_2.total_served;
      when 3 => return tbf_wbq_3.total_served;
      when 4 => return tbf_wbq_4.total_served;
      when 5 => return tbf_wbq_5.total_served;
      when 6 => return tbf_wbq_6.total_served;
      when 7 => return tbf_wbq_7.total_served;
      when 8 => return tbf_wbq_8.total_served;
    end case;
  end function tbf_wbq_served;

end package body tbf_wbq_pkg;
