"""Precompiled ``tbf`` library cache, one directory per simulator and source key."""

from __future__ import annotations

import hashlib
import os
import subprocess
import time
import uuid
from pathlib import Path

from tbf_cosim.sims import Sim, default_tbf_sources, get_sim, repo_root, tbf_lib_dir, hal_body_rel

from tbf._common import move_aside as _move_aside

__all__ = [
    "CompileCacheError",
    "ensure_lib",
    "lib_key",
    "sim_version",
    "elab_key",
    "ensure_elab",
    "install_elab",
]


def _clip_compile_detail(detail: str, head: int = 8000, tail: int = 4000) -> str:
    if len(detail) <= head + tail:
        return detail
    omitted = len(detail) - head - tail
    return f"{detail[:head]}\n... [{omitted} chars omitted; see compile.log] ...\n{detail[-tail:]}"


class CompileCacheError(RuntimeError):
    """Raised when precompilation or elaboration into cache fails."""

    def __init__(self, cmd: list[str], returncode: int, detail: str) -> None:
        self.cmd = list(cmd)
        self.returncode = int(returncode)
        self.detail = detail
        msg = f"tbf elab cache failed ({returncode}): {' '.join(cmd)}\n{_clip_compile_detail(detail)}"
        super().__init__(msg)

_VERSIONS: dict[str, str] = {}


def _as_sim(sim: Sim | str) -> Sim:
    if isinstance(sim, Sim):
        return sim
    return get_sim(sim)


def _version_stamp(binary: str) -> str:
    try:
        st = os.stat(binary)
    except OSError:
        return binary
    return f"{binary}\0{st.st_mtime_ns}\0{st.st_size}"


def _version_store() -> Path:
    return repo_root() / "build" / "tbf-cache" / ".sim-versions"


def _load_version_store() -> dict[str, str]:
    path = _version_store()
    out: dict[str, str] = {}
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in raw.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        out[key] = value
    return out


def _save_version_store(data: dict[str, str]) -> None:
    path = _version_store()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    body = "".join(f"{key}={value}\n" for key, value in sorted(data.items()))
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, path)


def _version_flag(sim: Sim | str) -> str:
    """Questa only accepts ``-version``. GHDL, NVC, fork, and forkline use ``--version``."""
    adapter = _as_sim(sim)
    return "-version" if adapter.name == "questa" else "--version"


def sim_version(sim: Sim | str) -> str:
    """First line of the simulator version flag, remembered for this process and on disk.

    Questa is queried with ``-version`` because ``--version`` is rejected
    (exit 1, first line ``Reading pref.tcl``), which would also pin the
    library cache to a string that never changes across Questa upgrades.
    GHDL, NVC, and the forkline candidate keep ``--version``.
    """
    adapter = _as_sim(sim)
    cached = _VERSIONS.get(adapter.binary)
    if cached is not None:
        return cached
    stamp = _version_stamp(adapter.binary)
    digest = hashlib.sha256(stamp.encode("utf-8")).hexdigest()
    store = _load_version_store()
    if digest in store:
        _VERSIONS[adapter.binary] = store[digest]
        return store[digest]
    proc = subprocess.run(
        [adapter.binary, _version_flag(adapter)],
        capture_output=True,
        text=True,
        env=adapter.env(None),
        check=False,
    )
    text = proc.stdout or proc.stderr or ""
    line = text.splitlines()[0] if text.splitlines() else ""
    _VERSIONS[adapter.binary] = line
    store[digest] = line
    try:
        _save_version_store(store)
    except OSError:
        pass
    return line


def _src_pairs(lib: Path | None = None) -> list[tuple[str, bytes]]:
    root = lib or tbf_lib_dir()
    src = root / "src"
    pairs: list[tuple[str, bytes]] = []
    if src.is_dir():
        for path in src.glob("*.vhd"):
            rel = "src/" + path.name
            pairs.append((rel, path.read_bytes()))
    pairs.sort(key=lambda item: item[0])
    return pairs


def lib_key(sim: Sim | str, *, hal: str | None = None) -> str:
    """sha256 over sorted ``lib/tbf/src/*.vhd`` bytes, the simulator, version, and HAL body."""
    adapter = _as_sim(sim)
    digest = hashlib.sha256()
    digest.update(adapter.name.encode("utf-8"))
    digest.update(b"\0")
    digest.update(str(adapter.binary).encode("utf-8"))
    digest.update(b"\0")
    if adapter.name == "ghdl":
        digest.update(os.environ.get("GHDL_BACKEND", "").encode("utf-8"))
        digest.update(b"\0")
    digest.update(sim_version(adapter).encode("utf-8"))
    digest.update(b"\0")
    digest.update(hal_body_rel(hal).encode("utf-8"))
    digest.update(b"\0")
    for rel, data in _src_pairs():
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(data)
        digest.update(b"\0")
    return digest.hexdigest()


