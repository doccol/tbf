"""Tests for Phase 3 Workspace CI orchestration: JUnit, Cobertura, --tag/skip, multi-bench watch, and gen init."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tbf.commands.watch import _plan_next_runs, affected_benches

REPO = Path(__file__).resolve().parents[1]


def _have(sim: str) -> bool:
    return shutil.which(sim) is not None


def _sub_env(ws_root: Path | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "py")
    for k in ("TBF_PROJECT_ROOT", "TBF_CONFIG_FILE", "TBF_WORKSPACE_ROOT", "TBF_OSVVM_DIR"):
        if ws_root is not None:
            env.pop(k, None)
    return env


_MUX_VHD = """\
library ieee;
use ieee.std_logic_1164.all;

entity ws_mux2 is
  port (
    sel : in  std_logic;
    a   : in  std_logic_vector(7 downto 0);
    b   : in  std_logic_vector(7 downto 0);
    y   : out std_logic_vector(7 downto 0)
  );
end entity;

architecture rtl of ws_mux2 is
begin
  process (sel, a, b)
  begin
    if sel = '1' then
      y <= a;
    else
      y <= b;
    end if;
  end process;
end architecture;
"""


def _tb_src(name: str, sel: str, expected: str) -> str:
    return f"""\
library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;

entity {name} is
end entity;

architecture sim of {name} is
  signal sel : std_logic := '{sel}';
  signal a   : std_logic_vector(7 downto 0) := x"aa";
  signal b   : std_logic_vector(7 downto 0) := x"55";
  signal y   : std_logic_vector(7 downto 0);
begin
  dut : entity work.ws_mux2 port map (sel => sel, a => a, b => b, y => y);
  process
  begin
    tbf_init("{name}");
    tbf_test("check_{name}");
    wait for 5 ns;
    check_eq(y, {expected}, "mux out");
    tbf_finish;
    wait;
  end process;
