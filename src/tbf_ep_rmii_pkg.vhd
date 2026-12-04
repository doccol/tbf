--------------------------------------------------------------------------------
-- tbf_ep_rmii_pkg.vhd
-- PHY-side RMII endpoints (library tbf). One concurrent procedure call is
-- one process. The transmitter and the receiver use different endpoint names
-- and command FIFOs. Python codecs own Ethernet / ARP / IPv4 / UDP / ICMP
-- framing; this package is the wire: 50 MHz REF_CLK, 2-bit dibits LSB-first,
-- preamble, SFD and FCS (CRC-32/ISO-HDLC). It does not pad; the codec pads
-- to 60 bytes when the DUT requires a legal Ethernet length.
--
-- Transmitter (drives the DUT's RXD and CRS_DV):
--   tx <hexbytes>            preamble, SFD, payload, FCS, then IPG
--   tx blob:<id>             same, payload taken from tbf_blob_pkg
--   tx_bad_crc <hexbytes>    same, FCS inverted
--   tx_bad_crc blob:<id>     same, FCS inverted
--   gap <dibits>             CRS_DV low, RXD "00" for that many clocks
-- Posts <name>.sfd (val=0) after the SFD dibits, then <name>.frame
-- (val=payload bytes, blob_id of the payload) after the FCS.
--
-- Receiver (samples the DUT's TXD and TX_EN), always listening:
--   expect <hexbytes> <timeout_ns>
--   expect blob:<id> <timeout_ns>
--                            one frame, preamble/SFD/FCS stripped; a bad
--                            preamble, a bad CRC, a mismatch or a timeout
--                            calls tbf_fail. A pass counts as a check.
--   expect_none <ns>         tbf_fail if a frame ends in that window
--   flush                    drop queued frames
-- Posts <name>.sfd at the captured SFD, <name>.frame val=payload bytes
-- (and a blob_id for the payload) when TX_EN falls, <name>.crc_err or
-- <name>.preamble_err when those fail.
-- Analyse after tbf_blob_pkg.
-- Every posted frame is also appended to tbf_rmii_frames.jsonl in the
-- simulator working directory (portable text, no FCS) so `tbf run` can
-- write a Wireshark .pcapng without TBF_CAP_NET.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

package tbf_ep_rmii_pkg is

  procedure tbf_ep_rmii_tx (
    name        : string;
    signal clk  : in  std_logic;
    signal rxd  : out std_logic_vector(1 downto 0);
    signal crs_dv : out std_logic;
    signal ep_done : out std_logic;
    ipg_dibits  : natural := 48
  );

  procedure tbf_ep_rmii_rx (
    name       : string;
    signal clk : in  std_logic;
    signal txd : in  std_logic_vector(1 downto 0);
    signal tx_en : in std_logic;
    signal ep_done : out std_logic
  );

end package tbf_ep_rmii_pkg;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_hal_pkg.all;
use tbf.tbf_blob_pkg.all;
use tbf.tbf_ep_pkg.all;

package body tbf_ep_rmii_pkg is

  constant c_max_bytes : natural := 2048;
  constant c_q_slots   : natural := 8;
  constant c_q_depth   : natural := 8;
  constant c_q_name    : natural := 24;
  constant c_frame_log : string := "tbf_rmii_frames.jsonl";
  constant c_hex : string := "0123456789abcdef";

  type t_bytes is array (0 to c_max_bytes - 1) of std_logic_vector(7 downto 0);

  type t_frm is record
    len     : natural;
    crc_ok  : boolean;
    pre_ok  : boolean;
    data    : t_bytes;
  end record;

  function f_hex_byte (b : std_logic_vector(7 downto 0)) return string is
  begin
    return c_hex(to_integer(unsigned(b(7 downto 4))) + 1)
         & c_hex(to_integer(unsigned(b(3 downto 0))) + 1);
  end function f_hex_byte;

  function f_hex_bytes (data : t_bytes; n : natural) return string is
    variable s : string(1 to 2 * n);
  begin
    if n = 0 then
      return "";
    end if;
    for i in 0 to n - 1 loop
      s(2 * i + 1 to 2 * i + 2) := f_hex_byte(data(i));
    end loop;
    return s;
  end function f_hex_bytes;

  impure function f_ns_now return string is
    variable t : time;
  begin
    t := now;
    if t > 2_147_483_647 ns then
      return integer'image(2_147_483_647);
    end if;
    return integer'image(integer(t / 1 ns));
  end function f_ns_now;

  type t_frame_log is protected
    procedure append (src : string; dir : string; data : t_bytes; n : natural);
  end protected;

  type t_frame_log is protected body
    file f : text;
    variable opened : boolean := false;

    procedure append (src : string; dir : string; data : t_bytes; n : natural) is
      variable l : line;
    begin
      if not opened then
        file_open(f, c_frame_log, write_mode);
        opened := true;
      end if;
      write(l, string'("t_ns="));
      write(l, f_ns_now);
      write(l, string'(" src="));
      write(l, src);
      write(l, string'(" dir="));
      write(l, dir);
      write(l, string'(" len="));
      write(l, integer'image(n));
      write(l, string'(" hex="));
      if n > 0 then
        write(l, f_hex_bytes(data, n));
      end if;
      writeline(f, l);
    end procedure append;
  end protected body;

  shared variable g_frame_log : t_frame_log;

  procedure p_log_frame (src : string; dir : string; data : t_bytes; n : natural) is
  begin
    g_frame_log.append(src, dir, data, n);
  end procedure p_log_frame;


  type t_rxq is protected
    procedure push (name : string; frm : t_frm);
    impure function len (name : string) return natural;
    impure function pop (name : string) return t_frm;
    procedure clear (name : string);
  end protected t_rxq;

  type t_rxq is protected body
    type t_mem is array (0 to c_q_depth - 1) of t_frm;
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
        mem  => (others => (len => 0, crc_ok => false, pre_ok => false, data => (others => (others => '0')))),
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
          s(i).nam  := key;
          s(i).nlen := k;
          s(i).hd   := 0;
          s(i).cnt  := 0;
          return i;
        end if;
      end loop;
      tbf_fail("tbf_ep_rmii: rx queue full");
      return 0;
    end function slot;

    procedure push (name : string; frm : t_frm) is
      variable i : natural;
      variable w : natural;
    begin
      i := slot(name);
      if s(i).cnt >= c_q_depth then
        tbf_fail("tbf_ep_rmii: rx queue overflow");
        return;
      end if;
      w := (s(i).hd + s(i).cnt) mod c_q_depth;
      s(i).mem(w) := frm;
      s(i).cnt := s(i).cnt + 1;
    end procedure push;

    impure function len (name : string) return natural is
    begin
      return s(slot(name)).cnt;
    end function len;

    impure function pop (name : string) return t_frm is
      variable i : natural;
      variable v : t_frm;
    begin
      i := slot(name);
      if s(i).cnt = 0 then
        v.len    := 0;
        v.crc_ok := false;
        v.pre_ok := false;
        v.data   := (others => (others => '0'));
        return v;
      end if;
      v := s(i).mem(s(i).hd);
      s(i).hd  := (s(i).hd + 1) mod c_q_depth;
      s(i).cnt := s(i).cnt - 1;
      return v;
    end function pop;

    procedure clear (name : string) is
      variable i : natural;
    begin
      i := slot(name);
      s(i).hd  := 0;
      s(i).cnt := 0;
    end procedure clear;
  end protected body t_rxq;

  shared variable g_rxq : t_rxq;

  function f_crc_step (
    c_in : std_logic_vector(31 downto 0);
    b    : std_logic_vector(7 downto 0)
  ) return std_logic_vector is
    variable c   : std_logic_vector(31 downto 0) := c_in xor (x"000000" & b);
    variable lsb : std_logic;
  begin
    for bitn in 0 to 7 loop
      lsb := c(0);
      c   := '0' & c(31 downto 1);
      if lsb = '1' then
        c := c xor x"EDB88320";
      end if;
    end loop;
    return c;
  end function f_crc_step;

  function f_crc32 (data : t_bytes; n : natural) return std_logic_vector is
    variable c : std_logic_vector(31 downto 0) := (others => '1');
  begin
    for i in 0 to n - 1 loop
      c := f_crc_step(c, data(i));
    end loop;
    return not c;
  end function f_crc32;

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

  procedure p_load_bytes (
    raw      : std_logic_vector;
    variable data : out t_bytes;
    variable n    : out natural
  ) is
    variable b : std_logic_vector(7 downto 0);
  begin
    n := 0;
    data := (others => (others => '0'));
    if raw'length = 0 then
      return;
    end if;
    if raw'length mod 8 /= 0 then
      tbf_fail("tbf_ep_rmii: hex length is not a whole number of bytes");
      return;
    end if;
    n := raw'length / 8;
    if n > c_max_bytes - 4 then
      tbf_fail("tbf_ep_rmii: frame longer than " & tbf_str(c_max_bytes - 4) & " bytes");
      n := 0;
      return;
    end if;
    for i in 0 to n - 1 loop
      p_one_byte(raw, i, b);
      data(i) := b;
    end loop;
  end procedure p_load_bytes;

  procedure p_from_u8 (
    buf       : t_tbf_u8;
    cnt       : natural;
    variable data : out t_bytes;
    variable n    : out natural
  ) is
  begin
    n := 0;
    data := (others => (others => '0'));
    if cnt = 0 then
      return;
    end if;
    if cnt > c_max_bytes - 4 then
      tbf_fail("tbf_ep_rmii: frame longer than " & tbf_str(c_max_bytes - 4) & " bytes");
      return;
    end if;
    n := cnt;
    for i in 0 to n - 1 loop
      data(i) := std_logic_vector(to_unsigned(buf(buf'low + i), 8));
    end loop;
  end procedure p_from_u8;

  procedure p_load_payload (
    cmd       : string;
    variable data : out t_bytes;
    variable n    : out natural
  ) is
    constant tok : string := tbf_ep_token(cmd, 1);
    variable id  : integer;
    variable buf : t_tbf_u8(0 to c_max_bytes - 1);
    variable st  : integer;
    variable cnt : natural;
  begin
    n := 0;
    data := (others => (others => '0'));
    if tbf_blob_is_ref(tok) then
      id := tbf_blob_ref_id(tok);
      tbf_blob_get(id, buf, cnt, st);
      if st /= TBF_HAL_OK then
        tbf_fail("tbf_ep_rmii: cannot read " & tok);
        return;
      end if;
      p_from_u8(buf, cnt, data, n);
    else
      p_load_bytes(tbf_ep_bytes(cmd, 1), data, n);
    end if;
  end procedure p_load_payload;

  procedure p_post_frame (name : string; data : t_bytes; n : natural; kind : string) is
    variable buf : t_tbf_u8(0 to c_max_bytes - 1);
    variable id  : integer := 0;
  begin
    if n > 0 then
      for i in 0 to n - 1 loop
        buf(i) := to_integer(unsigned(data(i)));
      end loop;
      id := tbf_blob_put(buf(0 to n - 1));
    end if;
    tbf_ep_post(name, kind, n, id);
  end procedure p_post_frame;

  procedure tbf_ep_rmii_tx (
    name        : string;
    signal clk  : in  std_logic;
    signal rxd  : out std_logic_vector(1 downto 0);
    signal crs_dv : out std_logic;
    signal ep_done : out std_logic;
    ipg_dibits  : natural := 48
  ) is

    procedure p_tick is
    begin
      wait until rising_edge(clk);
      wait for 1 ns;
    end procedure p_tick;

    procedure p_dibit (d : std_logic_vector(1 downto 0); crs : std_logic) is
    begin
      p_tick;
      rxd    <= d;
      crs_dv <= crs;
    end procedure p_dibit;

    procedure p_byte (b : std_logic_vector(7 downto 0)) is
    begin
      for k in 0 to 3 loop
        p_dibit(b(2 * k + 1 downto 2 * k), '1');
      end loop;
    end procedure p_byte;

    procedure p_send (cmd : string; bad_crc : boolean) is
      constant tok  : string := tbf_ep_token(cmd, 1);
      variable data : t_bytes;
      variable n    : natural;
      variable fcs  : std_logic_vector(31 downto 0);
    begin
      p_load_payload(cmd, data, n);
      if n = 0 and tok'length /= 0 then
        return;
      end if;
      fcs := f_crc32(data, n);
      if bad_crc then
        fcs := not fcs;
      end if;
      for i in 0 to 6 loop
        p_byte(x"55");
      end loop;
      p_byte(x"D5");
      tbf_ep_post(name, "sfd", 0);
      for i in 0 to n - 1 loop
        p_byte(data(i));
      end loop;
      p_byte(fcs(7 downto 0));
      p_byte(fcs(15 downto 8));
      p_byte(fcs(23 downto 16));
      p_byte(fcs(31 downto 24));
      p_post_frame(name, data, n, "frame");
      p_log_frame(name, "tx", data, n);
      for i in 1 to ipg_dibits loop
        p_dibit("00", '0');
      end loop;
    end procedure p_send;

    procedure p_gap (cmd : string) is
      variable n : integer;
    begin
      n := tbf_ep_int(cmd, 1, 0);
      if n < 0 then
        n := 0;
      end if;
      for i in 1 to n loop
        p_dibit("00", '0');
      end loop;
    end procedure p_gap;

    procedure p_tx_cmd (cmd : string) is
      constant op : string := tbf_ep_token(cmd, 0);
    begin
      if op = "tx" then
        p_send(cmd, false);
      elsif op = "tx_bad_crc" then
        p_send(cmd, true);
      elsif op = "gap" then
        p_gap(cmd);
      else
        tbf_fail(name & " unknown cmd " & op);
      end if;
    end procedure p_tx_cmd;

  begin
    rxd    <= "00";
    crs_dv <= '0';
    loop
      tbf_ep_wait_pending(name, clk);
      if tbf_ep_pending(name) > 0 then
        tbf_ep_busy(name, true);
        p_tx_cmd(tbf_ep_take(name));
        tbf_ep_busy(name, false);
        tbf_ep_done(ep_done);
      end if;
    end loop;
  end procedure tbf_ep_rmii_tx;

  procedure tbf_ep_rmii_rx (
    name       : string;
    signal clk : in  std_logic;
    signal txd : in  std_logic_vector(1 downto 0);
    signal tx_en : in std_logic;
    signal ep_done : out std_logic
  ) is
    variable prev_en : std_logic := '0';
    variable active  : boolean := false;
    variable dib     : natural := 0;
    variable nb      : natural := 0;
    variable raw     : t_bytes := (others => (others => '0'));
    variable byte    : std_logic_vector(7 downto 0) := (others => '0');
    variable seen    : natural := 0;
    variable saw_sfd : boolean := false;

    procedure p_finish is
      variable frm  : t_frm;
      variable sfd  : integer := -1;
      variable fcs  : std_logic_vector(31 downto 0);
      variable got  : std_logic_vector(31 downto 0);
      variable pay  : natural;
    begin
      frm.len    := 0;
      frm.crc_ok := false;
      frm.pre_ok := false;
      frm.data   := (others => (others => '0'));
      if dib /= 0 then
        tbf_ep_post(name, "preamble_err", nb);
        g_rxq.push(name, frm);
        seen := seen + 1;
        return;
      end if;
      for i in 0 to nb - 1 loop
        if raw(i) = x"D5" and (i = 0 or raw(i - 1) = x"55") then
          sfd := i;
          exit;
        elsif raw(i) /= x"55" then
          exit;
        end if;
      end loop;
      if sfd < 0 or nb < sfd + 1 + 4 then
        tbf_ep_post(name, "preamble_err", nb);
        g_rxq.push(name, frm);
        seen := seen + 1;
        return;
      end if;
      frm.pre_ok := true;
      pay := nb - (sfd + 1) - 4;
      if pay > c_max_bytes then
        pay := c_max_bytes;
      end if;
      frm.len := pay;
      for i in 0 to pay - 1 loop
        frm.data(i) := raw(sfd + 1 + i);
      end loop;
      fcs := f_crc32(frm.data, pay);
      got := raw(sfd + 1 + pay + 3) & raw(sfd + 1 + pay + 2)
           & raw(sfd + 1 + pay + 1) & raw(sfd + 1 + pay);
      frm.crc_ok := got = fcs;
      if not frm.crc_ok then
        tbf_ep_post(name, "crc_err", pay);
      end if;
      p_post_frame(name, frm.data, pay, "frame");
      p_log_frame(name, "rx", frm.data, pay);
      g_rxq.push(name, frm);
      seen := seen + 1;
    end procedure p_finish;

    procedure p_sample is
    begin
      if tx_en = '1' then
        if not active then
          active  := true;
          saw_sfd := false;
          dib     := 0;
          nb      := 0;
          raw     := (others => (others => '0'));
          byte    := (others => '0');
        end if;
        if nb < c_max_bytes then
          byte(2 * dib + 1 downto 2 * dib) := txd;
          if dib = 3 then
            raw(nb) := byte;
            if (not saw_sfd) and byte = x"D5" and (nb = 0 or raw(nb - 1) = x"55") then
              tbf_ep_post(name, "sfd", 0);
              saw_sfd := true;
            end if;
            nb   := nb + 1;
            dib  := 0;
            byte := (others => '0');
          else
            dib := dib + 1;
          end if;
        end if;
      elsif active then
        p_finish;
        active := false;
      end if;
      prev_en := tx_en;
    end procedure p_sample;

    procedure p_expect (cmd : string) is
      variable exp_data : t_bytes;
      variable exp_n    : natural;
      variable act      : t_frm;
      variable deadline : time;
    begin
      p_load_payload(cmd, exp_data, exp_n);
      deadline := now + tbf_ep_int(cmd, 2, 0) * 1 ns;
      loop
        if g_rxq.len(name) > 0 then
          act := g_rxq.pop(name);
          if not act.pre_ok then
            tbf_fail(name & " expect preamble/SFD");
            return;
          end if;
          if not act.crc_ok then
            tbf_fail(name & " expect CRC");
            return;
          end if;
          if act.len /= exp_n then
            tbf_fail(name & " expect length expected " & tbf_str(exp_n)
              & " actual " & tbf_str(act.len));
            return;
          end if;
          for i in 0 to exp_n - 1 loop
            if act.data(i) /= exp_data(i) then
              tbf_fail(name & " expect byte " & tbf_str(i)
                & " expected " & tbf_ep_hex(exp_data(i))
                & " actual " & tbf_ep_hex(act.data(i)));
              return;
            end if;
          end loop;
          check_true(true, name & " expect");
          return;
        elsif now >= deadline then
          tbf_fail(name & " expect timeout");
          return;
        else
          wait until rising_edge(clk);
          p_sample;
        end if;
      end loop;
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
          tbf_fail(name & " expect_none frame arrived");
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
  end procedure tbf_ep_rmii_rx;

end package body tbf_ep_rmii_pkg;
