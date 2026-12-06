"""vunit_lib shim: setup/cleanup, run()/test_suite, and check/check_equal.

Skips when adapters/vunit_compat has no VHDL. The setup-only bench records
one test, "main". Cleanup without setup fails. The shipped example has
run("pass") and run("fail"); <tb>::pass runs one branch and --list-tests
lists both names. check and check_equal forward to tbf check_true / check_eq:
a passing check_equal bench exits 0, and a mismatch is a TBF FAIL line with
failures >= 1 in tbf_summary.json.

runner_cfg_default is VUnit's generic default. test_runner_watchdog(runner,
timeout) fails the run when cleanup has not run by timeout, and leaves a
bench that finishes in time alone.

info(msg) is logging_pkg, visible through vunit_context. A passing bench's
info text is a TBF INFO line. error and failure call tbf_fail: the run
exits non-zero with TBF FAIL and the message.

docs/start/FROM_VUNIT.md lists the shim --src files. logging_pkg.vhd is before
vunit_context.vhd, and the documented nvc ::pass command is run from that
list.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf

ROOT = Path(__file__).resolve().parents[1]
SHIM = ROOT / "adapters" / "vunit_compat"
EXAMPLE = ROOT / "adapters" / "examples" / "tb_vunit_compat_min.vhd"

_SETUP_TB = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_compat_setup is
  generic (runner_cfg : string := "");
end entity tb_vunit_compat_setup;

architecture sim of tb_vunit_compat_setup is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    test_runner_cleanup(runner);
    wait;
  end process main;
end architecture sim;
"""

_FAIL_TB = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_compat_fail is
  generic (runner_cfg : string := "");
end entity tb_vunit_compat_fail;

architecture sim of tb_vunit_compat_fail is
begin
  main : process
  begin
    test_runner_cleanup(runner);
    wait;
  end process main;
