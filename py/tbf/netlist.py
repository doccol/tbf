"""Post-synthesis netlist generation, source swap, and bloat linting.

``ghdl --synth --std=08 --out=vhdl`` is the portable backend. Quartus
MAX 10 gate-level netlists are optional and capability-gated. The FPGA
library side stays pure VHDL-2008 plus Python; vendor tools are detected
at run time and never required to import this module.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from tbf._common import move_aside, repo_root

__all__ = [
    "DEFAULT_BLOAT_LIMIT",
    "BloatReport",
    "NetlistError",
    "NetlistReport",
    "apply_netlist",
    "classify_sources",
    "find_ghdl",
    "find_quartus_tools",
    "ghdl_synth_available",
    "lint_bloat",
    "parse_entity_generics",
    "parse_entity_name",
    "parse_entity_ports",
    "collapse_virtual_io_pads",
    "quartus_available",
    "quartus_sim_supported",
    "QUARTUS_GHDL_UNSUPPORTED",
    "strip_signal_inits",
    "swap_sources",
]

DEFAULT_BLOAT_LIMIT = 50_000
_UNIT_RE = re.compile(
    r"^\s*entity\s+(\w+)\s+is\b|^\s*architecture\s+(\w+)\s+of\s+(\w+)\s+is\b",
    re.IGNORECASE,
)
_ENTITY_RE = re.compile(r"^\s*entity\s+(\w+)\s+is\b", re.IGNORECASE | re.MULTILINE)
_GENERIC_BLOCK_RE = re.compile(
    r"^\s*entity\s+(\w+)\s+is\b(.*?)^\s*end\s+(?:entity\s+)?\1\s*;",
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)
_GENERIC_NAME_RE = re.compile(
    r"(?i)(?:^|;)\s*(?:constant\s+)?([A-Za-z_][\w]*)\s*(?::|is\s)",
)
_GENERIC_CLAUSE_RE = re.compile(
    r"(?is)\bgeneric\s*\((.*)\)\s*;\s*port\s*\(",
)
_PORT_CLAUSE_RE = re.compile(r"(?is)\bport\s*\(")

# Bump this when the Quartus project recipe changes (virtual pins, ...).
# It is part of the netlist cache key so old I/O-padded .vho files are not reused.
_QUARTUS_RECIPE = "vpin2"
# GHDL --synth often keeps signal initialisers (sometimes on a renamed
# register such as n10). Bump this when the post-process changes.
_GHDL_RECIPE = "strip1"


_SIGNAL_INIT_RE = re.compile(
    r"(?im)^(\s*signal\s+[^\n;]+?)\s*:=\s*[^;]+;"
)


def strip_signal_inits(text: str) -> str:
    """Drop VHDL signal initialisers so the netlist models FPGA power-up.

    ``ghdl --synth`` often keeps ``signal r : std_logic := '1'``, which
    hides the classic RTL-vs-synth reset-value mismatch. Real FPGA
    synthesis does not load those initialisers. Constants are left alone.
    """
    return _SIGNAL_INIT_RE.sub(r"\1;", text)


class NetlistError(RuntimeError):
    """Synthesis, cache, or capability failure. Not a TBF test FAIL."""


@dataclass
class BloatHit:
    entity: str
    lines: int


@dataclass
class BloatReport:
    entities: dict[str, int] = field(default_factory=dict)
    limit: int = DEFAULT_BLOAT_LIMIT
    hits: list[BloatHit] = field(default_factory=list)
    total_lines: int = 0

    def flagged(self) -> bool:
        return bool(self.hits)

    def to_dict(self) -> dict:
        return {
            "entities": dict(self.entities),
            "limit": self.limit,
            "hits": [{"entity": hit.entity, "lines": hit.lines} for hit in self.hits],
            "total_lines": self.total_lines,
            "flagged": self.flagged(),
        }

    def compact_line(self) -> str:
        parts = [f"{name}={count}" for name, count in self.entities.items()]
        body = " ".join(parts) if parts else "empty"
        if self.flagged():
            worst = ", ".join(f"{hit.entity}={hit.lines}" for hit in self.hits)
            return f"bloat=WARN limit={self.limit} {worst} ({body})"
        return f"bloat=ok limit={self.limit} {body}"


@dataclass
class NetlistReport:
    backend: str
    entity: str
    netlist: Path
    cache: str
    sources: list[str]
    bloat: BloatReport
    tool_version: str = ""
    key: str = ""
    replaced: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "backend": self.backend,
            "entity": self.entity,
            "netlist": str(self.netlist),
            "cache": self.cache,
            "sources": list(self.sources),
            "replaced": list(self.replaced),
            "tool_version": self.tool_version,
            "key": self.key,
            "bloat": self.bloat.to_dict(),
        }


def find_ghdl() -> str | None:
    """Return a GHDL binary path, honouring ``$GHDL``, PATH, then ``~/.local/bin``."""
    env = os.environ.get("GHDL")
    if env:
        path = Path(env)
        if path.is_file():
            return str(path)
        found = shutil.which(env)
        if found:
            return found
    found = shutil.which("ghdl")
    if found:
        return found
    for cand in (Path.home() / ".local" / "bin" / "ghdl", Path("/usr/local/bin/ghdl")):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def ghdl_synth_available() -> bool:
    binary = find_ghdl()
    if not binary:
        return False
    try:
        proc = subprocess.run(
            [binary, "help", "synth"],
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    blob = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode == 0 and "synth" in blob.lower()


_QUARTUS_TOOL_NAMES = (
    "quartus_syn",
    "quartus_map",
    "quartus_eda",
    "quartus_fit",
    "quartus_sta",
    "quartus_sh",
)

_QUARTUS_ROOT_CANDIDATES = (
    Path(r"C:\intelFPGA_lite\25.1std\quartus"),
    Path(r"C:\intelFPGA_lite\24.1std\quartus"),
)


def quartus_roots() -> list[Path]:
    """Install prefixes that may contain bin64/quartus_*.exe."""
    found: list[Path] = []
    env = os.environ.get("QUARTUS_ROOTDIR")
    if env:
        found.append(Path(env))
    for cand in _QUARTUS_ROOT_CANDIDATES:
        if cand not in found:
            found.append(cand)
    return [path for path in found if path.is_dir()]


def find_quartus_tools() -> dict[str, str]:
    """Locate Quartus executables, honouring env and QUARTUS_ROOTDIR.

    Tools are often installed but not on PATH; set QUARTUS_ROOTDIR or put
    the Quartus bin directory on PATH.
    """
    found: dict[str, str] = {}
    exe = ".exe" if os.name == "nt" else ""
    for name in _QUARTUS_TOOL_NAMES:
        env = os.environ.get(name.upper())
        if env and Path(env).is_file():
            found[name] = env
            continue
        which = shutil.which(name) or shutil.which(name + exe)
        if which:
            found[name] = which
    if "quartus_eda" in found and ("quartus_map" in found or "quartus_syn" in found):
        # Still keep looking for fit/sta, but return what we have.
        pass
    for root in quartus_roots():
        for sub in ("bin64", "bin"):
            folder = root / sub
            if not folder.is_dir():
                continue
            for name in _QUARTUS_TOOL_NAMES:
                if name in found:
                    continue
                cand = folder / f"{name}{exe}"
                if cand.is_file():
                    found[name] = str(cand)
    return found


def quartus_available() -> bool:
    tools = find_quartus_tools()
    has_map = "quartus_syn" in tools or "quartus_map" in tools
    return has_map and "quartus_eda" in tools


QUARTUS_SIMS = ("nvc", "fork", "questa")

QUARTUS_GHDL_UNSUPPORTED = (
    "tbf: --netlist quartus cannot be simulated with GHDL: "
    "GHDL rejects Intel MAX 10 vendor models in fiftyfivenm_atoms.vhd "
    "(error: first declaration must be the VITAL attribute specification; "
    "the Intel file declares signals before the VITAL_Level0 attribute). "
    "Use --sim nvc, fork, or questa."
)


def quartus_sim_supported(sim_name: str) -> bool:
    """True when tbf can compile MAX 10 vendor models for this simulator.

    GHDL 6 (and 5.1) rejects ``fiftyfivenm_atoms.vhd`` because Intel puts
    signal declarations before the architecture ``VITAL_Level0``
    attribute. ``-frelaxed`` and ``-fsynopsys`` do not disable that check.
    NVC, fork NVC, and Questa accept the same file.
    """
    return (sim_name or "").strip().lower() in QUARTUS_SIMS


def quartus_sim_lib_dir() -> Path | None:
    """``eda/sim_lib`` next to the Quartus binaries, if present."""
    tools = find_quartus_tools()
    env = os.environ.get("TBF_QUARTUS_SIMLIB")
    if env and Path(env).is_dir():
        return Path(env)
    for exe in tools.values():
        # <root>/bin64/quartus_eda.exe -> <root>/eda/sim_lib
        root = Path(exe).resolve().parent.parent
        cand = root / "eda" / "sim_lib"
        if cand.is_dir():
            return cand
    for root in quartus_roots():
        cand = root / "eda" / "sim_lib"
        if cand.is_dir():
            return cand
    return None


def default_quartus_family() -> str:
    return os.environ.get("TBF_QUARTUS_FAMILY") or "MAX 10"


def default_quartus_device() -> str:
    return os.environ.get("TBF_QUARTUS_DEVICE") or "10M50DAF484C7G"


def _is_package(path: str | Path) -> bool:
    return Path(path).name.lower().endswith("_pkg.vhd") or Path(path).name.lower().endswith(
        "_pkg.vhdl"
    )


def _is_bench(path: str | Path, tb: str | None) -> bool:
    p = Path(path)
    name = p.name.lower()
    if tb:
        stem = tb.lower()
        if name in {f"{stem}.vhd", f"{stem}.vhdl"}:
            return True
    if name.startswith("tb_"):
        return True
    parts = [part.lower() for part in p.parts]
    if len(parts) >= 2 and parts[-2] in {"tb", "sim", "examples"}:
        return True
    return False


def classify_sources(sources: list[str], tb: str | None = None) -> dict[str, list[str]]:
    """Split a tbf source list into packages, DUT RTL, and testbench files."""
    packages: list[str] = []
    dut: list[str] = []
    bench: list[str] = []
    for item in sources:
        if _is_bench(item, tb):
            bench.append(item)
        elif _is_package(item):
            packages.append(item)
        else:
            dut.append(item)
    return {"packages": packages, "dut": dut, "bench": bench}


def parse_entity_name(path: str | Path) -> str | None:
    """Return the first entity name in ``path``, or None."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = _ENTITY_RE.search(text)
    return match.group(1) if match else None


