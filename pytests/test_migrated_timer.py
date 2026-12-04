"""Migrated timer_ctrl bench: pass, planted RTL mutation, and g_FAULT."""

from __future__ import annotations

from tbf_cosim.sims import repo_root, tbf_lib_dir
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from _tbf_cli_util import sim_home

from _tbf_cli_util import SIMS, have, skip_unless_files

REPO = repo_root()
WB = REPO / "lib" / "common" / "rtl" / "wb_pkg.vhd"
DUT = REPO / "lib" / "timer" / "rtl" / "timer_ctrl.vhd"
TB = REPO / "lib" / "timer" / "tb" / "tb_tbf_timer_ctrl.vhd"
pytestmark = skip_unless_files(WB, DUT, TB)

OLD = "r_QCnt <= r_QCnt + 1;"
NEW = "r_QCnt <= r_QCnt + 2;"

# cli.py imports tbf.scaffold for `tbf new`. Provide it only when that module
# is absent so `python -m tbf run` still starts.
_BOOT = '''
import importlib.util
import sys
import types

class _ScaffoldFinder:
    def find_spec(self, fullname, path, target=None):
        if fullname != "tbf.scaffold":
            return None
        spec = importlib.util.spec_from_loader(fullname, self)
        return spec

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        def cmd_new(args):
            return 0
        module.cmd_new = cmd_new

if importlib.util.find_spec("tbf.scaffold") is None:
    sys.meta_path.insert(0, _ScaffoldFinder())
'''


def _src(dut: Path) -> list[str]:
    extra: list[str] = []
    for path in (WB, dut, TB):
        extra += ["--src", str(path)]
    return extra


def run_summary(sim: str, workdir: Path, generics: list[str] = (), extra: list[str] = ()) -> dict:
    boot = workdir.parent / "_bootstrap"
    boot.mkdir(parents=True, exist_ok=True)
    (boot / "sitecustomize.py").write_text(_BOOT, encoding="utf-8")
    env = dict(os.environ)
    env["HOME"] = sim_home()
    env["PYTHONPATH"] = str(boot) + os.pathsep + str(tbf_lib_dir() / "py")
    args = [sys.executable, "-m", "tbf", "run", "tb_tbf_timer_ctrl", "--sim", sim,
            "--workdir", str(workdir), "--format", "llm"]
    for g in generics:
        args += ["-g", g]
    args += list(extra)
    proc = subprocess.run(args, cwd=str(REPO), env=env, text=True, capture_output=True, check=False)
    path = workdir / "tbf_summary.json"
    assert path.is_file(), proc.stdout + proc.stderr
    data = json.loads(path.read_text(encoding="utf-8"))
    data["_returncode"] = proc.returncode
    data["_output"] = proc.stdout + proc.stderr
    return data


@pytest.mark.parametrize("sim", SIMS)
def test_timer_pass(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(sim)
    data = run_summary(sim, tmp_path / sim, extra=_src(DUT))
    assert data["totals"]["failures"] == 0, data["_output"]
    assert data["_returncode"] == 0


@pytest.mark.parametrize("sim", SIMS)
def test_timer_fault(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(sim)
    data = run_summary(sim, tmp_path / sim, generics=["g_FAULT=1"], extra=_src(DUT))
    assert data["totals"]["failures"] >= 1, data["_output"]
    assert data["_returncode"] != 0


@pytest.mark.parametrize("sim", SIMS)
def test_timer_mutation(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(sim)
    mutated = tmp_path / "timer_ctrl.vhd"
    text = DUT.read_text(encoding="utf-8")
    assert OLD in text
    mutated.write_text(text.replace(OLD, NEW, 1), encoding="utf-8")
    assert mutated.read_text(encoding="utf-8") != text
    work = tmp_path / sim
    data = run_summary(sim, work, extra=_src(mutated))
    assert data["totals"]["failures"] >= 1, data["_output"]
    fail = data["failures"][0]
    assert "qdec" in fail["what"]
    assert fail["expected"] and fail["actual"]
    assert fail["expected"] != fail["actual"]
    assert data["_returncode"] != 0
    if sim == "fork":
        assert (work / "fail.fst").is_file()