end architecture sim;
"""

_PASS_MARK = "vunit_compat pass branch"
_FAIL_MARK = "vunit_compat fail branch"


def _shim_sources() -> list[Path]:
    if not SHIM.is_dir():
        return []
    return sorted(p for p in SHIM.glob("*.vhd") if p.is_file())


def _src_args() -> list[str]:
    args: list[str] = []
    for path in _shim_sources():
        args += ["--src", str(path)]
    return args


def test_split_vunit_compat_sources(tmp_path: Path) -> None:
    from tbf.cli import _split_vunit_compat_sources

    compat = tmp_path / "adapters" / "vunit_compat"
    compat.mkdir(parents=True)
    ctx = compat / "vunit_context.vhd"
    run = compat / "run_pkg.vhd"
    checks = compat / "check_pkg.vhd"
    tb = tmp_path / "tb.vhd"
    for path in (ctx, run, checks, tb):
        path.write_text("-- stub\n", encoding="utf-8")
    work, extra = _split_vunit_compat_sources(
        [str(ctx), str(tb), str(checks), str(run)]
    )
    assert work == [str(tb)]
    assert extra == [
        ("vunit_lib", str(run)),
        ("vunit_lib", str(checks)),
        ("vunit_lib", str(ctx)),
    ]


def _names(summary: dict) -> list[str]:
    return [row["name"] for row in summary["tests"]]


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_pass_and_fail(sim: str, tmp_path: Path) -> None:
    if not _shim_sources():
        pytest.skip("vunit_compat shim sources are absent")
    if not have(sim):
        pytest.skip(f"{sim} not available")

    src_args = _src_args()
    setup_tb = tmp_path / "tb_vunit_compat_setup.vhd"
    setup_tb.write_text(_SETUP_TB, encoding="utf-8")
    passed = run_tbf(
        [
            "run",
            "tb_vunit_compat_setup",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "pass"),
            *src_args,
            "--src",
            str(setup_tb),
        ]
    )
    blob = passed.stdout + passed.stderr
    assert passed.returncode == 0, blob
    assert "RESULT=PASS" in blob
    summary_path = tmp_path / "pass" / "tbf_summary.json"
    assert summary_path.is_file(), blob
    data = json.loads(summary_path.read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 0
    assert data["totals"]["tests"] == 1
    assert data["tests"][0]["name"] == "main"
    assert data["tests"][0]["status"] == "PASS"

    fail_tb = tmp_path / "tb_vunit_compat_fail.vhd"
    fail_tb.write_text(_FAIL_TB, encoding="utf-8")
    failed = run_tbf(
        [
            "run",
            "tb_vunit_compat_fail",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "fail"),
            *src_args,
            "--src",
            str(fail_tb),
        ]
    )
    fail_blob = failed.stdout + failed.stderr
    assert failed.returncode != 0, fail_blob
    assert "TBF FAIL" in fail_blob
    assert "test_runner_cleanup before test_runner_setup" in fail_blob
    fail_summary = tmp_path / "fail" / "tbf_summary.json"
    if fail_summary.is_file():
        fail_data = json.loads(fail_summary.read_text(encoding="utf-8"))
        assert fail_data["totals"]["failures"] >= 1


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_run_filter(sim: str, tmp_path: Path) -> None:
    """run("name") / test_suite: filter one branch, list both names."""
    if not _shim_sources() or not EXAMPLE.is_file():
        pytest.skip("vunit_compat shim sources are absent")
    if not have(sim):
        pytest.skip(f"{sim} not available")

    src_args = _src_args()
    listed = run_tbf(
        [
            "run",
            "tb_vunit_compat_min",
            "--list-tests",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "list"),
            *src_args,
            "--src",
            str(EXAMPLE),
        ]
    )
    list_blob = listed.stdout + listed.stderr
    assert listed.returncode == 0, list_blob
    names = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    assert names == ["pass", "fail"], list_blob

    passed = run_tbf(
        [
            "run",
            "tb_vunit_compat_min::pass",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "one"),
            *src_args,
            "--src",
            str(EXAMPLE),
        ]
    )
    pass_blob = passed.stdout + passed.stderr
    assert passed.returncode == 0, pass_blob
    assert _PASS_MARK in pass_blob
    assert _FAIL_MARK not in pass_blob
    one = json.loads((tmp_path / "one" / "tbf_summary.json").read_text(encoding="utf-8"))
    assert one["totals"]["failures"] == 0
    assert _names(one) == ["pass"]
    assert one["tests"][0]["status"] == "PASS"

    failed = run_tbf(
        [
            "run",
            "tb_vunit_compat_min::fail",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "bad"),
            *src_args,
            "--src",
            str(EXAMPLE),
        ]
    )
    fail_blob = failed.stdout + failed.stderr
    assert failed.returncode != 0, fail_blob
    assert _FAIL_MARK in fail_blob
    assert _PASS_MARK not in fail_blob
    bad = json.loads((tmp_path / "bad" / "tbf_summary.json").read_text(encoding="utf-8"))
    assert bad["totals"]["failures"] >= 1
    assert _names(bad) == ["fail"]

    both = run_tbf(
        [
            "run",
            "tb_vunit_compat_min",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "both"),
            *src_args,
            "--src",
            str(EXAMPLE),
        ]
    )
    both_blob = both.stdout + both.stderr
    assert both.returncode != 0, both_blob
    assert _PASS_MARK in both_blob
    assert _FAIL_MARK in both_blob
    full = json.loads((tmp_path / "both" / "tbf_summary.json").read_text(encoding="utf-8"))
    assert _names(full) == ["pass", "fail"]


_SLV_FAIL_TB = """\
library ieee;
use ieee.std_logic_1164.all;
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_compat_check_slv is
  generic (runner_cfg : string := "");
end entity tb_vunit_compat_check_slv;

architecture sim of tb_vunit_compat_check_slv is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    while test_suite loop
      if run("slv") then
        check_equal(std_logic_vector'(x"01"), std_logic_vector'(x"02"), "slv mismatch");
      end if;
    end loop;
    test_runner_cleanup(runner);
    wait;
  end process main;
end architecture sim;
"""

_BOOL_FAIL_TB = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_compat_check_bool is
  generic (runner_cfg : string := "");
end entity tb_vunit_compat_check_bool;

architecture sim of tb_vunit_compat_check_bool is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    while test_suite loop
      if run("bool") then
        check(false, "bool mismatch");
      end if;
    end loop;
    test_runner_cleanup(runner);
    wait;
  end process main;
end architecture sim;
"""


