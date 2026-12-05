#!/usr/bin/env python3
"""Time tbf reruns of tb_tbf_rerun_suite on NVC and/or GHDL.

Three wall times, each a ``python -m tbf run tb_tbf_rerun_suite``:

1. cold_s — clean workdir, ``build/tbf-cache``, and ``build/tbf-elab-cache``,
   plus an empty memo store, then ``tbf run --memo``. That run is a miss and
   stores the verdict. It must pass, so the commit used as REF is green.
2. warm_memo_s — ``tbf run --memo`` again. This must hit (``cache=memo``).
3. affected_since_s — flip ``c_RERUN_TOKEN`` in a temporary worktree copy of
   ``examples/tb_tbf_rerun_suite.vhd``, then
   ``tbf run --memo --affected-since REF``. REF is that worktree's HEAD.
   The edit is unstaged, so ``git diff REF`` sees it (``docs/guides/VERIFY.md``).
   The bench must run, the memo must miss on that VHDL file, and ``token``
   must be in ``ran`` rather than ``skipped``.

The worktree is removed afterwards and the launched checkout is not modified.
A full 65-name run is the default of this script. Pytest should pass ``--limit``
so it stays a smoke. Wrap an unfiltered run as ``timeout 600 python3 scripts/bench_rerun.py``.

``--limit`` is repeatable. Each value is a simulator (``nvc`` or ``ghdl``), a
test name, or a comma-separated mix such as ``case_01,token``. Simulator tokens
select which simulators to time. Name tokens replace the default
``case_01`` .. ``case_64`` plus ``token``. The name set must include ``token``.

JSON lists every simulator under ``results``. The top-level ``cold_s``,
``warm_memo_s``, ``affected_since_s``, ``skipped``, ``ran``, ``sim_version``,
and ``git_sha`` fields mirror ``results[0]``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

FULL_NAMES = [f"case_{i:02d}" for i in range(1, 65)] + ["token"]
SIM_NAMES = ("nvc", "ghdl")
SUITE_REL = Path("examples") / "tb_tbf_rerun_suite.vhd"
TOKEN_RE = re.compile(r"(constant\s+c_RERUN_TOKEN\s*:\s*integer\s*:=\s*)(\d+)(\s*;)")
_SIM_LOOKUP = {
    "nvc": ("NVC", ("nvc",), (str(Path.home() / ".local" / "bin" / "nvc"),)),
    "ghdl": ("GHDL", ("ghdl",), (str(Path.home() / ".local" / "bin" / "ghdl"),)),
}
_TOP_KEYS = (
    "sim",
    "sim_version",
    "cold_s",
    "warm_memo_s",
    "affected_since_s",
    "skipped",
    "ran",
    "warm_memo_hit",
    "affected_skipped_bench",
    "affected_memo_replay",
)


class BenchError(Exception):
    def __init__(self, message: str, partial: dict | None = None) -> None:
        super().__init__(message)
        self.partial = partial


def git_root() -> Path:
    start = Path(__file__).resolve().parent
    proc = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise SystemExit(proc.stderr.strip() or "bench_rerun: not in a git checkout")
    return Path(proc.stdout.strip())


def sim_binary(name: str) -> str | None:
    env_name, commands, extra = _SIM_LOOKUP[name]
    override = os.environ.get(env_name, "").strip()
    if override:
        return override
    for command in commands:
        found = shutil.which(command)
        if found:
            return found
    for path in extra:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def sim_version(name: str) -> str:
    binary = sim_binary(name)
    if not binary:
        return ""
    proc = subprocess.run(
        [binary, "--version"],
        check=False,
        capture_output=True,
        text=True,
    )
    text = proc.stdout or proc.stderr or ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[0] if lines else ""


def parse_limits(items: list[str]) -> tuple[list[str], list[str]]:
    """Split ``--limit`` values into simulator names and test names.

    An empty simulator list means every installed simulator in ``SIM_NAMES``.
    An empty name list means the full ``case_01`` .. ``case_64`` plus ``token`` set.
    """
    sims: list[str] = []
    wanted: list[str] = []
    for item in items:
        for part in item.split(","):
            part = part.strip()
            if not part:
                continue
            if part in SIM_NAMES:
                if part not in sims:
                    sims.append(part)
            elif part not in wanted:
                wanted.append(part)
    if not sims:
        sims = [name for name in SIM_NAMES if sim_binary(name)]
    names = [name for name in FULL_NAMES if name in set(wanted)] if wanted else list(FULL_NAMES)
    unknown = [name for name in wanted if name not in FULL_NAMES]
    if unknown:
        raise SystemExit(
            "bench_rerun: unknown test name(s): " + ", ".join(unknown)
        )
    return sims, names


def _tail(text: str, limit: int = 50) -> str:
    lines = text.splitlines()
    if len(lines) <= limit:
        return text.rstrip()
    return "\n".join(lines[-limit:])


def _cache_token(stdout: str) -> str | None:
    cache = None
    for line in stdout.splitlines():
        if not (
            line.startswith("tbf: PASS ")
            or line.startswith("tbf: FAIL ")
            or line.startswith("tbf: SKIP ")
        ):
            continue
        match = re.search(r"\bcache=(\S+)", line)
        cache = match.group(1) if match else None
    return cache


def _skipped_bench(stdout: str) -> bool:
    return any(
        line.startswith("tbf: SKIP ") and "unaffected since" in line
        for line in stdout.splitlines()
    )


def _split_names(proc: subprocess.CompletedProcess[str], workdir: Path, selected: list[str]) -> tuple[list[str], list[str], bool, bool]:
    skipped_bench = _skipped_bench(proc.stdout)
    memo_replay = _cache_token(proc.stdout) == "memo"
    summary = workdir / "tbf_summary.json"
    if skipped_bench or not summary.is_file():
        return [], list(selected), skipped_bench, memo_replay
    data = json.loads(summary.read_text(encoding="utf-8"))
    if data.get("cache") == "memo":
        memo_replay = True
    ran_status: dict[str, str] = {}
    for row in data.get("tests") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "")
        if name:
            ran_status[name] = str(row.get("status") or "").upper()
    ran = [
        name
        for name in selected
        if name in ran_status and ran_status[name] not in {"SKIP", "SKIPPED"}
    ]
    skipped = [name for name in selected if name not in ran]
    return ran, skipped, skipped_bench, memo_replay


def _tbf_env(worktree: Path, memo_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(worktree / "py")
    env["TBF_PROJECT_ROOT"] = str(worktree)
    env["TBF_MEMO_DIR"] = str(memo_dir)
    env.pop("TBF_MEMO", None)
    if not env.get("HOME"):
        env["HOME"] = str(Path.home())
    return env


def _run_tbf(
    worktree: Path,
    sim: str,
    names: list[str],
    workdir: Path,
    env: dict[str, str],
    extra: list[str],
) -> tuple[subprocess.CompletedProcess[str], float]:
    cmd = [
        sys.executable,
        "-m",
        "tbf",
        "run",
        "tb_tbf_rerun_suite",
        "--sim",
        sim,
        "--memo",
        "--workdir",
        str(workdir),
    ]
    if names != FULL_NAMES:
        cmd.extend(["-k", ",".join(names)])
    cmd.extend(extra)
    started = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(worktree),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    return proc, time.perf_counter() - started


def _require(ok: bool, message: str, proc: subprocess.CompletedProcess[str] | None = None) -> None:
    if ok:
        return
    if proc is not None:
        detail = _tail(proc.stdout + "\n" + proc.stderr)
        message = f"{message}\n{detail}"
    raise BenchError(message)


def _flip_token(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    updated, count = TOKEN_RE.subn(
        lambda match: f"{match.group(1)}{int(match.group(2)) + 1}{match.group(3)}",
        text,
        count=1,
    )
    if count != 1:
        raise BenchError(f"edit point c_RERUN_TOKEN not found in {path}")
    path.write_text(updated, encoding="utf-8")


def _git_name_only(worktree: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(worktree), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise BenchError((proc.stderr or proc.stdout or "git failed").strip())
    return proc.stdout


def time_sim(
    worktree: Path,
    sim: str,
    names: list[str],
    sha: str,
    workdir: Path,
    memo_dir: Path,
    original: bytes,
) -> dict:
    """Cold, warm memo, then affected-since after the token edit. Restores the VHDL."""
    suite = worktree / SUITE_REL
    env = _tbf_env(worktree, memo_dir)
    partial: dict = {
        "sim": sim,
        "sim_version": sim_version(sim),
        "cold_s": None,
        "warm_memo_s": None,
        "affected_since_s": None,
        "skipped": list(names),
        "ran": [],
        "warm_memo_hit": False,
        "affected_skipped_bench": False,
        "affected_memo_replay": False,
    }
    try:
        suite.write_bytes(original)
        shutil.rmtree(worktree / "build", ignore_errors=True)
        shutil.rmtree(memo_dir, ignore_errors=True)
        memo_dir.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(parents=True, exist_ok=True)

        cold, cold_s = _run_tbf(worktree, sim, names, workdir, env, [])
        partial["cold_s"] = round(cold_s, 6)
        _require(cold.returncode == 0, f"{sim}: cold run failed", cold)
        _require("RESULT=PASS" in cold.stdout, f"{sim}: cold run was not green", cold)
        _require(
            _cache_token(cold.stdout) != "memo",
            f"{sim}: cold run replayed a memo verdict; the cache was not clean",
            cold,
        )
        _require(
            "tbf memo: miss" in cold.stderr,
            f"{sim}: cold run did not store a fresh memo miss",
            cold,
        )

        warm, warm_s = _run_tbf(worktree, sim, names, workdir, env, [])
        partial["warm_memo_s"] = round(warm_s, 6)
        partial["warm_memo_hit"] = _cache_token(warm.stdout) == "memo"
        _require(warm.returncode == 0, f"{sim}: warm memo run failed", warm)
        _require(partial["warm_memo_hit"], f"{sim}: warm run did not hit cache=memo", warm)

        _flip_token(suite)
        diff = _git_name_only(worktree, "diff", "--name-only", sha, "--")
        _require(
            SUITE_REL.as_posix() in {line.strip() for line in diff.splitlines()},
            f"{sim}: git diff {sha} does not show {SUITE_REL.as_posix()}",
        )
        summary = workdir / "tbf_summary.json"
        if summary.exists():
            summary.unlink()

        affected, affected_s = _run_tbf(
            worktree,
            sim,
            names,
            workdir,
            env,
            ["--affected-since", sha],
        )
        partial["affected_since_s"] = round(affected_s, 6)
        ran, skipped, skipped_bench, memo_replay = _split_names(affected, workdir, names)
        partial["ran"] = ran
        partial["skipped"] = skipped
        partial["affected_skipped_bench"] = skipped_bench
        partial["affected_memo_replay"] = memo_replay
        blob = affected.stdout + "\n" + affected.stderr
        _require(affected.returncode == 0, f"{sim}: affected-since run failed", affected)
        _require(not skipped_bench, f"{sim}: affected-since skipped the bench", affected)
        _require(
            "affected since" in blob and SUITE_REL.as_posix() in blob,
            f"{sim}: affected-since did not report the edited bench file",
            affected,
        )
        _require(not memo_replay, f"{sim}: memo replayed the pre-edit verdict", affected)
        _require(
            "tbf memo: miss" in affected.stderr and SUITE_REL.as_posix() in affected.stderr,
            f"{sim}: memo miss did not name {SUITE_REL.as_posix()}",
            affected,
        )
        _require("RESULT=PASS" in affected.stdout, f"{sim}: affected-since was not PASS", affected)
        _require("token" in ran, f"{sim}: token was not in ran ({ran!r})", affected)
        _require("token" not in skipped, f"{sim}: token was skipped ({skipped!r})", affected)
        return partial
    except BenchError as exc:
        exc.partial = partial
        raise
    finally:
        suite.write_bytes(original)


def _payload(sha: str, names: list[str], results: list[dict], error: str | None) -> dict:
    payload: dict = {
        "git_sha": sha,
        "ref": sha,
        "names": names,
        "results": results,
    }
    if results:
        for key in _TOP_KEYS:
            payload[key] = results[0][key]
    if error:
        payload["error"] = error
    return payload


def _write_payload(payload: dict, out: str | None) -> None:
    text = json.dumps(payload, indent=2) + "\n"
    sys.stdout.write(text)
    if out:
        dest = Path(out)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")


def _add_worktree(repo: Path, dest: Path) -> None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", "--detach", str(dest), "HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise SystemExit("bench_rerun: git worktree add failed\n" + (proc.stderr or proc.stdout))


def _remove_worktree(repo: Path, dest: Path) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "remove", "--force", str(dest)],
        check=False,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "prune"],
        check=False,
        capture_output=True,
        text=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Time cold, warm --memo, and --affected-since reruns of tb_tbf_rerun_suite.",
    )
    parser.add_argument(
        "--limit",
        action="append",
        default=[],
        metavar="ITEM",
        help="simulator (nvc, ghdl) and/or test names (case_01,token). Repeatable.",
    )
    parser.add_argument(
        "--out",
        "-o",
        default=None,
        help="also write the JSON record to this path",
    )
    args = parser.parse_args(argv)
    sims, names = parse_limits(args.limit)
    if "token" not in names:
        print("bench_rerun: the name set must include token", file=sys.stderr)
        return 2
    available = [sim for sim in sims if sim_binary(sim)]
    missing = [sim for sim in sims if sim not in available]
    if not available:
        print("bench_rerun: no simulator is present (nvc or ghdl)", file=sys.stderr)
        return 2
    if missing:
        print(
            "bench_rerun: skipping unavailable simulator(s): " + ", ".join(missing),
            file=sys.stderr,
        )

    repo = git_root()
    parent = Path(tempfile.mkdtemp(prefix="tbf-bench-"))
    worktree = parent / "wt"
    memo_dir = parent / "memo"
    results: list[dict] = []
    error: str | None = None
    sha = ""
    try:
        _add_worktree(repo, worktree)
        sha = _git_name_only(worktree, "rev-parse", "HEAD").strip()
        suite = worktree / SUITE_REL
        original = suite.read_bytes()
        for sim in available:
            workdir = parent / f"work-{sim}"
            try:
                results.append(
                    time_sim(worktree, sim, names, sha, workdir, memo_dir, original)
                )
            except BenchError as exc:
                error = str(exc)
                if exc.partial:
                    results.append(exc.partial)
                break
        suite.write_bytes(original)
    finally:
        _remove_worktree(repo, worktree)
        shutil.rmtree(parent, ignore_errors=True)

    if not sha:
        return 2
    _write_payload(_payload(sha, names, results, error), args.out)
    return 1 if error else 0


if __name__ == "__main__":
    sys.exit(main())
