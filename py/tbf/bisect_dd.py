"""Commit bisect and hunk-level delta debugging for ``tbf verify bisect``."""

from __future__ import annotations

import difflib
import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from tbf._common import emit_format, move_aside, repo_root
from tbf.shrink import ddmin
from tbf_cosim.sims import tbf_lib_dir, tbf_relpath

__all__ = [
    "PASS",
    "FAIL",
    "SKIP",
    "FLAKY",
    "rev_parse",
    "subject",
    "first_parent",
    "is_ancestor",
    "commit_range",
    "changed_paths",
    "blob",
    "Hunk",
    "hunks_from_bytes",
    "split_hunks",
    "materialize",
    "unified_patch",
    "apply_tree",
    "Probe",
    "Worktree",
    "make_tbf_probe",
    "BisectResult",
    "bisect_commits",
    "minimize_hunks",
    "run_bisect",
    "human_lines",
    "exit_code",
    "repro_line",
    "cmd_bisect",
]

PASS = "PASS"
FAIL = "FAIL"
SKIP = "SKIP"
FLAKY = "FLAKY"


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git(repo: Path, *args: str, check: bool = True) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        env=_git_env(),
    )
    if check and proc.returncode != 0:
        err = proc.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"git {' '.join(args)}: {err}")
    return proc.stdout


def rev_parse(repo: Path, ref: str) -> str:
    out = _git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
    return out.decode().strip()


def subject(repo: Path, sha: str) -> str:
    out = _git(repo, "log", "-1", "--format=%s", sha)
    return out.decode(errors="replace").strip()


def first_parent(repo: Path, sha: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", f"{sha}^1"],
        capture_output=True,
        env=_git_env(),
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    return proc.stdout.decode().strip()


def is_ancestor(repo: Path, a: str, b: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", a, b],
        capture_output=True,
        env=_git_env(),
    )
    return proc.returncode == 0


def commit_range(repo: Path, good: str, bad: str) -> list[str]:
    if not is_ancestor(repo, good, bad):
        raise ValueError(f"good {good} is not an ancestor of bad {bad}")
    out = _git(
        repo,
        "rev-list",
        "--first-parent",
        "--ancestry-path",
        "--reverse",
        f"{good}..{bad}",
    )
    shas = [line.strip() for line in out.decode().splitlines() if line.strip()]
    if not shas:
        raise ValueError("good and bad are the same commit")
    good_full = rev_parse(repo, good)
    return [good_full] + shas


def changed_paths(repo: Path, a: str, b: str) -> list[str]:
    out = _git(repo, "diff", "--no-renames", "--name-only", "-z", a, b)
    paths = []
    for raw in out.split(b"\0"):
        if not raw:
            continue
        paths.append(raw.decode("utf-8"))
    return sorted(paths)


def blob(repo: Path, sha: str, path: str) -> bytes | None:
    spec = f"{sha}:{path}"
    probe = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", spec],
        capture_output=True,
        env=_git_env(),
    )
    if probe.returncode != 0:
        return None
    return _git(repo, "cat-file", "blob", spec)


@dataclass(frozen=True)
class Hunk:
    index: int
    path: str
    kind: str
    old_start: int
    old_end: int
    new_start: int
    new_end: int
    new_lines: tuple[bytes, ...] = ()
    old_lines: tuple[bytes, ...] = ()
    whole: bytes | None = None

    def describe(self) -> str:
        if self.kind == "edit":
            removed = self.old_end - self.old_start
            added = self.new_end - self.new_start
            if removed == 0:
                return f"{self.path}: +{added} after line {self.old_start}"
            return f"{self.path}:{self.old_start + 1}-{self.old_end} -{removed} +{added}"
        return f"{self.path} ({self.kind})"

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "path": self.path,
            "kind": self.kind,
            "line": self.old_start + 1,
            "removed": self.old_end - self.old_start,
            "added": self.new_end - self.new_start,
            "describe": self.describe(),
        }


