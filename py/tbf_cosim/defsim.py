"""Default simulator resolution.

``tbf`` runs ONE simulator unless asked for more. The simulator is chosen in
this order:

1. explicit ``--sim NAME`` (never rewritten: an unavailable one exits 2),
2. environment ``TBF_SIM``,
3. project file ``.tbf.yaml`` at ``repo_root()`` (``sim: nvc``),
4. built-in default ``questa``.

When a default (steps 2-4) names a simulator that is not installed, tbf
falls back to ``nvc`` (then ``ghdl``, ``fork``) and prints a one-line note to
stderr. ``--sims all`` opts in to every available reference simulator. The
four-simulator identical-verdict invariant is tbf's own release gate (the
pytest ``--tbf-sims`` option and ``Run-TbfQuesta.bat``), not a runtime default.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

__all__ = [
    "BUILTIN_DEFAULT",
    "FALLBACK_ORDER",
    "apply_default_sim",
    "cap_jobs",
    "config_sim",
    "default_sim",
    "parse_sims",
    "resolve_sim",
]

BUILTIN_DEFAULT = "questa"
FALLBACK_ORDER = ("nvc", "ghdl", "fork")
CONFIG_NAME = ".tbf.yaml"
_KNOWN = ("ghdl", "nvc", "fork", "questa", "forkline")


def _available(name: str) -> bool:
    from .sims import get_sim

    try:
        return bool(get_sim(name).available())
    except KeyError:
        return False


def config_sim(root: Path | None = None) -> str | None:
    """``sim:`` from ``.tbf.yaml`` (in ``root`` or discovered workspace), or None."""
    if root is not None:
        path: Path | None = Path(root) / CONFIG_NAME
        if not path.is_file():
            path = None
    else:
        from tbf.workspace import find_workspace_config

        path = find_workspace_config()
    if path is None or not path.is_file():
        return None
    from tbf.configs.yaml_subset import load_yaml

    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except Exception as exc:  # malformed file: say so, do not guess
        raise SystemExit(f"tbf: cannot read {path}: {exc}") from None
    value = data.get("sim") if isinstance(data, dict) else None
    return str(value).strip().lower() if value else None


def default_sim(root: Path | None = None) -> tuple[str, str]:
    """Return ``(name, source)`` before any availability fallback.

    ``source`` is ``env``, ``config`` or ``builtin``.
    """
    env = os.environ.get("TBF_SIM", "").strip().lower()
    if env:
        return env, "env"
    cfg = config_sim(root)
    if cfg:
        return cfg, "config"
    return BUILTIN_DEFAULT, "builtin"


def resolve_sim(explicit: str | None = None, *, root: Path | None = None, note: bool = True) -> str:
    """Resolve the simulator name for a single-sim command."""
    if explicit:
        return explicit
    name, _source = default_sim(root)
    if name not in _KNOWN:
        raise SystemExit(f"tbf: unknown simulator {name!r} in TBF_SIM or {CONFIG_NAME}")
    if _available(name):
        return name
    for alt in FALLBACK_ORDER:
        if alt != name and _available(alt):
            if note:
                print(f"tbf: {name} not found, using {alt} (set TBF_SIM or --sim)", file=sys.stderr)
            return alt
    return name  # nothing installed: the caller reports the usual "not available" error


def parse_sims(raw: str | None, sim: str | None = None, *, include_candidates: bool = False) -> list[str]:
    """Expand ``--sims``: None -> ``[sim]``; ``all`` -> every available reference sim."""
    if not raw:
        return [sim] if sim else []
    out: list[str] = []
    for item in str(raw).split(","):
        item = item.strip()
        if not item:
            continue
        if item.lower() == "all":
            from .sims import available_sims

            names = list(available_sims())
            if include_candidates and _available("forkline"):
                names.append("forkline")
        else:
            names = [item]
        for name in names:
            if name not in out:
                out.append(name)
    return out


def cap_jobs(sim: str, jobs: int) -> int:
    """Questa Starter allows one vsim session: serialise it on Windows.

    ``TBF_QUESTA_SINGLE=1`` forces the cap on any OS, ``0`` lifts it.
    """
    if sim != "questa" or jobs <= 1:
        return jobs
    flag = os.environ.get("TBF_QUESTA_SINGLE", "").strip()
    single = flag == "1" or (flag != "0" and os.name == "nt")
    if single:
        print("tbf: questa allows one session at a time, using -j1", file=sys.stderr)
        return 1
    return jobs


def apply_default_sim(args) -> None:
    """Fill ``args.sim`` when the sub-command took no ``--sim`` (not ``--board``)."""
    if not hasattr(args, "sim") or getattr(args, "sim", None):
        return
    if getattr(args, "board", None) or getattr(args, "law", None) == "cross-sim":
        return
    args.sim = resolve_sim(None)
