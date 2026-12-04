"""Rig generator: YAML to VHDL, then a real toy rig."""

from __future__ import annotations

from pathlib import Path

import pytest

from _tbf_cli_util import have
from tbf.riggen import RiggenError, generate, sources
from tbf_flow.flow import flow
from tbf_flow.runner import run_flows

ROOT = Path(__file__).resolve().parents[1]
YAML = ROOT / "examples" / "rig_toy.yaml"
DUT = ROOT / "examples" / "dut" / "rig_toy.vhd"


def _pass_flows():
    def make(name: str):
        @flow(name=name)
        def fn(rig):
            rig.run(200)
            with rig.step(name):
                rig.ep("pins").cmd("pulse", 1, 30)
                rig.ep("doutm").cmd("expect", 1, 15, 2000)
            rig.expect_sequence(["stb.rise", "pins.set", "doutm.b0_rise"], within_ns=5000)

        return fn

    return [make("drive"), make("again")]


def _stretch():
    @flow(name="stretch")
    def fn(rig):
        rig.run(200)
        with rig.step("hold"):
            rig.ep("pins").cmd("set", 1)
        rig.run(200)

    return fn


def test_deterministic_and_sources():
    a = generate(YAML)
    b = generate(YAML)
    assert a == b
    assert "entity tb_rig_toy is" in a
    assert "tbf_rig_run(g_SCRIPT, tbf_ep_kick_sig, tbf_ep_done_sig)" in a
    assert YAML.resolve().as_posix() in a  # header uses as_posix; str() fails on Windows
    files = sources(YAML)
    assert files == [str(DUT.resolve())]


