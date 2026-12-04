"""L3 checkpoint HAL + fork-worker gate on the real de10_can rig."""

from __future__ import annotations

from tbf_cosim.sims import tbf_lib_dir
import os
import sys
import time
from pathlib import Path

import pytest

from tbf.ckpt import parse_flow_verdicts, pass_fds_from_env, run_forkserver, tbf_run_cmd
from tbf.riggen import generate, sources
from tbf_cosim.sims import probe_tbf_abi
from tbf_flow.runner import run_flows
from tbf_flow.script import compile_flows

from _tbf_cli_util import REPO, have, sim_home

PROJ = REPO / "projects" / "de10_can" / "tbf"
YAML = PROJ / "rig_can.yaml"
sys.path.insert(0, str(PROJ))
import can_flows  # noqa: E402

GOOD = ["loopback", "glitch_ignored", "echo", "no_peer_error_passive"]
_FORK_RAW = (os.environ.get("TBF_FORK_ABI_NVC") or os.environ.get("TBF_FORK_NVC") or "").strip()
FORK_ABI = Path(_FORK_RAW) if _FORK_RAW else Path()


def test_pass_fds_from_env_reads_ckpt_pipe_numbers():
    assert pass_fds_from_env({}) == ()
    assert pass_fds_from_env({"TBF_CKPT_IN": "7", "TBF_CKPT_OUT": "8"}) == (7, 8)
    assert pass_fds_from_env({"TBF_CKPT_IN": "not-a-fd"}) == ()


def test_parse_flow_verdicts():
    text = (
        "TBF FLOW loopback RESULT=PASS fails=0 t_start_ns=1 t_end_ns=2\n"
        "TBF FLOW echo RESULT=FAIL fails=1 t_start_ns=3 t_end_ns=4\n"
    )
    assert parse_flow_verdicts(text) == {"loopback": "PASS", "echo": "FAIL"}


def _fork_abi_available() -> bool:
    return (
        FORK_ABI.is_file()
        and os.access(FORK_ABI, os.X_OK)
        and probe_tbf_abi(str(FORK_ABI))
    )


def _caps(binary: Path) -> int:
    import subprocess

    proc = subprocess.run(
        [str(binary), "--tbf-abi"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    for line in (proc.stdout + proc.stderr).splitlines():
        if line.startswith("tbf_abi_caps="):
            return int(line.split("=", 1)[1].split()[0], 0)
    return 0


def _env_with_fork() -> dict[str, str]:
    env = dict(os.environ)
    if not env.get("HOME"):
        env["HOME"] = sim_home()
    env["PYTHONPATH"] = str(tbf_lib_dir() / "py")
    env["TBF_FORK_NVC"] = str(FORK_ABI)
    env["TBF_ACCEL"] = "on"
    return env


@pytest.mark.parametrize("sim", ["ghdl", "nvc"])
def test_portable_checkpoint_is_noop_on_tb_tbf_hal(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    from _tbf_cli_util import run_summary

    data = run_summary(sim, "tb_tbf_hal", tmp_path / sim)
    assert data.get("error") in (None, "", "PASS") or "PASS" in data.get("_output", "")
    out = data["_output"]
    assert "checkpoint" not in out.lower() or "FAIL" not in out
    # tb_tbf_hal now calls tbf_hal_checkpoint("noop"); portable returns 0.
    assert data["_returncode"] == 0 or "tbf: PASS" in out or data.get("totals")


def test_de10_can_checkpoint_matches_sequential_and_has_no_leaks(tmp_path, capsys):
    if not _fork_abi_available():
        pytest.skip("fork NVC with --tbf-abi is not available")
    caps = _caps(FORK_ABI)
    if (caps & 0x8) == 0:
        pytest.skip(f"CAP_CKPT not set (caps=0x{caps:x})")

    env = _env_with_fork()
    # so run_flows / tbf CLI see the ABI binary
    os.environ["TBF_FORK_NVC"] = str(FORK_ABI)
    os.environ["TBF_ACCEL"] = "on"

    vhd = tmp_path / "tb_de10_can_rig.vhd"
    vhd.write_text(generate(YAML), encoding="utf-8")
    src = sources(YAML) + [str(vhd)]
    generics = {"g_DEBOUNCE": "10"}
    flows = can_flows.make_flows(10)
    good = [flows[n] for n in GOOD]

    seq_dir = tmp_path / "sequential"
    t0 = time.perf_counter()
    seq = run_flows(
        good,
        "tb_de10_can_rig",
        "fork",
        seq_dir,
        generics=generics,
        profile="ckpt-seq",
        src=src,
    )
    seq_s = time.perf_counter() - t0
    seq_verdicts = {r.name: r.status for r in seq}
    assert [r.status for r in seq] == ["PASS"] * len(GOOD), [
        (r.name, r.status, r.fail_line) for r in seq
    ]

    flow_dir = tmp_path / "ckpt_flows"
    flow_dir.mkdir()
    for i, name in enumerate(GOOD):
        (flow_dir / f"flow-{i}.script").write_text(
            compile_flows([flows[name]]), encoding="utf-8"
        )
    boot = tmp_path / "boot.script"
    boot.write_text(f"checkpoint post-boot {flow_dir.resolve()}\n", encoding="utf-8")

    ckpt_wd = tmp_path / "ckpt-run"
    ckpt_wd.mkdir()
    outdir = tmp_path / "ckpt-out"
    cmd = tbf_run_cmd(
        "tb_de10_can_rig",
        "fork",
        ckpt_wd,
        src=src,
        generics={**generics, "g_SCRIPT": str(boot.resolve())},
        accel="on",
    )
    t1 = time.perf_counter()
    result = run_forkserver(
        cmd,
        cwd=REPO,
        env=env,
        slots=list(range(len(GOOD))),
        outdir=outdir,
        jobs=len(GOOD),
        header_timeout=180.0,
        child_timeout=180.0,
    )
    ckpt_s = time.perf_counter() - t1

    assert result.leaks == [], result.leaks
    assert result.verdicts == seq_verdicts, (result.verdicts, seq_verdicts)
    assert all(status == "PASS" for status in result.verdicts.values())
    assert len(result.spawn_ns) == len(GOOD)
    assert result.parent_rc == 0
    # Measure and report. Gate is verdict parity + 0 LEAKs; speedup is recorded.
    speedup = seq_s / ckpt_s if ckpt_s > 0 else 0.0
    camp = result.wall_s
    camp_x = seq_s / camp if camp > 0 else 0.0
    print(
        f"de10_can checkpoint: sequential={seq_s:.3f}s "
        f"ckpt_total={ckpt_s:.3f}s (speedup={speedup:.2f}x) "
        f"campaign={camp:.3f}s (speedup={camp_x:.2f}x) "
        f"spawn_ns={result.spawn_ns}",
        flush=True,
    )
    # Persist numbers for L-PROGRESS / the merge report.
    (tmp_path / "ckpt-metrics.txt").write_text(
        f"sequential_s={seq_s:.6f}\n"
        f"ckpt_s={ckpt_s:.6f}\n"
        f"speedup={speedup:.3f}\n"
        f"spawn_ns={result.spawn_ns}\n"
        f"verdicts={result.verdicts}\n",
        encoding="utf-8",
    )
