"""N4 done gate: formal.sh lists every job, and a byte_fifo overflow mutant fails sim."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from tbf.formal import cmd_formal, find_sby_bin
from tbf_cosim.sims import available_sims

from _tbf_cli_util import REPO, bash_posix, find_bash, require_files, run_tbf
NESTED = (
    "lib/mem/sdram/formal/sdram_ctrl.sby",
    "lib/verify/key/byte_fifo/formal/mined.sby",
)

SBY_TEXT = """\
[tasks]
bmc

[options]
bmc: mode bmc
bmc: depth 12

[engines]
bmc: smtbmc yices

[script]
bmc: ghdl --std=08 -fpsl -gg_DEPTH=4 byte_fifo.vhd byte_fifo_formal.vhd -e byte_fifo_formal
prep -top byte_fifo_formal

[files]
byte_fifo.vhd
byte_fifo_formal.vhd
"""


def _plant_overflow(src: str) -> str:
    old = "            r_Overflow <= '1';"
    new = "            null;  -- planted: drop overflow set on write-while-full"
    if src.count(old) != 1:
        raise AssertionError("write-full overflow assignment not unique")
    return src.replace(old, new, 1)




def _formal_sh_cmd(args: list[str]) -> list[str]:
    """Run sim/formal.sh through bash so the --list gate works on Windows."""
    bash = find_bash()
    if not bash:
        pytest.skip("bash is not available to run sim/formal.sh")
    script = bash_posix(REPO / "sim" / "formal.sh", bash)
    return [bash, script, *args]


def test_formal_sh_lists_26():
    require_files(REPO / "sim" / "formal.sh")
    proc = subprocess.run(
        _formal_sh_cmd(["--list"]),
        cwd=str(REPO),
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    paths = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    assert len(paths) == 26
    assert len(set(paths)) == 26
    assert all(path.endswith(".sby") for path in paths)
    for nested in NESTED:
        assert nested in paths
    assert "sby" not in proc.stderr.lower() or "not found" not in proc.stderr.lower()


def _summary(proc: subprocess.CompletedProcess[str], work: Path) -> dict:
    import json

    path = work / "tbf_summary.json"
    assert path.is_file(), proc.stdout + proc.stderr
    data = json.loads(path.read_text(encoding="utf-8"))
    data["_returncode"] = proc.returncode
    return data


def _run_replay(sim: str, entity: str, sources: list[Path], work: Path) -> dict:
    # run_tbf already supplies HOME via sim_home() when unset.
    args = [
        "run",
        entity,
        "--sim",
        sim,
        "--workdir",
        str(work),
        "--format",
        "llm",
        "--no-cache",
    ]
    for src in sources:
        args.extend(["--src", str(src)])
    proc = run_tbf(args)
    return _summary(proc, work)


def test_byte_fifo_overflow_bug_exports_and_fails_on_nvc_and_ghdl(tmp_path: Path):
    require_files(
        REPO / "lib" / "common" / "rtl" / "byte_fifo.vhd",
        REPO / "lib" / "common" / "formal" / "byte_fifo_formal.vhd",
        REPO / "sim" / "formal.sh",
    )
    if find_sby_bin() is None:
        pytest.skip("sby not found")
    sims = [name for name in ("nvc", "ghdl") if name in available_sims()]
    if len(sims) < 2:
        pytest.skip(f"need nvc and ghdl, have {sorted(available_sims())}")

    rtl = (REPO / "lib/common/rtl/byte_fifo.vhd").read_text(encoding="utf-8")
    formal = REPO / "lib/common/formal/byte_fifo_formal.vhd"
    planted = tmp_path / "byte_fifo.vhd"
    planted.write_text(_plant_overflow(rtl), encoding="utf-8")
    shutil.copyfile(formal, tmp_path / "byte_fifo_formal.vhd")
    sby = tmp_path / "planted.sby"
    sby.write_text(SBY_TEXT, encoding="utf-8")
    out = tmp_path / "cex-out"

    import argparse

    rc = cmd_formal(
        argparse.Namespace(
            path=str(sby),
            export_sim=None,
            out=str(out),
            outdir=None,
            format="human",
            run_sby=False,
            depth=None,
            timeout=60,
            formal_vhd=str(tmp_path / "byte_fifo_formal.vhd"),
            dut_entity="byte_fifo",
            dut_files=[str(planted)],
            sby_runner=None,
            log_text=None,
            check_assumes=None,
            trace=None,
            strict_vacuity=False,
        )
    )
    assert rc == 1
    script = (out / "cex.script").read_text(encoding="utf-8")
    assert "flow cex" in script
    assert "cmd ovf expect" in script
    benches = list(out.glob("tb_*_replay.vhd"))
    assert len(benches) == 1
    bench = benches[0]
    bench_text = bench.read_text(encoding="utf-8")
    assert "tbf_fail" in bench_text
    assert "a_ovf_set" in bench_text
    assert "g_DEPTH => 4" in bench_text
    entity = bench_text.split("entity ", 1)[1].split(" is", 1)[0].strip()
    rig = (out / "rig.yaml").read_text(encoding="utf-8")
    assert "pin_drv" in rig
    assert "resets:" not in rig

    good = REPO / "lib/common/rtl/byte_fifo.vhd"
    notes = [
        "formal.sh --list:",
    ]
    listed = subprocess.run(
        _formal_sh_cmd(["--list"]),
        cwd=str(REPO),
        text=True,
        capture_output=True,
        check=False,
    )
    listed_paths = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    notes.append(f"  count={len(listed_paths)} unique={len(set(listed_paths))} rc={listed.returncode}")
    notes.append("sby: planted byte_fifo BMC-12 (drop r_Overflow <= '1' on write-full)")
    notes.append(f"  cmd_formal rc={rc} (expect 1)")
    notes.append(f"  script has flow cex and cmd ovf expect; bench={bench.name}")
    notes.append("tbf run verdicts:")

    for sim in sims:
        bad = _run_replay(sim, entity, [planted, bench], tmp_path / f"bad-{sim}")
        good_run = _run_replay(sim, entity, [good, bench], tmp_path / f"good-{sim}")
        bad_fail = int((bad.get("totals") or {}).get("failures") or 0)
        good_fail = int((good_run.get("totals") or {}).get("failures") or 0)
        notes.append(
            f"  {sim}: mutant rc={bad['_returncode']} failures={bad_fail}; "
            f"good rc={good_run['_returncode']} failures={good_fail}"
        )
        assert bad["_returncode"] != 0
        assert bad_fail >= 1
        assert any(item.get("what") == "a_ovf_set" for item in bad.get("failures") or [])
        assert good_run["_returncode"] == 0
        assert good_fail == 0

    (tmp_path / "done-gate-notes.txt").write_text("\n".join(notes) + "\n", encoding="utf-8")


FIXTURE = Path(__file__).resolve().parent / "data" / "byte_fifo_ovf"
FIXTURE_BENCH = FIXTURE / "tb_byte_fifo_replay.vhd"


def _fixture_entity() -> str:
    bench_text = FIXTURE_BENCH.read_text(encoding="utf-8")
    return bench_text.split("entity ", 1)[1].split(" is", 1)[0].strip()


def _assert_replay(sim: str, tmp_path: Path) -> None:
    """The frozen a_ovf_set export must FAIL on the planted DUT and PASS on good RTL."""
    rtl = (REPO / "lib/common/rtl/byte_fifo.vhd").read_text(encoding="utf-8")
    planted = tmp_path / "byte_fifo.vhd"
    planted.write_text(_plant_overflow(rtl), encoding="utf-8")
    entity = _fixture_entity()
    bench = FIXTURE_BENCH
    assert "tbf_fail" in bench.read_text(encoding="utf-8")
    assert "a_ovf_set" in bench.read_text(encoding="utf-8")
    good = REPO / "lib/common/rtl/byte_fifo.vhd"
    bad = _run_replay(sim, entity, [planted, bench], tmp_path / f"bad-{sim}")
    good_run = _run_replay(sim, entity, [good, bench], tmp_path / f"good-{sim}")
    bad_fail = int((bad.get("totals") or {}).get("failures") or 0)
    good_fail = int((good_run.get("totals") or {}).get("failures") or 0)
    assert bad["_returncode"] != 0
    assert bad_fail >= 1
    assert any(item.get("what") == "a_ovf_set" for item in bad.get("failures") or [])
    assert good_run["_returncode"] == 0
    assert good_fail == 0


@pytest.mark.parametrize("sim", ["nvc", "ghdl", "questa"])
def test_byte_fifo_overflow_fixture_fails_under_sim(sim: str, tmp_path: Path):
    """sby-free replay so the Questa row runs on the laptop gate (no sby there)."""
    require_files(REPO / "lib" / "common" / "rtl" / "byte_fifo.vhd")
    if sim not in available_sims():
        pytest.skip(f"{sim} is not available")
    assert FIXTURE_BENCH.is_file(), FIXTURE_BENCH
    assert (FIXTURE / "cex.script").is_file()
    _assert_replay(sim, tmp_path)


def test_formal_sh_skips_templates_and_writes_outside_lib(tmp_path: Path):
    """formal.sh must not materialise sby workdirs next to source .sby files.

    Fail-before: official formal.sh at baf2e15 wrote lib/verify/key/*/formal/mined_*
    when it raw-ran unsubstituted templates (evidence/mined-workdir-leak/).
    """
    require_files(REPO / "sim" / "formal.sh")
    bash = find_bash()
    if not bash:
        pytest.skip("bash is not available to run sim/formal.sh")
    if os.name == "nt":
        pytest.skip("formal.sh job runner needs GNU timeout")

    root = tmp_path / "root"
    (root / "sim").mkdir(parents=True)
    shutil.copyfile(REPO / "sim" / "formal.sh", root / "sim" / "formal.sh")
    os.chmod(root / "sim" / "formal.sh", os.stat(root / "sim" / "formal.sh").st_mode | stat.S_IXUSR)

    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "sby"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        "prefix=\n"
        'args=("$@")\n'
        "for ((i=0; i<${#args[@]}; i++)); do\n"
        '  if [ "${args[$i]}" = "--prefix" ]; then prefix="${args[$((i+1))]}"; fi\n'
        "done\n"
        'if [ -z "$prefix" ]; then echo "stub sby: missing --prefix" >&2; exit 2; fi\n'
        'mkdir -p "${prefix}_bmc"\n'
        'echo PASS > "${prefix}_bmc/status"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    os.chmod(stub, 0o755)

    ok_dir = root / "lib" / "common" / "formal"
    ok_dir.mkdir(parents=True)
    (ok_dir / "ok.sby").write_text("[tasks]\nbmc\n", encoding="utf-8")
    # A leftover in-tree workdir must not be listed or re-run.
    leftover = ok_dir / "ok_bmc"
    leftover.mkdir()
    (leftover / "config.sby").write_text("[tasks]\nbmc\n", encoding="utf-8")

    tmpl_dir = root / "lib" / "verify" / "key" / "byte_fifo" / "formal"
    tmpl_dir.mkdir(parents=True)
    (tmpl_dir / "mined.sby").write_text(
        "[tasks]\nm000\n[files]\n@SYN_V@\n@PROPS@\n",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    env["TBF_FORMAL_OUT"] = str(tmp_path / "formal-out")
    env.pop("TBF_SBY_MEM_KB", None)
    env.pop("TBF_SBY_TIMEOUT", None)

    listed = subprocess.run(
        [bash, bash_posix(root / "sim" / "formal.sh", bash), "--list"],
        cwd=str(root),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert listed.returncode == 0, listed.stdout + listed.stderr
    paths = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    assert paths == [
        "lib/common/formal/ok.sby",
        "lib/verify/key/byte_fifo/formal/mined.sby",
    ], paths

    proc = subprocess.run(
        [bash, bash_posix(root / "sim" / "formal.sh", bash)],
        cwd=str(root),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "SKIP (unsubstituted template)" in proc.stdout
    assert "ok_bmc: PASS" in proc.stdout
    leaked = [
        path
        for path in (root / "lib").rglob("*")
        if path.is_dir() and path.name.startswith("mined")
    ]
    assert leaked == [], leaked
    lib_status = [
        path for path in (root / "lib").rglob("status") if path.is_file()
    ]
    assert lib_status == [], lib_status
    statuses = list((tmp_path / "formal-out").glob("ok_*/status"))
    assert statuses, list((tmp_path / "formal-out").rglob("*"))
    assert statuses[0].read_text(encoding="utf-8").split()[0] == "PASS"



