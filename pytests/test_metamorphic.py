"""Unit tests for oracle-free metamorphic laws (mocked runners)."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import json
from pathlib import Path

import pytest

from _tbf_cli_util import require_files
from tbf.metamorphic import (
    ETH_REFCLK_FAST_PS,
    ETH_REFCLK_SLOW_PS,
    LAWS,
    PRIME_PHASE_PS,
    Observation,
    clock_skew_overlays,
    cmd_metamorphic,
    compare_observations,
    events_from_text,
    format_lines,
    judge_law,
    run_backpressure,
    run_clock_skew,
    run_cross_sim,
    run_dirty_reset,
    run_generic_sweep,
    stream_of,
)
from tbf.riggen import RiggenError, apply_clock_overrides, generate
from tbf_flow.flow import Flow
from tbf_flow.runner import Event

REPO = repo_root()
ETH_YAML = REPO / "projects" / "de10_eth" / "tbf" / "rig_eth.yaml"


def _evt(t, src, kind, val) -> str:
    return f"TBF EVT t_ns={t} src={src} kind={kind} val={val}"


def _flow(name, status="PASS", start=0, end=1000, events=()):
    lines = [
        f"TBF FLOW {name} RESULT={status} fails={0 if status == 'PASS' else 1} "
        f"t_start_ns={start} t_end_ns={end}"
    ]
    lines.extend(events)
    return "\n".join(lines) + "\n"


def _runner_by_workdir(outputs: dict[str, tuple[int, str]]):
    def runner(cmd: list[str]) -> tuple[int, str]:
        workdir = cmd[cmd.index("--workdir") + 1]
        for key, value in outputs.items():
            if key in workdir.replace("\\", "/"):
                return value
        raise AssertionError(f"no mock output for {workdir} cmd={cmd}")

    return runner


def _obs(name, kind, status, events, sim="nvc", flows=None):
    evs = [Event(*item) if not isinstance(item, Event) else item for item in events]
    return Observation(
        name=name,
        kind=kind,
        status=status,
        sim=sim,
        events=evs,
        stream=stream_of(evs),
        flow_status=flows or [("probe", status)],
    )


def test_laws_match_the_plan():
    assert LAWS == (
        "dirty-reset",
        "clock-skew",
        "backpressure",
        "generic-sweep",
        "cross-sim",
        "rtl-vs-synth",
    )


def test_events_from_text_and_stream_drops_time():
    text = _flow(
        "probe",
        events=(_evt(10, "ep", "byte", "1"), _evt(30, "ep", "byte", "2")),
    )
    evs = events_from_text(text)
    assert [(e.src, e.kind, e.val, e.t_ns) for e in evs] == [
        ("ep", "byte", "1", 10),
        ("ep", "byte", "2", 30),
    ]
    assert stream_of(evs) == [("ep", "byte", "1"), ("ep", "byte", "2")]


def test_data_stream_drops_pin_edges():
    from tbf.metamorphic import data_stream
    evs = [
        Event(0, "rig", "step", "1"),
        Event(0, "tx", "rise", "0"),
        Event(10, "hex10", "b15_rise", "65535"),
        Event(10, "key", "set", "3"),
        Event(20, "fifo", "out", "11"),
    ]
    assert data_stream(evs) == [("key", "set", "3"), ("fifo", "out", "11")]


def test_compare_observations_ignores_time_but_catches_value_and_status():
    left = _obs("U0", "cold", "PASS", [(10, "ep", "byte", "1"), (20, "ep", "byte", "2")])
    same = _obs("U1", "dirty-reset", "PASS", [(110, "ep", "byte", "1"), (240, "ep", "byte", "2")])
    assert compare_observations(left, same) == []

    mutated = _obs("U1", "dirty-reset", "PASS", [(110, "ep", "byte", "1"), (240, "ep", "byte", "99")])
    diffs = compare_observations(left, mutated)
    assert diffs, "fail-before: a value change must be reported"
    assert any("event[1]" in item for item in diffs)

    failed = _obs("U1", "dirty-reset", "FAIL", [(110, "ep", "byte", "1"), (240, "ep", "byte", "2")])
    failed.flow_status = [("probe", "FAIL")]
    diffs = compare_observations(left, failed)
    assert any("statuses" in item for item in diffs)


def test_judge_law_pass_fail_and_error():
    u0 = _obs("U0", "cold", "PASS", [(1, "a", "k", "1")])
    u1 = _obs("U1", "dirty-reset", "PASS", [(9, "a", "k", "1")])
    ok = judge_law(u0, [u1], "dirty-reset")
    assert ok.status == "PASS" and ok.diffs == []

    bad = _obs("U1", "dirty-reset", "PASS", [(9, "a", "k", "2")])
    killed = judge_law(u0, [bad], "dirty-reset")
    assert killed.status == "FAIL" and killed.diffs

    err = _obs("U1", "dirty-reset", "ERROR", [])
    broken = judge_law(u0, [err], "dirty-reset")
    assert broken.status == "ERROR"

    fail_base = _obs("U0", "cold", "FAIL", [(1, "a", "k", "1")])
    assert judge_law(fail_base, [u1], "dirty-reset").status == "ERROR"


def test_clock_skew_overlays_use_full_period_not_half_period():
    # Handwritten tb_de10_eth_top uses half-periods 9998/10002 ps.
    # period_ps is the full period of a 20 ns clock.
    named = dict(clock_skew_overlays("eth_refclk", period_ps=20_000, ppm=200, phase_ps=PRIME_PHASE_PS))
    assert named["plus-200ppm"]["eth_refclk"]["period_ps"] == ETH_REFCLK_FAST_PS == 19996
    assert named["minus-200ppm"]["eth_refclk"]["period_ps"] == ETH_REFCLK_SLOW_PS == 20004
    assert named["phase-7001ps"]["eth_refclk"]["phase_ps"] == 7001
    assert 7001 > 1 and all(7001 % n for n in range(2, int(7001**0.5) + 1))


def test_generate_eth_clock_overlays(tmp_path: Path):
    require_files(ETH_YAML)
    nominal = generate(ETH_YAML)
    assert "tbf_clk_gen(eth_refclk, 20000 ps)" in nominal
    fast = generate(ETH_YAML, clocks={"eth_refclk": {"period_ps": ETH_REFCLK_FAST_PS}})
    slow = generate(ETH_YAML, clocks={"eth_refclk": {"period_ps": ETH_REFCLK_SLOW_PS}})
    phase = generate(ETH_YAML, clocks={"eth_refclk": {"phase_ps": PRIME_PHASE_PS}})
    assert "tbf_clk_gen(eth_refclk, 19996 ps)" in fast
    assert "tbf_clk_gen(eth_refclk, 20004 ps)" in slow
    assert "wait for 7001 ps;" in phase
    assert "tbf_clk_gen(eth_refclk, 20000 ps)" in phase
    # clk50 stays 20 ns / 20000 ps
    assert "tbf_clk_gen(clk50, 20000 ps)" in fast
    with pytest.raises(RiggenError, match="not in the rig"):
        apply_clock_overrides({"clocks": {"clk": {"period_ns": 20}}}, {"missing": {"ppm": 200}})


def test_dirty_reset_pass_and_kill(tmp_path: Path):
    probe = [Flow(name="loopback", ops=[], steps=[])]
    history = [Flow(name="no_peer_error_passive", ops=[], steps=[])]
    probe_events = (_evt(10, "hex", "val", "0x100"), _evt(20, "led", "ok", "1"))
    hist = _evt(5, "led", "errp", "1")

    def outputs(match_probe: bool):
        u0 = _flow("loopback", events=probe_events)
        if match_probe:
            u1 = _flow("no_peer_error_passive", events=(hist,)) + _flow(
                "loopback", start=1000, end=2000,
                events=(_evt(1010, "hex", "val", "0x100"), _evt(1020, "led", "ok", "1")),
            )
        else:
            # Sticky leak: probe after the dirty prefix keeps error-passive.
            u1 = _flow("no_peer_error_passive", events=(hist,)) + _flow(
                "loopback", status="FAIL", start=1000, end=2000,
                events=(_evt(1010, "hex", "val", "0x100"), _evt(1020, "led", "errp", "1")),
            )
        return {"/U0/": (0, u0), "\\U0\\": (0, u0), "/U1/": (0, u1), "\\U1\\": (0, u1)}

    ok = run_dirty_reset(
        probe_flows=probe,
        history_flows=history,
        tb="tb_de10_can_rig",
        sim="nvc",
        workdir=tmp_path / "pass",
        runner=_runner_by_workdir(outputs(True)),
        probe_names=["loopback"],
    )
    assert ok.status == "PASS", (ok.diffs, ok.notes)
    assert ok.universes[0].stream == ok.universes[1].stream
    assert ok.universes[1].kind == "dirty-reset"

    killed = run_dirty_reset(
        probe_flows=probe,
        history_flows=history,
        tb="tb_de10_can_rig",
        sim="nvc",
        workdir=tmp_path / "kill",
        runner=_runner_by_workdir(outputs(False)),
        probe_names=["loopback"],
    )
    assert killed.status == "FAIL", "fail-before: a sticky reset leak must break dirty-reset"
    assert killed.diffs


def test_clock_skew_pass_and_kill(tmp_path: Path):
    yaml_path = tmp_path / "rig.yaml"
    yaml_path.write_text(
        "\n".join(
            [
                "rig: tb_skew",
                "dut:",
                "  entity: skew_dut",
                "  files: []",
                "clocks:",
                "  clk:",
                "    period_ns: 20",
                "map:",
                "  clk: clk",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    # Empty files: would not elaborate a real DUT; the runner is mocked.
    # generate() still needs a VHDL entity file existing? sources() may list nothing.
    # generate() parses dut files via parse_entity - empty files list might fail.
    # Write a stub entity so generate() can parse ports.
    dut = tmp_path / "skew_dut.vhd"
    dut.write_text(
        "entity skew_dut is\n  port (clk : in std_logic);\nend entity;\n",
        encoding="utf-8",
    )
    yaml_path.write_text(
        "\n".join(
            [
                "rig: tb_skew",
                "dut:",
                "  entity: skew_dut",
                f"  files: [{dut.as_posix()!s}]",
                "clocks:",
                "  clk:",
                "    period_ns: 20",
                "map:",
                "  clk: clk",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    flows = [Flow(name="echo", ops=[], steps=[])]
    stream = (_evt(10, "phy", "byte", "A"), _evt(40, "phy", "byte", "B"))

    def pass_runner(cmd):
        return 0, _flow("echo", events=stream)

    def kill_runner(cmd):
        workdir = cmd[cmd.index("--workdir") + 1].replace("\\", "/")
        if workdir.endswith("/U0") or "/U0/" in workdir:
            return 0, _flow("echo", events=stream)
        # Phase/ppm mutant drops a byte.
        return 0, _flow("echo", events=(_evt(10, "phy", "byte", "A"),))

    ok = run_clock_skew(
        flows=flows,
        yaml_path=yaml_path,
        tb="tb_skew",
        sim="nvc",
        workdir=tmp_path / "pass",
        clock="clk",
        period_ps=20_000,
        runner=pass_runner,
        dut_src=[],
    )
    assert ok.status == "PASS", (ok.diffs, ok.notes)
    assert len(ok.universes) == 4  # nominal + 3 perturbations
    kinds = [obs.kind for obs in ok.universes]
    assert kinds[0] == "nominal"
    assert "plus-200ppm" in kinds and "minus-200ppm" in kinds and "phase-7001ps" in kinds
    vhd = (tmp_path / "pass" / "U1" / "tb_skew.vhd").read_text(encoding="utf-8")
    assert "19996 ps" in vhd

    killed = run_clock_skew(
        flows=flows,
        yaml_path=yaml_path,
        tb="tb_skew",
        sim="nvc",
        workdir=tmp_path / "kill",
        clock="clk",
        period_ps=20_000,
        runner=kill_runner,
        dut_src=[],
    )
    assert killed.status == "FAIL", "fail-before: a CDC/phase bug must break clock-skew"
    assert killed.diffs


def test_backpressure_and_generic_sweep_and_cross_sim(tmp_path: Path):
    quiet = [Flow(name="stream", ops=[], steps=[])]
    stalled = [Flow(name="stream", ops=[], steps=[])]
    stream = (_evt(1, "fifo", "out", "11"), _evt(2, "fifo", "out", "22"), _evt(3, "fifo", "out", "33"))
    stalled_same = (_evt(10, "fifo", "out", "11"), _evt(50, "fifo", "out", "22"), _evt(90, "fifo", "out", "33"))
    stalled_drop = (_evt(10, "fifo", "out", "11"), _evt(90, "fifo", "out", "33"))

    def runner_ok(cmd):
        workdir = cmd[cmd.index("--workdir") + 1].replace("\\", "/")
        ev = stream if "/U0/" in workdir or workdir.endswith("/U0") else stalled_same
        return 0, _flow("stream", events=ev)

    def runner_kill(cmd):
        workdir = cmd[cmd.index("--workdir") + 1].replace("\\", "/")
        ev = stream if "/U0/" in workdir or workdir.endswith("/U0") else stalled_drop
        return 0, _flow("stream", events=ev)

    ok = run_backpressure(
        quiet_flows=quiet,
        stalled_flows=stalled,
        tb="tb_fifo",
        sim="nvc",
        workdir=tmp_path / "bp-pass",
        runner=runner_ok,
    )
    assert ok.status == "PASS", ok.diffs
    killed = run_backpressure(
        quiet_flows=quiet,
        stalled_flows=stalled,
        tb="tb_fifo",
        sim="nvc",
        workdir=tmp_path / "bp-kill",
        runner=runner_kill,
    )
    assert killed.status == "FAIL" and killed.diffs

    ok_g = run_generic_sweep(
        flows=quiet,
        tb="tb_fifo",
        sim="nvc",
        workdir=tmp_path / "gs-pass",
        small={"g_DEPTH": "4"},
        large={"g_DEPTH": "64"},
        runner=runner_ok,
    )
    assert ok_g.status == "PASS", ok_g.diffs
    killed_g = run_generic_sweep(
        flows=quiet,
        tb="tb_fifo",
        sim="nvc",
        workdir=tmp_path / "gs-kill",
        small={"g_DEPTH": "4"},
        large={"g_DEPTH": "64"},
        runner=runner_kill,
    )
    assert killed_g.status == "FAIL" and killed_g.diffs

    def runner_sim(cmd):
        sim = cmd[cmd.index("--sim") + 1]
        ev = stream if sim != "questa" else stalled_drop
        return 0, _flow("stream", events=ev)

    def runner_same(cmd):
        return 0, _flow("stream", events=stream)

    ok_x = run_cross_sim(
        flows=quiet,
        tb="tb_fifo",
        sims=["nvc", "ghdl"],
        workdir=tmp_path / "xs-pass",
        runner=runner_same,
    )
    assert ok_x.status == "PASS", ok_x.diffs
    killed_x = run_cross_sim(
        flows=quiet,
        tb="tb_fifo",
        sims=["nvc", "questa"],
        workdir=tmp_path / "xs-kill",
        runner=runner_sim,
    )
    assert killed_x.status == "FAIL", "fail-before: a sim-divergent stream must break cross-sim"
    assert killed_x.diffs


def test_cmd_requires_law_and_emits_format(tmp_path: Path, capsys, monkeypatch):
    from tbf.cli import main

    rc = main(["verify", "metamorphic", "tb_x"])
    err = capsys.readouterr().err
    assert rc == 2
    assert "law" in err.lower() or "required" in err.lower()

    # Format: build a result through the Python API and check llm <= 15 lines.
    u0 = _obs("U0", "cold", "PASS", [(1, "a", "k", "1")])
    u1 = _obs("U1", "dirty-reset", "PASS", [(8, "a", "k", "1")])
    result = judge_law(u0, [u1], "dirty-reset")
    lines = format_lines(result)
    assert lines[0].startswith("tbf: metamorphic law=dirty-reset status=PASS")
    assert len(lines) <= 15
    data = result.to_dict()
    assert data["status"] == "PASS" and data["law"] == "dirty-reset"


def test_cli_format_flag_parses():
    from tbf.cli import build_parser

    args = build_parser().parse_args(
        ["verify", "metamorphic", "tb_x", "--law", "dirty-reset", "--format", "json"]
    )
    assert args.format == "json" and args.law == "dirty-reset" and args.sim is None


def test_cmd_usage_errors(capsys):
    from argparse import Namespace

    rc = cmd_metamorphic(Namespace(law=None, tb="tb_x", generic=[], format="human"))
    assert rc == 2
    assert "law" in capsys.readouterr().err

    rc = cmd_metamorphic(
        Namespace(
            law="nope",
            tb="tb_x",
            generic=[],
            format="human",
            sim="nvc",
            rig=None,
            flows=None,
            flow=[],
            history=[],
            src=[],
            workdir=None,
            out=None,
        )
    )
    assert rc == 2
    assert "unknown law" in capsys.readouterr().err
