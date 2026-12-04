"""Counterfactual what-if proofs. Runners are mocked; no simulator."""

from __future__ import annotations

import json
import os
from pathlib import Path

from tbf.whatif import (
    _argv_from_runner_cmd,
    counterfactual_section,
    format_trigger_line,
    hold_kind,
    inprocess_tbf_runner,
    run_whatif,
    suspects_from_cone,
)


def test_suspects_from_cone_unique_order():
    cone = {
        "signal": "q",
        "events": [
            {"signal": "en"},
            {"signal": "q"},
            {"signal": "spare"},
            {"signal": "en"},
            {"signal": ""},
            {"signal": 3},
        ],
    }
    assert suspects_from_cone(cone) == ["q", "en", "spare"]
    assert suspects_from_cone(cone, ["rst", "en"]) == ["q", "en", "spare", "rst"]


def test_hold_kind_maps_values():
    for value in (0, "0", "00", 'x"00"', "x\"00\"", "0x00"):
        assert hold_kind(value) == "sa0"
    for value in (1, "1", "FF", 'x"FF"', "x\"FF\"", "0xFF"):
        assert hold_kind(value) == "sa1"
    assert hold_kind("'0'") == "sa0"
    assert hold_kind("'1'") == "sa1"
    assert hold_kind("z") is None
    assert hold_kind(2) is None
    assert hold_kind(None) is None


def test_format_trigger_line():
    assert (
        format_trigger_line("en", "sa1", 40, True)
        == "PROVEN TRIGGER: forcing en=1 @40ns flips FAIL->PASS"
    )
    assert (
        format_trigger_line("q", "sa0", None, True)
        == "PROVEN TRIGGER: forcing q=0 @0ns flips FAIL->PASS"
    )
    assert format_trigger_line("en", "sa1", 40, False).startswith("NO TRIGGER")


def test_counterfactual_section_llm_shape():
    data = {
        "counterfactual": {
            "proven": True,
            "trigger": "en",
            "kind": "sa1",
            "fail_ns": 40,
            "line": format_trigger_line("en", "sa1", 40, True),
            "interventions": [{"signal": "en", "kind": "sa1", "verdict": "PASS", "wall_s": 0.0}],
            "mode": "elab-cache",
        }
    }
    section = counterfactual_section(data)
    assert section[0] == "counterfactual:"
    assert section[1].strip().startswith("PROVEN TRIGGER")
    assert "forcing en=1" in section[1]
    assert len(section) <= 4
    assert counterfactual_section({}) == []


def _cone_summary() -> dict:
    return {
        "schema_version": 2,
        "first_fail_ns": 40,
        "causal_cone": {
            "signal": "q",
            "depth": 1,
            "events": [
                {"signal": "q"},
                {"signal": "en"},
                {"signal": "spare"},
            ],
        },
    }


def _fault_runner(pass_en_sa1: bool):
    def runner(cmd):
        work = Path(cmd[cmd.index("--workdir") + 1])
        work.mkdir(parents=True, exist_ok=True)
        spec = json.loads(os.environ.get("TBF_FAULT_SPEC") or "{}")
        hit = pass_en_sa1 and spec.get("signal") == "en" and spec.get("kind") == "sa1"
        if hit:
            payload = {"totals": {"failures": 0}}
            (work / "tbf_summary.json").write_text(json.dumps(payload), encoding="utf-8")
            return 0, "tbf: PASS"
        payload = {"totals": {"failures": 1}}
        (work / "tbf_summary.json").write_text(json.dumps(payload), encoding="utf-8")
        return 1, "tbf: FAIL"

    return runner


def test_run_whatif_isolates_causal_signal(tmp_path):
    result = run_whatif(
        "tb_toy",
        "fork",
        tmp_path,
        summary=_cone_summary(),
        runner=_fault_runner(True),
    )
    assert result.proven is True
    assert result.trigger == "en"
    assert result.kind == "sa1"
    assert result.fail_ns == 40
    assert isinstance(result.wall_s, float)
    names = sorted(path.name for path in tmp_path.iterdir() if path.name.startswith("whatif_"))
    assert names == [
        "whatif_1_q_sa0",
        "whatif_2_q_sa1",
        "whatif_3_en_sa0",
        "whatif_4_en_sa1",
    ]
    saved = json.loads((tmp_path / "tbf_summary.json").read_text(encoding="utf-8"))
    assert saved["counterfactual"]["proven"] is True
    assert "forcing en=1" in saved["counterfactual"]["line"]
    assert saved["first_fail_ns"] == 40


def test_run_whatif_no_trigger(tmp_path):
    result = run_whatif(
        "tb_toy",
        "fork",
        tmp_path,
        summary=_cone_summary(),
        runner=_fault_runner(False),
    )
    assert result.proven is False
    assert result.line.startswith("NO TRIGGER")
    assert [item.signal for item in result.interventions] == [
        "q",
        "q",
        "en",
        "en",
        "spare",
        "spare",
    ]


def _shrink_runner(cmd: list[str]) -> tuple[int, str]:
    script = ""
    for part in cmd:
        if part.startswith("g_SCRIPT="):
            script = Path(part.split("=", 1)[1]).read_text(encoding="utf-8")
            break
    if "cmd hex10 expect" in script:
        return 1, "TBF FAIL hex10 expect timeout expected=0 mask=65535 actual=65535 @ 1000 ns\n"
    return 0, "TBF FLOW planted RESULT=PASS fails=0 t_start_ns=0 t_end_ns=20\n"


def test_export_shrink_with_fake_runner(tmp_path):
    # shrink.parse_script requires endflow; the failing body is the spec's script.
    script = "flow planted\nstep a\ncmd hex10 expect 0 65535 1000\nwait all 100000\nendflow\n"
    result = run_whatif(
        "tb_toy",
        "nvc",
        tmp_path,
        summary=_cone_summary(),
        runner=_fault_runner(True),
        script=script,
        shrink_runner=_shrink_runner,
    )
    assert result.shrink_script is not None
    text = result.shrink_script.read_text(encoding="utf-8")
    assert "cmd hex10 expect" in text
    assert (tmp_path / "shrunk.script").is_file()


def test_argv_from_runner_cmd_strips_python_m_tbf():
    assert _argv_from_runner_cmd(
        ["/usr/bin/python3", "-m", "tbf", "run", "tb", "--sim", "fork"]
    ) == ["run", "tb", "--sim", "fork"]
    assert _argv_from_runner_cmd(
        [r"C:\Python\python.exe", "-m", "tbf", "run", "tb"]
    ) == ["run", "tb"]
    assert _argv_from_runner_cmd(["run", "tb", "--sim", "nvc"]) == ["run", "tb", "--sim", "nvc"]
    assert _argv_from_runner_cmd(["wrapper", "run", "tb"]) == ["run", "tb"]


def test_inprocess_tbf_runner_calls_cli_main(monkeypatch):
    import sys

    seen: dict = {}

    def fake_main(argv):
        seen["argv"] = list(argv)
        print("hello from main")
        return 3

    monkeypatch.setattr("tbf.cli.main", fake_main)
    rc, text = inprocess_tbf_runner([sys.executable, "-m", "tbf", "run", "tb_x"])
    assert rc == 3
    assert seen["argv"] == ["run", "tb_x"]
    assert "hello from main" in text


def test_inprocess_tbf_runner_maps_system_exit(monkeypatch):
    import sys

    monkeypatch.setattr("tbf.cli.main", lambda argv: (_ for _ in ()).throw(SystemExit(7)))
    rc, _text = inprocess_tbf_runner([sys.executable, "-m", "tbf", "run", "tb_x"])
    assert rc == 7