def hunks_from_bytes(
    path: str,
    old: bytes | None,
    new: bytes | None,
    start_index: int,
) -> list[Hunk]:
    if old is None and new is not None:
        return [
            Hunk(
                index=start_index,
                path=path,
                kind="add",
                old_start=0,
                old_end=0,
                new_start=0,
                new_end=len(new.splitlines()),
                whole=new,
            )
        ]
    if new is None and old is not None:
        return [
            Hunk(
                index=start_index,
                path=path,
                kind="delete",
                old_start=0,
                old_end=len(old.splitlines()),
                new_start=0,
                new_end=0,
            )
        ]
    old_b = old if old is not None else b""
    new_b = new if new is not None else b""
    if b"\0" in old_b[:8000] or b"\0" in new_b[:8000]:
        return [
            Hunk(
                index=start_index,
                path=path,
                kind="binary",
                old_start=0,
                old_end=0,
                new_start=0,
                new_end=0,
                whole=new,
            )
        ]
    a = old_b.splitlines(keepends=True)
    b = new_b.splitlines(keepends=True)
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    hunks: list[Hunk] = []
    index = start_index
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        hunks.append(
            Hunk(
                index=index,
                path=path,
                kind="edit",
                old_start=i1,
                old_end=i2,
                new_start=j1,
                new_end=j2,
                new_lines=tuple(b[j1:j2]),
                old_lines=tuple(a[i1:i2]),
            )
        )
        index += 1
    return hunks


def split_hunks(
    repo: Path, parent: str, bad: str
) -> tuple[list[Hunk], dict[str, bytes | None]]:
    hunks: list[Hunk] = []
    parent_blobs: dict[str, bytes | None] = {}
    for path in changed_paths(repo, parent, bad):
        old = blob(repo, parent, path)
        new = blob(repo, bad, path)
        parent_blobs[path] = old
        hunks.extend(hunks_from_bytes(path, old, new, len(hunks)))
    return hunks, parent_blobs


def materialize(
    parent_blobs: dict,
    hunks: list[Hunk],
    selected,
) -> dict[str, bytes | None]:
    chosen = {h.index for h in selected}
    result: dict[str, bytes | None] = {}
    for path, base in parent_blobs.items():
        path_hunks = [h for h in hunks if h.path == path and h.index in chosen]
        if not path_hunks:
            result[path] = base
            continue
        special = [h for h in path_hunks if h.kind in ("add", "binary")]
        if special:
            result[path] = special[-1].whole
            continue
        if any(h.kind == "delete" for h in path_hunks):
            result[path] = None
            continue
        lines = list(base.splitlines(keepends=True)) if base is not None else []
        ordered = sorted(path_hunks, key=lambda h: (h.old_start, h.index), reverse=True)
        for h in ordered:
            lines[h.old_start : h.old_end] = list(h.new_lines)
        result[path] = b"".join(lines)
    return result


def _ensure_nl(line: str) -> str:
    if line.endswith("\n"):
        return line
    return line + "\n"


def unified_patch(parent_blobs: dict, contents: dict) -> str:
    chunks: list[str] = []
    for path in sorted(contents):
        old = parent_blobs.get(path)
        new = contents[path]
        if new == old:
            continue
        old_text = "" if old is None else old.decode("utf-8", errors="replace")
        new_text = "" if new is None else new.decode("utf-8", errors="replace")
        fromfile = ("a/" + path) if old is not None else "/dev/null"
        tofile = ("b/" + path) if new is not None else "/dev/null"
        diff = difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=fromfile,
            tofile=tofile,
        )
        for line in diff:
            chunks.append(_ensure_nl(line))
    return "".join(chunks)


def apply_tree(worktree: Path, contents: dict, aside_dir: Path) -> None:
    for path, data in contents.items():
        target = worktree / path
        if data is None:
            if target.exists():
                dest = (
                    aside_dir
                    / time.strftime("%Y%m%d%H%M%S")
                    / uuid.uuid4().hex[:8]
                    / path
                )
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.replace(target, dest)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.read_bytes() == data:
            continue
        target.write_bytes(data)


def _clip_detail(text: str) -> str:
    lines = text.splitlines()
    for line in lines:
        stripped = line.strip()
        low = stripped.lower()
        if "[FAIL]" in stripped or "error:" in low or "TBF RESULT FAIL" in stripped:
            return stripped[:200]
    for line in reversed(lines):
        stripped = line.strip()
        if stripped.startswith("tbf:"):
            return stripped[:200]
    return ""


@dataclass
class Probe:
    verdict: str
    rc: int | None
    wall_s: float
    detail: str = ""


