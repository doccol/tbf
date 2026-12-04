"""Counterexample import. No simulator, no sby, no network."""

from __future__ import annotations

import json
from pathlib import Path

from tbf.formal import (
    cmd_formal,
    consequent_expect,
    export_sim,
    find_cex,
    parse_psl_asserts,
    parse_sby_log,
    parse_vcd,
    parse_yw,
    run_sby,
)
from tbf.shrink import parse_script

YW_OVERFLOW = """
{
  "format": "Yosys Witness Trace",
  "clocks": [{"path": ["\\\\i_Clk"], "edge": "posedge", "offset": 0}],
  "signals": [
    {"path": ["\\\\i_Clk"], "width": 1, "offset": 0, "init_only": false},
    {"path": ["\\\\i_Rd_En"], "width": 1, "offset": 0, "init_only": false},
    {"path": ["\\\\i_Rst"], "width": 1, "offset": 0, "init_only": false},
    {"path": ["\\\\i_Track"], "width": 1, "offset": 0, "init_only": false},
    {"path": ["\\\\i_Wr_Data"], "width": 8, "offset": 0, "init_only": false},
    {"path": ["\\\\i_Wr_En"], "width": 1, "offset": 0, "init_only": false}
  ],
  "steps": [
    {"bits": "0000000000100"},
    {"bits": "1000000001000"},
    {"bits": "1000000001000"},
    {"bits": "1000000000000"},
    {"bits": "1000000000000"},
    {"bits": "1000000000000"},
    {"bits": "0000000000000"}
  ]
}
"""

# Expected non-clock inputs, MSB-left, matching the witness table.
_EXPECT = [
    {"i_Rst": "1", "i_Wr_En": "0", "i_Wr_Data": "00000000", "i_Rd_En": "0", "i_Track": "0"},
    {"i_Rst": "0", "i_Wr_En": "1", "i_Wr_Data": "00000000", "i_Rd_En": "0", "i_Track": "1"},
    {"i_Rst": "0", "i_Wr_En": "1", "i_Wr_Data": "00000000", "i_Rd_En": "0", "i_Track": "1"},
    {"i_Rst": "0", "i_Wr_En": "1", "i_Wr_Data": "00000000", "i_Rd_En": "0", "i_Track": "0"},
    {"i_Rst": "0", "i_Wr_En": "1", "i_Wr_Data": "00000000", "i_Rd_En": "0", "i_Track": "0"},
    {"i_Rst": "0", "i_Wr_En": "1", "i_Wr_Data": "00000000", "i_Rd_En": "0", "i_Track": "0"},
    {"i_Rst": "0", "i_Wr_En": "0", "i_Wr_Data": "00000000", "i_Rd_En": "0", "i_Track": "0"},
]

SBY_SNIPPET = """
SBY  engine_0: ##   Status: failed
SBY  engine_0 (smtbmc yices) returned FAIL
SBY  summary: counterexample trace: byte_fifo_bug_bmc/engine_0/trace.vcd
SBY  summary:   failed assertion byte_fifo_formal.a_ovf_set at  step 6
SBY  DONE (FAIL, rc=2)
"""

FORMAL_LINES = """
    -- psl assume_init_reset : assume init = '1' -> i_Rst = '1';
    -- psl a_level_max  : assert always to_integer(level) <= g_DEPTH;
    -- psl a_empty      : assert always (empty = '1') = (level = 0);
    -- psl a_full       : assert always (full = '1') = (to_integer(level) = g_DEPTH);
    -- psl a_ovf_set    : assert always (i_Rst = '0' and i_Wr_En = '1' and full = '1') -> next (ovf = '1');
    -- psl a_ovf_sticky : assert always (i_Rst = '0' and ovf = '1') -> next (ovf = '1');
    -- psl a_ovf_only   : assert always (i_Rst = '0' and ovf = '0' and not (i_Wr_En = '1' and full = '1')) -> next (ovf = '0');
    -- psl a_rst        : assert always i_Rst = '1' -> next (empty = '1' and ovf = '0');
    -- psl c_full_ovf   : cover {full = '1'; ovf = '1'};
"""


