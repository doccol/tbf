"""Unit and live E2E tests for composite `tbf verify signoff` workflow."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from _tbf_cli_util import REPO
from tbf.cli import main
from tbf.commands.signoff import _format_llm_signoff, _uses_non_work_libs, run_signoff


def _ensure_nvc() -> str | None:
    cand = REPO.parent / "nvc" / "build" / "bin"
    if cand.is_dir() and str(cand) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(cand) + os.pathsep + os.environ.get("PATH", "")
    return shutil.which("nvc")


def _all_live_tools_ready() -> bool:
    return bool(_ensure_nvc() and shutil.which("forkline") and shutil.which("z3"))


def _fake_sim(available: bool = True):
    return SimpleNamespace(available=lambda: available)


def test_signoff_stage_parsing_and_error_exits(tmp_path: Path, monkeypatch) -> None:
    tb = tmp_path / "tb_demo.vhd"
    tb.write_text("entity tb_demo is end entity;\n", encoding="utf-8")

    monkeypatch.setattr("tbf_cosim.sims.get_sim", lambda name: _fake_sim(name == "nvc"))

    rc_bad_stage, doc_bad_stage = run_signoff(str(tb), stages="run,unknown_stage", workdir=tmp_path / "wd1")
    assert rc_bad_stage == 2
    assert doc_bad_stage["verdict"] == "ERROR"
    assert "unknown signoff stage" in doc_bad_stage["error"]

    rc_multi, doc_multi = run_signoff(str(tb), require_multi_sim=True, workdir=tmp_path / "wd2")
    assert rc_multi == 2
    assert "require-multi-sim" in doc_multi["error"]


def test_signoff_compile_error_short_circuit_and_strict_stages(tmp_path: Path, monkeypatch) -> None:
    dut = tmp_path / "dut.vhd"
    dut.write_text("-- psl assert always (a = '0');\nentity dut is end entity;\n", encoding="utf-8")
    tb = tmp_path / "tb_dut.vhd"
    tb.write_text("entity tb_dut is end entity;\n", encoding="utf-8")

    monkeypatch.setattr("tbf_cosim.sims.get_sim", lambda name: _fake_sim(name == "nvc"))

    def fake_run_subcli(cmd: list[str], cwd: Path, timeout_s: float = 240.0):
        wd_idx = cmd.index("--workdir")
        sub_wd = Path(cmd[wd_idx + 1])
        sub_wd.mkdir(parents=True, exist_ok=True)
        (sub_wd / "tbf_summary.json").write_text(
            json.dumps(
                {
                    "sim": "nvc",
                    "totals": None,
                    "error": "compile failed",
                    "compile_diagnostics": {
                        "sim": "nvc",
                        "stage": "analyze",
                        "diagnostics": [
                            {
                                "file": str(dut),
                                "line": 2,
                                "col": 7,
                                "code": "E_PARSE_EXPECT",
                                "message": "expected ';' before entity",
                                "snippet": ["  2 | entity dut is end entity;", "    |       ^"],
                                "hints": ["Check for a missing semicolon ';' on the preceding statement."],
                                "is_cascade": False,
                            }
                        ],
                    },
                }
            ),
            encoding="utf-8",
        )
        return 2, "{}", "", 15

    monkeypatch.setattr("tbf.commands.signoff._run_subcli", fake_run_subcli)

    rc, doc = run_signoff(
        str(tb),
        dut=str(dut),
        sims="nvc",
        stages="run,cdc,chaos,adequacy,formal",
        workdir=tmp_path / "wd_compile",
    )
    assert rc == 2
    assert doc["verdict"] == "ERROR"
    assert doc["stages"]["run"]["status"] == "error"
    for st_name in ("cdc", "chaos", "adequacy", "formal"):
        assert doc["stages"][st_name]["status"] == "skipped"
        assert "compile/tool error" in doc["stages"][st_name]["reason"]
    assert doc["actionable_next_steps"][0].startswith("Fix compile error")
    llm_lines = _format_llm_signoff(doc)
    assert len(llm_lines) <= 15
    joined = "\n".join(llm_lines)
    assert "[E_PARSE_EXPECT]" in joined
    assert "src:" in joined

    # Strict stages fails if forkline is missing on a stage that succeeds in run
    def fake_run_pass(cmd: list[str], cwd: Path, timeout_s: float = 240.0):
        if "run" in cmd:
            wd_idx = cmd.index("--workdir")
            sub_wd = Path(cmd[wd_idx + 1])
            sub_wd.mkdir(parents=True, exist_ok=True)
            (sub_wd / "tbf_summary.json").write_text(json.dumps({"sim": "nvc", "totals": {"failures": 0}}), encoding="utf-8")
            return 0, "{}", "", 10
        if "fault" in cmd:
            return 0, json.dumps({"schema": "tbf.adequacy/1", "sampled": 4, "scores": {"tb_dut": {"nvc": {"killed": 4, "survived": 0, "valid": 4, "score": 100.0}}}}), "", 10
        return 0, "{}", "", 5

    monkeypatch.setattr("tbf.commands.signoff._run_subcli", fake_run_pass)
    rc_s, doc_s = run_signoff(
        str(tb),
        dut=str(dut),
        sims="nvc",
        stages="run,cdc,adequacy",
        strict_stages=True,
        workdir=tmp_path / "wd_strict",
    )
    assert rc_s == 2
    assert doc_s["stages"]["cdc"]["status"] == "error"


def test_signoff_non_work_lib_adequacy_routing_and_error_first_digest(tmp_path: Path, monkeypatch) -> None:
    dut = tmp_path / "cnt.vhd"
    dut.write_text("entity cnt is end entity;\n", encoding="utf-8")
    tb_tbf = tmp_path / "tb_cnt.vhd"
    tb_tbf.write_text(
        "-- library comment only\nlibrary tbf;\nuse tbf.tbf_pkg.all;\nentity tb_cnt is end entity;\n",
        encoding="utf-8",
    )
    tb_plain = tmp_path / "tb_plain.vhd"
    tb_plain.write_text(
        "-- library tbf; inside comment should not trigger\nlibrary ieee;\nentity tb_plain is end entity;\n",
        encoding="utf-8",
    )
    assert _uses_non_work_libs([str(tb_tbf)]) is True
    assert _uses_non_work_libs([str(tb_plain)]) is False

    monkeypatch.setattr("tbf_cosim.sims.get_sim", lambda name: _fake_sim(name in ("nvc", "forkline")))
    monkeypatch.setattr("tbf.commands.signoff.find_smt_solver", lambda _p=None: ("z3", "/usr/bin/z3"))

    calls: list[list[str]] = []

    def fake_subcli_tbf_pkg(cmd: list[str], cwd: Path, timeout_s: float = 240.0):
        calls.append(cmd)
        subcmd = cmd[3:5]
        if subcmd == ["run", "tb_cnt"]:
            wd = Path(cmd[cmd.index("--workdir") + 1])
            wd.mkdir(parents=True, exist_ok=True)
            (wd / "tbf_summary.json").write_text(json.dumps({"sim": "nvc", "totals": {"failures": 0}}), encoding="utf-8")
            return 0, "{}", "", 10
        if subcmd == ["verify", "cdc"]:
            return 1, json.dumps(
                {
                    "status": "FAIL",
                    "findings_total": 1,
                    "crossings_total": 1,
                    "findings": [
                        {
                            "class": "unsynchronized",
                            "severity": "error",
                            "src": ".cnt.r_a",
                            "dst": ".cnt.r_b",
                            "file": str(dut),
                            "line": 12,
                        }
                    ],
                }
            ), "", 12
        if subcmd == ["verify", "chaos"]:
            return 1, json.dumps(
                {
                    "status": "FAIL",
                    "divergences_count": 1,
                    "rdw_collisions": 0,
                    "divergences": [{"path": ".tb_cnt.q", "first_time_ns": 5, "culprits": [".tb_cnt.u.r_reg"]}],
                }
            ), "", 12
        if subcmd == ["verify", "fault"]:
            sim = cmd[cmd.index("--sim") + 1]
            if tb_tbf.stem in cmd[5]:
                assert sim == "nvc"
                return 0, json.dumps(
                    {
                        "schema": "tbf.adequacy/1",
                        "sampled": 5,
                        "scores": {"tb_cnt": {"nvc": {"killed": 5, "survived": 0, "valid": 5, "score": 100.0}}},
                    }
                ), "", 25
            # Plain TB tries forkline first, hits sema error, falls back to nvc
            if sim == "forkline":
                return 2, json.dumps({"error": "golden testbench failed to compile: sema error"}), "", 8
            return 0, json.dumps(
                {
                    "schema": "tbf.adequacy/1",
                    "sampled": 4,
                    "scores": {"tb_plain": {"nvc": {"killed": 3, "survived": 1, "valid": 4, "score": 75.0}}},
                }
            ), "", 20
        if subcmd == ["verify", "formal"]:
            return 2, json.dumps({"status": "ERROR", "error": "psl_props=0"}), "", 5
        return 0, "{}", "", 5

    monkeypatch.setattr("tbf.commands.signoff._run_subcli", fake_subcli_tbf_pkg)

    rc, doc = run_signoff(
        str(tb_tbf),
        dut=str(dut),
        sims="nvc,forkline",
        stages="run,cdc,chaos,adequacy,formal",
        workdir=tmp_path / "wd_route",
    )
    assert rc == 2  # formal errored while cdc/chaos failed -> blocking ERROR wins
    assert doc["stages"]["adequacy"]["sim"] == "nvc"
    assert doc["stages"]["adequacy"]["total_mutants"] == 5
    assert doc["stages"]["adequacy"]["mutation_score_pct"] == 100.0
    assert doc["actionable_next_steps"][0] == "psl_props=0"
    assert any("cnt.vhd:12" in s and ".cnt.r_a -> .cnt.r_b" in s for s in doc["actionable_next_steps"])
    assert any("culprit=.tb_cnt.u.r_reg" in s for s in doc["actionable_next_steps"])

    llm_lines = _format_llm_signoff(doc)
    assert len(llm_lines) <= 15
    llm_txt = "\n".join(llm_lines)
    assert "FAIL cdc:" in llm_txt and "cnt.vhd:12" in llm_txt
    assert "FAIL chaos:" in llm_txt and "culprit=.tb_cnt.u.r_reg" in llm_txt
    assert "ERR  formal:" in llm_txt

    # Plain TB without non-work lib: starts with forkline, falls back to nvc on sema error
    calls.clear()
    rc_fb, doc_fb = run_signoff(
        str(tb_plain),
        dut=str(dut),
        sims="nvc",
        stages="run,adequacy",
        workdir=tmp_path / "wd_fb",
    )
    assert rc_fb == 0
    fault_sims = [c[c.index("--sim") + 1] for c in calls if c[3:5] == ["verify", "fault"]]
    assert fault_sims == ["forkline", "nvc"]
    assert doc_fb["stages"]["adequacy"]["sim"] == "nvc"
    assert doc_fb["stages"]["adequacy"]["mutation_score_pct"] == 75.0

    # Raw Forkline mutate JSON with survived_distinguishable=2 sums without double counting on forkline_mutate
    def fake_forkline_dist(cmd: list[str], cwd: Path, timeout_s: float = 240.0):
        if cmd[3:5] == ["run", "tb_plain"]:
            wd = Path(cmd[cmd.index("--workdir") + 1])
            wd.mkdir(parents=True, exist_ok=True)
            (wd / "tbf_summary.json").write_text(json.dumps({"sim": "nvc", "totals": {"failures": 0}}), encoding="utf-8")
            return 0, "{}", "", 10
        return (
            1,
            json.dumps(
                {
                    "status": "FAIL",
                    "mode": "forkline_mutate",
                    "total_mutants": 7,
                    "killed": 4,
                    "survived": 2,
                    "survived_distinguishable": 2,
                    "equivalent_proved": 1,
                    "mutation_score_pct": 66.7,
                }
            ),
            "",
            12,
        )

    monkeypatch.setattr("tbf.commands.signoff._run_subcli", fake_forkline_dist)
    rc_d, doc_d = run_signoff(str(tb_plain), dut=str(dut), sims="nvc", stages="run,adequacy", workdir=tmp_path / "wd_dist")
    assert rc_d == 1
    assert doc_d["stages"]["adequacy"]["survived"] == 2

    def fake_raw_dist(cmd: list[str], cwd: Path, timeout_s: float = 240.0):
        if cmd[3:5] == ["run", "tb_plain"]:
            wd = Path(cmd[cmd.index("--workdir") + 1])
            wd.mkdir(parents=True, exist_ok=True)
            (wd / "tbf_summary.json").write_text(json.dumps({"sim": "nvc", "totals": {"failures": 0}}), encoding="utf-8")
            return 0, "{}", "", 10
        return (
            1,
            json.dumps(
                {
                    "total_mutants": 7,
                    "killed": 4,
                    "survived": 0,
                    "survived_distinguishable": 2,
                    "equivalent_proved": 1,
                    "mutation_score_pct": 66.7,
                }
            ),
            "",
            12,
        )

    monkeypatch.setattr("tbf.commands.signoff._run_subcli", fake_raw_dist)
    rc_r, doc_r = run_signoff(str(tb_plain), dut=str(dut), sims="nvc", stages="run,adequacy", workdir=tmp_path / "wd_rawdist")
    assert rc_r == 1
    assert doc_r["stages"]["adequacy"]["survived"] == 2


@pytest.mark.skipif(not _all_live_tools_ready(), reason="nvc, forkline, and z3 required")
def test_live_signoff_end_to_end_matrix(tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)

    # 1. Clean PSL DUT + tbf_pkg TB -> rc == 0 across run, cdc, chaos, adequacy, formal
    clean_dut = tmp_path / "clean_cnt.vhd"
    clean_dut.write_text(
        "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;\n"
        "entity clean_cnt is\n"
        "  port (clk, rst, en : in std_logic; cnt : out unsigned(2 downto 0));\n"
        "end entity;\n"
        "architecture rtl of clean_cnt is\n"
        "  signal r_cnt : unsigned(2 downto 0) := (others => '0');\n"
        "begin\n"
        "  process (clk) begin\n"
        "    if rising_edge(clk) then\n"
        "      if rst = '1' then r_cnt <= (others => '0');\n"
        "      elsif en = '1' then\n"
        "        if r_cnt = \"100\" then r_cnt <= (others => '0'); else r_cnt <= r_cnt + 1; end if;\n"
        "      end if;\n"
        "    end if;\n"
        "  end process;\n"
        "  cnt <= r_cnt;\n"
        "  -- psl default clock is rising_edge(clk);\n"
        "  -- psl assert always (r_cnt /= \"111\");\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    clean_tb = tmp_path / "tb_clean_cnt.vhd"
    clean_tb.write_text(
        "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;\n"
        "use std.env.all;\nlibrary tbf; use tbf.tbf_pkg.all;\n"
        "entity tb_clean_cnt is end entity;\n"
        "architecture sim of tb_clean_cnt is\n"
        "  signal clk, rst, en : std_logic := '0'; signal cnt : unsigned(2 downto 0);\n"
        "begin\n"
        "  u: entity work.clean_cnt port map (clk => clk, rst => rst, en => en, cnt => cnt);\n"
        "  process begin\n"
        "    tbf_init(\"tb_clean_cnt\"); tbf_test(\"basic\");\n"
        "    rst <= '1'; wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
        "    check_eq(to_integer(cnt), 0, \"rst\"); rst <= '0'; en <= '1';\n"
        "    for i in 1 to 5 loop\n"
        "      wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
        "      if i < 5 then check_eq(to_integer(cnt), i, \"inc\"); else check_eq(to_integer(cnt), 0, \"wrap\"); end if;\n"
        "    end loop;\n"
        "    tbf_finish; finish;\n"
        "  end process;\nend architecture;\n",
        encoding="utf-8",
    )

    wd_clean = tmp_path / "wd_clean"
    capsys.readouterr()
    rc_clean = main(
        [
            "verify",
            "signoff",
            str(clean_tb),
            "--dut",
            str(clean_dut),
            "--sims",
            "nvc",
            "--stages",
            "run,cdc,chaos,adequacy,formal",
            "--min-score",
            "50",
            "--budget",
            "8",
            "--formal-cycles",
            "6",
            "--solver",
            "z3",
            "--stop-time",
            "200ns",
            "--workdir",
            str(wd_clean),
            "--format",
            "llm",
        ]
    )
    out_clean = capsys.readouterr().out
    assert rc_clean == 0, out_clean
    assert len(out_clean.strip().splitlines()) <= 15
    assert "SIGNOFF PASS" in out_clean
    sdoc = json.loads((wd_clean / "tbf_signoff.json").read_text(encoding="utf-8"))
    assert sdoc["stages"]["adequacy"]["sim"] == "nvc"
    assert sdoc["stages"]["adequacy"]["status"] == "pass"
    assert sdoc["stages"]["formal"]["status"] == "pass"

    # 2. CDC bug -> rc == 1 with file:line
    cdc_dut = tmp_path / "cdc_e2e.vhd"
    cdc_dut.write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity cdc_e2e is port (clk_a, clk_b, d : in std_logic; q : out std_logic); end entity;\n"
        "architecture rtl of cdc_e2e is signal r_a, r_b : std_logic := '0'; begin\n"
        "  process (clk_a) begin if rising_edge(clk_a) then r_a <= d; end if; end process;\n"
        "  process (clk_b) begin if rising_edge(clk_b) then r_b <= r_a; end if; end process;\n"
        "  q <= r_b;\nend architecture;\n",
        encoding="utf-8",
    )
    cdc_tb = tmp_path / "tb_cdc_e2e.vhd"
    cdc_tb.write_text(
        "library ieee; use ieee.std_logic_1164.all;\nentity tb_cdc_e2e is end entity;\n"
        "architecture sim of tb_cdc_e2e is signal ca, cb, d, q : std_logic := '0'; begin\n"
        "  u: entity work.cdc_e2e port map (clk_a=>ca, clk_b=>cb, d=>d, q=>q);\nend architecture;\n",
        encoding="utf-8",
    )
    capsys.readouterr()
    rc_cdc = main(
        ["verify", "signoff", str(cdc_tb), "--dut", str(cdc_dut), "--sims", "nvc", "--stages", "cdc", "--workdir", str(tmp_path / "wd_cdc"), "--format", "llm"]
    )
    out_cdc = capsys.readouterr().out
    assert rc_cdc == 1
    assert "FAIL cdc:" in out_cdc and "cdc_e2e.vhd:" in out_cdc

    # 3. Chaos divergence -> rc == 1 with culprit
    ch_dut = tmp_path / "ch_e2e.vhd"
    ch_dut.write_text(
        "library ieee; use ieee.std_logic_1164.all;\nentity ch_e2e is port (clk : in std_logic; q : out std_logic); end entity;\n"
        "architecture rtl of ch_e2e is signal r_u : std_logic; begin\n"
        "  process (clk) begin if rising_edge(clk) then r_u <= r_u; end if; end process;\n"
        "  q <= r_u;\nend architecture;\n",
        encoding="utf-8",
    )
    ch_tb = tmp_path / "tb_ch_e2e.vhd"
    ch_tb.write_text(
        "library ieee; use ieee.std_logic_1164.all; use std.env.all;\nentity tb_ch_e2e is end entity;\n"
        "architecture sim of tb_ch_e2e is signal clk, q : std_logic := '0'; begin\n"
        "  u: entity work.ch_e2e port map (clk=>clk, q=>q);\n"
        "  process begin for i in 1 to 3 loop wait for 5 ns; clk<='1'; wait for 5 ns; clk<='0'; end loop; finish; end process;\nend architecture;\n",
        encoding="utf-8",
    )
    capsys.readouterr()
    rc_ch = main(
        ["verify", "signoff", str(ch_tb), "--dut", str(ch_dut), "--sims", "nvc", "--stages", "chaos", "--chaos-seeds", "3", "--workdir", str(tmp_path / "wd_ch"), "--format", "llm"]
    )
    out_ch = capsys.readouterr().out
    assert rc_ch == 1
    assert "FAIL chaos:" in out_ch and "culprit=" in out_ch

    # 4. Weak TB -> adequacy rc == 1
    weak_tb = tmp_path / "tb_weak_e2e.vhd"
    weak_tb.write_text(
        "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all; use std.env.all;\n"
        "entity tb_weak_e2e is end entity;\n"
        "architecture sim of tb_weak_e2e is signal clk, rst, en : std_logic := '0'; signal cnt : unsigned(2 downto 0); begin\n"
        "  u: entity work.clean_cnt port map (clk=>clk, rst=>rst, en=>en, cnt=>cnt);\n"
        "  process begin rst<='1'; wait for 5 ns; clk<='1'; wait for 5 ns; clk<='0'; assert cnt=\"000\" severity failure; finish; end process;\nend architecture;\n",
        encoding="utf-8",
    )
    capsys.readouterr()
    rc_wk = main(
        [
            "verify", "signoff", str(weak_tb), "--dut", str(clean_dut), "--sims", "nvc",
            "--stages", "run,adequacy", "--min-score", "95", "--budget", "8",
            "--workdir", str(tmp_path / "wd_wk"), "--format", "json",
        ]
    )
    doc_wk = json.loads(capsys.readouterr().out)
    assert rc_wk == 1
    assert doc_wk["stages"]["adequacy"]["status"] == "fail"

    # 5. PSL formal failure -> rc == 1
    psl_bad = tmp_path / "psl_bad.vhd"
    psl_bad.write_text(
        "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;\n"
        "entity psl_bad is port (clk, rst : in std_logic; q : out unsigned(2 downto 0)); end entity;\n"
        "architecture rtl of psl_bad is signal r : unsigned(2 downto 0) := (others => '0'); begin\n"
        "  process (clk) begin if rising_edge(clk) then if rst='1' then r<=\"000\"; else r<=r+1; end if; end if; end process;\n"
        "  q <= r;\n  -- psl default clock is rising_edge(clk);\n  -- psl assert always (r < \"011\");\nend architecture;\n",
        encoding="utf-8",
    )
    psl_tb = tmp_path / "tb_psl_bad.vhd"
    psl_tb.write_text("entity tb_psl_bad is end entity;\n", encoding="utf-8")
    capsys.readouterr()
    rc_frm = main(
        [
            "verify", "signoff", str(psl_tb), "--dut", str(psl_bad), "--sims", "nvc",
            "--stages", "formal", "--formal-cycles", "8", "--solver", "z3",
            "--workdir", str(tmp_path / "wd_frm"), "--format", "json",
        ]
    )
    doc_frm = json.loads(capsys.readouterr().out)
    assert rc_frm == 1
    assert doc_frm["stages"]["formal"]["status"] == "fail"

    # 6. Compile syntax error -> rc == 2 with compile_diagnostics
    syn_bad = tmp_path / "syn_bad.vhd"
    syn_bad.write_text(
        "library ieee; use ieee.std_logic_1164.all;\nentity syn_bad is port (clk : in std_logic; q : out std_logic); end entity;\n"
        "architecture rtl of syn_bad is begin q <= missing_sig\nend architecture;\n",
        encoding="utf-8",
    )
    capsys.readouterr()
    rc_syn = main(
        ["verify", "signoff", str(syn_bad), "--sims", "nvc", "--stages", "run,cdc", "--workdir", str(tmp_path / "wd_syn"), "--format", "llm"]
    )
    out_syn = capsys.readouterr().out
    assert rc_syn == 2
    assert "SIGNOFF ERROR" in out_syn
    assert len(out_syn.strip().splitlines()) <= 15
    syn_doc = json.loads((tmp_path / "wd_syn" / "tbf_signoff.json").read_text(encoding="utf-8"))
    assert syn_doc["compile_diagnostics"] is not None


def test_signoff_hardening_early_errors_timeout_start_cwd_and_xsim(tmp_path: Path, monkeypatch, capsys) -> None:
    import subprocess
    from types import SimpleNamespace

    # 1. Early exit-2 in --format llm includes error: line and omits blank artifact:
    monkeypatch.setattr("tbf_cosim.sims.get_sim", lambda name: _fake_sim(name == "nvc"))
    capsys.readouterr()
    rc_bad = main(["verify", "signoff", "tb_missing", "--stages", "run,bogus", "--format", "llm"])
    out_bad = capsys.readouterr().out
    assert rc_bad == 2
    assert "SIGNOFF ERROR" in out_bad
    assert "error: unknown signoff stage" in out_bad
    assert "artifact:" not in out_bad

    rc_multi = main(["verify", "signoff", "tb_missing", "--require-multi-sim", "--format", "llm"])
    out_multi = capsys.readouterr().out
    assert rc_multi == 2
    assert "error: --require-multi-sim" in out_multi
    assert "artifact:" not in out_multi

    # 2. subprocess.TimeoutExpired inside a stage produces rc=2, preserves run stage, and writes tbf_signoff.json
    proj = tmp_path / "proj"
    proj.mkdir()
    dut = proj / "dut_rel.vhd"
    dut.write_text("-- psl assert always (a = '1');\nentity dut_rel is end entity;\n", encoding="utf-8")
    tb = proj / "tb_rel.vhd"
    tb.write_text("entity tb_rel is end entity;\n", encoding="utf-8")
    extra = proj / "helper.vhd"
    extra.write_text("entity helper is end entity;\n", encoding="utf-8")
    sdc = proj / "clocks.sdc"
    sdc.write_text("create_clock -period 10 [get_ports clk]\n", encoding="utf-8")

    monkeypatch.setattr("tbf_cosim.sims.get_sim", lambda name: _fake_sim(name in ("nvc", "forkline")))

    def fake_subprocess_timeout(cmd, cwd=None, env=None, capture_output=True, text=True, timeout=240.0):
        cmd_list = list(cmd)
        if cmd_list[3:5] == ["run", str(tb.resolve())]:
            sub_wd = Path(cmd_list[cmd_list.index("--workdir") + 1])
            sub_wd.mkdir(parents=True, exist_ok=True)
            (sub_wd / "tbf_summary.json").write_text(json.dumps({"sim": "nvc", "totals": {"failures": 0}}), encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="{}", stderr="")
        if cmd_list[3:5] == ["verify", "cdc"]:
            raise subprocess.TimeoutExpired(cmd=cmd_list, timeout=timeout, output=b"partial")
        raise AssertionError(f"unexpected cmd {cmd_list}")

    monkeypatch.setattr("tbf.commands.signoff.subprocess.run", fake_subprocess_timeout)
    rc_to, doc_to = run_signoff(
        "tb_rel.vhd",
        dut="dut_rel.vhd",
        src=["helper.vhd"],
        sdc="clocks.sdc",
        workdir="wd_rel",
        start_cwd=proj,
        sims="nvc",
        stages="run,cdc",
        timeout_s=7,
    )
    assert rc_to == 2
    assert doc_to["stages"]["run"]["status"] == "pass"
    assert doc_to["stages"]["cdc"]["status"] == "error"
    assert "timed out after 7s" in doc_to["stages"]["cdc"]["error"]
    assert "timed out" in doc_to["actionable_next_steps"][0]
    assert (proj / "wd_rel" / "tbf_signoff.json").is_file()

    # 3. start_cwd relative resolution checks across run, cdc, adequacy, and formal
    seen_cmds: list[list[str]] = []
    monkeypatch.setattr("tbf.commands.signoff.find_smt_solver", lambda _p=None: ("z3", "/usr/bin/z3"))

    def fake_run_subcli_rel(cmd: list[str], cwd: Path, timeout_s: float = 240.0):
        seen_cmds.append(list(cmd))
        if cmd[3] == "run":
            sub_wd = Path(cmd[cmd.index("--workdir") + 1])
            sub_wd.mkdir(parents=True, exist_ok=True)
            (sub_wd / "tbf_summary.json").write_text(json.dumps({"sim": "nvc", "totals": {"failures": 0}}), encoding="utf-8")
            return 0, "{}", "", 5
        if cmd[3:5] == ["verify", "adequacy"] or cmd[3:5] == ["verify", "fault"]:
            return 0, json.dumps({"schema": "tbf.adequacy/1", "sampled": 2, "scores": {"tb_rel": {"nvc": {"killed": 2, "survived": 0, "valid": 2, "score": 100.0}}}}), "", 5
        if cmd[3:5] == ["verify", "formal"]:
            return 0, json.dumps({"solver_status": "unsat", "forkline": {"psl_props": 1}}), "", 5
        return 0, "{}", "", 5

    monkeypatch.setattr("tbf.commands.signoff._run_subcli", fake_run_subcli_rel)
    rc_rel, doc_rel = run_signoff(
        "tb_rel.vhd",
        dut="dut_rel.vhd",
        src=["helper.vhd"],
        sdc="clocks.sdc",
        workdir="wd_rel2",
        start_cwd=proj,
        sims="nvc",
        stages="run,cdc,adequacy,formal",
    )
    assert rc_rel == 0
    assert Path(doc_rel["workdir"]) == (proj / "wd_rel2").resolve()
    assert doc_rel["stages"]["formal"]["status"] == "pass"
    cdc_cmd = next(c for c in seen_cmds if c[3:5] == ["verify", "cdc"])
    assert cdc_cmd[cdc_cmd.index("--sdc") + 1] == str(sdc.resolve())
    fault_cmd = next(c for c in seen_cmds if c[3:5] == ["verify", "fault"])
    assert fault_cmd[fault_cmd.index("--dut") + 1] == str(dut.resolve())

    # 4. xsim returning exit code 2 maps to status == "error"
    monkeypatch.setattr("tbf_cosim.sims.get_sim", lambda name: _fake_sim(name in ("nvc", "ghdl")))
    monkeypatch.setattr("tbf.xsim_gate.gate", lambda *_a, **_k: 2)
    rc_xs, doc_xs = run_signoff(
        "tb_rel.vhd",
        dut="dut_rel.vhd",
        start_cwd=proj,
        workdir="wd_xsim",
        sims="nvc,ghdl",
        stages="run,xsim",
    )
    assert rc_xs == 2
    assert doc_xs["stages"]["xsim"]["status"] == "error"
    assert doc_xs["stages"]["xsim"]["rc"] == 2
    assert "xsim exited 2" in doc_xs["actionable_next_steps"][0]

