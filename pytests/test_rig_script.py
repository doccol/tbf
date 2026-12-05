"""Warm rig script: 30 flows, guard trip, and a state leak that fails only warm."""

from __future__ import annotations

from tbf_cosim.sims import repo_root, tbf_lib_dir
import os
import re
import subprocess
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf, sim_params

REPO = repo_root()
EX = tbf_lib_dir() / "examples"
RUN = tbf_lib_dir() / "run.sh"

# Questa prefixes each transcript line with "# "; GHDL, NVC, and fork do not.
FLOW_RE = re.compile(r"^(?:# )?TBF FLOW (\S+) RESULT=(\S+) fails=(\d+) t_start_ns=(\d+) t_end_ns=(\d+)$", re.M)
EVT_RE = re.compile(r"^(?:# )?TBF EVT t_ns=(\d+) src=(\S+) kind=(\S+) val=(-?\d+)$", re.M)
FAIL_RE = re.compile(r"TBF FAIL")


def _run(sim: str, script: Path, leak: int, workdir: Path) -> subprocess.CompletedProcess[str]:
    """Run tb_tbf_rig through the tbf CLI (portable: no bash, works on Windows)."""
    workdir.mkdir(parents=True, exist_ok=True)
    return run_tbf([
        "run", "tb_tbf_rig", "--sim", sim, "--workdir", str(workdir),
        "-g", f"g_SCRIPT={script.resolve().as_posix()}", "-g", f"g_LEAK={leak}",
    ])


def _out(proc: subprocess.CompletedProcess[str]) -> str:
    return proc.stdout + proc.stderr


def _workdir_reason(workdir: Path) -> str:
    """Extra context when a tbf run returns 2 with almost no stdout."""
    parts: list[str] = []
    summary = workdir / "tbf_summary.json"
    if summary.is_file():
        parts.append(summary.read_text(encoding="utf-8"))
    for name in ("transcript.log", "nvc.log", "stdout.log"):
        path = workdir / name
        if path.is_file():
            parts.append(path.read_text(encoding="utf-8")[-2000:])
    return "\n".join(parts)


@pytest.mark.parametrize("sim", sim_params())
def test_thirty_flows_warm_and_reset(sim: str, tmp_path: Path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    script = EX / "rig_demo.script"
    proc = _run(sim, script, 0, tmp_path / 'w')
    text = _out(proc)
    assert proc.returncode == 0, text
    flows = [m.group(1) for m in FLOW_RE.finditer(text)]
    assert flows == [f"f{i:02d}" for i in range(1, 31)], text
    assert all(m.group(2) == "PASS" and m.group(3) == "0" for m in FLOW_RE.finditer(text))
    # Event dump of the last flow is only that flow (RIG_RESET cleared the ring).
    tail = text.split("TBF FLOW f30 ")[1]
    evts = EVT_RE.findall(tail)
    assert evts, text
    assert [(s, k, v) for _, s, k, v in evts] == [("rig", "step", "1"), ("dev", "done", "2")]


@pytest.mark.parametrize("sim", sim_params())
def test_guard_third_flow_trips(sim: str, tmp_path: Path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    proc = _run(sim, EX / "rig_guard_fail.script", 0, tmp_path / "w")
    text = _out(proc)
    assert proc.returncode != 0, text
    assert "RESULT=PASS" in text.split("flow g3")[0] or "TBF FLOW g1 " in text
    assert "TBF FLOW g1 " in text and "TBF FLOW g2 " in text
    assert "TBF FLOW g3 " not in text
    assert "TBF FAIL tb_tbf_rig" in text
    assert "mon guard window:" in text
    assert "tripped at 135 ns" in text


@pytest.mark.parametrize("sim", sim_params())
def test_leak_fails_warm_passes_alone(sim: str, tmp_path: Path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    full = EX / "rig_leak.script"
    warm = _run(sim, full, 1, tmp_path / 'warm')
    wtext = _out(warm)
    assert warm.returncode != 0, wtext
    assert "TBF FLOW plant " in wtext and "RESULT=PASS" in wtext
    assert "TBF FLOW after " not in wtext
    body = full.read_text(encoding="utf-8")
    alone = tmp_path / "after.script"
    alone.write_text(body[body.index("flow after"):], encoding="utf-8")
    one = _run(sim, alone, 1, tmp_path / 'one')
    otext = _out(one)
    assert one.returncode == 0, otext + _workdir_reason(tmp_path / 'one')
    assert "TBF FLOW after " in otext and "RESULT=PASS" in otext


@pytest.mark.parametrize("sim", ["nvc", "ghdl", "questa"])
def test_if_pass_capture_fails_when_file_cannot_be_written(sim: str, tmp_path: Path):
    """Inside if pass|fail, a failed capture open must tbf_fail like the top-level command."""
    if not have(sim):
        pytest.skip(f"{sim} not available")
    missing = tmp_path / "no_such_dir" / "cap.txt"
    script = tmp_path / "cap.script"
    script.write_text(
        "flow s1\n"
        "disarm guard\n"
        "step a\n"
        "cmd dev work 1\n"
        "wait dev 500\n"
        "expect_seq \"rig.step, dev.done\" 500\n"
        "endflow\n"
        f"if pass capture {missing.as_posix()}\n"
        "quit\n",
        encoding="utf-8",
    )
    proc = _run(sim, script, 0, tmp_path / sim)
    text = _out(proc)
    assert proc.returncode != 0, text
    assert "cannot write capture file" in text, text


@pytest.mark.parametrize("sim", ["nvc", "ghdl", "questa"])
def test_if_pass_py_hook_requires_a_name(sim: str, tmp_path: Path):
    """Inside if pass|fail, py_hook without a name must tbf_fail like the top-level command."""
    if not have(sim):
        pytest.skip(f"{sim} not available")
    script = tmp_path / "hook.script"
    script.write_text(
        "flow s1\n"
        "disarm guard\n"
        "step a\n"
        "cmd dev work 1\n"
        "wait dev 500\n"
        "expect_seq \"rig.step, dev.done\" 500\n"
        "endflow\n"
        "if pass py_hook\n"
        "quit\n",
        encoding="utf-8",
    )
    proc = _run(sim, script, 0, tmp_path / sim)
    text = _out(proc)
    assert proc.returncode != 0, text
    assert "py_hook needs a name" in text, text
