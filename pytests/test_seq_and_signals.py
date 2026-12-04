"""End-to-end validation for VHDL/Python sequences, glitch detection, pluggable transports, and signal catalogs."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import REPO, run_tbf
from tbf.human_fmt import format_card
from tbf.riggen import generate, sources, write_rig
from tbf_flow import (
    CustomTransport,
    SignalCatalog,
    SignalSpec,
    flow,
    generate_python_stub,
    generate_vhdl_helpers,
    parse_signal_list,
    parse_vhdl_package,
    register_transport,
    to_card,
    to_html,
)
from tbf_flow.runner import FlowResult, MeasureRec, run_flows
from tbf_flow.script import compile_flows
from tbf_flow.tables import load_table


def _nvc_bin() -> str | None:
    cand = REPO.parent / "nvc" / "build" / "bin" / "nvc"
    if cand.is_file():
        return str(cand)
    return shutil.which("nvc")


def _ghdl_bin() -> str | None:
    return shutil.which("ghdl")


def _sim_env() -> dict[str, str]:
    env = dict(os.environ)
    nvc_dir = str((REPO.parent / "nvc" / "build" / "bin").resolve())
    if Path(nvc_dir).is_dir() and nvc_dir not in env.get("PATH", ""):
        env["PATH"] = nvc_dir + os.pathsep + env.get("PATH", "")
    nvc = _nvc_bin()
    if nvc:
        env["NVC"] = nvc
    env["PYTHONPATH"] = str(REPO / "py")
    return env


def _run_sh(sim: str, tb: str, *generics: str) -> subprocess.CompletedProcess[str]:
    cmd = ["bash", str(REPO / "run.sh"), sim, tb]
    cmd.extend(generics)
    return subprocess.run(
        cmd, cwd=str(REPO), env=_sim_env(), text=True, capture_output=True, check=False
    )


def _require_nvc() -> None:
    if _nvc_bin() is None:
        pytest.skip("nvc not available")
    nvc_dir = str((REPO.parent / "nvc" / "build" / "bin").resolve())
    if Path(nvc_dir).is_dir() and nvc_dir not in os.environ.get("PATH", ""):
        os.environ["PATH"] = nvc_dir + os.pathsep + os.environ.get("PATH", "")


def test_native_vhdl_seq_pass_and_faults_nvc_and_ghdl() -> None:
    _require_nvc()
    res = _run_sh("nvc", "tb_tbf_seq")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "RESULT=PASS" in res.stdout
    assert "TBF MEAS op=" in res.stdout
    for fail_mode in (1, 2, 3, 4, 5):
        f_res = _run_sh("nvc", "tb_tbf_seq", f"g_FAIL={fail_mode}")
        assert f_res.returncode != 0, f"nvc tb_tbf_seq g_FAIL={fail_mode} should fail"
        assert "TBF FAIL" in f_res.stdout or "RESULT=FAIL" in f_res.stdout, f_res.stdout

    if _ghdl_bin() is None:
        return
    gres = _run_sh("ghdl", "tb_tbf_seq")
    assert gres.returncode == 0, gres.stdout + gres.stderr
    assert "RESULT=PASS" in gres.stdout
    assert "TBF MEAS op=" in gres.stdout
    for fail_mode in (1, 2, 3, 4, 5):
        gf_res = _run_sh("ghdl", "tb_tbf_seq", f"g_FAIL={fail_mode}")
        assert gf_res.returncode != 0, f"ghdl tb_tbf_seq g_FAIL={fail_mode} should fail"
        assert "TBF FAIL" in gf_res.stdout or "RESULT=FAIL" in gf_res.stdout, gf_res.stdout


def test_glitch_monitor_nvc_and_ghdl_analyze(tmp_path: Path) -> None:
    _require_nvc()
    ok = _run_sh("nvc", "tb_tbf_mon_glitch")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "RESULT=PASS" in ok.stdout

    f_delta = _run_sh("nvc", "tb_tbf_mon_glitch", "g_FAIL=1")
    assert f_delta.returncode != 0, f_delta.stdout
    assert "delta" in (f_delta.stdout + f_delta.stderr).lower()

    f_short = _run_sh("nvc", "tb_tbf_mon_glitch", "g_FAIL=2")
    assert f_short.returncode != 0, f_short.stdout
    assert "TBF FAIL" in f_short.stdout or "RESULT=FAIL" in f_short.stdout

    ghdl = _ghdl_bin()
    if ghdl is not None:
        wdir = tmp_path / "ghdl_mon"
        wdir.mkdir()
        manifest_lines = [
            ln.strip().replace("@HAL_BODY@", "src/tbf_hal_portable_body.vhd")
            for ln in (REPO / "src" / "manifest.txt").read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        tbf_files: list[Path] = []
        for rel in manifest_lines:
            tbf_files.append(REPO / rel)
            if rel == "src/tbf_mon_pkg.vhd":
                break
        for src in tbf_files:
            proc = subprocess.run(
                [ghdl, "-a", "--std=08", "--work=tbf", f"--workdir={wdir}", str(src)],
                text=True,
                capture_output=True,
                check=False,
            )
            assert proc.returncode == 0, f"ghdl -a failed on {src}: {proc.stderr}"
        proc = subprocess.run(
            [ghdl, "-a", "--std=08", "--work=work", f"--workdir={wdir}", f"-P{wdir}", str(REPO / "examples" / "tb_tbf_mon_glitch.vhd")],
            text=True,
            capture_output=True,
            check=False,
        )
        assert proc.returncode == 0, f"ghdl -a failed on tb_tbf_mon_glitch: {proc.stderr}"


def test_vhdl_parser_signal_catalog_and_gen_signals(tmp_path: Path) -> None:
    pkg_path = REPO / "examples" / "dut" / "fsm_ctrl_pkg.vhd"
    pkg = parse_vhdl_package(pkg_path)
    assert pkg.name == "fsm_ctrl_pkg"
    assert pkg.enums["t_fsm_state"] == {
        0: "ST_IDLE",
        1: "ST_ARMED",
        2: "ST_ACTIVE",
        3: "ST_COOLDOWN",
    }
    assert pkg.inferred_regs["CTRL"]["addr"] == 0x0000
    assert pkg.inferred_regs["CTRL"]["fields"]["MODE"]["lo"] == 2
    assert pkg.inferred_regs["CTRL"]["fields"]["MODE"]["hi"] == 3
    assert pkg.inferred_regs["STATUS"]["fields"]["OUT"]["lo"] == 4

    csv_file = tmp_path / "signals.csv"
    csv_file.write_text(
        "# comment line\n"
        "name,transport,endpoint,mon_endpoint,loc,enum,active_low\n"
        "trig_pin,pin,drv0,,bit 4,,false\n"
        "state_pins,pin,,mon0,[3:1],t_fsm_state,false\n"
        "ctrl_mode,wb,wb0,,C_CTRL[3:2],,\n"
        "ctrl_en,wb,wb0,,C_CTRL.EN,,\n"
        "rst_n,pin,drv0,,bit 5,,true\n",
        encoding="utf-8",
    )
    tsv_text = (
        "name\ttransport\tendpoint\tloc\tenum\n"
        "hold_cycles\taxil\taxil0\tC_HOLD_CYCLES[15:0]\t\n"
    )
    yaml_text = (
        "signals:\n"
        "  status_out:\n"
        "    transport: apb\n"
        "    endpoint: apb0\n"
        "    loc: C_STATUS.OUT\n"
    )

    cat = SignalCatalog()
    cat.add_vhdl_pkg(pkg_path, bus_endpoint="wb0", bus_type="wb", include_inferred_regs=True)
    cat.add_signal_list(csv_file)
    cat.add_signal_list(tsv_text)
    cat.add_signal_list(yaml_text)

    assert cat.get("trig_pin").lo == 4
    assert cat.get("state_pins").encode("st_active") == 2
    assert cat.get("ctrl_mode").lo == 2 and cat.get("ctrl_mode").hi == 3
    assert cat.get("ctrl_en").addr == 0 and cat.get("ctrl_en").lo == 0
    assert cat.get("hold_cycles").addr == 8 and cat.get("hold_cycles").width == 16
    assert cat.get("status_out").addr == 4 and cat.get("status_out").lo == 4
    assert cat.get("rst_n").encode(True) == 0
    assert cat.get("rst_n").encode(False) == 1

    # Add DUT entity directly and check typo hint
    cat.add_entity(REPO / "examples" / "dut" / "fsm_ctrl_toy.vhd")
    assert "out_high_o" in cat.names()
    with pytest.raises(KeyError) as exc_info:
        cat.get("out_high_typo")
    assert "out_high_o" in str(exc_info.value)

    # Invoke `tbf gen signals` via subprocess CLI
    py_stub = tmp_path / "gen_signals.py"
    vhd_helpers = tmp_path / "test_sig_pkg.vhd"
    cli_res = run_tbf(
        [
            "gen",
            "signals",
            "--pkg",
            str(pkg_path),
            "--signals",
            str(csv_file),
            "--python",
            str(py_stub),
            "--vhdl",
            str(vhd_helpers),
            "--pkg-name",
            "test_sig_pkg",
            "--list",
        ]
    )
    assert cli_res.returncode == 0, cli_res.stderr + cli_res.stdout
    assert "trig_pin\tpin" in cli_res.stdout
    assert py_stub.is_file() and vhd_helpers.is_file()

    # Import generated Python stub and compile-test
    spec = importlib.util.spec_from_file_location("gen_sig_mod", py_stub)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    loaded_cat = mod.load_catalog()
    assert loaded_cat.get("ctrl_mode").hi == 3

    # Compile and simulate generated VHDL helper package on BOTH NVC and GHDL
    _require_nvc()
    tb_vhd = tmp_path / "tb_gen_sig_check.vhd"
    tb_vhd.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_seq_pkg.all;
use work.test_sig_pkg.all;

entity tb_gen_sig_check is
end entity tb_gen_sig_check;

architecture sim of tb_gen_sig_check is
begin
  p_main : process
    variable w : std_logic_vector(31 downto 0) := (others => '0');
  begin
    tbf_init("tb_gen_sig_check");
    tbf_test("helpers");
    w := set_ctrl_en(w, '1');
    w := set_ctrl_mode(w, 2);
    check_eq(get_ctrl_en(w), std_logic'('1'), "ctrl_en bit");
    check_eq(get_ctrl_mode_int(w), 2, "ctrl_mode field");
    check_eq(C_T_FSM_STATE_ST_ACTIVE, 2, "enum const");
    tbf_finish;
    wait;
  end process;
end architecture sim;
""",
        encoding="utf-8",
    )

    nvc = _nvc_bin()
    assert nvc
    nwdir = tmp_path / "nvc_sig"
    nwdir.mkdir()
    lib_files = [
        REPO / "src" / "tbf_ctrl_pkg.vhd",
        REPO / "src" / "tbf_pkg.vhd",
        REPO / "src" / "tbf_seq_pkg.vhd",
    ]
    user_files = [vhd_helpers, tb_vhd]
    for f in lib_files:
        p = subprocess.run([nvc, f"--work=tbf:{nwdir}/tbf", "--std=08", "-a", str(f)], capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
    for f in user_files:
        p = subprocess.run([nvc, f"-L{nwdir}", f"--work=work:{nwdir}/work", "--std=08", "-a", str(f)], capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
    e = subprocess.run([nvc, f"-L{nwdir}", f"--work=work:{nwdir}/work", "--std=08", "-e", "tb_gen_sig_check"], capture_output=True, text=True)
    assert e.returncode == 0, e.stderr
    r = subprocess.run([nvc, f"-L{nwdir}", f"--work=work:{nwdir}/work", "--std=08", "-r", "tb_gen_sig_check"], capture_output=True, text=True)
    assert r.returncode == 0 and "RESULT=PASS" in r.stdout, r.stdout + r.stderr

    ghdl = _ghdl_bin()
    if ghdl is not None:
        gwdir = tmp_path / "ghdl_sig"
        gwdir.mkdir()
        for f in lib_files:
            p = subprocess.run([ghdl, "-a", "--std=08", "--work=tbf", f"--workdir={gwdir}", str(f)], capture_output=True, text=True)
            assert p.returncode == 0, p.stderr
        for f in user_files:
            p = subprocess.run([ghdl, "-a", "--std=08", "--work=work", f"--workdir={gwdir}", f"-P{gwdir}", str(f)], capture_output=True, text=True)
            assert p.returncode == 0, p.stderr
        gr = subprocess.run([ghdl, "--elab-run", "--std=08", "--work=work", f"--workdir={gwdir}", f"-P{gwdir}", "tb_gen_sig_check"], capture_output=True, text=True)
        assert gr.returncode == 0 and "RESULT=PASS" in gr.stdout, gr.stdout + gr.stderr


def _build_fsm_rig(tmp_path: Path):
    pkg = REPO / "examples" / "dut" / "fsm_ctrl_pkg.vhd"
    dut = REPO / "examples" / "dut" / "fsm_ctrl_toy.vhd"
    rig_yaml = tmp_path / "rig_fsm.yaml"
    rig_yaml.write_text(
        f"""rig: rig_fsm_ctrl
vhdl_pkgs:
  - {pkg.as_posix()}
dut:
  entity: fsm_ctrl_toy
  files:
    - {dut.as_posix()}
  generics:
    g_BUG: 0
    g_HOLD_DEFAULT: 5
clocks:
  clk: {{period_ns: 10}}
resets:
  rst: {{active: '1', cycles: 3}}
endpoints:
  - {{name: wb0, type: wb, m2s: wb_m2s, s2m: wb_s2m, clk: clk}}
  - {{name: drv0, type: pin_drv, clk: clk, signal: drv_pins, width: 2}}
  - {{name: mon0, type: pin_mon, clk: clk, signal: mon_pins, width: 4}}
map:
  clk: clk
  rst: rst
  trig_i: drv_pins(0)
  wb_cyc_i: wb_m2s.cyc
  wb_stb_i: wb_m2s.stb
  wb_we_i: wb_m2s.we
  wb_adr_i: wb_m2s.addr
  wb_dat_i: wb_m2s.wdata
  wb_sel_i: wb_m2s.sel
  wb_ack_o: wb_s2m.ack
  wb_dat_o: wb_s2m.rdata
  state_o: mon_pins(1 downto 0)
  out_high_o: mon_pins(2)
  busy_o: mon_pins(3)
  done_pulse_o: open
monitors:
  - {{name: out_glitch, kind: glitch, clk: clk, sig: mon_pins(2), min_width: 30ns, init: '0'}}
signal_list:
  - {{name: state_o, transport: pin, mon_endpoint: mon0, loc: "[1:0]", enum: t_fsm_state}}
""",
        encoding="utf-8",
    )
    rig_vhd = tmp_path / "rig_fsm_ctrl.vhd"
    write_rig(rig_yaml, rig_vhd)
    cat = SignalCatalog.from_rig(rig_yaml)
    src = sources(rig_yaml) + [str(rig_vhd)]
    return rig_yaml, rig_vhd, cat, src


def test_fsm_ctrl_toy_e2e_pass_glitch_and_timing_faults(tmp_path: Path) -> None:
    _require_nvc()
    rig_yaml, rig_vhd, cat, src = _build_fsm_rig(tmp_path)

    def _sub_config(rig) -> None:
        s = rig.signals(cat)
        with rig.step("configure"):
            rig.run(40)
            s.HOLD_CYCLES.write(5)
            s.CTRL.EN.set(1)

    @flow("fsm_strict")
    def f_strict(rig) -> None:
        s = rig.signals(cat)
        with rig.watch("out_glitch"):
            rig.include(_sub_config)
            with rig.step("trigger_and_verify"):
                s.out_high_o.expect_pulse(1, "40ns", "70ns", within="120ns", mode="strict")
                rig.assign(trig_i=True)
                rig.run(15)
                rig.assign(trig_i=False)
            with rig.step("verify_idle"):
                s.state_o.expect("ST_IDLE", within="100ns")
                s.STATUS.expect(0x00, within="50ns")

    @flow("fsm_path")
    def f_path(rig) -> None:
        s = rig.signals(cat)
        with rig.step("configure"):
            rig.run(40)
            s.HOLD_CYCLES.write(5)
        with rig.step("trigger_and_path"):
            s.CTRL.write(0x03)
            s.state_o.expect_path(
                [
                    ("ST_IDLE", "0ns", "120ns"),
                    ("ST_ARMED", "10ns", "40ns"),
                    ("ST_ACTIVE", "40ns", "70ns"),
                    ("ST_COOLDOWN", "10ns", "40ns"),
                    ("ST_IDLE", "10ns"),
                ],
                mode="strict",
            )

    @flow("fsm_ignore_delta")
    def f_ignore_delta(rig) -> None:
        s = rig.signals(cat)
        rig.mon.disarm("out_glitch")
        rig.include(_sub_config)
        with rig.step("trigger_and_verify"):
            s.out_high_o.expect_pulse(1, "40ns", "70ns", within="120ns", mode="ignore_delta")
            rig.assign(trig_i=True)
            rig.run(15)
            rig.assign(trig_i=False)
        with rig.step("verify_idle"):
            s.state_o.expect("ST_IDLE", within="100ns")

    # g_BUG = 0 -> PASS + HTML + Card check
    res0 = run_flows([f_strict, f_path], "rig_fsm_ctrl", "nvc", tmp_path / "w0", generics={"g_BUG": "0"}, src=src)
    assert [r.status for r in res0] == ["PASS", "PASS"], [(r.name, r.fail_line) for r in res0]
    assert len(res0[0].measurements) >= 1
    html_out = to_html(res0)
    assert "timing &amp; signal checks" in html_out
    assert "out_glitch" in to_card(res0) or "fsm_strict" in to_card(res0)

    # g_BUG = 1 (delta-cycle glitch) -> FAIL in strict mode with [GLITCH] in card, PASS with ignore_delta
    res1_fail = run_flows([f_strict], "rig_fsm_ctrl", "nvc", tmp_path / "w1_fail", generics={"g_BUG": "1"}, src=src)
    assert res1_fail[0].status == "FAIL"
    assert "glitch" in (res1_fail[0].fail_line or "").lower()
    card1 = to_card(res1_fail)
    assert "[GLITCH]" in card1, card1

    res1_ign = run_flows([f_ignore_delta], "rig_fsm_ctrl", "nvc", tmp_path / "w1_ign", generics={"g_BUG": "1"}, src=src)
    assert res1_ign[0].status == "PASS", res1_ign[0].fail_line

    # g_BUG = 2 (real 10ns glitch) -> FAIL even with ignore_delta
    res2 = run_flows([f_ignore_delta], "rig_fsm_ctrl", "nvc", tmp_path / "w2", generics={"g_BUG": "2"}, src=src)
    assert res2[0].status == "FAIL"
    assert "[GLITCH]" in to_card(res2) or "[TIMING]" in to_card(res2)

    # g_BUG = 3 (early drop after 20ns < 40ns) -> FAIL
    res3 = run_flows([f_ignore_delta], "rig_fsm_ctrl", "nvc", tmp_path / "w3", generics={"g_BUG": "3"}, src=src)
    assert res3[0].status == "FAIL"
    assert "short pulse" in (res3[0].fail_line or "").lower()

    # g_BUG = 4 (late drop > 70ns) -> FAIL
    res4 = run_flows([f_ignore_delta], "rig_fsm_ctrl", "nvc", tmp_path / "w4", generics={"g_BUG": "4"}, src=src)
    assert res4[0].status == "FAIL"


def test_custom_legacy_bfm_and_preserved_user_blocks(tmp_path: Path) -> None:
    _require_nvc()
    bfm_vhd = tmp_path / "legacy_bfm_pkg.vhd"
    bfm_vhd.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_ep_pkg.all;

package legacy_bfm_pkg is
  procedure my_legacy_bfm (
    name           : string;
    signal clk     : in  std_logic;
    signal req_val : out std_logic_vector(7 downto 0);
    signal rsp_val : in  std_logic_vector(7 downto 0);
    signal ep_done : out std_logic
  );
end package legacy_bfm_pkg;

package body legacy_bfm_pkg is
  procedure my_legacy_bfm (
    name           : string;
    signal clk     : in  std_logic;
    signal req_val : out std_logic_vector(7 downto 0);
    signal rsp_val : in  std_logic_vector(7 downto 0);
    signal ep_done : out std_logic
  ) is
    procedure p_exec (s : string) is
      constant op : string := tbf_ep_token(s, 0);
      variable exp_v : integer;
      variable got_v : integer;
    begin
      if op = "drive" then
        req_val <= std_logic_vector(to_unsigned(tbf_ep_int(s, 1, 0), 8));
        wait until rising_edge(clk);
        tbf_ep_post(name, "drive", tbf_ep_int(s, 1, 0));
      elsif op = "check" then
        wait until rising_edge(clk);
        exp_v := tbf_ep_int(s, 1, 0);
        got_v := to_integer(unsigned(rsp_val));
        check_eq(got_v, exp_v, name & " legacy_bfm check");
        tbf_ep_post(name, "check", got_v);
      else
        tbf_fail(name & " unknown custom op " & op);
      end if;
    end procedure p_exec;
  begin
    req_val <= (others => '0');
    loop
      tbf_ep_wait_pending(name, clk);
      if tbf_ep_pending(name) > 0 then
        tbf_ep_busy(name, true);
        p_exec(tbf_ep_take(name));
        tbf_ep_busy(name, false);
        tbf_ep_done(ep_done);
      end if;
    end loop;
  end procedure my_legacy_bfm;
end package body legacy_bfm_pkg;
""",
        encoding="utf-8",
    )

    dut_vhd = tmp_path / "echo_inc_dut.vhd"
    dut_vhd.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity echo_inc_dut is
  port (
    clk   : in  std_logic;
    in_v  : in  std_logic_vector(7 downto 0);
    out_v : out std_logic_vector(7 downto 0)
  );
end entity echo_inc_dut;

architecture rtl of echo_inc_dut is
begin
  process (clk)
  begin
    if rising_edge(clk) then
      out_v <= std_logic_vector(unsigned(in_v) + 1);
    end if;
  end process;
end architecture rtl;
""",
        encoding="utf-8",
    )

    rig_yaml = tmp_path / "rig_custom.yaml"
    rig_yaml.write_text(
        f"""rig: rig_custom_legacy
dut:
  entity: echo_inc_dut
  files:
    - {dut_vhd.as_posix()}
clocks:
  clk: {{period_ns: 10}}
endpoints:
  - name: leg0
    type: custom
    files:
      - {bfm_vhd.as_posix()}
    use:
      - work.legacy_bfm_pkg.all
    signals:
      bfm_req: "std_logic_vector(7 downto 0)"
      bfm_rsp: "std_logic_vector(7 downto 0)"
    call: 'leg0_ep : my_legacy_bfm("leg0", clk, bfm_req, bfm_rsp, tbf_ep_done_sig);'
map:
  clk: clk
  in_v: bfm_req
  out_v: bfm_rsp
""",
        encoding="utf-8",
    )

    rig_vhd = tmp_path / "rig_custom_legacy.vhd"
    write_rig(rig_yaml, rig_vhd)
    orig = rig_vhd.read_text(encoding="utf-8")
    assert "tbf:user_decls_begin" in orig and "tbf:user_code_begin" in orig
    # Inject custom user decls and user process, regenerate, and check preserved
    customized = orig.replace(
        "  -- tbf:user_decls_end",
        "  signal user_hb : natural := 0;\n  -- tbf:user_decls_end",
    ).replace(
        "  -- tbf:user_code_end",
        "  user_hb_p : process (clk) begin if rising_edge(clk) then user_hb <= user_hb + 1; end if; end process;\n  -- tbf:user_code_end",
    )
    rig_vhd.write_text(customized, encoding="utf-8")
    write_rig(rig_yaml, rig_vhd)
    re_gen = rig_vhd.read_text(encoding="utf-8")
    assert "signal user_hb : natural := 0;" in re_gen
    assert "user_hb_p : process (clk)" in re_gen

    # Register CustomTransport and drive end-to-end
    cat = SignalCatalog()
    cat.register_transport(
        "legacy_bfm",
        CustomTransport(
            "legacy_bfm",
            templates={
                "set": "drive {hex}",
                "expect": "check {hex}",
            },
        ),
    )
    cat.add(SignalSpec(name="req_byte", transport="legacy_bfm", endpoint="leg0", lo=0, hi=7))

    @flow("custom_bfm_roundtrip")
    def f_leg(rig) -> None:
        s = rig.signals(cat)
        with rig.step("send_and_check"):
            s.req_byte.set(0x2A)
            rig.run(20)
            s.req_byte.expect(0x2B)

    src = sources(rig_yaml) + [str(rig_vhd)]
    results = run_flows([f_leg], "rig_custom_legacy", "nvc", tmp_path / "w_leg", src=src)
    assert results[0].status == "PASS", results[0].fail_line


def test_axil_and_apb_endpoints_nvc(tmp_path: Path) -> None:
    _require_nvc()
    axil_dut = tmp_path / "axil_reg_dut.vhd"
    axil_dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_axil_pkg.all;

entity axil_reg_dut is
  port (
    clk : in  std_logic;
    rst : in  std_logic;
    m2s : in  t_tbf_axil_m2s;
    s2m : out t_tbf_axil_s2m
  );
end entity axil_reg_dut;

architecture rtl of axil_reg_dut is
  signal reg0 : std_logic_vector(31 downto 0) := x"000000A0";
  signal s_s2m : t_tbf_axil_s2m := c_tbf_axil_s2m_idle;
begin
  s2m <= s_s2m;
  process (clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        reg0 <= x"000000A0";
        s_s2m <= c_tbf_axil_s2m_idle;
      else
        s_s2m.awready <= '1';
        s_s2m.wready  <= '1';
        s_s2m.arready <= '1';
        if s_s2m.bvalid = '1' and m2s.bready = '1' then
          s_s2m.bvalid <= '0';
        end if;
        if s_s2m.rvalid = '1' and m2s.rready = '1' then
          s_s2m.rvalid <= '0';
        end if;
        if m2s.awvalid = '1' and m2s.wvalid = '1' and s_s2m.bvalid = '0' then
          reg0 <= m2s.wdata;
          s_s2m.bresp <= c_axil_resp_okay;
          s_s2m.bvalid <= '1';
        end if;
        if m2s.arvalid = '1' and s_s2m.rvalid = '0' then
          s_s2m.rdata <= reg0;
          s_s2m.rresp <= c_axil_resp_okay;
          s_s2m.rvalid <= '1';
        end if;
      end if;
    end if;
  end process;
end architecture rtl;
""",
        encoding="utf-8",
    )

    apb_dut = tmp_path / "apb_reg_dut.vhd"
    apb_dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_apb_pkg.all;

entity apb_reg_dut is
  port (
    clk : in  std_logic;
    rst : in  std_logic;
    m2s : in  t_tbf_apb_m2s;
    s2m : out t_tbf_apb_s2m
  );
end entity apb_reg_dut;

architecture rtl of apb_reg_dut is
  signal reg0  : std_logic_vector(31 downto 0) := x"00000010";
  signal s_s2m : t_tbf_apb_s2m := c_tbf_apb_s2m_idle;
begin
  s2m <= s_s2m;
  process (clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        reg0 <= x"00000010";
        s_s2m <= c_tbf_apb_s2m_idle;
      else
        s_s2m.pready <= '0';
        s_s2m.pslverr <= '0';
        if m2s.psel = '1' and m2s.penable = '1' and s_s2m.pready = '0' then
          s_s2m.pready <= '1';
          if m2s.pwrite = '1' then
            reg0 <= m2s.pwdata;
          else
            s_s2m.prdata <= reg0;
          end if;
        end if;
      end if;
    end if;
  end process;
end architecture rtl;
""",
        encoding="utf-8",
    )

    for tag, bus_t, dut_f, ent in (
        ("axil", "axil", axil_dut, "axil_reg_dut"),
        ("apb", "apb", apb_dut, "apb_reg_dut"),
    ):
        ry = tmp_path / f"rig_{tag}.yaml"
        ry.write_text(
            f"""rig: rig_{tag}_e2e
dut:
  entity: {ent}
  files:
    - {dut_f.as_posix()}
clocks:
  clk: {{period_ns: 10}}
resets:
  rst: {{active: '1', cycles: 3}}
endpoints:
  - {{name: bus0, type: {bus_t}, m2s: bus_m2s, s2m: bus_s2m, clk: clk}}
map:
  clk: clk
  rst: rst
  m2s: bus_m2s
  s2m: bus_s2m
""",
            encoding="utf-8",
        )
        rvhd = tmp_path / f"rig_{tag}_e2e.vhd"
        write_rig(ry, rvhd)
        cat = SignalCatalog()
        cat.add(SignalSpec(name="CTRL", transport=bus_t, endpoint="bus0", addr=0, lo=0, hi=31, mask=0xFFFFFFFF))
        cat.add(SignalSpec(name="CTRL_LO", transport=bus_t, endpoint="bus0", addr=0, lo=0, hi=3, mask=0xF))

        @flow(f"{tag}_ops")
        def _bus_flow(rig, _cat=cat) -> None:
            s = rig.signals(_cat)
            with rig.step("rmw_poll_hold"):
                s.CTRL.write(0x10)
                s.CTRL_LO.set(0x5)
                s.CTRL.expect(0x15, within="200ns")
                s.CTRL.hold(0x15, "50ns")

        src = sources(ry) + [str(rvhd)]
        res = run_flows([_bus_flow], f"rig_{tag}_e2e", "nvc", tmp_path / f"w_{tag}", src=src)
        assert res[0].status == "PASS", f"{tag}: {res[0].fail_line}"
        assert any(m.op == "reg_hold" and m.status == "PASS" for m in res[0].measurements)


def test_shadow_extended_glitch_and_pulse_monitors_nvc(tmp_path: Path) -> None:
    _require_nvc()
    dut = tmp_path / "pulse_dut.vhd"
    dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;

entity pulse_dut is
  generic (g_BAD : integer := 0);
  port (sig : out std_logic);
end entity pulse_dut;

architecture rtl of pulse_dut is
begin
  process
  begin
    sig <= '0';
    wait for 20 ns;
    if g_BAD = 1 then
      -- 5 ns glitch pulse (< 15 ns min glitch width)
      sig <= '1';
      wait for 5 ns;
      sig <= '0';
      wait for 20 ns;
    else
      -- clean 30 ns pulse (>= 15 ns and inside 20..100 ns)
      sig <= '1';
      wait for 30 ns;
      sig <= '0';
    end if;
    wait;
  end process;
end architecture rtl;
""",
        encoding="utf-8",
    )
    legacy = tmp_path / "tb_pulse_legacy.vhd"
    legacy.write_text(
        """library ieee;
use ieee.std_logic_1164.all;

entity tb_pulse_legacy is
  generic (g_BAD : integer := 0);
end entity tb_pulse_legacy;

architecture sim of tb_pulse_legacy is
  signal sig : std_logic := '0';
begin
  u_dut : entity work.pulse_dut generic map (g_BAD => g_BAD) port map (sig => sig);
  process
  begin
    wait for 200 ns;
    wait;
  end process;
end architecture sim;
""",
        encoding="utf-8",
    )
    shadow = tmp_path / "tb_pulse_shadow.vhd"
    gen = run_tbf(
        [
            "gen",
            "shadow",
            str(legacy),
            "--entity",
            "tb_pulse_legacy",
            "--mon",
            "glitch:g_sig:sig:15ns",
            "--mon",
            "pulse_width:pw_sig:sig:20ns:100ns",
            "--hold",
            "150ns",
            "-o",
            str(shadow),
        ]
    )
    assert gen.returncode == 0, gen.stderr + gen.stdout

    ok = run_tbf(
        [
            "run",
            "tb_pulse_shadow",
            "--sim",
            "nvc",
            "--src",
            str(dut),
            "--src",
            str(legacy),
            "--src",
            str(shadow),
            "--workdir",
            str(tmp_path / "w_sh_ok"),
        ]
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr

    shadow_bad = tmp_path / "tb_pulse_shadow_bad.vhd"
    gen_bad = run_tbf(
        [
            "gen",
            "shadow",
            str(legacy),
            "--entity",
            "tb_pulse_legacy",
            "--mon",
            "glitch:g_sig:sig:15ns",
            "--mon",
            "pulse_width:pw_sig:sig:20ns:100ns",
            "--hold",
            "150ns",
            "-g",
            "g_BAD=1",
            "-o",
            str(shadow_bad),
        ]
    )
    assert gen_bad.returncode == 0, gen_bad.stderr + gen_bad.stdout

    bad = run_tbf(
        [
            "run",
            "tb_pulse_shadow_bad",
            "--sim",
            "nvc",
            "--src",
            str(dut),
            "--src",
            str(legacy),
            "--src",
            str(shadow_bad),
            "--workdir",
            str(tmp_path / "w_sh_bad"),
        ]
    )
    assert bad.returncode != 0, bad.stdout + bad.stderr


def test_64bit_run_2500ms_nvc(tmp_path: Path) -> None:
    _require_nvc()
    dut = tmp_path / "wire_dut.vhd"
    dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
entity wire_dut is
  port (clk : in std_logic; a : in std_logic; y : out std_logic);
end entity wire_dut;
architecture rtl of wire_dut is
begin
  y <= a;
end architecture rtl;
""",
        encoding="utf-8",
    )
    ry = tmp_path / "rig_wire.yaml"
    ry.write_text(
        f"""rig: rig_64bit_time
dut:
  entity: wire_dut
  files:
    - {dut.as_posix()}
clocks:
  clk: {{period_ns: 1000000}}
endpoints:
  - {{name: drv0, type: pin_drv, clk: clk, signal: p_in, width: 1}}
  - {{name: mon0, type: pin_mon, clk: clk, signal: p_out, width: 1}}
map:
  clk: clk
  a: p_in(0)
  y: p_out(0)
""",
        encoding="utf-8",
    )
    rvhd = tmp_path / "rig_64bit_time.vhd"
    write_rig(ry, rvhd)

    @flow("long_2500ms", step_timeout_ns="200ms")
    def f_long(rig) -> None:
        with rig.step("drive"):
            rig.ep("drv0").cmd("set", 1, 1)
        rig.run("2500ms")
        with rig.step("check"):
            rig.ep("mon0").cmd("hold", 1, 1, "100ms")

    res = run_flows(
        [f_long],
        "rig_64bit_time",
        "nvc",
        tmp_path / "w_long",
        src=sources(ry) + [str(rvhd)],
    )
    assert res[0].status == "PASS", res[0].fail_line
    assert res[0].t_end_ns is not None and res[0].t_end_ns >= 2_500_000_000


