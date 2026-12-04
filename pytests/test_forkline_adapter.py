"""Forkline candidate adapter, CLI wiring, and plain-testbench cross-sim."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tbf.cli import main
from tbf.metamorphic import run_cross_sim_tb
from tbf_cosim.sims import (
    CANDIDATE_SIMS,
    FORKLINE_MISSING,
    REFERENCE_SIMS,
    ForklineSim,
    available_sims,
    get_sim,
)



def test_compile_and_run_argv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TBF_FORKLINE_STOP", "2ms")
    binary = tmp_path / "forkline"
    sim = ForklineSim(binary=str(binary))
    tbf_src = tmp_path / "tbf_pkg.vhd"
    tbf_src.write_text("package tbf_pkg is end;\n", encoding="utf-8")
    plain = tmp_path / "plain.vhd"
    plain.write_text("entity plain is end;\n", encoding="utf-8")
    work = tmp_path / "work"
    cmds = sim.compile(str(work), [str(tbf_src)], [str(plain)], "plain")
    assert cmds == [[str(binary), "check", "--top", "plain", str(plain)]]
    assert sim._libs == []
    assert not (work / "forkline-tbf").exists()
    run = sim.run_cmd(str(work), "plain", {"g_FIRST": 3})
    assert run == [
        str(binary),
        "sim",
        "--top",
        "plain",
        "--stop",
        "2ms",
        "-gg_FIRST=3",
        str(plain),
    ]

    bench = tmp_path / "tb.vhd"
    bench.write_text("  Library   TBF  ;\nentity tb is end;\n", encoding="utf-8")
    stale = tmp_path / "tbf_pkg.vhd"
    stale.write_text("package old is end;\n", encoding="utf-8")
    libbed = tmp_path / "libwork"
    sim.compile(str(libbed), [str(stale)], [str(bench)], "tb")
    staged = libbed / "forkline-tbf" / "tbf_pkg.vhd"
    assert staged.read_text(encoding="utf-8") == "package old is end;\n"
    stale.write_text("package fresh is end;\n", encoding="utf-8")
    cmds = sim.compile(str(libbed), [str(stale)], [str(bench)], "tb")
    dest = libbed / "forkline-tbf"
    assert staged.read_text(encoding="utf-8") == "package fresh is end;\n"
    assert cmds == [[str(binary), "check", "--top", "tb", "--lib", f"tbf={dest}", str(bench)]]
    run = sim.run_cmd(str(libbed), "tb", {"g_FIRST": 3})
    assert run[:6] == [str(binary), "sim", "--top", "tb", "--stop", "2ms"]
    assert "-gg_FIRST=3" in run
    assert run[-3:] == ["--lib", f"tbf={dest}", str(bench)]

    fresh = ForklineSim(binary=str(binary))
    both = fresh.commands(str(work), [str(tbf_src)], [str(plain)], "plain", {"g_FIRST": 3})
    assert both["compile"][0][1] == "check"
    assert both["run"][1] == "sim"
    assert "-gg_FIRST=3" in both["run"]


def test_candidate_is_not_a_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORKLINE", "/nonexistent")
    sim = get_sim("forkline")
    assert sim.available() is False
    assert "forkline" not in available_sims()
    assert CANDIDATE_SIMS == ("forkline",)
    assert "forkline" not in REFERENCE_SIMS
    # Even an executable forkline stays out of the invariant (sys.executable exists on every host;
    # /bin/true does not exist on Windows).
    monkeypatch.setenv("FORKLINE", sys.executable)
    assert get_sim("forkline").available() is True
    assert "forkline" not in available_sims()


def test_run_missing_binary_exits_2(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORKLINE", "/nonexistent")
    rc = main(["run", "tb_tbf_core", "--sim", "forkline"])
    assert rc == 2
    assert FORKLINE_MISSING in capsys.readouterr().err


def test_env_sims_json_marks_candidate(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["env", "sims", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["forkline"]["candidate"] is True
    assert "available" in data["forkline"] and "binary" in data["forkline"]
    for name in REFERENCE_SIMS:
        assert "candidate" not in data[name]


def _events(value: str, n: int = 6) -> str:
    lines = [
        f"TBF EVT t_ns={index * 10} src=lrm kind=sh_bv_sll_p3 val={value}"
        for index in range(n)
    ]
    lines.append("TBF RESULT PASS")
    return "\n".join(lines) + "\n"


def test_cross_sim_tb_pass_and_first_diff(tmp_path: Path) -> None:
    def same(_cmd: list[str]) -> tuple[int, str]:
        return 0, _events("10011000")

    passed = run_cross_sim_tb(
        tb="tb_tbf_core",
        sims=["nvc", "forkline"],
        workdir=tmp_path / "pass",
        runner=same,
    )
    assert passed.status == "PASS", passed.diffs

    def diverge(cmd: list[str]) -> tuple[int, str]:
        sim = cmd[cmd.index("--sim") + 1]
        value = "XXXXXXXX" if sim == "forkline" else "10011000"
        lines = []
        for index in range(6):
            val = value if index == 5 else "10011000"
            lines.append(f"TBF EVT t_ns={index * 10} src=lrm kind=sh_bv_sll_p3 val={val}")
        lines.append("TBF RESULT PASS")
        return 0, "\n".join(lines) + "\n"

    failed = run_cross_sim_tb(
        tb="tb_tbf_core",
        sims=["nvc", "forkline"],
        workdir=tmp_path / "fail",
        runner=diverge,
    )
    assert failed.status == "FAIL"
    assert failed.diffs
    first = failed.diffs[0]
    assert "event[5]" in first
    assert "sh_bv_sll_p3" in first
    assert "XXXXXXXX" in first


def _forkline_ready() -> bool:
    return get_sim("forkline").available()


@pytest.mark.skipif(not _forkline_ready(), reason=FORKLINE_MISSING)
def test_live_run_tb_tbf_core(tmp_path: Path) -> None:
    rc = main(["run", "tb_tbf_core", "--sim", "forkline", "--workdir", str(tmp_path / "core")])
    assert rc == 0


@pytest.mark.skipif(not _forkline_ready(), reason=FORKLINE_MISSING)
def test_live_plain_cross_sim(tmp_path: Path) -> None:
    if "nvc" not in available_sims():
        pytest.skip("nvc is not available")
    rc = main([
        "verify",
        "metamorphic",
        "--law",
        "cross-sim",
        "--tb",
        "tb_tbf_core",
        "--sims",
        "nvc,forkline",
        "--workdir",
        str(tmp_path / "xs"),
    ])
    assert rc == 0


def test_default_stop_is_a_long_ceiling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tbf_cosim.sims import FORKLINE_DEFAULT_STOP

    monkeypatch.delenv("TBF_FORKLINE_STOP", raising=False)
    assert ForklineSim(binary=str(tmp_path / "forkline")).stop == FORKLINE_DEFAULT_STOP == "3600sec"
    monkeypatch.setenv("TBF_FORKLINE_STOP", "")
    assert ForklineSim(binary=str(tmp_path / "forkline")).stop == FORKLINE_DEFAULT_STOP
    monkeypatch.setenv("TBF_FORKLINE_STOP", "5ms")
    assert ForklineSim(binary=str(tmp_path / "forkline")).stop == "5ms"


def test_time_bench_passes_with_default_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    """tb_tbf_time waits 2148 ms; the old 1 ms default made forkline stop early (FAIL)."""
    import os
    import subprocess
    import sys

    sim = ForklineSim()
    if not sim.available():
        pytest.skip("forkline not installed")
    root = Path(__file__).resolve().parent.parent
    monkeypatch.delenv("TBF_FORKLINE_STOP", raising=False)
    env = dict(os.environ, PYTHONPATH=str(root / "py"))
    env.pop("TBF_FORKLINE_STOP", None)
    import tempfile

    with tempfile.TemporaryDirectory() as wd:
        proc = subprocess.run(
            [sys.executable, "-m", "tbf", "run", "tb_tbf_time", "--sim", "forkline", "--workdir", wd],
            cwd=root, env=env, capture_output=True, text=True, timeout=300,
        )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "RESULT=PASS" in proc.stdout


def test_stage_prunes_stale_hal_body_and_isolates_workdirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = tmp_path / "forkline"
    sim = ForklineSim(binary=str(binary))
    hal_port = tmp_path / "tbf_hal_portable_body.vhd"
    hal_nvc = tmp_path / "tbf_hal_nvc_body.vhd"
    hal_port.write_text("package body tbf_hal_pkg is end;\n", encoding="utf-8")
    hal_nvc.write_text("package body tbf_hal_pkg is end;\n", encoding="utf-8")
    bench = tmp_path / "tb.vhd"
    bench.write_text("library tbf;\nentity tb is end;\n", encoding="utf-8")

    wd1 = tmp_path / "wd1"
    wd2 = tmp_path / "wd2"
    sim.stage_sources(str(wd1), [str(hal_port)], [str(bench)])
    assert (wd1 / "forkline-tbf" / "tbf_hal_portable_body.vhd").is_file()
    # Switching HAL body in same workdir must prune the old HAL file!
    sim.stage_sources(str(wd1), [str(hal_nvc)], [str(bench)])
    assert not (wd1 / "forkline-tbf" / "tbf_hal_portable_body.vhd").exists()
    assert (wd1 / "forkline-tbf" / "tbf_hal_nvc_body.vhd").is_file()

    # Concurrent / multi-seed workdirs keep independent --lib paths.
    sim.stage_sources(str(wd2), [str(hal_port)], [str(bench)])
    run1 = sim.run_cmd(str(wd1), "tb")
    run2 = sim.run_cmd(str(wd2), "tb")
    assert f"tbf={wd1 / 'forkline-tbf'}" in run1
    assert f"tbf={wd2 / 'forkline-tbf'}" in run2

    monkeypatch.setenv("TBF_FORKLINE_SKIP_CHECK", "1")
    assert sim.compile(str(wd1), [str(hal_nvc)], [str(bench)], "tb") == []


def test_forkline_native_cmd_builders_and_json_parse(tmp_path: Path) -> None:
    from tbf.forkline_native import (
        build_fault_cmd,
        build_fuzz_cmd,
        build_mutate_cmd,
        build_why_cmd,
        parse_json_output,
        run_forkline_why,
    )

    binary = tmp_path / "forkline"
    sim = ForklineSim(binary=str(binary))
    tb = tmp_path / "tb_demo.vhd"
    tb.write_text("library tbf;\nentity tb_demo is end;\n", encoding="utf-8")

    why_cmd = build_why_cmd(
        sim,
        "tb_demo",
        tmp_path / "why",
        [str(tb)],
        stop="50us",
        scope=".tb_demo.u_dut",
        max_trials=32,
        accel="off",
    )
    assert why_cmd[:4] == [str(binary), "why", "--top", "tb_demo"]
    assert "--json" in why_cmd and "--max-trials" in why_cmd
    assert any(arg.startswith("tbf=") for arg in why_cmd)

    fuzz_cmd = build_fuzz_cmd(
        sim, "dut", tmp_path / "fuzz", [str(tb)], budget="2s", xguard=True, accel="off"
    )
    assert fuzz_cmd[:4] == [str(binary), "fuzz", "--top", "dut"]
    assert "--xguard" in fuzz_cmd and "--json" in fuzz_cmd

    mut_cmd = build_mutate_cmd(
        sim, "tb_demo", tmp_path / "mut", [str(tb)], dut="dut", elim_equiv="z3", accel="off"
    )
    assert mut_cmd[:4] == [str(binary), "mutate", "--top", "tb_demo"]
    assert "--elim-equiv" in mut_cmd and "z3" in mut_cmd

    flt_cmd = build_fault_cmd(
        sim, "tb_demo", tmp_path / "flt", [str(tb)], model="sa0", coi_prune=True, accel="off"
    )
    assert flt_cmd[:4] == [str(binary), "fault", "--top", "tb_demo"]
    assert "--coi-prune" in flt_cmd and "--json" in flt_cmd

    assert parse_json_output('TBF BANNER\n{"proven": true, "trials": 4}\n') == {
        "proven": True,
        "trials": 4,
    }

    def fake_runner(argv: list[str], wd: Path) -> tuple[int, str, str]:
        return 0, '{"root_cause": "dut.vhd:42"}\n', ""

    res = run_forkline_why(
        "tb_demo",
        tmp_path / "why_run",
        src=[str(tb)],
        binary=str(binary),
        runner=fake_runner,
        accel="off",
    )
    assert res.ok and res.payload == {"root_cause": "dut.vhd:42"}


def test_session_defaults_to_file_mode_on_forkline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tbf_cosim.registry import Registry
    from tbf_cosim.session import Session

    monkeypatch.delenv("TBF_COSIM_MODE", raising=False)
    sim = ForklineSim(binary=str(tmp_path / "forkline"))
    sess = Session(sim, str(tmp_path / "wd"), "tb", [], Registry(), tbf_sources=[])
    assert sess.mode == "file"

    # Explicit env override is still honored.
    monkeypatch.setenv("TBF_COSIM_MODE", "fifo")
    sess_env = Session(sim, str(tmp_path / "wd2"), "tb", [], Registry(), tbf_sources=[])
    assert sess_env.mode == "auto"


@pytest.mark.skipif(not _forkline_ready(), reason=FORKLINE_MISSING)
def test_live_cosim_tb_tbf_py_basic(tmp_path: Path) -> None:
    rc = main(["run", "tb_tbf_py_basic", "--sim", "forkline", "--workdir", str(tmp_path / "py_basic")])
    assert rc == 0
