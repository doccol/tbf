"""Verdict-memo unit tests and GHDL CLI checks.

Every test points TBF_MEMO_DIR at a tmp_path subdirectory so the shared
repo store under build/tbf-memo is never read or written.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from _tbf_cli_util import git_works

import pytest

from tbf import memo, suite
from tbf_cosim.sims import tbf_lib_dir, tbf_relpath
from tbf.suite import Case

from _tbf_cli_util import REPO, have, run_tbf, sim_params

LIB = tbf_lib_dir()

_GHDL_MISSING = shutil.which("ghdl") is None and not (Path.home() / ".local" / "bin" / "ghdl").exists()
needs_ghdl = pytest.mark.skipif(_GHDL_MISSING, reason="ghdl is not on PATH")
needs_git = pytest.mark.skipif(not git_works(), reason="git does not run in this environment")


@pytest.fixture(autouse=True)
def _isolate_memo_store(tmp_path, monkeypatch):
    store = tmp_path / "memo-store"
    store.mkdir()
    monkeypatch.setenv("TBF_MEMO_DIR", str(store))
    return store


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
    return path


def _status_line(stdout: str, kind: str) -> str:
    prefix = f"tbf: {kind} "
    lines = [ln for ln in stdout.splitlines() if ln.startswith(prefix)]
    assert lines, stdout
    return lines[-1]


def _design_files(root: Path) -> dict[str, Path]:
    """Candidate VHDL set shared by the closure and static-input tests."""
    files = {
        "pkg_a": _write(
            root / "pkg_a.vhd",
            """
            package pkg_a is
              constant c : string := "golden.txt";
            end package;
            """,
        ),
        "pkg_a_body": _write(
            root / "pkg_a_body.vhd",
            """
            package body pkg_a is
            end package body;
            """,
        ),
        "pkg_b": _write(
            root / "pkg_b.vhd",
            """
            package pkg_b is
            end package;
            """,
        ),
        "dut": _write(
            root / "dut.vhd",
            """
            entity dut is
            end entity;
            """,
        ),
        "dut_rtl": _write(
            root / "dut_rtl.vhd",
            """
            architecture rtl of dut is
              use work.pkg_a.all;
            begin
            end architecture;
            """,
        ),
        "tb": _write(
            root / "tb.vhd",
            """
            entity tb is
            end entity;
            architecture sim of tb is
            begin
              dut_i : entity work.dut;
            end architecture;
            """,
        ),
    }
    return files


def test_strip_vhdl_comments_strings_chars():
    text = (
        'signal s : std_logic; -- real comment\n'
        'constant msg : string := "has -- not a comment";\n'
        "constant tick : character := '\"';\n"
        "signal hi : std_logic_vector(sig'range);\n"
        "/* block\ncomment */\n"
        'constant say : string := "say ""hi""";\n'
        "constant kept : integer := 7;\n"
    )
    cleaned, literals = memo._strip_vhdl(text)
    assert literals == ["has -- not a comment", 'say "hi"']
    assert "--" not in cleaned
    assert "real comment" not in cleaned
    assert "block" not in cleaned
    assert "sig'range" in cleaned
    assert "kept" in cleaned


def test_scan_units():
    text = """
    ENTITY Ent1 IS
    end;
    PACKAGE Pkg1 IS
    end;
    CONFIGURATION Cfg1 OF Ent1 IS
    end;
    CONTEXT Ctx1 IS
    end;
    ARCHITECTURE Rtl OF Ent1 IS
    end;
    PACKAGE BODY Pkg1 IS
    end;
    """
    info = memo.scan_vhdl(text)
    assert info["primary"] == {"ent1", "pkg1", "cfg1", "ctx1"}
    assert info["secondary"] == {("architecture", "ent1"), ("body", "pkg1")}


def test_closure_excludes_unused_package(tmp_path):
    files = _design_files(tmp_path)
    order = ["pkg_a", "pkg_a_body", "pkg_b", "dut", "dut_rtl", "tb"]
    cands = [files[name] for name in order]
    got = memo.vhdl_closure(cands, [files["tb"]])
    assert got == [files[name].resolve() for name in ("pkg_a", "pkg_a_body", "dut", "dut_rtl", "tb")]
    assert files["pkg_b"].resolve() not in got


def test_closure_duplicate_name_includes_all_definers(tmp_path):
    a = _write(tmp_path / "a.vhd", "entity foo is\nend entity;\n")
    b = _write(tmp_path / "b.vhd", "entity foo is\nend entity foo;\n")
    tb = _write(
        tmp_path / "tb.vhd",
        """
        entity tb is
        end entity;
        architecture sim of tb is
        begin
          u : entity work.foo;
        end architecture;
        """,
    )
    got = memo.vhdl_closure([a, b, tb], [tb])
    assert got == [a.resolve(), b.resolve(), tb.resolve()]


def test_closure_extended_identifier_is_uncertain(tmp_path):
    ext = _write(tmp_path / "ext.vhd", "entity \\Weird Name\\ is\nend;\n")
    tb = _write(tmp_path / "tb.vhd", "entity tb is\nend;\n")
    with pytest.raises(memo.MemoUncertain):
        memo.vhdl_closure([ext, tb], [tb])


def _fake_root(tmp_path: Path) -> tuple[Path, dict[str, Path], Path]:
    root = tmp_path / "root"
    files = _design_files(root)
    for rel in ("lib/tbf/run.sh", "lib/tbf/src/manifest.txt", "lib/tbf/src/read_manifest.sh", "lib/tbf/py/pyproject.toml"):
        _write(root / rel, "# runner\n")
    data = root / "lib" / "tbf" / "data" / "x.bin"
    data.parent.mkdir(parents=True, exist_ok=True)
    data.write_bytes(b"v1")
    work = root / "work"
    work.mkdir()
    return root, files, work