def test_yaml_params_cli_card_html_and_human_fmt(tmp_path: Path) -> None:
    _require_nvc()
    _, rig_vhd, _, src = _build_fsm_rig(tmp_path)
    spec_yaml = tmp_path / "fsm_table.yaml"
    spec_yaml.write_text(
        """tb: rig_fsm_ctrl
flows:
  - name: cfg_sweep
    step_timeout: 500us
    params:
      - {tag: five_cyc, cycles: "0x00000005", hold_t: "40ns"}
      - {tag: six_cyc, cycles: "0x00000006", hold_t: "50ns"}
    steps:
      - run: 40ns
      - step: write_cfg
        cmd: [wb0, write, "0x00000008", "{cycles}"]
      - watch: [out_glitch]
        steps:
          - parallel:
              - cmd: [wb0, write, "0x00000000", "0x00000003"]
              - cmd: [mon0, expect_pulse, "2", "1", "{hold_t}", "90ns", "150ns", strict]
      - run: 50ns
""",
        encoding="utf-8",
    )
    flows = load_table(spec_yaml)
    assert [fl.name for fl in flows] == ["cfg_sweep[five_cyc]", "cfg_sweep[six_cyc]"]
    script_txt = compile_flows(flows)
    assert "arm out_glitch" in script_txt and "disarm out_glitch" in script_txt
    assert "run 50ns" in script_txt

    html_path = tmp_path / "report.html"
    args = [
        "flow",
        str(spec_yaml),
        "--tb",
        "rig_fsm_ctrl",
        "--sim",
        "nvc",
        "--workdir",
        str(tmp_path / "w_cli_flow"),
        "--format",
        "card",
        "--html",
        str(html_path),
    ]
    for s in src:
        args.extend(["--src", s])
    proc = run_tbf(args)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS  cfg_sweep[five_cyc]" in proc.stdout
    assert "PASS  cfg_sweep[six_cyc]" in proc.stdout
    assert html_path.is_file()
    html_text = html_path.read_text(encoding="utf-8")
    assert "timing &amp; signal checks" in html_text
    assert "cfg_sweep[five_cyc]" in html_text

    # human_fmt card badges [GLITCH] and [TIMING]
    gl_card = format_card(
        {
            "suite": "tb_fsm",
            "result": "FAIL",
            "totals": {"checks": 1, "failures": 1},
            "failures": [{"test": "t_glitch", "t_ns": 120, "what": "out_high delta-cycle glitch (0 ns)"}],
        },
        sim="nvc",
    )
    assert "[GLITCH]" in gl_card
    tm_card = format_card(
        {
            "suite": "tb_fsm",
            "result": "FAIL",
            "totals": {"checks": 1, "failures": 1},
            "failures": [{"test": "t_hold", "t_ns": 140, "what": "hold_then early drop after 20 ns"}],
        },
        sim="nvc",
    )
    assert "[TIMING]" in tm_card