def parse_entity_generics(path: str | Path, entity: str | None = None) -> list[str]:
    """Generic names declared on ``entity`` (first entity if omitted)."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    chosen = entity
    if chosen is None:
        match = _ENTITY_RE.search(text)
        if not match:
            return []
        chosen = match.group(1)
    block = None
    for match in _GENERIC_BLOCK_RE.finditer(text):
        if match.group(1).lower() == chosen.lower():
            block = match.group(2)
            break
    if not block:
        return []
    clause = _GENERIC_CLAUSE_RE.search(block)
    if not clause:
        return []
    body = clause.group(1)
    # Strip comments first so a prelude comment does not hide the next generic.
    cleaned: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.split("--", 1)[0].strip()
        if line:
            cleaned.append(line)
    names: list[str] = []
    for raw in " ".join(cleaned).split(";"):
        line = raw.strip()
        if not line:
            continue
        name_match = re.match(r"(?i)(?:constant\s+)?([A-Za-z_][\w]*)\s*:", line)
        if name_match:
            names.append(name_match.group(1))
    return names


def _paren_body(text: str, open_index: int) -> str | None:
    """Return the text inside the parenthesis that starts at ``open_index``."""
    if open_index < 0 or open_index >= len(text) or text[open_index] != "(":
        return None
    depth = 0
    for index in range(open_index, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[open_index + 1 : index]
    return None


def parse_entity_ports(path: str | Path, entity: str | None = None) -> list[str]:
    """Port names declared on ``entity`` (first entity if omitted)."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    chosen = entity
    if chosen is None:
        match = _ENTITY_RE.search(text)
        if not match:
            return []
        chosen = match.group(1)
    block = None
    for match in _GENERIC_BLOCK_RE.finditer(text):
        if match.group(1).lower() == chosen.lower():
            block = match.group(2)
            break
    if not block:
        return []
    clause = _PORT_CLAUSE_RE.search(block)
    if not clause:
        return []
    body = _paren_body(block, clause.end() - 1)
    if body is None:
        return []
    cleaned: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.split("--", 1)[0].strip()
        if line:
            cleaned.append(line)
    names: list[str] = []
    for raw in " ".join(cleaned).split(";"):
        line = raw.strip()
        if not line:
            continue
        name_match = re.match(r"(?i)([A-Za-z_][\w]*)\s*:", line)
        if name_match:
            names.append(name_match.group(1))
    return names