def _static(root, files, work, *, lib_proven, generics=None):
    return memo.static_inputs(
        root,
        sim={"name": "ghdl"},
        tb="tb",
        sources=[files["dut"], files["dut_rtl"], files["tb"]],
        generics=generics or {},
        workdir=work,
        lib_sources=[files["pkg_a"], files["pkg_a_body"], files["pkg_b"]],
        lib_proven=lib_proven,
    )


def test_static_inputs_sensitivity(tmp_path, monkeypatch):
    root, files, work = _fake_root(tmp_path)
    payload = root / "payload.bin"
    payload.write_bytes(b"p")
    generics = {
        "g_FILE": str(payload),
        "g_NOTE": f"see {root.resolve().as_posix()}/note",
    }
    s0 = _static(root, files, work, lib_proven=True, generics=generics)
    u0 = _static(root, files, work, lib_proven=False, generics=generics)

    files["pkg_b"].write_text(files["pkg_b"].read_text(encoding="utf-8") + "\n-- touch\n", encoding="utf-8")
    assert _static(root, files, work, lib_proven=True, generics=generics) == s0
    assert _static(root, files, work, lib_proven=False, generics=generics) != u0

    (root / "lib" / "tbf" / "data" / "x.bin").write_bytes(b"v2")
    s_data = _static(root, files, work, lib_proven=True, generics=generics)
    assert s_data != s0

    monkeypatch.setenv("TBF_FOO", "1")
    s_foo = _static(root, files, work, lib_proven=True, generics=generics)
    assert s_foo != s_data
    monkeypatch.setenv("TBF_MEMO", "1")
    assert _static(root, files, work, lib_proven=True, generics=generics) == s_foo

    payload.write_bytes(b"p2")
    s_gen = _static(root, files, work, lib_proven=True, generics=generics)
    assert s_gen != s_foo

    work_key = memo.rel_key(work / "golden.txt", root)
    data_key = "lib/tbf/data/golden.txt"
    assert s0["files"][work_key] == "absent"
    assert s0["files"][data_key] == "absent"
    (root / "lib" / "tbf" / "data" / "golden.txt").write_text("gold\n", encoding="utf-8")
    s_gold = _static(root, files, work, lib_proven=True, generics=generics)
    assert s_gold["files"][data_key] != "absent"
    assert re.fullmatch(r"[0-9a-f]{64}", s_gold["files"][data_key])

    note = s0["generics"]["g_NOTE"]
    assert "<ROOT>" in note
    assert root.resolve().as_posix() not in note


def test_static_inputs_ignore_literal_files_outside_cwd_and_data(tmp_path):
    """A literal file name in the bench resolves against the run's cwd (the
    workdir) or is read from data/. Files of that name in the tbf dir or in
    examples/ are other runs' outputs (tbf_summary.json from a run started in
    the tbf dir) and must not be part of the key; keying them let one such
    write invalidate every record (test_suite_memo_second_pass_all_memo flake).
    """
    root, files, work = _fake_root(tmp_path)
    s0 = _static(root, files, work, lib_proven=True)
    tbf_p = root / "lib" / "tbf"
    for folder in (tbf_p, tbf_p / "examples"):
        _write(folder / "golden.txt", "other run\n")
        assert _static(root, files, work, lib_proven=True) == s0, folder
    _write(work / "golden.txt", "gold\n")
    assert _static(root, files, work, lib_proven=True) != s0


def test_split_outputs_and_find_hit(tmp_path):
    root, files, work = _fake_root(tmp_path)
    for rel in ("lib/tbf/run.sh", "lib/tbf/src/manifest.txt"):
        assert (root / rel).is_file()
    out = work / "out.json"
    out.write_text('{"n": 1}\n', encoding="utf-8")
    files["tb"].write_text(
        files["tb"].read_text(encoding="utf-8") + '\n-- "out.json"\n',
        encoding="utf-8",
    )
    # The literal has to be a real VHDL string, not a comment.
    files["tb"].write_text(
        "entity tb is end entity;\n"
        "architecture sim of tb is begin\n"
        "  dut_i : entity work.dut;\n"
        '  constant logf : string := "out.json";\n'
        "end architecture;\n",
        encoding="utf-8",
    )
    static = _static(root, files, work, lib_proven=True)
    key = memo.rel_key(out, root)
    assert static["files"][key] == memo.sha_file(out)
    out.write_text('{"n": 2}\n', encoding="utf-8")
    trimmed, outputs = memo.split_outputs(static, root, work)
    assert outputs == [key]
    assert key not in trimmed["files"]
    out.write_text('{"n": 3}\n', encoding="utf-8")
    now = _static(root, files, work, lib_proven=True)
    assert now["files"][key] != static["files"][key]
    record = memo.make_record(trimmed, {}, {"rc": 0, "status": "PASS", "bench_verdict": True}, outputs)
    hit, reason = memo.find_hit([record], now, root)
    assert reason == ""
    assert hit is record


