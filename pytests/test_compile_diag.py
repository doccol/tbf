"""Unit and E2E tests for Tier 1 + Tier 2 compile/elaboration diagnostics."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import REPO, run_tbf
from tbf.cache import CompileCacheError, ensure_elab
from tbf.compile_diag import CompileReport, parse_compile_output
from tbf.human_fmt import format_card


def _ensure_nvc_path() -> str | None:
    cand = REPO.parent / "nvc" / "build" / "bin"
    if cand.is_dir() and str(cand) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(cand) + os.pathsep + os.environ.get("PATH", "")
    return shutil.which("nvc")


def _require_nvc() -> None:
    if _ensure_nvc_path() is None:
        pytest.skip("nvc not available")


def _ext_env() -> dict[str, str]:
    _ensure_nvc_path()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "py")
    env.pop("TBF_PROJECT_ROOT", None)
    return env


def test_parse_nvc_ghdl_questa_forkline_and_cascades(tmp_path: Path) -> None:
    vhd = tmp_path / "design.vhd"
    vhd.write_text(
        "entity sub_e is\n"
        "  port (clk : in std_logic; din : in std_logic_vector(7 downto 0));\n"
        "end entity;\n"
        "architecture rtl of sub_e is begin end architecture;\n",
        encoding="utf-8",
    )

    nvc_log = (
        f"# cmd: nvc --std=2008 -a {vhd}\n"
        "** Error: no visible declaration for UNSIGNED\n"
        f"    > {vhd}:17\n"
        "    |\n"
        " 17 |   signal b : unsigned(7 downto 0);\n"
        "    |              ^^^^^^^^\n"
        "** Error: design unit depends on WORK.BAD which was analysed with errors\n"
        f"    > {vhd}:22\n"
        "    |\n"
        " 22 | architecture rtl of bad is\n"
        "    |                     ^^^\n"
    )
    rep = parse_compile_output(nvc_log, sim="nvc", search_root=tmp_path)
    assert rep.stage == "analyze"
    assert rep.total_errors == 2
    assert rep.cascade_count == 1
    assert len(rep.primary_errors()) == 1
    d0 = rep.diagnostics[0]
    assert d0.file == str(vhd)
    assert d0.line == 17
    assert d0.col == 14
    assert d0.span == 8
    assert any("numeric_std" in h for h in d0.hints)
    assert rep.diagnostics[1].is_cascade is True

    ghdl_win = (
        "E:\\lib\\fiftyfivenm_atoms.vhd:2245:8:error: "
        "first declaration must be the VITAL attribute specification\n"
        "SIGNAL clk_ipd,ena_ipd : STD_LOGIC;\n"
        "       ^\n"
    )
    rep_g = parse_compile_output(ghdl_win, sim="ghdl", search_root=tmp_path)
    assert rep_g.total_errors == 1
    assert rep_g.diagnostics[0].file == "E:\\lib\\fiftyfivenm_atoms.vhd"
    assert rep_g.diagnostics[0].line == 2245
    assert rep_g.diagnostics[0].col == 8
    assert ":error:" in rep_g.summary_line()

    questa_log = (
        "# ** Error: rtl/top.vhd(42): (vcom-1136) Unknown identifier \"rising_edge\".\n"
        "# ** Error: (vopt-1941) Failed to find design unit 'unisim.ibufds'.\n"
    )
    rep_q = parse_compile_output(questa_log, sim="questa", search_root=tmp_path)
    assert rep_q.total_errors == 2
    assert rep_q.diagnostics[0].file == "rtl/top.vhd"
    assert rep_q.diagnostics[0].line == 42
    assert any("std_logic_1164" in h for h in rep_q.diagnostics[0].hints)

    fork_log = (
        "error[E_TYPE]: cannot assign integer to bit_vector\n"
        " --> src/tb_f.vhd:19:5\n"
    )
    rep_f = parse_compile_output(fork_log, sim="forkline", search_root=tmp_path)
    assert rep_f.total_errors == 1
    assert rep_f.diagnostics[0].file == "src/tb_f.vhd"
    assert rep_f.diagnostics[0].line == 19
    assert rep_f.diagnostics[0].col == 5


def test_tier2_hints_tbf_vendor_order_fuzzy_decl_and_types(tmp_path: Path) -> None:
    (tmp_path / "rtl").mkdir()
    mod_a = tmp_path / "rtl" / "consumer.vhd"
    mod_b = tmp_path / "rtl" / "eth_pkg.vhd"
    mod_b.write_text("package eth_pkg is constant C_X : integer := 1; end package;\n", encoding="utf-8")
    mod_a.write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "library tbf;\n"
        "entity sub_ent is\n"
        "  generic (g_W : positive := 8);\n"
        "  port (clk : in std_logic; din : in std_logic_vector(7 downto 0); dout : out std_logic_vector(7 downto 0));\n"
        "end entity sub_ent;\n"
        "entity consumer is end entity;\n"
        "architecture sim of consumer is\n"
        "  signal my_counter_reg : std_logic_vector(7 downto 0);\n"
        "begin\n"
        "  u1 : entity work.sub_ent port map (clk => '0', data_in => my_counter_reg);\n"
        "  p : process begin tbf_chek_eq(1, 1); end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )

    # 1. Compile order: consumer listed BEFORE eth_pkg
    log_order = f"** Error: design unit ETH_PKG not found in library WORK\n    > {mod_a}:2\n"
    rep_order = parse_compile_output(log_order, sources=[str(mod_a), str(mod_b)], search_root=tmp_path)
    assert any("compile-order error" in h and "eth_pkg.vhd" in h for h in rep_order.diagnostics[0].hints)

    # 2. Missing tbf symbol + typo + local fuzzy match + vendor lib + type conversion + entity decl
    log_multi = (
        f"** Error: no visible declaration for CHECK_EQ\n    > {mod_a}:13\n"
        f"** Error: no visible declaration for TBF_CHEK_EQ\n    > {mod_a}:13\n"
        f"** Error: no visible declaration for MY_COUNTR_REG\n    > {mod_a}:12\n"
        "** Error: cannot find library UNISIM\n"
        f"** Error: type of value universal_integer does not match type of target STD_LOGIC_VECTOR\n    > {mod_a}:13\n"
        f"** Error: WORK.SUB_ENT has no port named DATA_IN\n    > {mod_a}:12\n"
    )
    rep = parse_compile_output(log_multi, sources=[str(mod_a)], search_root=tmp_path)
    hints_by_msg = {d.message: d.hints for d in rep.diagnostics}
    assert any("tbf.tbf_pkg" in h for h in hints_by_msg["no visible declaration for CHECK_EQ"])
    assert any("tbf_" in h or "did you mean" in h for h in hints_by_msg["no visible declaration for TBF_CHEK_EQ"])
    assert any("my_counter_reg" in h for h in hints_by_msg["no visible declaration for MY_COUNTR_REG"])
    assert any("--lib unisim" in h for h in hints_by_msg["cannot find library UNISIM"])
    assert any(
        "to_unsigned" in h
        for h in hints_by_msg["type of value universal_integer does not match type of target STD_LOGIC_VECTOR"]
    )
    d_port = next(d for d in rep.diagnostics if "DATA_IN" in d.message)
    assert d_port.related_decl and "entity sub_ent" in d_port.related_decl[0]
    assert any("din" in h for h in d_port.hints)


def test_ensure_elab_preserves_head_and_detail_on_huge_log(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "dummy.vhd"
    src.write_text("entity dummy is end entity;\n", encoding="utf-8")

    huge_head = "** Error: ERR_HEAD_ROOT_CAUSE\n"
    huge_mid = ("cascade line\n" * 1500)
    huge_tail = "** Error: ERR_TAIL_CASCADE\n"

    class _FakeProc:
        returncode = 1
        stdout = huge_head + huge_mid + huge_tail
        stderr = ""

    monkeypatch.setattr("tbf.cache.subprocess.run", lambda *a, **kw: _FakeProc())
    monkeypatch.setattr("tbf.cache.elab_key", lambda *a, **kw: "deadbeef12345678")

    with pytest.raises(CompileCacheError) as exc_info:
        ensure_elab(
            "nvc",
            tmp_path,
            [str(src)],
            "dummy",
            {},
            tmp_path,
            lambda wd: [["nvc", "-a", str(src)]],
        )
    exc = exc_info.value
    assert "ERR_HEAD_ROOT_CAUSE" in str(exc)
    assert "ERR_TAIL_CASCADE" in str(exc)
    assert "see compile.log" in str(exc)
    assert len(exc.detail) == len(huge_head + huge_mid + huge_tail)


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_e2e_compile_errors_card_json_llm_and_verbose(tmp_path: Path, sim: str) -> None:
    if sim == "nvc":
        _require_nvc()
    elif shutil.which("ghdl") is None:
        pytest.skip("ghdl not available")

    sub = tmp_path / "sub_ent.vhd"
    sub.write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "entity sub_ent is\n"
        "  port (clk : in std_logic; din : in std_logic_vector(7 downto 0); dout : out std_logic_vector(7 downto 0));\n"
        "end entity sub_ent;\n"
        "architecture rtl of sub_ent is begin dout <= din; end architecture rtl;\n",
        encoding="utf-8",
    )
    tb = tmp_path / "tb_broken_multi.vhd"
    tb.write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "entity tb_broken_multi is end entity;\n"
        "architecture sim of tb_broken_multi is\n"
        "  signal clk : std_logic := '0';\n"
        "  signal a : std_logic_vector(7 downto 0);\n"
        "  signal b : unsigned(7 downto 0);\n"
        "begin\n"
        "  u1 : entity work.sub_ent port map (clk => clk, data_in => a, dout => a);\n"
        "  process begin\n"
        "    a <= 42;\n"
        "    wait;\n"
        "  end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )

    wd = tmp_path / f"wd_{sim}"
    p_card = run_tbf(
        [
            "run",
            "tb_broken_multi",
            "--sim",
            sim,
            "--src",
            str(sub),
            "--src",
            str(tb),
            "--workdir",
            str(wd),
            "--format",
            "card",
        ]
    )
    assert p_card.returncode == 2, p_card.stdout + p_card.stderr
    clog = wd / "compile.log"
    assert clog.is_file() and clog.stat().st_size > 0
    assert "ERROR  tb_broken_multi" in p_card.stdout
    assert "[1]" in p_card.stdout
    assert "hint " in p_card.stdout
    assert "numeric_std" in p_card.stdout
    assert "decl : entity sub_ent" in p_card.stdout
    assert "compile.log" in p_card.stdout
    if sim == "nvc":
        assert "^^^^" in p_card.stdout
    else:
        assert "|              ^" in p_card.stdout
    assert "did you mean 'din' on entity 'sub_ent'" in p_card.stdout

    # --format json + compile_diagnostics + artifacts.compile_log
    summary = json.loads((wd / "tbf_summary.json").read_text(encoding="utf-8"))
    assert summary["totals"] is None
    assert summary["artifacts"]["compile_log"] == str(clog)
    assert summary["compile_diagnostics"]["total_errors"] >= 2
    assert ":error:" in summary["error"]

    # --format llm
    p_llm = run_tbf(
        [
            "run",
            "tb_broken_multi",
            "--sim",
            sim,
            "--src",
            str(sub),
            "--src",
            str(tb),
            "--workdir",
            str(wd),
            "--format",
            "llm",
        ]
    )
    assert p_llm.returncode == 2
    assert "compile_log:" in p_llm.stdout
    assert "FAIL tb_broken_multi" in p_llm.stdout

    # -v in card mode streams raw simulator output PLUS structured card
    p_verb = run_tbf(
        [
            "run",
            "tb_broken_multi",
            "--sim",
            sim,
            "--src",
            str(sub),
            "--src",
            str(tb),
            "--workdir",
            str(wd),
            "--format",
            "card",
            "-v",
        ]
    )
    assert p_verb.returncode == 2
    if sim == "nvc":
        assert "** Error:" in p_verb.stdout
    else:
        assert ":error:" in p_verb.stdout
    assert "ERROR  tb_broken_multi" in p_verb.stdout


def test_e2e_compile_order_and_nvc_elab_width_mismatch(tmp_path: Path) -> None:
    _require_nvc()
    pkg = tmp_path / "types_pkg.vhd"
    pkg.write_text(
        "package types_pkg is constant C_MAGIC : integer := 7; end package;\n",
        encoding="utf-8",
    )
    top = tmp_path / "tb_need_pkg.vhd"
    top.write_text(
        "use work.types_pkg.all;\n"
        "entity tb_need_pkg is end entity;\n"
        "architecture sim of tb_need_pkg is begin end architecture;\n",
        encoding="utf-8",
    )
    # Wrong order: top before pkg
    wd_ord = tmp_path / "wd_ord"
    p_ord = run_tbf(
        [
            "run",
            "tb_need_pkg",
            "--sim",
            "nvc",
            "--src",
            str(top),
            "--src",
            str(pkg),
            "--workdir",
            str(wd_ord),
            "--format",
            "card",
        ]
    )
    assert p_ord.returncode == 2
    assert "compile-order error" in p_ord.stdout
    assert "types_pkg.vhd" in p_ord.stdout

    # Real NVC elaboration mismatch
    elab_vhd = tmp_path / "tb_elab_bad.vhd"
    elab_vhd.write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "entity sub_w is\n"
        "  generic (g_W : positive := 8);\n"
        "  port (d : in std_logic_vector(g_W - 1 downto 0));\n"
        "end entity sub_w;\n"
        "architecture rtl of sub_w is begin end architecture;\n"
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "entity tb_elab_bad is end entity;\n"
        "architecture sim of tb_elab_bad is\n"
        "  signal s : std_logic_vector(3 downto 0) := (others => '0');\n"
        "begin\n"
        "  u : entity work.sub_w generic map (g_W => 8) port map (d => s);\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    wd_el = tmp_path / "wd_el"
    p_el = run_tbf(
        [
            "run",
            "tb_elab_bad",
            "--sim",
            "nvc",
            "--src",
            str(elab_vhd),
            "--workdir",
            str(wd_el),
            "--format",
            "card",
        ]
    )
    assert p_el.returncode == 2
    assert "ERROR  tb_elab_bad  (elaborate" in p_el.stdout
    assert "actual length 4 does not match formal length 8" in p_el.stdout
    assert "note : generic G_W => 8" in p_el.stdout
    assert "decl : entity sub_w" in p_el.stdout


def test_e2e_flow_and_workspace_surface_compile_errors(tmp_path: Path) -> None:
    _require_nvc()

    # 1. tbf flow against broken rig VHDL
    bad_rig = tmp_path / "tb_bad_rig.vhd"
    bad_rig.write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "entity tb_bad_rig is generic (g_SCRIPT : string := \"rig.script\"); end entity;\n"
        "architecture sim of tb_bad_rig is\n"
        "  signal u : unsigned(7 downto 0);\n"
        "begin\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    flow_py = tmp_path / "flows.py"
    flow_py.write_text(
        "from tbf_flow import flow\n"
        "@flow('f1')\n"
        "def f1(rig):\n"
        "    with rig.step('s1'):\n"
        "        rig.run(10)\n"
        "@flow('f2')\n"
        "def f2(rig):\n"
        "    with rig.step('s2'):\n"
        "        rig.run(10)\n",
        encoding="utf-8",
    )
    flow_wd = tmp_path / "flow_wd"
    html_p = tmp_path / "flow.html"
    p_flow = run_tbf(
        [
            "flow",
            str(flow_py),
            "--tb",
            "tb_bad_rig",
            "--sim",
            "nvc",
            "--src",
            str(bad_rig),
            "--workdir",
            str(flow_wd),
            "--html",
            str(html_p),
        ]
    )
    assert p_flow.returncode == 1
    assert "ERROR  f1" in p_flow.stdout
    assert "ERROR  f2" in p_flow.stdout
    assert "NOT_RUN" not in p_flow.stdout
    assert "numeric_std" in p_flow.stdout
    assert not (flow_wd / "iso").exists()
    assert "<h1>compile errors</h1>" in html_p.read_text(encoding="utf-8")

    # 2. Multi-TB workspace zero-arg discovery surfaces compile errors in card and human
    ws = tmp_path / "ws"
    (ws / "tb").mkdir(parents=True)
    (ws / "tb" / "tb_good.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "library tbf; use tbf.tbf_pkg.all;\n"
        "entity tb_good is end entity;\n"
        "architecture sim of tb_good is begin process begin tbf_init(\"tb_good\"); tbf_test(\"ok\"); check_true(true, \"ok\"); tbf_finish; wait; end process; end architecture;\n",
        encoding="utf-8",
    )
    (ws / "tb" / "tb_bad_ws.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity tb_bad_ws is end entity;\n"
        "architecture sim of tb_bad_ws is signal x : unsigned(3 downto 0); begin end architecture;\n",
        encoding="utf-8",
    )
    p_ws_card = subprocess.run(
        [sys.executable, "-m", "tbf", "run", "--sim", "nvc", "--format", "card"],
        cwd=str(ws),
        env=_ext_env(),
        capture_output=True,
        text=True,
    )
    assert p_ws_card.returncode == 1, p_ws_card.stdout + p_ws_card.stderr
    assert "PASS  tb_good" in p_ws_card.stdout
    assert "ERROR  tb_bad_ws" in p_ws_card.stdout
    assert "numeric_std" in p_ws_card.stdout

    p_ws_hum = subprocess.run(
        [sys.executable, "-m", "tbf", "run", "--sim", "nvc", "--format", "human"],
        cwd=str(ws),
        env=_ext_env(),
        capture_output=True,
        text=True,
    )
    assert p_ws_hum.returncode == 1
    assert "numeric_std" in p_ws_hum.stdout
    assert "compile.log" in p_ws_hum.stdout


def test_parse_rust_panic_sim_crash_and_osvvm_hint() -> None:
    from tbf.compile_diag import is_sim_crash_output

    panic_two_line = (
        "thread 'main' panicked at crates/forkline-hir/src/model.rs:163:20:\n"
        "index out of bounds: the len is 176 but the index is 624\n"
        "note: run with RUST_BACKTRACE=1 environment variable to display a backtrace\n"
    )
    assert is_sim_crash_output(panic_two_line) is True
    rep = parse_compile_output(panic_two_line, sim="forkline", enrich=True)
    assert rep.stage == "sim_crash"
    assert rep.total_errors == 1
    d = rep.diagnostics[0]
    assert d.stage == "sim_crash"
    assert d.severity == "fatal"
    assert d.file == "crates/forkline-hir/src/model.rs"
    assert d.line == 163
    assert d.col == 20
    assert "index out of bounds" in d.message
    summary = rep.summary_line()
    assert "crates/forkline-hir/src/model.rs:163:20:sim_crash:" in summary
    assert "RUST_BACKTRACE" not in summary

    card = format_card(
        {
            "totals": None,
            "error": summary,
            "compile_diagnostics": rep.to_dict(),
        },
        raw_log=panic_two_line,
        tb="tb_tbf_cov",
        sim="forkline",
        wall_ms=350,
    )
    assert "sim_crash" in card
    assert "crates/forkline-hir/src/model.rs:163" in card
    assert "RUST_BACKTRACE" not in card

    panic_with_tid = (
        "thread 'forkline-main' (121326) panicked at crates/forkline-hir/src/model.rs:163:20:\n"
        "index out of bounds: the len is 176 but the index is 624\n"
        "note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n"
    )
    assert is_sim_crash_output(panic_with_tid) is True
    rep_tid = parse_compile_output(panic_with_tid, sim="forkline", enrich=True)
    assert rep_tid.stage == "sim_crash"
    assert rep_tid.diagnostics[0].file == "crates/forkline-hir/src/model.rs"
    assert rep_tid.diagnostics[0].line == 163
    assert "index out of bounds" in rep_tid.diagnostics[0].message

    panic_one_line = "thread 'worker' panicked at 'assertion failed: x == 0', src/sim.rs:99:5\n"
    assert is_sim_crash_output(panic_one_line) is True
    rep_old = parse_compile_output(panic_one_line, sim="forkline", enrich=False)
    assert rep_old.diagnostics[0].file == "src/sim.rs"
    assert rep_old.diagnostics[0].line == 99

    segv_log = "fatal: Segmentation fault (SIGSEGV)\n"
    assert is_sim_crash_output(segv_log) is True
    rep_segv = parse_compile_output(segv_log, sim="nvc", enrich=False)
    assert rep_segv.stage == "sim_crash"

    bt_only = "some real failure reason\nnote: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n"
    rep_fb = parse_compile_output(bt_only, enrich=False)
    assert rep_fb.diagnostics[0].message == "some real failure reason"

    osvvm_err = "** Error: design unit NamePkg not found in library osvvm\n"
    rep_ov = parse_compile_output(osvvm_err, sim="nvc", enrich=True)
    assert any("TBF_OSVVM_DIR" in h for h in rep_ov.diagnostics[0].hints)

    custom_lib_err = "** Error: cannot find library my_custom_ip\n"
    rep_clib = parse_compile_output(custom_lib_err, sim="nvc", enrich=True)
    assert any("libraries: {my_custom_ip:" in h for h in rep_clib.diagnostics[0].hints)


def test_parse_forkline_inline_json_hints_and_llm_snippet(tmp_path: Path) -> None:
    from tbf.commands.formatters import format_llm

    vhd = tmp_path / "rtl" / "my_blk.vhd"
    vhd.parent.mkdir(parents=True)
    vhd.write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "entity my_blk is\n"
        "  port (clk : in std_logic; din : in std_logic_vector(7 downto 0); q : out std_logic_vector(3 downto 0));\n"
        "end entity;\n"
        "architecture rtl of my_blk is\n"
        "begin\n"
        "  q <= din\n"
        "  x <= dinn;\n"
        "end architecture;\n",
        encoding="utf-8",
    )

    forkline_log = (
        f"{vhd}:9:8: error[E_UNDECLARED]: undefined identifier 'dinn' in entity 'my_blk'\n"
        f"{vhd}:8:3: error[E_WIDTH_MISMATCH]: width mismatch: target has 4 bits, source has 8 bits\n"
        f"{vhd}:8:10: error[E_PARSE_EXPECT]: expected Semi, found KwEnd\n"
    )
    rep = parse_compile_output(forkline_log, sim="forkline", search_root=tmp_path, enrich=True)
    assert rep.sim == "forkline"
    assert rep.total_errors == 3
    d0, d1, d2 = rep.diagnostics
    assert d0.code == "E_UNDECLARED"
    assert d0.file == str(vhd.resolve())
    assert d0.line == 9
    assert d0.col == 8
    assert d0.snippet and any("9 |" in s for s in d0.snippet) and any("^" in s for s in d0.snippet)
    assert any("din" in h.lower() for h in d0.hints)

    assert d1.code == "E_WIDTH_MISMATCH"
    assert any("resize" in h.lower() or "slice" in h.lower() for h in d1.hints)

    assert d2.code == "E_PARSE_EXPECT"
    assert any("semicolon" in h.lower() or "';'" in h for h in d2.hints)

    json_diag_log = json.dumps(
        {
            "ok": False,
            "diagnostics": [
                {
                    "file": str(vhd.relative_to(tmp_path)),
                    "line": 9,
                    "col": 8,
                    "code": "E_UNDECLARED",
                    "message": "undefined identifier 'dinn'",
                }
            ],
        }
    )
    rep_j = parse_compile_output(json_diag_log, sim="forkline", search_root=tmp_path, enrich=True)
    assert rep_j.total_errors == 1
    assert rep_j.diagnostics[0].file == str(vhd.relative_to(tmp_path))
    assert rep_j.diagnostics[0].code == "E_UNDECLARED"
    assert rep_j.diagnostics[0].snippet and any("dinn" in s for s in rep_j.diagnostics[0].snippet)
    assert any("din" in h.lower() for h in rep_j.diagnostics[0].hints)

    summary = {
        "tb": "tb_my_blk",
        "sim": "forkline",
        "totals": None,
        "workdir": str(tmp_path / "wd"),
        "error": rep.summary_line(),
        "compile_diagnostics": rep.to_dict(),
    }
    llm_text = format_llm(summary, tb="tb_my_blk")
    lines = llm_text.splitlines()
    assert len(lines) <= 15
    assert "[E_UNDECLARED]" in llm_text
    assert "  src:" in llm_text


def test_forkline_formal_psl_zero_props_returns_error(tmp_path: Path, monkeypatch, capsys) -> None:
    from types import SimpleNamespace
    from tbf.cli import main

    dut = tmp_path / "psl_zero.vhd"
    dut.write_text(
        "library ieee;\nuse ieee.std_logic_1164.all;\n"
        "entity psl_zero is port (clk : in std_logic); end entity;\n"
        "architecture rtl of psl_zero is begin end architecture;\n",
        encoding="utf-8",
    )

    monkeypatch.setattr("tbf_cosim.sims.ForklineSim.available", lambda _self: True)
    monkeypatch.setattr("tbf.forkline_native.find_smt_solver", lambda _pref=None: ("z3", "/usr/bin/z3"))
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_formal",
        lambda *_a, **_k: SimpleNamespace(
            returncode=0,
            stdout='{"status": "sat", "solver": "z3", "psl_props": 0}',
            stderr="",
            payload={"status": "sat", "solver": "z3", "psl_props": 0},
        ),
    )

    rc_json = main(
        [
            "verify",
            "formal",
            str(dut),
            "--sim",
            "forkline",
            "--psl",
            "--src",
            str(dut),
            "--workdir",
            str(tmp_path / "f_json"),
            "--format",
            "json",
        ]
    )
    assert rc_json == 2
    doc = json.loads(capsys.readouterr().out)
    assert doc["status"] == "ERROR"
    assert doc["psl_props"] == 0
    assert "psl_props=0" in doc["error"]

    rc_llm = main(
        [
            "verify",
            "formal",
            str(dut),
            "--sim",
            "forkline",
            "--psl",
            "--src",
            str(dut),
            "--workdir",
            str(tmp_path / "f_llm"),
            "--format",
            "llm",
        ]
    )
    assert rc_llm == 2
    out_llm = capsys.readouterr().out
    assert "FORMAL ERROR" in out_llm
    assert "psl_props=0" in out_llm


@pytest.mark.skipif(shutil.which("forkline") is None, reason="forkline required")
def test_live_forkline_cdc_compile_error_normalized(tmp_path: Path, capsys) -> None:
    from tbf.cli import main

    broken = tmp_path / "broken_cdc.vhd"
    broken.write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "entity broken_cdc is\n"
        "  port (clk : in std_logic; q : out std_logic);\n"
        "end entity;\n"
        "architecture rtl of broken_cdc is\n"
        "begin\n"
        "  q <= missing_sig\n"
        "end architecture;\n",
        encoding="utf-8",
    )

    wd_j = tmp_path / "wd_j"
    capsys.readouterr()
    rc_j = main(
        [
            "verify",
            "cdc",
            "broken_cdc",
            "--src",
            str(broken),
            "--workdir",
            str(wd_j),
            "--format",
            "json",
        ]
    )
    assert rc_j == 2
    assert (wd_j / "tbf_compile_diag.json").is_file()
    doc = json.loads(capsys.readouterr().out)
    assert doc["status"] == "ERROR"
    diags = (doc.get("compile_diagnostics") or {}).get("diagnostics") or []
    assert diags
    assert diags[0].get("line") is not None
    assert diags[0].get("file")

    wd_l = tmp_path / "wd_l"
    rc_l = main(
        [
            "verify",
            "cdc",
            "broken_cdc",
            "--src",
            str(broken),
            "--workdir",
            str(wd_l),
            "--format",
            "llm",
        ]
    )
    assert rc_l == 2
    llm_out = capsys.readouterr().out
    lines = llm_out.strip().splitlines()
    assert len(lines) <= 15
    assert "broken_cdc.vhd:" in llm_out
    assert "src:" in llm_out or "[hint:" in llm_out


def test_forkline_emit_err_start_cwd_and_fuzz_llm_format(tmp_path: Path, monkeypatch, capsys) -> None:
    from types import SimpleNamespace
    from tbf.cli import main
    from tbf.forkline_native import ForklineNativeResult, emit_forkline_compile_error

    # 1. emit_forkline_compile_error uses start_cwd for relative paths and snippets
    proj = tmp_path / "other_proj"
    rtl_dir = proj / "rtl"
    rtl_dir.mkdir(parents=True)
    vhd = rtl_dir / "sub_mod.vhd"
    vhd.write_text(
        "library ieee;\nuse ieee.std_logic_1164.all;\nentity sub_mod is port (din : in std_logic); end entity;\n"
        "architecture rtl of sub_mod is begin x <= dinn; end architecture;\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("tbf.forkline_native.ForklineSim.available", lambda _self: False)
    res = ForklineNativeResult(
        subcommand="cdc",
        argv=["forkline", "cdc", "sub_mod"],
        returncode=2,
        payload=None,
        stdout="",
        stderr="rtl/sub_mod.vhd:4:39: error[E_UNDECLARED]: undefined identifier 'dinn'\n",
    )
    capsys.readouterr()
    rc = emit_forkline_compile_error(
        "cdc",
        res,
        format_name="llm",
        workdir="out_err",
        top="sub_mod",
        src=["rtl/sub_mod.vhd"],
        start_cwd=proj,
    )
    assert rc == 2
    err_out = capsys.readouterr().out
    assert "rtl/sub_mod.vhd:4:39:" in err_out
    assert "did you mean 'din'" in err_out
    assert "src:" in err_out
    assert (proj / "out_err" / "tbf_compile_diag.json").is_file()

    # 2. cmd_forkline_fuzz --format llm emits compact <= 12 line summary
    repro = tmp_path / "repro_tb.vhd"
    repro.write_text("entity repro_tb is end entity;\n", encoding="utf-8")
    monkeypatch.setattr("tbf_cosim.sims.ForklineSim.available", lambda _self: True)
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_fuzz",
        lambda *_a, **_k: SimpleNamespace(
            returncode=1,
            stdout="{}",
            stderr="",
            payload={
                "iterations": 12,
                "findings_count": 1,
                "findings": [{"kind": "assert_fail", "cycle": 4, "message": "assertion failure: both high"}],
                "final_coverage": {"stmt_hit": 5, "stmt_total": 6, "br_hit": 3, "br_total": 4},
                "repro_tb": str(repro),
            },
        ),
    )
    capsys.readouterr()
    rc_fuzz = main(
        [
            "verify",
            "fuzz",
            "sub_mod",
            "--sim",
            "forkline",
            "--src",
            str(vhd),
            "--workdir",
            str(tmp_path / "fuzz_llm"),
            "--format",
            "llm",
        ]
    )
    assert rc_fuzz == 1
    fuzz_out = capsys.readouterr().out
    fuzz_lines = fuzz_out.strip().splitlines()
    assert len(fuzz_lines) <= 12
    assert fuzz_lines[0].startswith("FUZZ FAIL top=sub_mod sim=forkline iters=12")
    assert "repro_tb:" in fuzz_out
    assert "next:" in fuzz_out
    assert "artifact:" in fuzz_out




