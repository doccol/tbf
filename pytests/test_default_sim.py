"""Default simulator resolution: --sim > TBF_SIM > .tbf.yaml > questa, nvc fallback.

The four-simulator identical-verdict invariant is tbf's own release gate
(``--tbf-sims`` and ``Run-TbfQuesta.bat``); these tests cover only how the
CLI picks ONE simulator when none is named.
"""

from __future__ import annotations

import json
import os

import pytest

from tbf import cli
from tbf_cosim import defsim
from tbf_cosim.sims import available_sims


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("TBF_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("TBF_SIM", raising=False)
    monkeypatch.delenv("TBF_QUESTA_SINGLE", raising=False)
    return tmp_path


def _installed(*names):
    monkeypatch_names = set(names)
    return lambda name: name in monkeypatch_names


def test_builtin_default_is_questa_when_installed(project, monkeypatch, capsys):
    monkeypatch.setattr(defsim, "_available", _installed("questa", "nvc"))
    assert defsim.resolve_sim(None) == "questa"
    assert capsys.readouterr().err == ""


def test_resolution_order(project, monkeypatch, capsys):
    monkeypatch.setattr(defsim, "_available", _installed("questa", "nvc", "ghdl", "fork"))
    (project / ".tbf.yaml").write_text("sim: ghdl\n", encoding="utf-8")
    assert defsim.resolve_sim(None) == "ghdl"  # config beats builtin
    monkeypatch.setenv("TBF_SIM", "fork")
    assert defsim.resolve_sim(None) == "fork"  # env beats config
    assert defsim.resolve_sim("nvc") == "nvc"  # explicit beats env
    assert capsys.readouterr().err == ""


def test_fallback_to_nvc_with_note(project, monkeypatch, capsys):
    monkeypatch.setattr(defsim, "_available", _installed("nvc", "ghdl"))
    assert defsim.resolve_sim(None) == "nvc"
    err = capsys.readouterr().err
    assert err.strip() == "tbf: questa not found, using nvc (set TBF_SIM or --sim)"


def test_fallback_applies_to_env_and_config_defaults(project, monkeypatch, capsys):
    monkeypatch.setattr(defsim, "_available", _installed("ghdl"))
    (project / ".tbf.yaml").write_text("sim: questa\n", encoding="utf-8")
    assert defsim.resolve_sim(None) == "ghdl"  # nvc missing too
    assert "questa not found, using ghdl" in capsys.readouterr().err
    monkeypatch.setenv("TBF_SIM", "fork")
    assert defsim.resolve_sim(None) == "ghdl"
    assert "fork not found, using ghdl" in capsys.readouterr().err


def test_explicit_unavailable_is_not_rewritten(project, monkeypatch, capsys):
    monkeypatch.setattr(defsim, "_available", _installed("nvc"))
    assert defsim.resolve_sim("questa") == "questa"
    assert capsys.readouterr().err == ""


def test_explicit_questa_unavailable_exits_2(project, monkeypatch, capsys):
    from tbf_cosim.sims import QuestaSim

    monkeypatch.setattr(QuestaSim, "available", lambda self: False)
    try:
        rc = cli.main(["run", "tb_tbf_core", "--sim", "questa"])
    except SystemExit as exc:
        rc = exc.code
    assert rc == 2
    assert "not available" in capsys.readouterr().err


def test_unknown_default_name_is_an_error(project, monkeypatch):
    monkeypatch.setenv("TBF_SIM", "modelsim")
    with pytest.raises(SystemExit):
        defsim.resolve_sim(None)


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "tb_x"],
        ["daemon", "tb_x"],
        ["verify", "fuzz", "tb_x"],
        ["verify", "shrink", "tb_x", "--script", "s"],
        ["verify", "fault", "tb_x"],
        ["verify", "whatif", "tb_x"],
        ["verify", "rewind", "tb_x"],
        ["verify", "bisect", "tb_x", "--good", "a"],
        ["configs", "run", "tb_x", "p.yaml"],
        ["flow", "f.yaml"],
    ],
)
def test_sim_optional_on_every_verb(argv, project, monkeypatch):
    monkeypatch.setattr(defsim, "_available", _installed("questa"))
    args = cli.build_parser().parse_args(argv)
    assert args.sim is None
    defsim.apply_default_sim(args)
    assert args.sim == "questa"


def test_flow_board_and_cross_sim_keep_sim_unset(project, monkeypatch):
    monkeypatch.setattr(defsim, "_available", _installed("questa"))
    args = cli.build_parser().parse_args(["flow", "f.yaml", "--board", "10.0.0.2"])
    defsim.apply_default_sim(args)
    assert args.sim is None
    args = cli.build_parser().parse_args(["verify", "metamorphic", "tb_x", "--law", "cross-sim"])
    defsim.apply_default_sim(args)
    assert args.sim is None