def _load_summary(work: Path, blob: str) -> dict:
    path = work / "tbf_summary.json"
    assert path.is_file(), blob
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_check_equal(sim: str, tmp_path: Path) -> None:
    """check / check_equal: pass exits 0; a mismatch is a TBF FAIL."""
    if not _shim_sources() or not EXAMPLE.is_file():
        pytest.skip("vunit_compat shim sources are absent")
    if not have(sim):
        pytest.skip(f"{sim} not available")

    src_args = _src_args()

    def once(tb: str, work: Path, bench: Path) -> tuple[int, str, dict]:
        proc = run_tbf(
            [
                "run",
                tb,
                "--sim",
                sim,
                "--workdir",
                str(work),
                *src_args,
                "--src",
                str(bench),
            ]
        )
        blob = proc.stdout + proc.stderr
        return proc.returncode, blob, _load_summary(work, blob)

    code, blob, data = once(
        "tb_vunit_compat_min::pass", tmp_path / "pass", EXAMPLE
    )
    assert code == 0, blob
    assert "RESULT=PASS" in blob
    assert "TBF FAIL" not in blob
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] >= 3
    assert _names(data) == ["pass"]

    code, blob, data = once(
        "tb_vunit_compat_min::fail", tmp_path / "int", EXAMPLE
    )
    assert code != 0, blob
    assert "TBF FAIL" in blob
    assert "fail branch" in blob
    assert data["totals"]["failures"] >= 1

    slv_tb = tmp_path / "tb_vunit_compat_check_slv.vhd"
    slv_tb.write_text(_SLV_FAIL_TB, encoding="utf-8")
    code, blob, data = once(
        "tb_vunit_compat_check_slv::slv", tmp_path / "slv", slv_tb
    )
    assert code != 0, blob
    assert "TBF FAIL" in blob
    assert "slv mismatch" in blob
    assert data["totals"]["failures"] >= 1

    bool_tb = tmp_path / "tb_vunit_compat_check_bool.vhd"
    bool_tb.write_text(_BOOL_FAIL_TB, encoding="utf-8")
    code, blob, data = once(
        "tb_vunit_compat_check_bool::bool", tmp_path / "bool", bool_tb
    )
    assert code != 0, blob
    assert "TBF FAIL" in blob
    assert "bool mismatch" in blob
    assert data["totals"]["failures"] >= 1


_RUNNER_CFG_DEFAULT_TB = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_runner_cfg_default is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_runner_cfg_default;

architecture sim of tb_vunit_runner_cfg_default is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 50 ms);
end architecture sim;
"""

_WATCHDOG_TRIP_TB = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_watchdog_trip is
  generic (runner_cfg : string := "");
end entity tb_vunit_watchdog_trip;

architecture sim of tb_vunit_watchdog_trip is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    wait for 50 ms;
    wait;
  end process main;

  test_runner_watchdog(runner, 1 ms);
end architecture sim;
"""

_WATCHDOG_FINISH_TB = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_watchdog_finish is
  generic (runner_cfg : string := "");
end entity tb_vunit_watchdog_finish;

architecture sim of tb_vunit_watchdog_finish is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    wait for 1 ms;
    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 50 ms);
end architecture sim;
"""

_TIMEOUT_MARK = "Test runner timeout after"


def _require_shim(sim: str) -> None:
    if not _shim_sources():
        pytest.skip("vunit_compat shim sources are absent")
    if not have(sim):
        pytest.skip(f"{sim} not available")


def _run_bench(
    sim: str,
    tmp_path: Path,
    entity: str,
    source: str,
    *extra: str,
) -> tuple[int, str, Path]:
    bench = tmp_path / f"{entity}.vhd"
    bench.write_text(source, encoding="utf-8")
    work = tmp_path / "work"
    proc = run_tbf(
        [
            "run",
            entity,
            "--sim",
            sim,
            "--workdir",
            str(work),
            *_src_args(),
            "--src",
            str(bench),
            *extra,
        ]
    )
    return proc.returncode, proc.stdout + proc.stderr, work


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_runner_cfg_default(sim: str, tmp_path: Path) -> None:
    """generic runner_cfg := runner_cfg_default compiles and exits 0."""
    _require_shim(sim)
    code, blob, work = _run_bench(
        sim, tmp_path, "tb_vunit_runner_cfg_default", _RUNNER_CFG_DEFAULT_TB
    )
    assert code == 0, blob
    assert "RESULT=PASS" in blob
    assert "TBF FAIL" not in blob
    assert _TIMEOUT_MARK not in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] == 0
    assert data["tests"][0]["name"] == "main"
    assert data["tests"][0]["status"] == "PASS"


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_watchdog_trip(sim: str, tmp_path: Path) -> None:
    """A wait past the watchdog, with no cleanup, is a timeout TBF FAIL."""
    _require_shim(sim)
    code, blob, work = _run_bench(
        sim,
        tmp_path,
        "tb_vunit_watchdog_trip",
        _WATCHDOG_TRIP_TB,
        "--stop-time",
        "200ms",
    )
    assert code != 0, blob
    assert "TBF FAIL" in blob
    assert _TIMEOUT_MARK in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] >= 1


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_watchdog_finish_in_time(sim: str, tmp_path: Path) -> None:
    """Cleanup before the watchdog leaves the bench passing."""
    _require_shim(sim)
    code, blob, work = _run_bench(
        sim, tmp_path, "tb_vunit_watchdog_finish", _WATCHDOG_FINISH_TB
    )
    assert code == 0, blob
    assert "RESULT=PASS" in blob
    assert "TBF FAIL" not in blob
    assert _TIMEOUT_MARK not in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] == 0
    assert data["tests"][0]["status"] == "PASS"


_INFO_MARK = "hello-from-shim"

_INFO_TB = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_logging_info is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_logging_info;

architecture sim of tb_vunit_logging_info is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    info("hello-from-shim");
    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 1 sec);
end architecture sim;
"""

