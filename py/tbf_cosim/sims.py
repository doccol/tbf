"""Simulator command lines matching ``lib/tbf/run.sh`` and the Questa bat file.

``compile()`` returns the analyse/elaborate argv lists. ``run_cmd()`` is the
process ``Session`` starts in its own session so the watchdog can signal the
group. ``commands()`` is the same pair and does not look at whether the
binary exists, so Questa lines can be checked without Questa installed.

Generics are a single ``-gNAME=VALUE`` argument for GHDL, NVC, and Questa
(as in ``run.sh``). Argv elements are passed unquoted because Popen has no
cmd.exe; the quoted form is only for .bat files (``NAME`` already includes
any ``g_`` prefix, so a generic ``g_N`` appears as ``-gg_N=VALUE``).

forkline is an optional candidate simulator (``FORKLINE`` or ``PATH``, stop
time ``TBF_FORKLINE_STOP``). It is not one of the four reference simulators
in the identical-verdict invariant, so ``available_sims()`` omits it. A
missing binary is reported with ``FORKLINE_MISSING`` and that run is skipped.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Sequence

__all__ = [
    "CANDIDATE_SIMS",
    "FORKLINE_DEFAULT_STOP",
    "FORKLINE_MISSING",
    "REFERENCE_SIMS",
    "Sim",
    "available_sims",
    "default_tbf_sources",
    "get_sim",
    "hal_body_rel",
    "probe_tbf_abi",
    "resolve_hal_kind",
    "tbf_lib_dir",
]

MANIFEST_REL = "src/manifest.txt"
HAL_PLACEHOLDER = "@HAL_BODY@"

# The fork NVC has no default location: set TBF_FORK_NVC to its binary.
_FORK_DEFAULT = ""


def tbf_lib_dir() -> Path:
    """Directory of the tbf package (holds ``src/``, ``adapters/``, ``data/``).

    Resolution order:
    1. ``TBF_LIB_DIR`` environment variable (when ``<dir>/src/manifest.txt`` exists).
    2. Editable / source checkout root (``parents[2]`` from ``py/tbf_cosim/sims.py``).
    3. Installed wheel data directory (``<sys.prefix>/share/tbf`` then ``<sys.base_prefix>/share/tbf``).
    4. Fallback to ``parents[2]``.
    """
    env = os.environ.get("TBF_LIB_DIR", "").strip()
    if env:
        cand = Path(env).resolve()
        if (cand / MANIFEST_REL).is_file():
            return cand
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / MANIFEST_REL).is_file():
        return checkout
    for base in (sys.prefix, getattr(sys, "base_prefix", sys.prefix)):
        if not base:
            continue
        share = Path(base).resolve() / "share" / "tbf"
        if (share / MANIFEST_REL).is_file():
            return share
    return checkout


def repo_root() -> Path:
    """Project root that benches, DUTs (``lib/<mod>/rtl``) and ``build/`` live under.

    * Host mode: tbf is checked out at ``<host>/lib/tbf`` (a git submodule in
      fpga-library) and the root is ``<host>``.
    * Standalone: tbf is its own repo; the root is the tbf directory and the
      small DUT fixtures it ships sit under ``<tbf>/lib/<mod>/rtl``.
    ``TBF_PROJECT_ROOT`` overrides the detection.
    """
    import os

    env = os.environ.get("TBF_PROJECT_ROOT")
    if env:
        return Path(env).resolve()
    here = tbf_lib_dir()
    if here.parent.name == "lib" and (here.parent / "common" / "rtl").is_dir():
        return here.parents[1]
    return here


def is_host_mode() -> bool:
    return tbf_lib_dir() != repo_root()


def tbf_rel() -> str:
    """POSIX path of the tbf directory relative to :func:`repo_root` ('' standalone)."""
    try:
        rel = tbf_lib_dir().relative_to(repo_root()).as_posix()
    except ValueError:
        return ""
    return "" if rel == "." else rel


def tbf_relpath(*parts: str) -> str:
    """``lib/tbf/<parts>`` in host mode, ``<parts>`` standalone (POSIX, relative to the root)."""
    return "/".join(p for p in (tbf_rel(), *parts) if p)


_HAL_BODIES = {
    "portable": "src/tbf_hal_portable_body.vhd",
    "nvc": "src/tbf_hal_nvc_body.vhd",
}

# Process default used by default_tbf_sources() and the library cache.
_hal_kind = "portable"


def set_hal_kind(kind: str) -> None:
    """Select which HAL body default_tbf_sources includes (portable or nvc)."""
    global _hal_kind
    if kind not in _HAL_BODIES:
        raise ValueError(f"unknown HAL body {kind!r}")
    _hal_kind = kind


def hal_body_rel(kind: str | None = None) -> str:
    return _HAL_BODIES[kind or _hal_kind]


_ABI_CACHE: dict = {}


def probe_tbf_abi(binary: str, env: dict | None = None) -> bool:
    """True when ``nvc --tbf-abi`` exits 0 and prints ``tbf_abi_version=``."""
    import subprocess

    cache_key = None
    if env is None and binary:
        try:
            st = os.stat(binary)
            cache_key = (os.path.normcase(os.path.abspath(binary)), int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            cache_key = None
        else:
            hit = _ABI_CACHE.get(cache_key)
            if hit is not None:
                return hit

    argv = [binary, "--tbf-abi"]
    if os.name == "nt" and binary.lower().endswith((".cmd", ".bat")):
        argv = ["cmd", "/c", binary, "--tbf-abi"]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        result = False
    else:
        if proc.returncode != 0:
            result = False
        else:
            text = (proc.stdout or "") + (proc.stderr or "")
            result = "tbf_abi_version=" in text
    if cache_key is not None:
        _ABI_CACHE[cache_key] = result
    return result


def resolve_hal_kind(sim_name: str, accel: str | None = None, binary: str | None = None) -> tuple[str, str | None]:
    """Pick the HAL body. Returns ``(portable|nvc, warning_or_None)``.

    GHDL, Questa and stock NVC always use the portable body. Fork NVC and
    Forkline use the ``tbf_abi_v1`` (NVC) body when ``--accel on`` is given,
    or ``auto`` when the binary reports ``--tbf-abi``. A missing ABI falls
    back to portable.
    """
    choice = (accel if accel is not None else os.environ.get("TBF_ACCEL", "auto")).strip().lower()
    if choice not in ("auto", "on", "off"):
        choice = "auto"
    if sim_name not in ("fork", "forkline") or choice == "off":
        warn = None
        if sim_name not in ("fork", "forkline") and choice == "on":
            warn = f"tbf: --accel on ignored for {sim_name}; compiling the portable HAL body"
        return "portable", warn
    label = "fork NVC" if sim_name == "fork" else "forkline"
    has = probe_tbf_abi(binary) if binary else False
    if has and choice in ("auto", "on"):
        return "nvc", None
    if choice == "on":
        return "portable", f"tbf: --accel on: {label} has no --tbf-abi, using portable HAL body"
    return "portable", f"tbf: --accel auto: {label} has no --tbf-abi, using portable HAL body"


def manifest_path(lib: Path | None = None) -> Path:
    return (lib or tbf_lib_dir()) / MANIFEST_REL


def read_manifest(lib: Path | None = None, *, hal: str | None = None) -> list[str]:
    """Relative compile paths from ``src/manifest.txt``, with ``@HAL_BODY@`` filled in."""
    kind = hal or _hal_kind
    if kind not in _HAL_BODIES:
        raise ValueError(f"unknown HAL body {kind!r}")
    body = _HAL_BODIES[kind]
    path = manifest_path(lib)
    rels: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == HAL_PLACEHOLDER:
            line = body
        if line not in rels:
            rels.append(line)
    if not rels:
        raise ValueError(f"empty manifest {path}")
    return rels


def default_tbf_sources(lib: Path | None = None, *, hal: str | None = None) -> list[str]:
    """Core sources from ``src/manifest.txt``, including one HAL body.

    Exactly one HAL body is included (``hal`` or the process default from
    ``set_hal_kind``). The unused body stays on disk but is not compiled.
    """
    root = lib or tbf_lib_dir()
    rels: list[str] = []
    for rel in read_manifest(root, hal=hal):
        if (root / rel).is_file() and rel not in rels:
            rels.append(rel)
    return [str(root / rel) for rel in rels]


def _which(env: str, names: tuple[str, ...], extra: tuple[str, ...] = ()) -> str | None:
    override = os.environ.get(env, "").strip()
    if override:
        return override
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for path in extra:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _generic_args(generics: dict[str, object] | None) -> list[str]:
    if not generics:
        return []
    return [f"-g{name}={value}" for name, value in generics.items()]


class Sim:
    """One simulator adapter. Subclasses fill in argv; this base is not runnable."""

    name = ""

    def available(self) -> bool:
        return False

    def env(self, workdir: str | None = None) -> dict[str, str]:
        return dict(os.environ)

    def compile(
        self,
        workdir: str,
        tbf_sources: list[str],
        extra_sources: list[str],
        top: str,
        generics: dict[str, object] | None = None,
    ) -> list[list[str]]:
        raise NotImplementedError

    def run_cmd(
        self,
        workdir: str,
        top: str,
        generics: dict[str, object] | None = None,
    ) -> list[str]:
        raise NotImplementedError

    def commands(
        self,
        workdir: str,
        tbf_sources: list[str],
        extra_sources: list[str],
        top: str,
        generics: dict[str, object] | None = None,
    ) -> dict[str, list[list[str]] | list[str]]:
        return {
            "compile": self.compile(workdir, tbf_sources, extra_sources, top, generics),
            "run": self.run_cmd(workdir, top, generics),
        }

    def build_and_run(
        self,
        workdir: str,
        tbf_sources: list[str],
        extra_sources: list[str],
        top: str,
        generics: dict[str, object] | None = None,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
    ) -> list[list[str]]:
        """Return every argv, compile commands first and the run command last.

        ``Session`` runs compile itself and ``Popen``s the last command. This
        helper is the full list a caller can print or execute.
        """
        cmds = list(self.compile(workdir, tbf_sources, extra_sources, top, generics))
        cmds.append(self.run_cmd(workdir, top, generics))
        return cmds


class GhdlSim(Sim):
    name = "ghdl"

    def __init__(self, binary: str | None = None) -> None:
        self.binary = binary or _which("GHDL", ("ghdl",), (str(Path.home() / ".local" / "bin" / "ghdl"),)) or "ghdl"

    def available(self) -> bool:
        return os.path.isfile(self.binary) and os.access(self.binary, os.X_OK) or shutil.which(self.binary) is not None

    def compile(self, workdir, tbf_sources, extra_sources, top, generics=None):
        bin = self.binary
        cmds = []
        for src in tbf_sources:
            cmds.append([bin, "-a", "--std=08", "-frelaxed", "--work=tbf", src])
        for src in extra_sources:
            cmds.append([bin, "-a", "--std=08", "-frelaxed", "--work=work", "-P.", src])
        cmds.append([bin, "-e", "--std=08", "-frelaxed", "--work=work", "-P.", *_generic_args(generics), top])
        return cmds

    def run_cmd(self, workdir, top, generics=None):
        return [
            self.binary,
            "-r",
            "--std=08",
            "--work=work",
            "-P.",
            top,
            "--max-stack-alloc=0",
            "--assert-level=failure",
            *_generic_args(generics),
        ]


class NvcSim(Sim):
    name = "nvc"

    def __init__(self, binary: str | None = None) -> None:
        self.binary = binary or _which("NVC", ("nvc",), (str(Path.home() / ".local" / "bin" / "nvc"),)) or "nvc"
        self._wave: list[str] = []
        # Non-empty values (for example "statement,branch,toggle") add
        # --cover and a relative --cover-file to elaborate only.
        self.cover: str | None = None
        self.cover_spec: str | None = None

    def available(self) -> bool:
        return (os.path.isfile(self.binary) and os.access(self.binary, os.X_OK)) or shutil.which(self.binary) is not None

    def _bin(self) -> list[str]:
        return [self.binary, "--std=2008"]

    def compile(self, workdir, tbf_sources, extra_sources, top, generics=None):
        cmds = []
        for src in tbf_sources:
            cmds.append(self._bin() + ["--work=tbf:tbf", "-a", src])
        for src in extra_sources:
            cmds.append(self._bin() + ["--work=work:work", "-L", ".", "-L", "tbf", "-a", "--relaxed", src])
        elab = self._bin() + ["--work=work:work", "-L", ".", "-L", "tbf", "-e"]
        cover = str(getattr(self, "cover", "") or "")
        if cover:
            elab.append(f"--cover={cover}")
            cover_spec = str(getattr(self, "cover_spec", "") or "")
            if cover_spec:
                elab.append(f"--cover-spec={cover_spec}")
            elab.append(f"--cover-file={top}.ncdb")
        elab.extend(_generic_args(generics))
        elab.append(top)
        cmds.append(elab)
        return cmds

    def run_cmd(self, workdir, top, generics=None):
        cmd = self._bin() + ["--work=work:work", "-L", ".", "-L", "tbf", "-r"]
        cmd.extend(self._wave)
        cmd.append(top)
        return cmd


class ForkSim(NvcSim):
    name = "fork"

    def __init__(self, binary: str | None = None) -> None:
        path = binary or os.environ.get("TBF_FORK_NVC", "").strip() or _FORK_DEFAULT
        super().__init__(binary=path)
        # No silent fallback to stock nvc on PATH: unset means "not configured".
        self.binary = path
        self._wave = ["--wave=fail.fst", "--wave-on-error=20us"]

    def available(self) -> bool:
        return bool(self.binary) and os.path.isfile(self.binary) and os.access(self.binary, os.X_OK)

    def env(self, workdir: str | None = None) -> dict[str, str]:
        env = super().env(workdir)
        home = os.path.join(os.environ.get("TMPDIR", os.environ.get("TEMP", "/tmp")), "tbfw-home")
        if home.startswith("/var/"):
            home = os.path.join("/tmp", "tbfw-home")
        # Match run.sh: an isolated HOME, normally /tmp/tbfw-home.
        if os.name != "nt":
            home = os.path.join("/tmp", "tbfw-home")
        os.makedirs(home, exist_ok=True)
        env["HOME"] = home
        return env


class QuestaSim(Sim):
    name = "questa"

    def __init__(self, binary: str | None = None) -> None:
        self.binary = binary or _find_questa()

    def available(self) -> bool:
        return bool(self.binary) and (
            (os.path.isfile(self.binary) and os.access(self.binary, os.X_OK)) or shutil.which(self.binary) is not None
        )

    def _tool(self, name: str) -> str:
        if self.binary:
            directory = os.path.dirname(self.binary)
            for candidate in (name, name + ".exe"):
                sibling = os.path.join(directory, candidate)
                if os.path.isfile(sibling):
                    return sibling
        return name

    def compile(self, workdir, tbf_sources, extra_sources, top, generics=None):
        vlib, vmap, vcom = self._tool("vlib"), self._tool("vmap"), self._tool("vcom")
        cmds = []
        # A clean workdir has no modelsim.ini, so plain vmap would write a
        # bare one (or edit the install's). vmap -c copies the vendor ini here
        # first. Skip it when a local ini already exists. Do not pass
        # -modelsimini: Questa 2025.2 has wrapped that path in braces (vsim-7).
        if not os.path.isfile(os.path.join(workdir, "modelsim.ini")):
            cmds.append([vmap, "-c"])
        cmds += [
            [vlib, "tbf"],
            [vmap, "tbf", "tbf"],
            [vlib, "work"],
            [vmap, "work", "work"],
        ]
        for src in tbf_sources:
            cmds.append([vcom, "-2008", "-work", "tbf", src])
        for src in extra_sources:
            cmds.append([vcom, "-2008", "-work", "work", src])
        return cmds

    def run_cmd(self, workdir, top, generics=None):
        vsim = self.binary or "vsim"
        cmd = [vsim, "-c", "-t", "1ps", "-onfinish", "exit", "-l", "transcript.log"]
        for name, value in (generics or {}).items():
            cmd.append(f"-g{name}={value}")
        cmd.extend([f"work.{top}", "-do", "run -all; quit -f"])
        return cmd


_LIBRARY_TBF = re.compile(r"^\s*library\s+tbf\s*;", re.IGNORECASE | re.MULTILINE)

FORKLINE_MISSING = (
    "forkline not found: set FORKLINE=/path/to/forkline or put it on PATH "
    "(optional candidate simulator, skipped)"
)

# forkline is a candidate. It is never part of the identical-verdict invariant.
CANDIDATE_SIMS = ("forkline",)
REFERENCE_SIMS = ("ghdl", "nvc", "fork", "questa")


# forkline needs a finite --stop. 1 ms (the old default) ends long benches such as
# tb_tbf_time (wait for 2148 ms) before they print TBF SUMMARY, so tbf reports FAIL.
# A bench ends itself with finish, so a large ceiling costs nothing. forkline only
# parses fs/ps/ns/us/ms/s/sec (no "hr"), so one hour is written as 3600sec.
FORKLINE_DEFAULT_STOP = "3600sec"


class ForklineSim(Sim):
    """Optional candidate. ``forkline check`` then ``forkline sim``.

    When an extra source names ``library tbf;``, the given tbf sources are
    staged into ``<workdir>/forkline-tbf/`` (pruning any stale ``.vhd`` files
    from prior HAL selections) and passed as ``--lib tbf=DIR``.
    """

    name = "forkline"
    candidate = True

    def __init__(self, binary: str | None = None) -> None:
        sib_forkline = tbf_lib_dir().parent / "forkline" / "target" / "release" / "forkline"
        detected = binary or _which("FORKLINE", ("forkline",))
        if not detected and sib_forkline.is_file():
            detected = str(sib_forkline)
        self.binary = detected or "forkline"
        self.stop = os.environ.get("TBF_FORKLINE_STOP") or FORKLINE_DEFAULT_STOP
        self.cov_out: str | None = None
        self.wave_on_error: str | None = None
        self._files: list[str] = []
        self._libs: list[str] = []
        self._staged: dict[str, tuple[list[str], list[str]]] = {}

    def available(self) -> bool:
        return (os.path.isfile(self.binary) and os.access(self.binary, os.X_OK)) or shutil.which(self.binary) is not None

    def stage_sources(
        self,
        workdir: str,
        tbf_sources: list[str],
        extra_sources: list[str],
        *,
        extra_libs: Sequence[tuple[str, str]] | None = None,
    ) -> tuple[list[str], list[str]]:
        """Stage ``tbf_sources`` and any custom library sources into ``<workdir>/``.

        Removes stale ``.vhd`` files left behind by a previous HAL body switch
        (e.g. ``tbf_hal_portable_body.vhd`` vs ``tbf_hal_nvc_body.vhd``) and
        stores per-workdir argv slices so concurrent ``--seeds`` runs stay safe.
        """
        uses_tbf = False
        for src in [*extra_sources, *(s for _lib, s in (extra_libs or ()))]:
            try:
                text = Path(src).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if _LIBRARY_TBF.search(text):
                uses_tbf = True
                break
        libs: list[str] = []
        if extra_libs:
            grouped: dict[str, list[str]] = {}
            for raw_lib, src in extra_libs:
                lib = str(raw_lib or "").strip().lower()
                if not lib:
                    continue
                grouped.setdefault(lib, []).append(src)
            for lib, lib_srcs in grouped.items():
                lib_dest = Path(workdir) / f"forkline-lib-{lib}"
                lib_dest.mkdir(parents=True, exist_ok=True)
                wanted_lib = {Path(src).name for src in lib_srcs}
                for old in lib_dest.iterdir():
                    if old.is_file() and old.suffix.lower() in (".vhd", ".vhdl") and old.name not in wanted_lib:
                        try:
                            old.unlink()
                        except OSError:
                            pass
                for src in lib_srcs:
                    shutil.copy2(src, lib_dest / Path(src).name)
                libs.extend(["--lib", f"{lib}={lib_dest}"])
        if uses_tbf:
            dest = Path(workdir) / "forkline-tbf"
            dest.mkdir(parents=True, exist_ok=True)
            wanted = {Path(src).name for src in tbf_sources}
            for old in dest.glob("*.vhd"):
                if old.name not in wanted:
                    try:
                        old.unlink()
                    except OSError:
                        pass
            for src in tbf_sources:
                shutil.copy2(src, dest / Path(src).name)
            libs.extend(["--lib", f"tbf={dest}"])
        files = list(extra_sources)
        self._libs = libs
        self._files = files
        self._staged[str(workdir)] = (libs, files)
        return libs, files

    def compile(self, workdir, tbf_sources, extra_sources, top, generics=None):
        libs, files = self.stage_sources(workdir, tbf_sources, extra_sources)
        if os.environ.get("TBF_FORKLINE_SKIP_CHECK", "").strip().lower() in ("1", "true", "yes"):
            return []
        return [[self.binary, "check", "--top", top, *libs, *files]]

    def run_cmd(self, workdir, top, generics=None):
        libs, files = self._staged.get(str(workdir), (self._libs, self._files))
        cov_args: list[str] = []
        if self.cov_out:
            cov_p = Path(self.cov_out)
            cov_target = cov_p if cov_p.is_absolute() else (Path(workdir) / cov_p).resolve()
            cov_args = ["--cov", str(cov_target)]
        woe_args: list[str] = []
        if self.wave_on_error:
            woe_p = Path(self.wave_on_error)
            woe_target = woe_p if woe_p.is_absolute() else (Path(workdir) / woe_p).resolve()
            woe_args = ["--wave-on-error", str(woe_target)]
        return [
            self.binary,
            "sim",
            "--top",
            top,
            "--stop",
            self.stop,
            *cov_args,
            *woe_args,
            *_generic_args(generics),
            *libs,
            *files,
        ]


def _find_questa() -> str | None:
    """``QUESTA_DIR``, then legacy ``QDIR``, then ``vsim`` on ``PATH`` (same order as the bat)."""
    for var in ("QUESTA_DIR", "QDIR"):
        root = os.environ.get(var, "").strip()
        if root:
            hit = _questa_in(root)
            if hit:
                return hit
    return shutil.which("vsim")


def _questa_in(root: str) -> str | None:
    for rel in (
        "vsim",
        "vsim.exe",
        os.path.join("bin", "vsim"),
        os.path.join("bin", "vsim.exe"),
        os.path.join("win64", "vsim.exe"),
        os.path.join("linux_x86_64", "vsim"),
    ):
        path = os.path.join(root, rel)
        if os.path.isfile(path):
            return path
    return None


_FACTORIES = {
    "ghdl": GhdlSim,
    "nvc": NvcSim,
    "fork": ForkSim,
    "questa": QuestaSim,
    "forkline": ForklineSim,
}


def get_sim(name: str) -> Sim:
    try:
        return _FACTORIES[name]()
    except KeyError as exc:
        raise KeyError(f"unknown simulator {name!r}") from exc


def available_sims() -> dict[str, Sim]:
    """Reference simulators that are installed. Candidates are omitted."""
    out: dict[str, Sim] = {}
    for name in REFERENCE_SIMS:
        sim = get_sim(name)
        if sim.available():
            out[name] = sim
    return out
