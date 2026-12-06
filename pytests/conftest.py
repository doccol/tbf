"""Make ``tbf_cosim`` importable and load its pytest plugin."""

from __future__ import annotations

import importlib.metadata
import os
import sys
from pathlib import Path

import pytest

_PY = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py"))
if _PY not in sys.path:
    sys.path.insert(0, _PY)


def _has_entry_point() -> bool:
    try:
        eps = importlib.metadata.entry_points(group="pytest11")
        return any(ep.name == "tbf_cosim" for ep in eps)
    except Exception:
        return False


pytest_plugins = [] if _has_entry_point() else ["tbf_cosim.pytest_plugin"]


# A TBF_PROJECT_ROOT set in the parent shell would point every test at some
# other project. Tests that need it set it themselves (monkeypatch.setenv).
_LEAKY_ENV = ("TBF_PROJECT_ROOT", "TBF_CONFIG_FILE", "TBF_WORKSPACE_ROOT", "TBF_OSVVM_DIR", "TBF_FORKLINE_WAVE_ON_ERROR", "TBF_SMT_SOLVER")
# Not popped at import: a nested pytest run (test_questa_wave_path) sets it on
# purpose so collection sees a host tree. Each test still starts without it.


@pytest.fixture(autouse=True)
def _isolate_tbf_env(monkeypatch):
    from tbf_cosim.sims import set_hal_kind

    for name in _LEAKY_ENV:
        monkeypatch.delenv(name, raising=False)
    set_hal_kind("portable")
    # On Windows a child cmd/powershell/git needs ComSpec/SystemRoot; restore
    # them when a stripped environment (e.g. a .bat gate) dropped them.
    if os.name == "nt":
        root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
        monkeypatch.setenv("SystemRoot", root)
        if not os.environ.get("ComSpec"):
            monkeypatch.setenv("ComSpec", os.path.join(root, "System32", "cmd.exe"))
    try:
        yield
    finally:
        set_hal_kind("portable")


# Tests that need files only the host project (fpga-library) has: project rigs
# and flows (projects/*/tbf), the house benches (lib/*/tb/tb_tbf_*.vhd), the CAN
# and Ethernet RTL, and sim/formal.sh. They run when tbf is checked out as
# <host>/lib/tbf and are not collected when tbf is used standalone.
HOST_ONLY_MODULES = {
    "test_ckpt", "test_cli_aliases", "test_flow_board", "test_formal_gate",
    "test_fuzz", "test_metamorphic", "test_metamorphic_can",
    "test_metamorphic_cross", "test_metamorphic_eth", "test_metamorphic_fifo",
    "test_metamorphic_rle", "test_migrated_rle", "test_migrated_timer",
    "test_netlist", "test_shrink", "test_soc_can", "test_soc_eth",
    "test_soc_monitors", "test_soc_sig", "test_whatif_gate",
}


def _standalone() -> bool:
    from tbf_cosim.sims import is_host_mode

    return not is_host_mode()


# Standalone, these modules are not collected (they import project flow modules
# that only exist in the host repo).
collect_ignore = [f"{m}.py" for m in sorted(HOST_ONLY_MODULES)] if _standalone() else []


# Host mode is also true for a minimal tree (lib/tbf plus DUT VHDL, no
# projects/de10_*/tbf). These files import the flow modules at collection
# time, which is then a collection error. Skip the module when the file is
# absent. When the file is present, collection is unchanged.
# Tests that open a host file at runtime (sim/formal.sh, projects/de10_*,
# lib/*/rtl or lib/*/tb that a minimal tree does not have) call
# require_files / skip_unless_files in _tbf_cli_util. A missing file skips
# that test. A present file does not.
_PROJECT_FLOW_MODULES = {
    "test_ckpt.py": ("projects/de10_can/tbf", "can_flows"),
    "test_fuzz.py": ("projects/de10_can/tbf", "can_flows"),
    "test_metamorphic_can.py": ("projects/de10_can/tbf", "can_flows"),
    "test_soc_can.py": ("projects/de10_can/tbf", "can_flows"),
    "test_flow_board.py": ("projects/de10_eth/tbf", "eth_flows"),
    "test_metamorphic_eth.py": ("projects/de10_eth/tbf", "eth_flows"),
    "test_soc_eth.py": ("projects/de10_eth/tbf", "eth_flows"),
    "test_soc_monitors.py": ("projects/de10_eth/tbf", "mon_flows"),
    "test_soc_sig.py": ("projects/de10_eth/tbf", "sig_flows"),
}


def _project_flow_missing(module_name: str) -> str | None:
    spec = _PROJECT_FLOW_MODULES.get(module_name)
    if spec is None:
        return None
    rel, mod = spec
    from tbf_cosim.sims import repo_root

    flow = repo_root() / rel / f"{mod}.py"
    if flow.is_file() or (repo_root() / rel / mod / "__init__.py").is_file():
        return None
    return f"{module_name}: {mod}.py is missing from {rel}"


class _MissingProjectFlowModule(pytest.Module):
    def collect(self):
        pytest.skip(getattr(self, "_tbf_skip_reason", "project flow module is missing"))


@pytest.hookimpl(tryfirst=True)
def pytest_pycollect_makemodule(module_path, parent):
    reason = _project_flow_missing(Path(module_path).name)
    if reason is None:
        return None
    collector = _MissingProjectFlowModule.from_parent(parent, path=module_path)
    collector._tbf_skip_reason = reason
    return collector
