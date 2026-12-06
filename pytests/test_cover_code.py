"""E2E and unit tests for NVC/fork code-coverage merge, Cobertura XML, and HTML reports."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from _tbf_cli_util import run_tbf
from tbf.cover_code import discover_ncdbs, parse_cobertura_summary

_DUT_VHD = """\
library ieee;
use ieee.std_logic_1164.all;

entity cov_alu is
  port (
    sel : in  std_logic;
    a   : in  std_logic_vector(7 downto 0);
    b   : in  std_logic_vector(7 downto 0);
    y   : out std_logic_vector(7 downto 0)
  );
end entity cov_alu;

architecture rtl of cov_alu is
begin
  process (sel, a, b)
  begin
    if sel = '1' then
      y <= a;
    else
      y <= b;
    end if;
  end process;
end architecture rtl;
"""

_TB_TEMPLATE = """\
library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;

entity {tb_name} is
end entity {tb_name};

architecture sim of {tb_name} is
  signal sel : std_logic := '{sel_val}';
  signal a   : std_logic_vector(7 downto 0) := x"aa";
  signal b   : std_logic_vector(7 downto 0) := x"55";
  signal y   : std_logic_vector(7 downto 0);
begin
  dut : entity work.cov_alu port map (sel => sel, a => a, b => b, y => y);
  main : process
  begin
    tbf_init("{tb_name}");
    tbf_test("branch_{sel_val}");
    wait for 5 ns;
    check_eq(y, {exp_val}, "alu out");
    tbf_finish;
    wait;
  end process;
end architecture sim;
"""


def _have_nvc() -> bool:
    return shutil.which("nvc") is not None


def test_cover_code_run_cobertura_and_merge_e2e(tmp_path: Path) -> None:
    if not _have_nvc():
        pytest.skip("nvc is required for code coverage tests")

    dut = tmp_path / "cov_alu.vhd"
    dut.write_text(_DUT_VHD, encoding="utf-8")

    tb_a = tmp_path / "tb_cov_sel0.vhd"
    tb_a.write_text(
        _TB_TEMPLATE.format(tb_name="tb_cov_sel0", sel_val="0", exp_val='x"55"'),
        encoding="utf-8",
    )
    tb_b = tmp_path / "tb_cov_sel1.vhd"
    tb_b.write_text(
        _TB_TEMPLATE.format(tb_name="tb_cov_sel1", sel_val="1", exp_val='x"aa"'),
        encoding="utf-8",
    )

    wa = tmp_path / "wa"
    xml_a = tmp_path / "cov_a.xml"
    p_a = run_tbf(
        [
            "run",
            "tb_cov_sel0",
            "--sim",
            "nvc",
            "--src",
            str(dut),
            "--src",
            str(tb_a),
            "--workdir",
            str(wa),
            "--cobertura",
            str(xml_a),
            "--format",
            "json",
        ]
    )
    assert p_a.returncode == 0, p_a.stdout + p_a.stderr
    assert (wa / "tb_cov_sel0.ncdb").is_file()
    assert xml_a.is_file()
    summary_a = json.loads(p_a.stdout)
    assert summary_a["artifacts"]["cobertura"] == str(xml_a.resolve())
    assert summary_a["code_coverage"]["files"] >= 1
    parsed_a = parse_cobertura_summary(xml_a)
    assert parsed_a["lines_valid"] >= 1

    wb = tmp_path / "wb"
    p_b = run_tbf(
        [
            "run",
            "tb_cov_sel1",
            "--sim",
            "nvc",
            "--src",
            str(dut),
            "--src",
            str(tb_b),
            "--workdir",
            str(wb),
            "--cover",
        ]
    )
    assert p_b.returncode == 0, p_b.stdout + p_b.stderr
    assert (wb / "tb_cov_sel1.ncdb").is_file()

    found_dbs = discover_ncdbs([wa, wb])
    assert len(found_dbs) == 2

    merged_ncdb = tmp_path / "merged" / "all.ncdb"
    merged_xml = tmp_path / "merged" / "cobertura.xml"
    html_dir = tmp_path / "merged" / "html"
    p_merge = run_tbf(
        [
            "verify",
            "cover",
            "--sim",
            "nvc",
            "--merge",
            str(wa),
            str(wb / "tb_cov_sel1.ncdb"),
            "-o",
            str(merged_ncdb),
            "--cobertura",
            str(merged_xml),
            "--html",
            str(html_dir),
            "--per-file",
            "--relative",
            str(tmp_path),
            "--format",
            "json",
        ]
    )
    assert p_merge.returncode == 0, p_merge.stdout + p_merge.stderr
    assert merged_ncdb.is_file()
    assert merged_xml.is_file()
    assert (html_dir / "index.html").is_file()
    payload = json.loads(p_merge.stdout)
    assert payload["input_count"] == 2
    assert payload["summary"]["files"] >= 1
    assert payload["summary"]["line_rate"] >= parsed_a["line_rate"]


def test_cover_code_rejects_missing_and_ghdl(tmp_path: Path) -> None:
    p_missing = run_tbf(["verify", "cover", "--merge", str(tmp_path / "nope.ncdb"), "--sim", "nvc"])
    assert p_missing.returncode == 2

    if shutil.which("ghdl"):
        p_ghdl = run_tbf(["verify", "cover", "--merge", str(tmp_path / "nonexistent.ncdb"), "--sim", "ghdl"])
        assert p_ghdl.returncode == 2
        assert "only supported on nvc, fork, and forkline" in p_ghdl.stderr


def test_merge_ncdb_inplace_uses_temp_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tbf.cover_code import merge_ncdb

    db1 = tmp_path / "one.ncdb"
    db2 = tmp_path / "two.ncdb"
    db1.write_text("orig1", encoding="utf-8")
    db2.write_text("orig2", encoding="utf-8")

    class _FakeSim:
        name = "nvc"
        binary = "nvc"

        def available(self) -> bool:
            return True

    cmds: list[list[str]] = []

    def fake_run(cmd: list[str], cwd: Path) -> None:
        cmds.append(list(cmd))
        out_idx = cmd.index("-o") + 1
        out_path = Path(cmd[out_idx])
        assert out_path != db1.resolve()
        out_path.write_text("merged_ok", encoding="utf-8")

    monkeypatch.setattr("tbf.cover_code.get_sim", lambda _s: _FakeSim())
    monkeypatch.setattr("tbf.cover_code._run_cov_cmd", fake_run)

    got = merge_ncdb([db1, db2], db1, sim="nvc")
    assert got == db1.resolve()
    assert db1.read_text(encoding="utf-8") == "merged_ok"
    assert [p for p in tmp_path.iterdir() if ".tmp." in p.name] == []