def test_store_keep_and_corrupt(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    pk = "k" * 32
    for i in range(6):
        memo.save_record(root, "ghdl", pk, {"static": {"n": i}, "i": i})
    loaded = memo.load_records(root, "ghdl", pk)
    assert [rec["i"] for rec in loaded] == [5, 4, 3, 2]
    memo.save_record(root, "ghdl", pk, {"static": {"n": 5}, "i": 99})
    loaded = memo.load_records(root, "ghdl", pk)
    assert len(loaded) == 4
    assert loaded[0]["i"] == 99
    assert [rec["static"]["n"] for rec in loaded] == [5, 4, 3, 2]
    path = memo.store_path(root, "ghdl", pk)
    path.write_text("{not-json", encoding="utf-8")
    assert memo.load_records(root, "ghdl", pk) == []


def _load_mod(pkgroot: Path, mod_path: Path, name: str):
    if str(pkgroot) not in sys.path:
        sys.path.insert(0, str(pkgroot))
    spec = importlib.util.spec_from_file_location(name, mod_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_pytracer_function_granularity(tmp_path):
    pkgroot = tmp_path / "pkgroot"
    demo = pkgroot / "memo_demo"
    _write(demo / "__init__.py", "")
    mod_path = _write(
        demo / "mod.py",
        """
        CONST = 1

        def used():
            return helper_top() + CONST

        def helper_top():
            return 1

        def unused():
            return 2

        def outer():
            def helper_top():
                return 5
            return helper_top()
        """,
    )
    mod = _load_mod(pkgroot, mod_path, f"memo_demo_mod_{tmp_path.name}")
    tracer = memo.PyTracer([pkgroot])
    tracer.start()
    try:
        assert mod.used() == 2
    finally:
        tracer.stop()
    rec = tracer.record(tmp_path)
    rel = memo.rel_key(mod_path, tmp_path)
    assert rel in rec
    assert "used" in rec[rel]["funcs"]
    assert "helper_top" in rec[rel]["funcs"]
    assert "unused" not in rec[rel]["funcs"]
    assert "outer" not in rec[rel]["funcs"]

    def check(text: str, ok: bool) -> None:
        mod_path.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
        good, _why = memo.validate_pyrec(rec, tmp_path)
        assert good is ok

    base = mod_path.read_text(encoding="utf-8")
    check(base.replace("return 2", "return 3"), True)
    check(base.replace("CONST = 1", "CONST = 1\n# a comment\n"), True)
    check(base.replace("return helper_top() + CONST", "return helper_top() + CONST + 0"), False)
    check(base.replace("CONST = 1", "CONST = 2"), False)
    check(base.replace("def helper_top():\n    return 1", "def helper_top():\n    return 9", 1), False)
    check(base.replace("return 5", "return 6"), True)
    mod_path.unlink()
    good, _why = memo.validate_pyrec(rec, tmp_path)
    assert good is False


@needs_git
def test_git_changed_and_affected(tmp_path):
    root = tmp_path / "gitrepo"
    root.mkdir()
    env = os.environ.copy()
    env["GIT_AUTHOR_NAME"] = "tbf"
    env["GIT_AUTHOR_EMAIL"] = "tbf@example.com"
    env["GIT_COMMITTER_NAME"] = "tbf"
    env["GIT_COMMITTER_EMAIL"] = "tbf@example.com"

    def git(*args: str) -> None:
        proc = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, env=env, check=False)
        assert proc.returncode == 0, proc.stderr

    git("init")
    (root / "a.vhd").write_text("entity a is end;\n", encoding="utf-8")
    (root / "b.py").write_text("x = 1\n", encoding="utf-8")
    git("add", "a.vhd", "b.py")
    git("commit", "-m", "init")
    (root / "a.vhd").write_text("entity a is end; -- edited\n", encoding="utf-8")
    (root / "c.txt").write_text("new\n", encoding="utf-8")
    assert memo.git_changed(root, "HEAD") == {"a.vhd", "c.txt"}
    assert memo.affected_by({"files": {"a.vhd": "x", "abs:/z": "y"}}, ["b.py"], {"a.vhd"}) == ["a.vhd"]
    with pytest.raises(memo.MemoUncertain):
        memo.git_changed(root, "refs/does-not-exist")


def test_suite_cases_match_run_all():
    text = (LIB / "run_all.sh").read_text(encoding="utf-8")
    pass_body = re.search(r"^PASS=\(([^)]*)\)", text, re.M)
    passg_body = re.search(r"^PASSG=\(([^)]*)\)", text, re.M)
    fails_body = re.search(r"^FAILS=\((.*?)\)", text, re.M | re.S)
    assert pass_body and passg_body and fails_body
    n_pass = len(pass_body.group(1).split())
    n_passg = len(re.findall(r'"([^"]*)"', passg_body.group(1)))
    n_fails = len(re.findall(r'"([^"]*)"', fails_body.group(1)))
    traps_body = re.search(r"^LRM_TRAPS=\(([^)]*)\)", text, re.M)
    assert traps_body
    trap_names = traps_body.group(1).split()
    if re.search(r"^LRM_TRAPS\+=", text, re.M):
        trap_names = trap_names + [n + "_vm" for n in trap_names]
    cases = suite.load_cases(LIB)
    assert len(cases) == n_pass + n_passg + n_fails + len(trap_names) + 3
    assert len({c.id for c in cases}) == len(cases)
    traps = [c for c in cases if c.expect == "trap"]
    assert [(c.generics, c.want) for c in traps] == [
        ((f"g_CASE={i + 1}",), n) for i, n in enumerate(trap_names)
    ]
    # Every case table run_all.sh loops over must be one the suite reads.
    looped = set(re.findall(r'for \w+ in "\$\{!?(\w+)\[@\]\}"', text))
    assert looped <= {"SIMS", "PASS", "PASSG", "FAILS", "LRM_TRAPS"}, looped

    passing = Case("p", "tb_plain", (), "pass")
    assert suite.judge(passing, 0, "", LIB) is True
    assert suite.judge(passing, 1, "", LIB) is False
    failing = Case("f", "tb_plain", (), "fail", want="TBF FAIL tb_plain")
    assert suite.judge(failing, 1, "TBF FAIL tb_plain\n", LIB) is True
    assert suite.judge(failing, 1, "something else\n", LIB) is False
    tasks = Case("t", "tb_tbf_tasks", (), "fail", want="TBF FAIL tb_tbf_tasks")
    assert suite.judge(tasks, 1, "TBF FAIL tb_tbf_tasks\n", LIB) is False
    rig = Case("r", "tb_tbf_rig", (), "pass", min_flows=2)
    one = "TBF FLOW a RESULT=PASS\n"
    two = one + "TBF FLOW b RESULT=PASS\n"
    assert suite.judge(rig, 0, one, LIB) is False
    assert suite.judge(rig, 0, two, LIB) is True
    trap = Case("x", "tb_tbf_lrm_trap", ("g_CASE=5",), "trap", want="div_zero")
    assert suite.judge(trap, 1, "LRM BEFORE div_zero\nfatal\n", LIB) is True
    assert suite.judge(trap, 0, "LRM BEFORE div_zero\n", LIB) is False
    assert suite.judge(trap, 1, "LRM BEFORE div_zero\nLRM AFTER div_zero \n", LIB) is False
    assert suite.judge(trap, 1, "LRM BEFORE div_zero_vm\n", LIB) is False
    assert suite.judge(trap, 1, "fatal\n", LIB) is False
    # Questa prefixes transcript/stdout lines with "# ".
    golden = Case("g", "tb_tbf_rand", (), "pass", golden="data/golden_randsig.txt", golden_prefix="RANDSIG ")
    raw = "\n".join(suite._golden_lines(LIB, "data/golden_randsig.txt")) + "\n"
    assert suite.judge(golden, 0, raw, LIB) is True
    assert suite.judge(golden, 0, "".join("# " + ln + "\n" for ln in suite._golden_lines(LIB, "data/golden_randsig.txt")), LIB) is True
    assert suite.judge(golden, 0, "# " + raw.splitlines()[0] + "\n", LIB) is False
    assert suite.judge(rig, 0, "".join("# " + ln + "\n" for ln in two.splitlines()), LIB) is True
    assert suite.judge(trap, 1, "# LRM BEFORE div_zero\n# fatal\n", LIB) is True
    assert suite.judge(trap, 1, "# LRM BEFORE div_zero\n# LRM AFTER div_zero \n", LIB) is False


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return run_tbf(args)


def _need_sim(sim: str) -> None:
    if not have(sim):
        pytest.skip(f"{sim} is not available")


@pytest.mark.parametrize("sim", sim_params())
def test_cli_memo_hit_pass_and_fail(sim, tmp_path):
    _need_sim(sim)
    work = tmp_path / "pass"
    first = _run(["run", "tb_tbf_core", "--sim", sim, "--memo", "--workdir", str(work)])
    assert first.returncode == 0, first.stdout + first.stderr
    line = _status_line(first.stdout, "PASS")
    assert "cache=" in line and "cache=memo" not in line
    second = _run(["run", "tb_tbf_core", "--sim", sim, "--memo", "--workdir", str(work)])
    assert second.returncode == 0, second.stdout + second.stderr
    assert _status_line(second.stdout, "PASS").endswith("cache=memo")
    summary = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert summary["cache"] == "memo"

    fail_work = tmp_path / "fail"
    fail1 = _run(["run", "tb_tbf_core", "--sim", sim, "--memo", "--workdir", str(fail_work), "-g", "g_FAIL=1"])
    assert fail1.returncode == 1, fail1.stdout + fail1.stderr
    fail2 = _run(["run", "tb_tbf_core", "--sim", sim, "--memo", "--workdir", str(fail_work), "-g", "g_FAIL=1"])
    assert fail2.returncode == 1, fail2.stdout + fail2.stderr
    assert _status_line(fail2.stdout, "FAIL").endswith("cache=memo")
    assert "TBF FAIL tb_tbf_core.deliberate_fail" in fail2.stdout


@pytest.mark.parametrize("sim", sim_params())
def test_cli_no_memo_and_env(sim, tmp_path, monkeypatch):
    _need_sim(sim)
    work = tmp_path / "env"
    monkeypatch.setenv("TBF_MEMO", "1")
    first = _run(["run", "tb_tbf_core", "--sim", sim, "--workdir", str(work)])
    assert first.returncode == 0, first.stdout + first.stderr
    assert "cache=memo" not in _status_line(first.stdout, "PASS")
    second = _run(["run", "tb_tbf_core", "--sim", sim, "--workdir", str(work)])
    assert second.returncode == 0, second.stdout + second.stderr
    assert _status_line(second.stdout, "PASS").endswith("cache=memo")
    third = _run(["run", "tb_tbf_core", "--sim", sim, "--no-memo", "--workdir", str(work)])
    assert third.returncode == 0, third.stdout + third.stderr
    assert not _status_line(third.stdout, "PASS").endswith("cache=memo")


@pytest.mark.parametrize("sim", sim_params())
def test_cli_memo_src_edit_invalidates(sim, tmp_path):
    _need_sim(sim)
    src = tmp_path / "tb_tbf_core.vhd"
    shutil.copyfile(LIB / "examples" / "tb_tbf_core.vhd", src)
    work = tmp_path / "src"
    args = ["run", "tb_tbf_core", "--sim", sim, "--memo", "--workdir", str(work), "--src", str(src)]
    first = _run(args)
    assert first.returncode == 0, first.stdout + first.stderr
    second = _run(args)
    assert second.returncode == 0, second.stdout + second.stderr
    assert _status_line(second.stdout, "PASS").endswith("cache=memo")
    src.write_text(src.read_text(encoding="utf-8") + "\n-- memo touch\n", encoding="utf-8")
    third = _run(args)
    assert third.returncode == 0, third.stdout + third.stderr
    assert not _status_line(third.stdout, "PASS").endswith("cache=memo")
    assert "tbf memo: miss (static differs: files" in third.stderr


@pytest.mark.parametrize("sim", sim_params())
def test_cli_memo_ineligible(sim, tmp_path):
    _need_sim(sim)
    work = tmp_path / "seeds"
    args = ["run", "tb_tbf_core", "--sim", sim, "--memo", "--seeds", "1..2", "--workdir", str(work)]
    # --seeds is parallel by default. Questa Starter allows one vsim session.
    if sim == "questa":
        args.extend(["-j", "1"])
    proc = _run(args)
    assert "tbf memo: off for --seeds" in proc.stderr


# ghdl+nvc: a memo record is keyed by simulator, so the nvc run must not replay the ghdl hit.
@needs_ghdl
@pytest.mark.skipif(not have("nvc"), reason="nvc is not available")
def test_cli_memo_per_simulator(tmp_path):
    work_g = tmp_path / "ghdl"
    work_n = tmp_path / "nvc"
    ghdl = _run(["run", "tb_tbf_core", "--sim", "ghdl", "--memo", "--workdir", str(work_g)])
    assert ghdl.returncode == 0, ghdl.stdout + ghdl.stderr
    nvc = _run(["run", "tb_tbf_core", "--sim", "nvc", "--memo", "--workdir", str(work_n)])
    assert nvc.returncode == 0, nvc.stdout + nvc.stderr
    assert not _status_line(nvc.stdout, "PASS").endswith("cache=memo")


@pytest.mark.parametrize("sim", sim_params())
def test_cli_affected_since_inprocess(sim, tmp_path, monkeypatch, capsys):
    _need_sim(sim)
    from tbf import cli

    monkeypatch.setattr(memo, "git_changed", lambda root, ref: set())
    rc = cli.main(["run", "tb_tbf_core", "--sim", sim, "--affected-since", "HEAD", "--workdir", str(tmp_path / "w0")])
    out = capsys.readouterr().out
    assert rc == 0
    assert f"tbf: SKIP tb_tbf_core sim={sim} unaffected since HEAD" in out

    def run_with(changed: set[str], name: str) -> str:
        monkeypatch.setattr(memo, "git_changed", lambda root, ref, changed=changed: set(changed))
        rc_run = cli.main(
            ["run", "tb_tbf_core", "--sim", sim, "--affected-since", "HEAD", "--workdir", str(tmp_path / name)]
        )
        captured = capsys.readouterr().out
        assert rc_run == 0, captured
        return captured

    assert "tbf: PASS tb_tbf_core" in run_with({tbf_relpath("examples", "tb_tbf_core.vhd")}, "w1")
    skipped = run_with({tbf_relpath("examples", "tb_tbf_uart.vhd")}, "w2")
    assert f"tbf: SKIP tb_tbf_core sim={sim} unaffected since HEAD" in skipped
    assert "tbf: PASS tb_tbf_core" in run_with({tbf_relpath("src", "tbf_pkg.vhd")}, "w3")


@pytest.mark.parametrize("sim", sim_params())
def test_suite_memo_second_pass_all_memo(sim):
    _need_sim(sim)
    # Questa Starter allows one vsim session, so this pass uses -j1.
    # tbf also caps questa to -j1 on Windows when a higher -j is requested.
    jobs = "1" if sim == "questa" else "2"
    first = _run(["run", "--suite", "run_all", "--sim", sim, "--memo", "-j", jobs])
    assert first.returncode == 0, first.stdout[-4000:] + first.stderr[-2000:]
    second = _run(["run", "--suite", "run_all", "--sim", sim, "--memo", "-j", jobs])
    assert second.returncode == 0, second.stdout[-4000:] + second.stderr[-2000:]
    summary_path = REPO / "build" / "tbf-suite" / sim / "suite_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["fail"] == 0
    # LRM trap runs stop before any bench verdict is written, so they always rerun.
    n_traps = sum(1 for c in suite.load_cases(LIB) if c.expect == "trap")
    assert summary["memo"] == summary["cases"] - n_traps


def test_find_hit_requires_bench_verdict(tmp_path):
    """Records without a bench-written verdict (older format, tool errors) never hit."""
    static = {"files": {"a.vhd": "1"}}
    rec = memo.make_record(static, {}, {"rc": 1, "status": "FAIL"})
    hit, why = memo.find_hit([rec], static, tmp_path)
    assert hit is None and "bench verdict" in why
    rec["verdict"]["bench_verdict"] = True
    hit, why = memo.find_hit([rec], static, tmp_path)
    assert hit is rec, why


@pytest.mark.parametrize("sim", sim_params())
def test_cli_memo_tool_error_not_stored(sim, tmp_path, monkeypatch, capsys):
    """A simulator/tool error (e.g. Questa license refused) must not be memoized.

    Regression: on Windows a nodelocked-license refusal exited 1 without
    tbf_summary.json and was stored as a FAIL verdict, so the next --memo
    run replayed the infrastructure failure instead of simulating.
    """
    _need_sim(sim)
    from tbf import cli

    calls = []

    def fake_execute(sim, workdir, sources, tb, generics, lib_dir, **kw):
        calls.append(tb)
        return 1, "** Error: License checkout has been disallowed\nError loading design\n", 0, "miss"

    monkeypatch.setattr(cli, "_execute", fake_execute)
    work = tmp_path / "lic"
    argv = ["run", "tb_tbf_core", "--sim", sim, "--memo", "--workdir", str(work)]
    assert cli.main(argv) == 1
    capsys.readouterr()
    store = Path(os.environ["TBF_MEMO_DIR"])
    assert not list((store / sim).glob("*.json")), "tool error was stored as a verdict"
    assert cli.main(argv) == 1
    out = capsys.readouterr().out
    assert "cache=memo" not in out
    assert len(calls) == 2


def test_stat_index_racy_guard(tmp_path, monkeypatch):
    """A just-written file is hashed but not indexed; an old mtime is.

    Restoring mtime after a same-size rewrite must not revive the old hash
    on POSIX (ctime or inode changed). On Windows ``st_ctime`` is creation
    time and is stored as 0, so that rewrite can still match the index.
    ``TBF_MEMO_STATCACHE=0`` always hashes the bytes.
    """
    root = tmp_path / "root"
    root.mkdir()
    memo._SCAN_ROOT[0] = root
    memo._note_stat_root(root)
    path = tmp_path / "blob.bin"
    path.write_bytes(b"abc")
    key = os.path.normcase(os.path.abspath(str(path)))
    memo._STAT_IDX.pop(key, None)
    first = memo.sha_file(path)
    assert first == hashlib.sha256(b"abc").hexdigest()
    assert key not in memo._STAT_IDX

    old = time.time() - 3600
    os.utime(path, (old, old))
    # Pretend the inode change (the utime above) happened 10 s ago so the
    # entry is indexed; the real rewrite below then has a different ctime.
    real_ctime = memo._ctime_ns
    fake_ctime = 0 if os.name == "nt" else time.time_ns() - 10_000_000_000
    monkeypatch.setattr(memo, "_ctime_ns", lambda st: fake_ctime)
    second = memo.sha_file(path)
    monkeypatch.setattr(memo, "_ctime_ns", real_ctime)
    assert second == first
    assert key in memo._STAT_IDX

    path.write_bytes(b"xyz")
    os.utime(path, ns=(int(old * 1e9), int(old * 1e9)))
    third = memo.sha_file(path)
    if os.name == "nt":
        # Same size, restored mtime, ctime not in the signature: index may hit.
        assert key in memo._STAT_IDX
    else:
        assert third == hashlib.sha256(b"xyz").hexdigest()

    monkeypatch.setenv("TBF_MEMO_STATCACHE", "0")
    path.write_bytes(b"qqqq")
    os.utime(path, ns=(int(old * 1e9), int(old * 1e9)))
    assert memo.sha_file(path) == hashlib.sha256(b"qqqq").hexdigest()


@pytest.mark.skipif(os.name == "nt", reason="Windows ctime is creation time (stored as 0)")
def test_stat_index_skips_recent_ctime(tmp_path):
    """A file whose inode changed in the last 2 s is never indexed, even with an old mtime.

    Regression: the racy guard looked only at mtime. A same-size rewrite that
    restores the mtime (cp -p, tar x) within one coarse ctime tick of the
    indexing left an identical signature, so the old hash came back (seen as a
    flaky test_stat_index_racy_guard on Linux).
    """
    root = tmp_path / "root"
    root.mkdir()
    memo._SCAN_ROOT[0] = root
    memo._note_stat_root(root)
    path = tmp_path / "blob.bin"
    path.write_bytes(b"abc")
    old = time.time() - 3600
    os.utime(path, (old, old))  # old mtime, ctime = now
    key = os.path.normcase(os.path.abspath(str(path)))
    memo._STAT_IDX.pop(key, None)
    assert memo.sha_file(path) == hashlib.sha256(b"abc").hexdigest()
    assert key not in memo._STAT_IDX


def test_static_inputs_same_with_and_without_statcache(tmp_path, monkeypatch):
    root, files, work = _fake_root(tmp_path)
    monkeypatch.setenv("TBF_MEMO_STATCACHE", "0")
    cold = _static(root, files, work, lib_proven=True)
    monkeypatch.setenv("TBF_MEMO_STATCACHE", "1")
    warm = _static(root, files, work, lib_proven=True)
    again = _static(root, files, work, lib_proven=True)
    assert cold == warm == again


def test_record_prewarm_identical(tmp_path):
    pkgroot = tmp_path / "pkgroot"
    demo = pkgroot / "memo_demo_pw"
    mod_path = _write(
        demo / "mod.py",
        """
        CONST = 1

        def used():
            return helper_top() + CONST

        def helper_top():
            return 1

        def unused():
            return 2
        """,
    )
    _write(demo / "__init__.py", "")

    def _trace(prewarm: bool) -> dict:
        mod = _load_mod(pkgroot, mod_path, f"memo_demo_pw_{tmp_path.name}_{int(prewarm)}")
        tracer = memo.PyTracer([pkgroot])
        tracer.start()
        try:
            assert mod.used() == 2
        finally:
            tracer.stop()
        if prewarm:
            tracer.prewarm(tmp_path)
        return tracer.record(tmp_path)

    assert _trace(False) == _trace(True)


@pytest.mark.parametrize("sim", sim_params())
def test_suite_emit_probe_miss_then_store(sim, tmp_path, monkeypatch):
    """Suite path: probe miss gives the key, the child (TBF_MEMO_EMIT=1) only emits, the parent stores."""
    _need_sim(sim)
    from tbf import cli

    work = tmp_path / "W"
    misses: list = []
    assert cli.memo_probe("tb_tbf_core", sim, [], work, miss_out=misses) is None
    assert len(misses) == 1 and set(misses[0]) == {"pk", "static", "since_ns"}

    monkeypatch.setenv("TBF_MEMO_EMIT", "1")
    child = _run(["run", "tb_tbf_core", "--sim", sim, "--memo", "--workdir", str(work)])
    monkeypatch.delenv("TBF_MEMO_EMIT")
    assert child.returncode == 0, child.stdout + child.stderr
    out, payload = cli.split_emit(child.stdout)
    assert payload is not None and payload["rc"] == 0 and payload["bench_verdict"]
    assert cli._EMIT_MARK not in out and "tbf: PASS tb_tbf_core" in out
    store = Path(os.environ["TBF_MEMO_DIR"])
    assert not list((store / sim).glob("*.json")), "the emitting child must not store"

    # Wrong bench in the payload: refused.
    bad = dict(payload, tb="tb_tbf_uart")
    assert cli.memo_save_emitted(sim, "tb_tbf_core", misses[0], work, bad) == "emit does not match"
    # No bench verdict (tool error): refused.
    assert cli.memo_save_emitted(sim, "tb_tbf_core", misses[0], work, dict(payload, bench_verdict=False)) == "no bench verdict"
    assert cli.memo_save_emitted(sim, "tb_tbf_core", misses[0], work, payload) == "stored"
    nxt = _run(["run", "tb_tbf_core", "--sim", sim, "--memo", "--workdir", str(work)])
    assert nxt.returncode == 0, nxt.stdout + nxt.stderr
    assert _status_line(nxt.stdout, "PASS").endswith("cache=memo")


def test_trace_export_roundtrip(tmp_path):
    """A pyrec built from an exported trace equals the in-process record."""
    pkgroot = tmp_path / "pkgroot"
    demo = pkgroot / "memo_demo_exp"
    _write(demo / "__init__.py", "")
    mod_path = _write(demo / "mod.py", "def a():\n    return 1\n\ndef b():\n    return 2\n")
    old = 1_000_000_000
    for p in (mod_path, demo / "__init__.py"):
        os.utime(p, ns=(old, old))
    mod = _load_mod(pkgroot, mod_path, f"memo_demo_exp_{tmp_path.name}")
    tracer = memo.PyTracer([pkgroot])
    tracer.start()
    try:
        assert mod.a() == 1
    finally:
        tracer.stop()
    direct = tracer.record(tmp_path)
    exported = json.loads(json.dumps(tracer.export()))
    again = memo.PyTracer.from_export(exported, [pkgroot]).record(tmp_path)
    rel = memo.rel_key(mod_path, tmp_path)
    assert rel in again and again[rel] == direct[rel]
    assert "a" in again[rel]["funcs"] and "b" not in again[rel]["funcs"]
    with pytest.raises(memo.MemoUncertain):
        memo.PyTracer.from_export({"format": 99}, [pkgroot])


def test_inputs_changed_during_run(tmp_path):
    """A keyed input edited after the key snapshot must block storing the record."""
    root, files, work = _fake_root(tmp_path)
    old = 1_000_000_000  # 1970: well before any run
    for p in list(files.values()) + [root / "lib" / "tbf" / "data" / "x.bin"]:
        os.utime(p, ns=(old, old))
    since = time.time_ns()
    static = _static(root, files, work, lib_proven=True)
    assert memo.inputs_changed_during_run(static, root, work, since) == []
    (work / "log.txt").write_text("out\n", encoding="utf-8")  # workdir: an output, not an input
    # Touched in the racy window with identical bytes: not a change.
    os.utime(files["dut"], ns=(since - 1_000_000, since - 1_000_000))
    assert memo.inputs_changed_during_run(static, root, work, since) == []
    # Edited, but the coarse clock stamped it just before the snapshot: bytes differ.
    files["dut_rtl"].write_text(files["dut_rtl"].read_text(encoding="utf-8") + "\n-- edit\n", encoding="utf-8")
    os.utime(files["dut_rtl"], ns=(since - 1_000_000, since - 1_000_000))
    changed = memo.inputs_changed_during_run(static, root, work, since)
    assert changed == [memo.rel_key(files["dut_rtl"], root)]
    # Clearly written after the snapshot: a change even with identical bytes (edit + revert).
    later = since + 5_000_000_000
    os.utime(files["tb"], ns=(later, later))
    changed = memo.inputs_changed_during_run(static, root, work, since)
    assert memo.rel_key(files["tb"], root) in changed
    assert all(not k.startswith(memo.rel_key(work, root)) for k in changed)


def test_record_refuses_python_changed_during_run(tmp_path):
    pkgroot = tmp_path / "pkgroot"
    demo = pkgroot / "memo_demo_chg"
    _write(demo / "__init__.py", "")
    mod_path = _write(demo / "mod.py", "def f():\n    return 1\n")
    old = 1_000_000_000
    os.utime(mod_path, ns=(old, old))
    os.utime(demo / "__init__.py", ns=(old, old))
    mod = _load_mod(pkgroot, mod_path, f"memo_demo_chg_{tmp_path.name}")
    tracer = memo.PyTracer([pkgroot])
    tracer.start()
    try:
        assert mod.f() == 1
    finally:
        tracer.stop()
    assert memo.rel_key(mod_path, tmp_path) in tracer.record(tmp_path)
    mod_path.write_text("def f():\n    return 2\n", encoding="utf-8")
    later = time.time_ns() + 5_000_000_000
    os.utime(mod_path, ns=(later, later))
    with pytest.raises(memo.MemoUncertain):
        tracer.record(tmp_path)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_record_tracks_module_reached_through_symlinked_dir(tmp_path):
    """The cheap path pre-filter must not drop a root module imported via a symlinked directory."""
    pkgroot = tmp_path / "pkgroot"
    real = pkgroot / "memo_demo_link"
    _write(real / "__init__.py", "")
    mod_path = _write(real / "mod.py", "def g():\n    return 7\n")
    old = 1_000_000_000
    for p in (mod_path, real / "__init__.py"):
        os.utime(p, ns=(old, old))
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "memo_demo_link").symlink_to(real, target_is_directory=True)
    mod = _load_mod(other, other / "memo_demo_link" / "mod.py", f"memo_demo_link_{tmp_path.name}")
    tracer = memo.PyTracer([pkgroot])
    tracer.start()
    try:
        assert mod.g() == 7
    finally:
        tracer.stop()
    rec = tracer.record(tmp_path)
    rel = memo.rel_key(mod_path, tmp_path)
    assert rel in rec and "g" in rec[rel]["funcs"]


