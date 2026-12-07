"""Human-friendly CLI ergonomics: dynamic shell completion, project guides, and typo hints."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import NoReturn

__all__ = [
    "TbfArgumentParser",
    "cmd_env_completion",
    "cmd_internal_complete",
    "complete_entries",
    "complete_words",
    "detect_shell",
    "format_group_guide",
    "format_project_guide",
    "format_verify_guide",
    "install_completion",
    "render_completion_script",
    "safe_console_text",
    "suggest_testbenches",
]

_SIGNOFF_STAGES = ("run", "xsim", "cdc", "chaos", "adequacy", "formal", "fuzz")
_STAGE_DESC = {
    "run": "compile and simulate testbench",
    "xsim": "cross-simulator comparison",
    "cdc": "clock-domain crossing & reset checks",
    "chaos": "power-up / X-prop / RDW stress",
    "adequacy": "fault/mutation adequacy gate",
    "formal": "PSL BMC / k-induction proofs",
    "fuzz": "RTL fuzzing stage",
}
_SOLVERS = ("auto", "z3", "bitwuzla", "cvc5")
_SOLVER_DESC = {
    "auto": "pick best installed SMT solver",
    "z3": "Z3 SMT solver",
    "bitwuzla": "Bitwuzla bit-vector solver",
    "cvc5": "cvc5 SMT solver",
}
_FORMAT_DESC = {
    "human": "compact human summary",
    "card": "rich failure card with try-next hints",
    "llm": "dense token-frugal digest",
    "json": "machine-readable JSON payload",
}
_SIM_DESC = {
    "nvc": "NVC VHDL simulator",
    "ghdl": "GHDL VHDL simulator",
    "forkline": "Forkline native simulator & formal engine",
    "fork": "Fork NVC with tbf_abi_v1",
    "questa": "Questa / ModelSim",
}
_SHELLS = ("bash", "zsh", "fish", "powershell")
_MARKER = "# tbf shell completion"
_SCHEMA_VERSION = 1
_WATCH_SUBDIRS = ("tb", "test", "tests", "sim", "verif", "rtl", "src", "hdl", "examples")
_SKIP_DIR_NAMES = frozenset(
    {"build", "vunit_out", ".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules"}
)

_CHOICE_ERR_RE = re.compile(r"invalid choice:\s*'([^']+)'\s*\(choose from\s+([^)]+)\)")
_UNREC_ERR_RE = re.compile(r"unrecognized arguments:\s*(.+)")
_SUBTEST_RE = re.compile(r'\btbf_(?:run|test)\s*\(\s*"([^"]+)"', re.IGNORECASE)
_ENTITY_IS_RE = re.compile(r"\bentity\s+([a-z][a-z0-9_]*)\s+is\b", re.IGNORECASE)


def _clean_help(text: object) -> str:
    if text is None or text is argparse.SUPPRESS:
        return ""
    return " ".join(str(text).split())


def _subparser_action(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    for action in getattr(parser, "_actions", ()):
        if isinstance(action, argparse._SubParsersAction):
            return action
    return None


def _option_map(parser: argparse.ArgumentParser) -> dict[str, argparse.Action]:
    out: dict[str, argparse.Action] = {}
    for action in getattr(parser, "_actions", ()):
        for opt in action.option_strings:
            out[opt] = action
    return out


def _takes_value(action: argparse.Action) -> bool:
    if action.nargs == 0:
        return False
    return not isinstance(
        action,
        (
            argparse._StoreTrueAction,
            argparse._StoreFalseAction,
            argparse._StoreConstAction,
            argparse._CountAction,
            argparse._HelpAction,
            argparse._VersionAction,
        ),
    )


def _walk_active_parser(
    root: argparse.ArgumentParser,
    tokens: list[str],
) -> tuple[argparse.ArgumentParser, list[argparse.ArgumentParser]]:
    """Follow matched subcommands across ``tokens`` and return ``(leaf, chain)``."""
    active = root
    chain: list[argparse.ArgumentParser] = [root]
    opt_map = _option_map(active)
    expect_val = False
    for tok in tokens:
        if expect_val:
            expect_val = False
            continue
        if tok.startswith("-"):
            if "=" in tok:
                continue
            act = opt_map.get(tok)
            if act is not None and _takes_value(act):
                expect_val = True
            continue
        sub = _subparser_action(active)
        if sub is not None and tok in sub.choices:
            active = sub.choices[tok]
            chain.append(active)
            opt_map = _option_map(active)
    return active, chain


def _non_deprecated_subcommands(sub: argparse._SubParsersAction) -> set[str] | None:
    """Return non-deprecated command names when choice help metadata is attached."""
    actions = getattr(sub, "_choices_actions", ())
    if not actions:
        return None
    kept: set[str] = set()
    for item in actions:
        help_txt = str(getattr(item, "help", "") or "").strip().lower()
        name = str(getattr(item, "dest", "") or "")
        if not name or name.startswith("_") or help_txt.startswith("deprecated"):
            continue
        kept.add(name)
    return kept or None


class TbfArgumentParser(argparse.ArgumentParser):
    """ArgumentParser subclass adding concise 'Did you mean?' hints on typos and clean --help."""

    def parse_known_args(self, args=None, namespace=None):  # type: ignore[override]
        raw = sys.argv[1:] if args is None else list(args)
        self._tbf_raw_args = raw
        return super().parse_known_args(args=args, namespace=namespace)

    def format_help(self) -> str:
        sub = _subparser_action(self)
        if sub is None:
            return super().format_help()
        orig = list(getattr(sub, "_choices_actions", ()) or ())
        deprecated = [
            a
            for a in orig
            if str(getattr(a, "help", "") or "").strip().lower().startswith("deprecated")
        ]
        if not deprecated:
            return super().format_help()
        sub._choices_actions = [a for a in orig if a not in deprecated]  # noqa: SLF001
        try:
            base = super().format_help()
        finally:
            sub._choices_actions = orig  # noqa: SLF001
        names = ", ".join(str(getattr(a, "dest", "")) for a in deprecated if getattr(a, "dest", ""))
        if not names:
            return base
        sep = "" if base.endswith("\n\n") else ("\n" if base.endswith("\n") else "\n\n")
        return (
            f"{base}{sep}"
            "deprecated aliases (still supported; prefer `tbf env` / `tbf gen` / `tbf verify`):\n"
            f"  {names}\n"
        )

    def _suggest_for_error(self, message: str) -> str | None:
        import difflib

        m_choice = _CHOICE_ERR_RE.search(message)
        if m_choice:
            bad = m_choice.group(1)
            raw_choices = [c.strip().strip("'\"") for c in m_choice.group(2).split(",") if c.strip()]
            raw_choices = [c for c in raw_choices if not c.startswith("_")]
            raw_args = list(getattr(self, "_tbf_raw_args", []) or [])
            try:
                idx = raw_args.index(bad)
                prefix = raw_args[:idx]
            except ValueError:
                prefix = raw_args[:-1] if raw_args else []
            leaf, _chain = _walk_active_parser(self, prefix)
            preferred = list(raw_choices)
            sub = _subparser_action(leaf)
            if sub is not None:
                primary = _non_deprecated_subcommands(sub)
                if primary:
                    preferred = [c for c in raw_choices if c in primary]
            matches = difflib.get_close_matches(bad, preferred, n=3, cutoff=0.5)
            if not matches and preferred != raw_choices:
                matches = difflib.get_close_matches(bad, raw_choices, n=3, cutoff=0.5)
            if matches:
                if difflib.SequenceMatcher(None, bad, matches[0]).ratio() >= 0.8:
                    matches = matches[:1]
                if sub is not None:
                    prog_prefix = leaf.prog
                    return ", ".join(f"{prog_prefix} {cand}" for cand in matches)
                return ", ".join(matches)
            return None

        m_unrec = _UNREC_ERR_RE.search(message)
        if m_unrec:
            bad_flags = [tok.split("=", 1)[0] for tok in m_unrec.group(1).split() if tok.startswith("-")]
            if not bad_flags:
                return None
            raw_args = list(getattr(self, "_tbf_raw_args", []) or [])
            _leaf, chain = _walk_active_parser(self, raw_args)
            opts: list[str] = []
            seen: set[str] = set()
            for parser in reversed(chain):
                for action in getattr(parser, "_actions", ()):
                    if action.help == argparse.SUPPRESS:
                        continue
                    for opt in action.option_strings:
                        if opt not in seen:
                            seen.add(opt)
                            opts.append(opt)
            hints: list[str] = []
            for bad_flag in bad_flags:
                cands = difflib.get_close_matches(bad_flag, opts, n=2, cutoff=0.55)
                if cands and difflib.SequenceMatcher(None, bad_flag, cands[0]).ratio() >= 0.8:
                    cands = cands[:1]
                for match in cands:
                    if match not in hints:
                        hints.append(match)
            if hints:
                return ", ".join(hints[:3])
        return None

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self._print_message(f"{self.prog}: error: {message}\n", sys.stderr)
        suggestion = self._suggest_for_error(message)
        if suggestion:
            self._print_message(f"\nDid you mean: {suggestion}?\n", sys.stderr)
        self.exit(2)


def _package_repo_root() -> Path:
    env = os.environ.get("TBF_PROJECT_ROOT", "").strip()
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve().parents[2]
    if here.parent.name == "lib" and (here.parent / "common" / "rtl").is_dir():
        return here.parents[1]
    return here


def _fast_find_workspace_config(start_cwd: Path | None = None) -> Path | None:
    env_cfg = os.environ.get("TBF_CONFIG_FILE", "").strip()
    if env_cfg:
        cfg_p = Path(env_cfg).expanduser()
        if cfg_p.is_file():
            return cfg_p.resolve()
    root_guess = _package_repo_root()
    if os.environ.get("TBF_PROJECT_ROOT"):
        env_cand = root_guess / ".tbf.yaml"
        return env_cand.resolve() if env_cand.is_file() else None
    cur = (start_cwd or Path.cwd()).resolve()
    for folder in (cur, *cur.parents):
        cand = folder / ".tbf.yaml"
        if cand.is_file():
            return cand.resolve()
        if (folder / ".git").exists():
            break
    fallback = root_guess / ".tbf.yaml"
    if fallback.is_file():
        return fallback.resolve()
    return None


def _cache_disabled() -> bool:
    return os.environ.get("TBF_COMPLETE_NO_CACHE", "").strip().lower() in ("1", "true", "yes")


def _completion_cache_dir() -> Path | None:
    if _cache_disabled():
        return None
    custom = os.environ.get("TBF_COMPLETE_CACHE_DIR", "").strip()
    if custom:
        return Path(custom).expanduser()
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            return Path(local_app) / "tbf" / "cache"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        return Path(xdg).expanduser() / "tbf"
    try:
        return Path.home() / ".cache" / "tbf"
    except RuntimeError:
        import tempfile

        return Path(tempfile.gettempdir()) / "tbf-complete"


def _atomic_write_json(target: Path, payload: dict[str, object]) -> None:
    tmp: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _serialize_parser_node(parser: argparse.ArgumentParser) -> dict[str, object]:
    options: list[dict[str, object]] = []
    positionals: list[dict[str, object]] = []
    subcommands: dict[str, dict[str, object]] = {}

    for action in getattr(parser, "_actions", ()):
        if isinstance(action, argparse._SubParsersAction):
            help_map = {
                str(getattr(item, "dest", "") or ""): _clean_help(getattr(item, "help", ""))
                for item in getattr(action, "_choices_actions", ()) or ()
            }
            for name, subp in action.choices.items():
                if str(name).startswith("_"):
                    continue
                h_txt = help_map.get(str(name), "")
                subcommands[str(name)] = {
                    "help": h_txt,
                    "deprecated": h_txt.lower().startswith("deprecated"),
                    "node": _serialize_parser_node(subp),
                }
            continue

        if action.option_strings:
            raw_help = getattr(action, "help", None)
            clean_h = _clean_help(raw_help)
            options.append(
                {
                    "opts": list(action.option_strings),
                    "takes_value": _takes_value(action),
                    "nargs": action.nargs if isinstance(action.nargs, (int, str)) else None,
                    "choices": [str(c) for c in action.choices] if action.choices else None,
                    "help": clean_h,
                    "suppressed": bool(raw_help == argparse.SUPPRESS),
                    "deprecated": "deprecated" in clean_h.lower(),
                }
            )
            continue

        positionals.append(
            {
                "dest": str(action.dest),
                "nargs": action.nargs if isinstance(action.nargs, (int, str)) else None,
                "choices": [str(c) for c in action.choices] if action.choices else None,
                "help": _clean_help(getattr(action, "help", None)),
            }
        )

    return {
        "options": options,
        "positionals": positionals,
        "subcommands": subcommands,
    }


def _cli_schema_signature() -> str:
    from . import __version__

    base_dir = Path(__file__).resolve().parent
    parts = [str(__version__), str(_SCHEMA_VERSION), str(base_dir)]
    for rel in (
        "cli.py",
        "_common.py",
        "ux.py",
        "commands/__init__.py",
        "commands/forkline_cmds.py",
        "commands/forkline_verify_cmds.py",
    ):
        p = base_dir / rel
        try:
            st = p.stat()
            parts.append(f"{rel}:{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            parts.append(f"{rel}:missing")
    return "|".join(parts)


def _load_or_build_schema(parser: argparse.ArgumentParser | None) -> dict[str, object]:
    if parser is not None:
        return _serialize_parser_node(parser)

    import hashlib

    sig = _cli_schema_signature()
    cache_dir = _completion_cache_dir()
    cache_path: Path | None = None
    if cache_dir is not None:
        key = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:16]
        cache_path = cache_dir / f"cli_schema_{key}.json"
        try:
            if cache_path.is_file():
                doc = json.loads(cache_path.read_text(encoding="utf-8"))
                if (
                    isinstance(doc, dict)
                    and doc.get("version") == _SCHEMA_VERSION
                    and doc.get("sig") == sig
                    and isinstance(doc.get("root"), dict)
                ):
                    return doc["root"]
        except (OSError, ValueError):
            pass

    from .cli import build_parser

    root = _serialize_parser_node(build_parser())
    if cache_path is not None:
        _atomic_write_json(cache_path, {"version": _SCHEMA_VERSION, "sig": sig, "root": root})
    return root


def _discover_candidate_benches(start_cwd: Path | None = None) -> list[tuple[str, Path]]:
    from .workspace import discover_benches, load_workspace_config

    cwd = (start_cwd or Path.cwd()).resolve()
    candidates: list[tuple[str, Path]] = []
    seen_low: set[str] = set()
    try:
        ws_cfg = load_workspace_config(cwd)
        for name, path in discover_benches("*", start_cwd=cwd, cfg=ws_cfg):
            low = name.lower()
            if low not in seen_low:
                seen_low.add(low)
                candidates.append((name, path))
    except OSError:
        pass
    try:
        ex_dir = _package_repo_root() / "examples"
        if ex_dir.is_dir():
            for p in sorted(ex_dir.glob("tb_*.vhd")):
                low = p.stem.lower()
                if low not in seen_low:
                    seen_low.add(low)
                    candidates.append((p.stem, p))
    except OSError:
        pass
    candidates.sort(key=lambda item: item[0].lower())
    return candidates


def _collect_watched_dirs(roots: list[Path], benches: list[tuple[str, Path]]) -> list[list[object]]:
    dir_set: set[Path] = set()
    for base in roots:
        try:
            r = base.resolve()
        except OSError:
            continue
        if not r.is_dir():
            continue
        dir_set.add(r)
        try:
            for cur_root, subdirs, _files in os.walk(r):
                subdirs[:] = [d for d in subdirs if d not in _SKIP_DIR_NAMES and not d.startswith(".")]
                dir_set.add(Path(cur_root))
                if len(dir_set) >= 200:
                    break
        except OSError:
            pass
    for _name, p in benches:
        dir_set.add(p.parent)

    watched: list[list[object]] = []
    for d in sorted(dir_set, key=lambda x: x.as_posix()):
        try:
            watched.append([str(d), d.stat().st_mtime_ns])
        except OSError:
            continue
    return watched


def _discover_candidate_benches_cached(start_cwd: Path | None = None) -> list[tuple[str, Path]]:
    cwd = (start_cwd or Path.cwd()).resolve()
    cache_dir = _completion_cache_dir()
    if cache_dir is None:
        return _discover_candidate_benches(cwd)

    import hashlib

    cfg_path = _fast_find_workspace_config(cwd)
    cfg_str = str(cfg_path) if cfg_path is not None else ""
    cfg_stat: list[int] | None = None
    if cfg_path is not None:
        try:
            st_c = cfg_path.stat()
            cfg_stat = [st_c.st_mtime_ns, st_c.st_size]
        except OSError:
            cfg_stat = None

    key_src = "|".join(
        [
            str(cwd),
            os.environ.get("TBF_CONFIG_FILE", ""),
            os.environ.get("TBF_PROJECT_ROOT", ""),
        ]
    )
    key = hashlib.sha256(key_src.encode("utf-8")).hexdigest()[:16]
    cache_path = cache_dir / f"benches_{key}.json"

    try:
        if cache_path.is_file():
            doc = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(doc, dict)
                and doc.get("version") == 1
                and doc.get("cwd") == str(cwd)
                and doc.get("cfg_path") == cfg_str
                and doc.get("cfg_stat") == cfg_stat
            ):
                valid = True
                for item in doc.get("watched_dirs") or []:
                    if not isinstance(item, list) or len(item) != 2:
                        valid = False
                        break
                    d_str, old_ns = item
                    try:
                        if os.stat(str(d_str)).st_mtime_ns != int(old_ns):
                            valid = False
                            break
                    except OSError:
                        valid = False
                        break
                if valid:
                    out: list[tuple[str, Path]] = []
                    for row in doc.get("benches") or []:
                        if not isinstance(row, list) or len(row) != 3:
                            valid = False
                            break
                        bname, pstr, old_pns = row
                        try:
                            if os.stat(str(pstr)).st_mtime_ns != int(old_pns):
                                valid = False
                                break
                        except OSError:
                            valid = False
                            break
                        out.append((str(bname), Path(str(pstr))))
                    if valid:
                        return out
    except (OSError, ValueError, TypeError):
        pass

    candidates = _discover_candidate_benches(cwd)
    roots: list[Path] = [cwd]
    if cfg_path is not None and cfg_path.parent != cwd:
        roots.append(cfg_path.parent)
    ex_dir = _package_repo_root() / "examples"
    if ex_dir.is_dir():
        roots.append(ex_dir)
    watched_dirs = _collect_watched_dirs(roots, candidates)
    bench_rows: list[list[object]] = []
    for name, p in candidates:
        try:
            pm = p.stat().st_mtime_ns
        except OSError:
            pm = 0
        bench_rows.append([name, str(p), pm])
    _atomic_write_json(
        cache_path,
        {
            "version": 1,
            "cwd": str(cwd),
            "cfg_path": cfg_str,
            "cfg_stat": cfg_stat,
            "watched_dirs": watched_dirs,
            "benches": bench_rows,
        },
    )
    return candidates


def suggest_testbenches(tb_name: str, *, start_cwd: Path | None = None, limit: int = 3) -> list[str]:
    """Return close testbench entity matches for a mistyped bench name."""
    import difflib

    raw = str(tb_name or "").strip()
    if not raw:
        return []
    needle = Path(raw.split("::", 1)[0]).stem.lower()
    if not needle:
        return []
    low_to_orig: dict[str, str] = {}
    for name, _p in _discover_candidate_benches_cached(start_cwd):
        low = name.lower()
        if low != needle and low not in low_to_orig:
            low_to_orig[low] = name
    matches = difflib.get_close_matches(needle, list(low_to_orig.keys()), n=limit, cutoff=0.5)
    return [low_to_orig[k] for k in matches]


def _complete_paths(
    cur: str,
    suffixes: tuple[str, ...],
    *,
    start_cwd: Path,
    case_insensitive: bool | None = None,
) -> list[str]:
    raw = cur or ""
    sep_idx = max(raw.rfind("/"), raw.rfind("\\"))
    if sep_idx >= 0:
        sep = raw[sep_idx]
        parent_str = raw[:sep_idx]
        leaf_pref = raw[sep_idx + 1 :]
        dir_prefix = parent_str + sep
        if parent_str == "":
            search_dir = Path(sep)
        elif len(parent_str) == 2 and parent_str[1] == ":" and parent_str[0].isalpha():
            search_dir = Path(parent_str + sep)
        elif Path(parent_str).is_absolute() or (len(parent_str) >= 2 and parent_str[1] == ":" and parent_str[0].isalpha()):
            search_dir = Path(parent_str)
        else:
            search_dir = start_cwd / parent_str.replace("\\", "/")
    else:
        sep = "\\" if os.name == "nt" else "/"
        search_dir = start_cwd
        leaf_pref = raw
        dir_prefix = ""
    if not search_dir.is_dir():
        return []
    ci = (os.name == "nt") if case_insensitive is None else bool(case_insensitive)
    leaf_low = leaf_pref.lower()
    out: list[str] = []
    try:
        entries = sorted(search_dir.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    for entry in entries:
        name = entry.name
        if name.startswith(".") and not leaf_pref.startswith("."):
            continue
        if name in _SKIP_DIR_NAMES:
            continue
        matched = name.lower().startswith(leaf_low) if ci else name.startswith(leaf_pref)
        if not matched:
            continue
        if entry.is_dir():
            out.append(f"{dir_prefix}{name}{sep}")
        elif entry.suffix.lower() in suffixes or any(name.lower().endswith(s) for s in suffixes):
            out.append(f"{dir_prefix}{name}")
    return out[:64]


def _user_local_bin(name: str) -> Path:
    """``~/.local/bin/<name>`` (parenthesized by callers before ``.is_file()``)."""
    return Path.home() / ".local" / "bin" / name


def _tool_on_path_or_home(env_var: str, name: str) -> bool:
    """True if ``$env_var`` is a file, ``name`` is on PATH, or ``~/.local/bin/name`` exists."""
    env = os.environ.get(env_var, "").strip()
    if env and Path(env).is_file():
        return True
    if shutil.which(name):
        return True
    return _user_local_bin(name).is_file()


def _installed_sim_names() -> list[str]:
    found: list[str] = []
    if _tool_on_path_or_home("GHDL", "ghdl"):
        found.append("ghdl")
    if _tool_on_path_or_home("NVC", "nvc"):
        found.append("nvc")
    fork_env = os.environ.get("TBF_FORK_NVC", "").strip()
    if fork_env and Path(fork_env).is_file():
        found.append("fork")
    q_dir = os.environ.get("QUESTA_DIR", "").strip() or os.environ.get("QDIR", "").strip()
    if (q_dir and Path(q_dir).is_dir()) or shutil.which("vsim"):
        found.append("questa")
    fl_env = os.environ.get("FORKLINE", "").strip()
    if (fl_env and Path(fl_env).is_file()) or shutil.which("forkline"):
        found.append("forkline")
    return found or ["nvc", "ghdl", "forkline", "fork", "questa"]


def _complete_comma_list(
    cur: str,
    items: tuple[str, ...] | list[str],
    *,
    extras: tuple[str, ...] = (),
    descriptions: dict[str, str] | None = None,
) -> list[tuple[str, str]]:
    desc_map = descriptions or {}
    if "," not in cur:
        pool = [*extras, *items]
        return [(tok, desc_map.get(tok, "")) for tok in pool if tok.startswith(cur)]
    done_part, last_pref = cur.rsplit(",", 1)
    used = {part.strip().lower() for part in done_part.split(",") if part.strip()}
    return [
        (f"{done_part},{tok}", desc_map.get(tok, ""))
        for tok in items
        if tok.lower() not in used and tok.startswith(last_pref)
    ]


def _resolve_bench_file(tb_name: str, start_cwd: Path) -> Path | None:
    raw = str(tb_name or "").strip().split("::", 1)[0]
    if not raw:
        return None
    cand = Path(raw)
    if cand.suffix.lower() in (".vhd", ".vhdl") or "/" in raw or "\\" in raw:
        if cand.is_absolute():
            return cand if cand.is_file() else None
        if cand.is_file():
            return cand
        rel_norm = start_cwd / raw.replace("\\", "/")
        return rel_norm if rel_norm.is_file() else None
    low = raw.lower()
    for name, path in _discover_candidate_benches_cached(start_cwd):
        if name.lower() == low:
            return path
    return None


def _static_subtests_for_bench(tb_name: str, start_cwd: Path) -> list[str]:
    target = _resolve_bench_file(tb_name, start_cwd)
    if target is None or not target.is_file():
        return []
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found: list[str] = []
    for match in _SUBTEST_RE.finditer(text):
        sub = match.group(1)
        if sub not in found:
            found.append(sub)
    return found


def _extract_balanced_parens(text: str, open_idx: int) -> tuple[str, int] | None:
    depth = 0
    in_dq = False
    in_sq = False
    n = len(text)
    i = open_idx
    while i < n:
        ch = text[i]
        if in_dq:
            if ch == '"':
                in_dq = False
        elif in_sq:
            if ch == "'":
                in_sq = False
        elif ch == '"':
            in_dq = True
        elif ch == "'":
            in_sq = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : i], i
        i += 1
    return None


def _split_top_level_semis(body: str) -> list[str]:
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    in_dq = False
    for ch in body:
        if in_dq:
            buf.append(ch)
            if ch == '"':
                in_dq = False
            continue
        if ch == '"':
            in_dq = True
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == ";" and depth == 0:
            items.append("".join(buf))
            buf.clear()
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def _static_generics_for_bench(tb_name: str, start_cwd: Path) -> list[tuple[str, str]]:
    target = _resolve_bench_file(tb_name, start_cwd)
    if target is None or not target.is_file():
        return []
    try:
        raw = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    cleaned = re.sub(r"--[^\n]*", "", raw)
    target_ent = Path(tb_name.split("::", 1)[0]).stem.lower()
    chosen_span: str | None = None
    for m in _ENTITY_IS_RE.finditer(cleaned):
        ent_name = m.group(1).lower()
        tail = cleaned[m.end() :]
        end_m = re.search(rf"\bend\s+(?:entity\s+)?(?:{re.escape(ent_name)}\b)?\s*;", tail, re.IGNORECASE)
        span = tail[: end_m.start()] if end_m else tail[:1600]
        if ent_name == target_ent:
            chosen_span = span
            break
        if chosen_span is None:
            chosen_span = span
    if not chosen_span:
        return []
    gen_m = re.search(r"\bgeneric\s*\(", chosen_span, re.IGNORECASE)
    if not gen_m:
        return []
    port_m = re.search(r"\bport\s*\(", chosen_span, re.IGNORECASE)
    if port_m and gen_m.start() > port_m.start():
        return []
    extracted = _extract_balanced_parens(chosen_span, gen_m.end() - 1)
    if extracted is None:
        return []
    body, _ = extracted
    out: list[tuple[str, str]] = []
    for decl in _split_top_level_semis(body):
        if ":" not in decl:
            continue
        lhs, rhs = decl.split(":", 1)
        desc = " ".join(rhs.split())
        if len(desc) > 48:
            desc = desc[:45] + "..."
        for raw_name in lhs.split(","):
            gname = raw_name.strip()
            if gname and re.match(r"^[A-Za-z][A-Za-z0-9_]*$", gname):
                out.append((gname, desc))
    return out


def _profiles_in_yaml(yaml_arg: str, start_cwd: Path) -> list[str]:
    if not yaml_arg:
        return []
    cand = Path(yaml_arg).expanduser()
    path = cand if cand.is_absolute() else (start_cwd / cand)
    if not path.is_file():
        return []
    try:
        from .configs.yaml_subset import load_yaml

        data = load_yaml(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    profs = data.get("profiles")
    if not isinstance(profs, dict):
        return []
    return sorted(str(k) for k in profs.keys())


def _complete_option_value(
    opt: str,
    action: dict[str, object],
    val_cur: str,
    *,
    start_cwd: Path,
    selected_tb: str | None = None,
    case_insensitive: bool | None = None,
) -> list[tuple[str, str]]:
    if opt == "--sim":
        sims = _installed_sim_names()
        return [(s, _SIM_DESC.get(s, "")) for s in sims if s.startswith(val_cur)]
    if opt == "--sims":
        return _complete_comma_list(
            val_cur,
            _installed_sim_names(),
            extras=("auto", "all"),
            descriptions=_SIM_DESC,
        )
    if opt == "--stages":
        return _complete_comma_list(
            val_cur,
            _SIGNOFF_STAGES,
            extras=("default", "all"),
            descriptions=_STAGE_DESC,
        )
    if opt == "--solver":
        return [(s, _SOLVER_DESC.get(s, "")) for s in _SOLVERS if s.startswith(val_cur)]
    if opt in ("-g", "--generic"):
        if "=" in val_cur or not selected_tb:
            return []
        pref_low = val_cur.lower()
        return [
            (f"{gname}=", gdesc)
            for gname, gdesc in _static_generics_for_bench(selected_tb, start_cwd)
            if gname.lower().startswith(pref_low)
        ]
    if opt == "--tag":
        from .workspace import load_workspace_config

        try:
            cfg = load_workspace_config(start_cwd)
            tags = sorted({tag for bc in cfg.benches.values() for tag in bc.tags})
            return [(t, "workspace tag") for t in tags if t.startswith(val_cur)]
        except OSError:
            return []
    if opt in ("--dut", "--src", "--formal-vhd", "--dut-file", "--check-assumes"):
        return [
            (p, "")
            for p in _complete_paths(val_cur, (".vhd", ".vhdl"), start_cwd=start_cwd, case_insensitive=case_insensitive)
        ]
    if opt == "--sdc":
        return [(p, "") for p in _complete_paths(val_cur, (".sdc",), start_cwd=start_cwd, case_insensitive=case_insensitive)]
    if opt == "--cov":
        return [
            (p, "")
            for p in _complete_paths(
                val_cur, (".fcov.json", ".ncdb"), start_cwd=start_cwd, case_insensitive=case_insensitive
            )
        ]
    if opt == "--script":
        return [
            (p, "") for p in _complete_paths(val_cur, (".script",), start_cwd=start_cwd, case_insensitive=case_insensitive)
        ]
    if opt in ("--capture", "--trace"):
        return [
            (p, "")
            for p in _complete_paths(
                val_cur,
                (".vcd", ".csv", ".json", ".gtkw"),
                start_cwd=start_cwd,
                case_insensitive=case_insensitive,
            )
        ]
    if opt == "--regs":
        return [
            (p, "")
            for p in _complete_paths(val_cur, (".yaml", ".yml"), start_cwd=start_cwd, case_insensitive=case_insensitive)
        ]
    if opt == "--format":
        choices = action.get("choices")
        fmts = [str(c) for c in choices] if isinstance(choices, list) and choices else ["human", "card", "llm", "json"]
        return [(f, _FORMAT_DESC.get(f, "")) for f in fmts if f.startswith(val_cur)]
    choices = action.get("choices")
    if isinstance(choices, list) and choices:
        return [(str(c), "") for c in choices if str(c).startswith(val_cur)]
    return []


def _schema_opt_map(node: dict[str, object]) -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for act in node.get("options") or []:
        if not isinstance(act, dict):
            continue
        for opt in act.get("opts") or []:
            out[str(opt)] = act
    return out


def _scan_post_cursor_tb(post_tokens: list[str], opt_map: dict[str, dict[str, object]]) -> str | None:
    pending = False
    pending_opt = ""
    first_pos: str | None = None
    for tok in post_tokens:
        if pending:
            if pending_opt == "--tb":
                return tok
            pending = False
            pending_opt = ""
            continue
        if tok.startswith("-"):
            if "=" in tok:
                oname, oval = tok.split("=", 1)
                if oname == "--tb" and oval:
                    return oval
                continue
            act = opt_map.get(tok)
            if act is not None and act.get("takes_value"):
                pending = True
                pending_opt = tok
            continue
        if first_pos is None:
            first_pos = tok
    return first_pos


def _relative_bench_desc(path: Path, cwd: Path) -> str:
    try:
        return path.resolve().relative_to(cwd.resolve()).as_posix()
    except ValueError:
        return path.name


def complete_entries(
    words: list[str],
    cword: int,
    *,
    start_cwd: Path | None = None,
    parser: argparse.ArgumentParser | None = None,
    case_insensitive: bool | None = None,
) -> list[tuple[str, str]]:
    """Return ``(candidate, description)`` pairs for ``words`` at index ``cword``."""
    cwd = (start_cwd or Path.cwd()).resolve()
    active = _load_or_build_schema(parser)
    ci = (os.name == "nt") if case_insensitive is None else bool(case_insensitive)

    idx = max(1, int(cword))
    toks = list(words)
    while len(toks) <= idx:
        toks.append("")
    cur = toks[idx]

    opt_map = _schema_opt_map(active)
    pending: tuple[str, dict[str, object]] | None = None
    pos_seen: list[str] = []
    explicit_tb: str | None = None

    for tok in toks[1:idx]:
        if pending is not None:
            if pending[0] == "--tb":
                explicit_tb = tok
            pending = None
            continue
        if tok.startswith("-"):
            if "=" in tok:
                oname, oval = tok.split("=", 1)
                if oname == "--tb" and oval:
                    explicit_tb = oval
                continue
            act = opt_map.get(tok)
            if act is not None and act.get("takes_value"):
                pending = (tok, act)
            continue
        subs = active.get("subcommands") or {}
        if isinstance(subs, dict) and tok in subs:
            sub_info = subs[tok]
            if isinstance(sub_info, dict) and isinstance(sub_info.get("node"), dict):
                active = sub_info["node"]
                opt_map = _schema_opt_map(active)
                pending = None
                pos_seen = []
                continue
        pos_seen.append(tok)

    selected_tb = explicit_tb or (pos_seen[0] if pos_seen else None)
    if selected_tb is None:
        selected_tb = _scan_post_cursor_tb(toks[idx + 1 :], opt_map)

    if pending is not None and not (pending[1].get("nargs") == "?" and cur.startswith("-")):
        return _complete_option_value(
            pending[0],
            pending[1],
            cur,
            start_cwd=cwd,
            selected_tb=selected_tb,
            case_insensitive=ci,
        )

    if cur.startswith("--") and "=" in cur:
        opt_name, val_cur = cur.split("=", 1)
        act = opt_map.get(opt_name)
        if act is not None and act.get("takes_value"):
            return [
                (f"{opt_name}={val}", desc)
                for val, desc in _complete_option_value(
                    opt_name,
                    act,
                    val_cur,
                    start_cwd=cwd,
                    selected_tb=selected_tb,
                    case_insensitive=ci,
                )
            ]
        return []

    if cur.startswith("-g") and not cur.startswith("--") and len(cur) > 2 and "-g" in opt_map:
        g_cur = cur[3:] if cur.startswith("-g=") else cur[2:]
        g_pref = "-g=" if cur.startswith("-g=") else "-g"
        return [
            (f"{g_pref}{val}", desc)
            for val, desc in _complete_option_value(
                "-g",
                opt_map["-g"],
                g_cur,
                start_cwd=cwd,
                selected_tb=selected_tb,
                case_insensitive=ci,
            )
        ]

    if cur.startswith("-"):
        flags: list[tuple[str, str]] = []
        seen_f: set[str] = set()
        for act in active.get("options") or []:
            if not isinstance(act, dict) or act.get("suppressed") or act.get("deprecated"):
                continue
            help_txt = str(act.get("help") or "")
            for opt in act.get("opts") or []:
                opt_s = str(opt)
                if opt_s.startswith(cur) and opt_s not in seen_f:
                    seen_f.add(opt_s)
                    flags.append((opt_s, help_txt))
        return sorted(flags, key=lambda item: item[0])

    subs = active.get("subcommands") or {}
    if isinstance(subs, dict) and subs:
        non_dep = [
            (name, str(info.get("help") or ""))
            for name, info in subs.items()
            if isinstance(info, dict) and not info.get("deprecated")
        ]
        pool = non_dep or [
            (name, str(info.get("help") or ""))
            for name, info in subs.items()
            if isinstance(info, dict)
        ]
        return sorted([(n, h) for n, h in pool if n.startswith(cur)], key=lambda item: item[0])

    pos_actions = [a for a in (active.get("positionals") or []) if isinstance(a, dict)]
    if not pos_actions:
        return []
    pos_idx = len(pos_seen)
    chosen_pos: dict[str, object] | None = None
    rem = pos_idx
    for pos_act in pos_actions:
        nargs = pos_act.get("nargs")
        if nargs in ("*", "+"):
            chosen_pos = pos_act
            break
        if rem == 0:
            chosen_pos = pos_act
            break
        rem -= 1
    if chosen_pos is None:
        return []

    p_choices = chosen_pos.get("choices")
    if isinstance(p_choices, list) and p_choices:
        return [(str(c), "") for c in p_choices if str(c).startswith(cur)]

    dest = str(chosen_pos.get("dest") or "")
    if dest == "tb":
        if "::" in cur:
            tb_part, sub_pref = cur.split("::", 1)
            subs_list = _static_subtests_for_bench(tb_part, cwd)
            if ci:
                sub_low = sub_pref.lower()
                return [(f"{tb_part}::{name}", "subtest") for name in subs_list if name.lower().startswith(sub_low)]
            return [(f"{tb_part}::{name}", "subtest") for name in subs_list if name.startswith(sub_pref)]
        if cur.endswith(":") and cur.count(":") == 1:
            tb_part = cur[:-1]
            subs_list = _static_subtests_for_bench(tb_part, cwd)
            if subs_list:
                return [(f"{tb_part}::{name}", "subtest") for name in subs_list]
        out: list[tuple[str, str]] = []
        seen_names: set[str] = set()
        if "/" in cur or "\\" in cur or cur.startswith("."):
            for p in _complete_paths(cur, (".vhd", ".vhdl"), start_cwd=cwd, case_insensitive=ci):
                seen_names.add(p)
                out.append((p, ""))
        cur_low = cur.lower()
        for name, path in _discover_candidate_benches_cached(cwd):
            matched = name.lower().startswith(cur_low) if ci else name.startswith(cur)
            if matched and name not in seen_names:
                seen_names.add(name)
                out.append((name, _relative_bench_desc(path, cwd)))
        return out
    if dest in ("dut", "legacy"):
        return [(p, "") for p in _complete_paths(cur, (".vhd", ".vhdl"), start_cwd=cwd, case_insensitive=ci)]
    if dest == "path":
        return [(p, "") for p in _complete_paths(cur, (".vhd", ".vhdl", ".sby"), start_cwd=cwd, case_insensitive=ci)]
    if dest == "results":
        return [(p, "") for p in _complete_paths(cur, (".json",), start_cwd=cwd, case_insensitive=ci)]
    if dest in ("yaml", "profile_yaml"):
        return [(p, "") for p in _complete_paths(cur, (".yaml", ".yml"), start_cwd=cwd, case_insensitive=ci)]
    if dest in ("spec", "flows"):
        return [(p, "") for p in _complete_paths(cur, (".yaml", ".yml", ".py"), start_cwd=cwd, case_insensitive=ci)]
    if dest == "profile" and pos_seen:
        return [(p, "profile") for p in _profiles_in_yaml(pos_seen[0], cwd) if p.startswith(cur)]
    return []


def complete_words(
    words: list[str],
    cword: int,
    *,
    start_cwd: Path | None = None,
    parser: argparse.ArgumentParser | None = None,
    case_insensitive: bool | None = None,
) -> list[str]:
    """Return shell-completion candidates for ``words`` at index ``cword``."""
    return [
        val
        for val, _desc in complete_entries(
            words,
            cword,
            start_cwd=start_cwd,
            parser=parser,
            case_insensitive=case_insensitive,
        )
    ]


def _tokenize_partial_cmdline(text: str, *, shell: str = "") -> tuple[list[str], bool]:
    """Split a partial shell command line into tokens without failing on open quotes."""
    tokens: list[str] = []
    buf: list[str] = []
    has_token = False
    quote: str | None = None
    escaped = False
    ps_mode = shell == "powershell"
    n = len(text)
    i = 0

    while i < n:
        ch = text[i]
        if escaped:
            buf.append(ch)
            has_token = True
            escaped = False
            i += 1
            continue
        if quote == "'":
            if ch == "'":
                if ps_mode and i + 1 < n and text[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                quote = None
            else:
                buf.append(ch)
            has_token = True
            i += 1
            continue
        if quote == '"':
            if ps_mode:
                if ch == "`":
                    escaped = True
                elif ch == '"':
                    quote = None
                else:
                    buf.append(ch)
            else:
                if ch == "\\":
                    escaped = True
                elif ch == '"':
                    quote = None
                else:
                    buf.append(ch)
            has_token = True
            i += 1
            continue
        if ps_mode:
            if ch == "`":
                escaped = True
                has_token = True
                i += 1
                continue
        else:
            if ch == "\\":
                escaped = True
                has_token = True
                i += 1
                continue
        if ch in ("'", '"'):
            quote = ch
            has_token = True
            i += 1
            continue
        if ch in (" ", "\t", "\n"):
            if has_token:
                tokens.append("".join(buf))
                buf.clear()
                has_token = False
            i += 1
            continue
        buf.append(ch)
        has_token = True
        i += 1

    if has_token:
        tokens.append("".join(buf))
    trailing_space = not has_token
    return tokens, trailing_space


def _parse_shell_line(line: str, point: int, *, shell: str = "") -> tuple[list[str], int]:
    """Reconstruct ``(words, cword)`` from line buffer and cursor offset (supports mid-line & PS AST)."""
    past_end = point > len(line)
    clamped = min(max(0, point), len(line))
    prefix = line[:clamped]
    suffix = line[clamped:]

    tokens, trailing_space = _tokenize_partial_cmdline(prefix, shell=shell)
    if past_end:
        trailing_space = True
    if not tokens:
        words: list[str] = ["tbf", ""]
        cword = 1
    else:
        words = list(tokens)
        if trailing_space:
            words.append("")
        cword = max(1, len(words) - 1)

    if suffix:
        rem = suffix
        if not trailing_space:
            k = 0
            while k < len(rem) and not rem[k].isspace():
                k += 1
            rem = rem[k:]
        if rem.strip():
            post_tokens, _ = _tokenize_partial_cmdline(rem, shell=shell)
            words.extend(post_tokens)
    return words, cword


def _trim_bash_wordbreaks(
    cur: str,
    entries: list[tuple[str, str]],
    wordbreaks: str,
) -> list[tuple[str, str]]:
    """Strip prefix up through rightmost non-space ``COMP_WORDBREAKS`` char (Bash ``::`` & ``=`` fix)."""
    breaks = {ch for ch in wordbreaks if not ch.isspace()}
    if not breaks or not cur:
        return entries
    cut = -1
    for i, ch in enumerate(cur):
        if ch in breaks:
            cut = i
    if cut < 0:
        return entries
    pref = cur[: cut + 1]
    trimmed: list[tuple[str, str]] = []
    for val, desc in entries:
        if val.startswith(pref):
            trimmed.append((val[len(pref) :], desc))
        else:
            trimmed.append((val, desc))
    return trimmed


def detect_shell() -> str:
    """Infer user's interactive shell from ``SHELL`` / platform env."""
    env_shell = os.environ.get("SHELL", "").strip()
    if env_shell:
        stem = Path(env_shell).name.lower()
        if "zsh" in stem:
            return "zsh"
        if "fish" in stem:
            return "fish"
        if "pwsh" in stem or "powershell" in stem:
            return "powershell"
        if "bash" in stem:
            return "bash"
    if os.name == "nt" or os.environ.get("PSModulePath"):
        return "powershell"
    return "bash"