def _one_probe(
    cmd: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout_s: float,
) -> Probe:
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        wall = time.perf_counter() - t0
        return Probe(SKIP, None, wall, f"timeout after {timeout_s:g}s")
    wall = time.perf_counter() - t0
    if proc.returncode == 0:
        verdict = PASS
    elif proc.returncode == 1:
        verdict = FAIL
    else:
        verdict = SKIP
    detail = _clip_detail((proc.stdout or "") + "\n" + (proc.stderr or ""))
    return Probe(verdict, proc.returncode, wall, detail)


class Worktree:
    """Disposable git worktree rooted at ``base / 'wt'``."""

    def __init__(self, repo: Path, base: Path, start: str) -> None:
        self.repo = repo
        self.base = base
        self.path = base / "wt"
        self.aside = base / "aside"
        base.mkdir(parents=True, exist_ok=True)
        _git(repo, "worktree", "prune")
        reused = False
        if self.path.exists():
            if _listed_worktree(repo, self.path):
                reused = True
            else:
                move_aside(self.path)
        if not reused:
            _git(
                repo,
                "worktree",
                "add",
                "--detach",
                "--force",
                str(self.path),
                start,
            )
        for name in ("tbf-cache", "tbf-elab-cache"):
            src = base / "cache" / name
            dst = self.path / "build" / name
            if src.is_dir() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(src, dst)

    def checkout(self, sha: str) -> None:
        _git(self.path, "checkout", "--force", "--quiet", "--detach", sha)
        out = _git(self.path, "ls-files", "--others", "--exclude-standard", "-z")
        for raw in out.split(b"\0"):
            if not raw:
                continue
            rel = raw.decode("utf-8", errors="replace")
            src = self.path / rel
            if not src.exists():
                continue
            dest = (
                self.aside
                / time.strftime("%Y%m%d%H%M%S")
                / uuid.uuid4().hex[:8]
                / rel
            )
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dest)

    def close(self, keep: bool = False) -> None:
        for name in ("tbf-cache", "tbf-elab-cache"):
            src = self.path / "build" / name
            dst = self.base / "cache" / name
            if src.is_dir() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(src, dst)
        if keep:
            return
        dest = self.aside / (
            f"wt-{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
        )
        self.aside.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            os.replace(self.path, dest)
        try:
            _git(self.repo, "worktree", "prune")
        except RuntimeError:
            pass


def _listed_worktree(repo: Path, path: Path) -> bool:
    out = _git(repo, "worktree", "list", "--porcelain")
    target = path.resolve()
    for line in out.decode(errors="replace").splitlines():
        if line.startswith("worktree "):
            listed = Path(line[9:]).resolve()
            if listed == target:
                return True
    return False


def make_tbf_probe(
    tb: str,
    sim: str,
    *,
    base: Path,
    generics: dict | None = None,
    rel_src: list[str] | None = None,
    timeout_s: float = 600.0,
    repeat: int = 1,
) -> Callable[[Path], Probe]:
    def probe(wt: Path) -> Probe:
        env = dict(os.environ)
        env["TBF_WAVE"] = "0"
        env.setdefault("HOME", str(Path.home()))
        if rel_src:
            env["PYTHONPATH"] = str(tbf_lib_dir() / "py")
            workdir = base / "run" / sim / tb
            cmd = [
                sys.executable,
                "-m",
                "tbf",
                "run",
                tb,
                "--sim",
                sim,
                "--workdir",
                str(workdir),
            ]
            for rel in rel_src:
                cmd.extend(["--src", str(wt / rel)])
            cwd = repo_root()
            for rel in rel_src:
                if not (wt / rel).is_file():
                    return Probe(SKIP, None, 0.0, f"missing source {rel}")
        else:
            py = wt / tbf_relpath("py")
            for cand in (wt / "py", wt / "lib" / "tbf" / "py"):
                if (cand / "tbf" / "cli.py").is_file():
                    py = cand
                    break
            if not (py / "tbf" / "cli.py").is_file():
                return Probe(SKIP, None, 0.0, f"no {tbf_relpath('py')}/tbf at this commit")
            env["PYTHONPATH"] = str(py)
            workdir = wt / "build" / "bisect-run" / sim / tb
            cmd = [
                sys.executable,
                "-m",
                "tbf",
                "run",
                tb,
                "--sim",
                sim,
                "--workdir",
                str(workdir),
            ]
            cwd = wt
        if generics:
            for key in sorted(generics):
                cmd.extend(["-g", f"{key}={generics[key]}"])
        attempts = max(1, repeat)
        verdicts: list[str] = []
        probes: list[Probe] = []
        for _ in range(attempts):
            one = _one_probe(cmd, cwd, env, timeout_s)
            verdicts.append(one.verdict)
            probes.append(one)
        wall = sum(p.wall_s for p in probes)
        fail = next((p for p in probes if p.verdict == FAIL), None)
        detail = fail.detail if fail is not None else probes[0].detail
        if all(v == verdicts[0] for v in verdicts):
            verdict = verdicts[0]
            rc = probes[0].rc
        elif SKIP in verdicts:
            verdict = SKIP
            rc = next((p.rc for p in probes if p.verdict == SKIP), None)
        else:
            verdict = FLAKY
            detail = f"verdicts {verdicts}"
            rc = None
        return Probe(verdict, rc, wall, detail)

    return probe


