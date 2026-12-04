"""Simulator argv, including Questa without Questa installed."""

from __future__ import annotations

from tbf_cosim.sims import ForkSim, GhdlSim, NvcSim, QuestaSim, _find_questa, default_tbf_sources


def test_default_source_order():
    names = [p.replace("\\", "/").split("src/")[-1] for p in default_tbf_sources()]
    assert names[:10] == [
        "tbf_ctrl_pkg.vhd",
        "tbf_pkg.vhd",
        "tbf_seq_pkg.vhd",
        "tbf_seq_enum_pkg.vhd",
        "tbf_hal_pkg.vhd",
        "tbf_hal_mem_pkg.vhd",
        "tbf_hal_portable_body.vhd",
        "tbf_blob_pkg.vhd",
        "tbf_queue_pkg.vhd",
        "tbf_wb_pkg.vhd",
    ]


def test_ghdl_nvc_fork_questa_commands():
    tbf = ["/src/tbf_pkg.vhd"]
    extra = ["/tb/tb_top.vhd"]
    gens = {"g_N": 3}

    ghdl = GhdlSim(binary="ghdl")
    g = ghdl.commands("/work", tbf, extra, "tb_top", gens)
    assert g["compile"][0][:5] == ["ghdl", "-a", "--std=08", "-frelaxed", "--work=tbf"]
    assert "--work=work" in g["compile"][1] and "-P." in g["compile"][1]
    assert g["compile"][-1][:3] == ["ghdl", "-e", "--std=08"]
    run = g["run"]
    assert run[:3] == ["ghdl", "-r", "--std=08"]
    assert "--assert-level=failure" in run
    assert "-gg_N=3" in run

    nvc = NvcSim(binary="nvc")
    n = nvc.commands("/work", tbf, extra, "tb_top", gens)
    assert n["compile"][0][:4] == ["nvc", "--std=2008", "--work=tbf:tbf", "-a"]
    elab = n["compile"][-1]
    assert "-e" in elab and "-gg_N=3" in elab and elab[-1] == "tb_top"
    assert n["run"][-1] == "tb_top"
    assert "--wave=fail.fst" not in n["run"]

    fork = ForkSim(binary="/opt/fork/nvc")
    f = fork.commands("/work", tbf, extra, "tb_top", gens)
    assert f["run"][f["run"].index("-r") + 1 : f["run"].index("-r") + 3] == [
        "--wave=fail.fst",
        "--wave-on-error=20us",
    ]
    env = fork.env("/work")
    assert env["HOME"].endswith("tbfw-home")

    questa = QuestaSim(binary="vsim")
    q = questa.commands("/work", tbf, extra, "tb_top", gens)
    flat = [" ".join(cmd) for cmd in q["compile"]]
    assert any(item.startswith("vlib tbf") or item.endswith(" vlib tbf") or "vlib tbf" in item for item in [" ".join(c) for c in q["compile"]])
    assert q["compile"][0] == ["vmap", "-c"]
    assert ["vcom", "-2008", "-work", "tbf", tbf[0]] == q["compile"][5]
    assert ["vcom", "-2008", "-work", "work", extra[0]] == q["compile"][6]
    run = q["run"]
    assert run[:8] == ["vsim", "-c", "-t", "1ps", "-onfinish", "exit", "-l", "transcript.log"]
    assert "-gg_N=3" in run
    assert "work.tb_top" in run
    assert run[-2:] == ["-do", "run -all; quit -f"]


def test_questa_windows_sibling_exes(tmp_path):
    for name in ("vsim.exe", "vlib.exe", "vmap.exe", "vcom.exe"):
        (tmp_path / name).write_bytes(b"")
    questa = QuestaSim(binary=str(tmp_path / "vsim.exe"))
    tbf = ["/src/tbf_pkg.vhd"]
    extra = ["/tb/tb_top.vhd"]
    q = questa.commands(str(tmp_path / "wd"), tbf, extra, "tb_top", {})
    vlib = str(tmp_path / "vlib.exe")
    vmap = str(tmp_path / "vmap.exe")
    vcom = str(tmp_path / "vcom.exe")
    assert q["compile"][0] == [vmap, "-c"]
    assert q["compile"][1] == [vlib, "tbf"]
    assert q["compile"][2] == [vmap, "tbf", "tbf"]
    assert q["compile"][3] == [vlib, "work"]
    assert q["compile"][4] == [vmap, "work", "work"]
    assert q["compile"][5] == [vcom, "-2008", "-work", "tbf", tbf[0]]
    assert q["compile"][6] == [vcom, "-2008", "-work", "work", extra[0]]


def test_find_questa_accepts_vsim_exe_in_questa_dir(tmp_path, monkeypatch):
    (tmp_path / "vsim.exe").write_bytes(b"")
    monkeypatch.setenv("QUESTA_DIR", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    found = _find_questa()
    assert found == str(tmp_path / "vsim.exe")


def test_questa_vmap_c_only_without_local_ini(tmp_path):
    """P1-02: a clean workdir gets vmap -c first; an existing modelsim.ini is kept."""
    questa = QuestaSim(binary="vsim")
    clean = questa.compile(str(tmp_path), ["/src/a.vhd"], [], "tb_top")
    assert clean[0] == ["vmap", "-c"]
    assert clean[1:5] == [["vlib", "tbf"], ["vmap", "tbf", "tbf"], ["vlib", "work"], ["vmap", "work", "work"]]
    assert not any("-modelsimini" in part for cmd in clean for part in cmd)
    (tmp_path / "modelsim.ini").write_text("[Library]\n")
    again = questa.compile(str(tmp_path), ["/src/a.vhd"], [], "tb_top")
    assert ["vmap", "-c"] not in again
    assert again[0] == ["vlib", "tbf"]
