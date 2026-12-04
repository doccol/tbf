"""Questa ``-do`` VCD paths, and host-mode collection without project flows.

Windows backslash paths must reach vsim as braced forward slashes. Tcl
otherwise reads ``\\t`` and ``\\f`` as escapes and the VCD is never written.
A minimal host tree (``is_host_mode()`` true, no ``projects/de10_*/tbf``)
must skip the flow-importing tests instead of failing collection.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

from tbf.cli import _inject_wave_flags, _questa_tcl_path, _work_commands
from tbf_cosim.sims import tbf_lib_dir


_DO_TAIL = "vcd add -r /*; run -all; quit -f"


class _Sim:
    def __init__(self, name: str, binary: str | None = None) -> None:
        self.name = name
        self.binary = binary or name

    def _tool(self, tool: str) -> str:
        return tool


def _questa_do(wave: str, monkeypatch) -> str:
    monkeypatch.setattr("tbf.cli._wave_arg", lambda _sim, _work: wave)
    _cmds, run = _work_commands(_Sim("questa", "vsim"), ["a.vhd"], "tb_x", {}, None, "/work")
    return run[run.index("-do") + 1]


def test_questa_windows_vcd_path_is_braced_forward_slash(monkeypatch):
    """No spaces: ``\\t`` and ``\\f`` must not survive as Tcl escapes."""
    wave = r"C:\Users\example\tbf-questa\abc\logs\fail.vcd"
    braced = "{C:/Users/example/tbf-questa/abc/logs/fail.vcd}"
    assert _questa_tcl_path(wave) == braced
    direct = _inject_wave_flags("questa", ["vsim", "-do", "run -all; quit -f"], wave)
    do = direct[direct.index("-do") + 1]
    assert f"vcd file {braced}; {_DO_TAIL}" == do
    wired = _questa_do(wave, monkeypatch)
    assert f"vcd file {braced}; {_DO_TAIL}" == wired
    assert "\\" not in wired


def test_questa_vcd_path_with_spaces_is_braced(monkeypatch):
    wave = r"C:\Users\example\tbf questa\logs\fail name.vcd"
    braced = "{C:/Users/example/tbf questa/logs/fail name.vcd}"
    assert _questa_tcl_path(wave) == braced
    do = _questa_do(wave, monkeypatch)
    assert f"vcd file {braced}; {_DO_TAIL}" == do
    assert "\\" not in do


def test_questa_tcl_path_quotes_when_braces_would_break():
    wave = r"C:\Users\example\tbf}questa\fail.vcd"
    assert _questa_tcl_path(wave) == '"C:/Users/example/tbf}questa/fail.vcd"'


def _flow_modules() -> dict[str, tuple[str, str]]:
    path = Path(__file__).resolve().parent / "conftest.py"
    spec = importlib.util.spec_from_file_location("_tbf_conftest_flows", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._PROJECT_FLOW_MODULES


def _collect(root: Path, files: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["TBF_PROJECT_ROOT"] = str(root)
    env.pop("PYTEST_ADDOPTS", None)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-rs",
            "-p",
            "no:cacheprovider",
            *files,
        ],
        cwd=str(tbf_lib_dir()),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_host_flow_tests_skip_when_modules_missing(tmp_path: Path):
    """Minimal host tree: the nine flow imports skip, they do not error."""
    root = tmp_path / "host"
    root.mkdir()
    flows = _flow_modules()
    files = [f"pytests/{name}" for name in flows]
    proc = _collect(root, files)
    text = proc.stdout + proc.stderr
    assert proc.returncode != 2, text
    assert "ERROR" not in text
    assert "ImportError" not in text
    assert "ModuleNotFoundError" not in text
    for name, (rel, mod) in flows.items():
        assert f"{name}: {mod}.py is missing from {rel}" in text, text
    assert text.count("SKIPPED") >= len(flows)


def test_host_flow_tests_collect_when_modules_present(tmp_path: Path):
    """The same tests stay collected when the project flow modules exist."""
    root = tmp_path / "host"
    flows = _flow_modules()
    for rel, mod in set(flows.values()):
        dest = root / rel
        dest.mkdir(parents=True, exist_ok=True)
        (dest / f"{mod}.py").write_text("# stub\n", encoding="utf-8")
    files = [f"pytests/{name}" for name in flows]
    proc = _collect(root, files)
    text = proc.stdout + proc.stderr
    assert proc.returncode == 0, text
    assert "ERROR" not in text
    assert "is missing from" not in text
    for name in flows:
        assert f"{name}::" in text, text


_MINIMAL_TREE_NODES = (
    "pytests/test_formal_gate.py",
    "pytests/test_metamorphic_fifo.py",
    "pytests/test_metamorphic_rle.py",
    "pytests/test_metamorphic_cross.py",
    "pytests/test_migrated_rle.py",
    "pytests/test_migrated_timer.py",
    "pytests/test_metamorphic.py::test_generate_eth_clock_overlays",
    "pytests/test_cli_aliases.py::test_load_spec_reads_de10_eth_flows",
    "pytests/test_campaign.py::test_real_rtl_mutants_are_plausible",
    "pytests/test_campaign.py::test_ports_and_observer",
    "pytests/test_campaign.py::test_sample_is_deterministic_and_stratified",
    "pytests/test_campaign.py::test_char_literal_after_reserved_word_is_not_a_tick",
    "pytests/test_campaign_sim.py::test_every_generated_mutant_is_legal_vhdl_on_ghdl",
    "pytests/test_netlist.py::test_parse_timer_entity_has_no_generics",
    "pytests/test_netlist.py::test_parse_can_bsp_generics",
    "pytests/test_netlist.py::test_parse_entity_ports_timer",
    "pytests/test_netlist.py::test_quartus_capability_error_is_clear",
    "pytests/test_netlist.py::test_write_quartus_project_sets_kdb355940_and_vhdl2008",
    "pytests/test_netlist.py::test_lint_flags_can_bsp",
    "pytests/test_whatif_gate.py::test_udp_cap_rle_whatif_isolates_enable_under_one_second",
    "pytests/test_shrink.py::test_de10_can_200_step_failure_shrinks_to_5_or_fewer",
    "pytests/test_tbf_new.py::test_new_timer_ctrl_pass_and_fail",
    "pytests/test_tbf_new.py::test_new_byte_fifo_nvc",
)


# Skip reasons name the host path. On Windows that is host\sim\formal.sh.
_ABSENT_FILE_NEEDLES = (
    "sim/formal.sh",
    "async_fifo.vhd",
    "udp_cap_rle.vhd",
    "projects/de10_eth",
    "projects/de10_can",
    "byte_fifo.vhd",
    "timer_ctrl.vhd",
    "can_bsp.vhd",
)


def _assert_absent_file_needles(text: str) -> None:
    """POSIX needles. Windows skip text uses backslashes."""
    text = text.replace("\\", "/")
    for needle in _ABSENT_FILE_NEEDLES:
        assert needle in text, text
    assert "missing file:" in text


def test_minimal_host_tree_skips_absent_files(tmp_path: Path):
    """Files a minimal host does not have skip. They are not failures."""
    root = tmp_path / "host"
    (root / "lib" / "tbf").mkdir(parents=True)
    env = dict(os.environ)
    env["TBF_PROJECT_ROOT"] = str(root)
    env.pop("PYTEST_ADDOPTS", None)
    env.pop("QUESTA_DIR", None)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-rs",
            "-p",
            "no:cacheprovider",
            *_MINIMAL_TREE_NODES,
        ],
        cwd=str(tbf_lib_dir()),
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=180,
    )
    text = proc.stdout + proc.stderr
    assert proc.returncode == 0, text
    assert "FAILED" not in text
    assert "ERROR" not in text
    _assert_absent_file_needles(text)


def test_absent_file_needles_match_backslash_skip_text():
    """The nested-run matcher accepts ``host\\sim\\formal.sh`` skip reasons."""
    raw = "\n".join(
        "missing file: C:\\host\\" + needle.replace("/", "\\")
        for needle in _ABSENT_FILE_NEEDLES
    )
    assert "sim/formal.sh" not in raw
    assert "sim\\formal.sh" in raw
    _assert_absent_file_needles(raw)
