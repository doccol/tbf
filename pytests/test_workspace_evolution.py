"""Tests for workspace evolution: duplicate unit shadowing, .tbf.yaml benches, exclude/prefer, and --timeout."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tbf.workspace import WorkspaceConfig, interpolate_vars, load_workspace_file, resolve_dag

REPO = Path(__file__).resolve().parents[1]


def _have(sim: str) -> bool:
    return shutil.which(sim) is not None


def _sub_env(ws_root: Path | None = None, **extra: str) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "py")
    env.pop("TBF_PROJECT_ROOT", None)
    if ws_root is not None:
        env.pop("TBF_CONFIG_FILE", None)
        env.pop("TBF_WORKSPACE_ROOT", None)
    env.update(extra)
    return env


def test_duplicate_primary_prefers_sim_and_breaks_cycle(tmp_path: Path) -> None:
    """When rtl/ and sim/ define the same entity+arch, sim/ shadows rtl/ without a DAG cycle."""
    (tmp_path / "rtl").mkdir()
    (tmp_path / "sim").mkdir()
    (tmp_path / "tb").mkdir()

    (tmp_path / "rtl" / "prims.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity my_delay is port (y : out std_logic); end entity;\n"
        "architecture rtl of my_delay is begin y <= '0'; end architecture;\n",
        encoding="utf-8",
    )
    (tmp_path / "sim" / "prims.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity my_delay is port (y : out std_logic); end entity;\n"
        "architecture sim of my_delay is begin y <= '1'; end architecture;\n",
        encoding="utf-8",
    )
    (tmp_path / "rtl" / "dut_wrap.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity dut_wrap is port (y : out std_logic); end entity;\n"
        "architecture rtl of dut_wrap is\n"
        "begin\n"
        "  u : entity work.my_delay port map (y => y);\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    (tmp_path / "tb" / "tb_dup_shadow.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "library tbf; use tbf.tbf_pkg.all;\n"
        "entity tb_dup_shadow is end entity;\n"
        "architecture sim of tb_dup_shadow is\n"
        "  signal y : std_logic;\n"
        "begin\n"
        "  dut : entity work.dut_wrap port map (y => y);\n"
        "  process begin\n"
        "    tbf_init(\"tb_dup_shadow\");\n"
        "    tbf_test(\"sim_shadows_rtl\");\n"
        "    wait for 1 ns;\n"
        "    check_eq(y, '1', \"sim model must shadow rtl stub\");\n"
        "    tbf_finish;\n"
        "    wait;\n"
        "  end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )

    dag = resolve_dag("tb_dup_shadow", start_cwd=tmp_path)
    assert dag.found is True
    rels = [Path(s).resolve().relative_to(tmp_path.resolve()).as_posix() for s in dag.work_sources]
    assert "rtl/prims.vhd" not in rels
    assert "sim/prims.vhd" in rels
    assert rels.index("sim/prims.vhd") < rels.index("rtl/dut_wrap.vhd")
    assert rels.index("rtl/dut_wrap.vhd") < rels.index("tb/tb_dup_shadow.vhd")

    for sim in ("nvc", "ghdl"):
        if not _have(sim):
            continue
        wd = tmp_path / f"wd_{sim}"
        proc = subprocess.run(
            [sys.executable, "-m", "tbf", "run", "tb_dup_shadow", "--sim", sim, "--workdir", str(wd), "--format", "json"],
            cwd=str(tmp_path),
            env=_sub_env(tmp_path),
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        data = json.loads(proc.stdout)
        assert data["totals"]["failures"] == 0


def test_workspace_exclude_prefer_benches_and_interpolation(tmp_path: Path) -> None:
    """`.tbf.yaml` exclude, prefer, benches.generics interpolation, mkdir, and stage_files work end-to-end."""
    (tmp_path / "alt_a").mkdir()
    (tmp_path / "alt_b").mkdir()
    (tmp_path / "vendor").mkdir()
    (tmp_path / "data").mkdir()
    (tmp_path / "tb").mkdir()

    (tmp_path / "data" / "vec.txt").write_text("42\n", encoding="utf-8")
    (tmp_path / "tb" / "staged.dat").write_text("77\n", encoding="utf-8")

    (tmp_path / "vendor" / "broken_dup.vhd").write_text(
        "THIS IS INVALID VHDL THAT MUST BE EXCLUDED;\n", encoding="utf-8"
    )
    (tmp_path / "alt_a" / "pick_me.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity pick_me is port (v : out integer); end entity;\n"
        "architecture rtl of pick_me is begin v <= 1; end architecture;\n",
        encoding="utf-8",
    )
    (tmp_path / "alt_b" / "pick_me.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity pick_me is port (v : out integer); end entity;\n"
        "architecture rtl of pick_me is begin v <= 99; end architecture;\n",
        encoding="utf-8",
    )
    (tmp_path / "tb" / "tb_cfg_meta.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "use std.textio.all;\n"
        "library tbf; use tbf.tbf_pkg.all;\n"
        "entity tb_cfg_meta is\n"
        "  generic (\n"
        "    g_DATA_PATH : string := \"\";\n"
        "    g_ENV_TAG   : string := \"unset\"\n"
        "  );\n"
        "end entity;\n"
        "architecture sim of tb_cfg_meta is\n"
        "  signal v : integer;\n"
        "begin\n"
        "  u : entity work.pick_me port map (v => v);\n"
        "  process\n"
        "    file f_in  : text;\n"
        "    file f_stg : text;\n"
        "    file f_out : text;\n"
        "    variable st : file_open_status;\n"
        "    variable l  : line;\n"
        "    variable n  : integer;\n"
        "  begin\n"
        "    tbf_init(\"tb_cfg_meta\");\n"
        "    tbf_test(\"config_checks\");\n"
        "    wait for 1 ns;\n"
        "    check_eq(v, 99, \"prefer alt_b\");\n"
        "    check_true(g_ENV_TAG = \"from_env\" or g_ENV_TAG = \"cli_override\", \"env interp: \" & g_ENV_TAG);\n"
        "    file_open(st, f_in, g_DATA_PATH, read_mode);\n"
        "    check_true(st = open_ok, \"root data open\");\n"
        "    readline(f_in, l); read(l, n); file_close(f_in);\n"
        "    check_eq(n, 42, \"root data value\");\n"
        "    file_open(st, f_stg, \"staged.dat\", read_mode);\n"
        "    check_true(st = open_ok, \"staged open\");\n"
        "    readline(f_stg, l); read(l, n); file_close(f_stg);\n"
        "    check_eq(n, 77, \"staged value\");\n"
        "    file_open(st, f_out, \"build/mon/out.txt\", write_mode);\n"
        "    check_true(st = open_ok, \"mkdir write_mode\");\n"
        "    file_close(f_out);\n"
        "    tbf_finish;\n"
        "    wait;\n"
        "  end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    (tmp_path / ".tbf.yaml").write_text(
        "exclude:\n"
        "  - vendor/**\n"
        "prefer:\n"
        "  - alt_b/**\n"
        "benches:\n"
        "  tb_cfg_meta:\n"
        "    mkdir:\n"
        "      - build/mon\n"
        "    stage_files:\n"
        "      - ${tb_dir}/staged.dat\n"
        "    generics:\n"
        "      g_DATA_PATH: ${root}/data/vec.txt\n"
        "      g_ENV_TAG: ${env:TBF_TEST_ENV_VAR:from_env}\n",
        encoding="utf-8",
    )

    cfg = load_workspace_file(tmp_path / ".tbf.yaml")
    bc = cfg.bench_config("tb_cfg_meta")
    assert bc is not None and bc.mkdir == ["build/mon"]
    assert interpolate_vars("${root}/x:${env:MISSING_XYZ:def}", root=tmp_path) == f"{tmp_path.resolve().as_posix()}/x:def"

    dag = resolve_dag("tb_cfg_meta", start_cwd=tmp_path, cfg=cfg)
    assert dag.found
    assert all("broken_dup.vhd" not in s for s in dag.work_sources)
    assert any("alt_b/pick_me.vhd" in Path(s).as_posix() for s in dag.work_sources)

    sim = "nvc" if _have("nvc") else ("ghdl" if _have("ghdl") else "")
    if not sim:
        pytest.skip("neither nvc nor ghdl available")

    wd = tmp_path / "wd_cfg"
    proc = subprocess.run(
        [sys.executable, "-m", "tbf", "run", "tb_cfg_meta", "--sim", sim, "--workdir", str(wd), "--format", "json"],
        cwd=str(tmp_path),
        env=_sub_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (wd / "build" / "mon" / "out.txt").is_file()
    assert (wd / "staged.dat").is_file()

    # CLI -g overrides bench generic
    proc2 = subprocess.run(
        [
            sys.executable,
            "-m",
            "tbf",
            "run",
            "tb_cfg_meta",
            "--sim",
            sim,
            "--workdir",
            str(wd),
            "-g",
            "g_ENV_TAG=cli_override",
            "--format",
            "json",
        ],
        cwd=str(tmp_path),
        env=_sub_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr


def test_tbf_run_timeout_enforced(tmp_path: Path) -> None:
    """`tbf run --timeout` terminates a busy simulation and exits with code 2."""
    sim = "nvc" if _have("nvc") else ("ghdl" if _have("ghdl") else "")
    if not sim:
        pytest.skip("neither nvc nor ghdl available")

    tb = tmp_path / "tb_slow_timeout.vhd"
    tb.write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "library tbf; use tbf.tbf_pkg.all;\n"
        "entity tb_slow_timeout is end entity;\n"
        "architecture sim of tb_slow_timeout is\n"
        "begin\n"
        "  process begin\n"
        "    tbf_init(\"tb_slow_timeout\");\n"
        "    tbf_test(\"spin\");\n"
        "    for i in 1 to 200000000 loop\n"
        "      wait for 1 ps;\n"
        "    end loop;\n"
        "    tbf_finish;\n"
        "    wait;\n"
        "  end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    wd = tmp_path / "wd_timeout"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "tbf",
            "run",
            "tb_slow_timeout",
            "--sim",
            sim,
            "--src",
            str(tb),
            "--workdir",
            str(wd),
            "--timeout",
            "0.4",
            "--format",
            "card",
        ],
        cwd=str(REPO),
        env=_sub_env(),
        capture_output=True,
        text=True,
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 2, combined
    assert "timeout after 0.4s" in combined


def test_isolated_bench_creates_mkdir_and_resets_state(tmp_path: Path) -> None:
    """`benches.<tb>.isolate_tests: true` resets DUT state per test and applies `mkdir` inside each `test_<name>/`."""
    sim = "nvc" if _have("nvc") else ("ghdl" if _have("ghdl") else "")
    if not sim:
        pytest.skip("neither nvc nor ghdl available")

    (tmp_path / "tb").mkdir()
    (tmp_path / ".tbf.yaml").write_text(
        "benches:\n"
        "  tb_iso_mkdir:\n"
        "    mkdir:\n"
        "      - build/mon\n"
        "    isolate_tests: true\n",
        encoding="utf-8",
    )
    (tmp_path / "tb" / "tb_iso_mkdir.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "use std.textio.all;\n"
        "library vunit_lib; context vunit_lib.vunit_context;\n"
        "entity tb_iso_mkdir is\n"
        "  generic (runner_cfg : string := runner_cfg_default);\n"
        "end entity;\n"
        "architecture sim of tb_iso_mkdir is\n"
        "  signal cnt : integer := 0;\n"
        "  procedure touch(path : string) is\n"
        "    file f : text;\n"
        "    variable st : file_open_status;\n"
        "    variable l : line;\n"
        "  begin\n"
        "    file_open(st, f, path, write_mode);\n"
        "    check(st = open_ok, \"open \" & path);\n"
        "    write(l, string'(\"ok\"));\n"
        "    writeline(f, l);\n"
        "    file_close(f);\n"
        "  end procedure;\n"
        "begin\n"
        "  process begin\n"
        "    test_runner_setup(runner, runner_cfg);\n"
        "    while test_suite loop\n"
        "      if run(\"first\") then\n"
        "        cnt <= cnt + 1;\n"
        "        wait for 1 ns;\n"
        "        check_equal(cnt, 1, \"first count\");\n"
        "        touch(\"build/mon/first.txt\");\n"
        "      elsif run(\"second\") then\n"
        "        cnt <= cnt + 1;\n"
        "        wait for 1 ns;\n"
        "        check_equal(cnt, 1, \"second count must start fresh\");\n"
        "        touch(\"build/mon/second.txt\");\n"
        "      end if;\n"
        "    end loop;\n"
        "    test_runner_cleanup(runner);\n"
        "  end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )

    wd = tmp_path / "wd_iso"
    proc = subprocess.run(
        [sys.executable, "-m", "tbf", "run", "tb_iso_mkdir", "--sim", sim, "--workdir", str(wd), "--format", "json"],
        cwd=str(tmp_path),
        env=_sub_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["status"] == "PASS"
    assert data["passed"] == 2
    assert (wd / "test_first" / "build" / "mon" / "first.txt").is_file()
    assert (wd / "test_second" / "build" / "mon" / "second.txt").is_file()