def _minimal_vcd(steps: list[dict[str, str]]) -> str:
    """Seven smt_clock samples. Clock wire is 1 at the sample; the parser stores 0."""
    lines = [
        "$version fixture $end",
        "$timescale 1ns $end",
        "$var event 1 ! smt_clock $end",
        "$scope module byte_fifo_formal $end",
        "$scope module dut $end",
        "$var wire 1 d0 i_Clk $end",
        "$var wire 1 d1 i_Rst $end",
        "$upscope $end",
        "$var wire 1 c0 i_Clk $end",
        "$var wire 1 c1 i_Rd_En $end",
        "$var wire 1 c2 i_Rst $end",
        "$var wire 1 c3 i_Track $end",
        "$var wire 8 c4 i_Wr_Data $end",
        "$var wire 1 c5 i_Wr_En $end",
        "$upscope $end",
        "$enddefinitions $end",
    ]
    for index, step in enumerate(steps):
        lines.append(f"#{index * 10}")
        lines.append("1!")
        lines.append("1c0")
        lines.append("1d0")
        lines.append(("1" if step["i_Rd_En"] == "1" else "0") + "c1")
        lines.append(("1" if step["i_Rst"] == "1" else "0") + "c2")
        lines.append(("1" if step["i_Rst"] == "1" else "0") + "d1")
        lines.append(("1" if step["i_Track"] == "1" else "0") + "c3")
        lines.append("b" + step["i_Wr_Data"] + " c4")
        lines.append(("1" if step["i_Wr_En"] == "1" else "0") + "c5")
        if index + 1 < len(steps):
            lines.append(f"#{index * 10 + 5}")
            lines.append("0c0")
            lines.append("0d0")
    return "\n".join(lines) + "\n"


def test_parse_yw_overflow_fixture():
    cex = parse_yw(YW_OVERFLOW)
    assert len(cex.steps) == 7
    assert cex.clocks == ["i_Clk"]
    assert "i_Clk" not in cex.input_names()
    for cycle, expect in zip(cex.steps, _EXPECT):
        for name, bits in expect.items():
            assert cycle.values[name] == bits
    assert cex.top == "formal"
    assert cex.period_ns == 10


def test_yw_bits_packing():
    text = json.dumps({
        "format": "Yosys Witness Trace",
        "clocks": [],
        "signals": [
            {"path": ["\\a"], "width": 1},
            {"path": ["\\b"], "width": 2},
        ],
        "steps": [{"bits": "101"}],
    })
    cex = parse_yw(text)
    assert cex.steps[0].values["a"] == "1"
    assert cex.steps[0].values["b"] == "10"


def test_parse_sby_log_failed_assertion():
    info = parse_sby_log(SBY_SNIPPET)
    assert info["status"] == "FAIL"
    assert info["failed_assert"] == "a_ovf_set"
    assert info["fail_step"] == 6
    assert any(path.endswith("trace.vcd") for path in info["traces"])


def test_parse_vcd_matches_yw_on_fixture():
    yw = parse_yw(YW_OVERFLOW)
    vcd = parse_vcd(_minimal_vcd(_EXPECT))
    assert len(vcd.steps) == len(yw.steps)
    assert vcd.period_ns == 10
    assert "i_Clk" in vcd.clocks
    assert "i_Clk" not in vcd.input_names()
    for got, exp in zip(vcd.steps, yw.steps):
        for name in yw.input_names():
            assert got.values[name] == exp.values[name]
        assert got.values["i_Clk"] == exp.values["i_Clk"]


def test_find_cex_prefers_yw(tmp_path: Path):
    engine = tmp_path / "engine_0"
    engine.mkdir()
    yw = engine / "trace.yw"
    vcd = engine / "trace.vcd"
    yw.write_text("{}\n", encoding="utf-8")
    vcd.write_text("$enddefinitions $end\n", encoding="utf-8")
    assert find_cex(tmp_path) == yw


def test_consequent_expect_ovf():
    body = "always (i_Rst = '0' and i_Wr_En = '1' and full = '1') -> next (ovf = '1')"
    assert consequent_expect(body) == ("ovf", "1")


def test_export_script_contains_expect(tmp_path: Path):
    cex = parse_yw(YW_OVERFLOW)
    cex.fail_step = 6
    cex.failed_assert = "a_ovf_set"
    result = export_sim(cex, tmp_path, formal_text=FORMAL_LINES)
    text = result.script.read_text(encoding="utf-8")
    assert "flow cex" in text
    for index in range(7):
        assert f"step c{index}" in text
    assert "cmd rst set" in text
    assert "cmd wr_en set" in text
    # Expect lands after the failing cycle's stimulus.
    tail = text.split("step c6", 1)[1]
    assert "cmd ovf expect 1 1" in tail
    flows = parse_script(text)
    assert flows[0][0] == "cex"
    assert len(flows) == 1


