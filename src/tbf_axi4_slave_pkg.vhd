--------------------------------------------------------------------------------
-- tbf_axi4_slave_pkg.vhd
-- 32-bit AXI4 (burst) read/write slave responder backed by tbf_mem_pkg.
-- Supports FIXED ("00"), INCR ("01"), and WRAP ("10") bursts on AW/W/B and
-- AR/R channels, narrow & unaligned transfers (awsize/arsize 0=1B, 1=2B, 2=4B),
-- optional 4-slot out-of-order read ID reordering (ooo_mode => true, preserving
-- same-ID ordering), byte strobes (wstrb), configurable wr_lat/rd_lat, optional
-- base offset, and DECERR on out-of-range addresses.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.tbf_pkg.all;
use work.tbf_axil_pkg.all;
use work.tbf_mem_pkg.all;

package tbf_axi4_slave_pkg is

  constant c_axi4_burst_fixed : std_logic_vector(1 downto 0) := "00";
  constant c_axi4_burst_incr  : std_logic_vector(1 downto 0) := "01";
  constant c_axi4_burst_wrap  : std_logic_vector(1 downto 0) := "10";

  type t_tbf_axi4_m2s is record
    awid    : std_logic_vector(3 downto 0);
    awaddr  : std_logic_vector(31 downto 0);
    awlen   : std_logic_vector(7 downto 0);
    awsize  : std_logic_vector(2 downto 0);
    awburst : std_logic_vector(1 downto 0);
    awvalid : std_logic;
    wdata   : std_logic_vector(31 downto 0);
    wstrb   : std_logic_vector(3 downto 0);
    wlast   : std_logic;
    wvalid  : std_logic;
    bready  : std_logic;
    arid    : std_logic_vector(3 downto 0);
    araddr  : std_logic_vector(31 downto 0);
    arlen   : std_logic_vector(7 downto 0);
    arsize  : std_logic_vector(2 downto 0);
    arburst : std_logic_vector(1 downto 0);
    arvalid : std_logic;
    rready  : std_logic;
  end record t_tbf_axi4_m2s;

  type t_tbf_axi4_s2m is record
    awready : std_logic;
    wready  : std_logic;
    bid     : std_logic_vector(3 downto 0);
    bresp   : std_logic_vector(1 downto 0);
    bvalid  : std_logic;
    arready : std_logic;
    rid     : std_logic_vector(3 downto 0);
    rdata   : std_logic_vector(31 downto 0);
    rresp   : std_logic_vector(1 downto 0);
    rlast   : std_logic;
    rvalid  : std_logic;
  end record t_tbf_axi4_s2m;

  constant c_tbf_axi4_idle : t_tbf_axi4_m2s := (
    awid    => (others => '0'),
    awaddr  => (others => '0'),
    awlen   => (others => '0'),
    awsize  => "010",
    awburst => c_axi4_burst_incr,
    awvalid => '0',
    wdata   => (others => '0'),
    wstrb   => (others => '0'),
    wlast   => '0',
    wvalid  => '0',
    bready  => '0',
    arid    => (others => '0'),
    araddr  => (others => '0'),
    arlen   => (others => '0'),
    arsize  => "010",
    arburst => c_axi4_burst_incr,
    arvalid => '0',
    rready  => '0'
  );

  constant c_tbf_axi4_s2m_idle : t_tbf_axi4_s2m := (
    awready => '0',
    wready  => '0',
    bid     => (others => '0'),
    bresp   => c_axil_resp_okay,
    bvalid  => '0',
    arready => '0',
    rid     => (others => '0'),
    rdata   => (others => '0'),
    rresp   => c_axil_resp_okay,
    rlast   => '0',
    rvalid  => '0'
  );

  procedure tbf_axi4_mem_slave (
    signal clk        : in    std_logic;
    signal rst        : in    std_logic;
    signal m2s        : in    t_tbf_axi4_m2s;
    signal s2m        : out   t_tbf_axi4_s2m;
    variable mem      : inout t_tbf_mem;
    constant wr_lat   : in    natural := 0;
    constant rd_lat   : in    natural := 0;
    constant base     : in    unsigned(31 downto 0) := (others => '0');
    constant ooo_mode : in    boolean := false
  );