def _analyse_tbf(adapter: Sim, sources: list[str]) -> list[list[str]]:
    binary = adapter.binary
    if adapter.name == "ghdl":
        return [[binary, "-a", "--std=08", "-frelaxed", "--work=tbf", src] for src in sources]
    if adapter.name in ("nvc", "fork"):
        return [[binary, "--std=2008", "--work=tbf:tbf", "-a", src] for src in sources]
    if adapter.name == "questa":
        vlib, vmap, vcom = adapter._tool("vlib"), adapter._tool("vmap"), adapter._tool("vcom")
        cmds = [
            [vmap, "-c"],
            [vlib, "tbf"],
            [vmap, "tbf", "tbf"],
        ]
        cmds.extend([vcom, "-2008", "-work", "tbf", src] for src in sources)
        return cmds
    raise ValueError(f"no tbf library cache for simulator {adapter.name!r}")


def ensure_lib(sim: Sim | str, root: Path | str) -> Path:
    """Return the cached ``tbf`` library directory, building it once.

    The directory is ``<root>/build/tbf-cache/<sim>/<key[:16]>/``. A sibling
    temporary directory is analysed and then renamed into place. An existing
    directory with a ``.ok`` marker is reused. Nothing is deleted.
    """
    adapter = _as_sim(sim)
    key = lib_key(adapter)
    dest = Path(root) / "build" / "tbf-cache" / adapter.name / key[:16]
    if (dest / ".ok").is_file():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{key[:16]}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = adapter.env(str(tmp))
    sources = default_tbf_sources(hal=None)
    for cmd in _analyse_tbf(adapter, sources):
        proc = subprocess.run(
            cmd,
            cwd=str(tmp),
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"tbf library analyse failed ({proc.returncode}): {' '.join(cmd)}")
    (tmp / ".ok").write_text(key + "\n", encoding="utf-8")
    if (dest / ".ok").is_file():
        return dest
    try:
        os.replace(tmp, dest)
    except OSError:
        if (dest / ".ok").is_file():
            return dest
        raise
    return dest


