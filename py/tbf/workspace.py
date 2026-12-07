"""Workspace discovery (``.tbf.yaml``) and automatic VHDL dependency DAG solver.

Eliminates manual ``--src`` compile-order lists and ``run.py`` boilerplate:
- Reads optional ``.tbf.yaml`` (``sim``, ``stop_time``, ``sources``, ``libraries``).
- Scans VHDL-93/2002/2008 design units (``entity``, ``package``, ``context``,
  ``configuration``, ``architecture``, ``package body``) and dependencies
  (``use <lib>.<unit>``, ``context <lib>.<ctx>``, ``entity <lib>.<ent>``, and
  VHDL-93 ``component <ent>`` instantiations).
- Resolves the minimal transitive compile closure in deterministic topological
  order across one or more VHDL libraries, and discovers testbench entities.
"""

from __future__ import annotations

import fnmatch
import glob as _glob
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from tbf.configs.yaml_subset import load_yaml
from tbf_cosim.sims import repo_root, tbf_lib_dir

from . import memo as _memo

__all__ = [
    "BenchConfig",
    "SignoffConfig",
    "UnitFile",
    "WorkspaceConfig",
    "discover_benches",
    "entity_in_file",
    "find_workspace_config",
    "interpolate_vars",
    "load_workspace_config",
    "resolve_dag",
]

CONFIG_NAME = ".tbf.yaml"
_SKIP_DIRS = frozenset(
    {"build", "vunit_out", ".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules"}
)

_ENT_DEF_RE = re.compile(r"\bentity\s+([a-z][a-z0-9_]*)\s+is\b")
_PKG_DEF_RE = re.compile(r"\bpackage\s+(?!body\b)([a-z][a-z0-9_]*)\s+is\b")
_CTX_DEF_RE = re.compile(r"\bcontext\s+([a-z][a-z0-9_]*)\s+is\b")
_CFG_DEF_RE = re.compile(r"\bconfiguration\s+([a-z][a-z0-9_]*)\s+of\s+([a-z][a-z0-9_]*)\s+is\b")
_ARCH_DEF_RE = re.compile(r"\barchitecture\s+[a-z][a-z0-9_]*\s+of\s+([a-z][a-z0-9_]*)\s+is\b")
_BODY_DEF_RE = re.compile(r"\bpackage\s+body\s+([a-z][a-z0-9_]*)\s+is\b")

_USE_REF_RE = re.compile(r"\buse\s+([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)\.")
_CTX_REF_RE = re.compile(r"\bcontext\s+([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)\s*;")
_ENT_REF_RE = re.compile(r"\bentity\s+([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)\b(?!\s+is\b)")
_COMP_DECL_RE = re.compile(r"\bcomponent\s+([a-z][a-z0-9_]*)\b(?!\s*;)")
_INST_COMP_RE = re.compile(
    r"\b[a-z][a-z0-9_]*\s*:\s*(?:component\s+)?([a-z][a-z0-9_]*)\s+(?:generic\s+map|port\s+map)\b"
)
_PORT_CLAUSE_RE = re.compile(r"\bport\s*\(")

_BUILTIN_LIBS = frozenset({"ieee", "std", "tbf", "vunit_lib", "osvvm"})
_SIM_DIR_PARTS = frozenset({"sim", "models", "model", "behav", "behavioral"})
_SYNTH_DIR_PARTS = frozenset({"synth", "syn", "impl", "fpga"})
_ENV_INTERP_RE = re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)(?::([^}]*))?\}")


@dataclass
class SignoffConfig:
    sims: str | None = None
    stages: str | None = None
    repeat: int | None = None
    min_score: float | None = None
    budget: int | None = None
    chaos_seeds: int | None = None
    rdw: bool | None = None
    formal_cycles: int | None = None
    prove: bool | None = None
    solver: str | None = None
    related_clocks: list[str] = field(default_factory=list)
    sdc: str | None = None
    waive: list[str] = field(default_factory=list)
    stop_time: str | None = None
    timeout_s: float | None = None
    fail_fast: bool | None = None
    require_multi_sim: bool | None = None
    strict_stages: bool | None = None


@dataclass
class BenchConfig:
    generics: dict[str, str] = field(default_factory=dict)
    mkdir: list[str] = field(default_factory=list)
    stage_files: list[str] = field(default_factory=list)
    timeout_s: float | None = None
    exclude: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    isolate_tests: bool | None = None
    allow_assert: bool | None = None
    stop_time: str | None = None
    skip: bool = False
    tags: list[str] = field(default_factory=list)
    dut: str | None = None
    dut_top: str | None = None
    signoff: SignoffConfig | None = None


