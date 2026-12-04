"""Self-checks for tbf.bisect_dd (tbf verify bisect): hunks, commit search, and simulator runs."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import pytest

import tbf.bisect_dd as bs
from tbf_cosim.sims import tbf_lib_dir
from _tbf_cli_util import first_sim, git_works, have, run_tbf

FIX = Path(__file__).resolve().parent / "data" / "bisect"


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=check,
        capture_output=True,
    )


def _repo(tmp_path: Path) -> Path:
    if not git_works():
        pytest.skip("git does not run in this environment")
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    _git(repo, "config", "core.autocrlf", "false")
    return repo


def _commit(repo: Path, files: dict[str, bytes | None], msg: str) -> str:
    gone = repo.parent / "gone"
    gone.mkdir(exist_ok=True)
    for rel, data in files.items():
        target = repo / rel
        if data is None:
            dest = gone / f"{len(list(gone.iterdir()))}-{target.name}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            target.replace(dest)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    _git(repo, "add", "-A")
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-q",
            "-m",
            msg,
        ],
        check=True,
    )
    return _git(repo, "rev-parse", "HEAD").stdout.decode().strip()


def _ten(prefix: str) -> bytes:
    return b"".join(f"{prefix}{i}\n".encode() for i in range(10))


def _history(tmp_path: Path) -> tuple[Path, list[str]]:
    """c0..c5. c3 rewrites three regions of top.vhd (one carries BUG) and adds extra.vhd."""
    repo = _repo(tmp_path)
    top = _ten("L")
    shas = []
    shas.append(_commit(repo, {"top.vhd": top, "pkg.vhd": _ten("P")}, "c0"))
    shas.append(_commit(repo, {"pkg.vhd": _ten("Q")}, "c1"))
    shas.append(_commit(repo, {"pkg.vhd": _ten("R")}, "c2"))
    lines = top.splitlines(keepends=True)
    lines[1] = b"L1-edit\n"
    lines[4] = b"L4 BUG\n"
    lines[8] = b"L8-edit\n"
    shas.append(
        _commit(
            repo,
            {"top.vhd": b"".join(lines), "extra.vhd": b"extra\n"},
            "c3",
        )
    )
    shas.append(_commit(repo, {"pkg.vhd": _ten("S")}, "c4"))
    shas.append(_commit(repo, {"pkg.vhd": _ten("T")}, "c5"))
    return repo, shas


def _bug_probe(wt: Path) -> bs.Probe:
    data = (wt / "top.vhd").read_bytes()
    if b"BUG" in data:
        return bs.Probe(bs.FAIL, 1, 0.0, "bug")
    return bs.Probe(bs.PASS, 0, 0.0, "ok")


def _six_hunks() -> list[bs.Hunk]:
    hunks: list[bs.Hunk] = []
    for name in ("a.vhd", "b.vhd"):
        old_lines = [f"{name}-{i}\n".encode() for i in range(12)]
        new_lines = list(old_lines)
        for n in (1, 5, 9):
            new_lines[n] = f"{name}-{n}-edit\n".encode()
        hunks.extend(
            bs.hunks_from_bytes(name, b"".join(old_lines), b"".join(new_lines), len(hunks))
        )
    assert [h.index for h in hunks] == [0, 1, 2, 3, 4, 5]
    return hunks


def _phase2_subsets(log: list[dict]) -> list[tuple]:
    return [tuple(entry["subset"]) for entry in log if entry.get("phase") == 2]


def _alu_tb() -> tuple[bytes, bytes]:
    # Normalise CRLF so a Windows checkout with core.autocrlf builds the same history.
    alu = (FIX / "bis_alu.vhd").read_bytes().replace(b"\r\n", b"\n")
    tb = (FIX / "tb_bisect_demo.vhd").read_bytes().replace(b"\r\n", b"\n")
    return alu, tb


def _sim_history(tmp_path: Path, alu0: bytes) -> tuple[Path, list[str]]:
    alu, tb = _alu_tb()
    alu = alu0
    repo = _repo(tmp_path)
    c0 = _commit(repo, {"bis_alu.vhd": alu, "tb_bisect_demo.vhd": tb}, "c0")
    c1_alu = alu.replace(b"  -- region: max\n", b"  -- region: max\n  -- tidy\n", 1)
    assert c1_alu != alu
    c1 = _commit(repo, {"bis_alu.vhd": c1_alu}, "c1")
    c2_alu = c1_alu.replace(
        b"architecture RTL of bis_alu is\nbegin\n",
        b"architecture RTL of bis_alu is\n"
        b"  constant K_OFF : unsigned(7 downto 0) := to_unsigned(1, 8);\n"
        b"begin\n",
        1,
    )
    c2_alu = c2_alu.replace(b"  dif <= a - b;\n", b"  dif <= a - b + K_OFF;\n", 1)
    c2_alu = c2_alu.replace(b"  -- region: parity\n", b"  -- region: parity bit\n", 1)
    c2 = _commit(repo, {"bis_alu.vhd": c2_alu}, "c2")
    c3_alu = c2_alu.replace(b"  -- region: sum\n", b"  -- region: adder\n", 1)
    c3 = _commit(repo, {"bis_alu.vhd": c3_alu}, "c3")
    return repo, [c0, c1, c2, c3]


def _verify_has_bisect() -> bool:
    from tbf.cli import build_parser

    for action in build_parser()._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        verify = action.choices.get("verify")
        if verify is None:
            continue
        for sub in verify._actions:
            if isinstance(sub, argparse._SubParsersAction) and "bisect" in sub.choices:
                return True
    return False


def test_hunks_from_bytes_three_regions_and_materialize():
    old_lines = [f"L{i}\n".encode() for i in range(9)]
    new_lines = list(old_lines)
    new_lines[1] = b"L1-new\n"
    new_lines[4] = b"L4-new\n"
    new_lines[7] = b"L7-new\n"
    old = b"".join(old_lines)
    new = b"".join(new_lines)
    hunks = bs.hunks_from_bytes("x.vhd", old, new, 0)
    assert [h.kind for h in hunks] == ["edit", "edit", "edit"]
    assert [h.old_start for h in hunks] == [1, 4, 7]
    parent = {"x.vhd": old}
    assert bs.materialize(parent, hunks, hunks)["x.vhd"] == new
    assert bs.materialize(parent, hunks, [])["x.vhd"] == old
    assert bs.materialize(parent, hunks, [hunks[1]])["x.vhd"] == b"".join(
        old_lines[:4] + [b"L4-new\n"] + old_lines[5:]
    )

    bare_old = b"a\nb\nc"
    bare_new = b"a\nB\nc"
    bare = bs.hunks_from_bytes("bare.vhd", bare_old, bare_new, 0)
    bare_parent = {"bare.vhd": bare_old}
    assert bs.materialize(bare_parent, bare, bare)["bare.vhd"] == bare_new
    assert bs.materialize(bare_parent, bare, [])["bare.vhd"] == bare_old


def test_add_delete_binary_hunks():
    added = b"fresh\n"
    add = bs.hunks_from_bytes("n.vhd", None, added, 0)
    assert len(add) == 1 and add[0].kind == "add"
    assert bs.materialize({"n.vhd": None}, add, add)["n.vhd"] == added

    old = b"gone\n"
    delete = bs.hunks_from_bytes("n.vhd", old, None, 0)
    assert len(delete) == 1 and delete[0].kind == "delete"
    assert bs.materialize({"n.vhd": old}, delete, delete)["n.vhd"] is None

    binary = bs.hunks_from_bytes("n.bin", b"a\0b", b"c\0d", 0)
    assert len(binary) == 1 and binary[0].kind == "binary"
    assert bs.materialize({"n.bin": b"a\0b"}, binary, binary)["n.bin"] == b"c\0d"


def test_unified_patch_headers():
    patch = bs.unified_patch({"x.vhd": b"old\n"}, {"x.vhd": b"new\n"})
    assert "+++ b/x.vhd" in patch
    assert "new" in patch
    added = bs.unified_patch({"x.vhd": None}, {"x.vhd": b"new\n"})
    assert "/dev/null" in added


def _probe_fail_from(boundary: int):
    def probe_rev(sha: str) -> bs.Probe:
        index = int(sha[1:])
        if index < boundary:
            return bs.Probe(bs.PASS, 0, 0.0, "")
        return bs.Probe(bs.FAIL, 1, 0.0, "")

    return probe_rev


def test_bisect_commits_finds_boundary_within_six_probes():
    commits = [f"c{i}" for i in range(10)]
    log: list[dict] = []
    status, first, candidates, _message = bs.bisect_commits(commits, _probe_fail_from(6), log)
    assert status == "found"
    assert first == "c6"
    assert candidates == []
    assert len(log) <= 6


def _probe_skip(skip: set[int], first_bad: int):
    def probe_rev(sha: str) -> bs.Probe:
        index = int(sha[1:])
        if index in skip:
            return bs.Probe(bs.SKIP, None, 0.0, "skip")
        if index < first_bad:
            return bs.Probe(bs.PASS, 0, 0.0, "")
        return bs.Probe(bs.FAIL, 1, 0.0, "")

    return probe_rev


def test_bisect_commits_skip_next_to_boundary_is_ambiguous():
    # c5 cannot be tested and sits right before the first FAIL, so the first
    # bad commit is c5 or c6 (git bisect says the same).
    commits = [f"c{i}" for i in range(10)]
    log: list[dict] = []
    status, first, candidates, _message = bs.bisect_commits(commits, _probe_skip({5}, 6), log)
    assert status == "ambiguous"
    assert first is None
    assert candidates == ["c5", "c6"]


def test_bisect_commits_skip_away_from_boundary_still_found():
    commits = [f"c{i}" for i in range(10)]
    log: list[dict] = []
    status, first, _candidates, _message = bs.bisect_commits(commits, _probe_skip({4}, 6), log)
    assert status == "found"
    assert first == "c6"
    assert any(entry["verdict"] == bs.SKIP for entry in log)


def test_bisect_commits_skip_span_is_ambiguous():
    commits = [f"c{i}" for i in range(10)]
    log: list[dict] = []

    def probe_rev(sha: str) -> bs.Probe:
        index = int(sha[1:])
        if 1 <= index <= 8:
            return bs.Probe(bs.SKIP, None, 0.0, "skip")
        if index < 6:
            return bs.Probe(bs.PASS, 0, 0.0, "")
        return bs.Probe(bs.FAIL, 1, 0.0, "")

    status, first, candidates, _message = bs.bisect_commits(commits, probe_rev, log)
    assert status == "ambiguous"
    assert first is None
    assert candidates == [f"c{i}" for i in range(1, 10)]


def test_bisect_commits_endpoint_verdicts():
    commits = [f"c{i}" for i in range(10)]

    def run(probe_rev):
        return bs.bisect_commits(commits, probe_rev, [])

    status, first, _c, _m = run(lambda _sha: bs.Probe(bs.PASS, 0, 0.0, ""))
    assert (status, first) == ("no-failure", None)

    def good_fails(sha: str) -> bs.Probe:
        if sha == "c0":
            return bs.Probe(bs.FAIL, 1, 0.0, "bad good")
        return bs.Probe(bs.PASS, 0, 0.0, "")

    status, first, _c, _m = run(good_fails)
    assert (status, first) == ("good-fails", None)

    status, first, _c, _m = run(lambda _sha: bs.Probe(bs.FLAKY, None, 0.0, ""))
    assert (status, first) == ("flaky", None)

    status, first, _c, _m = run(lambda _sha: bs.Probe(bs.SKIP, None, 0.0, "nope"))
    assert (status, first) == ("error", None)


def test_exit_code_mapping():
    assert bs.exit_code("found") == 0
    for status in ("no-failure", "good-fails", "flaky", "ambiguous"):
        assert bs.exit_code(status) == 1
    assert bs.exit_code("error") == 2


def test_minimize_hunks_single_needed():
    hunks = _six_hunks()
    log: list[dict] = []

    def test_subset(sub):
        ids = {h.index for h in sub}
        if 3 in ids:
            return bs.Probe(bs.FAIL, 1, 0.0, "fail")
        return bs.Probe(bs.PASS, 0, 0.0, "ok")

    got = bs.minimize_hunks(hunks, test_subset, log)
    assert [h.index for h in got] == [3]
    subsets = _phase2_subsets(log)
    assert len(subsets) == len(set(subsets))
    assert () not in subsets
    assert tuple(range(6)) not in subsets


def test_minimize_hunks_joint_with_skip():
    hunks = _six_hunks()
    log: list[dict] = []

    def test_subset(sub):
        ids = {h.index for h in sub}
        if 4 in ids and 1 not in ids:
            return bs.Probe(bs.SKIP, None, 0.0, "compile")
        if 1 in ids and 4 in ids:
            return bs.Probe(bs.FAIL, 1, 0.0, "fail")
        return bs.Probe(bs.PASS, 0, 0.0, "ok")

    got = bs.minimize_hunks(hunks, test_subset, log)
    assert [h.index for h in got] == [1, 4]
    subsets = _phase2_subsets(log)
    assert len(subsets) == len(set(subsets))
    assert () not in subsets
    assert tuple(range(6)) not in subsets


def test_run_bisect_fake_probe_finds_c3(tmp_path: Path):
    repo, shas = _history(tmp_path)
    c0, _c1, _c2, c3, _c4, c5 = shas
    out = tmp_path / "out"
    result = bs.run_bisect(
        "tb_x",
        "ghdl",
        c0,
        c5,
        repo=repo,
        out_dir=out,
        probe=_bug_probe,
    )
    assert result.status == "found"
    assert result.first_bad == c3
    assert result.hunks_total == 4
    assert len(result.minimal) == 1
    assert b"BUG" in b"".join(result.minimal[0].new_lines)
    assert "BUG" in result.minimal_patch
    assert (out / "report.json").is_file()
    assert (out / "minimal.patch").is_file()
    report = json.loads((out / "report.json").read_bytes())
    assert report["first_bad"] == c3
    listed = _git(repo, "worktree", "list", "--porcelain").stdout.decode()
    assert str((out / "wt").resolve()) not in listed
    assert not (out / "wt").exists()
    assert any((out / "aside").iterdir())


def test_run_bisect_keep_worktree_reused(tmp_path: Path):
    repo, shas = _history(tmp_path)
    c0, _c1, _c2, c3, _c4, c5 = shas
    out = tmp_path / "out"
    result = bs.run_bisect(
        "tb_x",
        "ghdl",
        c0,
        c5,
        repo=repo,
        out_dir=out,
        probe=_bug_probe,
        keep_worktree=True,
    )
    assert result.status == "found" and result.first_bad == c3
    assert (out / "wt").is_dir()
    head = _git(out / "wt", "rev-parse", "HEAD").stdout.decode().strip()
    parent = _git(repo, "rev-parse", f"{c3}^").stdout.decode().strip()
    assert head == parent
    again = bs.run_bisect(
        "tb_x",
        "ghdl",
        c0,
        c5,
        repo=repo,
        out_dir=out,
        probe=_bug_probe,
        keep_worktree=True,
    )
    assert again.status == "found" and again.first_bad == c3
    assert (out / "wt").is_dir()


def test_run_bisect_good_not_ancestor(tmp_path: Path):
    repo, shas = _history(tmp_path)
    c0, c5 = shas[0], shas[5]
    result = bs.run_bisect(
        "tb_x",
        "ghdl",
        c5,
        c0,
        repo=repo,
        out_dir=tmp_path / "out",
        probe=_bug_probe,
    )
    assert result.status == "error"


def test_run_bisect_hunks_disabled(tmp_path: Path):
    repo, shas = _history(tmp_path)
    result = bs.run_bisect(
        "tb_x",
        "ghdl",
        shas[0],
        shas[5],
        repo=repo,
        out_dir=tmp_path / "out",
        probe=_bug_probe,
        hunks=False,
    )
    assert result.status == "found"
    assert result.minimal == []
    assert not any(entry.get("phase") == 2 for entry in result.probes)


@pytest.mark.parametrize("sim", ["ghdl", "nvc", "fork", "questa"])
def test_rel_src_bisect(tmp_path: Path, sim: str):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    alu, _tb = _alu_tb()
    repo, shas = _sim_history(tmp_path, alu)
    result = bs.run_bisect(
        "tb_bisect_demo",
        sim,
        shas[0],
        shas[3],
        repo=repo,
        rel_src=["bis_alu.vhd", "tb_bisect_demo.vhd"],
        out_dir=tmp_path / "out",
        timeout_s=300,
    )
    assert result.status == "found"
    assert result.first_bad == shas[2]
    assert result.hunks_total == 3
    assert len(result.minimal) == 2
    blob = b"".join(line for hunk in result.minimal for line in hunk.new_lines)
    assert b"K_OFF" in blob
    assert all(b"K_OFF" in b"".join(hunk.new_lines) for hunk in result.minimal)
    assert any(
        entry.get("phase") == 2 and entry.get("verdict") == bs.SKIP for entry in result.probes
    )


def _one_sim() -> str | None:
    return first_sim(("nvc", "ghdl", "fork", "questa"))


def test_rel_src_no_failure(tmp_path: Path):
    sim = _one_sim()
    if sim is None:
        pytest.skip("no simulator")
    alu, _tb = _alu_tb()
    repo, shas = _sim_history(tmp_path, alu)
    result = bs.run_bisect(
        "tb_bisect_demo",
        sim,
        shas[0],
        shas[1],
        repo=repo,
        rel_src=["bis_alu.vhd", "tb_bisect_demo.vhd"],
        out_dir=tmp_path / "out",
        timeout_s=300,
    )
    assert result.status == "no-failure"


def test_rel_src_good_fails(tmp_path: Path):
    sim = _one_sim()
    if sim is None:
        pytest.skip("no simulator")
    alu, _tb = _alu_tb()
    broken = alu.replace(b"  dif <= a - b;\n", b"  dif <= a - b + 1;\n", 1)
    repo, shas = _sim_history(tmp_path, broken)
    result = bs.run_bisect(
        "tb_bisect_demo",
        sim,
        shas[0],
        shas[3],
        repo=repo,
        rel_src=["bis_alu.vhd", "tb_bisect_demo.vhd"],
        out_dir=tmp_path / "out",
        timeout_s=300,
    )
    assert result.status == "good-fails"


def _timeout_1200(fn):
    try:
        import pytest_timeout  # noqa: F401
    except ImportError:
        return fn
    return pytest.mark.timeout(1200)(fn)


@_timeout_1200
def test_commit_mode_own_tbf(tmp_path: Path):
    if not git_works():
        pytest.skip("git does not run in this environment")
    if not (tbf_lib_dir() / ".git").exists():
        pytest.skip("tbf checkout has no .git")
    sim = first_sim(("nvc", "ghdl", "fork", "questa"))
    if sim is None:
        pytest.skip("no simulator")
    alu, tb = _alu_tb()
    combined = alu + b"\n" + tb
    bad_text = combined.replace(b"  dif <= a - b;\n", b"  dif <= a - b + 1;\n", 1)
    bad_text = bad_text.replace(b"  -- region: max\n", b"  -- region: maximum\n", 1)
    clone = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "-q", "--no-checkout", "--shared", str(tbf_lib_dir()), str(clone)],
        check=True,
    )
    head = _git(tbf_lib_dir(), "rev-parse", "HEAD").stdout.decode().strip()
    _git(clone, "checkout", "-q", "--detach", head)
    _git(clone, "config", "core.autocrlf", "false")
    good = _commit(clone, {"examples/tb_bisect_demo.vhd": combined}, "good demo")
    bad = _commit(clone, {"examples/tb_bisect_demo.vhd": bad_text}, "bad demo")
    result = bs.run_bisect(
        "tb_bisect_demo",
        sim,
        good,
        bad,
        repo=clone,
        out_dir=tmp_path / "out",
        timeout_s=900,
    )
    assert result.status == "found"
    assert result.first_bad == bad
    assert len(result.minimal) == 1
    assert b"+ 1" in b"".join(result.minimal[0].new_lines)


def test_cli_bisect_parse():
    from tbf.cli import build_parser

    args = build_parser().parse_args(
        ["verify", "bisect", "tb_x", "--sim", "nvc", "--good", "A", "--bad", "B"]
    )
    assert args.verify_cmd == "bisect"
    assert args.good == "A"
    assert args.bad == "B"
    with pytest.raises(SystemExit):
        build_parser().parse_args(["bisect", "tb_x"])
    assert _verify_has_bisect()


def test_cli_bisect_json_end_to_end(tmp_path: Path):
    sim = first_sim(("nvc", "ghdl", "fork", "questa"))
    if sim is None:
        pytest.skip("no simulator")
    repo, commits = _sim_history(tmp_path, _alu_tb()[0])
    out = tmp_path / "cli-out"
    proc = run_tbf([
        "verify", "bisect", "tb_bisect_demo", "--sim", sim,
        "--good", commits[0], "--bad", commits[-1], "--repo", str(repo),
        "--src", "bis_alu.vhd", "--src", "tb_bisect_demo.vhd",
        "-o", str(out), "--format", "json",
    ])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    (res,) = data["results"]
    assert res["status"] == "found"
    assert res["first_bad"] == commits[2]
    assert len(res["minimal"]) == 2
    assert (out / "minimal.patch").read_text(encoding="utf-8").count("K_OFF") == 2


def test_cli_bisect_no_failure_exit_1(tmp_path: Path):
    sim = first_sim(("nvc", "ghdl", "fork", "questa"))
    if sim is None:
        pytest.skip("no simulator")
    repo, commits = _sim_history(tmp_path, _alu_tb()[0])
    proc = run_tbf([
        "verify", "bisect", "tb_bisect_demo", "--sim", sim,
        "--good", commits[0], "--bad", commits[1], "--repo", str(repo),
        "--src", "bis_alu.vhd", "--src", "tb_bisect_demo.vhd",
        "-o", str(tmp_path / "o"),
    ])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "status=no-failure" in proc.stdout


def test_probe_repeat_mixed_is_flaky(tmp_path: Path, monkeypatch):
    verdicts = iter([bs.FAIL, bs.PASS, bs.FAIL])

    def fake_one(cmd, cwd, env, timeout_s):
        v = next(verdicts)
        return bs.Probe(v, 0 if v == bs.PASS else 1, 0.01, v)

    monkeypatch.setattr(bs, "_one_probe", fake_one)
    wt = tmp_path / "wt"
    (wt / "x").mkdir(parents=True)
    (wt / "x" / "a.vhd").write_bytes(b"-- a\n")
    probe = bs.make_tbf_probe("tb_x", "nvc", base=tmp_path, rel_src=["x/a.vhd"], repeat=3)
    got = probe(wt)
    assert got.verdict == bs.FLAKY


def test_run_bisect_flaky_bad_end(tmp_path: Path):
    repo = _repo(tmp_path)
    c0 = _commit(repo, {"top.vhd": b"ok\n"}, "c0")
    c1 = _commit(repo, {"top.vhd": b"BUG\n"}, "c1")

    def probe(wt: Path) -> bs.Probe:
        if b"BUG" in (wt / "top.vhd").read_bytes():
            return bs.Probe(bs.FLAKY, None, 0.0, "verdicts ['FAIL', 'PASS']")
        return bs.Probe(bs.PASS, 0, 0.0, "")

    res = bs.run_bisect("tb_x", "ghdl", c0, c1, repo=repo, out_dir=tmp_path / "out", probe=probe)
    assert res.status == "flaky"
    assert bs.exit_code(res.status) == 1

