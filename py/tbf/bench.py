"""Self-contained 12-scenario LLM RTL development benchmark (Baseline CLI vs TBF + Forkline)."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from tbf.forkline_native import find_smt_solver
from tbf_cosim.sims import get_sim

__all__ = [
    "SCENARIO_NAMES",
    "SideMetrics",
    "ScenarioResult",
    "aggregate_benchmark",
    "format_markdown_table",
    "run_benchmark",
]

SCENARIO_NAMES: tuple[str, ...] = (
    "compile_missing_import_and_port_typo",
    "compile_forkline_width_and_syntax",
    "compile_wrong_source_order",
    "sim_fsm_off_by_one",
    "cdc_unsynchronized_crossing",
    "chaos_uninitialized_state",
    "weak_tb_surviving_mutant",
    "psl_safety_violation",
    "refactor_equivalence_break",
    "fuzz_rare_trigger_bug",
    "bare_assert_error_exit_code",
    "clean_signoff_pass",
)


@dataclass
class SideMetrics:
    rc: int
    detected: bool
    false_positive: bool
    has_file_line: bool
    has_snippet: bool
    has_hint_or_root_cause: bool
    output_bytes: int
    approx_tokens: int
    output_lines: int
    wall_ms: int
    summary: str = ""
    raw_excerpt: str = ""


@dataclass
class ScenarioResult:
    name: str
    category: str
    expects_detection: bool
    skipped: bool = False
    skip_reason: str | None = None
    baseline: SideMetrics | None = None
    tbf: SideMetrics | None = None


def _py_env() -> dict[str, str]:
    env = dict(os.environ)
    py_dir = str(Path(__file__).resolve().parents[1])
    existing = env.get("PYTHONPATH", "")
    parts = [p for p in existing.split(os.pathsep) if p] if existing else []
    if py_dir not in parts:
        parts.insert(0, py_dir)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env.pop("TBF_PROJECT_ROOT", None)
    return env


def _exec_cmd(cmd: list[str], cwd: Path, timeout_s: float = 60.0) -> tuple[int, str, str, int]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=_py_env(),
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    wall_ms = int((time.perf_counter() - t0) * 1000)
    return int(proc.returncode), proc.stdout or "", proc.stderr or "", wall_ms


def _exec_seq(cmds: list[list[str]], cwd: Path, timeout_s: float = 60.0) -> tuple[int, str, int]:
    """Run raw baseline commands sequentially (analyze -> elab -> run), stopping on error."""
    total_ms = 0
    chunks: list[str] = []
    last_rc = 0
    for cmd in cmds:
        rc, out, err, wms = _exec_cmd(cmd, cwd, timeout_s=timeout_s)
        total_ms += wms
        blob = "\n".join(p for p in (out.strip(), err.strip()) if p).strip()
        if blob:
            chunks.append(blob)
        last_rc = rc
        if rc != 0:
            break
    return last_rc, "\n".join(chunks), total_ms


def _has_file_line_text(text: str) -> bool:
    return bool(re.search(r"(?:\.vhdl?(?::|\()\d+|(?:>|\bline\b)\s+[^\s:]+\.vhdl?:\d+)", text, re.IGNORECASE))


def _has_raw_caret_snippet(text: str) -> bool:
    return bool(re.search(r"^\s*\d*\s*\|\s*.*\n\s*\|\s*[\^~]+|^\s*[\^~]+\s*$", text, re.M))


def _approx_tokens(text: str) -> int:
    if not text:
        return 0
    return int(math.ceil(len(text.encode("utf-8")) / 4.0))


def _metrics_from_baseline(
    rc: int,
    text: str,
    wall_ms: int,
    *,
    expects_detection: bool,
    extra_detected: bool = False,
) -> SideMetrics:
    detected = (rc != 0) or extra_detected
    false_pos = (not expects_detection) and detected
    hint_or_rc = bool(
        re.search(r"\bhint:|did you mean|compile-order|counterfactual|root_cause|PROVEN TRIGGER", text, re.IGNORECASE)
    )
    lines = text.splitlines()
    return SideMetrics(
        rc=rc,
        detected=detected,
        false_positive=false_pos,
        has_file_line=_has_file_line_text(text),
        has_snippet=_has_raw_caret_snippet(text),
        has_hint_or_root_cause=hint_or_rc,
        output_bytes=len(text.encode("utf-8")),
        approx_tokens=_approx_tokens(text),
        output_lines=len(lines),
        wall_ms=wall_ms,
        summary=(lines[0][:140] if lines else f"rc={rc}"),
        raw_excerpt=text[:600],
    )


def _metrics_from_tbf(
    rc: int,
    text: str,
    wall_ms: int,
    *,
    expects_detection: bool,
    json_artifacts: list[Path] | None = None,
) -> SideMetrics:
    detected = rc != 0
    false_pos = (not expects_detection) and detected
    blobs = [text]
    has_file_line = _has_file_line_text(text)
    has_snippet = bool(re.search(r"^\s*src\s*:\s*", text, re.M))
    has_hint_or_rc = bool(
        re.search(
            r"\[hint:|hint\s*:|did you mean|compile-order|PROVEN TRIGGER|triage:|next\s*:|"
            r"findings_total|divergences_count|mutation_score_pct|solver_status|"
            r"repro_tb|confirmed|failures=[1-9]",
            text,
            re.IGNORECASE,
        )
    )
    for p in json_artifacts or []:
        if not p.is_file():
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        blobs.append(json.dumps(doc))
        cd = doc.get("compile_diagnostics")
        if isinstance(cd, dict):
            for d in cd.get("diagnostics") or []:
                if not isinstance(d, dict):
                    continue
                if d.get("file") and d.get("line"):
                    has_file_line = True
                if d.get("snippet"):
                    has_snippet = True
                if d.get("hints") or d.get("related_decl"):
                    has_hint_or_rc = True
        if isinstance(doc, dict) and isinstance(doc.get("diagnostics"), list):
            for d in doc["diagnostics"]:
                if isinstance(d, dict):
                    if d.get("file") and d.get("line"):
                        has_file_line = True
                    if d.get("snippet"):
                        has_snippet = True
                    if d.get("hints") or d.get("related_decl"):
                        has_hint_or_rc = True
        if doc.get("actionable_next_steps"):
            has_hint_or_rc = True
        if isinstance(doc.get("triage"), dict) and (
            doc["triage"].get("counterfactual") or doc["triage"].get("causal_cone")
        ):
            has_hint_or_rc = True
        cf = doc.get("counterfactual")
        if isinstance(cf, dict) and (cf.get("trigger") or cf.get("line")):
            has_hint_or_rc = True
        if doc.get("oracle") and isinstance(doc["oracle"], dict) and doc["oracle"].get("confirmed"):
            has_hint_or_rc = True
        if doc.get("hops") or doc.get("patches") or doc.get("repro_tb"):
            has_hint_or_rc = True

    lines = text.splitlines()
    return SideMetrics(
        rc=rc,
        detected=detected,
        false_positive=false_pos,
        has_file_line=has_file_line,
        has_snippet=has_snippet,
        has_hint_or_root_cause=has_hint_or_rc,
        output_bytes=len(text.encode("utf-8")),
        approx_tokens=_approx_tokens(text),
        output_lines=len(lines),
        wall_ms=wall_ms,
        summary=(lines[0][:140] if lines else f"rc={rc}"),
        raw_excerpt=text[:600],
    )


def _need(tools: list[str]) -> str | None:
    missing: list[str] = []
    for t in tools:
        if t == "z3":
            sname, _ = find_smt_solver("z3")
            if sname != "z3":
                missing.append("z3")
        elif not get_sim(t).available():
            missing.append(t)
    return f"missing required tool(s): {', '.join(missing)}" if missing else None


def _run_one_scenario(name: str, work: Path) -> ScenarioResult:
    if name == "compile_missing_import_and_port_typo":
        if reason := _need(["nvc"]):
            return ScenarioResult(name, "compile", True, skipped=True, skip_reason=reason)
        sub = work / "dut_sub.vhd"
        sub.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "entity dut_sub is\n"
            "  port (clk : in std_logic; din : in std_logic_vector(7 downto 0); dout : out std_logic_vector(7 downto 0));\n"
            "end entity;\n"
            "architecture rtl of dut_sub is begin dout <= din; end architecture;\n",
            encoding="utf-8",
        )
        tb = work / "tb_bad_cmp.vhd"
        tb.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "entity tb_bad_cmp is end entity;\n"
            "architecture sim of tb_bad_cmp is\n"
            "  signal clk : std_logic := '0';\n"
            "  signal s   : std_logic_vector(7 downto 0) := (others => '0');\n"
            "  signal u   : unsigned(7 downto 0);\n"
            "begin\n"
            "  u1 : entity work.dut_sub port map (clk => clk, data_in => s, dout => s);\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq([["nvc", "--std=08", "-a", str(sub), str(tb)]], b_dir)
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [sys.executable, "-m", "tbf", "run", "tb_bad_cmp", "--sim", "nvc", "--src", str(sub), "--src", str(tb), "--workdir", str(t_dir), "--format", "llm"],
            work,
        )
        return ScenarioResult(
            name,
            "compile",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_summary.json"]),
        )

    if name == "compile_forkline_width_and_syntax":
        if reason := _need(["forkline"]):
            return ScenarioResult(name, "compile", True, skipped=True, skip_reason=reason)
        bad_syn = work / "bad_syn.vhd"
        bad_syn.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "entity bad_syn is port (a : in std_logic; b : out std_logic); end entity;\n"
            "architecture rtl of bad_syn is begin\n"
            "  b <= a\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq([["forkline", "cdc", "--top", "bad_syn", "--json", str(bad_syn)]], b_dir)
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [sys.executable, "-m", "tbf", "verify", "cdc", "bad_syn", "--src", str(bad_syn), "--workdir", str(t_dir), "--format", "llm"],
            work,
        )
        return ScenarioResult(
            name,
            "compile",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_compile_diag.json"]),
        )

    if name == "compile_wrong_source_order":
        if reason := _need(["nvc"]):
            return ScenarioResult(name, "compile", True, skipped=True, skip_reason=reason)
        pkg = work / "my_defs_pkg.vhd"
        pkg.write_text("package my_defs_pkg is constant C_ONE : integer := 1; end package;\n", encoding="utf-8")
        top = work / "tb_order_top.vhd"
        top.write_text(
            "use work.my_defs_pkg.all;\n"
            "entity tb_order_top is end entity;\n"
            "architecture sim of tb_order_top is\n"
            "  constant k : integer := C_ONE;\n"
            "begin end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq([["nvc", "--std=08", "-a", str(top), str(pkg)]], b_dir)
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [sys.executable, "-m", "tbf", "run", "tb_order_top", "--sim", "nvc", "--src", str(top), "--src", str(pkg), "--workdir", str(t_dir), "--format", "llm"],
            work,
        )
        return ScenarioResult(
            name,
            "compile",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_summary.json"]),
        )

    if name == "sim_fsm_off_by_one":
        if reason := _need(["nvc", "forkline"]):
            return ScenarioResult(name, "debug", True, skipped=True, skip_reason=reason)
        dut = work / "fsm_dut.vhd"
        dut.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "entity fsm_dut is\n"
            "  port (clk, rst, a, glitch : in std_logic; q : out std_logic);\n"
            "end entity;\n"
            "architecture rtl of fsm_dut is\n"
            "  signal r_q : std_logic := '0';\n"
            "begin\n"
            "  process (clk) begin\n"
            "    if rising_edge(clk) then\n"
            "      if rst = '1' then\n"
            "        r_q <= '0';\n"
            "      else\n"
            "        r_q <= a xor glitch;\n"
            "      end if;\n"
            "    end if;\n"
            "  end process;\n"
            "  q <= r_q;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        tb = work / "tb_fsm_dut.vhd"
        tb.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "use std.env.all;\n"
            "library tbf; use tbf.tbf_pkg.all;\n"
            "entity tb_fsm_dut is end entity;\n"
            "architecture sim of tb_fsm_dut is\n"
            "  signal clk, rst, a, glitch, q : std_logic := '0';\n"
            "begin\n"
            "  u_dut: entity work.fsm_dut port map (clk => clk, rst => rst, a => a, glitch => glitch, q => q);\n"
            "  process begin\n"
            "    tbf_init(\"tb_fsm_dut\");\n"
            "    tbf_test(\"check_fsm\");\n"
            "    rst <= '1'; wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    rst <= '0'; a <= '1'; glitch <= '1';\n"
            "    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    check_eq(q, '1', \"q should mirror a\");\n"
            "    tbf_finish;\n"
            "    finish;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        # Note: for raw baseline without TBF pkg we run an equivalent pure-VHDL bench with assertion
        tb_raw = work / "tb_fsm_raw.vhd"
        tb_raw.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "use std.env.all;\n"
            "entity tb_fsm_raw is end entity;\n"
            "architecture sim of tb_fsm_raw is\n"
            "  signal clk, rst, a, glitch, q : std_logic := '0';\n"
            "begin\n"
            "  u_dut: entity work.fsm_dut port map (clk => clk, rst => rst, a => a, glitch => glitch, q => q);\n"
            "  process begin\n"
            "    rst <= '1'; wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    rst <= '0'; a <= '1'; glitch <= '1';\n"
            "    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    assert q = '1' report \"q should mirror a\" severity failure;\n"
            "    finish;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq(
            [
                ["nvc", "--std=08", "-a", str(dut), str(tb_raw)],
                ["nvc", "--std=08", "-e", "tb_fsm_raw"],
                ["nvc", "--std=08", "-r", "tb_fsm_raw"],
            ],
            b_dir,
        )
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [
                sys.executable, "-m", "tbf", "run", "tb_fsm_dut", "--sim", "forkline", "--triage",
                "--src", str(dut), "--src", str(tb), "--workdir", str(t_dir), "--stop-time", "100ns", "--format", "llm",
            ],
            work,
        )
        return ScenarioResult(
            name,
            "debug",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_summary.json", t_dir / "tbf_cone.json"]),
        )

    if name == "cdc_unsynchronized_crossing":
        if reason := _need(["nvc", "forkline"]):
            return ScenarioResult(name, "cdc", True, skipped=True, skip_reason=reason)
        dut = work / "cdc_dut.vhd"
        dut.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "entity cdc_dut is\n"
            "  port (clk_a, clk_b, rst, d_in : in std_logic; q_out : out std_logic);\n"
            "end entity;\n"
            "architecture rtl of cdc_dut is\n"
            "  signal r_a, r_b : std_logic := '0';\n"
            "begin\n"
            "  process (clk_a) begin\n"
            "    if rising_edge(clk_a) then\n"
            "      r_a <= d_in when rst = '0' else '0';\n"
            "    end if;\n"
            "  end process;\n"
            "  process (clk_b) begin\n"
            "    if rising_edge(clk_b) then\n"
            "      r_b <= r_a when rst = '0' else '0';\n"
            "    end if;\n"
            "  end process;\n"
            "  q_out <= r_b;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        tb = work / "tb_cdc_dut.vhd"
        tb.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "use std.env.all;\n"
            "entity tb_cdc_dut is end entity;\n"
            "architecture sim of tb_cdc_dut is\n"
            "  signal clk, rst, d_in, q_out : std_logic := '0';\n"
            "begin\n"
            "  u: entity work.cdc_dut port map (clk_a => clk, clk_b => clk, rst => rst, d_in => d_in, q_out => q_out);\n"
            "  process begin\n"
            "    rst <= '1'; wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    rst <= '0'; d_in <= '1';\n"
            "    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    assert q_out = '1' severity failure;\n"
            "    finish;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq(
            [["nvc", "--std=08", "-a", str(dut), str(tb)], ["nvc", "--std=08", "-e", "tb_cdc_dut"], ["nvc", "--std=08", "-r", "tb_cdc_dut"]],
            b_dir,
        )
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [
                sys.executable, "-m", "tbf", "verify", "signoff", "tb_cdc_dut", "--dut", str(dut), "--src", str(tb),
                "--sims", "nvc", "--stages", "run,cdc", "--legacy", "--stop-time", "100ns", "--workdir", str(t_dir), "--format", "llm",
            ],
            work,
        )
        return ScenarioResult(
            name,
            "cdc",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_signoff.json"]),
        )

    if name == "chaos_uninitialized_state":
        if reason := _need(["nvc", "forkline"]):
            return ScenarioResult(name, "chaos", True, skipped=True, skip_reason=reason)
        dut = work / "chaos_dut.vhd"
        dut.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "entity chaos_dut is\n"
            "  port (clk, rst, d : in std_logic; q : out std_logic);\n"
            "end entity;\n"
            "architecture rtl of chaos_dut is\n"
            "  signal r_arm : std_logic;\n"
            "  signal r_q   : std_logic := '0';\n"
            "begin\n"
            "  process (clk) begin\n"
            "    if rising_edge(clk) then\n"
            "      if r_arm = '1' then\n"
            "        r_q <= not d;\n"
            "      else\n"
            "        r_q <= d;\n"
            "      end if;\n"
            "    end if;\n"
            "  end process;\n"
            "  q <= r_q;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        tb = work / "tb_chaos_dut.vhd"
        tb.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "use std.env.all;\n"
            "entity tb_chaos_dut is end entity;\n"
            "architecture sim of tb_chaos_dut is\n"
            "  signal clk, rst, d, q : std_logic := '0';\n"
            "begin\n"
            "  u: entity work.chaos_dut port map (clk => clk, rst => rst, d => d, q => q);\n"
            "  process begin\n"
            "    rst <= '1'; wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    rst <= '0'; d <= '1';\n"
            "    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    assert q = '1' severity failure;\n"
            "    finish;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq(
            [["nvc", "--std=08", "-a", str(dut), str(tb)], ["nvc", "--std=08", "-e", "tb_chaos_dut"], ["nvc", "--std=08", "-r", "tb_chaos_dut"]],
            b_dir,
        )
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [
                sys.executable, "-m", "tbf", "verify", "signoff", "tb_chaos_dut", "--dut", str(dut), "--src", str(tb),
                "--sims", "nvc", "--stages", "run,chaos", "--chaos-seeds", "4", "--legacy", "--stop-time", "100ns", "--workdir", str(t_dir), "--format", "llm",
            ],
            work,
        )
        return ScenarioResult(
            name,
            "chaos",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_signoff.json"]),
        )

    if name == "weak_tb_surviving_mutant":
        if reason := _need(["nvc", "forkline"]):
            return ScenarioResult(name, "adequacy", True, skipped=True, skip_reason=reason)
        dut = work / "alu_weak.vhd"
        dut.write_text(
            "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;\n"
            "entity alu_weak is\n"
            "  port (clk, op : in std_logic; a, b : in unsigned(3 downto 0); q : out unsigned(3 downto 0));\n"
            "end entity;\n"
            "architecture rtl of alu_weak is\n"
            "  signal r_q : unsigned(3 downto 0) := (others => '0');\n"
            "begin\n"
            "  process (clk) begin\n"
            "    if rising_edge(clk) then\n"
            "      if op = '0' then\n"
            "        r_q <= a + b;\n"
            "      else\n"
            "        r_q <= a - b;\n"
            "      end if;\n"
            "    end if;\n"
            "  end process;\n"
            "  q <= r_q;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        tb = work / "tb_alu_weak.vhd"
        tb.write_text(
            "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;\n"
            "use std.env.all;\n"
            "entity tb_alu_weak is end entity;\n"
            "architecture sim of tb_alu_weak is\n"
            "  signal clk, op : std_logic := '0';\n"
            "  signal a, b, q : unsigned(3 downto 0) := (others => '0');\n"
            "begin\n"
            "  u: entity work.alu_weak port map (clk => clk, op => op, a => a, b => b, q => q);\n"
            "  process begin\n"
            "    op <= '0'; a <= \"0010\"; b <= \"0001\";\n"
            "    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    assert q = \"0011\" severity failure;\n"
            "    finish;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq(
            [["nvc", "--std=08", "-a", str(dut), str(tb)], ["nvc", "--std=08", "-e", "tb_alu_weak"], ["nvc", "--std=08", "-r", "tb_alu_weak"]],
            b_dir,
        )
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [
                sys.executable, "-m", "tbf", "verify", "signoff", "tb_alu_weak", "--dut", str(dut), "--src", str(tb),
                "--sims", "nvc", "--stages", "run,adequacy", "--min-score", "95", "--budget", "10", "--legacy", "--stop-time", "100ns", "--workdir", str(t_dir), "--format", "llm",
            ],
            work,
        )
        return ScenarioResult(
            name,
            "adequacy",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_signoff.json"]),
        )

    if name == "psl_safety_violation":
        if reason := _need(["nvc", "forkline", "z3"]):
            return ScenarioResult(name, "formal", True, skipped=True, skip_reason=reason)
        dut = work / "psl_bug.vhd"
        dut.write_text(
            "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;\n"
            "entity psl_bug is\n"
            "  port (clk, rst, inc : in std_logic; cnt : out unsigned(2 downto 0));\n"
            "end entity;\n"
            "architecture rtl of psl_bug is\n"
            "  signal r_cnt : unsigned(2 downto 0) := (others => '0');\n"
            "begin\n"
            "  process (clk) begin\n"
            "    if rising_edge(clk) then\n"
            "      if rst = '1' then\n"
            "        r_cnt <= (others => '0');\n"
            "      elsif inc = '1' then\n"
            "        r_cnt <= r_cnt + 1;\n"
            "      end if;\n"
            "    end if;\n"
            "  end process;\n"
            "  cnt <= r_cnt;\n"
            "  -- psl default clock is rising_edge(clk);\n"
            "  -- psl assert always (r_cnt /= \"101\");\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        tb = work / "tb_psl_bug.vhd"
        tb.write_text(
            "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;\n"
            "use std.env.all;\n"
            "entity tb_psl_bug is end entity;\n"
            "architecture sim of tb_psl_bug is\n"
            "  signal clk, rst, inc : std_logic := '0';\n"
            "  signal cnt : unsigned(2 downto 0);\n"
            "begin\n"
            "  u: entity work.psl_bug port map (clk => clk, rst => rst, inc => inc, cnt => cnt);\n"
            "  process begin\n"
            "    rst <= '1'; wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    rst <= '0'; inc <= '1';\n"
            "    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    assert cnt = \"001\" severity failure;\n"
            "    finish;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq(
            [["nvc", "--std=08", "-a", str(dut), str(tb)], ["nvc", "--std=08", "-e", "tb_psl_bug"], ["nvc", "--std=08", "-r", "tb_psl_bug"]],
            b_dir,
        )
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [
                sys.executable, "-m", "tbf", "verify", "signoff", "tb_psl_bug", "--dut", str(dut), "--src", str(tb),
                "--sims", "nvc", "--stages", "run,formal", "--formal-cycles", "8", "--solver", "z3", "--legacy", "--stop-time", "100ns", "--workdir", str(t_dir), "--format", "llm",
            ],
            work,
        )
        return ScenarioResult(
            name,
            "formal",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_signoff.json"]),
        )

    if name == "refactor_equivalence_break":
        if reason := _need(["nvc", "forkline", "z3"]):
            return ScenarioResult(name, "eq", True, skipped=True, skip_reason=reason)
        ref = work / "ref_mux.vhd"
        ref.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "entity ref_mux is port (sel, a, b : in std_logic; q : out std_logic); end entity;\n"
            "architecture rtl of ref_mux is begin q <= b when sel = '1' else a; end architecture;\n",
            encoding="utf-8",
        )
        impl = work / "impl_mux.vhd"
        impl.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "entity impl_mux is port (sel, a, b : in std_logic; q : out std_logic); end entity;\n"
            "architecture rtl of impl_mux is begin q <= (b and a) when sel = '1' else a; end architecture;\n",
            encoding="utf-8",
        )
        tb = work / "tb_eq_smoke.vhd"
        tb.write_text(
            "library ieee; use ieee.std_logic_1164.all; use std.env.all;\n"
            "entity tb_eq_smoke is end entity;\n"
            "architecture sim of tb_eq_smoke is\n"
            "  signal sel, a, b, qr, qi : std_logic := '0';\n"
            "begin\n"
            "  u0: entity work.ref_mux port map (sel => sel, a => a, b => b, q => qr);\n"
            "  u1: entity work.impl_mux port map (sel => sel, a => a, b => b, q => qi);\n"
            "  process begin\n"
            "    sel <= '0'; a <= '1'; b <= '0'; wait for 5 ns;\n"
            "    assert qr = qi severity failure;\n"
            "    sel <= '1'; a <= '1'; b <= '1'; wait for 5 ns;\n"
            "    assert qr = qi severity failure;\n"
            "    finish;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq(
            [["nvc", "--std=08", "-a", str(ref), str(impl), str(tb)], ["nvc", "--std=08", "-e", "tb_eq_smoke"], ["nvc", "--std=08", "-r", "tb_eq_smoke"]],
            b_dir,
        )
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [
                sys.executable, "-m", "tbf", "verify", "eq", "--ref", "ref_mux", "--impl", "impl_mux",
                "--src", str(ref), "--src", str(impl), "--cycles", "2", "--solver", "z3", "--workdir", str(t_dir), "--format", "llm",
            ],
            work,
        )
        return ScenarioResult(
            name,
            "eq",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_eq.json"]),
        )

    if name == "fuzz_rare_trigger_bug":
        if reason := _need(["ghdl", "forkline"]):
            return ScenarioResult(name, "fuzz", True, skipped=True, skip_reason=reason)
        dut = work / "fuzz_target.vhd"
        dut.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "entity fuzz_target is\n"
            "  port (clk, rst, a, b : in std_logic; q : out std_logic);\n"
            "end entity;\n"
            "architecture rtl of fuzz_target is\n"
            "begin\n"
            "  process (clk) begin\n"
            "    if rising_edge(clk) then\n"
            "      if rst = '1' then\n"
            "        q <= '0';\n"
            "      else\n"
            "        q <= a xor b;\n"
            "        assert not (a = '1' and b = '1') report \"both high\" severity failure;\n"
            "      end if;\n"
            "    end if;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        tb = work / "tb_fuzz_smoke.vhd"
        tb.write_text(
            "library ieee; use ieee.std_logic_1164.all; use std.env.all;\n"
            "entity tb_fuzz_smoke is end entity;\n"
            "architecture sim of tb_fuzz_smoke is\n"
            "  signal clk, rst, a, b, q : std_logic := '0';\n"
            "begin\n"
            "  u: entity work.fuzz_target port map (clk => clk, rst => rst, a => a, b => b, q => q);\n"
            "  process begin\n"
            "    rst <= '1'; wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    rst <= '0'; a <= '1'; b <= '0';\n"
            "    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    assert q = '1' severity failure;\n"
            "    finish;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq(
            [["ghdl", "-a", "--std=08", str(dut), str(tb)], ["ghdl", "-e", "--std=08", "tb_fuzz_smoke"], ["ghdl", "-r", "--std=08", "tb_fuzz_smoke"]],
            b_dir,
        )
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [
                sys.executable, "-m", "tbf", "verify", "fuzz", "fuzz_target", "--sim", "forkline", "--oracle", "ghdl",
                "--src", str(dut), "--clock", "clk", "--reset", "rst", "--budget", "4s", "--iterations", "200", "--seed", "1",
                "--workdir", str(t_dir), "--format", "llm",
            ],
            work,
        )
        return ScenarioResult(
            name,
            "fuzz",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_fuzz.json"]),
        )

    if name == "bare_assert_error_exit_code":
        if reason := _need(["ghdl"]):
            return ScenarioResult(name, "exit_contract", True, skipped=True, skip_reason=reason)
        tb = work / "tb_bare_err.vhd"
        tb.write_text(
            "library ieee; use ieee.std_logic_1164.all;\n"
            "entity tb_bare_err is end entity;\n"
            "architecture sim of tb_bare_err is\n"
            "begin\n"
            "  process begin\n"
            "    wait for 5 ns;\n"
            "    assert false report \"bus protocol timeout\" severity error;\n"
            "    wait;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq(
            [["ghdl", "-a", "--std=08", str(tb)], ["ghdl", "-e", "--std=08", "tb_bare_err"], ["ghdl", "-r", "--std=08", "tb_bare_err"]],
            b_dir,
        )
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [
                sys.executable, "-m", "tbf", "run", "tb_bare_err", "--sim", "ghdl",
                "--src", str(tb), "--workdir", str(t_dir), "--format", "llm",
            ],
            work,
        )
        return ScenarioResult(
            name,
            "exit_contract",
            True,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=True),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=True, json_artifacts=[t_dir / "tbf_summary.json"]),
        )

    if name == "clean_signoff_pass":
        if reason := _need(["nvc", "forkline", "z3"]):
            return ScenarioResult(name, "clean", False, skipped=True, skip_reason=reason)
        dut = work / "clean_cnt.vhd"
        dut.write_text(
            "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;\n"
            "entity clean_cnt is\n"
            "  port (clk, rst, en : in std_logic; cnt : out unsigned(2 downto 0));\n"
            "end entity;\n"
            "architecture rtl of clean_cnt is\n"
            "  signal r_cnt : unsigned(2 downto 0) := (others => '0');\n"
            "begin\n"
            "  process (clk) begin\n"
            "    if rising_edge(clk) then\n"
            "      if rst = '1' then\n"
            "        r_cnt <= (others => '0');\n"
            "      elsif en = '1' then\n"
            "        if r_cnt = \"100\" then\n"
            "          r_cnt <= (others => '0');\n"
            "        else\n"
            "          r_cnt <= r_cnt + 1;\n"
            "        end if;\n"
            "      end if;\n"
            "    end if;\n"
            "  end process;\n"
            "  cnt <= r_cnt;\n"
            "  -- psl default clock is rising_edge(clk);\n"
            "  -- psl assert always (r_cnt /= \"111\");\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        tb = work / "tb_clean_cnt.vhd"
        tb.write_text(
            "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;\n"
            "use std.env.all;\n"
            "library tbf; use tbf.tbf_pkg.all;\n"
            "entity tb_clean_cnt is end entity;\n"
            "architecture sim of tb_clean_cnt is\n"
            "  signal clk, rst, en : std_logic := '0';\n"
            "  signal cnt : unsigned(2 downto 0);\n"
            "begin\n"
            "  u: entity work.clean_cnt port map (clk => clk, rst => rst, en => en, cnt => cnt);\n"
            "  process begin\n"
            "    tbf_init(\"tb_clean_cnt\");\n"
            "    tbf_test(\"reset_and_wrap\");\n"
            "    rst <= '1'; wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    check_eq(to_integer(cnt), 0, \"reset zero\");\n"
            "    rst <= '0'; en <= '1';\n"
            "    for i in 1 to 5 loop\n"
            "      wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "      if i < 5 then\n"
            "        check_eq(to_integer(cnt), i, \"inc\");\n"
            "      else\n"
            "        check_eq(to_integer(cnt), 0, \"wrap\");\n"
            "      end if;\n"
            "    end loop;\n"
            "    tbf_finish;\n"
            "    finish;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        tb_raw = work / "tb_clean_raw.vhd"
        tb_raw.write_text(
            "library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;\n"
            "use std.env.all;\n"
            "entity tb_clean_raw is end entity;\n"
            "architecture sim of tb_clean_raw is\n"
            "  signal clk, rst, en : std_logic := '0';\n"
            "  signal cnt : unsigned(2 downto 0);\n"
            "begin\n"
            "  u: entity work.clean_cnt port map (clk => clk, rst => rst, en => en, cnt => cnt);\n"
            "  process begin\n"
            "    rst <= '1'; wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    assert to_integer(cnt) = 0 severity failure;\n"
            "    rst <= '0'; en <= '1';\n"
            "    for i in 1 to 5 loop\n"
            "      wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';\n"
            "    end loop;\n"
            "    assert to_integer(cnt) = 0 severity failure;\n"
            "    finish;\n"
            "  end process;\n"
            "end architecture;\n",
            encoding="utf-8",
        )
        b_dir = work / "base"
        b_dir.mkdir(parents=True)
        b_rc, b_out, b_ms = _exec_seq(
            [["nvc", "--std=08", "-a", str(dut), str(tb_raw)], ["nvc", "--std=08", "-e", "tb_clean_raw"], ["nvc", "--std=08", "-r", "tb_clean_raw"]],
            b_dir,
        )
        t_dir = work / "tbf"
        t_rc, t_out, t_err, t_ms = _exec_cmd(
            [
                sys.executable, "-m", "tbf", "verify", "signoff", "tb_clean_cnt", "--dut", str(dut), "--src", str(tb),
                "--sims", "nvc", "--stages", "run,cdc,chaos,adequacy,formal", "--min-score", "50", "--budget", "10",
                "--formal-cycles", "8", "--solver", "z3", "--stop-time", "200ns", "--workdir", str(t_dir), "--format", "llm",
            ],
            work,
        )
        return ScenarioResult(
            name,
            "clean",
            False,
            baseline=_metrics_from_baseline(b_rc, b_out, b_ms, expects_detection=False),
            tbf=_metrics_from_tbf(t_rc, t_out or t_err, t_ms, expects_detection=False, json_artifacts=[t_dir / "tbf_signoff.json"]),
        )

    raise ValueError(f"unknown benchmark scenario {name!r}")


def aggregate_benchmark(results: list[ScenarioResult]) -> dict[str, Any]:
    active = [r for r in results if not r.skipped and r.baseline is not None and r.tbf is not None]
    buggy = [r for r in active if r.expects_detection]
    clean = [r for r in active if not r.expects_detection]

    def _agg_side(pick: Callable[[ScenarioResult], SideMetrics | None]) -> dict[str, Any]:
        b_det = sum(1 for r in buggy if pick(r).detected)  # type: ignore[union-attr]
        c_fp = sum(1 for r in clean if pick(r).false_positive)  # type: ignore[union-attr]
        n_act = len(active)
        tokens = sorted(pick(r).approx_tokens for r in active)  # type: ignore[union-attr]
        med_tok = tokens[n_act // 2] if n_act else 0
        return {
            "executed": n_act,
            "bugs_total": len(buggy),
            "bugs_detected": b_det,
            "detection_rate_pct": round(100.0 * b_det / len(buggy), 1) if buggy else 0.0,
            "clean_total": len(clean),
            "false_positives": c_fp,
            "false_positive_rate_pct": round(100.0 * c_fp / len(clean), 1) if clean else 0.0,
            "file_line_pct": round(100.0 * sum(1 for r in buggy if pick(r).has_file_line) / len(buggy), 1) if buggy else 0.0,  # type: ignore[union-attr]
            "snippet_pct": round(100.0 * sum(1 for r in buggy if pick(r).has_snippet) / len(buggy), 1) if buggy else 0.0,  # type: ignore[union-attr]
            "hint_or_root_cause_pct": round(100.0 * sum(1 for r in buggy if pick(r).has_hint_or_root_cause) / len(buggy), 1) if buggy else 0.0,  # type: ignore[union-attr]
            "total_tokens": sum(tokens),
            "median_tokens": med_tok,
            "total_wall_ms": sum(pick(r).wall_ms for r in active),  # type: ignore[union-attr]
        }

    return {
        "total_scenarios": len(results),
        "skipped": sum(1 for r in results if r.skipped),
        "baseline": _agg_side(lambda r: r.baseline),
        "tbf": _agg_side(lambda r: r.tbf),
    }


def run_benchmark(
    scenarios: list[str] | None = None,
    *,
    work_root: str | Path | None = None,
) -> dict[str, Any]:
    """Run all selected benchmark scenarios sequentially and return summary + per-scenario metrics."""
    selected = list(scenarios or SCENARIO_NAMES)
    unknown = [s for s in selected if s not in SCENARIO_NAMES]
    if unknown:
        raise ValueError(f"unknown scenario(s): {', '.join(unknown)}")

    results: list[ScenarioResult] = []
    if work_root is not None:
        base_td = Path(work_root).resolve()
        base_td.mkdir(parents=True, exist_ok=True)
        for name in selected:
            sdir = base_td / name
            sdir.mkdir(parents=True, exist_ok=True)
            results.append(_run_one_scenario(name, sdir))
    else:
        with tempfile.TemporaryDirectory(prefix="tbf_llm_bench_") as td:
            base_td = Path(td)
            for name in selected:
                sdir = base_td / name
                sdir.mkdir(parents=True, exist_ok=True)
                results.append(_run_one_scenario(name, sdir))

    return {
        "schema_version": 1,
        "aggregate": aggregate_benchmark(results),
        "scenarios": [
            {
                "name": r.name,
                "category": r.category,
                "expects_detection": r.expects_detection,
                "skipped": r.skipped,
                "skip_reason": r.skip_reason,
                "baseline": asdict(r.baseline) if r.baseline else None,
                "tbf": asdict(r.tbf) if r.tbf else None,
            }
            for r in results
        ],
    }


def format_markdown_table(report: dict[str, Any]) -> str:
    rows = report.get("scenarios") or []
    agg = report.get("aggregate") or {}
    base = agg.get("baseline") or {}
    tbf = agg.get("tbf") or {}

    lines = [
        "| Scenario | Category | Baseline (det/loc/hint/tok/ms) | TBF+Forkline (det/loc/hint/tok/ms) |",
        "| --- | --- | --- | --- |",
    ]
    for row in rows:
        if row.get("skipped"):
            lines.append(f"| `{row['name']}` | {row['category']} | SKIP ({row.get('skip_reason')}) | SKIP |")
            continue
        b = row["baseline"]
        t = row["tbf"]
        b_tag = ("FP" if b["false_positive"] else ("OK" if not row["expects_detection"] else ("DET" if b["detected"] else "MISS")))
        t_tag = ("FP" if t["false_positive"] else ("OK" if not row["expects_detection"] else ("DET" if t["detected"] else "MISS")))
        b_cell = f"{b_tag} / {'Y' if b['has_file_line'] else 'N'} / {'Y' if b['has_hint_or_root_cause'] else 'N'} / {b['approx_tokens']} / {b['wall_ms']}ms"
        t_cell = f"{t_tag} / {'Y' if t['has_file_line'] else 'N'} / {'Y' if t['has_hint_or_root_cause'] else 'N'} / {t['approx_tokens']} / {t['wall_ms']}ms"
        lines.append(f"| `{row['name']}` | {row['category']} | {b_cell} | {t_cell} |")

    lines.extend(
        [
            "",
            f"- **Detection rate**: Baseline `{base.get('bugs_detected', 0)}/{base.get('bugs_total', 0)}` "
            f"({base.get('detection_rate_pct', 0)}%) vs TBF+Forkline `{tbf.get('bugs_detected', 0)}/{tbf.get('bugs_total', 0)}` "
            f"({tbf.get('detection_rate_pct', 0)}%)",
            f"- **False positives**: Baseline `{base.get('false_positives', 0)}/{base.get('clean_total', 0)}` vs TBF+Forkline `{tbf.get('false_positives', 0)}/{tbf.get('clean_total', 0)}`",
            f"- **Diagnostic hints/root-cause**: Baseline `{base.get('hint_or_root_cause_pct', 0)}%` vs TBF+Forkline `{tbf.get('hint_or_root_cause_pct', 0)}%`",
            f"- **Structured snippets**: Baseline `{base.get('snippet_pct', 0)}%` vs TBF+Forkline `{tbf.get('snippet_pct', 0)}%`",
            f"- **Median output tokens**: Baseline `{base.get('median_tokens', 0)}` vs TBF+Forkline `{tbf.get('median_tokens', 0)}`",
        ]
    )
    return "\n".join(lines)
