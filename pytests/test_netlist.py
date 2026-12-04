"""Post-synth ``--netlist ghdl`` and the per-entity bloat linter."""

from __future__ import annotations

from tbf_cosim.sims import tbf_lib_dir
import json
from pathlib import Path

import pytest
from _tbf_cli_util import REPO, have, require_files, run_summary, run_tbf

from tbf.netlist import (
    DEFAULT_BLOAT_LIMIT,
    classify_sources,
    lint_bloat,
    parse_entity_generics,
    parse_entity_name,
    swap_sources,
)

TIMER_PKG = REPO / "lib" / "common" / "rtl" / "wb_pkg.vhd"
TIMER_DUT = REPO / "lib" / "timer" / "rtl" / "timer_ctrl.vhd"
TIMER_TB = tbf_lib_dir() / "examples" / "tb_tbf_timer.vhd"
CAN_PKG = REPO / "lib" / "can" / "rtl" / "can_pkg.vhd"
CAN_SYNC = REPO / "lib" / "can" / "rtl" / "can_sync.vhd"
CAN_BTL = REPO / "lib" / "can" / "rtl" / "can_btl.vhd"
CAN_BSP = REPO / "lib" / "can" / "rtl" / "can_bsp.vhd"

SIMS = tuple(name for name in ("nvc", "ghdl", "fork") if have(name))


def _ghdl_or_skip():
    from tbf.netlist import ghdl_synth_available

    if not ghdl_synth_available():
        pytest.skip("ghdl --synth is not available")


def test_classify_timer_sources():
    sources = [str(TIMER_PKG), str(TIMER_DUT), str(TIMER_TB)]
    parts = classify_sources(sources, tb="tb_tbf_timer")
    assert parts["packages"] == [str(TIMER_PKG)]
    assert parts["dut"] == [str(TIMER_DUT)]
    assert parts["bench"] == [str(TIMER_TB)]


def test_swap_keeps_packages_and_drops_dut(tmp_path: Path):
    net = tmp_path / "timer_ctrl_synth.vhd"
    net.write_text("entity timer_ctrl is\nend entity timer_ctrl;\n", encoding="utf-8")
    sources = [str(TIMER_PKG), str(TIMER_DUT), str(TIMER_TB)]
    new, replaced = swap_sources(sources, net, tb="tb_tbf_timer")
    assert replaced == [str(TIMER_DUT)]
    assert new[0] == str(TIMER_PKG)
    assert new[1] == str(net.resolve())
    assert new[2] == str(TIMER_TB)
    assert str(TIMER_DUT) not in new


def test_parse_timer_entity_has_no_generics():
    require_files(TIMER_DUT)
    assert parse_entity_name(TIMER_DUT) == "timer_ctrl"
    assert parse_entity_generics(TIMER_DUT, "timer_ctrl") == []


def test_parse_can_bsp_generics():
    """Fail-before: comment lines before a generic were skipped, dropping g_DOM_TIMEOUT."""
    require_files(CAN_BSP)
    names = parse_entity_generics(CAN_BSP, "can_bsp")
    assert "g_DOM_TIMEOUT" in names
    assert "g_PASSIVE_THRESH" in names
    assert "g_BUSOFF_THRESH" in names



def test_parse_entity_ports_timer():
    from tbf.netlist import parse_entity_ports

    require_files(TIMER_DUT)
    ports = parse_entity_ports(TIMER_DUT, "timer_ctrl")
    for name in ("i_Clk", "i_Rst", "i_Cyc", "i_Stb", "i_We", "i_Addr", "i_WData",
                 "o_RData", "o_Ack", "o_IRQ", "o_PWM0", "o_PWM1", "i_Cap",
                 "i_QDEC_A", "i_QDEC_B"):
        assert name in ports, name
    assert ports[0] == "i_Clk" and ports[-1] == "i_QDEC_B"