def render_completion_script(shell: str) -> str:
    """Render shell completion script delegating dynamically to ``tbf _complete``."""
    name = str(shell or "").strip().lower()
    if name == "bash":
        return (
            f"{_MARKER} (bash)\n"
            "_tbf_complete() {\n"
            "  local line_res\n"
            "  COMPREPLY=()\n"
            '  line_res="$(tbf _complete --shell bash --line "$COMP_LINE" --point "$COMP_POINT" '
            '--wordbreaks "$COMP_WORDBREAKS" "$COMP_CWORD" -- "${COMP_WORDS[@]}" 2>/dev/null)" || return 0\n'
            '  if [[ -n "$line_res" ]]; then\n'
            "    mapfile -t COMPREPLY < <(printf '%s\\n' \"$line_res\")\n"
            "  fi\n"
            "}\n"
            "complete -o default -F _tbf_complete tbf\n"
        )
    if name == "zsh":
        return (
            f"#compdef tbf\n{_MARKER} (zsh)\n"
            "_tbf() {\n"
            "  local -a lines desc_items plain_items\n"
            "  local idx=$(( CURRENT - 1 ))\n"
            "  local line val desc\n"
            '  lines=("${(@f)$(tbf _complete --describe "$idx" -- "${words[@]}" 2>/dev/null)}")\n'
            '  for line in "${lines[@]}"; do\n'
            '    [[ -z "$line" ]] && continue\n'
            "    if [[ \"$line\" == *$'\\t'* ]]; then\n"
            '      val="${line%%$\'\\t\'*}"\n'
            '      desc="${line#*$\'\\t\'}"\n'
            '      desc_items+=("${val//:/\\:}:$desc")\n'
            "    else\n"
            '      plain_items+=("$line")\n'
            "    fi\n"
            "  done\n"
            "  if (( ${#desc_items[@]} > 0 )) || (( ${#plain_items[@]} > 0 )); then\n"
            "    (( ${#desc_items[@]} > 0 )) && _describe -t tbf-commands 'tbf' desc_items\n"
            "    (( ${#plain_items[@]} > 0 )) && compadd -a plain_items\n"
            "  else\n"
            "    _files\n"
            "  fi\n"
            "}\n"
            "if (( $+functions[compdef] )); then\n"
            "  compdef _tbf tbf\n"
            "fi\n"
        )
    if name == "fish":
        return (
            f"{_MARKER} (fish)\n"
            "function __tbf_complete\n"
            "  set -l tokens (commandline -opc)\n"
            "  set -l cur (commandline -ct)\n"
            "  set -l idx (count $tokens)\n"
            "  tbf _complete --describe $idx -- $tokens $cur 2>/dev/null\n"
            "end\n"
            "complete -c tbf -f -a '(__tbf_complete)'\n"
        )
    if name == "powershell":
        return (
            f"{_MARKER} (powershell)\n"
            "Register-ArgumentCompleter -Native -CommandName 'tbf', 'tbf.exe' -ScriptBlock {\n"
            "  param($wordToComplete, $commandAst, $cursorPosition)\n"
            "  $line = $commandAst.Extent.Text\n"
            "  $point = $cursorPosition - $commandAst.Extent.StartOffset\n"
            "  if ($point -gt $line.Length) { $line = $line + (' ' * ($point - $line.Length)) }\n"
            "  $out = & tbf _complete --describe --shell powershell --line $line --point $point 2>$null\n"
            "  foreach ($entry in $out) {\n"
            "    if (-not $entry) { continue }\n"
            '    $parts = $entry -split "`t", 2\n'
            "    $val = $parts[0]\n"
            "    $tip = if ($parts.Count -gt 1 -and $parts[1]) { $parts[1] } else { $val }\n"
            "    $ins = if ($val -match '[\\s,]' -and $val -notmatch \"^'.*'$\") { \"'\" + ($val -replace \"'\", \"''\") + \"'\" } else { $val }\n"
            "    [System.Management.Automation.CompletionResult]::new($ins, $val, 'ParameterValue', $tip)\n"
            "  }\n"
            "}\n"
        )
    raise ValueError(f"unsupported shell {shell!r} (expected one of {', '.join(_SHELLS)})")


