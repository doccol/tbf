"""Per-bench, per-simulator verdict memo.

A memo records the inputs that produced one simulator verdict for one
testbench: VHDL closure, runner and data files, generic paths, textio
literals, the simulator binary stamp, TBF_* and simulator environment
variables, and the Python functions that actually ran. A GHDL record is
never an answer for Questa (or any other simulator); the primary key
includes the simulator name.

The memo is conservative. Hidden inputs are part of the key: environment,
binary mtime and size, the data directory, generic files and directories,
string literals that look like filenames, and executed Python functions.
If an input cannot be keyed safely, MemoUncertain is raised and the caller
reruns the bench with no memo hit. Corrupt store files are ignored. The
store never deletes a primary-key file; it only rewrites that key's list.

When ``static_inputs`` is given a test name, each bench source that calls
``tbf_run`` is hashed as that name's slice (``per_test_digest``) instead of
the whole file. Other closure files stay whole-file hashes.

Compare with validate_pyrec before trusting a hit. Function bodies are
hashed individually; module and class structure is a skeleton hash, in
the same spirit as pytest-testmon. Any doubt is a miss.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import marshal
import os
import pathlib
import re
import stat as statmod
import subprocess
import sys
import threading
import time

MEMO_FORMAT = 1

ENV_EXACT = (
    "GHDL",
    "NVC",
    "FORK_NVC",
    "QUESTA_DIR",
    "QDIR",
    "NVC_LIBPATH",
    "GHDL_PREFIX",
    "MODELSIM",
)

RUNNER_FILES = (
    "run.sh",
    "src/manifest.txt",
    "src/read_manifest.sh",
    "py/pyproject.toml",
)


def tbf_dir_under(root) -> pathlib.Path:
    """The tbf directory inside ``root``: ``<root>/lib/tbf`` (host) or ``<root>`` (standalone)."""
    root_p = pathlib.Path(root)
    host = root_p / "lib" / "tbf"
    if (host / "run.sh").is_file() or not (root_p / "run.sh").is_file():
        return host
    return root_p

_AST_CACHE: dict = {}
# Repo root whose memo dir holds the on-disk VHDL scan cache; set by
# static_inputs. Scan results are keyed by content hash, so any root works.
_SCAN_ROOT: list = [None]
# In-process git-style stat index. Loaded once per process from
# ``memo_dir(root)/.statidx.json``. ``_STAT_IDX_ROOT`` is set by
# ``_py_digests`` / ``validate_pyrec`` / ``PyTracer.record`` when
# ``_SCAN_ROOT`` is still empty.
_STAT_IDX: dict = {}
_STAT_IDX_ROOT = None
_STAT_IDX_READY = False
_STAT_LOCK = threading.Lock()
_REALPATH_CACHE: dict = {}
_STAT_DIRTY = [False]
# Python digest pack: one file instead of one JSON per module (file opens are
# slow on Windows). Maps a normalised absolute path to [sha256, digest]; the
# digest is used only when the sha matches the file's current content hash.
_DIG_PACK: dict = {}
_DIG_PACK_STATE = {"loaded": False, "dirty": False}
_TOP_NAMES: dict = {}
# File mtimes come from a coarse kernel clock (a few ms on Linux, ~16 ms on
# Windows). Racy windows below use these margins.
_MTIME_TICK_NS = 100_000_000
_RACY_NS = 2_000_000_000

_IDENT_RE = re.compile(r"[a-z][a-z0-9_]*")
_EXT_RE = re.compile(
    r"\b(?:entity|package|architecture|configuration|context)\s+\\"
)
_ENT_RE = re.compile(r"\bentity\s+([a-z][a-z0-9_]*)\s+is\b")
_PKG_RE = re.compile(r"\bpackage\s+(?!body\b)([a-z][a-z0-9_]*)\s+is\b")
_CFG_RE = re.compile(
    r"\bconfiguration\s+([a-z][a-z0-9_]*)\s+of\s+[a-z][a-z0-9_]*\s+is\b"
)
_CTX_RE = re.compile(r"\bcontext\s+([a-z][a-z0-9_]*)\s+is\b")
_ARCH_RE = re.compile(
    r"\barchitecture\s+[a-z][a-z0-9_]*\s+of\s+([a-z][a-z0-9_]*)\s+is\b"
)
_BODY_RE = re.compile(r"\bpackage\s+body\s+([a-z][a-z0-9_]*)\s+is\b")
_LIT_FILE_RE = re.compile(r"^[A-Za-z0-9_./\\:-]+\.[A-Za-z0-9]{1,8}$")
_CHAR_BAD_PREV = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_)]")


class MemoUncertain(Exception):
    """raise when the inputs cannot be keyed safely; callers then run without memo"""


def _posix(path) -> str:
    return pathlib.Path(path).as_posix()


def _realpath(p) -> str:
    """``os.path.realpath(abspath)`` with an in-process cache.

    Same path form ``Path.resolve()`` produces for an existing path, without
    a ``_getfinalpathname`` call per lookup.
    """
    ab = os.path.abspath(str(p))
    key = os.path.normcase(ab)
    hit = _REALPATH_CACHE.get(key)
    if hit is not None:
        return hit
    hit = None
    parent, base = os.path.split(ab)
    if base and parent and parent != ab:
        # A plain file (not a link) resolves to realpath(parent) + its name as
        # stored on disk (the directory listing gives the on-disk case on
        # Windows). One cached listing per directory instead of a
        # _getfinalpathname per file.
        ent = _dir_listing(parent).get(os.path.normcase(base))
        if ent is not None and not ent[1] and not ent[2]:
            hit = os.path.join(_realpath(parent), ent[0])
    if hit is None:
        hit = os.path.realpath(ab)
    _REALPATH_CACHE[key] = hit
    return hit


_DIR_LISTING: dict = {}


def _dir_listing(d) -> dict:
    """normcase(name) -> (name, is_dir, is_link) for ``d``; cached per process."""
    key = os.path.normcase(d)
    hit = _DIR_LISTING.get(key)
    if hit is not None:
        return hit
    out = {}
    try:
        with os.scandir(d) as it:
            for ent in it:
                try:
                    link = ent.is_symlink() or bool(getattr(ent, "is_junction", lambda: False)())
                    isdir = ent.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                out[os.path.normcase(ent.name)] = (ent.name, isdir, link)
    except OSError:
        out = {}
    _DIR_LISTING[key] = out
    return out


def _note_stat_root(root) -> None:
    global _STAT_IDX_ROOT
    if root is not None and _STAT_IDX_ROOT is None:
        _STAT_IDX_ROOT = root


def _active_stat_root():
    if _SCAN_ROOT[0] is not None:
        return _SCAN_ROOT[0]
    return _STAT_IDX_ROOT


def _stat_cache_off() -> bool:
    return os.environ.get("TBF_MEMO_STATCACHE") == "0"


def _load_stat_index_locked() -> None:
    """Load ``.statidx.json`` once. Corrupt files are ignored."""
    global _STAT_IDX_READY
    if _STAT_IDX_READY or _stat_cache_off():
        return
    root = _active_stat_root()
    if root is None:
        return
    _STAT_IDX_READY = True
    path = memo_dir(root) / ".statidx.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return
    if not isinstance(raw, dict) or raw.get("format") != MEMO_FORMAT:
        return
    entries = raw.get("entries")
    if isinstance(entries, dict):
        _STAT_IDX.update(entries)


def flush_stat_index() -> None:
    """Merge the in-process index into ``.statidx.json``. OSError is ignored.

    Re-reads the on-disk file so a concurrent writer is not dropped, then
    overlays this process's entries and replaces the file.
    """
    if _stat_cache_off():
        return
    root = _active_stat_root()
    if root is None:
        return
    _flush_dig_pack(root)
    if not _STAT_DIRTY[0]:
        return
    try:
        path = memo_dir(root) / ".statidx.json"
        with _STAT_LOCK:
            disk: dict = {}
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("format") == MEMO_FORMAT:
                    entries = raw.get("entries")
                    if isinstance(entries, dict):
                        disk = entries
            except (OSError, ValueError, UnicodeError):
                disk = {}
            disk.update(_STAT_IDX)
            _STAT_IDX.clear()
            _STAT_IDX.update(disk)
            payload = json.dumps({"format": MEMO_FORMAT, "entries": _STAT_IDX})
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.parent / f".statidx.{os.getpid()}.{threading.get_ident()}.tmp"
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, path)
            _STAT_DIRTY[0] = False
    except OSError:
        pass


def _dig_pack_path(root):
    return memo_dir(root) / ".pydigest.pack"


def _read_dig_pack(root) -> dict:
    try:
        raw = marshal.loads(_dig_pack_path(root).read_bytes())
    except (OSError, ValueError, EOFError, TypeError):
        return {}
    if not isinstance(raw, dict) or raw.get("format") != MEMO_FORMAT:
        return {}
    entries = raw.get("entries")
    return entries if isinstance(entries, dict) else {}


def _load_dig_pack(root) -> None:
    with _STAT_LOCK:
        if _DIG_PACK_STATE["loaded"]:
            return
        _DIG_PACK_STATE["loaded"] = True
        for key, val in _read_dig_pack(root).items():
            _DIG_PACK.setdefault(key, val)


def _flush_dig_pack(root) -> None:
    if not _DIG_PACK_STATE["dirty"]:
        return
    try:
        with _STAT_LOCK:
            merged = _read_dig_pack(root)
            merged.update(_DIG_PACK)
            path = _dig_pack_path(root)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.parent / f".pydigest.pack.{os.getpid()}.{threading.get_ident()}.tmp"
            tmp.write_bytes(marshal.dumps({"format": MEMO_FORMAT, "entries": merged}))
            os.replace(tmp, path)
            _DIG_PACK_STATE["dirty"] = False
    except (OSError, ValueError):
        pass


def _stat_key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _ctime_ns(st) -> int:
    # On Windows st_ctime is creation time, not inode change time.
    if os.name == "nt":
        return 0
    return int(st.st_ctime_ns)


def _stat_sig(st) -> list:
    return [int(st.st_dev), int(st.st_ino), int(st.st_size), int(st.st_mtime_ns), _ctime_ns(st)]


def _sig_match(ent, sig) -> bool:
    if not isinstance(ent, (list, tuple)) or len(ent) != 6 or not isinstance(ent[5], str):
        return False
    try:
        return [int(ent[i]) for i in range(5)] == sig
    except (TypeError, ValueError):
        return False


def _stat_idx_drop(path) -> None:
    _STAT_IDX.pop(_stat_key(path), None)


def scan_vhdl(text: str) -> dict:
    """Tokenise one VHDL design file after comment and literal removal.

    Results are cached in-process by content hash; callers must not mutate them.
    """
    h = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    ck = ("vhd", h)
    hit = _AST_CACHE.get(ck)
    if hit is not None:
        return hit
    disk = memo_dir(_SCAN_ROOT[0]) / ".vhdscan" / h[:2] / (h + ".json") if _SCAN_ROOT[0] else None
    if disk is not None:
        try:
            raw = json.loads(disk.read_text(encoding="utf-8"))
            if raw.get("format") == MEMO_FORMAT:
                res = {
                    "primary": set(raw["primary"]),
                    "secondary": {tuple(x) for x in raw["secondary"]},
                    "tokens": set(raw["tokens"]),
                    "literals": list(raw["literals"]),
                }
                _AST_CACHE[ck] = res
                return res
        except (OSError, ValueError, KeyError, TypeError, UnicodeError):
            pass
    res = _scan_vhdl(text)
    _AST_CACHE[ck] = res
    if disk is not None:
        try:
            disk.parent.mkdir(parents=True, exist_ok=True)
            tmp = disk.parent / f".{disk.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            tmp.write_text(json.dumps({
                "format": MEMO_FORMAT,
                "primary": sorted(res["primary"]),
                "secondary": sorted(res["secondary"]),
                "tokens": sorted(res["tokens"]),
                "literals": res["literals"],
            }), encoding="utf-8")
            os.replace(tmp, disk)
        except OSError:
            pass
    return res


def scan_vhdl_file(path) -> dict:
    """Scan one VHDL file by content hash, including the extended-id flag.

    ``ext`` is true when a unit keyword is followed by a backslash (extended
    identifier) outside comments and strings. Callers must not mutate the
    cached dict.
    """
    h = sha_file(path)
    if h == "absent":
        raise OSError(f"missing: {path}")
    ck = ("vhf", h)
    hit = _AST_CACHE.get(ck)
    if hit is not None:
        return hit
    root = _active_stat_root()
    pkey = "vhd:" + _stat_key(path)
    if root is not None and not _stat_cache_off():
        _load_dig_pack(root)
        ent = _DIG_PACK.get(pkey)
        if isinstance(ent, (list, tuple)) and len(ent) == 2 and ent[0] == h and isinstance(ent[1], dict):
            try:
                raw = ent[1]
                res = {
                    "primary": set(raw["primary"]),
                    "secondary": {tuple(x) for x in raw["secondary"]},
                    "tokens": set(raw["tokens"]),
                    "literals": list(raw["literals"]),
                    "ext": bool(raw["ext"]),
                }
                _AST_CACHE[ck] = res
                return res
            except (KeyError, TypeError, ValueError):
                pass
    disk = memo_dir(root) / ".vhdscan" / "f" / h[:2] / (h + ".json") if root else None
    if disk is not None:
        try:
            raw = json.loads(disk.read_text(encoding="utf-8"))
            if raw.get("format") == MEMO_FORMAT and "ext" in raw:
                res = {
                    "primary": set(raw["primary"]),
                    "secondary": {tuple(x) for x in raw["secondary"]},
                    "tokens": set(raw["tokens"]),
                    "literals": list(raw["literals"]),
                    "ext": bool(raw["ext"]),
                }
                _AST_CACHE[ck] = res
                if root is not None:
                    _pack_put(pkey, h, raw)
                return res
        except (OSError, ValueError, KeyError, TypeError, UnicodeError):
            pass
    data = pathlib.Path(path).read_bytes()
    h2 = hashlib.sha256(data).hexdigest()
    if h2 != h:
        _stat_idx_drop(path)
        h = h2
        ck = ("vhf", h)
        hit = _AST_CACHE.get(ck)
        if hit is not None:
            return hit
    text = data.decode("utf-8", errors="replace")
    res = _scan_vhdl(text)
    cleaned, _lits = _strip_vhdl(text.lower())
    res["ext"] = _has_extended_unit(text) and _EXT_RE.search(cleaned) is not None
    _AST_CACHE[ck] = res
    if root is not None:
        _pack_put("vhd:" + _stat_key(path), h, {
            "format": MEMO_FORMAT,
            "primary": sorted(res["primary"]),
            "secondary": sorted(res["secondary"]),
            "tokens": sorted(res["tokens"]),
            "literals": res["literals"],
            "ext": res["ext"],
        })
    root = _active_stat_root()
    disk = memo_dir(root) / ".vhdscan" / "f" / h[:2] / (h + ".json") if root else None
    if disk is not None:
        try:
            disk.parent.mkdir(parents=True, exist_ok=True)
            tmp = disk.parent / f".{disk.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            tmp.write_text(json.dumps({
                "format": MEMO_FORMAT,
                "primary": sorted(res["primary"]),
                "secondary": sorted(res["secondary"]),
                "tokens": sorted(res["tokens"]),
                "literals": res["literals"],
                "ext": res["ext"],
            }), encoding="utf-8")
            os.replace(tmp, disk)
        except OSError:
            pass
    return res


def _scan_vhdl(text: str) -> dict:
    raw = text.lower()
    cleaned, literals = _strip_vhdl(raw)
    tokens = set(_IDENT_RE.findall(cleaned))
    primary = set()
    primary.update(_ENT_RE.findall(cleaned))
    primary.update(_PKG_RE.findall(cleaned))
    primary.update(_CFG_RE.findall(cleaned))
    primary.update(_CTX_RE.findall(cleaned))
    secondary = set()
    for ent in _ARCH_RE.findall(cleaned):
        secondary.add(("architecture", ent))
    for pkg in _BODY_RE.findall(cleaned):
        secondary.add(("body", pkg))
    return {
        "primary": primary,
        "secondary": secondary,
        "tokens": tokens,
        "literals": literals,
    }


_LEX_RE = re.compile(
    r"--[^\n]*"
    r"|/\*.*?(?:\*/|\Z)"
    r'|"((?:[^"\n]|"")*)"'
    r"|(?<![A-Za-z0-9_)\]])'[^\n]'",
    re.DOTALL,
)


def _strip_vhdl(text: str) -> tuple:
    """Strip comments, strings, and character literals in one left-to-right pass.

    String contents are captured first (``""`` is an escaped quote). Because
    the regex scans left to right, ``--`` inside a string never starts a
    comment and a quote inside a character literal never starts a string.
    Character literals need a non-identifier character before the tick, so
    attribute ticks (``sig'range``) are kept.
    """
    literals = []

    def repl(m):
        if m.group(1) is not None:
            literals.append(m.group(1).replace('""', '"'))
        return " "

    return _LEX_RE.sub(repl, text), literals

def _has_extended_unit(text: str) -> bool:
    return _EXT_RE.search(text.lower()) is not None


def vhdl_closure(candidates: list, roots: list) -> list:
    """Files needed to elaborate ``roots`` from the candidate compilation list."""
    cand_paths = []
    cand_set = set()
    for c in candidates:
        p = pathlib.Path(c)
        if not p.is_file():
            continue
        rp = pathlib.Path(_realpath(p))
        if rp in cand_set:
            continue
        cand_set.add(rp)
        cand_paths.append(rp)

    parsed = {}
    primaries = {}
    sec_by = {}
    for p in cand_paths:
        info = scan_vhdl_file(p)
        if info.get("ext"):
            raise MemoUncertain(f"extended identifier in unit definition: {p}")
        parsed[p] = info
        for name in info["primary"]:
            primaries.setdefault(name, []).append(p)
        for _kind, of_name in info["secondary"]:
            sec_by.setdefault(of_name, []).append(p)

    root_paths = []
    root_seen = set()
    for r in roots:
        rp = pathlib.Path(_realpath(r))
        if rp in root_seen:
            continue
        root_seen.add(rp)
        root_paths.append(rp)

    included = set(root_paths)

    def _parse(path):
        if path in parsed:
            return parsed[path]
        if not path.is_file():
            parsed[path] = {"primary": set(), "secondary": set(), "tokens": set(), "literals": []}
            return parsed[path]
        info = scan_vhdl_file(path)
        if info.get("ext"):
            raise MemoUncertain(f"extended identifier in unit definition: {path}")
        parsed[path] = info
        return parsed[path]

    grew = True
    while grew:
        grew = False
        for p in list(included):
            info = _parse(p)
            defined = info["primary"]
            for tok in info["tokens"]:
                if tok in defined:
                    continue
                for owner in primaries.get(tok, ()):
                    if owner not in included:
                        included.add(owner)
                        grew = True
            for name in defined:
                for owner in sec_by.get(name, ()):
                    if owner not in included:
                        included.add(owner)
                        grew = True

    out = [p for p in cand_paths if p in included]
    for rp in root_paths:
        if rp not in cand_set:
            out.append(rp)
    return out


def _hash_open(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sha_file(path) -> str:
    """SHA-256 of a file, or ``"absent"``.

    One ``os.stat``. A directory is ``MemoUncertain``. When a stat-index root
    is set and ``TBF_MEMO_STATCACHE`` is not ``0``, an entry is trusted only
    when device, inode, size, mtime and ctime all match. A file whose mtime
    or ctime is within the last 2 seconds is hashed but not stored (racy-clean
    guard).
    """
    ab = os.path.abspath(str(path))
    key = os.path.normcase(ab)
    try:
        st = os.stat(ab)
    except OSError:
        return "absent"
    if statmod.S_ISDIR(st.st_mode):
        raise MemoUncertain(f"is a directory: {ab}")
    if not statmod.S_ISREG(st.st_mode):
        return "absent"
    sig = _stat_sig(st)
    use_index = not _stat_cache_off() and _active_stat_root() is not None
    if use_index:
        with _STAT_LOCK:
            _load_stat_index_locked()
            ent = _STAT_IDX.get(key)
            if _sig_match(ent, sig):
                return ent[5]
    digest = _hash_open(ab)
    if not use_index:
        return digest
    try:
        st2 = os.stat(ab)
    except OSError:
        return digest
    if statmod.S_ISDIR(st2.st_mode) or not statmod.S_ISREG(st2.st_mode):
        return digest
    sig2 = _stat_sig(st2)
    # Modified (mtime) or inode-changed (ctime; 0 on Windows) in the last 2s:
    # never stored. ctime ticks are coarse, so a same-size rewrite that
    # restores mtime within one tick would otherwise keep the same signature.
    if sig2 == sig and max(sig[3], sig[4]) <= time.time_ns() - _RACY_NS and not _no_index(key):
        with _STAT_LOCK:
            _STAT_IDX[key] = sig2 + [digest]
            _STAT_DIRTY[0] = True
    return digest


# Workdirs seen by static_inputs. Their files (tbf_summary.json, logs) are
# rewritten by every run, so they are hashed but never put in the stat index;
# otherwise the index would be rewritten after every run.
_NOINDEX_DIRS: set = set()


def _no_index(key) -> bool:
    return any(key.startswith(d) for d in _NOINDEX_DIRS)


def sha_tree(path, limit: int = 2000) -> dict:
    root = pathlib.Path(path)
    if not root.exists():
        return {}
    if not root.is_dir():
        raise MemoUncertain(f"sha_tree expected a directory: {root}")
    # Same selection as os.walk(followlinks=False) + Path.is_file, but with
    # scandir entries (no extra stat per file on Windows) and string paths.
    found = []
    stack = [(str(root), "")]
    while stack:
        top, prefix = stack.pop()
        try:
            entries = list(os.scandir(top))
        except OSError:
            continue
        for ent in entries:
            name = ent.name
            try:
                is_dir = ent.is_dir()
            except OSError:
                is_dir = False
            if is_dir:
                if name == "__pycache__" or name.startswith("."):
                    continue
                try:
                    if ent.is_symlink():
                        continue
                except OSError:
                    continue
                stack.append((ent.path, prefix + name + "/"))
                continue
            if name.startswith(".") or name == "__pycache__":
                continue
            try:
                ok = ent.is_file()
            except OSError:
                ok = False
            if ok:
                found.append((prefix + name, ent.path))
                if len(found) > limit:
                    raise MemoUncertain(f"more than {limit} files under {root}")
    out = {}
    for rel, fp in sorted(found):
        out[rel] = sha_file(fp)
    return out


def rel_key(path, root) -> str:
    p = pathlib.Path(_realpath(path))
    r = pathlib.Path(_realpath(root))
    try:
        return p.relative_to(r).as_posix()
    except ValueError:
        return "abs:" + p.as_posix()


def norm_value(value: str, root) -> str:
    if not isinstance(value, str):
        value = str(value)
    root_p = pathlib.Path(_realpath(root))
    variants = []
    for v in (root_p.as_posix(), os.fspath(root_p)):
        if v and v not in variants:
            variants.append(v)
    variants.sort(key=len, reverse=True)
    s = value
    if os.name == "nt":
        for v in variants:
            s = _ireplace(s, v, "<ROOT>")
    else:
        for v in variants:
            s = s.replace(v, "<ROOT>")
    return s.replace("\\", "/")


def _ireplace(hay: str, needle: str, repl: str) -> str:
    if not needle:
        return hay
    low = hay.lower()
    nd = needle.lower()
    parts = []
    i = 0
    while True:
        j = low.find(nd, i)
        if j < 0:
            parts.append(hay[i:])
            break
        parts.append(hay[i:j])
        parts.append(repl)
        i = j + len(needle)
        low = hay.lower()
    return "".join(parts)


def sim_stamp(binary: str) -> dict:
    p = pathlib.Path(binary)
    if not p.is_file():
        return {"binary": binary, "missing": True}
    st = p.stat()
    return {
        "binary": pathlib.Path(_realpath(p)).as_posix(),
        "mtime_ns": int(st.st_mtime_ns),
        "size": int(st.st_size),
    }


def _strip_surrounding_quotes(value: str) -> str:
    v = str(value).strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def _sorted_dict(d: dict) -> dict:
    return {k: d[k] for k in sorted(d)}


_SLICE_LOCK = threading.Lock()
_END_NONSUB = frozenset({
    "if", "case", "loop", "generate", "block", "record", "protected",
    "component", "configuration", "entity", "architecture", "package",
    "units", "process",
})


def _code_has_tbf_run(text: str) -> bool:
    cleaned, _lits = _strip_vhdl(text.lower())
    return re.search(r"\btbf_run\s*\(", cleaned) is not None


def _vhdl_tokens(text: str) -> list:
    """Code tokens ``(kind, value, start, end)`` with end exclusive.

    Comments and string or character literals are skipped. A backslash in
    code is an extended identifier and raises MemoUncertain.
    """
    tokens = []
    i = 0
    n = len(text)
    lower = text.lower()
    while i < n:
        c = text[i]
        if c == "-" and i + 1 < n and text[i + 1] == "-":
            nl = text.find("\n", i)
            i = n if nl < 0 else nl + 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        if c == '"':
            i += 1
            while i < n and text[i] != "\n":
                if text[i] == '"':
                    if i + 1 < n and text[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if c == "'" and (i == 0 or text[i - 1] not in _CHAR_BAD_PREV):
            if i + 2 < n and text[i + 2] == "'" and text[i + 1] != "\n":
                i += 3
                continue
        if c == "\\":
            raise MemoUncertain("extended identifier")
        if c.isalpha() or c == "_":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            tokens.append(("id", lower[i:j], i, j))
            i = j
            continue
        if c.isdigit():
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "._#"):
                j += 1
            i = j
            continue
        if c == "(":
            tokens.append(("lp", "(", i, i + 1))
        elif c == ")":
            tokens.append(("rp", ")", i, i + 1))
        elif c == ";":
            tokens.append(("semi", ";", i, i + 1))
        i += 1
    return tokens


def _string_literal(arg: str) -> str | None:
    """The single VHDL string in ``arg``, lowercased, or None."""
    s = arg.strip()
    if len(s) < 2 or s[0] != '"' or s[-1] != '"' or "\n" in s:
        return None
    body = s[1:-1]
    if '"' in body.replace('""', ""):
        return None
    return body.replace('""', '"').lower()


def _header_split(tokens, i):
    """``(name, index, 'is'|'semi')`` for a subprogram header starting at ``i``."""
    n = len(tokens)
    j = i
    if tokens[j][1] == "impure":
        j += 1
    if j >= n or tokens[j][1] not in ("function", "procedure"):
        raise MemoUncertain("unparsable subprogram")
    j += 1
    if j >= n or tokens[j][0] != "id":
        raise MemoUncertain("unparsable subprogram")
    name = tokens[j][1]
    j += 1
    paren = 0
    while j < n:
        kind, val, _a, _b = tokens[j]
        if kind == "lp":
            paren += 1
        elif kind == "rp":
            paren = max(0, paren - 1)
        elif paren == 0 and (val == "is" or kind == "semi"):
            return name, j, ("is" if val == "is" else "semi")
        j += 1
    raise MemoUncertain("unparsable subprogram")


def _skip_end_tail(tokens, p):
    """Move past an optional label and the semicolon after an ``end`` form."""
    n = len(tokens)
    if p < n and tokens[p][0] == "id" and p + 1 < n and tokens[p + 1][0] == "semi":
        return p + 2
    if p < n and tokens[p][0] == "semi":
        return p + 1
    return p


def _consume_subprogram(tokens, i):
    """A top-level subprogram body span, or None for a prototype.

    Returns ``(span_or_none, index_after)``.
    """
    start = tokens[i][2]
    name, j, kind = _header_split(tokens, i)
    if kind == "semi":
        return None, j + 1
    stack = [name]
    p = j + 1
    n = len(tokens)
    while p < n:
        val = tokens[p][1]
        if val == "function" and p > 0 and tokens[p - 1][1] == "impure":
            p += 1
            continue
        if val == "impure" or val in ("function", "procedure"):
            _nname, nj, nkind = _header_split(tokens, p)
            if nkind == "is":
                stack.append(_nname)
            p = nj + 1
            continue
        if val == "end":
            nxt = tokens[p + 1][1] if p + 1 < n else ""
            nkind = tokens[p + 1][0] if p + 1 < n else ""
            if nxt in _END_NONSUB:
                p = _skip_end_tail(tokens, p + 2)
                continue
            if nxt in ("function", "procedure"):
                stack.pop()
                p = _skip_end_tail(tokens, p + 2)
                if not stack:
                    return {"name": name, "start": start, "end": tokens[p - 1][3]}, p
                continue
            if nkind == "semi":
                stack.pop()
                p += 2
                if not stack:
                    return {"name": name, "start": start, "end": tokens[p - 1][3]}, p
                continue
            if nxt == stack[-1]:
                stack.pop()
                p = _skip_end_tail(tokens, p + 2)
                if not stack:
                    return {"name": name, "start": start, "end": tokens[p - 1][3]}, p
                continue
            p += 1
            continue
        p += 1
    raise MemoUncertain("unparsable subprogram")


def _consume_constant(tokens, i):
    n = len(tokens)
    if i + 1 >= n or tokens[i + 1][0] != "id":
        raise MemoUncertain("unparsable constant")
    name = tokens[i + 1][1]
    paren = 0
    j = i + 1
    while j < n:
        kind = tokens[j][0]
        if kind == "lp":
            paren += 1
        elif kind == "rp":
            paren = max(0, paren - 1)
        elif kind == "semi" and paren == 0:
            return {"name": name, "start": tokens[i][2], "end": tokens[j][3]}, j + 1
        j += 1
    raise MemoUncertain("unparsable constant")


def _is_tbf_run_if(tokens, p) -> bool:
    if tokens[p][1] != "if":
        return False
    if p > 0 and tokens[p - 1][1] == "end":
        return False
    return (
        p + 2 < len(tokens)
        and tokens[p + 1][1] == "tbf_run"
        and tokens[p + 2][0] == "lp"
    )


def _parse_tbf_region(tokens, text, i):
    """One ``if tbf_run(...) then ... end if`` region. Returns ``(region, index_after)``."""
    n = len(tokens)
    start = tokens[i][2]
    depth = 0
    j = i + 2
    while j < n:
        if tokens[j][0] == "lp":
            depth += 1
        elif tokens[j][0] == "rp":
            depth -= 1
            if depth == 0:
                break
        j += 1
    else:
        raise MemoUncertain("unparsable tbf_run")
    arg = text[tokens[i + 2][3]:tokens[j][2]]
    name = _string_literal(arg)
    if name == "":
        raise MemoUncertain("empty tbf_run name")
    k = j + 1
    if k >= n or tokens[k][1] != "then":
        raise MemoUncertain("tbf_run is not a plain if-condition")
    depth_if = 1
    p = k + 1
    while p < n:
        if tokens[p][1] == "end" and p + 1 < n and tokens[p + 1][1] == "if":
            depth_if -= 1
            end_tok = p + 1
            p += 2
            if depth_if == 0:
                if p < n and tokens[p][0] == "semi":
                    end_pos = tokens[p][3]
                    p += 1
                elif (
                    p < n
                    and tokens[p][0] == "id"
                    and p + 1 < n
                    and tokens[p + 1][0] == "semi"
                ):
                    end_pos = tokens[p + 1][3]
                    p += 2
                else:
                    end_pos = tokens[end_tok][3]
                return {"name": name, "start": start, "end": end_pos}, p
            continue
        if tokens[p][1] == "if" and not (p > 0 and tokens[p - 1][1] == "end"):
            depth_if += 1
        p += 1
    raise MemoUncertain("unparsable tbf_run region")


def _mentioned(tokens, name, start, end) -> bool:
    for kind, val, a, b in tokens:
        if kind == "id" and val == name and start <= a and b <= end:
            return True
    return False


def _mentioned_outside(tokens, name, spans) -> bool:
    for kind, val, a, _b in tokens:
        if kind != "id" or val != name:
            continue
        if any(s0 <= a < s1 for s0, s1 in spans):
            continue
        return True
    return False


def _overlaps(a0, a1, b0, b1) -> bool:
    return a0 < b1 and b0 < a1


def _cut_spans(text: str, spans: list) -> str:
    """Text with ``spans`` removed. A change inside a span does not show up."""
    if not spans:
        return text
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    parts = []
    pos = 0
    for a, b in merged:
        if a > pos:
            parts.append(text[pos:a])
        pos = max(pos, b)
    parts.append(text[pos:])
    return "".join(parts)


def _build_slice_model(text: str) -> dict:
    tokens = _vhdl_tokens(text)
    n = len(tokens)
    regions = []
    p = 0
    while p < n:
        if _is_tbf_run_if(tokens, p):
            region, p = _parse_tbf_region(tokens, text, p)
            regions.append(region)
            continue
        p += 1
    calls = 0
    for i, tok in enumerate(tokens):
        if tok[1] == "tbf_run" and i + 1 < n and tokens[i + 1][0] == "lp":
            calls += 1
    if calls != len(regions):
        raise MemoUncertain("unparsed tbf_run call")
    seen = set()
    for region in regions:
        if region["name"] is None:
            continue
        if region["name"] in seen:
            raise MemoUncertain(f"duplicate test name {region['name']}")
        seen.add(region["name"])
    for i, left in enumerate(regions):
        for right in regions[i + 1:]:
            if _overlaps(left["start"], left["end"], right["start"], right["end"]):
                raise MemoUncertain("overlapping tbf_run regions")

    decls = []
    p = 0
    while p < n:
        val = tokens[p][1]
        if val == "function" and p > 0 and tokens[p - 1][1] == "impure":
            p += 1
            continue
        if val == "impure" or val in ("function", "procedure"):
            span, p = _consume_subprogram(tokens, p)
            if span is not None:
                decls.append(span)
            continue
        if val == "constant":
            span, p = _consume_constant(tokens, p)
            decls.append(span)
            continue
        p += 1

    region_spans = [(r["start"], r["end"]) for r in regions]
    for i, decl in enumerate(decls):
        for other in decls[i + 1:]:
            if _overlaps(decl["start"], decl["end"], other["start"], other["end"]):
                raise MemoUncertain("overlapping declarations")
        for r0, r1 in region_spans:
            if _overlaps(decl["start"], decl["end"], r0, r1):
                raise MemoUncertain("declaration overlaps a test region")
        hits = [
            idx for idx, reg in enumerate(regions)
            if _mentioned(tokens, decl["name"], reg["start"], reg["end"])
        ]
        outside_spans = region_spans + [(decl["start"], decl["end"])]
        outside = _mentioned_outside(tokens, decl["name"], outside_spans)
        if outside and hits:
            raise MemoUncertain(
                f"{decl['name']} used both inside and outside tests"
            )
        # One region and nowhere else: exclusive to that region. Zero refs
        # (unreferenced) or several regions: shared remainder.
        decl["owner"] = hits[0] if len(hits) == 1 and not outside else None
    return {"regions": regions, "decls": decls}


def _slice_model(text: str) -> dict:
    h = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    key = ("slice", h)
    with _SLICE_LOCK:
        hit = _AST_CACHE.get(key)
        if hit is not None:
            if hit[0] == "err":
                raise MemoUncertain(hit[1])
            return hit[1]
        try:
            model = _build_slice_model(text)
        except MemoUncertain as exc:
            _AST_CACHE[key] = ("err", str(exc))
            raise
        _AST_CACHE[key] = ("ok", model)
        return model


def per_test_digest(text: str, test_name: str) -> str:
    """SHA-256 of one named test's slice of a bench file.

    The slice is that test's ``if tbf_run("name")`` region, architecture- or
    process-level constants, functions, and procedures that are referenced
    only in that region, and the shared remainder of the file (everything
    that is not another test's exclusive region or exclusive declaration).
    A non-literal ``tbf_run(...)`` region is anonymous: it is left out of
    every literal name and included for every other name, so the cases in
    ``tb_tbf_rerun_suite`` share one region. An unreferenced declaration
    stays in the shared remainder, so adding one changes every name.
    ``run("name")`` is not a ``tbf_run`` region; a file with no ``tbf_run``
    call is one shared remainder (the whole file).

    Raises MemoUncertain on extended identifiers, a region or declaration
    that does not parse, a name used both inside and outside tests,
    overlapping spans, or duplicate literal test names.
    """
    model = _slice_model(text)
    wanted = str(test_name).lower()
    literal = [r for r in model["regions"] if r["name"] == wanted]
    selected = literal if literal else [r for r in model["regions"] if r["name"] is None]
    selected_ids = {id(r) for r in selected}
    # Map owner index back to the region object.
    regions = model["regions"]
    own_decls = []
    for decl in model["decls"]:
        owner = decl.get("owner")
        if owner is None:
            continue
        if id(regions[owner]) in selected_ids:
            own_decls.append(decl)
    cut = [(r["start"], r["end"]) for r in regions]
    cut.extend(
        (d["start"], d["end"]) for d in model["decls"] if d.get("owner") is not None
    )
    h = hashlib.sha256()
    h.update(_cut_spans(text, cut).encode("utf-8", "surrogatepass"))
    h.update(b"\0R")
    for region in selected:
        h.update(text[region["start"]:region["end"]].encode("utf-8", "surrogatepass"))
        h.update(b"\0")
    h.update(b"\0D")
    for decl in own_decls:
        h.update(text[decl["start"]:decl["end"]].encode("utf-8", "surrogatepass"))
        h.update(b"\0")
    return h.hexdigest()


def static_inputs(
    root,
    *,
    sim: dict,
    tb: str,
    sources: list,
    generics: dict,
    workdir,
    lib_sources: list,
    lib_proven: bool,
    extra_files: list = (),
    test_name: str | None = None,
) -> dict:
    root_p = pathlib.Path(root)
    work_p = pathlib.Path(workdir)
    _NOINDEX_DIRS.add(os.path.normcase(os.path.abspath(str(work_p))).rstrip("\\/") + os.sep)
    _SCAN_ROOT[0] = root_p
    _note_stat_root(root_p)
    source_reals = set()
    for raw in sources:
        src = pathlib.Path(raw)
        if src.is_file():
            source_reals.add(pathlib.Path(_realpath(src)))
    if lib_proven:
        vhdl_files = vhdl_closure(list(lib_sources) + list(sources), list(sources))
    else:
        vhdl_files = []
        seen = set()
        for raw in list(lib_sources) + list(sources):
            p = pathlib.Path(raw)
            key = pathlib.Path(_realpath(p)) if p.exists() else p
            if key in seen:
                continue
            seen.add(key)
            vhdl_files.append(p)

    files = {}
    literal_pool = []
    slice_wholes = {}
    for p in vhdl_files:
        digest = sha_file(p)
        key = rel_key(p, root_p)
        files[key] = digest
        if digest != "absent":
            info = scan_vhdl_file(p)
            literal_pool.extend(info["literals"])
        if (
            test_name
            and digest != "absent"
            and pathlib.Path(_realpath(p)) in source_reals
        ):
            text = pathlib.Path(p).read_bytes().decode("utf-8", "replace")
            if _code_has_tbf_run(text):
                # Slice digest in the record; whole-file hash only for the
                # "changed during run" check (not part of hit equality).
                files[key] = per_test_digest(text, test_name)
                slice_wholes[key] = digest

    tbf_p = tbf_dir_under(root_p)
    for rel in RUNNER_FILES:
        files[rel_key(tbf_p / rel, root_p)] = sha_file(tbf_p / rel)

    data_root = tbf_p / "data"
    for rel, digest in sha_tree(data_root).items():
        files[rel_key(data_root, root_p) + "/" + rel] = digest

    for raw in extra_files:
        p = pathlib.Path(raw)
        files[rel_key(p, root_p)] = sha_file(p)

    generics_out = {}
    for gk in sorted(generics):
        gv = generics[gk]
        generics_out[gk] = norm_value(str(gv), root_p)
        bare = _strip_surrounding_quotes(str(gv))
        if os.path.isdir(bare):
            base = rel_key(bare, root_p)
            for rel, digest in sha_tree(bare).items():
                files[base + "/" + rel] = digest
        elif os.path.isfile(bare):
            files[rel_key(bare, root_p)] = sha_file(bare)
        elif "/" in bare or "\\" in bare:
            files[rel_key(bare, root_p)] = "absent"

    for lit in literal_pool:
        if not _LIT_FILE_RE.match(lit):
            continue
        base_name = pathlib.PurePath(lit.replace("\\", "/")).name
        # The simulator runs with cwd = workdir, so a relative file name in the
        # bench resolves there; data/ is where benches are pointed for inputs.
        # The tbf dir and examples/ are never a run's cwd: keying files there
        # (e.g. a tbf_summary.json left by a run started from the tbf dir) made
        # every record depend on unrelated runs.
        for folder in (
            work_p,
            tbf_p / "data",
        ):
            candidate = folder / base_name
            files[rel_key(candidate, root_p)] = sha_file(candidate)
        if ("/" in lit or "\\" in lit) and os.path.isabs(lit):
            files[rel_key(lit, root_p)] = sha_file(lit)

    env = {}
    for key, val in os.environ.items():
        if key.startswith("TBF_MEMO"):
            continue
        if key.startswith("TBF_") or key in ENV_EXACT:
            env[key] = norm_value(val, root_p)

    out = {
        "format": MEMO_FORMAT,
        "tb": tb,
        "sim": dict(sim),
        "generics": generics_out,
        "files": _sorted_dict(files),
        "env": _sorted_dict(env),
        "python": sys.version.split()[0],
        "lib_proven": bool(lib_proven),
    }
    if test_name:
        out["test"] = str(test_name)
    if slice_wholes:
        out["_slice_wholes"] = slice_wholes
    return out


def _under_any(path, roots) -> bool:
    rp = pathlib.Path(_realpath(path))
    for root in roots:
        try:
            rp.relative_to(pathlib.Path(_realpath(root)))
            return True
        except ValueError:
            continue
    return False


def _span(node):
    start = node.lineno
    for dec in getattr(node, "decorator_list", ()):
        lineno = getattr(dec, "lineno", None)
        if lineno is not None:
            start = min(start, lineno)
    end = getattr(node, "end_lineno", None) or node.lineno
    return start, end


def _skeleton_dump(tree) -> str:
    sk = copy.deepcopy(tree)
    for node in ast.walk(sk):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            node.body = [ast.Pass()]
    return ast.dump(sk, include_attributes=False)


def _node_digest(node) -> str:
    return hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()


def _skeleton_digest(tree) -> str:
    return hashlib.sha256(_skeleton_dump(tree).encode()).hexdigest()


def _outermost_defs(tree) -> list:
    """``(start, end, qualname, node)`` for every def not nested in a def.

    Methods count as outermost inside their (possibly nested) classes. Defs
    nested in functions are part of their enclosing def and are not listed,
    so a nested helper can never shadow a top-level function of the same
    name.
    """
    found = []

    def walk(node, classes):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start, end = _span(child)
                found.append((start, end, ".".join(classes + [child.name]), child))
            elif isinstance(child, ast.ClassDef):
                walk(child, classes + [child.name])
            else:
                walk(child, classes)

    walk(tree, [])
    return found


def _digest_disk_get(root, h):
    cache = memo_dir(root) / ".pydigest" / h[:2] / (h + ".json")
    try:
        out = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    if isinstance(out, dict) and out.get("format") == MEMO_FORMAT:
        _AST_CACHE[("dig", h)] = out
        return out
    return None


def _pack_put(pkey, h, digest) -> None:
    if _stat_cache_off():
        return
    with _STAT_LOCK:
        cur = _DIG_PACK.get(pkey)
        if isinstance(cur, (list, tuple)) and len(cur) == 2 and cur[0] == h:
            return
        _DIG_PACK[pkey] = [h, digest]
        _DIG_PACK_STATE["dirty"] = True


def _py_digests(path: pathlib.Path, root) -> dict:
    """Skeleton digest, per-def digests and def spans for one Python file.

    Keyed by the sha256 of the file bytes and cached on disk under
    ``<root>/build/tbf-memo/.pydigest`` so a lookup does not re-parse
    unchanged modules. A later def with the same qualname wins (Python
    semantics for redefinition). Bytes are read only on a digest-cache miss;
    the hash is then recomputed from those bytes.
    """
    _note_stat_root(root)
    h = sha_file(path)
    pkey = _stat_key(path)
    if h != "absent":
        mem = _AST_CACHE.get(("dig", h))
        if mem is not None:
            return mem
        if not _stat_cache_off():
            _load_dig_pack(root)
            ent = _DIG_PACK.get(pkey)
            if isinstance(ent, (list, tuple)) and len(ent) == 2 and ent[0] == h and isinstance(ent[1], dict) \
                    and ent[1].get("format") == MEMO_FORMAT:
                _AST_CACHE[("dig", h)] = ent[1]
                return ent[1]
        disk_hit = _digest_disk_get(root, h)
        if disk_hit is not None:
            _pack_put(pkey, h, disk_hit)
            return disk_hit
    data = pathlib.Path(path).read_bytes()
    h2 = hashlib.sha256(data).hexdigest()
    if h != "absent" and h2 != h:
        _stat_idx_drop(path)
    h = h2
    mem = _AST_CACHE.get(("dig", h))
    if mem is not None:
        _pack_put(pkey, h, mem)
        return mem
    disk_hit = _digest_disk_get(root, h)
    if disk_hit is not None:
        _pack_put(pkey, h, disk_hit)
        return disk_hit
    cache = memo_dir(root) / ".pydigest" / h[:2] / (h + ".json")
    tree = ast.parse(data.decode("utf-8"), filename=str(path))
    defs = {}
    spans = []
    for start, end, qual, node in _outermost_defs(tree):
        defs[qual] = _node_digest(node)
        spans.append([start, end, qual])
    out = {"format": MEMO_FORMAT, "skeleton": _skeleton_digest(tree), "defs": defs, "spans": spans}
    _AST_CACHE[("dig", h)] = out
    _pack_put(pkey, h, out)
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.parent / f".{cache.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        tmp.write_text(json.dumps(out), encoding="utf-8")
        os.replace(tmp, cache)
    except OSError:
        pass
    return out


def _py_funcs_for_calls(dig: dict, calls) -> dict:
    """Map called code objects to the digest of their outermost enclosing def."""
    funcs = {}
    for firstlineno, name in calls:
        if name == "<module>":
            continue
        for start, end, qual in dig["spans"]:
            if start <= firstlineno <= end:
                funcs[qual] = dig["defs"][qual]
                break
    return {k: funcs[k] for k in sorted(funcs)}


class PyTracer:
    def __init__(self, roots: list):
        self.roots = [pathlib.Path(r) for r in roots]
        self._calls = set()
        self._prev_sys = None
        self._prev_thread = None
        self._active = False
        bag = self._calls

        def _hook(frame, event, arg):
            if event == "call":
                bag.add((frame.f_code.co_filename, frame.f_code.co_firstlineno, frame.f_code.co_name))

        self._hook = _hook
        self._prewarm_th = None
        # Python files modified at or after this moment may differ from the
        # code that actually ran; record() refuses them (MemoUncertain).
        self.created_ns = time.time_ns()

    def prewarm(self, root) -> None:
        """Warm ``_py_digests`` for loaded modules under the tracer roots.

        Daemon thread. ``record`` joins it. Cache-only: ``record`` output
        does not depend on whether this ran.
        """
        existing = self._prewarm_th
        if existing is not None and existing.is_alive():
            return

        def _run():
            try:
                _note_stat_root(root)
                root_strs = _tracer_root_strs(self.roots)
                seen = set()
                kept = {}
                for mod in list(sys.modules.values()):
                    file_ = getattr(mod, "__file__", None)
                    if not file_:
                        continue
                    rp = _kept_py(str(file_), root_strs)
                    kept[str(file_)] = rp or False
                    if rp is None or rp in seen:
                        continue
                    seen.add(rp)
                    try:
                        _py_digests(rp, root)
                    except Exception:
                        pass
                self._kept = kept
            except Exception:
                pass

        th = threading.Thread(target=_run, name="tbf-memo-prewarm", daemon=True)
        self._prewarm_th = th
        th.start()

    def start(self) -> None:
        """Record every Python code object that starts running.

        On Python 3.12+ this uses ``sys.monitoring`` PY_START and returns
        DISABLE after the first hit per code object, so the cost is one
        callback per function, not per call. Older Pythons fall back to
        ``sys.setprofile`` / ``threading.setprofile``.
        """
        mon = getattr(sys, "monitoring", None)
        if mon is not None:
            for tool in (getattr(mon, "PROFILER_ID", 2), 3, 4):
                if mon.get_tool(tool) is None:
                    bag = self._calls
                    disable = mon.DISABLE

                    def _start(code, offset):
                        bag.add((code.co_filename, code.co_firstlineno, code.co_name))
                        return disable

                    mon.use_tool_id(tool, "tbf-memo")
                    mon.register_callback(tool, mon.events.PY_START, _start)
                    mon.set_events(tool, mon.events.PY_START)
                    mon.restart_events()
                    self._mon_tool = tool
                    self._active = True
                    return
        self._prev_sys = sys.getprofile()
        getter = getattr(threading, "getprofile", None)
        self._prev_thread = getter() if getter else None
        sys.setprofile(self._hook)
        threading.setprofile(self._hook)
        self._active = True

    def stop(self) -> None:
        if not self._active:
            return
        tool = getattr(self, "_mon_tool", None)
        if tool is not None:
            mon = sys.monitoring
            mon.set_events(tool, 0)
            mon.register_callback(tool, mon.events.PY_START, None)
            mon.free_tool_id(tool)
            self._mon_tool = None
        else:
            sys.setprofile(self._prev_sys)
            threading.setprofile(self._prev_thread)
        self._active = False

    def export(self) -> dict:
        """Raw trace for another process to turn into a pyrec (``from_export``).

        Only names that may be under a tracer root are kept (string test, no
        filesystem calls), so this is cheap at the end of a run.
        """
        root_strs = _tracer_root_strs(self.roots)
        calls = [
            [fn, first, name]
            for fn, first, name in list(self._calls)
            if fn and str(fn).endswith(".py") and _may_be_under(fn, root_strs)
        ]
        mods = []
        for mod in list(sys.modules.values()):
            file_ = getattr(mod, "__file__", None)
            if file_ and str(file_).endswith(".py") and _may_be_under(str(file_), root_strs):
                mods.append(str(file_))
        return {"format": MEMO_FORMAT, "created_ns": self.created_ns, "calls": calls, "modules": sorted(set(mods))}

    @classmethod
    def from_export(cls, data: dict, roots: list) -> "PyTracer":
        if not isinstance(data, dict) or data.get("format") != MEMO_FORMAT:
            raise MemoUncertain("bad trace export")
        tracer = cls(roots)
        try:
            tracer.created_ns = int(data["created_ns"])
            for fn, first, name in data["calls"]:
                tracer._calls.add((str(fn), int(first), str(name)))
            tracer._modules = [str(m) for m in data["modules"]]
        except (KeyError, TypeError, ValueError) as exc:
            raise MemoUncertain(f"bad trace export: {exc}") from exc
        return tracer

    def record(self, root, full_dirs: list = ()) -> dict:
        th = self._prewarm_th
        if th is not None:
            th.join()
        _note_stat_root(root)
        root_p = pathlib.Path(root)
        full = [pathlib.Path(_realpath(p)) for p in full_dirs]
        tracked = set()
        calls_by_file = {}
        root_strs = _tracer_root_strs(self.roots)
        # Same filter results the prewarm thread already computed (cache only).
        verdict_cache = dict(getattr(self, "_kept", None) or {})

        def _keep(filename):
            if not filename or not str(filename).endswith(".py"):
                return False
            hit = verdict_cache.get(filename)
            if hit is None:
                hit = _kept_py(filename, root_strs) or False
                verdict_cache[filename] = hit
            return hit

        for filename, first, name in list(self._calls):
            rp = _keep(filename)
            if not rp:
                continue
            tracked.add(rp)
            calls_by_file.setdefault(rp, set()).add((first, name))
        mod_files = getattr(self, "_modules", None)
        if mod_files is None:
            mod_files = [getattr(mod, "__file__", None) for mod in list(sys.modules.values())]
        for file_ in mod_files:
            if not file_:
                continue
            rp = _keep(str(file_))
            if rp:
                tracked.add(rp)

        out = {}
        # Tracked paths are already real; key them without another realpath.
        # String prefix tests (normcase) instead of PurePath.relative_to: same
        # result, far cheaper on Windows.
        root_real = _realpath(root_p).rstrip("\\/")
        root_norm = os.path.normcase(root_real) + os.sep
        full_norm = [os.path.normcase(str(d)).rstrip("\\/") + os.sep for d in full]

        def _rel_real(path):
            s = str(path)
            if os.path.normcase(s).startswith(root_norm):
                return s[len(root_norm):].replace("\\", "/")
            return "abs:" + s.replace("\\", "/")

        def _in_full(path):
            n = os.path.normcase(str(path))
            return any(n.startswith(d) for d in full_norm)

        keyed = [(_rel_real(path), path) for path in tracked]
        for key, path in sorted(keyed, key=lambda item: item[0]):
            try:
                mtime = os.stat(path).st_mtime_ns
            except OSError as exc:
                raise MemoUncertain(f"python file vanished during run: {key}") from exc
            if mtime >= self.created_ns:
                raise MemoUncertain(f"python file changed during run: {key}")
            if _in_full(path):
                out[key] = {"full": sha_file(path)}
                continue
            dig = _py_digests(path, root_p)
            calls = calls_by_file.get(path, set())
            out[key] = {
                "skeleton": dig["skeleton"],
                "funcs": _py_funcs_for_calls(dig, calls),
            }
        return out


def _tracer_root_strs(roots) -> list:
    out = []
    for r in roots:
        rs = os.path.normcase(_realpath(r))
        out.append(rs.rstrip(os.sep) + os.sep)
    return out


def _root_top_names(root_strs) -> frozenset:
    key = tuple(root_strs)
    hit = _TOP_NAMES.get(key)
    if hit is None:
        names = set()
        for rs in root_strs:
            try:
                names.update(os.path.normcase(n) for n in os.listdir(rs))
            except OSError:
                pass
            names.add(os.path.normcase(os.path.basename(rs.rstrip(os.sep))))
        hit = frozenset(names)
        _TOP_NAMES[key] = hit
    return hit


def _may_be_under(filename, root_strs) -> bool:
    """Cheap pre-filter before any realpath call.

    A module file under a tracer root is imported by name, so its path (raw,
    as Python saw it) either starts with the root or contains a directory or
    file named like an entry at the top of that root (``tbf``,
    ``tbf_cosim``, ...), even when reached through a symlinked directory.
    Everything else (the standard library, site-packages) is skipped
    without touching the filesystem.
    """
    norm = os.path.normcase(os.path.abspath(str(filename)))
    if any(norm.startswith(rs) for rs in root_strs):
        return True
    names = _root_top_names(root_strs)
    parts = norm.replace("\\", "/").split("/")
    return any(part in names for part in parts)


def _kept_py(filename, root_strs):
    """Resolved ``Path`` when ``filename`` is a ``.py`` under ``root_strs``.

    Directory realpath is cached. A symlink is resolved itself; a normal
    file is ``realpath(dir) + basename`` so the result matches ``Path.resolve``.
    """
    if not filename or not str(filename).endswith(".py"):
        return None
    if not _may_be_under(filename, root_strs):
        return None
    realdir = _realpath(os.path.dirname(filename) or ".")
    base = os.path.basename(filename)
    if os.path.islink(filename):
        rp = _realpath(filename)
    else:
        rp = os.path.join(realdir, base)
    norm = os.path.normcase(rp)
    if any(norm.startswith(rs) for rs in root_strs):
        return pathlib.Path(rp)
    return None


def validate_pyrec(pyrec: dict, root) -> tuple:
    _note_stat_root(root)
    root_p = pathlib.Path(root)
    for rel in pyrec:
        info = pyrec[rel]
        if str(rel).startswith("abs:"):
            path = pathlib.Path(str(rel)[4:])
        else:
            path = root_p / rel
        if not path.is_file():
            return False, f"py missing {rel}"
        try:
            if "full" in info:
                digest = sha_file(path)
                if digest != info["full"]:
                    return False, f"py full differs {rel}"
                continue
            dig = _py_digests(path, root_p)
            if dig["skeleton"] != info.get("skeleton"):
                return False, f"skeleton differs {rel}"
            for qual, digest in (info.get("funcs") or {}).items():
                if dig["defs"].get(qual) != digest:
                    return False, f"func {qual} differs {rel}"
        except (SyntaxError, UnicodeError, ValueError) as exc:
            return False, f"syntax {rel}: {exc}"
        except OSError as exc:
            return False, f"py missing {rel}: {exc}"
    return True, ""


def primary_key(sim_name: str, tb: str, generics_norm: dict, src_rels: list, extra: dict | None = None) -> str:
    payload = [
        MEMO_FORMAT,
        sim_name,
        tb,
        sorted(generics_norm.items()),
        sorted(src_rels),
        extra or {},
    ]
    blob = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def memo_dir(root) -> pathlib.Path:
    """``$TBF_MEMO_DIR`` when set, else ``<root>/build/tbf-memo``."""
    override = os.environ.get("TBF_MEMO_DIR", "").strip()
    if override:
        return pathlib.Path(override)
    return pathlib.Path(root) / "build" / "tbf-memo"


def store_path(root, sim_name, pk) -> pathlib.Path:
    return memo_dir(root) / sim_name / (pk[:24] + ".json")


# path -> (stat signature, records). Lets save_record skip re-reading a file
# this process just read and nobody rewrote. Only which records are kept can
# depend on it; every record is still fully validated before a hit.
_REC_CACHE: dict = {}


def _rec_sig(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns if os.name != "nt" else 0)


def load_records(root, sim_name, pk) -> list:
    path = store_path(root, sim_name, pk)
    sig = _rec_sig(path)
    if sig is None:
        return []
    hit = _REC_CACHE.get(str(path))
    if hit is not None and hit[0] == sig:
        return list(hit[1])
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return []
    if not isinstance(data, list):
        return []
    recs = [rec for rec in data if isinstance(rec, dict)]
    _REC_CACHE[str(path)] = (sig, recs)
    return list(recs)


def _json_norm(obj):
    return json.loads(json.dumps(obj, sort_keys=True))


def _static_view(obj):
    """Drop the whole-file hashes kept only for the during-run check."""
    if isinstance(obj, dict) and "_slice_wholes" in obj:
        return {k: v for k, v in obj.items() if k != "_slice_wholes"}
    return obj


def _static_equal(a, b) -> bool:
    try:
        return _json_norm(_static_view(a)) == _json_norm(_static_view(b))
    except (TypeError, ValueError):
        return _static_view(a) == _static_view(b)


def _first_static_diff(old, new) -> str:
    old = _static_view(old or {})
    new = _static_view(new or {})
    if not isinstance(old, dict) or not isinstance(new, dict):
        return "static"
    keys = sorted(set(old) | set(new))
    for key in keys:
        if old.get(key) != new.get(key):
            if key == "files":
                fo = old.get("files") or {}
                fn = new.get("files") or {}
                if isinstance(fo, dict) and isinstance(fn, dict):
                    for fk in sorted(set(fo) | set(fn)):
                        if fo.get(fk) != fn.get(fk):
                            return f"files {fk}"
            return str(key)
    return "static"


def save_record(root, sim_name, pk, record: dict, keep: int = 4) -> pathlib.Path:
    path = store_path(root, sim_name, pk)
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = []
    for rec in load_records(root, sim_name, pk):
        if _static_equal(rec.get("static"), record.get("static")):
            continue
        kept.append(rec)
    records = [record] + kept
    if keep >= 0:
        records = records[:keep]
    payload = json.dumps(records, sort_keys=True, separators=(",", ":"))
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    last_err = None
    for attempt in range(10):
        try:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, path)
            sig = _rec_sig(path)
            if sig is not None:
                _REC_CACHE[str(path)] = (sig, records)
            return path
        except PermissionError as exc:
            last_err = exc
            time.sleep(0.05 * (attempt + 1))
    if last_err:
        raise last_err
    return path


def split_outputs(static: dict, root, workdir, since_ns: int | None = None) -> tuple:
    """Drop workdir files the run itself created or rewrote.

    ``static`` was computed before the run. A workdir file whose hash
    changed during the run, or whose mtime is at or after ``since_ns``
    (``time.time_ns()`` taken before the run, so a byte-identical rewrite
    still counts), is an output (``tbf_summary.json``, a textio log), not
    an input. Returns ``(static_without_outputs, output_keys)``;
    store the keys in the record so ``find_hit`` ignores them next time.
    """
    prefix = rel_key(workdir, root).rstrip("/") + "/"
    files = dict(static.get("files") or {})
    outputs = []
    for key in sorted(files):
        if not key.startswith(prefix):
            continue
        path = pathlib.Path(key[4:]) if key.startswith("abs:") else pathlib.Path(root) / key
        try:
            now = sha_file(path)
        except MemoUncertain:
            now = "dir"
        rewritten = False
        if since_ns is not None:
            try:
                rewritten = path.stat().st_mtime_ns >= since_ns
            except OSError:
                rewritten = False
        if now != files[key] or rewritten:
            outputs.append(key)
            del files[key]
    out = dict(static)
    out["files"] = files
    return out, outputs


def inputs_changed_during_run(static: dict, root, workdir, since_ns) -> list:
    """Keyed non-workdir input files touched at or after ``since_ns``.

    ``static`` was computed after ``since_ns`` was taken. A keyed repo file
    (VHDL, runner, data, generic or literal file outside the workdir) whose
    mtime is at or after ``since_ns``, or that appeared or vanished, may not
    match the hash in the key, so the record must not be stored.
    """
    if since_ns is None:
        return []
    prefix = rel_key(workdir, root).rstrip("/") + "/"
    changed = []
    wholes = static.get("_slice_wholes") or {}
    if not isinstance(wholes, dict):
        wholes = {}
    for key, digest in (static.get("files") or {}).items():
        if key.startswith(prefix):
            continue
        path = pathlib.Path(key[4:]) if key.startswith("abs:") else pathlib.Path(root) / key
        try:
            st = os.stat(path)
        except OSError:
            if digest != "absent":
                changed.append(key)
            continue
        if digest == "absent" or not statmod.S_ISREG(st.st_mode):
            changed.append(key)
            continue
        mtime = st.st_mtime_ns
        # A sliced bench file stores the slice in ``files`` and the whole-file
        # hash in ``_slice_wholes``. The during-run check still compares bytes.
        expect = wholes.get(key, digest)
        if mtime >= since_ns + _MTIME_TICK_NS:
            # Certainly written after the snapshot (even an edit + revert).
            changed.append(key)
        elif mtime >= since_ns - _RACY_NS:
            # File timestamps come from a coarse kernel clock, so a write just
            # after the snapshot can carry an mtime slightly before it.
            # Compare the bytes directly (no stat index).
            try:
                if _hash_open(path) != expect:
                    changed.append(key)
            except OSError:
                changed.append(key)
    return sorted(changed)


def _without(static: dict, keys) -> dict:
    if not keys or not isinstance(static, dict):
        return static
    out = dict(static)
    out["files"] = {k: v for k, v in (static.get("files") or {}).items() if k not in set(keys)}
    return out


def find_hit(records: list, static_now: dict, root) -> tuple:
    if not records:
        return None, "no record"
    diff_reason = None
    validate_reason = None
    for rec in records:
        if not (rec.get("verdict") or {}).get("bench_verdict"):
            if diff_reason is None:
                diff_reason = "record without bench verdict"
            continue
        now = _without(static_now, rec.get("outputs") or [])
        if not _static_equal(rec.get("static"), now):
            if diff_reason is None:
                diff_reason = "static differs: " + _first_static_diff(rec.get("static"), now)
            continue
        ok, why = validate_pyrec(rec.get("pyrec") or {}, root)
        if ok:
            return rec, ""
        if validate_reason is None:
            validate_reason = why or "pyrec differs"
    if validate_reason is not None:
        return None, validate_reason
    return None, diff_reason or "no record"


def make_record(static: dict, pyrec: dict, verdict: dict, outputs: list | None = None) -> dict:
    return {
        "format": MEMO_FORMAT,
        "outputs": list(outputs or []),
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "static": static,
        "pyrec": pyrec,
        "verdict": verdict,
    }


def memo_stats(root) -> dict:
    base = memo_dir(root)
    sims = {}
    if base.is_dir():
        for simdir in sorted(base.iterdir(), key=lambda p: p.name):
            if not simdir.is_dir() or simdir.name.startswith("."):
                continue
            n_files = 0
            n_recs = 0
            total = 0
            for fp in simdir.iterdir():
                if not fp.is_file() or fp.suffix != ".json":
                    continue
                n_files += 1
                try:
                    total += fp.stat().st_size
                except OSError:
                    continue
                try:
                    data = json.loads(fp.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError, UnicodeError):
                    continue
                if isinstance(data, list):
                    n_recs += sum(1 for rec in data if isinstance(rec, dict))
            sims[simdir.name] = {"keys": n_files, "records": n_recs, "bytes": total}
    return {"dir": base.resolve().as_posix(), "sims": sims}


def git_changed(root, ref: str) -> set:
    root_s = os.fspath(pathlib.Path(root))
    commands = [
        ["git", "-C", root_s, "diff", "--name-only", ref, "--"],
        ["git", "-C", root_s, "ls-files", "--others", "--exclude-standard"],
    ]
    names = set()
    for cmd in commands:
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise MemoUncertain(err or f"git exited {proc.returncode}")
        for line in proc.stdout.splitlines():
            rel = line.strip().replace("\\", "/")
            if rel:
                names.add(rel)
    return names


def affected_by(static: dict, pyfiles: list, changed: set) -> list:
    keys = set()
    for key in (static.get("files") or {}):
        if not str(key).startswith("abs:"):
            keys.add(key)
    for rel in pyfiles:
        keys.add(rel)
    return sorted(keys & set(changed))


def all_pyfiles(root) -> list:
    root_p = pathlib.Path(root)
    found = []
    tbf_p = tbf_dir_under(root_p)
    for sub in ("py/tbf", "py/tbf_cosim"):
        base = tbf_p / sub
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [
                d for d in dirnames if d != "__pycache__" and not d.startswith(".")
            ]
            for name in filenames:
                if not name.endswith(".py") or name.startswith("."):
                    continue
                found.append(rel_key(pathlib.Path(dirpath) / name, root_p))
    return sorted(set(found))