def infer_entity(classified: dict[str, list[str]], explicit: str | None = None) -> str:
    if explicit:
        return explicit
    dut = classified.get("dut") or []
    if not dut:
        raise NetlistError("tbf: --netlist needs a DUT VHDL file (no RTL sources to synthesise)")
    name = parse_entity_name(dut[-1])
    if not name:
        raise NetlistError(f"tbf: no entity declaration in {dut[-1]}")
    return name


def lint_bloat(path: str | Path, limit: int | None = None) -> BloatReport:
    """Count lines per synthesised entity and flag units over ``limit``.

    Units are split on top-level ``entity`` / ``architecture`` declarations.
    Architecture lines are attributed to the entity they implement. A limit
    of 0 or less disables flagging but still reports counts.
    """
    cap = DEFAULT_BLOAT_LIMIT if limit is None else int(limit)
    text_path = Path(path)
    try:
        lines = text_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        raise NetlistError(f"tbf: cannot read netlist {text_path}: {exc}") from exc
    starts: list[tuple[int, str | None]] = []
    for index, line in enumerate(lines):
        match = _UNIT_RE.match(line)
        if not match:
            continue
        entity = match.group(1) or match.group(3)
        starts.append((index, entity))
    starts.append((len(lines), None))
    counts: dict[str, int] = {}
    for (begin, entity), (end, _) in zip(starts, starts[1:]):
        if not entity:
            continue
        counts[entity] = counts.get(entity, 0) + (end - begin)
    hits = [
        BloatHit(entity=name, lines=count)
        for name, count in counts.items()
        if cap > 0 and count >= cap
    ]
    hits.sort(key=lambda hit: hit.lines, reverse=True)
    return BloatReport(entities=counts, limit=cap, hits=hits, total_lines=len(lines))