def _is_windows_powershell_51() -> bool:
    shell_env = os.environ.get("SHELL", "").strip().lower()
    if "pwsh" in shell_env:
        return False
    psmod = os.environ.get("PSModulePath", "").strip().lower()
    if any(tok in psmod for tok in ("powershell\\7", "powershell/7", "documents\\powershell", "documents/powershell")):
        return False
    if "windowspowershell" in psmod:
        return True
    return os.name == "nt" and not shutil.which("pwsh") and bool(shutil.which("powershell"))


def _windows_documents_dir(root_home: Path) -> Path:
    if os.name == "nt":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:  # type: ignore[attr-defined]
                return Path(buf.value)
        except (OSError, AttributeError, ValueError):
            pass
    return root_home / "Documents"


def _resolve_powershell_profile(root_home: Path, *, explicit_home: bool) -> Path:
    env_prof = os.environ.get("TBF_PWSH_PROFILE", "").strip()
    if env_prof:
        return Path(env_prof).expanduser().resolve()
    docs = _windows_documents_dir(root_home) if (not explicit_home and os.name == "nt") else (root_home / "Documents")
    ps_dir = "WindowsPowerShell" if _is_windows_powershell_51() else "PowerShell"
    return docs / ps_dir / "Microsoft.PowerShell_profile.ps1"