end package tbf_axi4_slave_pkg;

package body tbf_axi4_slave_pkg is

  function p_step_bytes(sz : std_logic_vector(2 downto 0)) return natural is
    constant c_s : natural := to_integer(unsigned(sz));
  begin
    if c_s > 2 then
      return 4;
    end if;
    return 2 ** c_s;
  end function p_step_bytes;

  function p_align_mask(step : natural) return unsigned is
  begin
    if step <= 1 then
      return to_unsigned(0, 32);
    end if;
    return to_unsigned(step - 1, 32);
  end function p_align_mask;

  function p_wrap_mask(step : natural; beats : natural) return unsigned is
    constant c_total : natural := step * beats;
    variable v_m     : natural := 1;
  begin
    if c_total <= 1 then
      return to_unsigned(0, 32);
    end if;
    while v_m < c_total and v_m < 1073741824 loop
      v_m := v_m * 2;
    end loop;
    return to_unsigned(v_m - 1, 32);
  end function p_wrap_mask;

  function p_next_addr(
    addr  : unsigned(31 downto 0);
    step  : natural;
    burst : std_logic_vector(1 downto 0);
    lower : unsigned(31 downto 0);
    mask  : unsigned(31 downto 0)
  ) return unsigned is
    variable v_aligned_next : unsigned(31 downto 0);
  begin
    if burst = c_axi4_burst_fixed then
      return addr;
    end if;
    v_aligned_next := (addr and (not p_align_mask(step))) + to_unsigned(step, 32);
    if burst = c_axi4_burst_wrap then
      return lower or (v_aligned_next and mask);
    end if;
    return v_aligned_next;
  end function p_next_addr;

  procedure tbf_axi4_mem_slave (
    signal clk        : in    std_logic;
    signal rst        : in    std_logic;
    signal m2s        : in    t_tbf_axi4_m2s;
    signal s2m        : out   t_tbf_axi4_s2m;
    variable mem      : inout t_tbf_mem;
    constant wr_lat   : in    natural := 0;
    constant rd_lat   : in    natural := 0;
    constant base     : in    unsigned(31 downto 0) := (others => '0');
    constant ooo_mode : in    boolean := false
  ) is
    type t_rd_slot is record
      active : boolean;
      id     : std_logic_vector(3 downto 0);
      addr   : unsigned(31 downto 0);
      rem_b  : natural;
      step   : natural;
      burst  : std_logic_vector(1 downto 0);
      lower  : unsigned(31 downto 0);
      mask   : unsigned(31 downto 0);
      wait_c : natural;
      seq    : natural;
    end record t_rd_slot;

    type t_rd_slots is array (0 to 3) of t_rd_slot;

    constant c_rd_slot_empty : t_rd_slot := (
      active => false,
      id     => (others => '0'),
      addr   => (others => '0'),
      rem_b  => 0,
      step   => 4,
      burst  => c_axi4_burst_incr,
      lower  => (others => '0'),
      mask   => (others => '0'),
      wait_c => 0,
      seq    => 0
    );

    variable v_s2m      : t_tbf_axi4_s2m := c_tbf_axi4_s2m_idle;

    -- Write burst state
    variable v_wr_act   : boolean := false;
    variable v_wr_bpend : boolean := false;
    variable v_wr_id    : std_logic_vector(3 downto 0) := (others => '0');
    variable v_wr_addr  : unsigned(31 downto 0) := (others => '0');
    variable v_wr_rem   : natural := 0;
    variable v_wr_step  : natural := 4;
    variable v_wr_burst : std_logic_vector(1 downto 0) := c_axi4_burst_incr;
    variable v_wr_lower : unsigned(31 downto 0) := (others => '0');
    variable v_wr_mask  : unsigned(31 downto 0) := (others => '0');
    variable v_wr_resp  : std_logic_vector(1 downto 0) := c_axil_resp_okay;
    variable v_wr_wait  : natural := 0;

    -- Read burst state (slot 0 in standard mode, up to 4 slots in ooo_mode)
    variable v_rd_slots : t_rd_slots := (others => c_rd_slot_empty);
    variable v_cur_rd   : integer := -1;
    variable v_seq_cnt  : natural := 0;
    variable v_max_slot : natural := 0;

    -- Scratchpad variables
    variable v_word_addr : unsigned(31 downto 0);
    variable v_eff       : unsigned(31 downto 0);
    variable v_eff_hi    : unsigned(31 downto 0);
    variable v_lo_lane   : natural;
    variable v_hi_lane   : natural;
    variable v_offset    : natural;
    variable v_nbytes    : natural;
    variable v_beats     : natural;
    variable v_free_idx  : integer;
    variable v_pick_idx  : integer;
    variable v_best_seq  : natural;
    variable v_id_blocked : boolean;
    variable v_has_free  : boolean;
  begin
    if ooo_mode then
      v_max_slot := 3;
    else
      v_max_slot := 0;
    end if;

    s2m <= c_tbf_axi4_s2m_idle;
    loop
      wait until rising_edge(clk);
      if rst = '1' then
        v_s2m      := c_tbf_axi4_s2m_idle;
        v_wr_act   := false;
        v_wr_bpend := false;
        v_wr_wait  := 0;
        v_rd_slots := (others => c_rd_slot_empty);
        v_cur_rd   := -1;
        v_seq_cnt  := 0;
        s2m        <= c_tbf_axi4_s2m_idle;
      else
        -- 1. Complete active B handshake
        if v_s2m.bvalid = '1' and m2s.bready = '1' then
          v_s2m.bvalid := '0';
          v_s2m.bresp  := c_axil_resp_okay;
        end if;

        -- 2. Complete active R beat handshake
        if v_s2m.rvalid = '1' and m2s.rready = '1' then
          v_s2m.rvalid := '0';
          v_s2m.rlast  := '0';
        end if;

        -- 3. Accept AW
        if v_s2m.awready = '1' and m2s.awvalid = '1' then
          v_wr_act      := true;
          v_wr_id       := m2s.awid;
          v_wr_addr     := unsigned(m2s.awaddr);
          v_wr_rem      := to_integer(unsigned(m2s.awlen)) + 1;
          v_wr_step     := p_step_bytes(m2s.awsize);
          v_wr_burst    := m2s.awburst;
          v_wr_mask     := p_wrap_mask(v_wr_step, v_wr_rem);
          v_wr_lower    := v_wr_addr and (not v_wr_mask);
          v_wr_resp     := c_axil_resp_okay;
          v_s2m.awready := '0';
          v_s2m.wready  := '1';
        end if;

        -- 4. Accept W beat while write burst is active
        if v_wr_act and v_s2m.wready = '1' and m2s.wvalid = '1' then
          v_word_addr := v_wr_addr and x"FFFFFFFC";
          v_lo_lane   := to_integer(v_wr_addr(1 downto 0));
          v_offset    := to_integer(v_wr_addr and p_align_mask(v_wr_step));
          v_nbytes    := v_wr_step - v_offset;
          v_hi_lane   := v_lo_lane + v_nbytes - 1;
          if v_hi_lane > 3 then
            v_hi_lane := 3;
          end if;

          if v_wr_addr >= base then
            v_eff    := v_wr_addr - base;
            v_eff_hi := (v_word_addr + to_unsigned(v_hi_lane, 32)) - base;
            if mem.in_range(v_eff) and mem.in_range(v_eff_hi) then
              for l in 0 to 3 loop
                if l >= v_lo_lane and l <= v_hi_lane and m2s.wstrb(l) = '1' then
                  mem.write((v_word_addr + to_unsigned(l, 32)) - base, m2s.wdata(8 * l + 7 downto 8 * l));
                end if;
              end loop;
            else
              v_wr_resp := c_axil_resp_decerr;
            end if;
          else
            v_wr_resp := c_axil_resp_decerr;
          end if;

          v_wr_addr := p_next_addr(v_wr_addr, v_wr_step, v_wr_burst, v_wr_lower, v_wr_mask);

          if v_wr_rem > 0 then
            v_wr_rem := v_wr_rem - 1;
          end if;

          if v_wr_rem = 0 or m2s.wlast = '1' then
            v_wr_act     := false;
            v_s2m.wready := '0';
            v_wr_bpend   := true;
            v_wr_wait    := wr_lat;
          end if;
        end if;

        -- 5. Drive B response when latency expires
        if v_wr_bpend and v_s2m.bvalid = '0' then
          if v_wr_wait > 0 then
            v_wr_wait := v_wr_wait - 1;
          else
            v_s2m.bid    := v_wr_id;
            v_s2m.bresp  := v_wr_resp;
            v_s2m.bvalid := '1';
            v_wr_bpend   := false;
          end if;
        end if;

        -- Re-arm AW ready when write side is idle
        if not v_wr_act and not v_wr_bpend and v_s2m.bvalid = '0' then
          v_s2m.awready := '1';
        end if;

        -- 6. Accept AR into free read slot
        v_free_idx := -1;
        for i in 0 to 3 loop
          if i <= v_max_slot and not v_rd_slots(i).active and v_free_idx = -1 then
            v_free_idx := i;
          end if;
        end loop;

        if v_s2m.arready = '1' and m2s.arvalid = '1' and v_free_idx /= -1 then
          v_beats                      := to_integer(unsigned(m2s.arlen)) + 1;
          v_seq_cnt                    := v_seq_cnt + 1;
          v_rd_slots(v_free_idx).active := true;
          v_rd_slots(v_free_idx).id     := m2s.arid;
          v_rd_slots(v_free_idx).addr   := unsigned(m2s.araddr);
          v_rd_slots(v_free_idx).rem_b  := v_beats;
          v_rd_slots(v_free_idx).step   := p_step_bytes(m2s.arsize);
          v_rd_slots(v_free_idx).burst  := m2s.arburst;
          v_rd_slots(v_free_idx).mask   := p_wrap_mask(v_rd_slots(v_free_idx).step, v_beats);
          v_rd_slots(v_free_idx).lower  := unsigned(m2s.araddr) and (not v_rd_slots(v_free_idx).mask);
          v_rd_slots(v_free_idx).wait_c := rd_lat;
          if ooo_mode then
            for j in 0 to 3 loop
              if j /= v_free_idx and v_rd_slots(j).active and v_rd_slots(j).id /= m2s.arid and v_rd_slots(j).wait_c > 0 then
                v_rd_slots(v_free_idx).wait_c := 0;
              end if;
            end loop;
          end if;
          v_rd_slots(v_free_idx).seq    := v_seq_cnt;
          if not ooo_mode then
            v_s2m.arready := '0';
          end if;
        end if;

        -- Advance read latency counters for all active slots
        for i in 0 to 3 loop
          if i <= v_max_slot and v_rd_slots(i).active and v_rd_slots(i).wait_c > 0 then
            v_rd_slots(i).wait_c := v_rd_slots(i).wait_c - 1;
          end if;
        end loop;

        -- 7. Drive next R beat when latency expires and R channel is free
        if v_s2m.rvalid = '0' then
          v_pick_idx := -1;
          if v_cur_rd /= -1 and v_rd_slots(v_cur_rd).active then
            if v_rd_slots(v_cur_rd).wait_c = 0 then
              v_pick_idx := v_cur_rd;
            end if;
          else
            v_best_seq := 0;
            for i in 0 to 3 loop
              if i <= v_max_slot and v_rd_slots(i).active and v_rd_slots(i).wait_c = 0 then
                -- AXI4 rule: preserve strict order for transactions sharing the same ARID
                v_id_blocked := false;
                for j in 0 to 3 loop
                  if j <= v_max_slot and j /= i and v_rd_slots(j).active then
                    if v_rd_slots(j).id = v_rd_slots(i).id and v_rd_slots(j).seq < v_rd_slots(i).seq then
                      v_id_blocked := true;
                    end if;
                  end if;
                end loop;
                if not v_id_blocked then
                  if v_pick_idx = -1 or (ooo_mode and v_rd_slots(i).seq > v_best_seq) then
                    v_pick_idx := i;
                    v_best_seq := v_rd_slots(i).seq;
                  end if;
                end if;
              end if;
            end loop;
          end if;

          if v_pick_idx /= -1 then
            v_cur_rd    := v_pick_idx;
            v_s2m.rid   := v_rd_slots(v_pick_idx).id;
            v_s2m.rdata := (others => '0');

            v_word_addr := v_rd_slots(v_pick_idx).addr and x"FFFFFFFC";
            v_lo_lane   := to_integer(v_rd_slots(v_pick_idx).addr(1 downto 0));
            v_offset    := to_integer(v_rd_slots(v_pick_idx).addr and p_align_mask(v_rd_slots(v_pick_idx).step));
            v_nbytes    := v_rd_slots(v_pick_idx).step - v_offset;
            v_hi_lane   := v_lo_lane + v_nbytes - 1;
            if v_hi_lane > 3 then
              v_hi_lane := 3;
            end if;

            if v_rd_slots(v_pick_idx).addr >= base then
              v_eff    := v_rd_slots(v_pick_idx).addr - base;
              v_eff_hi := (v_word_addr + to_unsigned(v_hi_lane, 32)) - base;
              if mem.in_range(v_eff) and mem.in_range(v_eff_hi) then
                for l in 0 to 3 loop
                  if l >= v_lo_lane and l <= v_hi_lane then
                    v_s2m.rdata(8 * l + 7 downto 8 * l) :=
                      mem.read((v_word_addr + to_unsigned(l, 32)) - base, 1);
                  end if;
                end loop;
                v_s2m.rresp := c_axil_resp_okay;
              else
                v_s2m.rdata := (others => '0');
                v_s2m.rresp := c_axil_resp_decerr;
              end if;
            else
              v_s2m.rdata := (others => '0');
              v_s2m.rresp := c_axil_resp_decerr;
            end if;

            v_rd_slots(v_pick_idx).addr := p_next_addr(
              v_rd_slots(v_pick_idx).addr,
              v_rd_slots(v_pick_idx).step,
              v_rd_slots(v_pick_idx).burst,
              v_rd_slots(v_pick_idx).lower,
              v_rd_slots(v_pick_idx).mask
            );

            v_rd_slots(v_pick_idx).rem_b := v_rd_slots(v_pick_idx).rem_b - 1;
            v_s2m.rvalid := '1';
            if v_rd_slots(v_pick_idx).rem_b = 0 then
              v_s2m.rlast := '1';
              v_rd_slots(v_pick_idx).active := false;
              v_cur_rd := -1;
            else
              v_s2m.rlast := '0';
            end if;
          end if;
        end if;

        -- 8. Re-arm AR ready
        v_has_free := false;
        for i in 0 to 3 loop
          if i <= v_max_slot and not v_rd_slots(i).active then
            v_has_free := true;
          end if;
        end loop;
        if ooo_mode then
          if v_has_free then
            v_s2m.arready := '1';
          else
            v_s2m.arready := '0';
          end if;
        elsif v_has_free and v_s2m.rvalid = '0' then
          v_s2m.arready := '1';
        end if;

        s2m <= v_s2m;
      end if;
    end loop;
  end procedure tbf_axi4_mem_slave;

end package body tbf_axi4_slave_pkg;