def swap_sources(
    sources: list[str],
    netlist: str | Path,
    *,
    tb: str | None = None,
) -> tuple[list[str], list[str]]:
    """Replace DUT RTL files with ``netlist``, keeping packages and the bench.

    Returns ``(new_sources, replaced_dut_paths)``.
    """
    classified = classify_sources(sources, tb)
    replaced = list(classified["dut"])
    net = str(Path(netlist).resolve())
    new = list(classified["packages"]) + [net] + list(classified["bench"])
    return new, replaced


def _ghdl_version(binary: str) -> str:
    try:
        proc = subprocess.run(
            [binary, "--version"],
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    line = (proc.stdout or proc.stderr or "").splitlines()
    return line[0].strip() if line else ""


def _cache_key(
    backend: str,
    entity: str,
    synth_sources: list[str],
    generics: dict[str, str],
    tool_version: str,
) -> str:
    h = hashlib.sha256()
    h.update(backend.encode("utf-8"))
    h.update(b"\0")
    h.update(entity.encode("utf-8"))
    h.update(b"\0")
    h.update(tool_version.encode("utf-8"))
    h.update(b"\0")
    for name in sorted(generics):
        h.update(name.encode("utf-8"))
        h.update(b"=")
        h.update(str(generics[name]).encode("utf-8"))
        h.update(b"\0")
    for src in synth_sources:
        path = Path(src)
        h.update(str(path.resolve()).encode("utf-8"))
        h.update(b"\0")
        try:
            h.update(path.read_bytes())
        except OSError:
            h.update(b"<missing>")
        h.update(b"\0")
    return h.hexdigest()


def _cache_root(explicit: Path | None = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    env = os.environ.get("TBF_NETLIST_CACHE")
    if env:
        return Path(env)
    return repo_root() / "build" / "tbf-netlist-cache"


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _filter_dut_generics(
    generics: dict[str, str] | None,
    dut_files: list[str],
    entity: str,
) -> dict[str, str]:
    if not generics:
        return {}
    declared: set[str] = set()
    for src in dut_files:
        for name in parse_entity_generics(src, entity):
            declared.add(name)
        # Also accept generics declared on the entity in this file under any name.
        for name in parse_entity_generics(src, None):
            if parse_entity_name(src) and parse_entity_name(src).lower() == entity.lower():
                declared.add(name)
    if not declared:
        return {}
    return {name: value for name, value in generics.items() if name in declared}


def synth_ghdl(
    entity: str,
    synth_sources: list[str],
    generics: dict[str, str],
    cache_dir: Path,
    *,
    timeout: int = 300,
) -> tuple[Path, str, str]:
    """Synthesise ``entity`` and return ``(netlist, cache_state, version)``."""
    binary = find_ghdl()
    if not binary:
        raise NetlistError(
            "tbf: --netlist ghdl needs a GHDL binary (install GHDL or set $GHDL)"
        )
    if not ghdl_synth_available():
        raise NetlistError(
            f"tbf: {binary} does not support `ghdl --synth` (need a GHDL with the synth command)"
        )
    version = _ghdl_version(binary)
    key = _cache_key(f"ghdl:{_GHDL_RECIPE}", entity, synth_sources, generics, version)
    dest = cache_dir / key[:16]
    netlist = dest / f"{entity}_synth.vhd"
    marker = dest / ".ok"
    meta = dest / "meta.json"
    if netlist.is_file() and marker.is_file():
        # Self-heal caches written before strip, or raw GHDL output that
        # was copied in with a .ok marker still present.
        raw = netlist.read_text(encoding="utf-8", errors="replace")
        stripped = strip_signal_inits(raw)
        if stripped != raw:
            _write_text_atomic(netlist, stripped)
        return netlist, "hit", version
    dest.mkdir(parents=True, exist_ok=True)
    if netlist.is_file():
        move_aside(netlist)
    if marker.is_file():
        move_aside(marker)
    work = Path(tempfile.mkdtemp(prefix="tbf-ghdl-synth-", dir=str(dest)))
    cmd = [binary, "--synth", "--std=08", "--out=vhdl"]
    for src in synth_sources:
        cmd.append(str(Path(src).resolve()))
    for name, value in generics.items():
        cmd.append(f"-g{name}={value}")
    cmd.extend(["-e", entity])
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(work),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise NetlistError(
            f"tbf: ghdl --synth {entity} timed out after {timeout}s"
        ) from exc
    except OSError as exc:
        raise NetlistError(f"tbf: could not run ghdl --synth: {exc}") from exc
    # Default GHDL prints the VHDL netlist on stdout. stderr holds errors.
    if proc.returncode != 0:
        # Older GHDL may reject --out=vhdl; retry once without it.
        if "--out=vhdl" in cmd and "unknown command option" in (proc.stderr or ""):
            cmd = [part for part in cmd if part != "--out=vhdl"]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(work),
                    text=True,
                    capture_output=True,
                    timeout=timeout,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise NetlistError(f"tbf: ghdl --synth failed: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
            raise NetlistError(f"tbf: ghdl --synth {entity} failed: {detail}")
    vhdl = proc.stdout or ""
    if "entity" not in vhdl.lower():
        raise NetlistError(
            f"tbf: ghdl --synth {entity} produced no VHDL entity (stdout empty or not a netlist)"
        )
    vhdl = strip_signal_inits(vhdl)
    _write_text_atomic(netlist, vhdl)
    _write_text_atomic(
        meta,
        json.dumps(
            {
                "backend": "ghdl",
                "entity": entity,
                "key": key,
                "tool_version": version,
                "sources": [str(Path(src).resolve()) for src in synth_sources],
                "generics": generics,
                "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            },
            indent=2,
        )
        + "\n",
    )
    marker.write_text("ok\n", encoding="utf-8")
    return netlist, "miss", version


DEFAULT_QUARTUS_CLK_NS = 20.0

# VHDL simulation models needed to compile a MAX 10 .vho.
_QUARTUS_VENDOR_LIBS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("altera", ("altera_primitives_components.vhd", "altera_primitives.vhd")),
    # atoms first: fiftyfivenm_components.vhd does use work.fiftyfivenm_atom_pack.all
    ("fiftyfivenm", ("fiftyfivenm_atoms.vhd", "fiftyfivenm_components.vhd")),
)


_IO_PAD_RE = re.compile(
    r"(?is)"
    r"(?P<label>\\[^\n]+?\\|\w+)\s*:\s*fiftyfivenm_io_(?P<kind>ibuf|obuf)\b"
    r".*?"
    r"PORT\s+MAP\s*\((?P<body>.*?)\);"
)


def _port_map_bindings(body: str) -> dict[str, str]:
    bindings: dict[str, str] = {}
    for raw in body.split(","):
        if "=>" not in raw:
            continue
        formal, actual = raw.split("=>", 1)
        bindings[formal.strip()] = actual.strip()
    return bindings


def collapse_virtual_io_pads(vhdl: str) -> str:
    """Replace fiftyfivenm I/O buffer instances with direct assignments.

    Quartus still emits ``fiftyfivenm_io_ibuf`` / ``fiftyfivenm_io_obuf``
    for VIRTUAL_PIN ports. Those models do not pass the signal in NVC
    (or GHDL): ``tb_tbf_timer --netlist quartus`` timed out waiting for
    a Wishbone ack at 695 ns. A functional sim of a virtual-pin netlist
    does not need the pads, so collapse each one to ``o <= i``.
    """

    def repl(match: re.Match[str]) -> str:
        ports = _port_map_bindings(match.group("body"))
        data_in = ports.get("i")
        data_out = ports.get("o")
        if not data_in or not data_out:
            return match.group(0)
        label = match.group("label")
        kind = match.group("kind")
        return (
            f"-- tbf: collapsed fiftyfivenm_io_{kind} {label}\n"
            f"{data_out} <= {data_in};"
        )

    return _IO_PAD_RE.sub(repl, vhdl)


def write_quartus_project(
    dest: Path,
    *,
    entity: str,
    sources: list[str],
    generics: dict[str, str],
    family: str,
    device: str,
    period_ns: float = DEFAULT_QUARTUS_CLK_NS,
    clock_port: str | None = "i_Clk",
) -> Path:
    """Write a VHDL-2008 MAX 10 project (qpf/qsf/sdc) under ``dest``.

    Physical synthesis is forced OFF (Quartus 25.1std KDB 355940). Every
    top-level port is a VIRTUAL_PIN so the .vho has no device I/O pads.
    """
    dest.mkdir(parents=True, exist_ok=True)
    qpf = dest / f"{entity}.qpf"
    qsf = dest / f"{entity}.qsf"
    sdc = dest / f"{entity}.sdc"
    jobs = os.environ.get("TBF_QUARTUS_JOBS") or "ALL"
    lines = [
        f'set_global_assignment -name FAMILY "{family}"',
        f"set_global_assignment -name DEVICE {device}",
        f"set_global_assignment -name TOP_LEVEL_ENTITY {entity}",
        "set_global_assignment -name VHDL_INPUT_VERSION VHDL_2008",
        "set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files",
        f"set_global_assignment -name NUM_PARALLEL_PROCESSORS {jobs}",
        "set_global_assignment -name PHYSICAL_SYNTHESIS_COMBO_LOGIC OFF",
        "set_global_assignment -name PHYSICAL_SYNTHESIS_REGISTER_DUPLICATION OFF",
        "set_global_assignment -name PHYSICAL_SYNTHESIS_REGISTER_RETIMING OFF",
        'set_global_assignment -name EDA_SIMULATION_TOOL "QuestaSim (VHDL)"',
        "set_global_assignment -name EDA_OUTPUT_DATA_FORMAT VHDL -section_id eda_simulation",
        "set_global_assignment -name EDA_GENERATE_FUNCTIONAL_NETLIST ON -section_id eda_simulation",
    ]
    for src in sources:
        posix = Path(src).resolve().as_posix()
        lines.append(f'set_global_assignment -name VHDL_FILE "{posix}"')
    for name, value in generics.items():
        lines.append(f"set_parameter -name {name} {value}")
    # Submodule netlists must not get device I/O pads. A top-level compile
    # of timer_ctrl for 10M50DAF484C7G inserted fiftyfivenm_io_ibuf on
    # i_Clk and fiftyfivenm_io_obuf on o_Ack; fork NVC then timed out
    # waiting for a Wishbone ack (reset_defaults @695 ns).
    ports: list[str] = []
    for src in sources:
        found = parse_entity_name(src)
        if found and found.lower() == entity.lower():
            ports = parse_entity_ports(src, entity)
            if ports:
                break
    if ports:
        for port in ports:
            lines.append(f"set_instance_assignment -name VIRTUAL_PIN ON -to {port}")
    else:
        lines.append("set_instance_assignment -name VIRTUAL_PIN ON -to *")
    if clock_port:
        lines.append(f"set_global_assignment -name SDC_FILE {entity}.sdc")
        sdc.write_text(
            f"create_clock -name {clock_port} -period {period_ns:.3f} "
            f"[get_ports {{{clock_port}}}]\n",
            encoding="ascii",
        )
    qsf.write_text("\n".join(lines) + "\n", encoding="ascii")
    qpf.write_text(f'PROJECT_REVISION = "{entity}"\n', encoding="ascii")
    return qsf


def _run_quartus_tool(argv: list[str], cwd: Path, timeout: int, log_name: str) -> None:
    log = cwd / log_name
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise NetlistError(
            f"tbf: {Path(argv[0]).name} timed out after {timeout}s"
        ) from exc
    except OSError as exc:
        raise NetlistError(f"tbf: could not run {argv[0]}: {exc}") from exc
    blob = (proc.stdout or "") + (proc.stderr or "")
    log.write_text(blob, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = "\n".join(blob.strip().splitlines()[-20:]) or f"exit {proc.returncode}"
        raise NetlistError(f"tbf: {Path(argv[0]).name} failed: {tail}")


def _quartus_version(tools: dict[str, str]) -> str:
    exe = tools.get("quartus_sh") or tools.get("quartus_map") or tools.get("quartus_syn")
    if not exe:
        return "Quartus"
    try:
        proc = subprocess.run(
            [exe, "-v"],
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "Quartus"
    for line in (proc.stdout or proc.stderr or "").splitlines():
        if "Version" in line:
            return line.strip()
    return "Quartus"


def synth_quartus(
    entity: str,
    synth_sources: list[str],
    generics: dict[str, str],
    cache_dir: Path,
    *,
    timeout: int = 600,
    timing: bool = False,
) -> tuple[Path, str, str]:
    """MAX 10 post-synthesis VHDL netlist via quartus_map + quartus_eda.

    Quartus 25.1std Lite emits a functional ``.vho`` for MAX 10 even when
    timing EDA is requested (warning 10905: SDF is not supported for this
    device). When an ``.sdo`` is produced it is copied next to the netlist.
    """
    if not quartus_available():
        raise NetlistError(
            "tbf: --netlist quartus needs quartus_map or quartus_syn, and quartus_eda "
            "(Quartus Lite on the Windows build machine; optional and capability-gated)"
        )
    tools = find_quartus_tools()
    version = _quartus_version(tools)
    family = default_quartus_family()
    device = default_quartus_device()
    mode = "timing" if timing else "functional"
    key = _cache_key(
        f"quartus:{mode}:{family}:{device}:{_QUARTUS_RECIPE}",
        entity,
        synth_sources,
        generics,
        version,
    )
    dest = cache_dir / key[:16]
    netlist = dest / f"{entity}_synth.vho"
    sdf = dest / f"{entity}_synth.sdo"
    marker = dest / ".ok"
    if netlist.is_file() and marker.is_file():
        return netlist, "hit", version
    dest.mkdir(parents=True, exist_ok=True)
    if netlist.is_file():
        move_aside(netlist)
    if marker.is_file():
        move_aside(marker)
    proj = dest / "quartus"
    if proj.exists():
        # Leave previous project files in place; write over the settings.
        pass
    write_quartus_project(
        proj,
        entity=entity,
        sources=synth_sources,
        generics=generics,
        family=family,
        device=device,
    )
    mapper = tools.get("quartus_map") or tools.get("quartus_syn")
    eda = tools["quartus_eda"]
    _run_quartus_tool([mapper, entity], proj, timeout, "map.log")
    if timing:
        if "quartus_fit" not in tools or "quartus_sta" not in tools:
            raise NetlistError(
                "tbf: --netlist quartus timing mode needs quartus_fit and quartus_sta"
            )
        _run_quartus_tool([tools["quartus_fit"], entity], proj, timeout, "fit.log")
        _run_quartus_tool(
            [tools["quartus_sta"], entity, "--do_report_timing"],
            proj,
            timeout,
            "sta.log",
        )
        eda_dir = proj / "sim_timing"
        eda_cmd = [
            eda,
            entity,
            "--simulation",
            "--tool=questasim",
            "--format=vhdl",
            "--functional=off",
            f"--output_directory={eda_dir.name}",
        ]
    else:
        eda_dir = proj / "sim_func"
        eda_cmd = [
            eda,
            entity,
            "--simulation",
            "--tool=questasim",
            "--format=vhdl",
            "--functional=on",
            f"--output_directory={eda_dir.name}",
        ]
    _run_quartus_tool(eda_cmd, proj, timeout, "eda.log")
    produced = list(eda_dir.glob(f"{entity}.vho")) + list(eda_dir.glob("*.vho"))
    if not produced:
        raise NetlistError(
            f"tbf: quartus_eda produced no .vho under {eda_dir}"
        )
    vho_text = produced[0].read_text(encoding="utf-8", errors="replace")
    vho_text = collapse_virtual_io_pads(vho_text)
    _write_text_atomic(netlist, vho_text)
    sdo_files = list(eda_dir.glob(f"{entity}.sdo")) + list(eda_dir.glob("*.sdo"))
    if sdo_files:
        _write_text_atomic(sdf, sdo_files[0].read_text(encoding="utf-8", errors="replace"))
    _write_text_atomic(
        dest / "meta.json",
        json.dumps(
            {
                "backend": "quartus",
                "mode": mode,
                "entity": entity,
                "key": key,
                "tool_version": version,
                "family": family,
                "device": device,
                "sdf": str(sdf) if sdf.is_file() else None,
                "sources": [str(Path(src).resolve()) for src in synth_sources],
                "generics": generics,
                "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            },
            indent=2,
        )
        + "\n",
    )
    marker.write_text("ok\n", encoding="utf-8")
    return netlist, "miss", version


def quartus_vendor_compile_cmds(
    sim_name: str,
    binary: str,
    workdir: Path | str,
    *,
    sim_lib: Path | None = None,
) -> list[list[str]]:
    """Commands that compile Altera/MAX 10 vendor VHDL into named libraries."""
    libdir = sim_lib or quartus_sim_lib_dir()
    if libdir is None:
        raise NetlistError(
            "tbf: --netlist quartus simulation needs quartus/eda/sim_lib "
            "(set TBF_QUARTUS_SIMLIB or install Quartus)"
        )
    cmds: list[list[str]] = []
    if sim_name == "questa":
        # vlib/vmap/vcom are resolved by the caller via the Questa adapter;
        # we only return the VHDL analyse steps with placeholders replaced
        # in _work_commands.
        for lib, files in _QUARTUS_VENDOR_LIBS:
            cmds.append(["__vlib__", lib])
            cmds.append(["__vmap__", lib, lib])
            for name in files:
                src = libdir / name
                if not src.is_file():
                    raise NetlistError(f"tbf: missing vendor model {src}")
                cmds.append(["__vcom__", "-93", "-work", lib, str(src)])
        return cmds
    if sim_name in ("nvc", "fork"):
        # Same --std as the 2008 testbench and tbf library. NVC will not
        # elaborate a mix of 1993- and 2008-analysed units (STD.STANDARD).
        for lib, files in _QUARTUS_VENDOR_LIBS:
            for name in files:
                src = libdir / name
                if not src.is_file():
                    raise NetlistError(f"tbf: missing vendor model {src}")
                # --relaxed is an analysis option and must come after -a.
                # A global --relaxed is a fatal "unrecognised global option"
                # on both stock and fork NVC (seen on Windows with 67023c9dc).
                cmds.append(
                    [
                        binary,
                        "--std=2008",
                        f"--work={lib}:{lib}",
                        "-a",
                        "--relaxed",
                        str(src),
                    ]
                )
        return cmds
    if sim_name == "ghdl":
        for lib, files in _QUARTUS_VENDOR_LIBS:
            for name in files:
                src = libdir / name
                if not src.is_file():
                    raise NetlistError(f"tbf: missing vendor model {src}")
                cmds.append(
                    [binary, "-a", "--std=08", "-frelaxed", f"--work={lib}", str(src)]
                )
        return cmds
    raise NetlistError(f"tbf: --netlist quartus cannot compile vendor libs for {sim_name}")


def quartus_vendor_link_args(sim_name: str) -> list[str]:
    """Extra ``-L`` / ``-P`` flags so the DUT netlist sees vendor libraries."""
    if sim_name in ("nvc", "fork"):
        # nvc -L is a directory search path: libraries live as ./altera, ./fiftyfivenm
        return ["-L", "."]
    if sim_name == "ghdl":
        return ["-P."]
    if sim_name == "questa":
        args = []
        for lib, _files in _QUARTUS_VENDOR_LIBS:
            args.extend(["-L", lib])
        return args
    return []


def sources_need_quartus_vendor_libs(sources: list[str]) -> bool:
    return any(Path(src).suffix.lower() == ".vho" for src in sources)


def apply_netlist(
    sources: list[str],
    *,
    backend: str,
    tb: str | None = None,
    entity: str | None = None,
    generics: dict[str, str] | None = None,
    cache_root: Path | None = None,
    bloat_limit: int | None = None,
    timeout: int | None = None,
    timing: bool = False,
) -> NetlistReport:
    """Synthesise the DUT, lint bloat, and return swapped sources."""
    kind = (backend or "").strip().lower()
    if kind not in {"ghdl", "quartus"}:
        raise NetlistError(
            f"tbf: unknown --netlist backend {backend!r}; choose ghdl or quartus"
        )
    classified = classify_sources(sources, tb)
    top = infer_entity(classified, entity)
    synth_sources = list(classified["packages"]) + list(classified["dut"])
    if not classified["dut"]:
        raise NetlistError("tbf: --netlist needs a DUT VHDL file to replace")
    dut_generics = _filter_dut_generics(generics, classified["dut"], top)
    if bloat_limit is None:
        env_limit = os.environ.get("TBF_BLOAT_LIMIT")
        bloat_limit = int(env_limit) if env_limit else DEFAULT_BLOAT_LIMIT
    wait = timeout if timeout is not None else int(os.environ.get("TBF_NETLIST_TIMEOUT", "300"))
    cache_dir = _cache_root(cache_root)
    if kind == "ghdl":
        netlist, cache, version = synth_ghdl(
            top, synth_sources, dut_generics, cache_dir, timeout=wait
        )
    else:
        env_timing = os.environ.get("TBF_QUARTUS_TIMING", "").lower() in {"1", "true", "yes", "on"}
        netlist, cache, version = synth_quartus(
            top,
            synth_sources,
            dut_generics,
            cache_dir,
            timeout=wait,
            timing=timing or env_timing,
        )
    bloat = lint_bloat(netlist, bloat_limit)
    new_sources, replaced = swap_sources(sources, netlist, tb=tb)
    key = _cache_key(kind, top, synth_sources, dut_generics, version)
    return NetlistReport(
        backend=kind,
        entity=top,
        netlist=Path(netlist).resolve(),
        cache=cache,
        sources=new_sources,
        bloat=bloat,
        tool_version=version,
        key=key,
        replaced=replaced,
    )
