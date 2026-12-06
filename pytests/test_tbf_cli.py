"""``tbf`` source lists, library key, and cached runs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _tbf_cli_util import have, sim_home, sim_params

from tbf.cache import lib_key, sim_version
from tbf.cli import _apply_data_dir, repo_root
from tbf.sources import tb_sources
from tbf_cosim.sims import available_sims, tbf_lib_dir

REPO = repo_root()


def test_tb_sources_wb_tasks_includes_dut():
    srcs = tb_sources("tb_tbf_wb_tasks")
    text = " ".join(srcs)
    assert "wb_pkg.vhd" in text
    assert "timer_ctrl.vhd" in text
    assert text.endswith("tb_tbf_wb_tasks.vhd") or "tb_tbf_wb_tasks.vhd" in text
    assert "tbf_pkg.vhd" not in text
    assert "tbf_wbq_pkg.vhd" not in text


def test_tb_sources_unknown_falls_back():
    srcs = tb_sources("tb_not_in_run_sh")
    assert len(srcs) == 1
    assert srcs[0].endswith(str(Path("examples") / "tb_not_in_run_sh.vhd"))


def _expected_data_dir() -> str:
    return (tbf_lib_dir() / "data").as_posix().rstrip("/") + "/"


def test_apply_data_dir_injects_for_tbv2():
    """Fail-before on cf43ee1: only tb_tbf_vec got g_DATA_DIR, so this returned {}."""
    generics = _apply_data_dir(tb_sources("tb_tbf_tbv2"), {})
    assert "g_DATA_DIR" in generics, generics
    assert generics["g_DATA_DIR"] == _expected_data_dir()


def test_apply_data_dir_injects_for_vec():
    generics = _apply_data_dir(tb_sources("tb_tbf_vec"), {})
    assert generics["g_DATA_DIR"] == _expected_data_dir()


def test_apply_data_dir_respects_explicit_value():
    generics = _apply_data_dir(tb_sources("tb_tbf_tbv2"), {"g_DATA_DIR": "X:/"})
    assert generics["g_DATA_DIR"] == "X:/"


def test_apply_data_dir_skips_benches_without_generic():
    assert _apply_data_dir(tb_sources("tb_tbf_hal"), {}) == {}
    assert _apply_data_dir(tb_sources("tb_tbf_core"), {}) == {}


def test_apply_data_dir_uses_resolved_src(tmp_path):
    """An external --src bench that declares g_DATA_DIR must be injected too."""
    src = tmp_path / "my_ext_tb.vhd"
    src.write_text(
        "entity my_ext_tb is\n"
        "  generic (g_DATA_DIR : string := \"\");\n"
        "end entity my_ext_tb;\n",
        encoding="utf-8",
    )
    generics = _apply_data_dir([str(src.resolve())], {})
    assert "g_DATA_DIR" in generics, generics
    assert generics["g_DATA_DIR"] == _expected_data_dir()

    other = tmp_path / "plain_tb.vhd"
    other.write_text("entity plain_tb is\nend entity plain_tb;\n", encoding="utf-8")
    assert _apply_data_dir([str(other.resolve())], {}) == {}


def _skip_missing(sim: str) -> None:
    if not have(sim):
        pytest.skip(f"{sim} is not available")


@pytest.mark.parametrize("sim", sim_params())
def test_lib_key_changes_when_src_bytes_change(sim, tmp_path, monkeypatch):
    _skip_missing(sim)
    real = tbf_lib_dir() / "src"
    dest = tmp_path / "src"
    dest.mkdir()
    for path in real.glob("*.vhd"):
        shutil.copyfile(path, dest / path.name)
    monkeypatch.setattr("tbf.cache.tbf_lib_dir", lambda: tmp_path)
    before = lib_key(sim)
    pkg = dest / "tbf_pkg.vhd"
    pkg.write_bytes(pkg.read_bytes() + b"\n-- key probe\n")
    after = lib_key(sim)
    assert before != after


def _run_tbf(args: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["HOME"] = env.get("HOME") or sim_home()
    env["PYTHONPATH"] = str(tbf_lib_dir() / "py")
    return subprocess.run(
        [sys.executable, "-m", "tbf", *args],
        cwd=str(REPO),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _wall_ms(output: str) -> int:
    for line in reversed(output.splitlines()):
        if line.startswith("tbf:") and "wall_ms=" in line:
            return int(line.split("wall_ms=", 1)[1].split()[0])
    raise AssertionError(output)


@pytest.mark.parametrize("sim", sim_params())
def test_cached_run_twice(sim: str):
    _skip_missing(sim)
    first = _run_tbf(["run", "tb_tbf_core", "--sim", sim])
    print(first.stdout)
    print(first.stderr, file=sys.stderr)
    assert first.returncode == 0, first.stderr
    assert "tbf: PASS tb_tbf_core" in first.stdout
    assert "cache=miss" in first.stdout or "cache=hit" in first.stdout
    second = _run_tbf(["run", "tb_tbf_core", "--sim", sim])
    print(second.stdout)
    assert second.returncode == 0, second.stderr
    assert "cache=hit" in second.stdout
    assert "tbf: PASS tb_tbf_core" in second.stdout
    if sim == "nvc":
        wall = _wall_ms(second.stdout)
        print(f"second nvc wall_ms={wall}", file=sys.stderr)
        assert wall < 2000
    failed = _run_tbf(["run", "tb_tbf_core", "--sim", sim, "-g", "g_FAIL=1"])
    assert failed.returncode == 1
    assert "tbf: FAIL tb_tbf_core" in failed.stdout


@pytest.mark.parametrize("sim", sim_params())
@pytest.mark.parametrize("flag,expect", [(None, "fifo"), ("file", "file")])
def test_cosim_mode_default_is_fast_transport(sim, flag, expect, tmp_path):
    """The CLI used to force file mode for co-sim (15-80 ms/call on Windows).
    Default is now auto: POSIX fifo or Windows named pipe; --cosim-mode file still works."""
    _skip_missing(sim)
    from tbf_cosim.server import resolve_mode
    try:
        auto = resolve_mode("auto")
    except ValueError:
        auto = "file"
    if flag is None:
        expect = auto
    args = ["run", "tb_tbf_py_bench", "--sim", sim, "-g", "g_N=20", "--workdir", str(tmp_path)]
    if flag:
        args += ["--cosim-mode", flag]
    env_mode = os.environ.pop("TBF_COSIM_MODE", None)
    try:
        proc = _run_tbf(args)
    finally:
        if env_mode is not None:
            os.environ["TBF_COSIM_MODE"] = env_mode
    assert proc.returncode == 0, proc.stdout + proc.stderr
    cfg = (tmp_path / "tbf_py.cfg").read_text(encoding="ascii")
    assert f"mode={expect}" in cfg, cfg



def _run_tbf_at(cwd: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["HOME"] = env.get("HOME") or sim_home()
    env["PYTHONPATH"] = str(tbf_lib_dir() / "py")
    return subprocess.run(
        [sys.executable, "-m", "tbf", *args],
        cwd=str(cwd),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


@pytest.mark.parametrize("sim", sim_params())
def test_relative_src_and_workdir_resolved_before_chdir(sim, tmp_path):
    """Relative --src/--workdir must be resolved against the caller's cwd.

    The CLI no longer chdirs to the repo root. A file next to the caller
    must still be found, and --workdir must be created under that cwd.
    """
    _skip_missing(sim)
    src = tmp_path / "outside.vhd"
    src.write_text(
        "entity outside is end entity;\narchitecture a of outside is begin end;\n",
        encoding="utf-8",
    )
    proc = _run_tbf_at(
        tmp_path,
        ["run", "outside", "--sim", sim, "--src", "outside.vhd", "--workdir", "out", "--no-cache"],
    )
    combined = proc.stdout + proc.stderr
    assert "missing testbench source" not in combined, combined
    assert (tmp_path / "out").is_dir(), "workdir should be created under the caller cwd"
    assert not (REPO / "out").exists() or not (REPO / "out" / "tbf_summary.json").exists()


def test_run_accepts_sim_questa():
    proc = _run_tbf(["run", "--help"])
    assert proc.returncode == 0, proc.stderr
    assert "--sim" in proc.stdout
    # argparse help lists the choices on the --sim line
    help_text = proc.stdout
    assert "questa" in help_text, help_text
    assert "--handlers" in help_text, help_text
    assert "--accel" in help_text, help_text
    proc = _run_tbf(["run", "tb_tbf_core", "--sim", "questa", "--no-cache"])
    combined = proc.stdout + proc.stderr
    assert "invalid choice" not in combined, combined
    if "questa" not in available_sims():
        assert proc.returncode == 2
        assert "not available" in proc.stderr
    else:
        assert proc.returncode in (0, 1, 2)


@pytest.mark.parametrize("sim", sim_params())
def test_relative_handlers_resolved_before_chdir(sim, tmp_path):
    """Relative --handlers must be resolved against the caller cwd, with no chdir."""
    _skip_missing(sim)
    marker = tmp_path / "handler_loaded.txt"
    handler = tmp_path / "extra_handlers.py"
    handler.write_text(
        "def register(registry):\n"
        f"    open({str(marker)!r}, 'w', encoding='utf-8').write('ok\\n')\n",
        encoding="utf-8",
    )
    proc = _run_tbf_at(
        tmp_path,
        [
            "run",
            "tb_tbf_py_bench",
            "--sim",
            sim,
            "-g",
            "g_N=2",
            "--handlers",
            "extra_handlers.py",
            "--workdir",
            "cosim-out",
        ],
    )
    combined = proc.stdout + proc.stderr
    # questa: a vsim transcript can say "not found" for an unrelated library lookup.
    if sim != "questa":
        assert "No such file" not in combined and "not found" not in combined.lower(), combined
    assert marker.is_file(), combined
    assert proc.returncode == 0, combined



def test_elab_cache_nvc_rerun_under_50ms(tmp_path):
    """A cached elaborated work library must rerun tb_tbf_core far faster than a re-elab.

    nvc: the median wall-time bound is an NVC elab-cache measurement.
    """
    if "nvc" not in available_sims():
        pytest.skip("nvc is not available")
    wd = tmp_path / "run"
    first = _run_tbf(["run", "tb_tbf_core", "--sim", "nvc", "--workdir", str(wd)])
    print(first.stdout)
    print(first.stderr, file=sys.stderr)
    assert first.returncode == 0, first.stderr
    assert "tbf: PASS tb_tbf_core" in first.stdout
    times = []
    for _ in range(3):
        proc = _run_tbf(["run", "tb_tbf_core", "--sim", "nvc", "--workdir", str(wd)])
        assert proc.returncode == 0, proc.stderr
        assert "cache=hit" in proc.stdout, proc.stdout
        assert "tbf: PASS tb_tbf_core" in proc.stdout
        times.append(_wall_ms(proc.stdout))
    times.sort()
    median = times[1]
    print(f"nvc elab-cache wall_ms={times} median={median}", file=sys.stderr)
    # Idle Linux host measured 33-37 ms. The official Linux suite at b0d10ba saw
    # median 68 ms (times=[49, 68, 114]) under load; a cache miss is
    # seconds. Use 150 ms on Linux so the full-suite gate does not flake,
    # while still catching a re-elaborate.
    # Windows process startup alone is ~150 ms; still require a cache hit
    # and a bound loose enough to catch a full re-elaborate (seconds).
    if os.name == "nt":
        assert median < 1000, (
            f"cached NVC rerun median {median} ms, times={times}, want < 1000 on Windows"
        )
    else:
        assert median < 150, (
            f"cached NVC rerun median {median} ms, times={times}, want < 150"
        )


@pytest.mark.parametrize("sim", sim_params())
def test_elab_key_changes_with_sources_and_generics(sim, tmp_path):
    _skip_missing(sim)
    from tbf.cache import elab_key

    src = tmp_path / "tb.vhd"
    src.write_text("entity tb is end;", encoding="utf-8")
    base = elab_key(sim, [str(src)], "tb", {"g_N": "1"})
    src.write_text("entity tb is end; -- changed\n", encoding="utf-8")
    assert elab_key(sim, [str(src)], "tb", {"g_N": "1"}) != base
    src.write_text("entity tb is end;", encoding="utf-8")
    assert elab_key(sim, [str(src)], "tb", {"g_N": "1"}) == base
    assert elab_key(sim, [str(src)], "tb", {"g_N": "2"}) != base


def test_ghdl_elab_cache_rerun_when_source_path_vanishes(tmp_path):
    """GHDL work-obj08.cf records absolute source paths. A cache hit must
    still pass after those paths are gone (same bytes, new directory).

    ghdl: the cache stores absolute paths in work-obj08.cf, which NVC and Questa do not.
    """
    if "ghdl" not in available_sims():
        pytest.skip("ghdl is not available")
    srcs = tb_sources("tb_tbf_core")
    first_dir = tmp_path / "first"
    first_dir.mkdir()
    copied: list[Path] = []
    for item in srcs:
        path = Path(item)
        dest = first_dir / path.name
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".vhd":
            text += "\n-- l3 ghdl cache path probe\n"
        dest.write_text(text, encoding="utf-8")
        copied.append(dest)
    first = _run_tbf(
        [
            "run",
            "tb_tbf_core",
            "--sim",
            "ghdl",
            "--workdir",
            str(tmp_path / "w1"),
            *[arg for path in copied for arg in ("--src", str(path))],
        ]
    )
    assert first.returncode == 0, first.stdout + first.stderr
    assert "tbf: PASS tb_tbf_core" in first.stdout
    aside = tmp_path / "first-aside"
    first_dir.rename(aside)
    second_dir = tmp_path / "second"
    second_dir.mkdir()
    second_srcs: list[Path] = []
    for path in copied:
        dest = second_dir / path.name
        dest.write_bytes((aside / path.name).read_bytes())
        second_srcs.append(dest)
    second = _run_tbf(
        [
            "run",
            "tb_tbf_core",
            "--sim",
            "ghdl",
            "--workdir",
            str(tmp_path / "w2"),
            *[arg for path in second_srcs for arg in ("--src", str(path))],
        ]
    )
    assert second.returncode == 0, second.stdout + second.stderr
    assert "tbf: PASS tb_tbf_core" in second.stdout


def _version_stub(tmp_path: Path, *, questa_style: bool) -> str:
    """A stub simulator binary that answers version flags like NVC or Questa."""
    if questa_style:
        py_body = (
            "import sys\n"
            "args = sys.argv[1:]\n"
            "if args and args[0] == '--version':\n"
            "    print('Reading pref.tcl')\n"
            "    print(\"# ** UI-Msg (Error): (vish-3296) Unknown option '--version'\", file=sys.stderr)\n"
            "    sys.exit(1)\n"
            "if args and args[0] == '-version':\n"
            "    print('Questa Altera Starter FPGA Edition-64 vsim 2025.2 Simulator 2025.05 May 31 2025')\n"
            "    sys.exit(0)\n"
            "sys.exit(2)\n"
        )
        sh = (
            "#!/bin/sh\n"
            "if [ \"$1\" = \"--version\" ]; then\n"
            "  echo \"Reading pref.tcl\"\n"
            "  echo \"# ** UI-Msg (Error): (vish-3296) Unknown option '--version'\" >&2\n"
            "  exit 1\n"
            "fi\n"
            "if [ \"$1\" = \"-version\" ]; then\n"
            "  echo \"Questa Altera Starter FPGA Edition-64 vsim 2025.2 Simulator 2025.05 May 31 2025\"\n"
            "  exit 0\n"
            "fi\n"
            "exit 2\n"
        )
    else:
        py_body = (
            "import sys\n"
            "args = sys.argv[1:]\n"
            "if args and args[0] == '--version':\n"
            "    print('nvc 1.23.0 (Using LLVM 21.1.8)')\n"
            "    sys.exit(0)\n"
            "sys.exit(2)\n"
        )
        sh = (
            "#!/bin/sh\n"
            "if [ \"$1\" = \"--version\" ]; then\n"
            "  echo \"nvc 1.23.0 (Using LLVM 21.1.8)\"\n"
            "  exit 0\n"
            "fi\n"
            "exit 2\n"
        )
    tmp_path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        script = tmp_path / ("vsim_stub.py" if questa_style else "nvc_stub.py")
        script.write_text(py_body, encoding="utf-8")
        stub = tmp_path / ("vsim.cmd" if questa_style else "nvc.cmd")
        stub.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n',
            encoding="utf-8",
        )
        return str(stub)
    stub = tmp_path / ("vsim" if questa_style else "nvc")
    stub.write_text(sh, encoding="utf-8")
    stub.chmod(0o755)
    return str(stub)


def test_sim_version_questa_uses_dash_version(tmp_path, monkeypatch):
    """Questa 2025.2 rejects --version; the first line would be 'Reading pref.tcl'."""
    import tbf.cache as cache
    from tbf_cosim.sims import NvcSim, QuestaSim

    monkeypatch.setattr(cache, "_VERSIONS", {})
    store = tmp_path / "sim-versions"
    monkeypatch.setattr(cache, "_version_store", lambda: store)

    questa = QuestaSim(binary=_version_stub(tmp_path / "questa", questa_style=True))
    line = sim_version(questa)
    assert "Reading pref.tcl" not in line, line
    assert "2025.2" in line, line

    monkeypatch.setattr(cache, "_VERSIONS", {})
    nvc = NvcSim(binary=_version_stub(tmp_path / "nvc", questa_style=False))
    line = sim_version(nvc)
    assert line.startswith("nvc 1.23.0"), line


def test_execute_moves_aside_stale_summary_before_run(tmp_path, monkeypatch):
    """Questa can exit 0 without rewriting tbf_summary.json; a leftover PASS must not stand."""
    from tbf.cli import _execute, _outcome
    from tbf_cosim.sims import NvcSim

    workdir = tmp_path / "wd"
    workdir.mkdir()
    stale = {"totals": {"failures": 0, "checks": 3, "tests": 1, "passed_tests": 1}}
    (workdir / "tbf_summary.json").write_text(json.dumps(stale), encoding="utf-8")
    (workdir / "tbf_cone.json").write_text('{"stale": true}', encoding="utf-8")
    (workdir / "tbf_xguard.json").write_text('{"stale": true}', encoding="utf-8")
    (workdir / "tbf_events.jsonl").write_text('{"stale": true}\n', encoding="utf-8")
    (workdir / "compile.log").write_text("stale compile log\n", encoding="utf-8")

    def fake_run(*args, **kwargs):
        return 0, "fatal VHDL abort before tbf_finish"

    monkeypatch.setattr("tbf.cli._run_plain", fake_run)
    monkeypatch.setattr("tbf.cli._uses_cosim", lambda sources: False)

    sim = NvcSim(binary="nvc")
    rc, output, _wall, _cache = _execute(
        sim, workdir, ["tb.vhd"], "tb", {}, None, echo=False
    )
    assert rc != 0, (rc, output)
    assert not (workdir / "tbf_summary.json").is_file()
    assert not (workdir / "tbf_cone.json").is_file()
    assert not (workdir / "tbf_xguard.json").is_file()
    assert not (workdir / "tbf_events.jsonl").is_file()
    assert not (workdir / "compile.log").is_file()
    assert list(workdir.glob("tbf_summary.json.aside-*"))
    assert list(workdir.glob("tbf_cone.json.aside-*"))
    assert list(workdir.glob("tbf_xguard.json.aside-*"))
    assert list(workdir.glob("tbf_events.jsonl.aside-*"))
    assert list(workdir.glob("compile.log.aside-*"))
    assert _outcome(rc, workdir, output) == "error"


def test_new_riggen_configs_paths_resolved_before_chdir(tmp_path):
    """Relative new --out, riggen yaml/-o, and configs profile yaml follow the caller cwd, with no chdir."""
    from tbf.cli import _resolve_run_paths
    import argparse

    start = tmp_path / "caller"
    start.mkdir()
    args = argparse.Namespace(
        cmd="new",
        out="./out",
        yaml="./rig.yaml",
        o="./tb_rig.vhd",
        profile_yaml="./profiles.yaml",
        entity="./dut.vhd",
        src=None,
        workdir=None,
        handlers=None,
        script=None,
        outdir=None,
        dut=None,
    )
    _resolve_run_paths(args, start)
    assert Path(args.out) == (start / "out").resolve()
    assert Path(args.yaml) == (start / "rig.yaml").resolve()
    assert Path(args.o) == (start / "tb_rig.vhd").resolve()
    assert Path(args.profile_yaml) == (start / "profiles.yaml").resolve()
    assert Path(args.entity) == (start / "dut.vhd").resolve()

    dut = start / "dut.vhd"
    dut.write_text(
        "entity toy is\n"
        "  port (clk : in std_logic; q : out std_logic);\n"
        "end entity toy;\n",
        encoding="utf-8",
    )
    proc = _run_tbf_at(start, ["new", "dut.vhd", "--out", "./out"])
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert (start / "out" / "tb_toy.vhd").is_file(), combined
    assert not (REPO / "out" / "tb_toy.vhd").is_file()

    profiles = start / "profiles.yaml"
    profiles.write_text("profiles:\n  fast: { g_A: 1 }\n", encoding="utf-8")
    proc = _run_tbf_at(start, ["configs", "show", "./profiles.yaml", "fast"])
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert "g_A" in combined, combined

    yaml = start / "rig.yaml"
    dut_posix = dut.resolve().as_posix()
    yaml.write_text(
        "rig: tb_tmp\n"
        "dut:\n  entity: toy\n  files: [" + dut_posix + "]\n"
        "clocks:\n  clk: {period_ns: 20}\n"
        "signals: {}\n"
        "map:\n  clk: clk\n"
        "endpoints: {}\n",
        encoding="utf-8",
    )
    proc = _run_tbf_at(start, ["riggen", "./rig.yaml", "-o", "./tb_rig.vhd"])
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert (start / "tb_rig.vhd").is_file(), combined
    assert not (REPO / "tb_rig.vhd").is_file()


def test_install_elab_ghdl_copies_whole_cache_dir(tmp_path):
    """LLVM/GCC GHDL leaves ./<top> and .o next to work-obj08.cf; copy them too."""
    from tbf.cache import install_elab
    from tbf_cosim.sims import GhdlSim

    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "work-obj08.cf").write_text("cf\n", encoding="utf-8")
    (cache / ".ok").write_text("key\n", encoding="utf-8")
    exe = cache / "tb_top"
    exe.write_bytes(b"fake-ghdl-exe\n")
    exe.chmod(0o755)
    (cache / "tb_top.o").write_bytes(b"obj\n")
    workdir = tmp_path / "run"
    install_elab(cache, workdir, GhdlSim(binary="ghdl"))
    assert (workdir / "work-obj08.cf").read_text(encoding="utf-8") == "cf\n"
    assert (workdir / "tb_top").is_file(), "LLVM/GCC elaborated binary must be installed"
    assert (workdir / "tb_top").read_bytes() == b"fake-ghdl-exe\n"
    assert (workdir / "tb_top.o").read_bytes() == b"obj\n"


def test_install_elab_nvc_copies_vendor_libraries(tmp_path):
    """Quartus vendor libs are analysed into altera/ and fiftyfivenm/ next to work.

    Fail-before: install_elab only copied ``work``, so ``-r`` could not
    see the MAX 10 atom models after a cache hit.
    """
    from tbf.cache import install_elab
    from tbf_cosim.sims import NvcSim

    cache = tmp_path / "cache"
    (cache / "work").mkdir(parents=True)
    (cache / "work" / "marker").write_text("work\n", encoding="utf-8")
    (cache / "altera").mkdir()
    (cache / "altera" / "marker").write_text("altera\n", encoding="utf-8")
    (cache / "fiftyfivenm").mkdir()
    (cache / "fiftyfivenm" / "marker").write_text("ffn\n", encoding="utf-8")
    (cache / ".ok").write_text("key\n", encoding="utf-8")
    workdir = tmp_path / "run"
    install_elab(cache, workdir, NvcSim(binary="nvc"))
    assert (workdir / "work" / "marker").read_text(encoding="utf-8") == "work\n"
    assert (workdir / "altera" / "marker").read_text(encoding="utf-8") == "altera\n"
    assert (workdir / "fiftyfivenm" / "marker").read_text(encoding="utf-8") == "ffn\n"


@pytest.mark.parametrize("sim", sim_params())
def test_run_from_subdirectory(sim, tmp_path):
    """A stock bench run from a subdirectory still PASSes and stays out of that dir."""
    _skip_missing(sim)
    caller = tmp_path / "subdir"
    caller.mkdir()
    proc = _run_tbf_at(caller, ["run", "tb_tbf_core", "--sim", sim, "--no-cache"])
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert "tbf: PASS tb_tbf_core" in combined, combined
    assert not (caller / "build").exists()
    default = REPO / "build" / "tbf-run" / sim / "tb_tbf_core" / "tbf_summary.json"
    assert default.is_file(), combined


@pytest.mark.parametrize("sim", sim_params())
def test_run_from_subdirectory_relative_workdir(sim, tmp_path):
    """--workdir next to the caller is used; output does not land in the repo."""
    _skip_missing(sim)
    caller = tmp_path / "subdir"
    caller.mkdir()
    proc = _run_tbf_at(
        caller,
        ["run", "tb_tbf_core", "--sim", sim, "--workdir", "out", "--no-cache"],
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert "tbf: PASS tb_tbf_core" in combined, combined
    assert (caller / "out" / "tbf_summary.json").is_file(), combined
    assert not (REPO / "out" / "tbf_summary.json").exists()


@pytest.mark.parametrize("sim", sim_params())
def test_no_cache_does_not_leave_stale_elab_key(sim, tmp_path):
    """Fail-before: --no-cache left .elab-key, so the next cached generic run was wrong."""
    _skip_missing(sim)
    workdir = tmp_path / "wd"
    failed = _run_tbf(
        ["run", "tb_tbf_core", "--sim", sim, "-g", "g_FAIL=1", "--workdir", str(workdir)]
    )
    assert failed.returncode == 1, failed.stdout + failed.stderr
    assert "tbf: FAIL tb_tbf_core" in failed.stdout
    assert (workdir / ".elab-key").is_file()
    passed = _run_tbf(
        ["run", "tb_tbf_core", "--sim", sim, "--no-cache", "--workdir", str(workdir)]
    )
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert not (workdir / ".elab-key").exists()
    failed_again = _run_tbf(
        ["run", "tb_tbf_core", "--sim", sim, "-g", "g_FAIL=1", "--workdir", str(workdir)]
    )
    assert failed_again.returncode == 1, failed_again.stdout + failed_again.stderr
    assert "tbf: FAIL tb_tbf_core" in failed_again.stdout


@pytest.mark.parametrize("sim", sim_params())
def test_no_cache_does_not_poison_cached_rerun(sim, tmp_path):
    """--no-cache writes a local tbf library in workdir; a cached rerun must still pass."""
    _skip_missing(sim)
    wd = tmp_path / "wd"
    first = _run_tbf(["run", "tb_tbf_core", "--sim", sim, "--workdir", str(wd)])
    assert first.returncode == 0, first.stdout + first.stderr
    assert "tbf: PASS tb_tbf_core" in first.stdout

    nocache = _run_tbf(["run", "tb_tbf_core", "--sim", sim, "--no-cache", "--workdir", str(wd)])
    assert nocache.returncode == 0, nocache.stdout + nocache.stderr

    cached = _run_tbf(["run", "tb_tbf_core", "--sim", sim, "--workdir", str(wd)])
    combined = cached.stdout + cached.stderr
    assert cached.returncode == 0, combined
    assert "cache=hit" in cached.stdout, combined
    assert "tbf: PASS tb_tbf_core" in cached.stdout, combined
    assert "obsoleted" not in combined, combined

def test_ensure_elab_retries_os_replace(tmp_path, monkeypatch):
    """Windows can raise Access is denied when renaming a work dir NVC just wrote.

    Fail-before: ensure_elab called os.replace once and raised, so a cache-miss
    run (for example test_leak_fails_warm_passes_alone's unique g_SCRIPT) failed
    with returncode 2.
    """
    import time
    from tbf.cache import ensure_elab
    from tbf_cosim.sims import NvcSim

    monkeypatch.setattr("tbf.cache.elab_key", lambda *a, **k: "a" * 32)
    monkeypatch.setattr(
        "tbf.cache.elab_cache_dir",
        lambda root, sim, key: Path(root) / "elab" / key[:16],
    )
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    calls = {"n": 0}
    real_replace = os.replace

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError(5, "Access is denied")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky)

    def compile_cmds_for(wd):
        work = Path(wd) / "work"
        work.mkdir(parents=True, exist_ok=True)
        (work / "_NVC_LIB").write_text("ok\n", encoding="utf-8")
        return []

    dest, hit = ensure_elab(
        NvcSim(binary="nvc"),
        tmp_path,
        sources=[],
        top="tb",
        generics={"g_SCRIPT": str(tmp_path / "after.script")},
        lib_dir=tmp_path / "lib",
        compile_cmds_for=compile_cmds_for,
    )
    assert hit is False
    assert calls["n"] == 2
    assert (dest / ".ok").is_file()
    assert (dest / "work" / "_NVC_LIB").is_file()


def test_cmd_run_echoes_elab_oserror(tmp_path, monkeypatch, capsys):
    """Fail-before: human-format tbf run only echoed output starting with
    'tbf elab cache failed', so an os.replace OSError left pytest with only
    `tbf: FAIL ... cache=miss` and returncode 2.
    """
    import argparse
    import time
    from tbf import cli

    workdir = tmp_path / "w"
    workdir.mkdir()

    class FakeSim:
        name = "nvc"
        binary = "nvc"

    def fake_prepare(args):
        return FakeSim(), [], {}, workdir, "miss", tmp_path / "lib", time.perf_counter()

    def fake_execute(*_a, **_k):
        return 2, "[Errno 5] Access is denied", 204, "miss"

    monkeypatch.setattr(cli, "_prepare_run", fake_prepare)
    monkeypatch.setattr(cli, "_execute", fake_execute)
    monkeypatch.setattr(cli, "_publish", lambda *a, **k: cli._verdict("tb_tbf_rig", "nvc", 204, "miss", "FAIL"))

    args = argparse.Namespace(
        tb="tb_tbf_rig",
        sim="nvc",
        format="human",
        seeds=None,
        cosim_mode=None,
        handlers=None,
        no_cache=False,
        generic=[],
        src=[],
    )
    rc = cli._cmd_run(args)
    out = capsys.readouterr().out
    assert rc == 2
    assert "Access is denied" in out, out
    assert "tbf: FAIL tb_tbf_rig" in out
