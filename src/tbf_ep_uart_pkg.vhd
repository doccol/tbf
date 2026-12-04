--------------------------------------------------------------------------------
-- tbf_ep_uart_pkg.vhd
-- UART link-layer endpoints (library tbf). One concurrent procedure call is
-- one process. TX and RX use different endpoint names and command FIFOs.
-- Python codecs own framing above bytes; this package is the wire only.
-- Analyse after tbf_uart_pkg and tbf_ep_pkg.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_uart_pkg.all;

package tbf_ep_uart_pkg is

  procedure tbf_ep_uart_tx (
    name      : string;
    signal clk : in std_logic;
    signal tx  : out std_logic;
    bit_time  : time;
    signal ep_done : out std_logic;
    parity    : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits : natural := 1
  );

  procedure tbf_ep_uart_rx (
    name      : string;
    signal clk : in std_logic;
    signal rx  : in std_logic;
    bit_time  : time;
    signal ep_done : out std_logic;
    parity    : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits : natural := 1
  );

end package tbf_ep_uart_pkg;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_uart_pkg.all;

package body tbf_ep_uart_pkg is

  constant c_q_slots : natural := 8;
  constant c_q_depth : natural := 256;
  constant c_q_name  : natural := 24;

  type t_rxq is protected
    procedure push (name : string; val : integer);
    impure function len (name : string) return natural;
    impure function pop (name : string) return integer;
    procedure clear (name : string);
  end protected t_rxq;

  type t_rxq is protected body
    type t_mem is array (0 to c_q_depth - 1) of integer;
    type t_slot is record
      used : boolean;
      nam  : string(1 to c_q_name);
      nlen : natural;
      mem  : t_mem;
      hd   : natural;
      cnt  : natural;
    end record;
    type t_slots is array (0 to c_q_slots - 1) of t_slot;
    variable s : t_slots := (
      others => (
        used => false,
        nam  => (others => ' '),
        nlen => 0,
        mem  => (others => 0),
        hd   => 0,
        cnt  => 0
      )
    );

    impure function slot (name : string) return natural is
      variable k   : natural;
      variable key : string(1 to c_q_name) := (others => ' ');
    begin
      k := name'length;
      if k > c_q_name then
        k := c_q_name;
      end if;
      for i in 1 to k loop
        key(i) := name(name'left + i - 1);
      end loop;
      for i in 0 to c_q_slots - 1 loop
        if s(i).used and s(i).nlen = k and s(i).nam = key then
          return i;
        end if;
      end loop;
      for i in 0 to c_q_slots - 1 loop
        if not s(i).used then
          s(i).used := true;
          s(i).nam := key;
          s(i).nlen := k;
          s(i).hd := 0;
          s(i).cnt := 0;
          return i;
        end if;
      end loop;
      tbf_fail("tbf_ep_uart: rx queue full");
      return 0;
    end function slot;

    procedure push (name : string; val : integer) is
      variable i : natural;
      variable w : natural;
    begin
      i := slot(name);
      if s(i).cnt >= c_q_depth then
        tbf_fail("tbf_ep_uart: rx queue overflow");
        return;
      end if;
      w := (s(i).hd + s(i).cnt) mod c_q_depth;
      s(i).mem(w) := val;
      s(i).cnt := s(i).cnt + 1;
    end procedure push;

    impure function len (name : string) return natural is
    begin
      return s(slot(name)).cnt;
    end function len;

    impure function pop (name : string) return integer is
      variable i : natural;
      variable v : integer;
    begin
      i := slot(name);
      if s(i).cnt = 0 then
        return -1;
      end if;
      v := s(i).mem(s(i).hd);
      s(i).hd := (s(i).hd + 1) mod c_q_depth;
      s(i).cnt := s(i).cnt - 1;
      return v;
    end function pop;

    procedure clear (name : string) is
      variable i : natural;
    begin
      i := slot(name);
      s(i).hd := 0;
      s(i).cnt := 0;
    end procedure clear;
  end protected body t_rxq;

  shared variable g_rxq : t_rxq;

  procedure p_one_byte (
    raw : std_logic_vector;
    i   : natural;
    b   : out std_logic_vector(7 downto 0)
  ) is
    variable x : std_logic_vector(raw'length - 1 downto 0);
  begin
    x := raw;
    b := x(x'left - 8 * i downto x'left - 8 * i - 7);
  end procedure p_one_byte;

  procedure p_send_bytes (
    name      : string;
    signal tx : out std_logic;
    raw       : std_logic_vector;
    bit_time  : time;
    parity    : t_tbf_uart_parity;
    stop_bits : natural;
    stop_lvl  : std_logic
  ) is
    variable nb : natural;
    variable b  : std_logic_vector(7 downto 0);
  begin
    if raw'length = 0 then
      return;
    end if;
    if raw'length mod 8 /= 0 then
      tbf_fail(name & " tx hex length");
      return;
    end if;
    nb := raw'length / 8;
    for i in 0 to nb - 1 loop
      p_one_byte(raw, i, b);
      tbf_ep_post(name, "tx", to_integer(unsigned(b)));
      tbf_uart_send(tx, b, bit_time, parity, stop_bits, stop_lvl);
    end loop;
  end procedure p_send_bytes;

  procedure p_tx_cmd (
    name      : string;
    signal tx : out std_logic;
    cmd       : string;
    bit_time  : time;
    parity    : t_tbf_uart_parity;
    stop_bits : natural
  ) is
    constant op : string := tbf_ep_token(cmd, 0);
    variable gap_ns : integer;
  begin
    if op = "tx" then
      p_send_bytes(name, tx, tbf_ep_bytes(cmd, 1), bit_time, parity, stop_bits, '1');
    elsif op = "tx_bad_stop" then
      p_send_bytes(name, tx, tbf_ep_bytes(cmd, 1), bit_time, parity, stop_bits, '0');
    elsif op = "gap" then
      gap_ns := tbf_ep_int(cmd, 1, 0);
      tx <= '1';
      if gap_ns > 0 then
        wait for gap_ns * 1 ns;
      end if;
    else
      tbf_fail(name & " unknown cmd " & op);
    end if;
  end procedure p_tx_cmd;

  procedure tbf_ep_uart_tx (
    name      : string;
    signal clk : in std_logic;
    signal tx  : out std_logic;
    bit_time  : time;
    signal ep_done : out std_logic;
    parity    : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits : natural := 1
  ) is
  begin
    tx <= '1';
    loop
      tbf_ep_wait_pending(name, clk);
      if tbf_ep_pending(name) > 0 then
        tbf_ep_busy(name, true);
        p_tx_cmd(name, tx, tbf_ep_take(name), bit_time, parity, stop_bits);
        tbf_ep_busy(name, false);
        tbf_ep_done(ep_done);
      end if;
    end loop;
  end procedure tbf_ep_uart_tx;

  procedure tbf_ep_uart_rx (
    name      : string;
    signal clk : in std_logic;
    signal rx  : in std_logic;
    bit_time  : time;
    signal ep_done : out std_logic;
    parity    : t_tbf_uart_parity := UART_PARITY_NONE;
    stop_bits : natural := 1
  ) is
    variable prev    : std_logic := '1';
    variable active  : boolean := false;
    variable t_edge  : time := 0 ns;
    variable bitn    : integer := 0;
    variable got     : std_logic_vector(7 downto 0) := (others => '0');
    variable ferr    : boolean := false;
    variable lastb   : integer;
    variable stop0   : integer;
    variable seen    : natural := 0;

    procedure p_sample is
      variable due : time;
      variable b   : std_logic;
      variable val : integer;
    begin
      if parity = UART_PARITY_NONE then
        stop0 := 9;
        lastb := 8 + stop_bits;
      else
        stop0 := 10;
        lastb := 9 + stop_bits;
      end if;
      if not active then
        if prev = '1' and rx = '0' then
          active := true;
          t_edge := now;
          bitn := 0;
          ferr := false;
          got := (others => '0');
        end if;
      else
        due := t_edge + bitn * bit_time + bit_time / 2;
        if now >= due then
          b := rx;
          if bitn = 0 then
            if b /= '0' then
              active := false;
            end if;
          elsif bitn >= 1 and bitn <= 8 then
            got(bitn - 1) := b;
          elsif bitn >= stop0 then
            if b /= '1' then
              ferr := true;
            end if;
            if bitn = lastb then
              val := to_integer(unsigned(got));
              tbf_ep_post(name, "rx", val);
              g_rxq.push(name, val);
              seen := seen + 1;
              if ferr then
                tbf_ep_post(name, "frame_err", 0);
              end if;
              active := false;
            end if;
          end if;
          if active then
            bitn := bitn + 1;
          end if;
        end if;
      end if;
      prev := rx;
    end procedure p_sample;

    procedure p_expect (cmd : string) is
      constant raw : std_logic_vector := tbf_ep_bytes(cmd, 1);
      constant nb  : natural := raw'length / 8;
      variable expb : std_logic_vector(7 downto 0);
      variable act  : integer;
      variable idx  : natural := 0;
      variable deadline : time;
    begin
      if raw'length = 0 or raw'length mod 8 /= 0 then
        tbf_fail(name & " expect hex length");
        return;
      end if;
      deadline := now + tbf_ep_int(cmd, 2, 0) * 1 ns;
      while idx < nb loop
        if g_rxq.len(name) > 0 then
          p_one_byte(raw, idx, expb);
          act := g_rxq.pop(name);
          if act /= to_integer(unsigned(expb)) then
            tbf_fail(name & " expect byte " & tbf_str(idx)
              & " expected " & tbf_str(to_integer(unsigned(expb)))
              & " actual " & tbf_str(act));
            return;
          end if;
          idx := idx + 1;
        elsif now >= deadline then
          p_one_byte(raw, idx, expb);
          tbf_fail(name & " expect byte " & tbf_str(idx)
            & " expected " & tbf_str(to_integer(unsigned(expb)))
            & " actual none");
          return;
        else
          wait until rising_edge(clk);
          p_sample;
        end if;
      end loop;
      check_true(true, name & " expect");
    end procedure p_expect;

    procedure p_expect_none (cmd : string) is
      constant base : natural := seen;
      variable deadline : time;
    begin
      deadline := now + tbf_ep_int(cmd, 1, 0) * 1 ns;
      loop
        wait until rising_edge(clk);
        p_sample;
        if seen /= base then
          tbf_fail(name & " expect_none byte arrived");
          return;
        end if;
        exit when now >= deadline;
      end loop;
      check_true(true, name & " expect_none");
    end procedure p_expect_none;

    procedure p_rx_cmd (cmd : string) is
      constant op : string := tbf_ep_token(cmd, 0);
    begin
      if op = "expect" then
        p_expect(cmd);
      elsif op = "expect_none" then
        p_expect_none(cmd);
      elsif op = "flush" then
        g_rxq.clear(name);
      else
        tbf_fail(name & " unknown cmd " & op);
      end if;
    end procedure p_rx_cmd;

  begin
    loop
      wait until rising_edge(clk);
      p_sample;
      if tbf_ep_pending(name) > 0 then
        tbf_ep_busy(name, true);
        p_rx_cmd(tbf_ep_take(name));
        tbf_ep_busy(name, false);
        tbf_ep_done(ep_done);
      end if;
    end loop;
  end procedure tbf_ep_uart_rx;

end package body tbf_ep_uart_pkg;