_LOGGING_FAIL_TB = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_logging_{level} is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_logging_{level};

architecture sim of tb_vunit_logging_{level} is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    {level}("{mark}");
    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 1 sec);
end architecture sim;
"""


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_logging_info(sim: str, tmp_path: Path) -> None:
    """info("…") through vunit_context is a TBF INFO line and exits 0."""
    _require_shim(sim)
    code, blob, work = _run_bench(
        sim, tmp_path, "tb_vunit_logging_info", _INFO_TB
    )
    assert code == 0, blob
    assert "RESULT=PASS" in blob
    assert "TBF INFO " in blob
    assert _INFO_MARK in blob
    assert "TBF FAIL" not in blob
    assert _TIMEOUT_MARK not in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] == 0
    assert data["tests"][0]["name"] == "main"
    assert data["tests"][0]["status"] == "PASS"


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
@pytest.mark.parametrize(
    "level,mark",
    [("error", "logging-error"), ("failure", "logging-failure")],
)
def test_vunit_compat_logging_error_failure(
    sim: str, level: str, mark: str, tmp_path: Path
) -> None:
    """error and failure are tbf failures: non-zero, TBF FAIL, message visible."""
    _require_shim(sim)
    source = _LOGGING_FAIL_TB.format(level=level, mark=mark)
    code, blob, work = _run_bench(
        sim, tmp_path, f"tb_vunit_logging_{level}", source
    )
    assert code != 0, blob
    assert "TBF FAIL" in blob
    assert mark in blob
    assert _TIMEOUT_MARK not in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] >= 1


_ADAPTERS_MD = ROOT / "docs" / "start" / "FROM_VUNIT.md"
_LOGGING_SRC = "adapters/vunit_compat/logging_pkg.vhd"
_CONTEXT_SRC = "adapters/vunit_compat/vunit_context.vhd"


def _bash_commands(text: str) -> list[str]:
    commands: list[str] = []
    for block in re.findall(r"```bash\n(.*?)```", text, flags=re.DOTALL):
        pending = ""
        for raw in block.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.endswith("\\"):
                pending += line[:-1].strip() + " "
            else:
                pending += line
                commands.append(pending.strip())
                pending = ""
        if pending.strip():
            commands.append(pending.strip())
    return commands


def _documented_shim_commands() -> list[str]:
    text = _ADAPTERS_MD.read_text(encoding="utf-8")
    return [cmd for cmd in _bash_commands(text) if _CONTEXT_SRC in cmd]


def _src_paths(command: str) -> list[str]:
    parts = shlex.split(command)
    srcs: list[str] = []
    index = 0
    while index < len(parts):
        if parts[index] == "--src" and index + 1 < len(parts):
            srcs.append(parts[index + 1])
            index += 2
        else:
            index += 1
    return srcs


def _tbf_args(command: str) -> list[str]:
    """Arguments after the tbf invocation.

    Accepts ``tbf`` or ``python3 -m tbf``, with an optional ``PYTHONPATH=`` prefix.
    """
    parts = shlex.split(command)
    if parts and parts[0].startswith("PYTHONPATH="):
        parts = parts[1:]
    if parts[:3] == ["python3", "-m", "tbf"]:
        return parts[3:]
    assert parts[:1] == ["tbf"], command
    return parts[1:]


def _logging_before_context(command: str) -> list[str]:
    srcs = _src_paths(command)
    assert _LOGGING_SRC in srcs, command
    assert _CONTEXT_SRC in srcs, command
    assert srcs.index(_LOGGING_SRC) < srcs.index(_CONTEXT_SRC), srcs
    return srcs


def test_adapters_md_lists_logging_pkg_before_context() -> None:
    """Documented shim commands pass logging_pkg.vhd before vunit_context.vhd."""
    commands = _documented_shim_commands()
    assert len(commands) >= 2, commands
    for command in commands:
        _logging_before_context(command)


def test_adapters_md_documented_pass_command() -> None:
    """The ADAPTERS.md nvc ::pass command exits 0 with PASS."""
    if not _shim_sources() or not EXAMPLE.is_file():
        pytest.skip("vunit_compat shim sources are absent")
    if not have("nvc"):
        pytest.skip("nvc not available")
    commands = _documented_shim_commands()
    command = next(
        (
            cmd
            for cmd in commands
            if "tb_vunit_compat_min::pass" in cmd and "--sim nvc" in cmd
        ),
        None,
    )
    assert command is not None, commands
    _logging_before_context(command)
    proc = run_tbf(_tbf_args(command))
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    assert "RESULT=PASS" in blob
    assert "TBF FAIL" not in blob


_RELATION_MATCH_PASS_TB = """\
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_rel_match_pass is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_rel_match_pass;

