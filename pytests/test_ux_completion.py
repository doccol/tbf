"""Tests for human UX features: dynamic shell completion, bare guides, typo hints, try-next cards, and top-level signoff."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tbf._entry import main as entry_main
from tbf.cli import build_parser, main
from tbf.human_fmt import format_card
from tbf.ux import (
    complete_entries,
    complete_words,
    detect_shell,
    format_group_guide,
    format_project_guide,
    format_verify_guide,
    install_completion,
    render_completion_script,
    suggest_testbenches,
)


def _setup_workspace(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    rtl = proj / "rtl"
    tb = proj / "tb"
    constr = proj / "constr"
    rtl.mkdir(parents=True)
    tb.mkdir(parents=True)
    constr.mkdir(parents=True)

    (rtl / "cnt.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity cnt is port (clk : in std_logic; q : out std_logic); end entity;\n"
        "architecture rtl of cnt is begin q <= clk; end architecture;\n",
        encoding="utf-8",
    )
    (tb / "tb_alpha.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "library tbf; use tbf.tbf_pkg.all;\n"
        "entity tb_alpha is\n"
        "  generic (\n"
        "    WIDTH : positive := 8;\n"
        "    DEPTH : integer := 16\n"
        "  );\n"
        "end entity;\n"
        "architecture sim of tb_alpha is begin\n"
        "  process begin\n"
        "    if tbf_run(\"smoke_a\") then end if;\n"
        "    if tbf_run(\"burst_b\") then end if;\n"
        "    wait;\n"
        "  end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    (tb / "tb_beta.vhd").write_text(
        "entity tb_beta is end entity;\n",
        encoding="utf-8",
    )
    (constr / "clocks.sdc").write_text(
        "create_clock -period 10 [get_ports clk]\n",
        encoding="utf-8",
    )
    (proj / ".tbf.yaml").write_text(
        "sim: nvc\n"
        "sources:\n"
        "  - rtl/*.vhd\n"
        "  - tb/*.vhd\n"
        "benches:\n"
        "  tb_alpha:\n"
        "    tags: [smoke, fast]\n"
        "  tb_beta:\n"
        "    tags: [nightly]\n",
        encoding="utf-8",
    )
    return proj


def test_dynamic_complete_words_commands_flags_values_and_workspace(tmp_path: Path) -> None:
    proj = _setup_workspace(tmp_path)
    parser = build_parser()

    # Top-level commands hide deprecated aliases and expose clean commands + signoff
    top_cmds = complete_words(["tbf", ""], 1, start_cwd=proj, parser=parser)
    for expected in ("run", "signoff", "verify", "gen", "env", "configs", "flow"):
        assert expected in top_cmds
    for hidden in ("sims", "cache", "new", "riggen", "meta", "shrink", "fuzz", "fault", "mutate"):
        assert hidden not in top_cmds

    # verify subcommands
    v_cmds = complete_words(["tbf", "verify", "s"], 2, start_cwd=proj, parser=parser)
    assert "signoff" in v_cmds and "slice" in v_cmds and "shrink" in v_cmds

    # env subcommands include completion
    e_cmds = complete_words(["tbf", "env", ""], 2, start_cwd=proj, parser=parser)
    assert "completion" in e_cmds and "doctor" in e_cmds and "sims" in e_cmds

    # Flag completion & --flag=val completion
    r_flags = complete_words(["tbf", "run", "--iso"], 2, start_cwd=proj, parser=parser)
    assert "--isolate-tests" in r_flags
    s_flags = complete_words(["tbf", "signoff", "--aff"], 2, start_cwd=proj, parser=parser)
    assert "--affected-since" in s_flags
    eq_fmts = complete_words(["tbf", "run", "--format=l"], 2, start_cwd=proj, parser=parser)
    assert eq_fmts == ["--format=llm"]

    # Option value completion: --sims comma list, --stages comma list, --tag, --dut, --sdc
    sims_comma = complete_words(["tbf", "signoff", "--sims", "nvc,"], 3, start_cwd=proj, parser=parser)
    assert all(item.startswith("nvc,") and item != "nvc,nvc" for item in sims_comma)

    stages_comma = complete_words(["tbf", "verify", "signoff", "--stages", "run,c"], 4, start_cwd=proj, parser=parser)
    assert stages_comma == ["run,cdc", "run,chaos"]

    tags = complete_words(["tbf", "signoff", "--tag", "f"], 3, start_cwd=proj, parser=parser)
    assert tags == ["fast"]

    vhdl_paths = complete_words(["tbf", "signoff", "--dut", "rtl/"], 3, start_cwd=proj, parser=parser)
    assert "rtl/cnt.vhd" in vhdl_paths

    sdc_paths = complete_words(["tbf", "verify", "cdc", "--sdc", "constr/"], 4, start_cwd=proj, parser=parser)
    assert "constr/clocks.sdc" in sdc_paths

    # Positional bench names & tb::subtest completion
    tbs = complete_words(["tbf", "run", "--sim", "nvc", "tb_"], 4, start_cwd=proj, parser=parser)
    assert "tb_alpha" in tbs and "tb_beta" in tbs

    subs = complete_words(["tbf", "run", "tb_alpha::s"], 2, start_cwd=proj, parser=parser)
    assert subs == ["tb_alpha::smoke_a"]
    all_subs = complete_words(["tbf", "run", "tb_alpha::"], 2, start_cwd=proj, parser=parser)
    assert all_subs == ["tb_alpha::smoke_a", "tb_alpha::burst_b"]


def test_completion_scripts_install_and_cli(tmp_path: Path, monkeypatch, capsys) -> None:
    for sh in ("bash", "zsh", "fish", "powershell"):
        txt = render_completion_script(sh)
        assert "_complete" in txt
    assert "--describe" in render_completion_script("zsh")
    assert "_describe" in render_completion_script("zsh")
    assert "--describe" in render_completion_script("fish")
    assert "COMP_WORDBREAKS" in render_completion_script("bash")

    with pytest.raises(ValueError, match="unsupported shell"):
        render_completion_script("tcsh")

    # Idempotent install for zsh, fish, bash, powershell under mocked HOME
    for sh, expected_rel in (
        ("bash", ".bashrc"),
        ("zsh", ".zshrc"),
        ("fish", ".config/fish/completions/tbf.fish"),
        ("powershell", "Documents/PowerShell/Microsoft.PowerShell_profile.ps1"),
    ):
        fake_home = tmp_path / f"home_{sh}"
        fake_home.mkdir()
        out_sh, dest, changed1 = install_completion(sh, home=fake_home)
        assert out_sh == sh
        assert dest == (fake_home / expected_rel).resolve()
        assert changed1 is True
        assert dest.is_file()
        _sh2, _dest2, changed2 = install_completion(sh, home=fake_home)
        assert changed2 is False

    # detect_shell & CLI `tbf env completion` / `tbf _complete`
    monkeypatch.setenv("SHELL", "/usr/bin/zsh")
    assert detect_shell() == "zsh"
    fake_cli_home = tmp_path / "cli_home"
    fake_cli_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_cli_home))

    capsys.readouterr()
    assert main(["env", "completion", "fish"]) == 0
    assert "__tbf_complete" in capsys.readouterr().out

    assert main(["env", "completion", "--install"]) == 0
    out_inst = capsys.readouterr().out
    assert "zsh completion installed" in out_inst
    assert (fake_cli_home / ".zshrc").is_file()

    assert main(["_complete", "1", "--", "tbf", "si"]) == 0
    assert "signoff" in capsys.readouterr().out.splitlines()


def test_bash_wordbreaks_real_shell_and_describe(tmp_path: Path, monkeypatch, capsys) -> None:
    proj = _setup_workspace(tmp_path)
    monkeypatch.setenv("TBF_COMPLETE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.chdir(proj)

    # Unit-level --shell bash + --line/--point/--wordbreaks reconstruction
    capsys.readouterr()
    wb = " \t\n\"'@><=;|&(:"
    assert (
        entry_main(
            [
                "_complete",
                "--shell",
                "bash",
                "--line",
                "tbf run tb_alpha::",
                "--point",
                "18",
                "--wordbreaks",
                wb,
                "5",
                "--",
                "tbf",
                "run",
                "tb_alpha",
                ":",
                ":",
                "",
            ]
        )
        == 0
    )
    assert capsys.readouterr().out.splitlines() == ["smoke_a", "burst_b"]

    assert (
        entry_main(
            [
                "_complete",
                "--shell",
                "bash",
                "--line",
                "tbf run tb_alpha:",
                "--point",
                "17",
                "--wordbreaks",
                wb,
                "4",
                "--",
                "tbf",
                "run",
                "tb_alpha",
                ":",
                "",
            ]
        )
        == 0
    )
    assert capsys.readouterr().out.splitlines() == [":smoke_a", ":burst_b"]

    assert (
        entry_main(
            [
                "_complete",
                "--shell",
                "bash",
                "--line",
                "tbf run --format=l",
                "--point",
                "18",
                "--wordbreaks",
                wb,
                "4",
                "--",
                "tbf",
                "run",
                "--format",
                "=",
                "l",
            ]
        )
        == 0
    )
    assert capsys.readouterr().out.splitlines() == ["llm"]

    # --describe emits value<TAB>description lines
    assert entry_main(["_complete", "--describe", "1", "--", "tbf", "si"]) == 0
    desc_out = capsys.readouterr().out.splitlines()
    assert any(line.startswith("signoff\t") for line in desc_out)

    # End-to-end execution in real bash with COMP_WORDBREAKS containing ':' and '='
    if shutil.which("bash"):
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        tbf_bin = bin_dir / "tbf"
        tbf_bin.write_text(
            f"#!/bin/sh\nexec {sys.executable} -m tbf \"$@\"\n",
            encoding="utf-8",
        )
        tbf_bin.chmod(0o755)
        py_root = str(Path(__file__).resolve().parents[1] / "py")
        env = dict(
            os.environ,
            PATH=f"{bin_dir}:{os.environ.get('PATH', '')}",
            PYTHONPATH=py_root,
            TBF_COMPLETE_CACHE_DIR=str(tmp_path / "cache"),
        )
        bash_script = (
            'set -e\n'
            'eval "$(tbf env completion bash)"\n'
            'COMP_WORDBREAKS=" \t\n\\"\'@><=;|&(:"\n'
            'COMP_LINE="tbf run tb_alpha::s"\n'
            'COMP_POINT=${#COMP_LINE}\n'
            'COMP_WORDS=(tbf run tb_alpha : : s)\n'
            'COMP_CWORD=5\n'
            '_tbf_complete\n'
            'echo "SUB=${COMPREPLY[*]}"\n'
            'COMP_LINE="tbf run --format=l"\n'
            'COMP_POINT=${#COMP_LINE}\n'
            'COMP_WORDS=(tbf run --format = l)\n'
            'COMP_CWORD=4\n'
            '_tbf_complete\n'
            'echo "FMT=${COMPREPLY[*]}"\n'
        )
        res = subprocess.run(["bash", "-c", bash_script], cwd=proj, env=env, capture_output=True, text=True, check=True)
        assert "SUB=smoke_a" in res.stdout
        assert "FMT=llm" in res.stdout


def test_completion_schema_and_bench_caching(tmp_path: Path, monkeypatch, capsys) -> None:
    proj = _setup_workspace(tmp_path)
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("TBF_COMPLETE_CACHE_DIR", str(cache_dir))
    monkeypatch.delenv("TBF_COMPLETE_NO_CACHE", raising=False)
    monkeypatch.chdir(proj)

    # Cold call populates schema & bench caches
    capsys.readouterr()
    assert entry_main(["_complete", "2", "--", "tbf", "run", ""]) == 0
    first = capsys.readouterr().out.splitlines()
    assert "tb_alpha" in first and "tb_beta" in first

    # Warm call must hit schema cache WITHOUT calling build_parser()
    def _boom():
        raise AssertionError("build_parser() must not run on warm completion cache hit")

    monkeypatch.setattr("tbf.cli.build_parser", _boom)
    assert entry_main(["_complete", "1", "--", "tbf", "si"]) == 0
    assert "signoff" in capsys.readouterr().out.splitlines()
    assert entry_main(["_complete", "2", "--", "tbf", "run", "tb_"]) == 0
    assert "tb_alpha" in capsys.readouterr().out.splitlines()

    # Adding a new bench invalidates bench cache immediately
    new_tb = proj / "tb" / "tb_gamma.vhd"
    new_tb.write_text("entity tb_gamma is end entity;\n", encoding="utf-8")
    st_dir = (proj / "tb").stat()
    os.utime(proj / "tb", ns=(st_dir.st_atime_ns, st_dir.st_mtime_ns + 5_000_000_000))
    assert entry_main(["_complete", "2", "--", "tbf", "run", "tb_"]) == 0
    warm2 = capsys.readouterr().out.splitlines()
    assert "tb_gamma" in warm2

    # In-place edit of bench file name invalidates bench cache
    new_tb.write_text("entity tb_delta is end entity;\n", encoding="utf-8")
    st_file = new_tb.stat()
    os.utime(new_tb, ns=(st_file.st_atime_ns, st_file.st_mtime_ns + 5_000_000_000))
    assert entry_main(["_complete", "2", "--", "tbf", "run", "tb_"]) == 0
    warm3 = capsys.readouterr().out.splitlines()
    assert "tb_delta" in warm3 and "tb_gamma" not in warm3

    # Removing bench file invalidates bench cache
    new_tb.unlink()
    os.utime(proj / "tb", ns=(st_dir.st_atime_ns, st_dir.st_mtime_ns + 10_000_000_000))
    assert entry_main(["_complete", "2", "--", "tbf", "run", "tb_"]) == 0
    warm4 = capsys.readouterr().out.splitlines()
    assert "tb_delta" not in warm4


def test_rich_positional_generic_and_profile_completion(tmp_path: Path) -> None:
    proj = _setup_workspace(tmp_path)
    (proj / "profiles.yaml").write_text(
        "profiles:\n"
        "  small:\n"
        "    WIDTH: 8\n"
        "  wide:\n"
        "    WIDTH: 32\n",
        encoding="utf-8",
    )
    (proj / "proof.sby").write_text("[options]\nmode bmc\n", encoding="utf-8")
    (proj / "legacy_tb.vhd").write_text("entity legacy_tb is end entity;\n", encoding="utf-8")
    (proj / "xsim_run.json").write_text("{}\n", encoding="utf-8")
    parser = build_parser()

    # Multi-positional completion: configs show <profile_yaml> <profile>
    yaml_cands = complete_words(["tbf", "configs", "show", "pr"], 3, start_cwd=proj, parser=parser)
    assert "profiles.yaml" in yaml_cands
    prof_cands = complete_words(["tbf", "configs", "show", "profiles.yaml", ""], 4, start_cwd=proj, parser=parser)
    assert prof_cands == ["small", "wide"]
    prof_w = complete_words(["tbf", "configs", "show", "profiles.yaml", "w"], 4, start_cwd=proj, parser=parser)
    assert prof_w == ["wide"]

    # configs run <tb> <profile_yaml>
    cfg_run_yaml = complete_words(["tbf", "configs", "run", "tb_alpha", "p"], 4, start_cwd=proj, parser=parser)
    assert "profiles.yaml" in cfg_run_yaml

    # Other positional dests: path (formal), legacy (gen shadow), results (verify xsim)
    formal_cands = complete_words(["tbf", "verify", "formal", ""], 3, start_cwd=proj, parser=parser)
    assert "proof.sby" in formal_cands and "rtl/" in formal_cands
    shadow_cands = complete_words(["tbf", "gen", "shadow", ""], 3, start_cwd=proj, parser=parser)
    assert "legacy_tb.vhd" in shadow_cands
    xsim_cands = complete_words(["tbf", "verify", "xsim", ""], 3, start_cwd=proj, parser=parser)
    assert "xsim_run.json" in xsim_cands

    # Generic completion (-g and --generic=) from entity generic(...)
    gen_entries = complete_entries(["tbf", "run", "tb_alpha", "-g", ""], 4, start_cwd=proj, parser=parser)
    assert [v for v, _d in gen_entries] == ["WIDTH=", "DEPTH="]
    assert "positive" in gen_entries[0][1]

    gen_post_tb = complete_words(["tbf", "run", "-g", "D", "tb_alpha"], 3, start_cwd=proj, parser=parser)
    assert gen_post_tb == ["DEPTH="]

    gen_glued = complete_words(["tbf", "run", "tb_alpha", "-gW"], 3, start_cwd=proj, parser=parser)
    assert gen_glued == ["-gWIDTH="]

    gen_eq = complete_words(["tbf", "signoff", "tb_alpha", "--generic=W"], 3, start_cwd=proj, parser=parser)
    assert gen_eq == ["--generic=WIDTH="]


def test_bare_and_verify_guides_project_aware(tmp_path: Path, monkeypatch, capsys) -> None:
    # 1. Directory with only a DUT and no .tbf.yaml
    dut_only = tmp_path / "dut_only"
    dut_only.mkdir()
    (dut_only / "alu.vhd").write_text("entity alu is end entity;\n", encoding="utf-8")
    monkeypatch.chdir(dut_only)
    capsys.readouterr()
    assert main([]) == 0
    out_dut = capsys.readouterr().out
    assert "tbf gen init" in out_dut
    assert "tbf gen tb alu.vhd" in out_dut

    # 2. Workspace with .tbf.yaml + recent failing summary
    proj = _setup_workspace(tmp_path)
    sum_dir = proj / "build" / "tbf-run" / "nvc" / "tb_alpha"
    sum_dir.mkdir(parents=True)
    (sum_dir / "tbf_summary.json").write_text(
        json.dumps({"sim": "nvc", "result": "FAIL", "totals": {"checks": 1, "failures": 1}}),
        encoding="utf-8",
    )
    guide = format_project_guide(start_cwd=proj, color=False)
    assert ".tbf.yaml" in guide
    assert "tb_alpha" in guide
    assert "--triage" in guide
    assert "tbf signoff --discover --affected-since HEAD~1" in guide
    assert "tbf env completion --install" in guide

    monkeypatch.chdir(proj)
    for grp, needle in (
        ("verify", "tbf verify signoff"),
        ("gen", "tbf gen init"),
        ("env", "tbf env doctor"),
        ("configs", "tbf configs sweep"),
        ("cosim", "tbf cosim serve"),
    ):
        capsys.readouterr()
        assert main([grp]) == 0
        g_out = capsys.readouterr().out
        assert needle in g_out
        assert grp in format_group_guide(grp, start_cwd=proj)

    capsys.readouterr()
    with pytest.raises(SystemExit) as exc_h:
        main(["gen", "--help"])
    assert exc_h.value.code == 0
    assert "<subcommand>" in capsys.readouterr().out

    # Sanity check direct helper
    assert "Sign-Off" in format_verify_guide(start_cwd=proj)


def test_typo_suggestions_and_top_level_signoff_and_clean_help(tmp_path: Path, monkeypatch, capsys) -> None:
    proj = _setup_workspace(tmp_path)
    parser = build_parser()

    # Decluttered tbf --help hides brace dump and separates deprecated aliases
    help_txt = parser.format_help()
    assert "usage: tbf [-h] [--version] <command> ..." in help_txt
    assert "deprecated aliases" in help_txt
    assert help_txt.index("deprecated aliases") > help_txt.index("signoff")

    # Command & subcommand typos print Did you mean
    capsys.readouterr()
    with pytest.raises(SystemExit) as exc1:
        parser.parse_args(["verfy"])
    assert exc1.value.code == 2
    assert "Did you mean: tbf verify?" in capsys.readouterr().err

    capsys.readouterr()
    with pytest.raises(SystemExit) as exc2:
        parser.parse_args(["verify", "singoff"])
    assert exc2.value.code == 2
    assert "Did you mean: tbf verify signoff?" in capsys.readouterr().err

    # Flag typo inside nested subcommand uses active subparser options
    capsys.readouterr()
    with pytest.raises(SystemExit) as exc3:
        parser.parse_args(["run", "tb_alpha", "--formatt", "llm"])
    assert exc3.value.code == 2
    assert "Did you mean: --format?" in capsys.readouterr().err

    capsys.readouterr()
    with pytest.raises(SystemExit) as exc4:
        parser.parse_args(["signoff", "tb_alpha", "--minscore", "80"])
    assert exc4.value.code == 2
    assert "Did you mean: --min-score?" in capsys.readouterr().err

    # Bench typo helper + missing testbench hint in `tbf run`
    assert suggest_testbenches("tb_alph", start_cwd=proj)[0] == "tb_alpha"
    monkeypatch.chdir(proj)
    capsys.readouterr()
    rc_miss = main(["run", "tb_alph", "--sim", "nvc"])
    assert rc_miss == 2
    err_miss = capsys.readouterr().err
    assert "did you mean: tb_alpha" in err_miss

    # Top-level `tbf signoff` shortcut parses identically & dispatches cleanly
    ns = parser.parse_args(["signoff", "--discover", "--affected-since", "HEAD~1", "--format", "llm"])
    assert ns.discover is True
    assert ns.affected_since == "HEAD~1"
    monkeypatch.setattr(
        "tbf.commands.signoff.run_signoff",
        lambda tb, **_k: (
            0,
            {
                "verdict": "PASS",
                "tb": tb,
                "counts": {"passed": 1, "executed": 1, "failed": 0, "skipped": 0},
                "wall_ms": 5,
                "stages": {"run": {"status": "pass"}},
            },
        ),
    )
    capsys.readouterr()
    assert main(["signoff", "tb_alpha", "--format", "llm"]) == 0
    assert "SIGNOFF PASS tb_alpha" in capsys.readouterr().out


def test_format_card_and_signoff_try_next_recommendations(monkeypatch, capsys) -> None:
    pass_txt = format_card(
        {"suite": "tb_ok", "result": "PASS", "tests": [{"name": "t1"}], "totals": {"checks": 3, "failures": 0}},
        sim="nvc",
        wall_ms=10,
        cache="hit",
    )
    assert pass_txt == "PASS  tb_ok  (1 tests, 3 checks, nvc, 10 ms, cache=hit)"

    multi_fail = format_card(
        {
            "suite": "tb_multi",
            "result": "FAIL",
            "tests": [{"name": "t1"}, {"name": "t2"}],
            "totals": {"checks": 2, "failures": 1},
            "failures": [{"test": "t2", "t_ns": 50, "what": "mismatch"}],
        },
        sim="nvc",
    )
    assert "try next:" in multi_fail
    assert "tbf run tb_multi --failed" in multi_fail
    assert "--triage" in multi_fail

    single_fail = format_card(
        {
            "suite": "tb_one",
            "result": "FAIL",
            "tests": [{"name": "check_wr"}],
            "totals": {"checks": 1, "failures": 1},
            "failures": [{"test": "check_wr", "t_ns": 20, "what": "bad value"}],
        },
        sim="nvc",
    )
    assert "tbf run tb_one::check_wr" in single_fail

    # Compile ERROR cards (missing unit, generic compile error, sim_crash)
    err_missing = format_card(
        {"totals": None, "error": "** Error: design unit foo_pkg not found in library work"},
        raw_log="** Error: design unit foo_pkg not found in library work\n",
        tb="tb_alpha",
        sim="nvc",
    )
    assert "try next:" in err_missing
    assert "tbf env sources tb_alpha" in err_missing
    assert "tbf gen init" in err_missing

    err_crash = format_card(
        {
            "totals": None,
            "error": "sim_crash",
            "compile_diagnostics": {
                "stage": "sim_crash",
                "diagnostics": [{"stage": "sim_crash", "message": "internal panic"}],
            },
        },
        tb="tb_alpha",
        sim="forkline",
    )
    assert "try next:" in err_crash
    assert "tbf run tb_alpha --sim nvc" in err_crash
    assert "RUST_BACKTRACE" not in err_crash

    # Signoff human output emits stage-aware try-next commands, leaving --format llm/json untouched
    fail_doc = {
        "schema_version": 1,
        "tb": "tb_alpha",
        "dut": "rtl/cnt.vhd",
        "dut_top": "cnt",
        "verdict": "FAIL",
        "returncode": 1,
        "wall_ms": 42,
        "counts": {"passed": 1, "failed": 2, "errored": 0, "skipped": 0, "executed": 3},
        "stages": {
            "run": {"status": "pass", "wall_ms": 10},
            "cdc": {"status": "fail", "wall_ms": 12, "findings_total": 1},
            "chaos": {"status": "fail", "wall_ms": 15, "divergences_count": 1},
            "formal": {"status": "fail", "wall_ms": 5, "solver_status": "SAT"},
        },
        "actionable_next_steps": ["Resolve CDC finding"],
    }
    monkeypatch.setattr("tbf.commands.signoff.run_signoff", lambda tb, **_k: (1, fail_doc))
    capsys.readouterr()
    assert main(["signoff", "tb_alpha", "--format", "human"]) == 1
    out_h = capsys.readouterr().out
    assert "  try next: tbf verify cdc tb_alpha" in out_h
    assert "  try next: tbf verify chaos tb_alpha --rdw" in out_h
    assert "  try next: tbf verify formal rtl/cnt.vhd --psl --prove" in out_h

    assert main(["signoff", "tb_alpha", "--format", "llm"]) == 1
    assert "try next:" not in capsys.readouterr().out

    # Workspace signoff human output also prints try next on failure
    ws_doc = {
        "verdict": "FAIL",
        "pattern": "*",
        "total": 2,
        "wall_ms": 50,
        "counts": {"passed": 0, "failed": 2, "errored": 0, "skipped": 0},
        "results": [
            {"tb": "tb_alpha", "verdict": "FAIL", "rc": 1, "wall_ms": 25},
            {"tb": "tb_beta", "verdict": "FAIL", "rc": 1, "wall_ms": 25},
        ],
    }
    monkeypatch.setattr("tbf.commands.signoff.run_workspace_signoff", lambda pat, **_k: (1, ws_doc))
    capsys.readouterr()
    assert main(["signoff", "--discover", "--format", "human"]) == 1
    ws_h = capsys.readouterr().out
    assert "  try next: tbf signoff tb_alpha" in ws_h
    assert "  try next: tbf signoff --discover --fail-fast" in ws_h


def test_windows_powershell_hardening(tmp_path: Path, monkeypatch, capsys) -> None:
    import io
    from pathlib import PosixPath

    import tbf.human_fmt as human_fmt_mod
    import tbf.ux as ux_mod
    from tbf.commands.signoff import _signoff_try_next
    from tbf.human_fmt import _GHDL_LOC_RE, _STACK_LOC_RE, should_use_color
    from tbf.ux import (
        _completion_cache_dir,
        _parse_shell_line,
        _tokenize_partial_cmdline,
        install_completion,
        render_completion_script,
        safe_console_text,
    )

    proj = _setup_workspace(tmp_path)
    monkeypatch.setenv("TBF_COMPLETE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.chdir(proj)

    # 1. Backslash & case-insensitive path/bench/subtest completion
    dut_bs = complete_words(["tbf", "signoff", "--dut", "rtl\\C"], 3, start_cwd=proj, case_insensitive=True)
    assert dut_bs == ["rtl\\cnt.vhd"]

    tb_dot_bs = complete_words(["tbf", "run", ".\\tb\\"], 2, start_cwd=proj, case_insensitive=True)
    assert ".\\tb\\tb_alpha.vhd" in tb_dot_bs and ".\\tb\\tb_beta.vhd" in tb_dot_bs

    tb_ci = complete_words(["tbf", "run", "TB_A"], 2, start_cwd=proj, case_insensitive=True)
    assert "tb_alpha" in tb_ci

    sub_ci = complete_words(["tbf", "run", "tb_alpha::S"], 2, start_cwd=proj, case_insensitive=True)
    assert sub_ci == ["tb_alpha::smoke_a"]

    bs_sub = complete_words(["tbf", "run", "tb\\tb_alpha.vhd::B"], 2, start_cwd=proj, case_insensitive=True)
    assert bs_sub == ["tb\\tb_alpha.vhd::burst_b"]

    # 2. PowerShell tokenizer preserves backslashes and handles backtick & doubled single quotes
    toks_ps, ts_ps = _tokenize_partial_cmdline(r"tbf run .\tb\tb_alpha.vhd --tags 'a''b' `", shell="powershell")
    assert toks_ps[:4] == ["tbf", "run", r".\tb\tb_alpha.vhd", "--tags"]
    assert toks_ps[4] == "a'b"
    assert ts_ps is False

    # 3. PowerShell AST trailing-space quirk (point > len(line)) and mid-line cursor
    w_ast, cw_ast = _parse_shell_line("tbf run", 8, shell="powershell")
    assert w_ast == ["tbf", "run", ""] and cw_ast == 2

    w_mid, cw_mid = _parse_shell_line("tbf run -g  tb_alpha", 11, shell="powershell")
    assert w_mid == ["tbf", "run", "-g", "", "tb_alpha"] and cw_mid == 3
    capsys.readouterr()
    assert (
        entry_main(
            [
                "_complete",
                "--describe",
                "--shell",
                "powershell",
                "--line",
                "tbf run -g  tb_alpha",
                "--point",
                "11",
            ]
        )
        == 0
    )
    mid_out = capsys.readouterr().out.splitlines()
    assert any(line.startswith("WIDTH=\t") for line in mid_out)

    # Backslash path through cmd_internal_complete with --shell powershell
    assert (
        entry_main(
            [
                "_complete",
                "--shell",
                "powershell",
                "--line",
                "tbf signoff --dut rtl\\c",
                "--point",
                str(len("tbf signoff --dut rtl\\c")),
            ]
        )
        == 0
    )
    assert capsys.readouterr().out.splitlines() == ["rtl\\cnt.vhd"]

    # 4. render_completion_script('powershell') hardening checks
    ps_script = render_completion_script("powershell")
    assert "-CommandName 'tbf', 'tbf.exe'" in ps_script
    assert "--describe --shell powershell --line $line --point $point" in ps_script
    assert "$point -gt $line.Length" in ps_script
    assert "'[\\s,]'" in ps_script

    # 5. PowerShell 5.1 vs 7 profile detection, TBF_PWSH_PROFILE with spaces, guarded snippet & quoted reload hint
    home_ps = tmp_path / "ps_home"
    home_ps.mkdir()
    monkeypatch.delenv("TBF_PWSH_PROFILE", raising=False)
    monkeypatch.setenv("SHELL", "")
    monkeypatch.setenv("PSModulePath", r"C:\Windows\system32\WindowsPowerShell\v1.0\Modules")
    sh51, dest51, changed51 = install_completion("powershell", home=home_ps)
    assert sh51 == "powershell" and changed51 is True
    assert dest51 == (home_ps / "Documents" / "WindowsPowerShell" / "Microsoft.PowerShell_profile.ps1").resolve()
    prof_text = dest51.read_text(encoding="utf-8")
    assert "Get-Command tbf -ErrorAction SilentlyContinue" in prof_text

    monkeypatch.setenv(
        "PSModulePath",
        r"C:\Users\u\Documents\PowerShell\Modules;C:\Program Files\PowerShell\7\Modules;C:\Windows\system32\WindowsPowerShell\v1.0\Modules",
    )
    sh7, dest7, changed7 = install_completion("powershell", home=home_ps)
    assert sh7 == "powershell" and changed7 is True
    assert dest7 == (home_ps / "Documents" / "PowerShell" / "Microsoft.PowerShell_profile.ps1").resolve()

    od_prof = tmp_path / "OneDrive - Acme" / "Documents" / "PowerShell" / "Microsoft.PowerShell_profile.ps1"
    monkeypatch.setenv("TBF_PWSH_PROFILE", str(od_prof))
    capsys.readouterr()
    assert main(["env", "completion", "powershell", "--install"]) == 0
    inst_out = capsys.readouterr().out
    assert f'. "{od_prof.resolve()}"' in inst_out
    assert "Set-ExecutionPolicy -Scope CurrentUser RemoteSigned" in inst_out

    # 6. OEM codepage (cp437) safe console downgrading
    proj_guide = format_project_guide(start_cwd=proj, color=False)
    verify_guide = format_verify_guide(start_cwd=proj, color=False)
    for g in (proj_guide, verify_guide):
        safe = safe_console_text(g, encoding="cp437")
        safe.encode("cp437")  # must not raise UnicodeEncodeError
        assert "\u2014" not in safe and "--" in safe

    # 7. should_use_color() on mocked Windows (WT_SESSION, NO_COLOR, legacy conhost without VT)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    fake_tty = io.StringIO()
    monkeypatch.setattr(fake_tty, "isatty", lambda: True)
    monkeypatch.setattr(sys, "stdout", fake_tty)
    monkeypatch.setattr(human_fmt_mod.os, "name", "nt")
    monkeypatch.setenv("WT_SESSION", "wt-1")
    assert should_use_color() is True
    monkeypatch.setenv("NO_COLOR", "1")
    assert should_use_color() is False
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.delenv("WT_SESSION")
    for k in ("ANSICON", "TERM_PROGRAM", "ConEmuANSI", "TERM"):
        monkeypatch.delenv(k, raising=False)
    assert should_use_color() is False

    # 8. _completion_cache_dir() on mocked Windows + LOCALAPPDATA
    monkeypatch.delenv("TBF_COMPLETE_CACHE_DIR", raising=False)
    monkeypatch.delenv("TBF_COMPLETE_NO_CACHE", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    monkeypatch.setattr(ux_mod, "Path", PosixPath)
    monkeypatch.setattr(ux_mod.os, "name", "nt")
    assert _completion_cache_dir() == tmp_path / "LocalAppData" / "tbf" / "cache"

    # 9. Drive-letter VHDL log path regexes in human_fmt.py
    m_nvc = _STACK_LOC_RE.search(r"   Process :tb_demo:p_main at C:\proj\tb_demo.vhd:42")
    assert m_nvc is not None and m_nvc.group(1) == r"C:\proj\tb_demo.vhd" and m_nvc.group(2) == "42"
    m_ghdl = _GHDL_LOC_RE.search(r"D:\work\cnt.vhdl:17:9: error")
    assert m_ghdl is not None and m_ghdl.group(1) == r"D:\work\cnt.vhdl" and m_ghdl.group(2) == "17"

    # 10. Space-containing paths quoted cleanly in _signoff_try_next
    cmds_sp = _signoff_try_next(
        {
            "verdict": "FAIL",
            "tb": "tb_alpha",
            "dut": r"C:\My Work\rtl\cnt.vhd",
            "stages": {"formal": {"status": "fail"}},
        }
    )
    assert cmds_sp == ['tbf verify formal "C:\\My Work\\rtl\\cnt.vhd" --psl --prove']

def test_installed_sim_names_does_not_crash_when_ghdl_and_nvc_missing(tmp_path, monkeypatch):
    """Missing ghdl/nvc on PATH must not crash (Path.home() chain stays parenthesized)."""
    import tbf.ux as ux_mod

    empty_bin = tmp_path / "bin"
    empty_bin.mkdir()
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    for key in ("GHDL", "NVC", "TBF_FORK_NVC", "FORKLINE", "QUESTA_DIR", "QDIR"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(ux_mod.Path, "home", staticmethod(lambda: fake_home))

    names = ux_mod._installed_sim_names()
    assert isinstance(names, list) and names
    assert ux_mod._tool_on_path_or_home("GHDL", "ghdl") is False
    assert ux_mod._tool_on_path_or_home("NVC", "nvc") is False

    ghdl = fake_home / ".local" / "bin" / "ghdl"
    ghdl.parent.mkdir(parents=True)
    ghdl.write_text("#!/bin/sh\n")
    ghdl.chmod(0o755)
    assert ux_mod._tool_on_path_or_home("GHDL", "ghdl") is True
    assert "ghdl" in ux_mod._installed_sim_names()

    nvc_env = tmp_path / "custom-nvc"
    nvc_env.write_text("#!/bin/sh\n")
    nvc_env.chmod(0o755)
    monkeypatch.setenv("NVC", str(nvc_env))
    assert ux_mod._tool_on_path_or_home("NVC", "nvc") is True
    assert "nvc" in ux_mod._installed_sim_names()