@dataclass
class BisectResult:
    status: str
    tb: str
    sim: str
    good: str
    bad: str
    commits: int = 0
    first_bad: str | None = None
    first_bad_subject: str = ""
    parent: str | None = None
    candidates: list[str] = field(default_factory=list)
    hunks_total: int = 0
    minimal: list[Hunk] = field(default_factory=list)
    minimal_patch: str = ""
    probes: list[dict] = field(default_factory=list)
    phase1_s: float = 0.0
    phase2_s: float = 0.0
    message: str = ""
    out_dir: str = ""

    def to_dict(self) -> dict:
        data = asdict(self)
        data["minimal"] = [h.to_dict() for h in self.minimal]
        data["probe_count"] = len(self.probes)
        data["phase2_probes"] = sum(1 for p in self.probes if p.get("phase") == 2)
        return data


def bisect_commits(
    commits: list[str],
    probe_rev,
    log: list[dict],
) -> tuple[str, str | None, list[str], str]:
    cache: dict[int, Probe] = {}

    def probe_at(index: int) -> Probe:
        if index not in cache:
            sha = commits[index]
            probed = probe_rev(sha)
            cache[index] = probed
            log.append(
                {
                    "phase": 1,
                    "rev": sha,
                    "verdict": probed.verdict,
                    "wall_s": round(probed.wall_s, 3),
                    "detail": probed.detail,
                }
            )
        return cache[index]

    good = commits[0]
    bad = commits[-1]
    pg = probe_at(0)
    if pg.verdict == FAIL:
        return ("good-fails", None, [], f"good {good[:12]} already fails: {pg.detail}")
    if pg.verdict == FLAKY:
        return ("flaky", None, [], f"good {good[:12]} is flaky")
    if pg.verdict == SKIP:
        return ("error", None, [], f"good {good[:12]} could not be tested: {pg.detail}")
    pb = probe_at(len(commits) - 1)
    if pb.verdict == PASS:
        return ("no-failure", None, [], f"bad {bad[:12]} passes; nothing to bisect")
    if pb.verdict == FLAKY:
        return ("flaky", None, [], f"bad {bad[:12]} is flaky")
    if pb.verdict == SKIP:
        return ("error", None, [], f"bad {bad[:12]} could not be tested: {pb.detail}")
    lo = 0
    hi = len(commits) - 1
    skipped: set[int] = set()
    while hi - lo > 1:
        mid = (lo + hi) // 2
        order = sorted(range(lo + 1, hi), key=lambda i: (abs(i - mid), i))
        pick = next((i for i in order if i not in skipped), None)
        if pick is None:
            span = commits[lo + 1 : hi + 1]
            return (
                "ambiguous",
                None,
                span,
                f"{hi - lo - 1} untestable commit(s) between {commits[lo][:12]} and {commits[hi][:12]}",
            )
        probed = probe_at(pick)
        if probed.verdict == PASS:
            lo = pick
        elif probed.verdict == FAIL:
            hi = pick
        else:
            skipped.add(pick)
    return ("found", commits[hi], [], "")