@dataclass
class WorkspaceConfig:
    root: Path
    config_path: Path | None = None
    sim: str | None = None
    stop_time: str | None = None
    allow_assert: bool = False
    libraries: dict[str, list[str]] = field(default_factory=dict)
    has_custom_sources: bool = False
    exclude: list[str] = field(default_factory=list)
    prefer: list[str] = field(default_factory=list)
    timeout_s: float | None = None
    osvvm_dir: str | None = None
    benches: dict[str, BenchConfig] = field(default_factory=dict)
    signoff: SignoffConfig | None = None

    def bench_config(self, tb: str) -> BenchConfig | None:
        key = str(tb or "").strip().lower()
        if not key or not self.benches:
            return None
        if key in self.benches:
            return self.benches[key]
        for pat, cfg in self.benches.items():
            if any(ch in pat for ch in "*?[") and fnmatch.fnmatchcase(key, pat):
                return cfg
        return None


def interpolate_vars(
    value: str,
    *,
    root: Path,
    tb_dir: Path | None = None,
    workdir: Path | None = None,
) -> str:
    """Expand ``${root}``, ``${tb_dir}``, ``${workdir}``, and ``${env:NAME[:default]}``."""
    out = str(value)
    out = out.replace("${root}", root.resolve().as_posix())
    if tb_dir is not None:
        out = out.replace("${tb_dir}", tb_dir.resolve().as_posix())
    if workdir is not None:
        out = out.replace("${workdir}", workdir.resolve().as_posix())

    def _repl(m: re.Match[str]) -> str:
        name = m.group(1)
        default = m.group(2) if m.group(2) is not None else ""
        return os.environ.get(name, default)

    return _ENV_INTERP_RE.sub(_repl, out)


def _as_str_list(raw: object) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if x is not None and str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
    return []


def _as_opt_bool(raw: object) -> bool | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    txt = str(raw).strip().lower()
    if txt in {"1", "true", "yes", "on"}:
        return True
    if txt in {"0", "false", "no", "off"}:
        return False
    return None


def _as_opt_float(raw: object) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _as_opt_int(raw: object) -> int | None:
    if raw is None or isinstance(raw, bool) or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _parse_signoff_config(raw: object) -> SignoffConfig | None:
    if not isinstance(raw, dict):
        return None
    raw_sims = raw.get("sims")
    if isinstance(raw_sims, list):
        sims = ",".join(str(x).strip().lower() for x in raw_sims if x is not None and str(x).strip()) or None
    elif raw_sims:
        sims = str(raw_sims).strip().lower()
    else:
        sims = None
    raw_stages = raw.get("stages")
    if isinstance(raw_stages, list):
        stages = ",".join(str(x).strip().lower() for x in raw_stages if x is not None and str(x).strip()) or None
    elif raw_stages:
        stages = str(raw_stages).strip().lower()
    else:
        stages = None
    return SignoffConfig(
        sims=sims,
        stages=stages,
        repeat=_as_opt_int(raw.get("repeat")),
        min_score=_as_opt_float(raw.get("min_score")),
        budget=_as_opt_int(raw.get("budget")),
        chaos_seeds=_as_opt_int(raw.get("chaos_seeds")),
        rdw=_as_opt_bool(raw.get("rdw")),
        formal_cycles=_as_opt_int(raw.get("formal_cycles")),
        prove=_as_opt_bool(raw.get("prove")),
        solver=str(raw["solver"]).strip().lower() if raw.get("solver") else None,
        related_clocks=_as_str_list(raw.get("related_clocks")),
        sdc=str(raw["sdc"]).strip() if raw.get("sdc") else None,
        waive=_as_str_list(raw.get("waive")),
        stop_time=str(raw["stop_time"]).strip() if raw.get("stop_time") else None,
        timeout_s=_as_opt_float(raw.get("timeout_s") if raw.get("timeout_s") is not None else raw.get("timeout")),
        fail_fast=_as_opt_bool(raw.get("fail_fast")),
        require_multi_sim=_as_opt_bool(raw.get("require_multi_sim")),
        strict_stages=_as_opt_bool(raw.get("strict_stages")),
    )