def test_lint_bloat_flags_over_limit(tmp_path: Path):
    """A compact fixture is enough: the linter must not need a real synth."""
    small = tmp_path / "small.vhd"
    small.write_text(
        "\n".join(
            [
                "library ieee;",
                "entity tiny is",
                "end entity tiny;",
                "architecture rtl of tiny is",
                "begin",
                "end rtl;",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    ok = lint_bloat(small, limit=50)
    assert not ok.flagged()
    assert ok.entities["tiny"] < 50

    bloated = tmp_path / "bloated.vhd"
    body = ["library ieee;", "entity fat is", "end entity fat;", "architecture rtl of fat is", "begin"]
    body.extend(["  -- pad"] * 80)
    body.append("end rtl;")
    bloated.write_text("\n".join(body) + "\n", encoding="utf-8")
    report = lint_bloat(bloated, limit=50)
    assert report.flagged()
    assert report.hits[0].entity == "fat"
    assert report.hits[0].lines >= 50


def test_add_run_args_accepts_netlist():
    import argparse
    from tbf._common import add_run_args

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    run = sub.add_parser("run")
    add_run_args(run)
    args = parser.parse_args(
        ["run", "tb_tbf_timer", "--sim", "nvc", "--netlist", "ghdl", "--bloat-fail"]
    )
    assert args.netlist == "ghdl"
    assert args.bloat_fail is True
    assert args.netlist_entity is None


@pytest.mark.parametrize("sim", SIMS or ["nvc"])
def test_timer_netlist_matches_rtl_verdict(sim: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    require_files(TIMER_PKG, TIMER_DUT, TIMER_TB)
    if not SIMS:
        pytest.skip("no simulator is available")
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    _ghdl_or_skip()
    monkeypatch.setenv("TBF_NETLIST_CACHE", str(tmp_path / "cache"))
    rtl = run_summary(sim, "tb_tbf_timer", tmp_path / f"rtl-{sim}")
    assert rtl["_returncode"] == 0
    assert rtl["totals"]["tests"] == 7
    assert rtl["totals"]["checks"] == 24
    assert rtl["totals"]["failures"] == 0
    net = run_summary(
        sim,
        "tb_tbf_timer",
        tmp_path / f"net-{sim}",
        extra=["--netlist", "ghdl"],
    )
    assert net["_returncode"] == 0, net["_output"]
    assert net["totals"]["tests"] == 7
    assert net["totals"]["checks"] == 24
    assert net["totals"]["failures"] == 0
    assert net.get("netlist", {}).get("backend") == "ghdl"
    assert net["netlist"]["entity"] == "timer_ctrl"
    assert net["netlist"]["bloat"]["flagged"] is False
    assert "timer_ctrl_synth.vhd" in "".join(net["netlist"]["sources"])
    assert "timer_ctrl.vhd" not in Path(net["netlist"]["sources"][1]).name if len(net["netlist"]["sources"]) > 1 else True


def test_bloat_fail_stops_timer_when_limit_is_low(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Fail-before: a tight limit must exit 2 and must not leave a PASS summary."""
    require_files(TIMER_PKG, TIMER_DUT, TIMER_TB)
    if not SIMS:
        pytest.skip("no simulator is available")
    _ghdl_or_skip()
    monkeypatch.setenv("TBF_NETLIST_CACHE", str(tmp_path / "cache"))
    sim = SIMS[0]
    workdir = tmp_path / "bloat-fail"
    proc = run_tbf(
        [
            "run",
            "tb_tbf_timer",
            "--sim",
            sim,
            "--netlist",
            "ghdl",
            "--bloat-limit",
            "1000",
            "--bloat-fail",
            "--workdir",
            str(workdir),
            "--format",
            "json",
        ]
    )
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "bloat linter failed" in proc.stderr
    assert "timer_ctrl=" in proc.stderr
    summary = workdir / "tbf_summary.json"
    if summary.is_file():
        data = json.loads(summary.read_text(encoding="utf-8"))
        assert data.get("totals") is None or data.get("error") or data.get("totals", {}).get("failures")


def test_lint_flags_can_bsp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Done-gate: the linter flags the can_bsp post-synth explosion (~430k lines)."""
    require_files(CAN_PKG, CAN_SYNC, CAN_BTL, CAN_BSP)
    _ghdl_or_skip()
    monkeypatch.setenv("TBF_NETLIST_CACHE", str(tmp_path / "cache"))
    from tbf.netlist import apply_netlist

    sources = [str(CAN_PKG), str(CAN_SYNC), str(CAN_BTL), str(CAN_BSP)]
    # A dummy bench file so classify keeps the four RTL files as synth inputs.
    report = apply_netlist(
        sources,
        backend="ghdl",
        entity="can_bsp",
        cache_root=tmp_path / "cache",
        bloat_limit=DEFAULT_BLOAT_LIMIT,
    )
    assert report.bloat.flagged()
    assert any(hit.entity == "can_bsp" for hit in report.bloat.hits)
    can_lines = report.bloat.entities["can_bsp"]
    assert can_lines >= DEFAULT_BLOAT_LIMIT
    assert can_lines >= 100_000
    assert report.bloat.total_lines >= 100_000


def test_quartus_capability_error_is_clear(tmp_path: Path):
    from tbf.netlist import NetlistError, apply_netlist, quartus_available

    require_files(TIMER_PKG, TIMER_DUT)
    if quartus_available():
        pytest.skip("quartus tools are present; generation is covered by the live test")
    sources = [str(TIMER_PKG), str(TIMER_DUT), str(TIMER_TB)]
    with pytest.raises(NetlistError, match="quartus_eda"):
        apply_netlist(sources, backend="quartus", tb="tb_tbf_timer", cache_root=tmp_path)


def test_write_quartus_project_sets_kdb355940_and_vhdl2008(tmp_path: Path):
    from tbf.netlist import write_quartus_project

    require_files(TIMER_PKG, TIMER_DUT)
    dest = tmp_path / "proj"
    qsf = write_quartus_project(
        dest,
        entity="timer_ctrl",
        sources=[str(TIMER_PKG), str(TIMER_DUT)],
        generics={"g_X": "1"},
        family="MAX 10",
        device="10M50DAF484C7G",
    )
    text = qsf.read_text(encoding="ascii")
    assert 'FAMILY "MAX 10"' in text
    assert "DEVICE 10M50DAF484C7G" in text
    assert "TOP_LEVEL_ENTITY timer_ctrl" in text
    assert "VHDL_INPUT_VERSION VHDL_2008" in text
    assert "PHYSICAL_SYNTHESIS_COMBO_LOGIC OFF" in text
    assert "PHYSICAL_SYNTHESIS_REGISTER_DUPLICATION OFF" in text
    assert "PHYSICAL_SYNTHESIS_REGISTER_RETIMING OFF" in text
    assert "set_parameter -name g_X 1" in text
    assert "wb_pkg.vhd" in text and "timer_ctrl.vhd" in text
    # Submodule netlists must use virtual pins. Fail-before: without them
    # Quartus inserted fiftyfivenm_io_* pads, and fork NVC timed out on
    # wb ack in reset_defaults (timer_ctrl .vho, 1261f28).
    for port in ("i_Clk", "i_Rst", "i_Cyc", "i_Stb", "o_Ack", "o_RData", "i_QDEC_B"):
        needle = f"set_instance_assignment -name VIRTUAL_PIN ON -to {port}"
        assert needle in text, port
    assert (dest / "timer_ctrl.qpf").is_file()
    sdc = (dest / "timer_ctrl.sdc").read_text(encoding="ascii")
    assert "i_Clk" in sdc and "20.000" in sdc


def test_collapse_virtual_io_pads_replaces_ibuf_and_obuf():
    """Fail-before: Quartus VIRTUAL_PIN netlists still instantiate I/O pads.

    Those pads made fork NVC time out on wb ack in reset_defaults.
    """
    from tbf.netlist import collapse_virtual_io_pads

    raw = """
\\o_Ack~output0\\ : fiftyfivenm_io_obuf
-- pragma translate_off
GENERIC MAP (
	bus_hold => "false",
	open_drain_output => "false")
-- pragma translate_on
PORT MAP (
	i => \\r_Ack~q\\,
	devoe => ww_devoe,
	o => \\o_Ack~output0_o\\);

\\i_Clk~input0\\ : fiftyfivenm_io_ibuf
-- pragma translate_off
GENERIC MAP (
	bus_hold => "false",
	listen_to_nsleep_signal => "false",
	simulate_z_as => "z")
-- pragma translate_on
PORT MAP (
	i => ww_i_Clk,
	o => \\i_Clk~input1\\);
"""
    out = collapse_virtual_io_pads(raw)
    assert ": fiftyfivenm_io_ibuf" not in out
    assert ": fiftyfivenm_io_obuf" not in out
    assert "\\o_Ack~output0_o\\ <= \\r_Ack~q\\;" in out
    assert "\\i_Clk~input1\\ <= ww_i_Clk;" in out
    assert "tbf: collapsed fiftyfivenm_io_obuf" in out
    assert "tbf: collapsed fiftyfivenm_io_ibuf" in out


def test_quartus_cache_key_includes_virtual_pin_recipe():
    """Changing the virtual-pin recipe must invalidate cached .vho files.

    Fail-before: the key was only quartus:mode:family:device, so adding
    VIRTUAL_PIN would have reused the I/O-padded netlist.
    """
    from tbf.netlist import _QUARTUS_RECIPE, _cache_key

    assert "vpin" in _QUARTUS_RECIPE
    key = _cache_key(
        f"quartus:functional:MAX 10:10M50DAF484C7G:{_QUARTUS_RECIPE}",
        "timer_ctrl",
        [],
        {},
        "Version 25.1std.0",
    )
    stale = _cache_key(
        "quartus:functional:MAX 10:10M50DAF484C7G",
        "timer_ctrl",
        [],
        {},
        "Version 25.1std.0",
    )
    stale_vpin1 = _cache_key(
        "quartus:functional:MAX 10:10M50DAF484C7G:vpin1",
        "timer_ctrl",
        [],
        {},
        "Version 25.1std.0",
    )
    assert key != stale
    assert key != stale_vpin1
    assert _QUARTUS_RECIPE != "vpin1"


def test_sources_need_quartus_vendor_libs(tmp_path: Path):
    from tbf.netlist import sources_need_quartus_vendor_libs

    vho = tmp_path / "timer_ctrl_synth.vho"
    vho.write_text("entity timer_ctrl is\nend;\n", encoding="utf-8")
    assert sources_need_quartus_vendor_libs([str(vho)])
    assert not sources_need_quartus_vendor_libs([str(TIMER_DUT)])


def _fake_quartus_sim_lib(tmp_path: Path) -> Path:
    sim_lib = tmp_path / "sim_lib"
    sim_lib.mkdir()
    for name in (
        "altera_primitives_components.vhd",
        "altera_primitives.vhd",
        "fiftyfivenm_components.vhd",
        "fiftyfivenm_atoms.vhd",
    ):
        (sim_lib / name).write_text("-- stub\n", encoding="ascii")
    return sim_lib


def test_quartus_vendor_compile_order_atoms_before_components(tmp_path: Path):
    """fiftyfivenm_components.vhd does ``use work.fiftyfivenm_atom_pack.all``.

    That package is declared in fiftyfivenm_atoms.vhd, so atoms must be
    analysed first. Fail-before: the original file list compiled
    components first, and fork NVC on Windows failed with
    ``FIFTYFIVENM_ATOM_PACK not found in library WORK``.
    """
    from tbf.netlist import quartus_vendor_compile_cmds

    sim_lib = _fake_quartus_sim_lib(tmp_path)
    cmds = quartus_vendor_compile_cmds("fork", "nvc", tmp_path, sim_lib=sim_lib)
    flat = [part for cmd in cmds for part in cmd]
    atoms = str(sim_lib / "fiftyfivenm_atoms.vhd")
    comps = str(sim_lib / "fiftyfivenm_components.vhd")
    assert atoms in flat and comps in flat
    assert flat.index(atoms) < flat.index(comps)


def test_quartus_vendor_nvc_cmds_use_std_2008(tmp_path: Path):
    """Vendor models must be analysed with the same --std as the 2008 TB.

    Fail-before: ``--std=1993`` made fork NVC fatal-error when analysing
    the .vho with ``--std=2008``: ALTERA_PRIMITIVES_COMPONENTS depends on
    the 1993 STD.STANDARD but the conflicting 2008 version was loaded.
    """
    from tbf.netlist import quartus_vendor_compile_cmds

    sim_lib = _fake_quartus_sim_lib(tmp_path)
    cmds = quartus_vendor_compile_cmds("fork", "nvc", tmp_path, sim_lib=sim_lib)
    for cmd in cmds:
        assert "--std=2008" in cmd, cmd
        assert "--std=1993" not in cmd
    ghdl = quartus_vendor_compile_cmds("ghdl", "ghdl", tmp_path, sim_lib=sim_lib)
    for cmd in ghdl:
        assert "--std=08" in cmd, cmd
        assert "--std=93" not in cmd
    questa = quartus_vendor_compile_cmds("questa", "vcom", tmp_path, sim_lib=sim_lib)
    vcom_cmds = [cmd for cmd in questa if cmd[:1] == ["__vcom__"]]
    assert vcom_cmds and all("-93" in cmd for cmd in vcom_cmds)


def test_quartus_vendor_nvc_relaxed_is_analyse_option(tmp_path: Path):
    """``--relaxed`` is an NVC analysis option and must come after ``-a``.

    Fail-before: placing it with the global options (``--std``, ``--work``)
    made fork NVC on Windows fatal-error: ``unrecognised global option --relaxed``.
    """
    from tbf.netlist import quartus_vendor_compile_cmds

    sim_lib = _fake_quartus_sim_lib(tmp_path)
    cmds = quartus_vendor_compile_cmds("fork", "nvc", tmp_path, sim_lib=sim_lib)
    assert cmds
    for cmd in cmds:
        assert "-a" in cmd and "--relaxed" in cmd, cmd
        assert cmd.index("-a") < cmd.index("--relaxed"), cmd


def test_quartus_vendor_nvc_link_args_search_workdir():
    """NVC ``-L`` is a directory search path, not a library name.

    Fail-before: ``-L altera -L fiftyfivenm`` does not find ``./altera``.
    The workdir (``.``) must be on the search path; Questa still uses
    ``-L <libname>``.
    """
    from tbf.netlist import quartus_vendor_link_args

    assert quartus_vendor_link_args("fork") == ["-L", "."]
    assert quartus_vendor_link_args("nvc") == ["-L", "."]
    assert quartus_vendor_link_args("ghdl") == ["-P."]
    questa = quartus_vendor_link_args("questa")
    assert questa == ["-L", "altera", "-L", "fiftyfivenm"]


@pytest.mark.parametrize("sim", SIMS or ["nvc"])
def test_quartus_netlist_timer_if_tools_present(sim: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Live Quartus path: map + EDA .vho, then the same tb_tbf_timer."""
    from tbf.netlist import quartus_available, quartus_sim_lib_dir

    if not quartus_available():
        pytest.skip("quartus_map/quartus_syn + quartus_eda are not available")
    if not SIMS:
        pytest.skip("no simulator is available")
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    if quartus_sim_lib_dir() is None:
        pytest.skip("quartus/eda/sim_lib is not available")
    if sim == "ghdl":
        pytest.skip(
            "GHDL cannot analyse fiftyfivenm_atoms.vhd "
            "(VITAL attribute must be the first architecture declaration)"
        )
    monkeypatch.setenv("TBF_NETLIST_CACHE", str(tmp_path / "cache"))
    # Quartus work must stay under the user's cache directory on Windows; the
    # test cache is already a tmp_path supplied by pytest on that machine.
    net = run_summary(
        sim,
        "tb_tbf_timer",
        tmp_path / f"qnet-{sim}",
        extra=["--netlist", "quartus"],
    )
    assert net.get("netlist", {}).get("backend") == "quartus"
    assert Path(net["netlist"]["netlist"]).suffix.lower() == ".vho"
    assert net["_returncode"] == 0, net["_output"]
    assert net["totals"]["tests"] == 7
    assert net["totals"]["checks"] == 24
    assert net["totals"]["failures"] == 0


def test_quartus_sim_supported_excludes_ghdl():
    """Fail-before: the live Quartus test parametrized GHDL, and GHDL 6
    on the laptop rejected ``fiftyfivenm_atoms.vhd`` with ``first
    declaration must be the VITAL attribute specification``. The Intel
    architecture declares signals before the ``VITAL_Level0`` attribute.
    Evidence: ``evidence/qnet-ghdl-cmds-log.txt``.
    """
    from tbf.netlist import QUARTUS_GHDL_UNSUPPORTED, quartus_sim_supported

    assert quartus_sim_supported("nvc")
    assert quartus_sim_supported("fork")
    assert quartus_sim_supported("questa")
    assert not quartus_sim_supported("ghdl")
    assert "VITAL" in QUARTUS_GHDL_UNSUPPORTED
    assert "fiftyfivenm_atoms.vhd" in QUARTUS_GHDL_UNSUPPORTED


def test_run_quartus_netlist_refuses_ghdl_before_synth():
    """Refuse GHDL before ``quartus_map`` so a missing Quartus is not the error.

    Fail-before: ``tbf run --sim ghdl --netlist quartus`` went into vendor
    compile and stored summary ``error="^"``. On a Windows host, where GHDL is not
    installed, the first revision failed with ``simulator ghdl is not
    available`` instead of skipping.
    """
    if not have("ghdl"):
        pytest.skip("ghdl is not available")
    proc = run_tbf(["run", "tb_tbf_timer", "--sim", "ghdl", "--netlist", "quartus"])
    assert proc.returncode == 2, proc.stdout + proc.stderr
    text = proc.stdout + proc.stderr
    assert "VITAL" in text
    assert "fiftyfivenm_atoms.vhd" in text


def test_short_reason_skips_caret_pointer_lines():
    """Fail-before: laptop GHDL output ended with a lone ``^``, and the
    summary error was just ``^``, hiding the VITAL diagnostic.
    """
    from tbf.cli import _short_reason

    output = (
        "E:\\lib\\fiftyfivenm_atoms.vhd:2245:8:error: "
        "first declaration must be the VITAL attribute specification\n"
        "SIGNAL clk_ipd,ena_ipd : STD_LOGIC;\n"
        "       ^\n"
    )
    reason = _short_reason(2, output)
    assert reason != "^"
    assert "VITAL" in reason
    assert ":error:" in reason


def test_env_doctor_reports_netlist_backends():
    proc = run_tbf(["env", "doctor", "--format", "json"])
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert "netlist" in data
    assert "ghdl" in data["netlist"] and "quartus" in data["netlist"]
    assert "available" in data["netlist"]["ghdl"]
    assert "available" in data["netlist"]["quartus"]