def safe_console_text(text: str, *, encoding: str | None = None) -> str:
    """Return ``text`` downgraded to ASCII punctuation when console encoding cannot represent UTF-8."""
    enc = encoding or getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        normalized = text.replace("\u2014", "--").replace("\u2013", "-").replace("\u2192", "->")
        try:
            return normalized.encode(enc, errors="replace").decode(enc, errors="replace")
        except (UnicodeError, LookupError):
            return normalized.encode("ascii", errors="replace").decode("ascii")


def install_completion(shell: str | None = None, *, home: Path | None = None) -> tuple[str, Path, bool]:
    """Install completion hook idempotently into the user's shell config."""
    sh = str(shell or detect_shell()).strip().lower()
    if sh not in _SHELLS:
        raise ValueError(f"unsupported shell {sh!r} (expected one of {', '.join(_SHELLS)})")
    explicit_home = home is not None
    root_home = (home or Path.home()).resolve()

    if sh == "fish":
        target = root_home / ".config" / "fish" / "completions" / "tbf.fish"
        target.parent.mkdir(parents=True, exist_ok=True)
        script = render_completion_script("fish")
        existing = target.read_text(encoding="utf-8") if target.is_file() else ""
        if existing == script:
            return sh, target, False
        target.write_text(script, encoding="utf-8")
        return sh, target, True

    if sh == "bash":
        target = root_home / ".bashrc"
        snippet = f'{_MARKER}\neval "$(tbf env completion bash)"\n'
    elif sh == "zsh":
        target = root_home / ".zshrc"
        snippet = f'{_MARKER}\neval "$(tbf env completion zsh)"\n'
    else:
        target = _resolve_powershell_profile(root_home, explicit_home=explicit_home)
        snippet = (
            f"{_MARKER}\n"
            "if (Get-Command tbf -ErrorAction SilentlyContinue) "
            "{ tbf env completion powershell | Out-String | Invoke-Expression }\n"
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    existing = target.read_text(encoding="utf-8") if target.is_file() else ""
    if _MARKER in existing:
        return sh, target, False
    sep = "" if (not existing or existing.endswith("\n")) else "\n"
    target.write_text(f"{existing}{sep}\n{snippet}", encoding="utf-8")
    return sh, target, True


def cmd_env_completion(args: argparse.Namespace) -> int:
    """CLI handler for ``tbf env completion [shell] [--install]``."""
    raw_shell = getattr(args, "shell", None)
    want_install = bool(getattr(args, "install", False))
    try:
        sh = str(raw_shell or detect_shell()).strip().lower()
        if want_install:
            sh, dest, changed = install_completion(sh)
            verb = "installed" if changed else "already installed"
            print(safe_console_text(f"tbf: {sh} completion {verb} in {dest}"))
            if sh in ("bash", "zsh"):
                print(safe_console_text(f"  reload now: source {dest}"))
            elif sh == "powershell":
                print(safe_console_text(f'  reload now: . "{dest}"'))
                print("  note: if profile scripts are disabled, run: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned")
            else:
                print("  fish loads completions automatically in new shells")
            return 0
        sys.stdout.write(safe_console_text(render_completion_script(sh)))
        return 0
    except (ValueError, OSError) as exc:
        print(f"tbf: completion: {exc}", file=sys.stderr)
        return 2


def cmd_internal_complete(raw_args: list[str], *, start_cwd: Path | None = None) -> int:
    """Fast internal handler for ``tbf _complete [opts] <cword> -- <words...>``."""
    describe = False
    shell = ""
    comp_line: str | None = None
    comp_point: int | None = None
    wordbreaks = ":="

    i = 0
    n = len(raw_args)
    while i < n:
        tok = raw_args[i]
        if tok == "--describe":
            describe = True
            i += 1
        elif tok == "--shell" and i + 1 < n:
            shell = raw_args[i + 1].strip().lower()
            i += 2
        elif tok == "--line" and i + 1 < n:
            comp_line = raw_args[i + 1]
            i += 2
        elif tok == "--point" and i + 1 < n:
            try:
                comp_point = int(raw_args[i + 1])
            except ValueError:
                comp_point = None
            i += 2
        elif tok == "--wordbreaks" and i + 1 < n:
            wordbreaks = raw_args[i + 1]
            i += 2
        else:
            break

    rem = raw_args[i:]
    if not rem and comp_line is None:
        return 0

    words: list[str]
    cword: int
    if comp_line is not None and comp_line != "":
        pt = comp_point if comp_point is not None else len(comp_line)
        words, cword = _parse_shell_line(comp_line, pt, shell=shell)
    else:
        if not rem:
            return 0
        try:
            cword = int(rem[0])
        except ValueError:
            return 0
        words = rem[2:] if rem[1:2] == ["--"] else rem[1:]

    ci_arg: bool | None = True if shell == "powershell" else None
    try:
        entries = complete_entries(words, cword, start_cwd=start_cwd, case_insensitive=ci_arg)
    except Exception:  # noqa: BLE001
        return 0

    if shell == "bash":
        cur = words[cword] if 0 <= cword < len(words) else ""
        entries = _trim_bash_wordbreaks(cur, entries, wordbreaks)

    if not entries:
        return 0

    lines: list[str] = []
    for val, desc in entries:
        if describe and desc:
            clean_d = desc.replace("\t", " ").replace("\n", " ").strip()
            lines.append(f"{val}\t{clean_d}")
        else:
            lines.append(val)
    sys.stdout.write(safe_console_text("\n".join(lines) + "\n"))
    return 0


def _recent_failing_bench(root: Path) -> tuple[str, str | None] | None:
    run_base = root / "build" / "tbf-run"
    if not run_base.is_dir():
        return None
    newest_mtime = -1.0
    newest: tuple[str, str | None] | None = None
    try:
        for sum_path in run_base.glob("*/*/tbf_summary.json"):
            try:
                st = sum_path.stat()
            except OSError:
                continue
            if st.st_mtime <= newest_mtime:
                continue
            try:
                doc = json.loads(sum_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            totals = doc.get("totals")
            failures = int((totals or {}).get("failures") or 0) if isinstance(totals, dict) else 0
            result = str(doc.get("result") or "").upper()
            if failures > 0 or result == "FAIL" or doc.get("error"):
                newest_mtime = st.st_mtime
                tb_name = sum_path.parent.name
                sim_name = str(doc.get("sim") or sum_path.parent.parent.name or "") or None
                newest = (tb_name, sim_name)
    except OSError:
        return None
    return newest


def _quick_workspace_snapshot(start_cwd: Path | None = None) -> dict[str, object]:
    from tbf_cosim.sims import available_sims, get_sim

    from .forkline_native import find_smt_solver
    from .workspace import discover_benches, find_workspace_config, load_workspace_config

    cwd = (start_cwd or Path.cwd()).resolve()
    cfg_path = find_workspace_config(cwd)
    ws_cfg = load_workspace_config(cwd)
    try:
        benches = discover_benches("*", start_cwd=cwd, cfg=ws_cfg)
    except OSError:
        benches = []

    sims: list[str] = []
    try:
        sims.extend(available_sims())
    except (OSError, RuntimeError):
        pass
    forkline_ready = False
    try:
        forkline_ready = get_sim("forkline").available()
    except (OSError, RuntimeError, KeyError):
        pass
    if forkline_ready and "forkline" not in sims:
        sims.append("forkline")

    solver, _ = find_smt_solver()

    non_tb_vhd: Path | None = None
    if not benches:
        for pat in ("*.vhd", "*.vhdl", "rtl/*.vhd", "src/*.vhd", "hdl/*.vhd"):
            for cand in sorted(cwd.glob(pat)):
                low = cand.stem.lower()
                if not (low.startswith("tb_") or low.endswith("_tb")):
                    non_tb_vhd = cand
                    break
            if non_tb_vhd is not None:
                break

    return {
        "cwd": cwd,
        "ws_root": ws_cfg.root,
        "cfg_path": cfg_path,
        "benches": benches,
        "sims": sims,
        "forkline_ready": forkline_ready,
        "solver": solver,
        "sample_dut": non_tb_vhd,
        "recent_fail": _recent_failing_bench(ws_cfg.root),
    }


def _c(code: str, text: str, color: bool) -> str:
    return f"\033[{code}m{text}\033[0m" if color else text


def _rel_display(path: Path | None, cwd: Path, fallback: str) -> str:
    if path is None:
        return fallback
    try:
        return path.relative_to(cwd).as_posix()
    except ValueError:
        return path.name


def format_project_guide(*, start_cwd: Path | None = None, color: bool = False) -> str:
    """Render a concise, project-aware quickstart & recommended-command guide for ``tbf``."""
    from . import __version__

    snap = _quick_workspace_snapshot(start_cwd)
    benches: list[tuple[str, Path]] = snap["benches"]  # type: ignore[assignment]
    sims: list[str] = snap["sims"]  # type: ignore[assignment]
    cfg_path: Path | None = snap["cfg_path"]  # type: ignore[assignment]
    cwd: Path = snap["cwd"]  # type: ignore[assignment]
    forkline_ready: bool = bool(snap["forkline_ready"])
    solver: str | None = snap["solver"]  # type: ignore[assignment]
    recent_fail: tuple[str, str | None] | None = snap["recent_fail"]  # type: ignore[assignment]
    sample_dut: Path | None = snap["sample_dut"]  # type: ignore[assignment]

    lines: list[str] = [
        _c("1", f"tbf {__version__} — zero-config VHDL verification", color),
    ]
    sim_label = ", ".join(sims) if sims else "none found"
    if solver:
        sim_label += f" + {solver}"
    cfg_label = ".tbf.yaml" if cfg_path else "no .tbf.yaml"
    lines.append(f"  workspace: {cfg_label} | benches={len(benches)} | sims={sim_label}")
    lines.append("")

    recs: list[tuple[str, str]] = []
    if cfg_path is None:
        recs.append(("tbf gen init", "scan VHDL files and create a starter .tbf.yaml"))
    if recent_fail is not None:
        ftb, fsim = recent_fail
        tri_flag = "--sim forkline " if forkline_ready else (f"--sim {fsim} " if fsim else "")
        recs.append((f"tbf run {ftb} {tri_flag}--triage".strip(), f"localize recent failure in {ftb}"))
    if benches:
        tb0 = benches[0][0]
        if cfg_path is not None and len(benches) > 1:
            recs.append((f"tbf run {tb0}", "compile & run with automatic VHDL DAG resolution"))
            recs.append(("tbf run --discover --format card", f"run all {len(benches)} discovered testbenches"))
        else:
            recs.append((f"tbf run {tb0}", "compile & run testbench"))
        recs.append((f"tbf run {tb0} --watch", "re-run live as VHDL files change"))
        if cfg_path is not None and len(benches) > 1:
            recs.append(("tbf signoff --discover --affected-since HEAD~1", "gate modified benches (run, xsim, cdc, chaos, adequacy, formal)"))
        else:
            recs.append((f"tbf signoff {tb0}", "full sequential verification gate"))
    elif sample_dut is not None:
        rel_dut = _rel_display(sample_dut, cwd, sample_dut.name)
        recs.append((f"tbf gen tb {rel_dut}", f"scaffold a starter testbench for {sample_dut.stem}"))
        recs.append(("tbf env sims", "check available simulators and paths"))
    else:
        recs.append(("tbf run tb_tbf_core", "run bundled smoke testbench"))
        recs.append(("tbf env doctor", "check installed simulators, SMT solvers, and native ABI"))

    lines.append(_c("1;36", "Recommended commands:", color))
    for cmd_txt, desc in recs[:5]:
        pad = " " * max(2, 52 - len(cmd_txt))
        lines.append(f"  {_c('32', cmd_txt, color)}{pad}# {desc}")

    lines.append("")
    lines.append(_c("1", "Core commands:", color))
    lines.append("  run | signoff | verify | gen | flow | configs | env | daemon | cosim")
    lines.append("  tip: tbf env completion --install   (enable shell <Tab> completion)")
    lines.append("       tbf --help                     (full CLI usage & flags)")
    return "\n".join(lines)


def format_verify_guide(*, start_cwd: Path | None = None, color: bool = False) -> str:
    """Render a categorized guide of ``tbf verify`` capabilities."""
    snap = _quick_workspace_snapshot(start_cwd)
    benches: list[tuple[str, Path]] = snap["benches"]  # type: ignore[assignment]
    tb = benches[0][0] if benches else "<tb>"

    examples = [
        (f"tbf verify signoff {tb}", "composite run+xsim+cdc+chaos+adequacy+formal"),
        (f"tbf verify cdc {tb}", "static CDC & async-reset glitch check (forkline)"),
        (f"tbf verify chaos {tb} --rdw", "CoW power-up / X-prop / BRAM collision check"),
        ("tbf verify formal --psl --prove", "native PSL BMC / k-induction"),
    ]

    lines: list[str] = [
        _c("1", "tbf verify — deep VHDL verification & debugging suites", color),
        "",
        "  Sign-Off & Cross-Sim : signoff | xsim | gate | bisect",
        "  Static & CoW Engines : cdc | chaos | fault | fuzz | metamorphic",
        "  Formal & Equivalence : formal | eq | close",
        "  Debug & Synthesis    : whatif | rewind | slice | diff | fix | mine | probe | cover | shrink",
        "",
        _c("1;36", "Quick examples:", color),
    ]
    for ex_cmd, ex_desc in examples:
        pad = " " * max(2, 46 - len(ex_cmd))
        lines.append(f"  {_c('32', ex_cmd, color)}{pad}# {ex_desc}")
    lines.extend(
        [
            "",
            "  tip: tbf verify <subcommand> --help  (or press <Tab> after `tbf verify `)",
        ]
    )
    return "\n".join(lines)


def format_group_guide(group: str, *, start_cwd: Path | None = None, color: bool = False) -> str:
    """Render a project-aware quickstart guide for bare ``tbf <group>`` invocations."""
    grp = str(group or "").strip().lower()
    if grp == "verify":
        return format_verify_guide(start_cwd=start_cwd, color=color)

    snap = _quick_workspace_snapshot(start_cwd)
    benches: list[tuple[str, Path]] = snap["benches"]  # type: ignore[assignment]
    sims: list[str] = snap["sims"]  # type: ignore[assignment]
    cwd: Path = snap["cwd"]  # type: ignore[assignment]
    sample_dut: Path | None = snap["sample_dut"]  # type: ignore[assignment]
    tb = benches[0][0] if benches else "<tb>"
    dut_arg = _rel_display(sample_dut, cwd, "<dut.vhd>")

    if grp == "gen":
        lines = [
            _c("1", "tbf gen — scaffold testbenches, configs, PSL, and reg packages", color),
            "",
            "  Workspace & TB       : init | tb | shadow",
            "  Monitors & Registers : rig | regs | psl | signals",
            "",
            _c("1;36", "Quick examples:", color),
        ]
        examples = [
            ("tbf gen init", "scan VHDL files and generate starter .tbf.yaml"),
            (f"tbf gen tb {dut_arg}", "scaffold a zero-config VHDL testbench"),
            ("tbf gen rig <rig.yaml>", "generate TB + monitor from rig.yaml"),
            ("tbf gen regs <map.regs.yaml>", "generate register VHDL package & self-tests"),
        ]
    elif grp == "env":
        sim_label = ", ".join(sims) if sims else "none found"
        lines = [
            _c("1", f"tbf env — inspect simulators, caches, sources, and shell completion (sims={sim_label})", color),
            "",
            "  Diagnostics          : doctor | sims | sources | cache",
            "  Shell Integration    : completion",
            "",
            _c("1;36", "Quick examples:", color),
        ]
        examples = [
            ("tbf env doctor", "check simulators, SMT solvers, viewers, and native ABI"),
            ("tbf env sims", "list detected VHDL simulators and paths"),
            (f"tbf env sources {tb}", "print resolved VHDL compile order for testbench"),
            ("tbf env completion --install", "install dynamic <Tab> completion into your shell"),
        ]
    elif grp == "configs":
        lines = [
            _c("1", "tbf configs — generic profiles, sweeps, and matrix runs", color),
            "",
            "  Subcommands          : show | sweep | run",
            "",
            _c("1;36", "Quick examples:", color),
        ]
        examples = [
            ("tbf configs show <profiles.yaml> <profile>", "print resolved generic overrides"),
            ("tbf configs sweep <profiles.yaml>", "expand constrained generic sweep matrix"),
            (f"tbf configs run {tb} <profiles.yaml>", "run testbench across all config profiles"),
        ]
    elif grp == "cosim":
        lines = [
            _c("1", "tbf cosim — Python/VHDL co-simulation server", color),
            "",
            "  Subcommands          : serve",
            "",
            _c("1;36", "Quick examples:", color),
        ]
        examples = [
            ("tbf cosim serve --handlers <mod.py>", "answer co-sim RPC calls until BYE or idle"),
            ("tbf cosim serve --help", "show transport & timeout flags"),
        ]
    else:
        return format_project_guide(start_cwd=start_cwd, color=color)

    for ex_cmd, ex_desc in examples:
        pad = " " * max(2, 46 - len(ex_cmd))
        lines.append(f"  {_c('32', ex_cmd, color)}{pad}# {ex_desc}")
    lines.extend(
        [
            "",
            f"  tip: tbf {grp} <subcommand> --help  (or press <Tab> after `tbf {grp} `)",
        ]
    )
    return "\n".join(lines)
