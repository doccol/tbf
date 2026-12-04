"""pytest fixtures for tbf co-simulation.

Register with ``pytest_plugins = ["tbf_cosim.pytest_plugin"]`` or the
``pytest11`` entry point. ``tbf_sim`` is parametrized over ``--tbf-sims``
(default: every simulator whose binary is present) with ids ``ghdl``, ``nvc``,
``fork``, and ``questa``. A missing binary is a skip, not an error.

``tbf.run`` asserts ``expect`` (``pass``, ``fail``, or ``timeout``) and stores
``tbf_suite``, ``tbf_checks``, ``tbf_failures``, ``tbf_calls``, and
``tbf_us_per_call`` on the test item. ``tbf_us_per_call`` is simulator wall
time per call, including VHDL work.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from .registry import Registry
from .session import Session
from .sims import available_sims, get_sim

_KEEP: list[tuple[str, Path]] = []


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--tbf-sims", default="", help="comma list: ghdl,nvc,fork,questa (default: available)")
    parser.addoption("--tbf-cosim-mode", default="auto", choices=("auto", "fifo", "file"))
    parser.addoption("--tbf-timeout", type=float, default=120.0)
    parser.addoption("--tbf-call-timeout", type=float, default=10.0)
    parser.addoption("--tbf-keep", action="store_true", help="copy co-sim workdirs under pytests/_keep")


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "tbf_sim" not in metafunc.fixturenames:
        return
    raw = metafunc.config.getoption("--tbf-sims").strip()
    if raw:
        names = [part.strip() for part in raw.split(",") if part.strip()]
    else:
        names = list(available_sims())
    params = []
    if not names:
        params.append(pytest.param(None, marks=pytest.mark.skip(reason="no tbf simulator is available")))
    for name in names:
        try:
            sim = get_sim(name)
        except KeyError:
            params.append(pytest.param(name, marks=pytest.mark.skip(reason=f"unknown simulator {name}")))
            continue
        if not sim.available():
            params.append(pytest.param(sim, id=name, marks=pytest.mark.skip(reason=f"{name} is not available")))
        else:
            params.append(pytest.param(sim, id=name))
    metafunc.parametrize("tbf_sim", params)


class TbfHarness:
    def __init__(self, request: pytest.FixtureRequest, sim, tmp_path: Path) -> None:
        self.request = request
        self.sim = sim
        self.workdir = tmp_path
        self.registry = Registry()
        self.config = request.config

    def handler(self, name: str | None = None, numpy: bool = False):
        return self.registry.handler(name, numpy=numpy)

    def run(
        self,
        top: str,
        sources: list[str],
        generics: dict | None = None,
        expect: str = "pass",
        timeout: float | None = None,
        call_timeout: float | None = None,
        mode: str | None = None,
        tbf_sources: list[str] | None = None,
        poll_limit: int | None = None,
    ):
        """Run one co-sim test. call_timeout=None uses the option default, 0 disables it."""
        if timeout is None:
            timeout = float(self.config.getoption("--tbf-timeout"))
        if call_timeout is None:
            call_timeout = float(self.config.getoption("--tbf-call-timeout"))
        if call_timeout == 0:
            call_timeout = None
        if mode is None:
            mode = str(self.config.getoption("--tbf-cosim-mode"))
        session = Session(
            self.sim,
            workdir=str(self.workdir),
            top=top,
            sources=list(sources),
            registry=self.registry,
            generics=generics,
            mode=mode,
            timeout=timeout,
            call_timeout=call_timeout,
            tbf_sources=tbf_sources,
            poll_limit=poll_limit if poll_limit is not None else 2_000_000,
        )
        result = session.run()
        summary = result.summary or {}
        totals = summary.get("totals") or {}
        suite = summary.get("suite") or top
        checks = totals.get("checks", 0)
        failures = totals.get("failures", len(result.failures))
        calls = result.server_stats.calls
        props = self.request.node.user_properties
        props.extend(
            [
                ("tbf_suite", suite),
                ("tbf_checks", checks),
                ("tbf_failures", failures),
                ("tbf_calls", calls),
                ("tbf_us_per_call", result.us_per_call),
            ]
        )
        if self.config.getoption("--tbf-keep"):
            dest = Path(__file__).resolve().parents[2] / "pytests" / "_keep" / self.request.node.name
            if dest.exists():
                shutil.move(str(dest), str(dest) + ".aside")
            shutil.copytree(self.workdir, dest)
        if expect == "pass":
            result.assert_passed()
        elif expect == "fail":
            result.assert_failed()
        elif expect == "timeout":
            if not result.timed_out:
                raise AssertionError("expected watchdog timeout\n" + result.report())
        else:
            raise ValueError(f"expect must be pass, fail, or timeout, got {expect!r}")
        return result


@pytest.fixture
def tbf(request: pytest.FixtureRequest, tbf_sim, tmp_path: Path) -> TbfHarness:
    if tbf_sim is None:
        pytest.skip("no tbf simulator is available")
    return TbfHarness(request, tbf_sim, tmp_path)


def pytest_terminal_summary(terminalreporter, exitstatus: int, config: pytest.Config) -> None:
    rows = []
    for status in ("passed", "failed", "skipped", "error"):
        for rep in terminalreporter.stats.get(status, []):
            props = dict(getattr(rep, "user_properties", []) or [])
            if "tbf_calls" not in props:
                continue
            us = props.get("tbf_us_per_call")
            us_txt = "" if us is None else f"{us:.1f}"
            rows.append(
                (
                    props.get("tbf_suite", ""),
                    getattr(rep, "nodeid", ""),
                    props.get("tbf_checks", ""),
                    props.get("tbf_failures", ""),
                    props.get("tbf_calls", ""),
                    us_txt,
                )
            )
    if not rows:
        return
    terminalreporter.write_sep("=", "tbf co-sim")
    terminalreporter.write_line(f"{'suite':<24} {'test':<40} {'checks':>7} {'failures':>8} {'calls':>7} {'us/call':>10}")
    for suite, nodeid, checks, failures, calls, us in rows:
        test = nodeid.split("::")[-1][:40]
        terminalreporter.write_line(
            f"{str(suite)[:24]:<24} {test:<40} {str(checks):>7} {str(failures):>8} {str(calls):>7} {us:>10}"
        )