architecture sim of tb_vunit_rel_match_pass is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    check_relation(3 < 5);
    check_relation(10 >= 10, "ge-check");
    check_relation(2 /= 3, "ne-check", "2 /= 3");
    check_match('1', '-');
    check_match('0', '0', "bit-match");
    check_match(std_logic_vector'("1010"), std_logic_vector'("1--0"), "slv-dc");
    check_match(to_unsigned(10, 4), unsigned'("1-1-"), "u-dc");
    check_match(to_signed(-2, 4), signed'("111-"), "s-dc");
    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 1 sec);
end architecture sim;
"""

_RELATION_FAIL_TB = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_rel_fail is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_rel_fail;

architecture sim of tb_vunit_rel_fail is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    check_relation(5 < 3, "rel-fail-msg", "5 < 3");
    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 1 sec);
end architecture sim;
"""

_MATCH_FAIL_TB = """\
library ieee;
use ieee.std_logic_1164.all;

library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_match_fail is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_match_fail;

architecture sim of tb_vunit_match_fail is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    check_match(std_logic_vector'("1011"), std_logic_vector'("1--0"), "match-fail-msg");
    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 1 sec);
end architecture sim;
"""


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_check_relation_and_match_pass(
    sim: str, tmp_path: Path
) -> None:
    """check_relation and check_match (with don't-cares) pass and count checks."""
    _require_shim(sim)
    code, blob, work = _run_bench(
        sim, tmp_path, "tb_vunit_rel_match_pass", _RELATION_MATCH_PASS_TB
    )
    assert code == 0, blob
    assert "RESULT=PASS" in blob
    assert "TBF FAIL" not in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] == 8


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_check_relation_fail(sim: str, tmp_path: Path) -> None:
    """False check_relation fails with TBF FAIL and preserves msg + context."""
    _require_shim(sim)
    code, blob, work = _run_bench(
        sim, tmp_path, "tb_vunit_rel_fail", _RELATION_FAIL_TB
    )
    assert code != 0, blob
    assert "TBF FAIL" in blob
    assert "rel-fail-msg" in blob
    assert "5 < 3" in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] >= 1


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_check_match_fail(sim: str, tmp_path: Path) -> None:
    """Mismatched check_match fails with TBF FAIL and reports got/expected."""
    _require_shim(sim)
    code, blob, work = _run_bench(
        sim, tmp_path, "tb_vunit_match_fail", _MATCH_FAIL_TB
    )
    assert code != 0, blob
    assert "TBF FAIL" in blob
    assert "match-fail-msg" in blob
    assert "1011" in blob
    assert "1--0" in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] >= 1


