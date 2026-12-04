--------------------------------------------------------------------------------
-- tbf_wb_pkg.vhd
-- Wishbone-like master BFM: one record out (cyc/stb/we/sel/addr/wdata), one
-- in (ack/rdata). Classic single beats and bursts (each beat held until its ack),
-- or pipelined bursts (pipelined => true). Stall budget is the whole access.
-- Every wait saves and restores the task name, so a timeout prints task=<name>.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_pkg.all;

package tbf_wb_pkg is

  type t_tbf_wb_m2s is record
    cyc   : std_logic;
    stb   : std_logic;
    we    : std_logic;
    addr  : std_logic_vector(31 downto 0);
    wdata : std_logic_vector(31 downto 0);
    sel   : std_logic_vector(3 downto 0);
  end record;

  type t_tbf_wb_s2m is record
    ack   : std_logic;
    rdata : std_logic_vector(31 downto 0);
  end record;

  -- Words of a burst, beat 0 first in index order ('left towards 'right).
  type t_tbf_wb_data is array (natural range <>) of std_logic_vector(31 downto 0);

  constant c_tbf_wb_idle : t_tbf_wb_m2s := (
    cyc   => '0',
    stb   => '0',
    we    => '0',
    addr  => (others => '0'),
    wdata => (others => '0'),
    sel   => (others => '0')
  );

  constant c_tbf_wb_s2m_idle : t_tbf_wb_s2m := (
    ack   => '0',
    rdata => (others => '0')
  );

  -- Addresses are addr, addr+4, ... pipelined false (default): classic
  -- cycles, each beat (stb, we, sel, wdata) is held until its ack, then the
  -- next beat starts; works with any classic slave. pipelined true (bursts
  -- only): one new request per clock, then stb drops while acks drain; the
  -- slave must accept a beat on every stb clock. Stall edges (no ack)
  -- share one budget. keep_task false is for the queue owner, which must not
  -- rewrite another worker's name on each edge. Does not call tbf_fail.
  procedure tbf_wb_burst (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    we          : boolean;
    addr        : natural;
    wdata       : t_tbf_wb_data;
    sel         : std_logic_vector(3 downto 0);
    timeout     : natural;
    keep_task   : boolean;
    variable rdata : out t_tbf_wb_data;
    variable ok    : out boolean;
    pipelined   : boolean := false
  );

  procedure tbf_wb_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    data        : std_logic_vector(31 downto 0);
    timeout     : natural := 64;
    what        : string := "";
    sel         : std_logic_vector(3 downto 0) := "1111"
  );

  procedure tbf_wb_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    data        : natural;
    timeout     : natural := 64;
    what        : string := "";
    sel         : std_logic_vector(3 downto 0) := "1111"
  );

  procedure tbf_wb_read (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout     : natural := 64;
    what        : string := "";
    sel         : std_logic_vector(3 downto 0) := "1111"
  );

  procedure tbf_wb_write_burst (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    data        : t_tbf_wb_data;
    sel         : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    pipelined   : boolean := false
  );

  procedure tbf_wb_write_burst (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    data        : integer_vector;
    sel         : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    pipelined   : boolean := false
  );

  procedure tbf_wb_read_burst (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    variable data : out t_tbf_wb_data;
    sel         : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    pipelined   : boolean := false
  );

  procedure tbf_wb_read_burst (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    variable data : out integer_vector;
    sel         : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    pipelined   : boolean := false
  );

  procedure tbf_wb_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    expected    : std_logic_vector(31 downto 0);
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := ""
  );

  procedure tbf_wb_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    expected    : natural;
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := ""
  );

  -- Flat-pin overloads for legacy testbenches wired with discrete signals
  -- (no record refactoring required; addr and data widths are unconstrained).
  procedure tbf_wb_write (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal addr  : out std_logic_vector;
    signal wdata : out std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    data         : std_logic_vector;
    timeout      : natural := 64;
    what         : string := ""
  );

  procedure tbf_wb_write (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal addr  : out std_logic_vector;
    signal wdata : out std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    data         : natural;
    timeout      : natural := 64;
    what         : string := ""
  );

  procedure tbf_wb_write (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal sel   : out std_logic_vector;
    signal addr  : out std_logic_vector;
    signal wdata : out std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    data         : std_logic_vector;
    byte_sel     : std_logic_vector := "1111";
    timeout      : natural := 64;
    what         : string := ""
  );

  procedure tbf_wb_write (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal sel   : out std_logic_vector;
    signal addr  : out std_logic_vector;
    signal wdata : out std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    data         : natural;
    byte_sel     : std_logic_vector := "1111";
    timeout      : natural := 64;
    what         : string := ""
  );

  procedure tbf_wb_read (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    variable data : out std_logic_vector;
    timeout      : natural := 64;
    what         : string := ""
  );

  procedure tbf_wb_read (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal sel   : out std_logic_vector;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    variable data : out std_logic_vector;
    byte_sel     : std_logic_vector := "1111";
    timeout      : natural := 64;
    what         : string := ""
  );

  procedure tbf_wb_expect (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    expected     : std_logic_vector;
    mask         : std_logic_vector := "";
    what         : string := ""
  );

  procedure tbf_wb_expect (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    expected     : natural;
    what         : string := ""
  );

  procedure tbf_wb_expect (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal sel   : out std_logic_vector;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    expected     : std_logic_vector;
    mask         : std_logic_vector := "";
    what         : string := ""
  );

  procedure tbf_wb_expect (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal sel   : out std_logic_vector;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    expected     : natural;
    what         : string := ""
  );