def test_errors(tmp_path):
    dut = tmp_path / "d.vhd"
    dut.write_text(
        "entity d is generic (g_A : integer := 1); port (clk : in bit; x : in bit); end;\n",
        encoding="utf-8",
    )
    y = tmp_path / "bad.yaml"

    def dump(spec: dict) -> None:
        lines = ["rig: tb_d", "dut:", f"  entity: d", f"  files: [{dut}]", "  generics:"]
        for k, v in spec["generics"].items():
            lines.append(f"    {k}: {v}")
        lines.append("map:")
        for k, v in spec["map"].items():
            lines.append(f"  {k}: {v}")
        if spec.get("ep"):
            lines.append("endpoints:")
            lines.append(f"  - name: e")
            lines.append(f"    type: {spec['ep']}")
        y.write_text("\n".join(lines) + "\n", encoding="utf-8")

    dump({"generics": {"g_NOPE": 1}, "map": {"clk": "clk", "x": "x"}})
    with pytest.raises(RiggenError, match="unknown generic g_NOPE"):
        generate(y)
    dump({"generics": {}, "map": {"clk": "clk", "nope": "nope", "x": "x"}})
    with pytest.raises(RiggenError, match="unknown port nope"):
        generate(y)
    dump({"generics": {}, "map": {"clk": "clk"}})
    with pytest.raises(RiggenError, match="unmapped input x"):
        generate(y)
    dump({"generics": {}, "map": {"clk": "clk", "x": "x"}, "ep": "nope"})
    with pytest.raises(RiggenError, match="unknown endpoint type nope"):
        generate(y)


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_toy_passes_and_failures(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    vhd = tmp_path / "tb_rig_toy.vhd"
    vhd.write_text(generate(YAML), encoding="utf-8")
    src = [str(DUT), str(vhd)]
    res = run_flows(_pass_flows(), "tb_rig_toy", sim, tmp_path / "pass", src=src)
    assert [r.status for r in res] == ["PASS", "PASS"], [(r.name, r.status, r.fail_line) for r in res]
    bad = run_flows(_pass_flows()[:1], "tb_rig_toy", sim, tmp_path / "inv", generics={"g_INVERT": "true"}, src=src)
    assert bad[0].status == "FAIL"
    stretch = run_flows([_stretch()], "tb_rig_toy", sim, tmp_path / "wide", src=src, isolate=False)
    assert stretch[0].status == "FAIL"
    assert stretch[0].monitor == "swidth"


def _only_endpoint_flow():
    @flow(name="only_ep")
    def fn(rig):
        rig.mon.disarm("swidth")
        rig.mon.disarm("never")
        rig.run(200)
        with rig.step("pulse"):
            rig.ep("pins").cmd("pulse", 1, 30)
            rig.ep("doutm").cmd("expect", 1, 15, 2000)

    return fn


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_endpoint_expect_counts_as_a_check(sim, tmp_path):
    # A flow whose only assertions are endpoint expects must pass, not
    # fail with "test ran 0 checks".
    if not have(sim):
        pytest.skip(f"{sim} not available")
    vhd = tmp_path / "tb_rig_toy.vhd"
    vhd.write_text(generate(YAML), encoding="utf-8")
    res = run_flows([_only_endpoint_flow()], "tb_rig_toy", sim, tmp_path / "w", src=[str(DUT), str(vhd)])
    assert res[0].status == "PASS", res[0].fail_line


def _write_rig(tmp_path, extra: str, inst_map: str = "      i_a: x\n      o_q: q\n"):
    ent = tmp_path / "e.vhd"
    ent.write_text(
        "entity e is generic (g_N : integer := 1); port (clk : in bit; x : in bit; y : out bit); end;\n",
        encoding="utf-8",
    )
    sub = tmp_path / "s.vhd"
    sub.write_text(
        "entity s is generic (g_W : integer := 1); port (i_a : in bit; i_b : in bit; o_q : out bit); end;\n",
        encoding="utf-8",
    )
    y = tmp_path / "r.yaml"
    y.write_text(
        "rig: tb_r\ndut:\n  entity: e\n  files: [" + str(ent) + "]\nmap:\n  clk: clk\n  x: x\n  y: y\n"
        + "instances:\n  - name: u2\n    entity: s\n    files: [" + str(sub) + "]\n    map:\n" + inst_map
        + extra,
        encoding="utf-8",
    )
    return y


def test_instances_and_assign_errors(tmp_path):
    with pytest.raises(RiggenError, match="unmapped input i_b on instance u2"):
        generate(_write_rig(tmp_path, ""))
    full = "      i_a: x\n      i_b: x\n      o_q: q\n"
    ok = generate(_write_rig(tmp_path, 'assign:\n  - "x <= q"\n', full))
    assert "u_u2 : entity work.s" in ok and "x <= q;" in ok and "signal q : bit;" in ok
    with pytest.raises(RiggenError, match="unknown port nope on instance u2"):
        generate(_write_rig(tmp_path, "", full + "      nope: x\n"))
    with pytest.raises(RiggenError, match="assign needs a concurrent assignment"):
        generate(_write_rig(tmp_path, 'assign:\n  - "just words"\n', full))


def test_period_ps_and_phase_ps(tmp_path):
    """Clocks may use period_ps (optional ppm) and a phase_ps wait before tbf_clk_gen."""
    dut = tmp_path / "d.vhd"
    dut.write_text(
        "entity d is port (clk : in bit); end;\n",
        encoding="utf-8",
    )
    y = tmp_path / "clk.yaml"

    def write(clocks: str) -> None:
        y.write_text(
            "rig: tb_d\n"
            "dut:\n"
            "  entity: d\n"
            f"  files: [{dut}]\n"
            "clocks:\n"
            f"{clocks}"
            "map:\n"
            "  clk: clk\n",
            encoding="utf-8",
        )

    write("  clk:\n    period_ps: 9998\n    phase_ps: 7000\n")
    vhd = generate(y)
    assert "tbf_clk_gen(clk, 9998 ps)" in vhd, vhd
    assert "wait for 7000 ps;" in vhd, vhd
    assert "clk_gen : process" in vhd, vhd

    write("  clk:\n    period_ns: 10\n")
    vhd = generate(y)
    assert "tbf_clk_gen(clk, 10000 ps);" in vhd, vhd
    assert "wait for" not in vhd

    write("  clk:\n    period_ps: 10000\n    ppm: 200\n")
    vhd = generate(y)
    assert "tbf_clk_gen(clk, 10002 ps);" in vhd, vhd

    write("  clk:\n    period_ns: 10\n    period_ps: 9998\n")
    with pytest.raises(RiggenError, match="period_ps or period_ns"):
        generate(y)
