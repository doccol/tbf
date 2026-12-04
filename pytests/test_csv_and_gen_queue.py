"""Tests for tbf_csv_pkg (CSV reader) and tbf_gen_queue_pkg (generic typed FIFO)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf

_CSV_TB = """\
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_csv_pkg.all;

entity tb_tbf_csv_test is
end entity tb_tbf_csv_test;

architecture sim of tb_tbf_csv_test is
begin
  p_Main : process
    variable v_Mat  : t_tbf_int_mat(0 to 3, 0 to 2);
    variable v_Rows : natural;
    variable v_Cnt  : natural;
  begin
    tbf_init("tb_tbf_csv_test");
    v_Cnt := tbf_csv_count_rows("{csv_path}", skip_header => true);
    check_eq(v_Cnt, 3, "row_count");
    tbf_csv_load_ints("{csv_path}", v_Mat, v_Rows, skip_header => true);
    check_eq(v_Rows, 3, "loaded_rows");
    check_eq(v_Mat(0, 0), 10, "r0c0");
    check_eq(v_Mat(0, 1), -20, "r0c1");
    check_eq(v_Mat(0, 2), 30, "r0c2");
    check_eq(v_Mat(2, 0), 7, "r2c0");
    check_eq(v_Mat(2, 2), -99, "r2c2");
    tbf_finish;
    wait;
  end process p_Main;
end architecture sim;
"""

_GEN_QUEUE_TB = """\
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;

entity tb_tbf_gen_queue_test is
end entity tb_tbf_gen_queue_test;

architecture sim of tb_tbf_gen_queue_test is
  type t_pkt is record
    id   : natural;
    data : std_logic_vector(15 downto 0);
  end record t_pkt;

  constant c_pkt_zero : t_pkt := (id => 0, data => (others => '0'));

  package pkt_q_pkg is new tbf.tbf_gen_queue_pkg
    generic map (
      t_elem    => t_pkt,
      c_default => c_pkt_zero
    );

  shared variable v_Q : pkt_q_pkg.t_gen_queue;
begin
  p_Main : process
    variable v_P  : t_pkt;
    variable v_Ok : boolean;
  begin
    tbf_init("tb_tbf_gen_queue_test");
    check_true(v_Q.empty, "init_empty");
    v_Q.push((id => 1, data => x"1234"));
    v_Q.push((id => 2, data => x"ABCD"));
    check_eq(v_Q.count, 2, "count_2");
    v_P := v_Q.peek;
    check_eq(v_P.id, 1, "peek_id");
    v_Q.pop(v_P, v_Ok);
    check_true(v_Ok, "pop1_ok");
    check_eq(v_P.data, x"1234", "pop1_data");
    v_P := v_Q.pop;
    check_eq(v_P.id, 2, "pop2_id");
    check_eq(v_P.data, x"ABCD", "pop2_data");
    check_true(v_Q.empty, "drained");
    tbf_finish;
    wait;
  end process p_Main;
end architecture sim;
"""


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_tbf_csv_reader(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    csv_file = tmp_path / "stim.csv"
    csv_file.write_text(
        "# comment line\n"
        "a, b, c\n"
        "10, -20, 30\n"
        "1, 2, 3\n"
        "7, 8, -99\n",
        encoding="utf-8",
    )
    tb = tmp_path / "tb_tbf_csv_test.vhd"
    tb.write_text(_CSV_TB.format(csv_path=str(csv_file)), encoding="utf-8")
    work = tmp_path / "work"
    proc = run_tbf(
        ["run", "tb_tbf_csv_test", "--sim", sim, "--workdir", str(work), "--src", str(tb)]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] == 7


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_tbf_gen_queue(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    tb = tmp_path / "tb_tbf_gen_queue_test.vhd"
    tb.write_text(_GEN_QUEUE_TB, encoding="utf-8")
    work = tmp_path / "work"
    proc = run_tbf(
        ["run", "tb_tbf_gen_queue_test", "--sim", sim, "--workdir", str(work), "--src", str(tb)]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] == 8
