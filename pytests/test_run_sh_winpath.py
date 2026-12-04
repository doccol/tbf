"""Regression: run.sh must hand native (cygpath -m) paths to GHDL on MSYS2.

On Windows, MSYS2 bash ran run.sh with a native ghdl.exe, and run.sh passed
/c/... paths for analysis and g_DATA_DIR, so every GHDL testbench failed.
This test fakes cygpath and ghdl on PATH and checks the arguments.
"""
from tbf_cosim.sims import repo_root, tbf_lib_dir
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = repo_root()
RUN_SH = tbf_lib_dir() / "run.sh"


def _exe(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@pytest.mark.skipif(shutil.which("bash") is None or os.name == "nt",
                    reason="needs a POSIX bash to fake cygpath")
def test_ghdl_gets_cygpath_mapped_paths(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    log = tmp_path / "ghdl_args.txt"
    # Map every absolute path to a W:/ prefix so mapped and unmapped differ.
    _exe(fake / "cygpath", 'shift; printf "W:%s" "$1"\n')
    _exe(fake / "ghdl", f'printf "%s\\n" "$*" >> "{log}"\nexit 0\n')
    env = dict(os.environ)
    env["PATH"] = f"{fake}:{env.get('PATH', '')}"
    r = subprocess.run(["bash", str(RUN_SH), "ghdl", "tb_tbf_tbv2"],
                       cwd=REPO, env=env, capture_output=True, text=True,
                       timeout=120)
    lines = log.read_text().splitlines() if log.exists() else []
    analyses = [l for l in lines if l.startswith("-a ")]
    assert analyses, r.stdout + r.stderr
    for l in analyses:
        src = l.split()[-1]
        assert src.startswith("W:/"), f"unmapped analysis path: {l}"
    runs = [l for l in lines if l.startswith("-r ")]
    assert runs, r.stdout + r.stderr
    assert "-gg_DATA_DIR=W:/" in runs[0], runs[0]