def test_explicit_sim_still_wins_in_parser(project, monkeypatch):
    monkeypatch.setattr(defsim, "_available", _installed("questa", "nvc"))
    args = cli.build_parser().parse_args(["run", "tb_x", "--sim", "ghdl"])
    defsim.apply_default_sim(args)
    assert args.sim == "ghdl"


def test_parse_sims_single_default_and_all(monkeypatch):
    assert defsim.parse_sims(None, "nvc") == ["nvc"]
    assert defsim.parse_sims("ghdl, nvc,ghdl", "questa") == ["ghdl", "nvc"]
    found = list(available_sims())
    assert defsim.parse_sims("all") == found
    assert defsim.parse_sims("all,nvc") == list(dict.fromkeys(found + ["nvc"]))


def test_parse_sims_all_includes_forkline_only_on_request(monkeypatch):
    monkeypatch.setattr(defsim, "_available", lambda name: name == "forkline")
    assert "forkline" not in defsim.parse_sims("all")
    assert defsim.parse_sims("all", include_candidates=True)[-1] == "forkline"


def test_campaign_default_is_single_sim_and_all_opts_in(project, monkeypatch):
    import tbf.campaign as camp

    seen = []

    def fake(tbs, sims, *a, **k):
        seen.append(list(sims))
        raise RuntimeError("stop")

    monkeypatch.setattr(camp, "run_campaign", fake)
    base = ["verify", "fault", "tb_tbf_core", "--campaign", "--sim", "nvc"]
    for extra, want in (([], ["nvc"]), (["--sims", "all"], list(available_sims()))):
        args = cli.build_parser().parse_args(base + extra)
        with pytest.raises(RuntimeError):
            camp.cmd_campaign(args)
        assert seen[-1] == want


def test_lrm_pack_default_is_single_and_all_is_opt_in(project, monkeypatch):
    import tbf.lrm_pack as lp

    monkeypatch.setattr(defsim, "_available", _installed("questa", "nvc"))
    assert lp._sims_from_arg(None) == ["questa"]
    monkeypatch.setattr(lp, "_default_sims", lambda: ["ghdl", "nvc"])
    assert lp._sims_from_arg("all") == ["ghdl", "nvc"]
    assert lp._sims_from_arg("nvc,ghdl") == ["nvc", "ghdl"]


def test_cross_sim_without_sims_explains_opt_in():
    from tbf.metamorphic import _parse_sims

    with pytest.raises(ValueError, match="--sims all"):
        _parse_sims(None, None)
    names = _parse_sims("all", None) if len(available_sims()) >= 2 else ["x", "y"]
    assert len(names) >= 2


def test_bisect_sims_default_and_all(project, monkeypatch):
    from tbf import bisect_dd

    sims = list(available_sims())
    if not sims:
        pytest.skip("no simulator installed")

    seen = []

    def fake(tb, sim, *a, **k):
        seen.append(sim)
        raise RuntimeError("stop")

    monkeypatch.setattr(bisect_dd, "run_bisect", fake)
    monkeypatch.setattr(defsim, "_available", _installed("nvc"))
    base = ["verify", "bisect", "tb_x", "--good", "a", "--bad", "b"]
    for argv, want in ((base, "nvc"), (base + ["--sim", "ghdl,nvc"], "ghdl"), (base + ["--sim", "all"], sims[0])):
        args = cli.build_parser().parse_args(argv)
        defsim.apply_default_sim(args)
        with pytest.raises(RuntimeError):
            bisect_dd.cmd_bisect(args)
        assert seen[-1] == want


def test_cap_jobs_questa_single_session(monkeypatch, capsys):
    monkeypatch.setenv("TBF_QUESTA_SINGLE", "1")
    assert defsim.cap_jobs("questa", 8) == 1
    assert "one session" in capsys.readouterr().err
    assert defsim.cap_jobs("nvc", 8) == 8
    monkeypatch.setenv("TBF_QUESTA_SINGLE", "0")
    assert defsim.cap_jobs("questa", 8) == 8
    monkeypatch.delenv("TBF_QUESTA_SINGLE")
    assert defsim.cap_jobs("questa", 8) == (1 if os.name == "nt" else 8)


def test_env_sims_reports_default(project, monkeypatch, capsys):
    monkeypatch.setattr(defsim, "_available", _installed("nvc"))
    assert cli.main(["env", "sims", "--format", "json"]) == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["default"] == {"sim": "nvc", "source": "builtin", "requested": "questa"}
    assert captured.err == ""
    assert cli.main(["env", "sims"]) == 0
    assert "default\tnvc\tbuiltin\t(requested questa, not installed)" in capsys.readouterr().out


@pytest.mark.skipif("nvc" not in available_sims(), reason="nvc not installed")
def test_run_without_sim_uses_default(project, monkeypatch, capsys):
    monkeypatch.setenv("TBF_SIM", "nvc")
    rc = cli.main(["run", "tb_tbf_core"])
    out = capsys.readouterr().out
    assert rc == 0 and "sim=nvc" in out