def _matches_glob(rel_posix: str, pattern: str, *, full_posix: str = "") -> bool:
    pat = str(pattern or "").strip().replace("\\", "/")
    if not pat:
        return False
    parts: list[str] = ["^"]
    i = 0
    n = len(pat)
    while i < n:
        if pat[i : i + 3] == "**/":
            parts.append("(?:.*/)?")
            i += 3
            continue
        if pat[i : i + 2] == "**":
            parts.append(".*")
            i += 2
            continue
        ch = pat[i]
        if ch == "*":
            parts.append("[^/]*")
        elif ch == "?":
            parts.append("[^/]")
        else:
            parts.append(re.escape(ch))
        i += 1
    parts.append("$")
    rx = re.compile("".join(parts))
    if rx.match(rel_posix) is not None:
        return True
    if "/" not in pat and rx.match(rel_posix.rsplit("/", 1)[-1]) is not None:
        return True
    if full_posix and rx.match(full_posix) is not None:
        return True
    return False


@dataclass(frozen=True)
class UnitFile:
    library: str
    path: Path
    entities: tuple[str, ...]
    packages: tuple[str, ...]
    contexts: tuple[str, ...]
    architectures_of: tuple[str, ...]
    bodies_of: tuple[str, ...]
    deps: tuple[tuple[str, str], ...]  # (lib_or_same, unit_name)
    comp_refs: tuple[str, ...]
    top_candidates: tuple[str, ...]  # entities with no port(...) clause


def find_workspace_config(start_cwd: Path | None = None) -> Path | None:
    """Walk upward from ``start_cwd`` for ``.tbf.yaml``, else check ``repo_root()``.

    ``TBF_CONFIG_FILE`` (when pointing to an existing file) takes highest priority,
    followed by ``TBF_PROJECT_ROOT``.
    """
    env_cfg = os.environ.get("TBF_CONFIG_FILE", "").strip()
    if env_cfg:
        cfg_p = Path(env_cfg).expanduser()
        if cfg_p.is_file():
            return cfg_p.resolve()
    if os.environ.get("TBF_PROJECT_ROOT"):
        env_cand = repo_root() / CONFIG_NAME
        return env_cand if env_cand.is_file() else None
    cur = (start_cwd or Path.cwd()).resolve()
    for folder in (cur, *cur.parents):
        cand = folder / CONFIG_NAME
        if cand.is_file():
            return cand
        if (folder / ".git").exists():
            break
    fallback = repo_root() / CONFIG_NAME
    if fallback.is_file():
        return fallback
    return None


