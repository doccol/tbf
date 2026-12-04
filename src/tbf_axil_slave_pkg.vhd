--------------------------------------------------------------------------------
-- tbf_axil_slave_pkg.vhd
-- 32-bit AXI4-Lite read/write slave responder backed by tbf_mem_pkg.
-- Call tbf_axil_mem_slave concurrently in a testbench architecture:
--   tbf_axil_mem_slave(w_Clk, w_Rst, wb_m2s, wb_s2m, mem);
-- Independent write (AW/W -> B) and read (AR -> R) state machines run in one
-- process. Byte strobes (wstrb) map directly to mem.write. Out-of-range
-- addresses return DECERR ("11") without modifying memory.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.tbf_pkg.all;
use work.tbf_axil_pkg.all;
use work.tbf_mem_pkg.all;

package tbf_axil_slave_pkg is

  procedure tbf_axil_mem_slave (
    signal clk        : in    std_logic;
    signal rst        : in    std_logic;
    signal m2s        : in    t_tbf_axil_m2s;
    signal s2m        : out   t_tbf_axil_s2m;
    variable mem      : inout t_tbf_mem;
    constant wr_lat   : in    natural := 0;
    constant rd_lat   : in    natural := 0;
    constant base     : in    unsigned(31 downto 0) := (others => '0')
  );

end package tbf_axil_slave_pkg;

package body tbf_axil_slave_pkg is

  procedure tbf_axil_mem_slave (
    signal clk        : in    std_logic;
    signal rst        : in    std_logic;
    signal m2s        : in    t_tbf_axil_m2s;
    signal s2m        : out   t_tbf_axil_s2m;
    variable mem      : inout t_tbf_mem;
    constant wr_lat   : in    natural := 0;
    constant rd_lat   : in    natural := 0;
    constant base     : in    unsigned(31 downto 0) := (others => '0')
  ) is
    variable v_s2m       : t_tbf_axil_s2m := c_tbf_axil_s2m_idle;
    variable v_have_aw   : boolean := false;
    variable v_have_w    : boolean := false;
    variable v_awaddr    : unsigned(31 downto 0) := (others => '0');
    variable v_wdata     : std_logic_vector(31 downto 0) := (others => '0');
    variable v_wstrb     : std_logic_vector(3 downto 0) := (others => '0');
    variable v_wr_wait   : natural := 0;
    variable v_wr_pend   : boolean := false;

    variable v_rd_pend   : boolean := false;
    variable v_araddr    : unsigned(31 downto 0) := (others => '0');
    variable v_rd_wait   : natural := 0;

    variable v_eff_addr  : unsigned(31 downto 0);
  begin
    s2m <= c_tbf_axil_s2m_idle;
    loop
      wait until rising_edge(clk);
      if rst = '1' then
        v_s2m     := c_tbf_axil_s2m_idle;
        v_have_aw := false;
        v_have_w  := false;
        v_wr_pend := false;
        v_wr_wait := 0;
        v_rd_pend := false;
        v_rd_wait := 0;
        s2m       <= c_tbf_axil_s2m_idle;
      else
        -- 1. Complete any active B handshake
        if v_s2m.bvalid = '1' and m2s.bready = '1' then
          v_s2m.bvalid := '0';
          v_s2m.bresp  := c_axil_resp_okay;
        end if;

        -- 2. Complete any active R handshake
        if v_s2m.rvalid = '1' and m2s.rready = '1' then
          v_s2m.rvalid := '0';
          v_s2m.rresp  := c_axil_resp_okay;
        end if;

        -- 3. Capture AW / W handshakes
        if v_s2m.awready = '1' and m2s.awvalid = '1' then
          v_awaddr      := unsigned(m2s.awaddr);
          v_have_aw     := true;
          v_s2m.awready := '0';
        end if;
        if v_s2m.wready = '1' and m2s.wvalid = '1' then
          v_wdata      := m2s.wdata;
          v_wstrb      := m2s.wstrb;
          v_have_w     := true;
          v_s2m.wready := '0';
        end if;

        -- When both AW and W are captured, schedule write completion
        if v_have_aw and v_have_w and not v_wr_pend then
          v_wr_pend := true;
          v_wr_wait := wr_lat;
          v_have_aw := false;
          v_have_w  := false;
        end if;

        -- Execute write when latency expires and B channel is free
        if v_wr_pend and v_s2m.bvalid = '0' then
          if v_wr_wait > 0 then
            v_wr_wait := v_wr_wait - 1;
          else
            if v_awaddr >= base then
              v_eff_addr := v_awaddr - base;
              if mem.in_range(v_eff_addr) and mem.in_range(v_eff_addr + 3) then
                mem.write(v_eff_addr, v_wdata, v_wstrb);
                v_s2m.bresp := c_axil_resp_okay;
              else
                v_s2m.bresp := c_axil_resp_decerr;
              end if;
            else
              v_s2m.bresp := c_axil_resp_decerr;
            end if;
            v_s2m.bvalid := '1';
            v_wr_pend    := false;
          end if;
        end if;

        -- Re-arm AW/W ready when idle for next write
        if not v_have_aw and not v_wr_pend and v_s2m.bvalid = '0' then
          v_s2m.awready := '1';
        end if;
        if not v_have_w and not v_wr_pend and v_s2m.bvalid = '0' then
          v_s2m.wready := '1';
        end if;

        -- 4. Capture AR handshake
        if v_s2m.arready = '1' and m2s.arvalid = '1' then
          v_araddr      := unsigned(m2s.araddr);
          v_rd_pend     := true;
          v_rd_wait     := rd_lat;
          v_s2m.arready := '0';
        end if;

        -- Execute read when latency expires and R channel is free
        if v_rd_pend and v_s2m.rvalid = '0' then
          if v_rd_wait > 0 then
            v_rd_wait := v_rd_wait - 1;
          else
            if v_araddr >= base then
              v_eff_addr := v_araddr - base;
              if mem.in_range(v_eff_addr) and mem.in_range(v_eff_addr + 3) then
                v_s2m.rdata := mem.read(v_eff_addr, 4);
                v_s2m.rresp := c_axil_resp_okay;
              else
                v_s2m.rdata := (others => '0');
                v_s2m.rresp := c_axil_resp_decerr;
              end if;
            else
              v_s2m.rdata := (others => '0');
              v_s2m.rresp := c_axil_resp_decerr;
            end if;
            v_s2m.rvalid := '1';
            v_rd_pend    := false;
          end if;
        end if;

        -- Re-arm AR ready when idle for next read
        if not v_rd_pend and v_s2m.rvalid = '0' then
          v_s2m.arready := '1';
        end if;

        s2m <= v_s2m;
      end if;
    end loop;
  end procedure tbf_axil_mem_slave;

end package body tbf_axil_slave_pkg;