_QUEUE_AND_INT_ARR_TB = """\
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_queue_int_arr is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_queue_int_arr;

architecture sim of tb_vunit_queue_int_arr is
begin
  main : process
    constant q : queue_t := new_queue;
    variable a1 : integer_array_t;
    variable a2 : integer_array_t;
  begin
    test_runner_setup(runner, runner_cfg);

    check(is_empty(q), "initial empty");
    push(q, 42);
    push(q, true);
    push(q, std_logic_vector'(x"A5"));
    push(q, string'("hello"));
    push_byte(q, 200);
    check_equal(length(q), 5, "queue len");
    check_equal(pop_integer(q), 42, "pop int");
    check_equal(pop_boolean(q), true, "pop bool");
    check_equal(pop_std_ulogic_vector(q), std_logic_vector'(x"A5"), "pop slv");
    check_equal(pop_string(q), "hello", "pop str");
    check_equal(pop_byte(q), 200, "pop byte");
    check(is_empty(q), "drained");

    push(q, 1);
    push(q, 2);
    flush(q);
    check(is_empty(q), "flushed");

    a1 := new_1d(length => 2, bit_width => 16, is_signed => false);
    set(a1, 0, 10);
    set(a1, 1, 20);
    append(a1, 30);
    check_equal(length(a1), 3, "a1 len");
    check_equal(bit_width(a1), 16, "a1 bw");
    check_equal(is_signed(a1), false, "a1 unsigned");
    check_equal(get(a1, 0), 10, "a1[0]");
    check_equal(get(a1, 2), 30, "a1[2]");
    deallocate(a1);

    a2 := new_2d(width => 3, height => 2);
    set(a2, 2, 1, 99);
    check_equal(width(a2), 3, "a2 width");
    check_equal(height(a2), 2, "a2 height");
    check_equal(get(a2, 2, 1), 99, "a2[2,1]");
    deallocate(a2);

    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 1 sec);
end architecture sim;
"""

_QUEUE_EMPTY_POP_TB = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_queue_empty is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_queue_empty;

architecture sim of tb_vunit_queue_empty is
begin
  main : process
    constant q : queue_t := new_queue;
    variable v : integer;
  begin
    test_runner_setup(runner, runner_cfg);
    v := pop_integer(q);
    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 1 sec);
end architecture sim;
"""


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_queue_and_integer_array(
    sim: str, tmp_path: Path
) -> None:
    """queue_t and integer_array_t work through vunit_context."""
    _require_shim(sim)
    code, blob, work = _run_bench(
        sim, tmp_path, "tb_vunit_queue_int_arr", _QUEUE_AND_INT_ARR_TB
    )
    assert code == 0, blob
    assert "RESULT=PASS" in blob
    assert "TBF FAIL" not in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] == 17


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_queue_empty_pop_fails(sim: str, tmp_path: Path) -> None:
    """Popping from an empty queue_t fails with TBF FAIL."""
    _require_shim(sim)
    code, blob, work = _run_bench(
        sim, tmp_path, "tb_vunit_queue_empty", _QUEUE_EMPTY_POP_TB
    )
    assert code != 0, blob
    assert "TBF FAIL" in blob
    assert "empty queue" in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] >= 1


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_real_fifo_bench(sim: str, tmp_path: Path) -> None:
    """Realistic VUnit byte_fifo bench runs unchanged via vunit_compat."""
    _require_shim(sim)
    rtl = ROOT / "lib" / "common" / "rtl" / "byte_fifo.vhd"
    tb = ROOT / "adapters" / "examples" / "tb_vunit_fifo_real.vhd"
    work = tmp_path / "work"
    proc = run_tbf(
        [
            "run",
            "tb_vunit_fifo_real",
            "--sim",
            sim,
            "--workdir",
            str(work),
            *_src_args(),
            "--src",
            str(rtl),
            "--src",
            str(tb),
        ]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    assert "RESULT=PASS" in blob
    assert "TBF FAIL" not in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] >= 18


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_tb_path_and_output_path(sim: str, tmp_path: Path) -> None:
    """`tb_path` generic and `tb_path(runner_cfg)`/`output_path(runner_cfg)` resolve real paths."""
    _require_shim(sim)
    tb_dir = tmp_path / "bench_loc"
    tb_dir.mkdir(parents=True)
    (tb_dir / "stim_val.txt").write_text("1234\n", encoding="utf-8")

    # 1. Generic tb_path without default + qualified vunit_lib.run_pkg.tb_path/output_path
    tb = tb_dir / "tb_vunit_paths.vhd"
    tb.write_text(
        """\
library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_paths is
  generic (
    runner_cfg : string;
    tb_path    : string
  );
end entity tb_vunit_paths;