def test_sha_tree_selection(tmp_path):
    """sha_tree keeps os.walk(followlinks=False) semantics: hidden and
    __pycache__ dirs and dotfiles are skipped, symlinked dirs are not entered,
    a symlink to a file counts, a broken symlink does not."""
    from tbf import memo

    root = tmp_path / "data"
    (root / "sub").mkdir(parents=True)
    (root / ".hid").mkdir()
    (root / "__pycache__").mkdir()
    (root / "a.bin").write_bytes(b"a")
    (root / "sub" / "b.bin").write_bytes(b"b")
    (root / ".dot").write_bytes(b"d")
    (root / ".hid" / "h.bin").write_bytes(b"h")
    (root / "__pycache__" / "c.pyc").write_bytes(b"c")
    expect = {"a.bin", "sub/b.bin"}
    if os.name != "nt":
        other = tmp_path / "other"
        other.mkdir()
        (other / "o.bin").write_bytes(b"o")
        os.symlink(other, root / "lnkdir")
        os.symlink(other / "o.bin", root / "lnkfile")
        os.symlink(tmp_path / "missing", root / "broken")
        expect.add("lnkfile")
    got = memo.sha_tree(root)
    assert set(got) == expect
    assert list(got) == sorted(got)
    assert got["a.bin"] == memo.sha_file(root / "a.bin")


