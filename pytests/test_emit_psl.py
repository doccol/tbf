"""PSL emission from rig.yaml. String checks only; no simulator."""

from __future__ import annotations

from pathlib import Path

from tbf.riggen import emit_psl, generate

ROOT = Path(__file__).resolve().parents[1]
TOY = ROOT / "examples" / "rig_toy.yaml"


def _rig(tmp_path: Path) -> Path:
    dut = tmp_path / "d.vhd"
    dut.write_text(
        "entity d is port (clk : in bit); end entity d;\n",
        encoding="utf-8",
    )
    y = tmp_path / "rig.yaml"
    y.write_text(
        "\n".join(
            [
                "rig: tb_d",
                "dut:",
                "  entity: d",
                f"  files: [{dut.as_posix()}]",
                "clocks:",
                "  clk:",
                "    period_ns: 10",
                "map:",
                "  clk: clk",
                "signals:",
                "  quiet: {type: std_logic, init: \"0\"}",
                "  go: {type: std_logic}",
                "  done: {type: std_logic}",
                "  hold: {type: std_logic}",
                "  qual: {type: std_logic}",
                "monitors:",
                "  - {name: never, kind: forbid, clk: clk, cond: quiet}",
                "  - {name: lat, kind: window, clk: clk, trigger: go, response: done, min_cycles: 2, max_cycles: 5}",
                "  - {name: stay, kind: stable, sig: hold, qualifier: qual, clk: clk}",
                "  - {name: qwin, kind: quiet_window, trigger: go, sig: hold, t_quiet_ns: 25}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return y


def test_emit_psl_forbid_window_stable_quiet(tmp_path: Path):
    text = emit_psl(_rig(tmp_path))
    assert "-- psl" in text
    assert "Generated PSL from" in text
    assert "default clock is rising_edge(clk);" in text
    for name in ("never", "lat", "stay", "qwin"):
        assert f"-- psl {name} :" in text
    assert "not (quiet = '1')" in text
    assert "rose(go) -> next[2 to 5] (done = '1')" in text
    assert "stable(hold)" in text
    assert "rose(" in text
    # 25 ns / 10 ns = 3 cycles
    assert "next[1 to 3] (stable(hold))" in text


def test_quiet_window_mon_call(tmp_path: Path):
    vhd = generate(_rig(tmp_path))
    assert 'tbf_mon_quiet_window("qwin", go, hold, 25 ns);' in vhd
    assert 'tbf_mon_forbid("never", clk, quiet);' in vhd


def test_toy_forbid_property():
    text = emit_psl(TOY)
    assert "-- psl never :" in text
    assert "not (quiet = '1')" in text
    assert "skipped pulse_width swidth" in text


def test_gen_psl_cli_and_riggen_flag(tmp_path: Path):
    from test_cli_aliases import _tbf

    y = _rig(tmp_path)
    rc1, out1, err1 = _tbf(["gen", "psl", str(y)])
    rc2, out2, err2 = _tbf(["gen", "rig", str(y), "--emit-psl"])
    rc3, out3, err3 = _tbf(["riggen", str(y), "--emit-psl"])
    assert rc1 == rc2 == rc3 == 0
    assert out1 == out2 == out3
    assert err1 == ""
    assert err2 == ""
    assert "deprecated" in err3
    assert "tbf_mon_forbid" not in out1
    rc, _out, err = _tbf(["gen", "psl"])
    assert rc == 2
    assert err
