"""Run ``python -m tbf`` portably (Linux and Windows) for the pytests."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tbf_cosim.sims import available_sims, tbf_lib_dir


def find_bash() -> str | None:
    """Prefer Git bash on Windows; system32 bash is WSL and cannot read C:/ paths."""
    if os.name == "nt":
        roots = [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Git" / "bin" / "bash.exe",
        ]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            roots.append(Path(local) / "Programs" / "Git" / "bin" / "bash.exe")
        for candidate in roots:
            if candidate.is_file():
                return str(candidate)
    return shutil.which("bash")


def bash_posix(path: Path, bash: str) -> str:
    posix = path.as_posix()
    lowered = bash.replace("\\", "/").lower()
    if os.name == "nt" and "system32" in lowered and len(posix) >= 3 and posix[1:3] == ":/":
        return f"/mnt/{posix[0].lower()}{posix[2:]}"
    return posix


REPO = repo_root()
# questa is detected the same way as ``--tbf-sims``: QUESTA_DIR, then QDIR, then vsim on PATH.
SIMS = ("ghdl", "nvc", "fork", "questa")


def _missing_files(paths: tuple[Path, ...]) -> list[str]:
    return [str(path) for path in paths if not Path(path).is_file()]


def require_files(*paths: Path) -> None:
    """Skip this test when a host file it reads is absent.

    A present file is not a skip. The reason names every missing path.
    """
    missing = _missing_files(paths)
    if missing:
        pytest.skip("missing file: " + ", ".join(missing))


def skip_unless_files(*paths: Path):
    """Module or test mark: skip only while one of ``paths`` is not a file."""
    missing = _missing_files(paths)
    return pytest.mark.skipif(bool(missing), reason="missing file: " + ", ".join(missing))


def sim_params() -> list[str]:
    return list(SIMS)


def have(sim: str) -> bool:
    return sim in available_sims()


def first_sim(prefer: tuple[str, ...] = ("nvc", "fork", "ghdl", "questa")) -> str | None:
    """First available simulator, preferring stock NVC then the fork."""
    for name in prefer:
        if have(name):
            return name
    return None


def sim_home() -> str:
    """HOME for simulator subprocesses."""
    return os.environ.get("HOME") or str(Path.home())


def run_tbf(args: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if not env.get("HOME"):
        env["HOME"] = sim_home()
    env["PYTHONPATH"] = str(tbf_lib_dir() / "py")
    return subprocess.run(
        [sys.executable, "-m", "tbf", *args],
        cwd=str(REPO), env=env, text=True, capture_output=True, check=False,
    )


def run_summary(sim: str, tb: str, workdir: Path, generics: list[str] = (), extra: list[str] = ()) -> dict:
    args = ["run", tb, "--sim", sim, "--workdir", str(workdir), "--format", "llm"]
    for g in generics:
        args += ["-g", g]
    args += list(extra)
    proc = run_tbf(args)
    path = workdir / "tbf_summary.json"
    assert path.is_file(), proc.stdout + proc.stderr
    data = json.loads(path.read_text(encoding="utf-8"))
    data["_returncode"] = proc.returncode
    data["_output"] = proc.stdout + proc.stderr
    return data


def git_works() -> bool:
    """True when ``git --version`` really runs (not just found on PATH).

    On Windows git can be on PATH yet fail in a stripped environment (no
    ComSpec/SystemRoot, sandboxed msys); tests that shell out to git skip then.
    """
    import shutil as _sh
    import subprocess as _sp

    exe = _sh.which("git")
    if not exe:
        return False
    try:
        return _sp.run([exe, "--version"], capture_output=True, timeout=20).returncode == 0
    except (OSError, _sp.SubprocessError):
        return False