architecture sim of tb_vunit_paths is
begin
  main : process
    file     f  : text;
    variable st : file_open_status;
    variable l  : line;
    variable n  : integer := 0;
    constant tp : string := vunit_lib.run_pkg.tb_path(runner_cfg);
    constant op : string := output_path(runner_cfg);
  begin
    test_runner_setup(runner, runner_cfg);
    check_equal(tp = tb_path, true, "runner_cfg tb_path matches generic");
    check_equal(op /= "./", true, "output_path resolved to workdir");
    file_open(st, f, tb_path & "stim_val.txt", read_mode);
    check_equal(st = open_ok, true, "open via tb_path");
    readline(f, l);
    read(l, n);
    file_close(f);
    check_equal(n, 1234, "read value via tb_path");
    test_runner_cleanup(runner);
    wait;
  end process main;
end architecture sim;
""",
        encoding="utf-8",
    )

    work = tmp_path / "work_paths"
    proc = run_tbf(
        [
            "run",
            "tb_vunit_paths",
            "--sim",
            sim,
            "--workdir",
            str(work),
            "--src",
            str(tb),
        ]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    assert "RESULT=PASS" in blob
    data = _load_summary(work, blob)
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] == 4

    # 2. Unqualified tb_path(runner_cfg) with runner_cfg_default
    tb2 = tb_dir / "tb_vunit_fn_paths.vhd"
    tb2.write_text(
        """\
library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_fn_paths is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_fn_paths;

architecture sim of tb_vunit_fn_paths is
begin
  main : process
    file     f  : text;
    variable st : file_open_status;
    variable l  : line;
    variable n  : integer := 0;
  begin
    test_runner_setup(runner, runner_cfg);
    file_open(st, f, tb_path(runner_cfg) & "stim_val.txt", read_mode);
    check_equal(st = open_ok, true, "open via tb_path(runner_cfg)");
    readline(f, l);
    read(l, n);
    file_close(f);
    check_equal(n, 1234, "read via tb_path(runner_cfg)");
    test_runner_cleanup(runner);
    wait;
  end process main;
end architecture sim;
""",
        encoding="utf-8",
    )
    proc2 = run_tbf(
        [
            "run",
            "tb_vunit_fn_paths",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "work_fn_paths"),
            "--src",
            str(tb2),
        ]
    )
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    assert "RESULT=PASS" in proc2.stdout


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_compat_watchdog_resets_per_test(sim: str, tmp_path: Path) -> None:
    """Multi-test suite exceeding 1x watchdog total passes when each run() is under budget."""
    _require_shim(sim)
    pass_tb = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_wd_multi_ok is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_wd_multi_ok;

architecture sim of tb_vunit_wd_multi_ok is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    while test_suite loop
      if run("t1") then
        wait for 2 ms;
        check_equal(1, 1, "t1 ok");
      elsif run("t2") then
        wait for 2 ms;
        check_equal(2, 2, "t2 ok");
      elsif run("t3") then
        wait for 2 ms;
        check_equal(3, 3, "t3 ok");
      end if;
    end loop;
    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 3 ms);
end architecture sim;
"""
    ok_dir = tmp_path / "ok"
    ok_dir.mkdir(parents=True)
    code, blob, work = _run_bench(sim, ok_dir, "tb_vunit_wd_multi_ok", pass_tb)
    assert code == 0, blob
    assert "RESULT=PASS" in blob
    assert _TIMEOUT_MARK not in blob
    data = _load_summary(work, blob)
    assert len(data["tests"]) == 3
    assert data["totals"]["failures"] == 0

    hang_tb = """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_wd_multi_hang is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_wd_multi_hang;

architecture sim of tb_vunit_wd_multi_hang is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    while test_suite loop
      if run("t1") then
        wait for 2 ms;
        check_equal(1, 1, "t1 ok");
      elsif run("t2_hang") then
        wait for 10 ms;
        check_equal(2, 2, "should not reach");
      end if;
    end loop;
    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 3 ms);
end architecture sim;
"""
    hang_dir = tmp_path / "hang"
    hang_dir.mkdir(parents=True)
    code_h, blob_h, _work_h = _run_bench(
        sim,
        hang_dir,
        "tb_vunit_wd_multi_hang",
        hang_tb,
        "--stop-time",
        "50ms",
    )
    assert code_h != 0, blob_h
    assert "TBF FAIL" in blob_h
    assert _TIMEOUT_MARK in blob_h




