"""pytest wrapper probe: runs tbf testbenches on every simulator found,
collects tbf_summary.json, and checks results. Also runs the Python-in-the-loop
co-sim test with in-process NumPy handlers and the cross-simulator PRNG check.

Run: python3 -m pytest -q probes/pytest  (from the tbf directory)
"""
import json
import os
import shutil
import subprocess
import tempfile

import numpy as np
import pytest

from tbf_cosim import CosimServer

LIB = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ROOT = LIB
PROBES = os.path.join(LIB, "probes")
FORK = (os.environ.get("TBF_FORK_NVC") or os.environ.get("FORK_NVC") or "").strip()
SIMS = [s for s, ok in (("ghdl", shutil.which("ghdl")), ("nvc", shutil.which("nvc")),
                        ("fork", os.path.exists(FORK))) if ok]
CORE = [os.path.join(LIB, "src", "tbf_ctrl_pkg.vhd"), os.path.join(LIB, "src", "tbf_pkg.vhd")]


def build_and_run(sim, work, files, top, generics=(), timeout=120):
    """Analyse tbf core + files, elaborate and run. Returns CompletedProcess."""
    env = dict(os.environ)
    nvc = "nvc"
    if sim == "fork":
        nvc = FORK
        env["HOME"] = os.path.join(tempfile.gettempdir(), "tbfw-home")
        os.makedirs(env["HOME"], exist_ok=True)
    out = []

    def sh(cmd, check=True, t=timeout):
        p = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=t)
        out.append(p.stdout + p.stderr)
        return p

    if sim == "ghdl":
        for f in CORE:
            assert sh(["ghdl", "-a", "--std=08", "-frelaxed", "--work=tbf", f]).returncode == 0
        for f in files:
            assert sh(["ghdl", "-a", "--std=08", "-frelaxed", "-P.", f]).returncode == 0, out[-1]
        assert sh(["ghdl", "-e", "--std=08", "-frelaxed", "-P.", top]).returncode == 0, out[-1]
        p = sh(["ghdl", "-r", "--std=08", "-P.", top, "--assert-level=failure"]
               + ["-g" + g for g in generics])
    else:
        for f in CORE:
            assert sh([nvc, "--std=2008", "--work=tbf:tbf", "-a", f]).returncode == 0
        for f in files:
            assert sh([nvc, "--std=2008", "-L", ".", "-L", "tbf", "-a", f]).returncode == 0, out[-1]
        e = [nvc, "--std=2008", "-L", ".", "-L", "tbf", "-e"] + ["-g" + g for g in generics] + [top]
        assert sh(e).returncode == 0, out[-1]
        p = sh([nvc, "--std=2008", "-L", ".", "-L", "tbf", "-r", top])
    p.all_output = "\n".join(out)
    return p


def summary(work):
    with open(os.path.join(work, "tbf_summary.json")) as fh:
        return json.load(fh)


@pytest.mark.parametrize("sim", SIMS)
def test_tasks_summary(sim, tmp_path):
    p = build_and_run(sim, str(tmp_path), [os.path.join(PROBES, "tasks", "tbf_task_pkg.vhd"),
                                           os.path.join(PROBES, "tasks", "tb_tasks.vhd")], "tb_tasks")
    assert p.returncode == 0, p.all_output
    s = summary(str(tmp_path))
    assert s["totals"]["failures"] == 0 and s["totals"]["tests"] == 3


@pytest.mark.parametrize("sim", SIMS)
def test_tasks_deliberate_failure_is_reported(sim, tmp_path):
    p = build_and_run(sim, str(tmp_path), [os.path.join(PROBES, "tasks", "tbf_task_pkg.vhd"),
                                           os.path.join(PROBES, "tasks", "tb_tasks.vhd")],
                      "tb_tasks", generics=["g_FAIL=1"])
    assert p.returncode != 0
    s = summary(str(tmp_path))
    assert s["totals"]["failures"] == 1
    assert "task2 cycles" in json.dumps(s["failures"])


@pytest.mark.parametrize("sim", SIMS)
def test_python_in_the_loop(sim, tmp_path):
    srv = CosimServer(str(tmp_path))

    @srv.handler("FFT")
    def _fft(n, k):
        n, k = int(n), int(k)
        return "%.6f" % abs(np.fft.fft(np.cos(2 * np.pi * 3 * np.arange(n) / n))[k])

    @srv.handler("MAC")
    def _mac(*a):
        s = " ".join(a).split(";")
        return int(np.dot([int(v) for v in s[0].split()], [int(v) for v in s[1].split()]))

    @srv.handler("SATADD")
    def _sat(a, b):
        return min(255, int(a) + int(b))

    srv.start()
    p = build_and_run(sim, str(tmp_path), [os.path.join(PROBES, "cosim", "tbf_cosim_pkg.vhd"),
                                           os.path.join(PROBES, "cosim", "tb_cosim_tbf.vhd")],
                      "tb_cosim_tbf")
    srv.join()
    assert p.returncode == 0, p.all_output
    assert summary(str(tmp_path))["totals"]["failures"] == 0
    assert any(line.startswith("FFT") for line, _ in srv.log)


@pytest.mark.parametrize("sim", SIMS)
def test_python_in_the_loop_failure_visible(sim, tmp_path):
    srv = CosimServer(str(tmp_path))
    srv.handler("FFT")(lambda n, k: "%.6f" % abs(np.fft.fft(np.cos(2 * np.pi * 3 * np.arange(int(n)) / int(n)))[int(k)]))
    srv.handler("MAC")(lambda *a: 32)
    srv.handler("SATADD")(lambda a, b: min(255, int(a) + int(b)))
    srv.start()
    p = build_and_run(sim, str(tmp_path), [os.path.join(PROBES, "cosim", "tbf_cosim_pkg.vhd"),
                                           os.path.join(PROBES, "cosim", "tb_cosim_tbf.vhd")],
                      "tb_cosim_tbf", generics=["g_FAIL=1"])
    # the sim stops at the first failing check, before it sends BYE
    assert p.returncode != 0
    assert summary(str(tmp_path))["totals"]["failures"] == 1


def test_prng_bit_identical_across_simulators(tmp_path):
    sigs = {}
    for sim in SIMS:
        w = tmp_path / sim
        w.mkdir()
        p = build_and_run(sim, str(w), [os.path.join(PROBES, "rand", "tbf_rand_pkg.vhd"),
                                        os.path.join(PROBES, "rand", "tb_rand.vhd")], "tb_rand")
        assert p.returncode == 0, p.all_output
        sigs[sim] = [l[l.index("RANDSIG"):] for l in p.all_output.splitlines() if "RANDSIG" in l]
    golden = open(os.path.join(PROBES, "rand", "golden_randsig.txt")).read().split("\n")[:-1]
    for sim, s in sigs.items():
        assert s == golden, sim