def minimize_hunks(
    hunks: list[Hunk],
    test_subset,
    log: list[dict],
) -> list[Hunk]:
    memo: dict[frozenset, str] = {
        frozenset(h.index for h in hunks): FAIL,
        frozenset(): PASS,
    }

    def interesting(sub) -> bool:
        key = frozenset(h.index for h in sub)
        if key not in memo:
            probed = test_subset(sub)
            memo[key] = probed.verdict
            log.append(
                {
                    "phase": 2,
                    "subset": sorted(key),
                    "verdict": probed.verdict,
                    "wall_s": round(probed.wall_s, 3),
                    "detail": probed.detail,
                }
            )
        return memo[key] == FAIL

    if len(hunks) <= 1:
        return list(hunks)
    paths = sorted({h.path for h in hunks})
    if len(paths) > 1:
        keep_paths = ddmin(paths, lambda ps: interesting([h for h in hunks if h.path in ps]))
        pool = [h for h in hunks if h.path in keep_paths]
    else:
        pool = list(hunks)
    if len(pool) == 1:
        return pool
    return ddmin(pool, interesting)


def _write_reports(base: Path, result: BisectResult) -> None:
    result.out_dir = str(base)
    reports = (
        ("report.json", json.dumps(result.to_dict(), indent=2)),
        ("minimal.patch", result.minimal_patch),
    )
    for name, text in reports:
        dest = base / name
        move_aside(dest)
        with open(dest, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)


def run_bisect(
    tb,
    sim,
    good,
    bad,
    *,
    repo: Path | None = None,
    generics=None,
    rel_src=None,
    timeout_s: float = 600.0,
    repeat: int = 1,
    hunks: bool = True,
    keep_worktree: bool = False,
    out_dir: Path | None = None,
    probe=None,
) -> BisectResult:
    repo_path = Path(repo or repo_root()).resolve()
    base = Path(out_dir) if out_dir else repo_root() / "build" / "bisect" / f"{tb}-{sim}"
    base.mkdir(parents=True, exist_ok=True)
    result = BisectResult(
        status="error",
        tb=tb,
        sim=sim,
        good=str(good),
        bad=str(bad),
        out_dir=str(base),
    )
    try:
        good_sha = rev_parse(repo_path, good)
        bad_sha = rev_parse(repo_path, bad)
    except RuntimeError as exc:
        result.message = str(exc)
        _write_reports(base, result)
        return result
    result.good = good_sha
    result.bad = bad_sha
    try:
        commits = commit_range(repo_path, good_sha, bad_sha)
    except ValueError as exc:
        result.message = str(exc)
        _write_reports(base, result)
        return result
    result.commits = len(commits)
    probe_fn = probe or make_tbf_probe(
        tb,
        sim,
        base=base,
        generics=generics,
        rel_src=rel_src,
        timeout_s=timeout_s,
        repeat=repeat,
    )
    log: list[dict] = []
    wt = Worktree(repo_path, base, good_sha)
    try:
        t0 = time.perf_counter()

        def probe_rev(sha: str) -> Probe:
            wt.checkout(sha)
            return probe_fn(wt.path)

        status, first_bad, candidates, message = bisect_commits(commits, probe_rev, log)
        result.phase1_s = time.perf_counter() - t0
        result.status = status
        result.first_bad = first_bad
        result.candidates = list(candidates)
        result.message = message
        result.probes = log
        if status == "found":
            result.first_bad_subject = subject(repo_path, first_bad)
        if status == "found" and hunks:
            parent = first_parent(repo_path, first_bad)
            result.parent = parent
            if parent is None:
                result.message = "first bad commit is a root commit; no hunk phase"
            else:
                t1 = time.perf_counter()
                hunks_all, parent_blobs = split_hunks(repo_path, parent, first_bad)
                result.hunks_total = len(hunks_all)
                wt.checkout(parent)

                def test_subset(sub):
                    apply_tree(
                        wt.path,
                        materialize(parent_blobs, hunks_all, sub),
                        wt.aside,
                    )
                    return probe_fn(wt.path)

                try:
                    minimal = minimize_hunks(hunks_all, test_subset, log)
                except ValueError as exc:
                    result.message = f"hunk phase: {exc}"
                    minimal = hunks_all
                result.minimal = list(minimal)
                result.minimal_patch = unified_patch(
                    parent_blobs,
                    materialize(parent_blobs, hunks_all, minimal),
                )
                result.phase2_s = time.perf_counter() - t1
                result.probes = log
    finally:
        wt.close(keep_worktree)
    _write_reports(base, result)
    return result