def test_export_bench_is_vhdl2008(tmp_path: Path):
    cex = parse_yw(YW_OVERFLOW)
    cex.fail_step = 6
    cex.failed_assert = "a_ovf_set"
    result = export_sim(cex, tmp_path, formal_text=FORMAL_LINES, dut_entity="byte_fifo")
    text = result.bench.read_text(encoding="utf-8")
    assert "tbf_init" in text
    assert "tbf_finish" in text
    assert "tbf_fail" in text or "tbf_check" in text
    assert "entity tb_byte_fifo_replay" in text
    assert "c_stim" in text
    assert "0 to 6" in text
    port = text.split("port map", 1)[1].split(");", 1)[0]
    assert "i_Track" not in port
    assert "i_Wr_En =>" in port


def test_parse_psl_asserts_byte_fifo():
    props = parse_psl_asserts(FORMAL_LINES)
    names = [item["name"] for item in props]
    assert "assume_init_reset" in names
    assert "a_ovf_set" in names
    kinds = {item["name"]: item["kind"] for item in props}
    assert kinds["assume_init_reset"] == "assume"
    assert kinds["a_ovf_set"] == "assert"
    assert kinds["c_full_ovf"] == "cover"
    ovf = next(item for item in props if item["name"] == "a_ovf_set")
    assert "ovf" in ovf["body"]
    assert not ovf["body"].endswith(";")


def _ns(**kwargs):
    import argparse

    base = dict(
        path=None,
        export_sim=None,
        out=None,
        format="human",
        run_sby=False,
        depth=None,
        timeout=120,
        formal_vhd=None,
        dut_entity=None,
        dut_files=None,
        sby_runner=None,
        log_text=None,
    )
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_run_sby_fail_exports_with_fake_runner(tmp_path: Path, capsys):
    sby = tmp_path / "fifo.sby"
    sby.write_text("[tasks]\nbug\n[options]\nmode bmc\ndepth 8\n", encoding="utf-8")
    props = tmp_path / "formal.vhd"
    props.write_text(FORMAL_LINES, encoding="utf-8")
    log = "failed assertion byte_fifo_formal.a_ovf_set at  step 6\nSBY DONE (FAIL, rc=2)\n"

    def runner(cmd, cwd):
        assert cmd[1:4] == ["-f", "--yosys", "yosys -m ghdl"]
        assert cmd[-1] == "fifo.sby"
        assert Path(cwd) == tmp_path
        work = Path(cwd) / "fifo_bug"
        engine = work / "engine_0"
        engine.mkdir(parents=True, exist_ok=True)
        (engine / "trace.yw").write_text(YW_OVERFLOW, encoding="utf-8")
        (work / "status").write_text("FAIL\n", encoding="utf-8")
        (work / "logfile.txt").write_text(log, encoding="utf-8")
        return 2, log

    outcome = run_sby(sby, depth=8, timeout_s=5, runner=runner)
    assert outcome["status"] == "FAIL"
    assert outcome["rc"] == 2
    assert outcome["failed_assert"] == "a_ovf_set"
    assert outcome["fail_step"] == 6
    assert outcome["depth"] == 8
    assert outcome["workdir"]
    assert any(item.endswith("trace.yw") for item in outcome["traces"])

    out = tmp_path / "cex-out"
    rc = cmd_formal(
        _ns(
            path=str(sby),
            out=str(out),
            formal_vhd=str(props),
            dut_entity="byte_fifo",
            sby_runner=runner,
            format="human",
        )
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert "formal: FAIL a_ovf_set at step 6" in captured.out
    script = out / "cex.script"
    assert script.is_file()
    assert "cmd ovf expect 1 1" in script.read_text(encoding="utf-8")
    assert sby.read_text(encoding="utf-8").startswith("[tasks]")


def test_run_sby_pass_no_export(tmp_path: Path, capsys):
    sby = tmp_path / "fifo.sby"
    sby.write_text("[tasks]\nbmc\n", encoding="utf-8")

    def runner(cmd, cwd):
        work = Path(cwd) / "fifo_bmc"
        work.mkdir()
        (work / "status").write_text("PASS\n", encoding="utf-8")
        return 0, "SBY engine_0 returned PASS\nSBY DONE (PASS)\n"

    out = tmp_path / "cex-out"
    rc = cmd_formal(_ns(path=str(sby), out=str(out), sby_runner=runner, format="llm"))
    captured = capsys.readouterr()
    assert rc == 0
    assert "formal: PASS" in captured.out
    assert len(captured.out.strip().splitlines()) <= 15
    assert not (out / "cex.script").exists()


def test_sby_missing_returns_2(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr("tbf.formal.find_sby_bin", lambda: None)
    sby = tmp_path / "missing.sby"
    sby.write_text("[tasks]\nbmc\n", encoding="utf-8")
    rc = cmd_formal(_ns(path=str(sby), out=str(tmp_path / "out"), timeout=1))
    err = capsys.readouterr().err
    assert rc == 2
    assert "sby not found" in err
