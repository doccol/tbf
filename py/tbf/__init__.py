"""Unified ``tbf`` command line and Python API."""

from __future__ import annotations

__all__ = [
    "__version__",
    "run",
    "RunResult",
    "riggen",
    "meta",
    "shrink",
    "fuzz",
    "fault",
    "metamorphic",
    "whatif",
]

__version__ = "1.2.0"

_EXPORTS = {
    "run": ("tbf.cli", "run"),
    "RunResult": ("tbf_cosim.session", "RunResult"),
    "riggen": ("tbf.riggen", "generate"),
    "meta": ("tbf.meta", "generate_vhdl"),
    "shrink": ("tbf.shrink", "shrink_script"),
    "fuzz": ("tbf.fuzz", "fuzz_flows"),
    "fault": ("tbf.fault", "run_fault_spec"),
    "metamorphic": ("tbf.metamorphic", "run_law"),
    "whatif": ("tbf.whatif", "run_whatif"),
}


def __getattr__(name: str):
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(target[0]), target[1])
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