def human_lines(result: BisectResult) -> list[str]:
    lines = [
        (
            f"tbf: bisect {result.tb} sim={result.sim} status={result.status} "
            f"commits={result.commits} probes={len(result.probes)} "
            f"phase1={result.phase1_s:.1f}s phase2={result.phase2_s:.1f}s"
        )
    ]
    if result.first_bad:
        lines.append(f"first bad: {result.first_bad[:12]} {result.first_bad_subject}")
    if result.hunks_total:
        lines.append(f"minimal hunks: {len(result.minimal)} of {result.hunks_total}")
        for hunk in result.minimal:
            preview = ""
            if hunk.new_lines:
                preview = hunk.new_lines[0].decode("utf-8", errors="replace").strip()[:60]
            lines.append("  " + hunk.describe() + (f"  | {preview}" if preview else ""))
    if result.candidates:
        lines.append("candidates: " + " ".join(c[:12] for c in result.candidates))
    if result.message:
        lines.append("note: " + result.message)
    if result.out_dir:
        lines.append(f"report: {result.out_dir}/report.json")
    return lines


def exit_code(status: str) -> int:
    if status == "found":
        return 0
    if status == "error":
        return 2
    return 1


def repro_line(result: BisectResult, repo: Path, rel_src: list[str] | None = None) -> str:
    """Shell line that rebuilds the parent plus the minimal hunks and reruns the bench."""
    if not result.parent or not result.out_dir:
        return ""
    patch = Path(result.out_dir) / "minimal.patch"
    run = f"python -m tbf run {result.tb} --sim {result.sim}"
    if not rel_src:
        run = "PYTHONPATH=" + tbf_relpath("py") + " " + run
    for rel in rel_src or []:
        run += f" --src {rel}"
    return (
        f"git -C {repo} worktree add --detach <dir> {result.parent[:12]} && "
        f"git -C <dir> apply {patch} && cd <dir> && {run}"
    )


def cmd_bisect(args) -> int:
    """``tbf verify bisect``: one bisect per simulator in ``--sim`` (comma list)."""
    from tbf_cosim.defsim import parse_sims, resolve_sim

    sims = parse_sims(getattr(args, "sim", None)) or [resolve_sim(None)]
    bad_sims = [item for item in sims if item not in ("ghdl", "nvc", "fork", "questa")]
    if not sims or bad_sims:
        print(f"tbf: bisect: unknown simulator(s) {bad_sims or sims!r}", file=sys.stderr)
        return 2
    try:
        from tbf._common import parse_generics

        generics = parse_generics(list(getattr(args, "generic", None) or []))
    except SystemExit as exc:
        print(f"tbf: bisect: {exc}", file=sys.stderr)
        return 2
    repo = Path(args.repo).resolve() if getattr(args, "repo", None) else repo_root()
    rel_src = list(getattr(args, "rel_src", None) or [])
    out = getattr(args, "out", None)
    results: list[BisectResult] = []
    lines: list[str] = []
    for sim in sims:
        out_dir = None
        if out:
            out_dir = Path(out).resolve() / sim if len(sims) > 1 else Path(out).resolve()
        result = run_bisect(
            args.tb,
            sim,
            args.good,
            args.bad,
            repo=repo,
            generics=generics,
            rel_src=rel_src,
            timeout_s=float(args.timeout),
            repeat=max(1, int(args.repeat)),
            hunks=not getattr(args, "no_hunks", False),
            keep_worktree=bool(getattr(args, "keep_worktree", False)),
            out_dir=out_dir,
        )
        results.append(result)
        lines.extend(human_lines(result))
        repro = repro_line(result, repo, rel_src)
        if repro:
            lines.append("repro: " + repro)
    agree = None
    if len(results) > 1:
        keys = {
            (r.status, r.first_bad, tuple(h.index for h in r.minimal)) for r in results
        }
        agree = len(keys) == 1
        lines.append(f"tbf: bisect cross-sim agreement: {'yes' if agree else 'NO'}")
    data = {
        "tb": args.tb,
        "sims": sims,
        "agree": agree,
        "results": [r.to_dict() for r in results],
    }
    emit_format(getattr(args, "format", "human"), lines, data)
    codes = [exit_code(r.status) for r in results]
    if 2 in codes:
        return 2
    if agree is False:
        return 1
    return max(codes) if codes else 2