end package tbf_wb_pkg;

package body tbf_wb_pkg is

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
      return "wb[0x" & f_hex8(addr) & "]";
    end if;
    return what;
  end function f_what;

  -- Beat i in the caller's index order ('left towards 'right).
  function f_at (data : t_tbf_wb_data; i : natural) return std_logic_vector is
  begin
    if data'ascending then
      return data(data'left + i);
    end if;
    return data(data'left - i);
  end function f_at;

  function f_at_int (data : integer_vector; i : natural) return integer is
  begin
    if data'ascending then
      return data(data'left + i);
    end if;
    return data(data'left - i);
  end function f_at_int;

  procedure p_put (variable data : out t_tbf_wb_data; i : natural; slv : std_logic_vector) is
  begin
    if data'ascending then
      data(data'left + i) := slv;
    else
      data(data'left - i) := slv;
    end if;
  end procedure p_put;

  -- Suspend on one rising edge and put the task context back. A raw wait lets
  -- another worker overwrite the shared name; the failure line would be blank.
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

  procedure tbf_wb_burst (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    we          : boolean;
    addr        : natural;
    wdata       : t_tbf_wb_data;
    sel         : std_logic_vector(3 downto 0);
    timeout     : natural;
    keep_task   : boolean;
    variable rdata : out t_tbf_wb_data;
    variable ok    : out boolean;
    pipelined   : boolean := false
  ) is
    constant c_n : natural := wdata'length;
    variable v_sent  : natural := 0;
    variable v_acks  : natural := 0;
    variable v_stall : natural := 0;
    variable v_we    : std_logic;
    variable v_beat  : natural;
    variable v_loc   : t_tbf_wb_data(0 to c_n - 1);
  begin
    ok := true;
    if c_n = 0 then
      m2s <= c_tbf_wb_idle;
      return;
    end if;
    if we then
      v_we := '1';
    else
      v_we := '0';
    end if;
    while v_acks < c_n loop
      if not (pipelined and c_n > 1) then
        -- Classic: present beat v_acks and hold it until its ack.
        if v_sent = v_acks then
          v_beat := addr + v_acks * 4;
          m2s <= (
            cyc   => '1',
            stb   => '1',
            we    => v_we,
            addr  => std_logic_vector(to_unsigned(v_beat, 32)),
            wdata => f_at(wdata, v_acks),
            sel   => sel
          );
          v_sent := v_sent + 1;
        end if;
      elsif v_sent < c_n then
        v_beat := addr + v_sent * 4;
        m2s <= (
          cyc   => '1',
          stb   => '1',
          we    => v_we,
          addr  => std_logic_vector(to_unsigned(v_beat, 32)),
          wdata => f_at(wdata, v_sent),
          sel   => sel
        );
        v_sent := v_sent + 1;
      else
        -- Pipelined burst: every request is out, only acks are pending.
        -- Keep the last address so a decoded slave still drives this ack.
        m2s <= (
          cyc   => '1',
          stb   => '0',
          we    => '0',
          addr  => std_logic_vector(to_unsigned(addr + (c_n - 1) * 4, 32)),
          wdata => (others => '0'),
          sel   => (others => '0')
        );
      end if;
      if keep_task then
        p_edge_keep_task(clk);
      else
        wait until rising_edge(clk);
      end if;
      if s2m.ack = '1' then
        v_loc(v_acks) := s2m.rdata;
        v_acks := v_acks + 1;
      else
        v_stall := v_stall + 1;
        if v_stall >= timeout then
          m2s <= c_tbf_wb_idle;
          ok := false;
          return;
        end if;
      end if;
    end loop;
    for i in 0 to c_n - 1 loop
      p_put(rdata, i, v_loc(i));
    end loop;
    m2s <= c_tbf_wb_idle;
  end procedure tbf_wb_burst;

  procedure p_fail_ack (addr : natural) is
  begin
    tbf_fail("wb ack timeout at addr 0x" & f_hex8(addr));
  end procedure p_fail_ack;

  procedure tbf_wb_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    data        : std_logic_vector(31 downto 0);
    timeout     : natural := 64;
    what        : string := "";
    sel         : std_logic_vector(3 downto 0) := "1111"
  ) is
    variable v_w  : t_tbf_wb_data(0 to 0);
    variable v_r  : t_tbf_wb_data(0 to 0);
    variable v_ok : boolean;
  begin
    v_w(0) := data;
    tbf_wb_burst(clk, m2s, s2m, true, addr, v_w, sel, timeout, true, v_r, v_ok);
    if not v_ok then
      p_fail_ack(addr);
    end if;
  end procedure tbf_wb_write;

  procedure tbf_wb_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    data        : natural;
    timeout     : natural := 64;
    what        : string := "";
    sel         : std_logic_vector(3 downto 0) := "1111"
  ) is
  begin
    tbf_wb_write(clk, m2s, s2m, addr, std_logic_vector(to_unsigned(data, 32)),
      timeout, what, sel);
  end procedure tbf_wb_write;

  procedure tbf_wb_read (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout     : natural := 64;
    what        : string := "";
    sel         : std_logic_vector(3 downto 0) := "1111"
  ) is
    variable v_w  : t_tbf_wb_data(0 to 0);
    variable v_r  : t_tbf_wb_data(0 to 0);
    variable v_ok : boolean;
  begin
    data := (others => 'X');
    v_w(0) := (others => '0');
    tbf_wb_burst(clk, m2s, s2m, false, addr, v_w, sel, timeout, true, v_r, v_ok);
    if v_ok then
      data := v_r(0);
    else
      p_fail_ack(addr);
    end if;
  end procedure tbf_wb_read;

  procedure tbf_wb_write_burst (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    data        : t_tbf_wb_data;
    sel         : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    pipelined   : boolean := false
  ) is
    variable v_r  : t_tbf_wb_data(data'range);
    variable v_ok : boolean;
  begin
    tbf_wb_burst(clk, m2s, s2m, true, addr, data, sel, timeout, true, v_r, v_ok, pipelined);
    if not v_ok then
      p_fail_ack(addr);
    end if;
  end procedure tbf_wb_write_burst;

  procedure tbf_wb_write_burst (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    data        : integer_vector;
    sel         : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    pipelined   : boolean := false
  ) is
    variable v_w : t_tbf_wb_data(0 to data'length - 1);
  begin
    for i in 0 to data'length - 1 loop
      v_w(i) := std_logic_vector(to_signed(f_at_int(data, i), 32));
    end loop;
    tbf_wb_write_burst(clk, m2s, s2m, addr, v_w, sel, timeout, what, pipelined);
  end procedure tbf_wb_write_burst;

  procedure tbf_wb_read_burst (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    variable data : out t_tbf_wb_data;
    sel         : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    pipelined   : boolean := false
  ) is
    variable v_w  : t_tbf_wb_data(0 to data'length - 1);
    variable v_ok : boolean;
  begin
    for i in v_w'range loop
      v_w(i) := (others => '0');
    end loop;
    tbf_wb_burst(clk, m2s, s2m, false, addr, v_w, sel, timeout, true, data, v_ok, pipelined);
    if not v_ok then
      p_fail_ack(addr);
    end if;
  end procedure tbf_wb_read_burst;

  procedure tbf_wb_read_burst (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    variable data : out integer_vector;
    sel         : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    pipelined   : boolean := false
  ) is
    variable v_r : t_tbf_wb_data(0 to data'length - 1);
  begin
    tbf_wb_read_burst(clk, m2s, s2m, addr, v_r, sel, timeout, what, pipelined);
    for i in 0 to data'length - 1 loop
      if data'ascending then
        data(data'left + i) := to_integer(signed(v_r(i)));
      else
        data(data'left - i) := to_integer(signed(v_r(i)));
      end if;
    end loop;
  end procedure tbf_wb_read_burst;

  procedure tbf_wb_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    expected    : std_logic_vector(31 downto 0);
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := ""
  ) is
    variable data : std_logic_vector(31 downto 0);
  begin
    tbf_wb_read(clk, m2s, s2m, addr, data, 64, what);
    check_eq(data and mask, expected and mask, f_what(addr, what));
  end procedure tbf_wb_expect;

  procedure tbf_wb_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_wb_m2s;
    signal s2m  : in  t_tbf_wb_s2m;
    addr        : natural;
    expected    : natural;
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := ""
  ) is
  begin
    tbf_wb_expect(clk, m2s, s2m, addr,
      std_logic_vector(to_unsigned(expected, 32)), mask, what);
  end procedure tbf_wb_expect;

  function f_fit_slv (v : std_logic_vector; len : natural) return std_logic_vector is
    variable b   : std_logic_vector(v'length - 1 downto 0);
    variable res : std_logic_vector(len - 1 downto 0) := (others => '0');
  begin
    if len = 0 then
      return res;
    end if;
    b := v;
    for i in 0 to len - 1 loop
      if i < b'length then
        res(i) := b(i);
      end if;
    end loop;
    return res;
  end function f_fit_slv;

  procedure tbf_wb_write (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal addr  : out std_logic_vector;
    signal wdata : out std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    data         : std_logic_vector;
    timeout      : natural := 64;
    what         : string := ""
  ) is
    variable v_stall : natural := 0;
  begin
    cyc   <= '1';
    stb   <= '1';
    we    <= '1';
    addr  <= std_logic_vector(to_unsigned(reg_addr, addr'length));
    wdata <= f_fit_slv(data, wdata'length);
    loop
      p_edge_keep_task(clk);
      if ack = '1' then
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        cyc   <= '0';
        stb   <= '0';
        we    <= '0';
        addr  <= (addr'range => '0');
        wdata <= (wdata'range => '0');
        p_fail_ack(reg_addr);
        return;
      end if;
    end loop;
    cyc   <= '0';
    stb   <= '0';
    we    <= '0';
    addr  <= (addr'range => '0');
    wdata <= (wdata'range => '0');
  end procedure tbf_wb_write;

  procedure tbf_wb_write (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal addr  : out std_logic_vector;
    signal wdata : out std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    data         : natural;
    timeout      : natural := 64;
    what         : string := ""
  ) is
  begin
    tbf_wb_write(
      clk, cyc, stb, we, addr, wdata, ack, reg_addr,
      std_logic_vector(to_unsigned(data, wdata'length)), timeout, what
    );
  end procedure tbf_wb_write;

  procedure tbf_wb_write (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal sel   : out std_logic_vector;
    signal addr  : out std_logic_vector;
    signal wdata : out std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    data         : std_logic_vector;
    byte_sel     : std_logic_vector := "1111";
    timeout      : natural := 64;
    what         : string := ""
  ) is
    variable v_stall : natural := 0;
  begin
    cyc   <= '1';
    stb   <= '1';
    we    <= '1';
    sel   <= f_fit_slv(byte_sel, sel'length);
    addr  <= std_logic_vector(to_unsigned(reg_addr, addr'length));
    wdata <= f_fit_slv(data, wdata'length);
    loop
      p_edge_keep_task(clk);
      if ack = '1' then
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        cyc   <= '0';
        stb   <= '0';
        we    <= '0';
        sel   <= (sel'range => '0');
        addr  <= (addr'range => '0');
        wdata <= (wdata'range => '0');
        p_fail_ack(reg_addr);
        return;
      end if;
    end loop;
    cyc   <= '0';
    stb   <= '0';
    we    <= '0';
    sel   <= (sel'range => '0');
    addr  <= (addr'range => '0');
    wdata <= (wdata'range => '0');
  end procedure tbf_wb_write;

  procedure tbf_wb_write (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal sel   : out std_logic_vector;
    signal addr  : out std_logic_vector;
    signal wdata : out std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    data         : natural;
    byte_sel     : std_logic_vector := "1111";
    timeout      : natural := 64;
    what         : string := ""
  ) is
  begin
    tbf_wb_write(
      clk, cyc, stb, we, sel, addr, wdata, ack, reg_addr,
      std_logic_vector(to_unsigned(data, wdata'length)), byte_sel, timeout, what
    );
  end procedure tbf_wb_write;

  procedure tbf_wb_read (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    variable data : out std_logic_vector;
    timeout      : natural := 64;
    what         : string := ""
  ) is
    variable v_stall : natural := 0;
  begin
    data := (data'range => 'X');
    cyc  <= '1';
    stb  <= '1';
    we   <= '0';
    addr <= std_logic_vector(to_unsigned(reg_addr, addr'length));
    loop
      p_edge_keep_task(clk);
      if ack = '1' then
        data := f_fit_slv(rdata, data'length);
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        cyc  <= '0';
        stb  <= '0';
        we   <= '0';
        addr <= (addr'range => '0');
        p_fail_ack(reg_addr);
        return;
      end if;
    end loop;
    cyc  <= '0';
    stb  <= '0';
    we   <= '0';
    addr <= (addr'range => '0');
  end procedure tbf_wb_read;

  procedure tbf_wb_read (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal sel   : out std_logic_vector;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    variable data : out std_logic_vector;
    byte_sel     : std_logic_vector := "1111";
    timeout      : natural := 64;
    what         : string := ""
  ) is
    variable v_stall : natural := 0;
  begin
    data := (data'range => 'X');
    cyc  <= '1';
    stb  <= '1';
    we   <= '0';
    sel  <= f_fit_slv(byte_sel, sel'length);
    addr <= std_logic_vector(to_unsigned(reg_addr, addr'length));
    loop
      p_edge_keep_task(clk);
      if ack = '1' then
        data := f_fit_slv(rdata, data'length);
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        cyc  <= '0';
        stb  <= '0';
        we   <= '0';
        sel  <= (sel'range => '0');
        addr <= (addr'range => '0');
        p_fail_ack(reg_addr);
        return;
      end if;
    end loop;
    cyc  <= '0';
    stb  <= '0';
    we   <= '0';
    sel  <= (sel'range => '0');
    addr <= (addr'range => '0');
  end procedure tbf_wb_read;

  procedure tbf_wb_expect (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    expected     : std_logic_vector;
    mask         : std_logic_vector := "";
    what         : string := ""
  ) is
    variable got : std_logic_vector(rdata'length - 1 downto 0);
    variable exp : std_logic_vector(rdata'length - 1 downto 0);
    variable msk : std_logic_vector(rdata'length - 1 downto 0);
  begin
    tbf_wb_read(clk, cyc, stb, we, addr, rdata, ack, reg_addr, got, 64, what);
    exp := f_fit_slv(expected, rdata'length);
    if mask'length = 0 then
      check_eq(got, exp, f_what(reg_addr, what));
    else
      msk := f_fit_slv(mask, rdata'length);
      check_eq(got and msk, exp and msk, f_what(reg_addr, what));
    end if;
  end procedure tbf_wb_expect;

  procedure tbf_wb_expect (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    expected     : natural;
    what         : string := ""
  ) is
  begin
    tbf_wb_expect(
      clk, cyc, stb, we, addr, rdata, ack, reg_addr,
      std_logic_vector(to_unsigned(expected, rdata'length)), "", what
    );
  end procedure tbf_wb_expect;

  procedure tbf_wb_expect (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal sel   : out std_logic_vector;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    expected     : std_logic_vector;
    mask         : std_logic_vector := "";
    what         : string := ""
  ) is
    variable got : std_logic_vector(rdata'length - 1 downto 0);
    variable exp : std_logic_vector(rdata'length - 1 downto 0);
    variable msk : std_logic_vector(rdata'length - 1 downto 0);
  begin
    tbf_wb_read(clk, cyc, stb, we, sel, addr, rdata, ack, reg_addr, got, "1111", 64, what);
    exp := f_fit_slv(expected, rdata'length);
    if mask'length = 0 then
      check_eq(got, exp, f_what(reg_addr, what));
    else
      msk := f_fit_slv(mask, rdata'length);
      check_eq(got and msk, exp and msk, f_what(reg_addr, what));
    end if;
  end procedure tbf_wb_expect;

  procedure tbf_wb_expect (
    signal clk   : in  std_logic;
    signal cyc   : out std_logic;
    signal stb   : out std_logic;
    signal we    : out std_logic;
    signal sel   : out std_logic_vector;
    signal addr  : out std_logic_vector;
    signal rdata : in  std_logic_vector;
    signal ack   : in  std_logic;
    reg_addr     : natural;
    expected     : natural;
    what         : string := ""
  ) is
  begin
    tbf_wb_expect(
      clk, cyc, stb, we, sel, addr, rdata, ack, reg_addr,
      std_logic_vector(to_unsigned(expected, rdata'length)), "", what
    );
  end procedure tbf_wb_expect;

end package body tbf_wb_pkg;