def test_formal_sh_skips_can_cover_capacity_limit(tmp_path: Path):
    """can_cover is a documented capacity limit: skip it, do not fail the suite.

    Fail-before: official formal.sh at baf2e15 exited 1 after can_cover_cover
    ERROR under a 3.5 GiB cap (evidence/formal-sh-baf2e15.log). An uncapped
    rerun then OOM-killed yices at step 220 / 9.3 GiB
    (evidence/can-cover-nocap-oom.txt). The job was already UNKNOWN on main
    (docs/formal_can.md, 22a62f6) and has never recorded a PASS.
    """
    require_files(REPO / "sim" / "formal.sh")
    bash = find_bash()
    if not bash:
        pytest.skip("bash is not available to run sim/formal.sh")
    if os.name == "nt":
        pytest.skip("formal.sh job runner needs GNU timeout")

    root = tmp_path / "root"
    (root / "sim").mkdir(parents=True)
    shutil.copyfile(REPO / "sim" / "formal.sh", root / "sim" / "formal.sh")
    os.chmod(root / "sim" / "formal.sh", os.stat(root / "sim" / "formal.sh").st_mode | stat.S_IXUSR)

    bindir = tmp_path / "bin"
    bindir.mkdir()
    ran = tmp_path / "sby-invoked.txt"
    stub = bindir / "sby"
    stub.write_text(
        "\n".join(
            [
                "#!/usr/bin/env bash",
                f"printf '%s\\n' \"$*\" >> '{ran}'",
                "prefix=",
                'args=("$@")',
                "for ((i=0; i<${#args[@]}; i++)); do",
                '  if [ "${args[$i]}" = "--prefix" ]; then prefix="${args[$((i+1))]}"; fi',
                "done",
                'if [ -z "$prefix" ]; then echo "stub sby: missing --prefix" >&2; exit 2; fi',
                'base=$(basename "$prefix")',
                'if [ "$base" = "can_cover" ]; then echo "stub sby: can_cover should have been skipped" >&2; exit 3; fi',
                'mkdir -p "${prefix}_bmc"',
                'echo PASS > "${prefix}_bmc/status"',
                "exit 0",
                "",
            ]
        ),
        encoding="utf-8",
    )
    os.chmod(stub, 0o755)

    ok_dir = root / "lib" / "common" / "formal"
    ok_dir.mkdir(parents=True)
    (ok_dir / "ok.sby").write_text("[tasks]\nbmc\n", encoding="utf-8")
    cover_dir = root / "lib" / "can" / "formal"
    cover_dir.mkdir(parents=True)
    (cover_dir / "can_cover.sby").write_text("[tasks]\ncover\n", encoding="utf-8")

    env = dict(os.environ)
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    env["TBF_FORMAL_OUT"] = str(tmp_path / "formal-out")
    env.pop("TBF_SBY_MEM_KB", None)
    env.pop("TBF_SBY_TIMEOUT", None)
    env.pop("TBF_SBY_RUN_CAPACITY_LIMIT", None)

    listed = subprocess.run(
        [bash, bash_posix(root / "sim" / "formal.sh", bash), "--list"],
        cwd=str(root),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert listed.returncode == 0, listed.stdout + listed.stderr
    paths = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    assert paths == [
        "lib/can/formal/can_cover.sby",
        "lib/common/formal/ok.sby",
    ], paths

    proc = subprocess.run(
        [bash, bash_posix(root / "sim" / "formal.sh", bash)],
        cwd=str(root),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "SKIP (documented capacity limit)" in proc.stdout
    assert "ok_bmc: PASS" in proc.stdout
    if ran.is_file():
        invoked = ran.read_text(encoding="utf-8")
        assert "can_cover.sby" not in invoked, invoked

    # Override still launches the skipped job.
    env_run = dict(env)
    env_run["TBF_SBY_RUN_CAPACITY_LIMIT"] = "1"
    env_run["TBF_FORMAL_OUT"] = str(tmp_path / "formal-out-forced")
    forced = subprocess.run(
        [bash, bash_posix(root / "sim" / "formal.sh", bash), "can_cover"],
        cwd=str(root),
        env=env_run,
        text=True,
        capture_output=True,
        check=False,
    )
    # formal.sh swallows sby stdout/stderr and maps a non-zero sby
    # exit to 1. The stub still records that can_cover was launched.
    assert forced.returncode == 1, forced.stdout + forced.stderr
    assert ran.is_file(), "sby stub was not invoked"
    invoked = ran.read_text(encoding="utf-8")
    assert "can_cover.sby" in invoked, invoked