end architecture;
"""


def test_workspace_ci_junit_and_merged_cobertura(tmp_path: Path) -> None:
    if not _have("nvc"):
        pytest.skip("nvc is required for workspace Cobertura + JUnit CI test")

    (tmp_path / "rtl").mkdir()
    (tmp_path / "tb").mkdir()
    (tmp_path / "rtl" / "ws_mux2.vhd").write_text(_MUX_VHD, encoding="utf-8")
    (tmp_path / "tb" / "tb_ws_a.vhd").write_text(_tb_src("tb_ws_a", "0", 'x"55"'), encoding="utf-8")
    (tmp_path / "tb" / "tb_ws_b.vhd").write_text(_tb_src("tb_ws_b", "1", 'x"aa"'), encoding="utf-8")
    (tmp_path / ".tbf.yaml").write_text(
        "sim: nvc\n"
        "sources:\n"
        '  - "rtl/*.vhd"\n'
        '  - "tb/tb_*.vhd"\n',
        encoding="utf-8",
    )

    ws_wd = tmp_path / "ws_out"
    junit_xml = tmp_path / "ci" / "junit.xml"
    cob_xml = tmp_path / "ci" / "cobertura.xml"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "tbf",
            "run",
            "--discover",
            "--sim",
            "nvc",
            "--workdir",
            str(ws_wd),
            "--junit-xml",
            str(junit_xml),
            "--cobertura",
            str(cob_xml),
            "--format",
            "json",
        ],
        cwd=str(tmp_path),
        env=_sub_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["status"] == "PASS"
    assert data["passed"] == 2
    assert data["failed"] == 0
    assert data["skipped"] == 0
    assert data["total"] == 2
    assert data["failed_benches"] == []
    assert data["code_coverage"]["lines_valid"] >= 1
    assert data["artifacts"]["cobertura"] == str(cob_xml.resolve())
    assert data["artifacts"]["junit_xml"] == str(junit_xml.resolve())

    assert (ws_wd / "workspace_summary.json").is_file()
    assert (ws_wd / "merged.ncdb").is_file()
    assert junit_xml.is_file()
    assert cob_xml.is_file()

    jroot = ET.parse(junit_xml).getroot()
    assert jroot.tag == "testsuites"
    assert jroot.attrib["tests"] == "2"
    assert jroot.attrib["failures"] == "0"
    suite_names = {el.attrib.get("name") for el in jroot.findall("testsuite")}
    assert {"tb_ws_a", "tb_ws_b"} <= suite_names

    croot = ET.parse(cob_xml).getroot()
    assert croot.tag == "coverage"


def test_workspace_tag_and_skip_filters(tmp_path: Path) -> None:
    sim = "nvc" if _have("nvc") else ("ghdl" if _have("ghdl") else "")
    if not sim:
        pytest.skip("neither nvc nor ghdl available")

    (tmp_path / "rtl").mkdir()
    (tmp_path / "tb").mkdir()
    (tmp_path / "rtl" / "ws_mux2.vhd").write_text(_MUX_VHD, encoding="utf-8")
    (tmp_path / "tb" / "tb_alpha.vhd").write_text(_tb_src("tb_alpha", "0", 'x"55"'), encoding="utf-8")
    (tmp_path / "tb" / "tb_beta.vhd").write_text(_tb_src("tb_beta", "1", 'x"aa"'), encoding="utf-8")
    (tmp_path / "tb" / "tb_gamma.vhd").write_text(_tb_src("tb_gamma", "0", 'x"55"'), encoding="utf-8")
    (tmp_path / ".tbf.yaml").write_text(
        f"sim: {sim}\n"
        "sources:\n"
        '  - "rtl/*.vhd"\n'
        '  - "tb/tb_*.vhd"\n'
        "benches:\n"
        "  tb_alpha:\n"
        "    tags: [smoke]\n"
        "  tb_beta:\n"
        "    tags: [regression]\n"
        "    skip: true\n"
        "  tb_gamma:\n"
        "    tags: [smoke]\n"
        "    skip: true\n",
        encoding="utf-8",
    )

    junit_skip = tmp_path / "skip.junit.xml"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "tbf",
            "run",
            "--discover",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "wd_tag"),
            "--tag",
            "smoke",
            "--junit-xml",
            str(junit_skip),
            "--format",
            "json",
        ],
        cwd=str(tmp_path),
        env=_sub_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    d1 = json.loads(proc.stdout)
    assert d1["passed"] == 1
    assert d1["skipped"] == 1
    assert d1["total"] == 2
    by_tb = {row["tb"]: row["verdict"] for row in d1["results"]}
    assert by_tb == {"tb_alpha": "PASS", "tb_gamma": "SKIP"}

    jroot = ET.parse(junit_skip).getroot()
    assert jroot.attrib["skipped"] == "1"

    proc_inc = subprocess.run(
        [
            sys.executable,
            "-m",
            "tbf",
            "run",
            "--discover",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "wd_inc"),
            "--tag",
            "smoke",
            "--include-skipped",
            "--format",
            "json",
        ],
        cwd=str(tmp_path),
        env=_sub_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert proc_inc.returncode == 0, proc_inc.stdout + proc_inc.stderr
    d2 = json.loads(proc_inc.stdout)
    assert d2["passed"] == 2
    assert d2["skipped"] == 0
    assert [row["tb"] for row in d2["results"]] == ["tb_alpha", "tb_gamma"]


def test_watch_multi_bench_affected_planning(tmp_path: Path) -> None:
    (tmp_path / "rtl").mkdir()
    (tmp_path / "tb").mkdir()
    shared = tmp_path / "rtl" / "shared_pkg.vhd"
    shared.write_text("package shared_pkg is constant C_X : integer := 1; end package;\n", encoding="utf-8")
    other = tmp_path / "rtl" / "other.vhd"
    other.write_text("entity other_ent is end entity;\narchitecture rtl of other_ent is begin end;\n", encoding="utf-8")

    (tmp_path / "tb" / "tb_u1.vhd").write_text(
        "use work.shared_pkg.all;\nentity tb_u1 is end;\narchitecture sim of tb_u1 is begin end;\n",
        encoding="utf-8",
    )
    (tmp_path / "tb" / "tb_u2.vhd").write_text(
        "use work.shared_pkg.all;\nentity tb_u2 is end;\narchitecture sim of tb_u2 is begin end;\n",
        encoding="utf-8",
    )
    (tmp_path / "tb" / "tb_indep.vhd").write_text(
        "entity tb_indep is end;\narchitecture sim of tb_indep is begin\n"
        "  u : entity work.other_ent;\n"
        "end;\n",
        encoding="utf-8",
    )

    hits = affected_benches([shared], tmp_path)
    assert hits == ["tb_u1", "tb_u2"]
    planned = _plan_next_runs(
        "workspace",
        ["run", "workspace", "--sim", "nvc", "--memo", "--format", "card"],
        hits,
    )
    assert planned == [
        ("tb_u1", ["run", "tb_u1", "--sim", "nvc", "--memo", "--format", "card"]),
        ("tb_u2", ["run", "tb_u2", "--sim", "nvc", "--memo", "--format", "card"]),
    ]


def test_gen_init_emits_prefer_and_osvvm_hint(tmp_path: Path) -> None:
    (tmp_path / "rtl").mkdir()
    (tmp_path / "sim").mkdir()
    (tmp_path / "tb").mkdir()
    (tmp_path / "rtl" / "prims.vhd").write_text(
        "entity my_prim is end entity;\narchitecture rtl of my_prim is begin end;\n",
        encoding="utf-8",
    )
    (tmp_path / "sim" / "prims.vhd").write_text(
        "entity my_prim is end entity;\narchitecture sim of my_prim is begin end;\n",
        encoding="utf-8",
    )
    (tmp_path / "tb" / "tb_ex.vhd").write_text(
        "library osvvm;\nuse osvvm.NamePkg.all;\nentity tb_ex is end entity;\n",
        encoding="utf-8",
    )

    proc = subprocess.run(
        [sys.executable, "-m", "tbf", "gen", "init", "--dir", str(tmp_path)],
        cwd=str(tmp_path),
        env=_sub_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    cfg_txt = (tmp_path / ".tbf.yaml").read_text(encoding="utf-8")
    assert "prefer:" in cfg_txt
    assert '"sim/**"' in cfg_txt
    assert "osvvm" in proc.stdout.lower()


def test_workspace_ci_hardening_repeat_cobertura_ghdl_failfast_and_card_isolated(tmp_path: Path) -> None:
    if not _have("nvc"):
        pytest.skip("nvc is required")

    (tmp_path / "rtl").mkdir()
    (tmp_path / "tb").mkdir()
    (tmp_path / "rtl" / "ws_mux2.vhd").write_text(_MUX_VHD, encoding="utf-8")
    (tmp_path / "tb" / "tb_ws_iso.vhd").write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "library tbf;\n"
        "use tbf.tbf_pkg.all;\n"
        "entity tb_ws_iso is end entity;\n"
        "architecture sim of tb_ws_iso is\n"
        "  signal sel : std_logic := '0';\n"
        "  signal a   : std_logic_vector(7 downto 0) := x\"aa\";\n"
        "  signal b   : std_logic_vector(7 downto 0) := x\"55\";\n"
        "  signal y   : std_logic_vector(7 downto 0);\n"
        "begin\n"
        "  dut : entity work.ws_mux2 port map (sel => sel, a => a, b => b, y => y);\n"
        "  process begin\n"
        "    tbf_init(\"tb_ws_iso\");\n"
        "    if tbf_run(\"t1\") then\n"
        "      wait for 5 ns;\n"
        "      check_eq(y, x\"55\", \"t1\");\n"
        "    end if;\n"
        "    tbf_finish;\n"
        "    wait;\n"
        "  end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    (tmp_path / ".tbf.yaml").write_text(
        "sim: nvc\n"
        "sources:\n"
        '  - "rtl/*.vhd"\n'
        '  - "tb/tb_*.vhd"\n'
        "benches:\n"
        "  tb_ws_iso:\n"
        "    isolate_tests: true\n",
        encoding="utf-8",
    )

    ws_wd = tmp_path / "ws_repeat"
    cob1 = tmp_path / "cob1.xml"
    cob2 = tmp_path / "cob2.xml"
    for cob in (cob1, cob2):
        p = subprocess.run(
            [
                sys.executable,
                "-m",
                "tbf",
                "run",
                "--discover",
                "--sim",
                "nvc",
                "--workdir",
                str(ws_wd),
                "--cobertura",
                str(cob),
                "--format",
                "card",
            ],
            cwd=str(tmp_path),
            env=_sub_env(tmp_path),
            capture_output=True,
            text=True,
        )
        assert p.returncode == 0, p.stdout + p.stderr
        assert "PASS  tb_ws_iso" in p.stdout
        assert "ERROR" not in p.stdout
        assert "warning:" not in p.stderr.lower()
        assert cob.is_file()

    if _have("ghdl"):
        p_ghdl = subprocess.run(
            [
                sys.executable,
                "-m",
                "tbf",
                "run",
                "--discover",
                "--sim",
                "ghdl",
                "--workdir",
                str(tmp_path / "ws_ghdl"),
                "--cobertura",
                str(tmp_path / "ghdl.xml"),
            ],
            cwd=str(tmp_path),
            env=_sub_env(tmp_path),
            capture_output=True,
            text=True,
        )
        assert p_ghdl.returncode == 2
        assert "only supported on nvc, fork, and forkline" in p_ghdl.stderr


def test_gen_init_suffix_tb_and_multilib_osvvm(tmp_path: Path) -> None:
    (tmp_path / "rtl").mkdir()
    (tmp_path / "tb").mkdir()
    (tmp_path / "rtl" / "blk.vhd").write_text("entity blk is end entity;\n", encoding="utf-8")
    (tmp_path / "tb" / "blk_tb.vhd").write_text(
        "library ieee, osvvm;\nuse osvvm.NamePkg.all;\nentity blk_tb is end entity;\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-m", "tbf", "gen", "init", "--dir", str(tmp_path)],
        cwd=str(tmp_path),
        env=_sub_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    cfg_txt = (tmp_path / ".tbf.yaml").read_text(encoding="utf-8")
    assert '"**/*_tb.vhd"' in cfg_txt
    assert "osvvm" in proc.stdout.lower()