def elab_key(
    sim: Sim | str,
    sources: list[str],
    top: str,
    generics: dict[str, object] | None = None,
    *,
    lib_digest: str | None = None,
    extra_libs: list[tuple[str, str]] | None = None,
) -> str:
    """sha256 over simulator, version, HAL, tbf lib key, top, generics, and sources."""
    adapter = _as_sim(sim)
    digest = hashlib.sha256()
    digest.update(adapter.name.encode("utf-8"))
    digest.update(b"\0")
    digest.update(sim_version(adapter).encode("utf-8"))
    digest.update(b"\0")
    digest.update(hal_body_rel().encode("utf-8"))
    digest.update(b"\0")
    digest.update((lib_digest or lib_key(adapter)).encode("utf-8"))
    digest.update(b"\0")
    digest.update(top.encode("utf-8"))
    digest.update(b"\0")
    digest.update(str(getattr(adapter, "cover", "") or "").encode("utf-8"))
    digest.update(b"\0")
    for name in sorted((generics or {})):
        digest.update(str(name).encode("utf-8"))
        digest.update(b"=")
        digest.update(str((generics or {})[name]).encode("utf-8"))
        digest.update(b"\0")
    for lib_name, src in extra_libs or []:
        path = Path(src)
        digest.update(f"{lib_name}:{path.name}".encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    for src in sources:
        path = Path(src)
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def elab_cache_dir(root: Path | str, sim: Sim | str, key: str) -> Path:
    adapter = _as_sim(sim)
    return Path(root) / "build" / "tbf-elab-cache" / adapter.name / key[:16]


def _ghdl_cf_source_paths(cf: Path) -> list[Path]:
    """Absolute source paths recorded in a GHDL ``work-obj08.cf`` file."""
    paths: list[Path] = []
    for line in cf.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("file "):
            continue
        start = line.find('"')
        if start < 0:
            continue
        end = line.find('"', start + 1)
        if end < 0:
            continue
        paths.append(Path(line[start + 1 : end]))
    return paths


def _ghdl_cf_sources_exist(cf: Path) -> bool:
    try:
        paths = _ghdl_cf_source_paths(cf)
    except OSError:
        return False
    return bool(paths) and all(path.is_file() for path in paths)


def _elab_complete(sim: Sim | str, dest: Path) -> bool:
    adapter = _as_sim(sim)
    if adapter.name in ("nvc", "fork"):
        return (dest / "work" / "_NVC_LIB").is_file()
    if adapter.name == "ghdl":
        cf = dest / "work-obj08.cf"
        return cf.is_file() and _ghdl_cf_sources_exist(cf)
    if adapter.name == "questa":
        return (dest / "work").is_dir()
    return False


def ensure_elab(
    sim: Sim | str,
    root: Path | str,
    sources: list[str],
    top: str,
    generics: dict[str, object] | None,
    lib_dir: Path,
    compile_cmds_for: object,
    *,
    extra_libs: list[tuple[str, str]] | None = None,
) -> tuple[Path, bool]:
    """Return ``(elab_dir, hit)``. Analyse and elaborate into a cache directory.

    ``compile_cmds_for(workdir)`` returns the analyse/elaborate command lists
    for that working directory (no run command).
    """
    adapter = _as_sim(sim)
    key = elab_key(adapter, sources, top, generics, extra_libs=extra_libs)
    dest = elab_cache_dir(root, adapter, key)
    if (dest / ".ok").is_file() and _elab_complete(adapter, dest):
        return dest, True
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{key[:16]}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = adapter.env(str(tmp))
    for cmd in compile_cmds_for(tmp):
        proc = subprocess.run(cmd, cwd=str(tmp), env=env, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            detail = (proc.stdout or "") + (proc.stderr or "")
            raise CompileCacheError(cmd, proc.returncode, detail)
    (tmp / ".ok").write_text(key + "\n", encoding="utf-8")
    last_exc: OSError | None = None
    for _attempt in range(10):
        if (dest / ".ok").is_file() and _elab_complete(adapter, dest):
            _move_aside(tmp)
            return dest, True
        if dest.exists():
            try:
                _move_aside(dest)
            except OSError as exc:
                last_exc = exc
                time.sleep(0.05)
                continue
        try:
            os.replace(tmp, dest)
            return dest, False
        except OSError as exc:
            last_exc = exc
            time.sleep(0.05)
    raise RuntimeError(
        f"tbf elab cache failed: cannot replace {tmp} -> {dest}: {last_exc}"
    ) from last_exc


def _copy_tree(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for path in src.rglob("*"):
        rel = path.relative_to(src)
        target = dest / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            st = path.stat()
            target.write_bytes(path.read_bytes())
            os.chmod(target, st.st_mode & 0o777)
            os.utime(target, (st.st_atime, st.st_mtime))


def install_elab(cache_dir: Path, workdir: Path, sim: Sim | str) -> None:
    """Install a cached elaborated library into ``workdir`` for ``-r``.

    If ``workdir`` already holds this exact cache key, the copy is skipped.
    A previous ``work`` directory is moved aside, never deleted. For GHDL
    the whole cache directory is copied, not only ``work-obj08.cf``, so
    LLVM/GCC elaborations that produce ``./<top>`` and object files still run.
    """
    adapter = _as_sim(sim)
    workdir.mkdir(parents=True, exist_ok=True)
    key = ""
    ok = cache_dir / ".ok"
    if ok.is_file():
        key = ok.read_text(encoding="utf-8")
    marker = workdir / ".elab-key"
    if marker.is_file() and marker.read_text(encoding="utf-8") == key and _elab_complete(adapter, workdir):
        return
    if adapter.name in ("nvc", "fork"):
        # Copy work plus any vendor/custom libraries analysed into the elab cache.
        for src in sorted(cache_dir.iterdir(), key=lambda p: p.name):
            if not src.is_dir() or src.name.startswith("."):
                continue
            dest = workdir / src.name
            if dest.exists():
                _move_aside(dest)
            _copy_tree(src, dest)
    elif adapter.name == "ghdl":
        # mcode only needs work-obj08.cf; LLVM/GCC also leave ./<top> and
        # .o artifacts in the cache directory. Copy the whole tree.
        _copy_tree(cache_dir, workdir)
    elif adapter.name == "questa":
        for src in sorted(cache_dir.iterdir(), key=lambda p: p.name):
            if not src.is_dir() or src.name.startswith("."):
                continue
            dest = workdir / src.name
            if dest.exists():
                _move_aside(dest)
            _copy_tree(src, dest)
        ini = cache_dir / "modelsim.ini"
        if ini.is_file():
            (workdir / "modelsim.ini").write_bytes(ini.read_bytes())
    else:
        raise ValueError(f"no elab cache install for simulator {adapter.name!r}")
    if key:
        marker.write_text(key, encoding="utf-8")