def test_workdir_files_never_indexed(tmp_path, monkeypatch):
    """static_inputs marks the workdir: its files are rehashed every time and
    never enter the stat index (the run rewrites them each time)."""
    # Age the change time too, so only the workdir rule keeps a file out.
    fake_ctime = 0 if os.name == "nt" else time.time_ns() - 10_000_000_000
    monkeypatch.setattr(memo, "_ctime_ns", lambda st: fake_ctime)
    root, files, work = _fake_root(tmp_path)
    _static(root, files, work, lib_proven=True)
    path = work / "old_output.txt"
    path.write_bytes(b"one")
    old = time.time() - 3600
    os.utime(path, (old, old))
    key = os.path.normcase(os.path.abspath(str(path)))
    memo._STAT_IDX.pop(key, None)
    assert memo.sha_file(path) == hashlib.sha256(b"one").hexdigest()
    assert key not in memo._STAT_IDX
    other = tmp_path / "outside.bin"
    other.write_bytes(b"x")
    os.utime(other, (old, old))
    memo.sha_file(other)
    assert os.path.normcase(os.path.abspath(str(other))) in memo._STAT_IDX


def test_summary_doc_cache_tracks_rewrites(tmp_path):
    """_read_summary_doc returns what merge_runner_keys wrote, and the file
    content once anything else rewrote it."""
    from tbf import cli

    work = tmp_path / "wd"
    work.mkdir()
    (work / "tbf_summary.json").write_text('{"totals": {"tests": 1, "failures": 0}}', encoding="utf-8")
    data = cli.merge_runner_keys(work, sim="ghdl", sim_version_text="v", wall_ms=1, command="c")
    assert cli._read_summary_doc(work) == json.loads(json.dumps(data))
    (work / "tbf_summary.json").write_text('{"totals": null, "error": "other writer"}', encoding="utf-8")
    assert cli._read_summary_doc(work)["error"] == "other writer"


