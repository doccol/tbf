--------------------------------------------------------------------------------
-- tb_tbf_cov.vhd
-- Coverage v2: opcode bins 0..7, length small/medium/large, and their cross.
-- One illegal pair is ignored. randc walks the remaining pairs; the value
-- inside a length bin is uniform. g_FAIL=1 sets a goal the opcode point
-- cannot reach, so tbf_cov_check prints a TBF FAIL line naming "opcode".
-- Run: lib/tbf/run.sh ghdl tb_tbf_cov
--      lib/tbf/run.sh ghdl tb_tbf_cov g_FAIL=1
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_rand_pkg.all;

entity tb_tbf_cov is
  generic (
    g_FAIL : integer := 0;
    g_SEED : integer := 1
  );
end entity tb_tbf_cov;

architecture RTL of tb_tbf_cov is
  function len_lo (bin : integer) return integer is
  begin
    if bin = 0 then
      return 0;
    elsif bin = 1 then
      return 16;
    end if;
    return 64;
  end function len_lo;

  function len_hi (bin : integer) return integer is
  begin
    if bin = 0 then
      return 15;
    elsif bin = 1 then
      return 63;
    end if;
    return 255;
  end function len_hi;
begin
  p_Test : process
    variable r  : t_tbf_rand;
    variable rc : t_tbf_randc;
    variable k, idx, op, lb, len : integer;
  begin
    tbf_init("tb_tbf_cov", seed => g_SEED);
    tbf_test("closure");
    for i in 0 to 7 loop
      tbf_cp_bin("opcode", i, i);
    end loop;
    tbf_cp_bin("length", 0, 15);
    tbf_cp_bin("length", 16, 63);
    tbf_cp_bin("length", 64, 255);
    tbf_cx_def("opcode_x_length", "opcode", "length");
    -- opcode 0 with a large payload is illegal and not part of the cross.
    tbf_cx_ignore("opcode_x_length", 0, 2);

    r.seed_from_test;
    rc.init(0, 22, tbf_test_seed);
    for i in 1 to 23 loop
      k := rc.next_value;
      idx := k;
      if idx >= 2 then
        idx := idx + 1;
      end if;
      op := idx / 3;
      lb := idx mod 3;
      len := r.uniform(len_lo(lb), len_hi(lb));
      tbf_cov_sample("opcode", op, "length", len);
    end loop;

    check_eq(tbf_cov_bins("opcode"), 8, "opcode bins");
    check_eq(tbf_cov_bins("length"), 3, "length bins");
    check_eq(tbf_cov_bins("opcode_x_length"), 23, "cross bins");
    check_eq(tbf_cov_pct("opcode"), 100, "opcode closed");
    check_eq(tbf_cov_pct("length"), 100, "length closed");
    check_eq(tbf_cov_pct("opcode_x_length"), 100, "cross closed");
    check_eq(tbf_cov_hit("opcode_x_length"), 23, "cross hits");

    if g_FAIL = 1 then
      tbf_cov_goal("opcode", 101);
    else
      tbf_cov_goal("opcode", 100);
      tbf_cov_goal("length", 100);
      tbf_cov_goal("opcode_x_length", 100);
    end if;
    tbf_cov_check;
    tbf_finish;
    wait;
  end process p_Test;
end architecture RTL;
