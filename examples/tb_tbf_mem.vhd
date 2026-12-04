--------------------------------------------------------------------------------
-- tb_tbf_mem.vhd
-- Self-check for tbf_mem_pkg: sparse reads, byte strobes, init, and the
-- 32-bit / set_span window. Clock is unused; the body is sequential.
-- g_FAIL = 0 runs the passing suite and exits 0.
-- g_FAIL = 1 writes x"A5" and expects x"A4" (TBF FAIL tb_tbf_mem.deliberate_fail).
-- Data is little-endian: x"A1B2C3D4" stores D4 at the address.
-- Strobe "0101" is (3 downto 0) with bits 0 and 2 set.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_mem_pkg.all;

entity tb_tbf_mem is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_mem;

architecture sim of tb_tbf_mem is

  shared variable mem : t_tbf_mem;

begin

  tbf_watchdog(1 ms);

  -- Purpose: Prove writes, partial strobes, init, and the address cap.
  p_Main : process
    constant c_X8  : std_logic_vector(7 downto 0) := (others => 'X');
    constant c_U8  : std_logic_vector(7 downto 0) := (others => 'U');
    variable got   : std_logic_vector(31 downto 0);
    variable exp   : std_logic_vector(31 downto 0);
    variable wide  : unsigned(63 downto 0);
    variable meta  : unsigned(31 downto 0);
  begin
    tbf_init("tb_tbf_mem");

    tbf_test("unmapped");
    mem.clear;
    check_eq(mem.read(16#1000#, 4), std_logic_vector'(31 downto 0 => 'X'), "never_written");
    check_eq(mem.read(16#10#, 1), c_X8, "never_written_byte");

    tbf_test("write_read");
    mem.write(16#1000#, x"A1B2C3D4");
    check_eq(mem.read(16#1000#, 4), std_logic_vector'(x"A1B2C3D4"), "word");
    check_eq(mem.read(16#1000#, 1), std_logic_vector'(x"D4"), "byte0");
    check_eq(mem.read(16#1003#, 1), std_logic_vector'(x"A1"), "byte3");
    mem.expect(to_unsigned(16#1000#, 32), x"A1B2C3D4", "word_expect");
    mem.clear;
    check_eq(mem.read(16#1000#, 1), c_X8, "clear_drops_bytes");

    tbf_test("strobe");
    mem.clear;
    -- "0101": byte 0 (D4) and byte 2 (B2). Bytes 1 and 3 stay X.
    mem.write(16#2000#, x"A1B2C3D4", "0101");
    got := mem.read(16#2000#, 4);
    exp := (others => 'X');
    exp(23 downto 16) := x"B2";
    exp(7 downto 0) := x"D4";
    check_eq(got, exp, "strobe_untouched_is_x");
    tbf_info("partial strobe left unread bytes X got " & tbf_str(got));
    -- "1010": fill byte 3 and byte 1 without touching the bytes already stored.
    mem.write(16#2000#, x"11223344", "1010");
    check_eq(mem.read(16#2000#, 4), std_logic_vector'(x"11B233D4"), "strobe_merge");
    mem.write(16#2000#, x"FFFFFFFF", "0000");
    check_eq(mem.read(16#2000#, 4), std_logic_vector'(x"11B233D4"), "strobe_none");
    mem.write(16#5000#, x"AABBCCDD");
    exp := (others => 'X');
    exp(7 downto 0) := x"DD";
    check_eq(mem.read(16#5000#, 4, "0001"), exp, "read_strobe");
    check_eq(mem.read(16#5000#, 4), std_logic_vector'(x"AABBCCDD"), "read_strobe_keeps_mem");

    tbf_test("init");
    mem.clear;
    mem.init(to_unsigned(16#3000#, 32), 6, x"030201");
    check_eq(mem.read(16#3000#, 6), std_logic_vector'(x"030201030201"), "init_region");
    check_eq(mem.read(16#10#, 1), c_X8, "init_region_neighbor");
    mem.init_fill(x"0201");
    check_eq(mem.read(16#40#, 4), std_logic_vector'(x"02010201"), "fill_pattern");
    check_eq(mem.read(16#3002#, 1), std_logic_vector'(x"03"), "fill_keeps_stored");
    mem.write(16#4000#, x"00000011", "0001");
    check_eq(mem.read(16#4000#, 4), std_logic_vector'(x"02010211"), "strobe_keeps_fill");
    mem.init_fill(c_U8);
    check_eq(mem.read(16#50#, 1), c_U8, "fill_u");
    check_eq(mem.read(16#3002#, 1), std_logic_vector'(x"03"), "fill_u_keeps_stored");
    mem.init_fill(c_X8);
    check_eq(mem.read(16#50#, 1), c_X8, "fill_restored_to_x");
    check_eq(mem.read(16#4001#, 1), c_X8, "unstored_follows_x");
    check_eq(mem.read(16#4000#, 1), std_logic_vector'(x"11"), "stored_stays");

    tbf_test("page_boundary");
    mem.clear;
    mem.write(16#00FF#, x"A1B2");
    check_eq(mem.read(16#00FF#, 2), std_logic_vector'(x"A1B2"), "cross_page");
    mem.write(unsigned'(x"80000000"), x"22");
    check_eq(mem.read(unsigned'(x"80000000"), 1), std_logic_vector'(x"22"), "high_half");
    check_eq(mem.read(16#00FF#, 2), std_logic_vector'(x"A1B2"), "low_kept");
    check_eq(mem.read(unsigned'(x"80000001"), 1), c_X8, "high_neighbor_unread");

    tbf_test("range");
    mem.clear;
    mem.init_fill(x"11");
    mem.set_span(to_unsigned(16#100#, 16));
    mem.init(16#0FE#, 4, x"A5");
    check_eq(mem.read(16#0FE#, 2), std_logic_vector'(x"1111"), "init_cross_span_dropped");
    mem.init(16#0FC#, 4, x"A5");
    check_eq(mem.read(16#0FC#, 4), std_logic_vector'(x"A5A5A5A5"), "init_inside_span");
    check_true(mem.in_range(16#0FF#), "last_in");
    check_false(mem.in_range(16#100#), "first_out");
    check_eq(mem.read(0, 1), std_logic_vector'(x"11"), "in_span_fill");
    check_eq(mem.read(16#100#, 1), c_X8, "above_span_is_x");
    mem.write(16#100#, x"AB");
    check_eq(mem.read(16#100#, 1), c_X8, "above_span_write_dropped");
    mem.write(16#0FF#, x"CD00");
    check_eq(mem.read(16#0FF#, 1), std_logic_vector'(x"A5"), "cross_span_write_dropped");
    mem.write(0, x"5A");
    wide := x"0000000100000000";
    check_false(mem.in_range(wide), "above_32bit");
    check_eq(mem.read(wide, 1), c_X8, "above_32bit_is_x");
    mem.write(wide, x"FF");
    check_eq(mem.read(0, 1), std_logic_vector'(x"5A"), "wide_write_dropped");
    meta := (others => '0');
    meta(4) := 'X';
    check_false(mem.in_range(meta), "meta_addr");
    check_eq(mem.read(meta, 1), c_X8, "meta_addr_is_x");
    mem.write(meta, x"FF");
    check_eq(mem.read(0, 1), std_logic_vector'(x"5A"), "meta_write_dropped");
    mem.set_span(0);
    check_true(mem.in_range(16#100#), "span_off");
    mem.write(16#100#, x"77");
    check_eq(mem.read(16#100#, 1), std_logic_vector'(x"77"), "span_cleared_write");

    if g_FAIL = 1 then
      tbf_test("deliberate_fail");
      mem.clear;
      mem.write(16#0#, x"A5");
      mem.expect(16#0#, x"A4", "demo_byte");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