def test_realpath_fast_path_matches_os_realpath(tmp_path):
    """memo._realpath (listing-based for plain files) equals os.path.realpath
    for plain files, files in symlinked dirs, file symlinks, chains,
    missing files and directories."""
    from tbf import memo

    real = tmp_path / "Real"
    (real / "Sub").mkdir(parents=True)
    (real / "Sub" / "File.vhd").write_text("x", encoding="utf-8")
    (real / "plain.txt").write_text("y", encoding="utf-8")
    cases = [real / "Sub" / "File.vhd", real / "plain.txt", real / "missing.vhd", real / "Sub", real]
    if os.name != "nt":
        os.symlink(real, tmp_path / "lnkdir")
        os.symlink(real / "plain.txt", tmp_path / "lnkfile")
        os.symlink(tmp_path / "lnkfile", tmp_path / "chain")
        os.symlink(tmp_path / "nowhere", tmp_path / "dangling")
        cases += [tmp_path / "lnkdir" / "Sub" / "File.vhd", tmp_path / "lnkfile", tmp_path / "chain",
                  tmp_path / "dangling", tmp_path / "lnkdir" / "plain.txt"]
    else:
        cases += [Path(str(real / "Sub" / "file.VHD"))]
    memo._REALPATH_CACHE.clear()
    memo._DIR_LISTING.clear()
    for c in cases:
        assert memo._realpath(c) == os.path.realpath(os.path.abspath(str(c))), c