def load_workspace_file(cfg_path: Path, *, root: Path | None = None) -> WorkspaceConfig:
    """Parse an explicit workspace YAML file with optional ``root`` override."""
    ws_root = (root or cfg_path.parent).resolve()
    raw = load_yaml(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return WorkspaceConfig(root=ws_root, config_path=cfg_path)
    sim = str(raw["sim"]).strip().lower() if raw.get("sim") else None
    stop_time = str(raw["stop_time"]).strip() if raw.get("stop_time") else None
    allow_assert = bool(_as_opt_bool(raw.get("allow_assert")))
    libs: dict[str, list[str]] = {}
    has_custom = False
    raw_srcs = raw.get("sources")
    if isinstance(raw_srcs, list):
        libs.setdefault("work", []).extend(str(x) for x in raw_srcs if x)
        has_custom = True
    elif isinstance(raw_srcs, str) and raw_srcs.strip():
        libs.setdefault("work", []).append(raw_srcs.strip())
        has_custom = True
    raw_libs = raw.get("libraries")
    if isinstance(raw_libs, dict):
        has_custom = True
        for lib_name, patterns in raw_libs.items():
            key = str(lib_name).strip().lower()
            if isinstance(patterns, list):
                libs.setdefault(key, []).extend(str(x) for x in patterns if x)
            elif isinstance(patterns, str) and patterns.strip():
                libs.setdefault(key, []).append(patterns.strip())

    exclude = _as_str_list(raw.get("exclude"))
    prefer = _as_str_list(raw.get("prefer"))
    timeout_s = _as_opt_float(raw.get("timeout_s") if raw.get("timeout_s") is not None else raw.get("timeout"))
    raw_osvvm = raw.get("osvvm_dir") if raw.get("osvvm_dir") is not None else raw.get("osvvm")
    osvvm_dir = str(raw_osvvm).strip() if raw_osvvm else None
    ws_signoff = _parse_signoff_config(raw.get("signoff"))

    benches: dict[str, BenchConfig] = {}
    raw_benches = raw.get("benches")
    if isinstance(raw_benches, dict):
        for bname, bdata in raw_benches.items():
            if not isinstance(bdata, dict):
                continue
            bkey = str(bname).strip().lower()
            if not bkey:
                continue
            gens_raw = bdata.get("generics")
            gens: dict[str, str] = {}
            if isinstance(gens_raw, dict):
                gens = {str(gk): str(gv) for gk, gv in gens_raw.items()}
            b_timeout = _as_opt_float(
                bdata.get("timeout_s") if bdata.get("timeout_s") is not None else bdata.get("timeout")
            )
            b_stage = bdata.get("stage_files") if bdata.get("stage_files") is not None else bdata.get("stage")
            benches[bkey] = BenchConfig(
                generics=gens,
                mkdir=_as_str_list(bdata.get("mkdir")),
                stage_files=_as_str_list(b_stage),
                timeout_s=b_timeout,
                exclude=_as_str_list(bdata.get("exclude")),
                sources=_as_str_list(bdata.get("sources")),
                isolate_tests=_as_opt_bool(bdata.get("isolate_tests")),
                allow_assert=_as_opt_bool(bdata.get("allow_assert")),
                stop_time=str(bdata["stop_time"]).strip() if bdata.get("stop_time") else None,
                skip=bool(_as_opt_bool(bdata.get("skip")) or False),
                tags=_as_str_list(bdata.get("tags")),
                dut=str(bdata["dut"]).strip() if bdata.get("dut") else None,
                dut_top=str(bdata["dut_top"]).strip() if bdata.get("dut_top") else None,
                signoff=_parse_signoff_config(bdata.get("signoff")),
            )

    return WorkspaceConfig(
        root=ws_root,
        config_path=cfg_path,
        sim=sim,
        stop_time=stop_time,
        allow_assert=allow_assert,
        libraries=libs,
        has_custom_sources=has_custom,
        exclude=exclude,
        prefer=prefer,
        timeout_s=timeout_s,
        osvvm_dir=osvvm_dir,
        benches=benches,
        signoff=ws_signoff,
    )


def load_workspace_config(start_cwd: Path | None = None) -> WorkspaceConfig:
    cfg_path = find_workspace_config(start_cwd)
    ws_root_env = os.environ.get("TBF_WORKSPACE_ROOT", "").strip()
    root_override = Path(ws_root_env).expanduser().resolve() if ws_root_env else None
    if cfg_path is None:
        if root_override is not None:
            return WorkspaceConfig(root=root_override)
        if os.environ.get("TBF_PROJECT_ROOT"):
            return WorkspaceConfig(root=repo_root())
        cwd = (start_cwd or Path.cwd()).resolve()
        rr = repo_root().resolve()
        try:
            cwd.relative_to(rr)
            return WorkspaceConfig(root=rr)
        except ValueError:
            return WorkspaceConfig(root=cwd)
    return load_workspace_file(cfg_path, root=root_override)


def _is_skipped(path: Path, root: Path, tbf_src: Path, tbf_adapters: Path) -> bool:
    try:
        rel_parts = path.relative_to(root).parts
    except ValueError:
        rel_parts = path.parts
    if any(part in _SKIP_DIRS for part in rel_parts):
        return True
    resolved = path.resolve()
    try:
        resolved.relative_to(tbf_src)
        return True
    except ValueError:
        pass
    try:
        resolved.relative_to(tbf_adapters)
        return True
    except ValueError:
        pass
    return False


def _is_excluded(path: Path, root: Path, patterns: list[str]) -> bool:
    if not patterns:
        return False
    full_posix = path.resolve().as_posix()
    try:
        rel_posix = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        rel_posix = full_posix
    return any(_matches_glob(rel_posix, pat, full_posix=full_posix) for pat in patterns)


def _default_patterns(ws_root: Path) -> list[str]:
    lib_dir = tbf_lib_dir().resolve()
    if ws_root.resolve() == lib_dir:
        return [
            "lib/*/rtl/*.vhd",
            "lib/*/tb/*.vhd",
            "examples/*.vhd",
            "examples/dut/*.vhd",
        ]
    return [
        "lib/*/rtl/*.vhd",
        "lib/*/tb/*.vhd",
        "rtl/**/*.vhd",
        "src/**/*.vhd",
        "tb/**/*.vhd",
        "sim/**/*.vhd",
        "verif/**/*.vhd",
        "**/*.vhd",
    ]


def _expand_library_files(
    cfg: WorkspaceConfig,
    extra_files: list[Path] | None = None,
    *,
    extra_excludes: list[str] | None = None,
    keep_files: set[Path] | None = None,
) -> list[tuple[str, Path]]:
    tbf_dir = tbf_lib_dir().resolve()
    tbf_src = tbf_dir / "src"
    tbf_adapters = tbf_dir / "adapters"
    excludes = [*cfg.exclude, *(extra_excludes or [])]
    kept = {p.resolve() for p in (keep_files or set())}

    lib_patterns = dict(cfg.libraries) if cfg.has_custom_sources else {"work": _default_patterns(cfg.root)}
    seen: set[tuple[str, Path]] = set()
    ordered: list[tuple[str, Path]] = []

    for lib_name, patterns in lib_patterns.items():
        lib = lib_name.lower()
        for pat in patterns:
            full_pat = str(cfg.root / pat) if not os.path.isabs(pat) else pat
            matches = sorted(_glob.glob(full_pat, recursive=True))
            for raw_m in matches:
                p = Path(raw_m).resolve()
                if not p.is_file() or p.suffix.lower() not in (".vhd", ".vhdl"):
                    continue
                if lib == "work" and _is_skipped(p, cfg.root, tbf_src, tbf_adapters):
                    continue
                if p not in kept and _is_excluded(p, cfg.root, excludes):
                    continue
                key = (lib, p)
                if key not in seen:
                    seen.add(key)
                    ordered.append(key)

    for extra in extra_files or []:
        p = extra.resolve()
        if p.is_file():
            if p not in kept and _is_excluded(p, cfg.root, excludes):
                continue
            key = ("work", p)
            if key not in seen:
                seen.add(key)
                ordered.append(key)

    return ordered


def _scan_top_entities(cleaned: str) -> tuple[str, ...]:
    """Entities declared with no ``port(...)`` block (typical testbench tops)."""
    tops: list[str] = []
    for m in _ENT_DEF_RE.finditer(cleaned):
        ent = m.group(1)
        end_m = re.search(rf"\bend\s+(?:entity\s+)?(?:{re.escape(ent)}\b)?\s*;", cleaned[m.end():])
        span = cleaned[m.end(): m.end() + end_m.start()] if end_m else cleaned[m.end(): m.end() + 400]
        if not _PORT_CLAUSE_RE.search(span):
            tops.append(ent)
    return tuple(tops)


def scan_unit_file(path: Path, library: str = "work") -> UnitFile:
    text = path.read_text(encoding="utf-8", errors="replace")
    cleaned, _lits = _memo._strip_vhdl(text.lower())
    entities = tuple(dict.fromkeys(_ENT_DEF_RE.findall(cleaned))) if "entity" in cleaned else ()
    packages = tuple(dict.fromkeys(_PKG_DEF_RE.findall(cleaned))) if "package" in cleaned else ()
    contexts = tuple(dict.fromkeys(_CTX_DEF_RE.findall(cleaned))) if "context" in cleaned else ()
    archs = tuple(dict.fromkeys(_ARCH_DEF_RE.findall(cleaned))) if "architecture" in cleaned else ()
    bodies = tuple(dict.fromkeys(_BODY_DEF_RE.findall(cleaned))) if "body" in cleaned else ()
    cfg_ents = tuple(ent for _cfg, ent in _CFG_DEF_RE.findall(cleaned)) if "configuration" in cleaned else ()

    deps: list[tuple[str, str]] = []
    if "use" in cleaned:
        for ref_lib, unit in _USE_REF_RE.findall(cleaned):
            target_lib = library if ref_lib == "work" else ref_lib
            if target_lib not in _BUILTIN_LIBS and unit != "all":
                deps.append((target_lib, unit))
    if "context" in cleaned:
        for ref_lib, ctx in _CTX_REF_RE.findall(cleaned):
            target_lib = library if ref_lib == "work" else ref_lib
            if target_lib not in _BUILTIN_LIBS:
                deps.append((target_lib, ctx))
    if "entity" in cleaned:
        for ref_lib, ent in _ENT_REF_RE.findall(cleaned):
            target_lib = library if ref_lib == "work" else ref_lib
            if target_lib not in _BUILTIN_LIBS:
                deps.append((target_lib, ent))
    for ent in cfg_ents:
        deps.append((library, ent))

    raw_comps: list[str] = []
    if "component" in cleaned:
        raw_comps.extend(_COMP_DECL_RE.findall(cleaned))
    if "map" in cleaned:
        raw_comps.extend(_INST_COMP_RE.findall(cleaned))
    comps = list(dict.fromkeys(raw_comps))
    # Filter VHDL keywords that might appear before generic/port map in unusual formatting
    comps = [c for c in comps if c not in {"entity", "configuration", "component", "work"}]
    tops = _scan_top_entities(cleaned) if entities else ()

    return UnitFile(
        library=library,
        path=path.resolve(),
        entities=entities,
        packages=packages,
        contexts=contexts,
        architectures_of=archs,
        bodies_of=bodies,
        deps=tuple(dict.fromkeys(deps)),
        comp_refs=tuple(comps),
        top_candidates=tops,
    )


def entity_in_file(path: Path) -> str | None:
    """Return the first testbench-like entity (or first entity) in ``path``."""
    if not path.is_file():
        return None
    uf = scan_unit_file(path)
    if uf.top_candidates:
        return uf.top_candidates[0]
    if uf.entities:
        return uf.entities[0]
    return None


@dataclass
class DagResolution:
    top: str
    work_sources: list[str]
    lib_sources: list[tuple[str, str]]  # non-work [(lib_name, abs_path), ...] in topological order
    found: bool


def _select_primary_provider(
    providers: list[UnitFile],
    ws_root: Path,
    prefer: list[str],
    *,
    explicit_file: Path | None = None,
) -> UnitFile:
    if len(providers) == 1:
        return providers[0]
    if explicit_file is not None:
        for uf in providers:
            if uf.path == explicit_file:
                return uf

    def _score(uf: UnitFile) -> tuple[int, int, str]:
        full_posix = uf.path.resolve().as_posix()
        try:
            rel_path = uf.path.resolve().relative_to(ws_root.resolve())
            rel_posix = rel_path.as_posix()
            parts_low = {part.lower() for part in rel_path.parts[:-1]}
        except ValueError:
            rel_posix = full_posix
            parts_low = {part.lower() for part in uf.path.parts[:-1]}
        pref_idx = len(prefer)
        for i, pat in enumerate(prefer):
            if _matches_glob(rel_posix, pat, full_posix=full_posix):
                pref_idx = i
                break
        if parts_low & _SIM_DIR_PARTS:
            sim_rank = 0
        elif parts_low & _SYNTH_DIR_PARTS:
            sim_rank = 2
        else:
            sim_rank = 1
        return (pref_idx, sim_rank, rel_posix)

    return min(providers, key=_score)


def resolve_dag(
    tb_or_path: str,
    *,
    start_cwd: Path | None = None,
    cfg: WorkspaceConfig | None = None,
    extra_excludes: list[str] | None = None,
    extra_sources: list[Path] | None = None,
) -> DagResolution:
    """Resolve ``tb_or_path`` (entity name or ``.vhd`` file path) and its transitive RTL closure."""
    cwd = (start_cwd or Path.cwd()).resolve()
    ws = cfg or load_workspace_config(cwd)

    explicit_file: Path | None = None
    cand_path = Path(tb_or_path)
    if cand_path.suffix.lower() in (".vhd", ".vhdl") or "/" in tb_or_path or "\\" in tb_or_path:
        resolved_cand = cand_path if cand_path.is_absolute() else (cwd / cand_path)
        if resolved_cand.is_file():
            explicit_file = resolved_cand.resolve()

    if explicit_file is not None:
        top_ent = entity_in_file(explicit_file)
        if not top_ent:
            return DagResolution(top=explicit_file.stem, work_sources=[str(explicit_file)], lib_sources=[], found=True)
        top_name = top_ent.lower()
    else:
        top_name = tb_or_path.strip().lower()

    bench_cfg = ws.bench_config(top_name)
    excludes = [*(extra_excludes or []), *(bench_cfg.exclude if bench_cfg else [])]

    extra = [explicit_file] if explicit_file is not None else []
    if explicit_file is not None:
        # Also include sibling .vhd files in the explicit file's directory and ../rtl if present
        sib_dirs = [explicit_file.parent, explicit_file.parent.parent / "rtl"]
        for sd in sib_dirs:
            if sd.is_dir():
                for p in sorted(sd.glob("*.vhd")):
                    if p.is_file():
                        extra.append(p.resolve())
    for p in extra_sources or []:
        if p.is_file():
            extra.append(p.resolve())
    if bench_cfg and bench_cfg.sources:
        for pat in bench_cfg.sources:
            full_pat = str(ws.root / pat) if not os.path.isabs(pat) else pat
            for raw_m in sorted(_glob.glob(full_pat, recursive=True)):
                pm = Path(raw_m).resolve()
                if pm.is_file():
                    extra.append(pm)

    keep_files = {explicit_file} if explicit_file is not None else None
    candidates = _expand_library_files(ws, extra, extra_excludes=excludes, keep_files=keep_files)
    units: list[UnitFile] = []
    for lib_name, path in candidates:
        try:
            units.append(scan_unit_file(path, lib_name))
        except OSError:
            continue

    # Index primary definitions: (lib, unit_name) -> list[UnitFile]
    primary_idx: dict[tuple[str, str], list[UnitFile]] = {}
    # Index secondary definitions (architectures / package bodies): (lib, unit_name) -> list[UnitFile]
    secondary_idx: dict[tuple[str, str], list[UnitFile]] = {}
    entity_any_lib: dict[str, list[UnitFile]] = {}

    for uf in units:
        for name in (*uf.entities, *uf.packages, *uf.contexts):
            primary_idx.setdefault((uf.library, name), []).append(uf)
        for name in uf.entities:
            entity_any_lib.setdefault(name, []).append(uf)
        for ent in uf.architectures_of:
            secondary_idx.setdefault((uf.library, ent), []).append(uf)
        for pkg in uf.bodies_of:
            secondary_idx.setdefault((uf.library, pkg), []).append(uf)

    # Collapse duplicate primary unit definitions (e.g. sim/ behavioural model shadowing rtl/ stub)
    for key_unit, provs in list(primary_idx.items()):
        if len(provs) <= 1:
            continue
        pref_file = explicit_file if key_unit == ("work", top_name) else None
        winner = _select_primary_provider(provs, ws.root, ws.prefer, explicit_file=pref_file)
        primary_idx[key_unit] = [winner]
        lib_u, unit_name = key_unit
        sec_list = secondary_idx.get(key_unit)
        if sec_list:
            loser_paths = {
                u.path
                for u in provs
                if u.path != winner.path and unit_name in (*u.entities, *u.packages)
            }
            if loser_paths:
                secondary_idx[key_unit] = [u for u in sec_list if u.path not in loser_paths]

    # Locate top entity
    roots = list(primary_idx.get(("work", top_name), []))
    if explicit_file is not None:
        roots = [uf for uf in units if uf.path == explicit_file] or roots
    if not roots:
        return DagResolution(top=top_name, work_sources=[], lib_sources=[], found=False)

    # 1. Reachability closure (both primary and secondary units needed for elaboration)
    needed: dict[tuple[str, Path], UnitFile] = {}
    queue: list[UnitFile] = []

    def enqueue(uf: UnitFile) -> None:
        key = (uf.library, uf.path)
        if key not in needed:
            needed[key] = uf
            queue.append(uf)

    for r in roots:
        enqueue(r)
        for sec in secondary_idx.get((r.library, top_name), []):
            enqueue(sec)

    while queue:
        cur = queue.pop(0)
        # Ensure architectures and package bodies of included primary units are pulled in
        for ent in cur.entities:
            for sec in secondary_idx.get((cur.library, ent), []):
                enqueue(sec)
        for pkg in cur.packages:
            for sec in secondary_idx.get((cur.library, pkg), []):
                enqueue(sec)
        # Follow explicit use/entity/context dependencies
        for dep_lib, dep_unit in cur.deps:
            for target in primary_idx.get((dep_lib, dep_unit), []):
                enqueue(target)
            for sec in secondary_idx.get((dep_lib, dep_unit), []):
                enqueue(sec)
        # Follow VHDL-93 component instantiations (same library first, else work)
        for comp in cur.comp_refs:
            targets = primary_idx.get((cur.library, comp)) or primary_idx.get(("work", comp)) or []
            for target in targets:
                enqueue(target)
            for sec in secondary_idx.get((cur.library, comp), []) or secondary_idx.get(("work", comp), []):
                enqueue(sec)

    # 2. Compile-time dependency graph over ``needed`` files for topological sort
    # File U must be compiled AFTER file D if:
    # - U uses/instantiates a primary unit defined in D (and D != U)
    # - U defines an architecture of E or package body of P whose primary is in D (and D != U)
    # - U instantiates entity/component E whose entity is in D (compile order: entity D before U;
    #   for direct entity instantiation, GHDL/NVC/Questa require entity E analysed before U!)
    nodes = list(needed.keys())
    deps_of: dict[tuple[str, Path], set[tuple[str, Path]]] = {k: set() for k in nodes}

    for key, uf in needed.items():
        # Secondary unit depends on its primary unit's file (skip when defined in same file)
        for ent in uf.architectures_of:
            if ent in uf.entities:
                continue
            for prim in primary_idx.get((uf.library, ent), []):
                pk = (prim.library, prim.path)
                if pk in needed and pk != key:
                    deps_of[key].add(pk)
        for pkg in uf.bodies_of:
            if pkg in uf.packages:
                continue
            for prim in primary_idx.get((uf.library, pkg), []):
                pk = (prim.library, prim.path)
                if pk in needed and pk != key:
                    deps_of[key].add(pk)
        # Explicit use/context/entity references depend on primary definition file
        for dep_lib, dep_unit in uf.deps:
            for prim in primary_idx.get((dep_lib, dep_unit), []):
                pk = (prim.library, prim.path)
                if pk in needed and pk != key:
                    deps_of[key].add(pk)
        # Component references: compile component's entity before consumer so configurations/elab succeed cleanly
        for comp in uf.comp_refs:
            targets = primary_idx.get((uf.library, comp)) or primary_idx.get(("work", comp)) or []
            for prim in targets:
                pk = (prim.library, prim.path)
                if pk in needed and pk != key:
                    deps_of[key].add(pk)

    # Kahn's algorithm with deterministic tie-breaking (non-work libs first, packages first, then path)
    def _sort_rank(k: tuple[str, Path]) -> tuple[int, int, str]:
        u = needed[k]
        lib_rank = 0 if u.library != "work" else 1
        kind_rank = 0 if (u.packages or u.contexts) and not u.entities else (1 if u.entities and k[1] not in {r.path for r in roots} else 2)
        return (lib_rank, kind_rank, u.path.as_posix())

    in_deg = {k: len(deps_of[k]) for k in nodes}
    rev_deps: dict[tuple[str, Path], list[tuple[str, Path]]] = {k: [] for k in nodes}
    for k, ds in deps_of.items():
        for d in ds:
            rev_deps[d].append(k)

    ready = sorted([k for k, deg in in_deg.items() if deg == 0], key=_sort_rank)
    sorted_keys: list[tuple[str, Path]] = []
    while ready:
        cur_k = ready.pop(0)
        sorted_keys.append(cur_k)
        for nxt in rev_deps[cur_k]:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=_sort_rank)

    # Cycle fallback (e.g., mutual component declarations): append remaining deterministically
    if len(sorted_keys) < len(nodes):
        seen_set = set(sorted_keys)
        for rem in sorted([k for k in nodes if k not in seen_set], key=_sort_rank):
            sorted_keys.append(rem)

    work_srcs = [str(p) for lib, p in sorted_keys if lib == "work"]
    other_libs = [(lib, str(p)) for lib, p in sorted_keys if lib != "work"]
    return DagResolution(top=top_name, work_sources=work_srcs, lib_sources=other_libs, found=True)


def discover_benches(
    pattern: str = "*",
    *,
    start_cwd: Path | None = None,
    cfg: WorkspaceConfig | None = None,
) -> list[tuple[str, Path]]:
    """Discover testbench entities (``tb_*`` / ``*_tb`` without ports) matching ``pattern``."""
    cwd = (start_cwd or Path.cwd()).resolve()
    ws = cfg or load_workspace_config(cwd)
    candidates = _expand_library_files(ws)
    found: dict[str, Path] = {}
    pat_low = pattern.lower()
    for lib_name, path in candidates:
        if lib_name != "work":
            continue
        try:
            uf = scan_unit_file(path, lib_name)
        except OSError:
            continue
        for ent in uf.top_candidates:
            if not (ent.startswith("tb_") or ent.endswith("_tb")) and pat_low in ("*", "tb_*"):
                continue
            if fnmatch.fnmatchcase(ent.lower(), pat_low):
                found.setdefault(ent, path)
    return sorted(found.items(), key=lambda item: item[0])
