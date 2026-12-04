"""Generate a VHDL rig from a short rig.yaml description."""

from __future__ import annotations

import math
import re
import sys
from copy import deepcopy
from pathlib import Path

from tbf.configs.yaml_subset import load_yaml
from tbf.scaffold import (
    _find_assign,
    _paren_block,
    _scan_end,
    _split_depth,
    _split_names,
    _strip_comments,
    parse_entity,
)

_TOP_KEYS = {
    "rig",
    "dut",
    "clocks",
    "resets",
    "signals",
    "map",
    "endpoints",
    "monitors",
    "taps",
    "instances",
    "assign",
    "regs",
    "vhdl_pkgs",
    "signals_file",
    "signal_list",
    "user_use",
}
_EP_TYPES = {"pin_drv", "pin_mon", "uart", "wb", "axil", "apb", "axis_src", "axis_sink", "rmii", "custom"}
_MON_KINDS = {"forbid", "window", "cycle_time", "stable", "pulse_width", "quiet_window", "sig", "glitch"}
_BARE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_USER_DECL_BEGIN = "-- tbf:user_decls_begin"
_USER_DECL_END = "-- tbf:user_decls_end"
_USER_CODE_BEGIN = "-- tbf:user_code_begin"
_USER_CODE_END = "-- tbf:user_code_end"


class RiggenError(ValueError):
    pass


def repo_root() -> Path:
    from tbf_cosim.sims import repo_root as _root
    return _root()


def _resolve_file(text: str, base_dir: Path | None = None) -> str:
    root = repo_root()
    if text.startswith("{tbf}/"):
        from tbf_cosim.sims import tbf_lib_dir

        p = tbf_lib_dir() / text[len("{tbf}/"):]
    else:
        p = Path(text)
    if not p.is_absolute():
        if base_dir is not None and (base_dir / p).exists():
            p = base_dir / p
        else:
            p = root / p
    return str(p.resolve())


def sources(yaml_path: str | Path) -> list[str]:
    """Absolute VHDL files required to elaborate the rig, in compile order."""
    yp = Path(yaml_path).resolve()
    spec = _load(yp)
    out: list[str] = []
    for pkg in spec.get("vhdl_pkgs") or []:
        f = _resolve_file(str(pkg), yp.parent)
        if f not in out:
            out.append(f)
    for ep in spec.get("endpoints") or []:
        if str(ep.get("type", "")) == "custom":
            for raw in ep.get("files") or []:
                f = _resolve_file(str(raw), yp.parent)
                if f not in out:
                    out.append(f)
    for item in spec.get("instances") or []:
        for f in _files_of(item, "instance", yp.parent):
            if f not in out:
                out.append(f)
    for f in _dut_files(spec, yp):
        if f not in out:
            out.append(f)
    return out


def _extract_block(text: str, begin_marker: str, end_marker: str) -> str | None:
    i = text.find(begin_marker)
    if i < 0:
        return None
    j = text.find(end_marker, i + len(begin_marker))
    if j < 0:
        return None
    return text[i : j + len(end_marker)]


def splice_user_blocks(generated: str, existing: str) -> str:
    """Preserve content inside tbf:user_decls/user_code markers when regenerating."""
    out = generated
    for b_mk, e_mk in ((_USER_DECL_BEGIN, _USER_DECL_END), (_USER_CODE_BEGIN, _USER_CODE_END)):
        saved = _extract_block(existing, b_mk, e_mk)
        fresh = _extract_block(out, b_mk, e_mk)
        if saved is not None and fresh is not None:
            out = out.replace(fresh, saved, 1)
    return out


def apply_clock_overrides(spec: dict, clocks: dict[str, dict]) -> dict:
    """Deep-copy a rig spec and overlay clock fields.

    An overlay that sets ``period_ps`` drops ``period_ns`` (and the other
    way around) so a clock has one period. ``ppm`` and ``phase_ps`` merge
    onto the existing clock.
    """
    out = deepcopy(spec)
    current = out.setdefault("clocks", {})
    if not isinstance(current, dict):
        raise RiggenError("clocks must be a mapping")
    for name, overlay in clocks.items():
        if name not in current or not isinstance(current[name], dict):
            raise RiggenError(f"clock {name} is not in the rig")
        if not isinstance(overlay, dict):
            raise RiggenError(f"clock {name}: overlay must be a mapping")
        clk = dict(current[name])
        clk.update(overlay)
        if "period_ps" in overlay:
            clk.pop("period_ns", None)
        if "period_ns" in overlay:
            clk.pop("period_ps", None)
        current[name] = clk
    return out


def generate(yaml_path: str | Path, clocks: dict | None = None) -> str:
    """Render a rig. ``clocks`` overlays named entries in the yaml ``clocks:`` map."""
    path = Path(yaml_path)
    spec = _load(path)
    if clocks:
        spec = apply_clock_overrides(spec, clocks)
    ent, defaults = _dut(spec, path)
    return _render(spec, ent, defaults, path.resolve())


def write_rig(yaml_path: str | Path, out_path: str | Path, clocks: dict | None = None) -> Path:
    """Generate a rig and splice preserved user blocks if ``out_path`` exists."""
    dest = Path(out_path)
    text = generate(yaml_path, clocks=clocks)
    if dest.is_file():
        text = splice_user_blocks(text, dest.read_text(encoding="utf-8", errors="replace"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    return dest


def emit_psl(yaml_path) -> str:
    """PSL comments for rig monitors. ``yaml_path`` is a path or an already loaded spec."""
    if isinstance(yaml_path, dict):
        spec = yaml_path
        label = "<spec>"
    else:
        path = Path(yaml_path)
        spec = _load(path)
        label = path.resolve().as_posix()
    _check_mons(spec)
    return _render_psl(spec, label)


def cmd_riggen(args) -> int:
    raw = getattr(args, "yaml", None) or getattr(args, "input", None)
    if not raw:
        print("tbf: gen psl needs a rig.yaml", file=sys.stderr)
        return 2
    path = Path(raw)
    emit = bool(getattr(args, "emit_psl", False)) or getattr(args, "gen_cmd", None) == "psl"
    out = getattr(args, "out", None) or getattr(args, "o", None)
    try:
        text = emit_psl(path) if emit else generate(path)
    except RiggenError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if getattr(args, "check", False) and not emit:
        return 0
    if out:
        dest = Path(out)
        if not emit and dest.is_file():
            text = splice_user_blocks(text, dest.read_text(encoding="utf-8", errors="replace"))
        dest.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


def _load(yaml_path: str | Path) -> dict:
    path = Path(yaml_path)
    try:
        spec = load_yaml(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RiggenError(str(exc)) from exc
    if not isinstance(spec, dict):
        raise RiggenError("rig.yaml must be a mapping")
    for key in spec:
        if key not in _TOP_KEYS:
            raise RiggenError(f"unknown key {key}")
    if "rig" not in spec or "dut" not in spec:
        raise RiggenError("rig and dut are required")
    dut = spec["dut"]
    if not isinstance(dut, dict) or "entity" not in dut or "files" not in dut:
        raise RiggenError("dut needs entity and files")
    return spec


def _dut_files(spec: dict, yaml_path: Path) -> list[str]:
    return _files_of(spec["dut"], "dut", yaml_path.resolve().parent)


def _files_of(block: dict, what: str, base_dir: Path | None = None) -> list[str]:
    out: list[str] = []
    if not isinstance(block, dict) or "entity" not in block or "files" not in block:
        raise RiggenError(f"{what} needs entity and files")
    for item in block["files"]:
        out.append(_resolve_file(str(item), base_dir))
    return out


def _dut(spec: dict, yaml_path: Path):
    files = _dut_files(spec, yaml_path)
    missing = [f for f in files if not Path(f).is_file()]
    if missing:
        raise RiggenError("missing DUT file " + missing[0])
    text = "\n".join(Path(f).read_text(encoding="utf-8") for f in files)
    name = str(spec["dut"]["entity"])
    try:
        ent = parse_entity(text, name)
    except ValueError as exc:
        raise RiggenError(str(exc)) from exc
    known_g = {g.name.lower(): g for g in ent.generics}
    gens = spec["dut"].get("generics") or {}
    if not isinstance(gens, dict):
        raise RiggenError("dut.generics must be a mapping")
    for key in gens:
        if key.lower() not in known_g:
            raise RiggenError(f"unknown generic {key}")
    known_p = {p.name.lower(): p for p in ent.ports}
    mapping = spec.get("map") or {}
    if not isinstance(mapping, dict):
        raise RiggenError("map must be a mapping")
    for key in mapping:
        if key.lower() not in known_p:
            raise RiggenError(f"unknown port {key}")
    defaults = _port_defaults(text, ent.name)
    mapped = {k.lower() for k in mapping}
    for port in ent.ports:
        if port.mode == "in" and port.name.lower() not in mapped and port.name.lower() not in defaults:
            raise RiggenError(f"unmapped input {port.name}")
    _check_eps(spec)
    _check_mons(spec)
    _check_instances(spec, yaml_path.resolve().parent)
    return ent, defaults


def _instance_entity(item: dict, base_dir: Path | None = None):
    files = _files_of(item, "instance", base_dir)
    missing = [f for f in files if not Path(f).is_file()]
    if missing:
        raise RiggenError("missing instance file " + missing[0])
    text = "\n".join(Path(f).read_text(encoding="utf-8") for f in files)
    try:
        ent = parse_entity(text, str(item["entity"]))
    except ValueError as exc:
        raise RiggenError(str(exc)) from exc
    return ent, _port_defaults(text, ent.name)


def _check_instances(spec: dict, base_dir: Path | None = None) -> None:
    names: set[str] = set()
    items = spec.get("instances") or []
    if not isinstance(items, list):
        raise RiggenError("instances must be a list")
    for item in items:
        if not isinstance(item, dict) or "name" not in item:
            raise RiggenError("instance missing name")
        name = str(item["name"])
        if name in names:
            raise RiggenError(f"duplicate instance {name}")
        names.add(name)
        ent, defaults = _instance_entity(item, base_dir)
        known_g = {g.name.lower() for g in ent.generics}
        for key in item.get("generics") or {}:
            if key.lower() not in known_g:
                raise RiggenError(f"unknown generic {key} on instance {name}")
        mapping = item.get("map") or {}
        known_p = {p.name.lower() for p in ent.ports}
        for key in mapping:
            if key.lower() not in known_p:
                raise RiggenError(f"unknown port {key} on instance {name}")
        mapped = {k.lower() for k in mapping}
        for port in ent.ports:
            if port.mode == "in" and port.name.lower() not in mapped and port.name.lower() not in defaults:
                raise RiggenError(f"unmapped input {port.name} on instance {name}")
    assign = spec.get("assign") or []
    if not isinstance(assign, list):
        raise RiggenError("assign must be a list")
    for line in assign:
        if "<=" not in str(line):
            raise RiggenError(f"assign needs a concurrent assignment: {line}")


def _port_defaults(text: str, entity: str) -> set[str]:
    cleaned = _strip_comments(text)
    found: set[str] = set()
    for match_name in (entity,):
        hits = list(re.finditer(r"(?i)\bentity\s+([A-Za-z_]\w*)\s+is\b", cleaned))
        chosen = None
        for hit in hits:
            if hit.group(1).lower() == match_name.lower():
                chosen = hit
                break
        if chosen is None:
            return found
        body = cleaned[chosen.end():_scan_end(cleaned, chosen.end())]
        block = _paren_block(body, "port")
        if block is None:
            return found
        for raw in _split_depth(block, ";"):
            split = _split_names(raw)
            if split is None:
                continue
            names = [n.strip() for n in _split_depth(split[0], ",") if n.strip()]
            if _find_assign(split[1]) is not None:
                for name in names:
                    found.add(name.lower())
    return found


def _check_eps(spec: dict) -> None:
    for ep in spec.get("endpoints") or []:
        kind = str(ep.get("type", ""))
        if kind not in _EP_TYPES:
            raise RiggenError(f"unknown endpoint type {kind}")
        if "name" not in ep:
            raise RiggenError("endpoint missing name")


def _check_mons(spec: dict) -> None:
    for mon in spec.get("monitors") or []:
        if not isinstance(mon, dict) or "name" not in mon:
            raise RiggenError("monitor missing name")
        if "kind" not in mon:
            raise RiggenError(f"monitor {mon['name']} missing kind")
        kind = str(mon.get("kind", ""))
        if kind not in _MON_KINDS:
            raise RiggenError(f"unknown monitor kind {kind}")
        if kind == "forbid" and ("clk" not in mon or "cond" not in mon):
            raise RiggenError(f"forbid {mon['name']} needs clk and cond")
        if kind == "glitch" and "sig" not in mon:
            raise RiggenError(f"glitch {mon['name']} needs sig")
        if kind == "quiet_window":
            if "trigger" not in mon or "sig" not in mon:
                raise RiggenError(f"quiet_window {mon['name']} needs trigger and sig")
            if _quiet_ns(mon) is None:
                raise RiggenError(f"quiet_window {mon['name']} needs t_quiet_ns, t_quiet, or quiet_ns")
        if kind == "sig":
            window = mon.get("window")
            ok = (
                "clk" in mon
                and "en" in mon
                and "data" in mon
                and "window" in mon
                and isinstance(window, int)
                and not isinstance(window, bool)
                and window > 0
            )
            if not ok:
                raise RiggenError(f"sig {mon['name']} needs clk, en, data and window")


def _vhdl_generic(name: str, value) -> tuple[str, str]:
    if isinstance(value, bool):
        return "boolean", "true" if value else "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return "integer", str(value)
    if isinstance(value, float):
        return "real", repr(value)
    text = str(value)
    if text.endswith((" ns", " ps", " us", " ms", " sec")):
        return "time", text
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return "string", text if text[0] == '"' else '"' + text[1:-1] + '"'
    return "string", '"' + text.replace('"', '""') + '"'


def _ps(period_ns, ppm) -> int:
    scale = 1.0 + float(ppm) / 1e6
    return int(round(float(period_ns) * 1000.0 * scale))


def _clock_period_ps(name: str, clk: dict) -> int:
    """Clock period in picoseconds from period_ps or period_ns, with optional ppm."""
    has_ps = clk.get("period_ps") is not None
    has_ns = clk.get("period_ns") is not None
    if has_ps and has_ns:
        raise RiggenError(f"clock {name}: set period_ps or period_ns, not both")
    ppm = clk.get("ppm", 0)
    if has_ps:
        scale = 1.0 + float(ppm) / 1e6
        return int(round(float(clk["period_ps"]) * scale))
    return _ps(clk.get("period_ns", 10), ppm)


def _clk_of(spec: dict, item: dict) -> str:
    if item.get("clk"):
        return str(item["clk"])
    clocks = list((spec.get("clocks") or {}).keys())
    if len(clocks) == 1:
        return clocks[0]
    raise RiggenError("endpoint needs clk")


def _init(typ: str, init) -> str:
    if init is None:
        return ""
    text = str(init)
    low = typ.replace(" ", "").lower()
    if low == "std_logic" and text.strip("'") in ("0", "1"):
        return " := '" + text.strip("'") + "'"
    return " := " + text


def _render(spec: dict, ent, defaults: set[str], yaml_path: Path) -> str:
    rig = str(spec["rig"])
    gens = spec["dut"].get("generics") or {}
    clocks = spec.get("clocks") or {}
    resets = spec.get("resets") or {}
    signals = spec.get("signals") or {}
    mapping = spec.get("map") or {}
    endpoints = spec.get("endpoints") or []
    monitors = spec.get("monitors") or []
    taps = spec.get("taps") or []
    base_dir = yaml_path.resolve().parent

    declared: dict[str, str] = {}
    for name in clocks:
        declared[name] = f"  signal {name} : std_logic := '0';"
    for name, rst in resets.items():
        active = str(rst.get("active", "1")).strip("'\"")
        idle = "0" if active == "1" else "1"
        declared[name] = f"  signal {name} : std_logic := '{idle}';"
    for ep in endpoints:
        kind = ep["type"]
        if kind in ("pin_drv", "pin_mon") and ep.get("width") is not None:
            width = int(ep["width"])
            sig = str(ep["signal"])
            init = ep.get("init")
            extra = ""
            if init is not None:
                extra = " := " + str(init)
            declared[sig] = f"  signal {sig} : std_logic_vector({width - 1} downto 0){extra};"
        if kind == "uart":
            for side in ("tx", "rx"):
                if side in ep:
                    declared.setdefault(str(ep[side]), f"  signal {ep[side]} : std_logic := '1';")
        if kind == "wb":
            declared.setdefault(str(ep["m2s"]), f"  signal {ep['m2s']} : t_tbf_wb_m2s;")
            declared.setdefault(str(ep["s2m"]), f"  signal {ep['s2m']} : t_tbf_wb_s2m;")
        if kind == "axil":
            declared.setdefault(str(ep["m2s"]), f"  signal {ep['m2s']} : t_tbf_axil_m2s;")
            declared.setdefault(str(ep["s2m"]), f"  signal {ep['s2m']} : t_tbf_axil_s2m;")
        if kind == "apb":
            declared.setdefault(str(ep["m2s"]), f"  signal {ep['m2s']} : t_tbf_apb_m2s;")
            declared.setdefault(str(ep["s2m"]), f"  signal {ep['s2m']} : t_tbf_apb_s2m;")
        if kind in ("axis_src", "axis_sink"):
            for bit in ("tvalid", "tready", "tlast"):
                if bit in ep:
                    declared.setdefault(str(ep[bit]), f"  signal {ep[bit]} : std_logic := '0';")
            if "tdata" in ep:
                width = int(ep.get("width", 8))
                declared.setdefault(
                    str(ep["tdata"]),
                    f"  signal {ep['tdata']} : std_logic_vector({width - 1} downto 0);",
                )
        if kind == "rmii":
            if "rxd" in ep:
                declared.setdefault(str(ep["rxd"]), '  signal %s : std_logic_vector(1 downto 0) := "00";' % ep["rxd"])
            if "txd" in ep:
                declared.setdefault(str(ep["txd"]), '  signal %s : std_logic_vector(1 downto 0) := "00";' % ep["txd"])
            if "crs_dv" in ep:
                declared.setdefault(str(ep["crs_dv"]), "  signal %s : std_logic := '0';" % ep["crs_dv"])
            if "tx_en" in ep:
                declared.setdefault(str(ep["tx_en"]), "  signal %s : std_logic := '0';" % ep["tx_en"])
        if kind == "custom":
            for sname, sinfo in (ep.get("signals") or {}).items():
                if isinstance(sinfo, dict):
                    styp = str(sinfo.get("type", "std_logic"))
                    sinit = _init(styp, sinfo.get("init"))
                else:
                    styp = str(sinfo)
                    sinit = ""
                declared.setdefault(str(sname), f"  signal {sname} : {styp}{sinit};")
    for name, info in signals.items():
        typ = str(info.get("type", "std_logic"))
        declared[name] = f"  signal {name} : {typ}{_init(typ, info.get('init'))};"
    for port in ent.ports:
        if port.name not in declared:
            target = None
            for key, dest in mapping.items():
                if key.lower() == port.name.lower() and str(dest) != "open":
                    target = str(dest).split("(")[0].strip()
                    break
            if target and target not in declared and target.replace("_", "").isalnum():
                extra = ""
                low = port.type.replace(" ", "").lower()
                if low == "std_logic":
                    extra = " := '0'"
                declared[target] = f"  signal {target} : {port.type}{extra};"

    for item in spec.get("instances") or []:
        iport = _instance_entity(item, base_dir)[0].ports
        for port in iport:
            for key, dest in (item.get("map") or {}).items():
                if key.lower() != port.name.lower() or str(dest) == "open":
                    continue
                target = str(dest).split("(")[0].strip()
                if target and target not in declared and target.replace("_", "").isalnum():
                    extra = " := '0'" if port.type.replace(" ", "").lower() == "std_logic" else ""
                    declared[target] = f"  signal {target} : {port.type}{extra};"

    lines: list[str] = []
    lines.append("--" + "-" * 80)
    lines.append(f"-- Generated by tbf riggen from {yaml_path.as_posix()}")
    lines.append("--" + "-" * 80)
    lines.append("library ieee;")
    lines.append("use ieee.std_logic_1164.all;")
    lines.append("")
    lines.append("library tbf;")
    lines.append("use tbf.tbf_pkg.all;")
    lines.append("use tbf.tbf_evt_pkg.all;")
    lines.append("use tbf.tbf_mon_pkg.all;")
    lines.append("use tbf.tbf_ep_pkg.all;")
    lines.append("use tbf.tbf_ep_pin_pkg.all;")
    lines.append("use tbf.tbf_ep_uart_pkg.all;")
    lines.append("use tbf.tbf_ep_wb_pkg.all;")
    lines.append("use tbf.tbf_ep_axil_pkg.all;")
    lines.append("use tbf.tbf_ep_apb_pkg.all;")
    lines.append("use tbf.tbf_ep_axis_pkg.all;")
    lines.append("use tbf.tbf_ep_rmii_pkg.all;")
    lines.append("use tbf.tbf_wb_pkg.all;")
    lines.append("use tbf.tbf_axil_pkg.all;")
    lines.append("use tbf.tbf_apb_pkg.all;")
    lines.append("use tbf.tbf_rig_pkg.all;")
    extra_uses: list[str] = []
    for item in spec.get("user_use") or []:
        u = str(item).strip().rstrip(";")
        clause = f"{u};" if u.lower().startswith(("use ", "library ")) else f"use {u};"
        if clause not in extra_uses:
            extra_uses.append(clause)
    for ep in endpoints:
        if str(ep.get("type", "")) == "custom":
            for item in ep.get("use") or []:
                u = str(item).strip().rstrip(";")
                clause = f"{u};" if u.lower().startswith(("use ", "library ")) else f"use {u};"
                if clause not in extra_uses:
                    extra_uses.append(clause)
    lines.extend(extra_uses)
    lines.append("")
    lines.append(f"entity {rig} is")
    lines.append("  generic (")
    lines.append('    g_SCRIPT : string := "rig.script"')
    for name, value in gens.items():
        typ, lit = _vhdl_generic(name, value)
        lines[-1] += ";"
        lines.append(f"    {name} : {typ} := {lit}")
    if any(str(mon.get("kind", "")) == "sig" for mon in monitors):
        lines[-1] += ";"
        lines.append("    g_SIG_STOP : integer := -1")
    lines.append("  );")
    lines.append(f"end entity {rig};")
    lines.append("")
    lines.append(f"architecture sim of {rig} is")
    for decl in declared.values():
        lines.append(decl)
    lines.append("  " + _USER_DECL_BEGIN)
    lines.append("  " + _USER_DECL_END)
    lines.append("begin")
    lines.append("")
    for name, clk in clocks.items():
        period = _clock_period_ps(name, clk)
        phase = int(clk.get("phase_ps") or 0)
        if phase:
            lines.append(f"  {name}_gen : process")
            lines.append("  begin")
            lines.append(f"    wait for {phase} ps;")
            lines.append(f"    tbf_clk_gen({name}, {period} ps);")
            lines.append("  end process;")
        else:
            lines.append(f"  {name}_gen : tbf_clk_gen({name}, {period} ps);")
    lines.append("")
    for name, rst in resets.items():
        active = str(rst.get("active", "1")).strip("'\"")
        cycles = int(rst.get("cycles", 4))
        rst_clk = _clk_of(spec, rst)
        lines.append(f"  {name}_gen : process")
        lines.append("  begin")
        lines.append(f"    tbf_reset({name}, {rst_clk}, {cycles}, '{active}');")
        lines.append("    wait;")
        lines.append("  end process;")
    lines.append("")
    gmap = ""
    if gens:
        pairs = ", ".join(f"{name} => {name}" for name in gens)
        gmap = f" generic map ({pairs})"
    lines.append(f"  u_dut : entity work.{ent.name}{gmap}")
    lines.append("    port map (")
    ports_out = []
    for port in ent.ports:
        dest = None
        for key, value in mapping.items():
            if key.lower() == port.name.lower():
                dest = str(value)
                break
        if dest is None:
            continue
        ports_out.append(f"      {port.name} => {dest}")
    for i, row in enumerate(ports_out):
        comma = "," if i + 1 < len(ports_out) else ""
        lines.append(row + comma)
    lines.append("    );")
    lines.append("")
    for item in spec.get("instances") or []:
        igens = item.get("generics") or {}
        igmap = ""
        if igens:
            pairs = ", ".join(f"{k} => {_vhdl_generic(k, v)[1]}" for k, v in igens.items())
            igmap = f" generic map ({pairs})"
        lines.append(f"  u_{item['name']} : entity work.{item['entity']}{igmap}")
        lines.append("    port map (")
        rows = [f"      {k} => {v}" for k, v in (item.get("map") or {}).items()]
        for i, row in enumerate(rows):
            lines.append(row + ("," if i + 1 < len(rows) else ""))
        lines.append("    );")
        lines.append("")
    for stmt in spec.get("assign") or []:
        text = str(stmt).strip().rstrip(";")
        lines.append(f"  {text};")
    if spec.get("assign"):
        lines.append("")
    for ep in endpoints:
        lines.extend(_ep_lines(spec, ep))
    lines.append("")
    for mon in monitors:
        lines.append("  " + _mon_call(mon))
    lines.append("")
    sig_taps = [t for t in taps if "path" not in t]
    ext_taps = [t for t in taps if "path" in t]
    for tap in sig_taps:
        lines.extend(_tap_lines(tap))
    if ext_taps:
        lines.extend(_ext_taps_block(spec, rig, ext_taps))
    lines.append("  " + _USER_CODE_BEGIN)
    lines.append("  " + _USER_CODE_END)
    lines.append("")
    lines.append("  p_Main : process")
    lines.append("  begin")
    lines.append(f'    tbf_init("{rig}");')
    lines.append("    tbf_rig_run(g_SCRIPT, tbf_ep_kick_sig, tbf_ep_done_sig);")
    lines.append("    tbf_finish;")
    lines.append("    wait;")
    lines.append("  end process p_Main;")
    lines.append("")
    lines.append("end architecture sim;")
    lines.append("")
    return "\n".join(lines)


def _ep_lines(spec: dict, ep: dict) -> list[str]:
    kind = ep["type"]
    name = str(ep["name"])
    if kind == "pin_drv":
        clk = _clk_of(spec, ep)
        return [f'  {name}_drv : tbf_ep_pin_drv("{name}", {clk}, {ep["signal"]}, tbf_ep_done_sig);']
    if kind == "pin_mon":
        clk = _clk_of(spec, ep)
        return [f'  {name}_mon : tbf_ep_pin_mon("{name}", {clk}, {ep["signal"]}, tbf_ep_done_sig);']
    if kind == "uart":
        clk = _clk_of(spec, ep)
        bit_ps = int(round(float(ep["bit_time_ns"]) * 1000.0))
        return [
            f'  {name}_tx_ep : tbf_ep_uart_tx("{name}_tx", {clk}, {ep["tx"]}, {bit_ps} ps, tbf_ep_done_sig);',
            f'  {name}_rx_ep : tbf_ep_uart_rx("{name}_rx", {clk}, {ep["rx"]}, {bit_ps} ps, tbf_ep_done_sig);',
        ]
    if kind == "wb":
        clk = _clk_of(spec, ep)
        timeout = int(ep.get("timeout_cycles", 64))
        return [
            f'  {name}_ep : tbf_ep_wb("{name}", {clk}, {ep["m2s"]}, {ep["s2m"]}, tbf_ep_done_sig, {timeout});'
        ]
    if kind == "axil":
        clk = _clk_of(spec, ep)
        timeout = int(ep.get("timeout_cycles", 64))
        return [
            f'  {name}_ep : tbf_ep_axil("{name}", {clk}, {ep["m2s"]}, {ep["s2m"]}, tbf_ep_done_sig, {timeout});'
        ]
    if kind == "apb":
        clk = _clk_of(spec, ep)
        timeout = int(ep.get("timeout_cycles", 64))
        return [
            f'  {name}_ep : tbf_ep_apb("{name}", {clk}, {ep["m2s"]}, {ep["s2m"]}, tbf_ep_done_sig, {timeout});'
        ]
    if kind == "custom":
        out: list[str] = []
        call = ep.get("call")
        if call:
            calls = call if isinstance(call, list) else [call]
            for c in calls:
                stmt = str(c).strip()
                if stmt and not stmt.endswith(";"):
                    stmt += ";"
                out.append(f"  {stmt}")
        proc = ep.get("process")
        if proc:
            lines_p = proc if isinstance(proc, list) else str(proc).splitlines()
            for pl in lines_p:
                out.append(f"  {pl}" if not str(pl).startswith("  ") else str(pl))
        return out
    if kind == "axis_src":
        clk = _clk_of(spec, ep)
        thr = int(ep.get("throttle_pct", 0))
        return [
            "  {n}_ep : tbf_ep_axis_src(\"{n}\", {clk}, {tv}, {tr}, {td}, {tl}, tbf_ep_done_sig, {th});".format(
                n=name, clk=clk, tv=ep["tvalid"], tr=ep["tready"], td=ep["tdata"], tl=ep["tlast"], th=thr
            )
        ]
    if kind == "axis_sink":
        clk = _clk_of(spec, ep)
        thr = int(ep.get("throttle_pct", 0))
        return [
            "  {n}_ep : tbf_ep_axis_sink(\"{n}\", {clk}, {tv}, {tr}, {td}, {tl}, tbf_ep_done_sig, {th});".format(
                n=name, clk=clk, tv=ep["tvalid"], tr=ep["tready"], td=ep["tdata"], tl=ep["tlast"], th=thr
            )
        ]
    clk = _clk_of(spec, ep)
    ipg = int(ep.get("ipg_dibits", 48))
    return [
        f'  {name}_tx_ep : tbf_ep_rmii_tx("{name}_tx", {clk}, {ep["rxd"]}, {ep["crs_dv"]}, tbf_ep_done_sig, {ipg});',
        f'  {name}_rx_ep : tbf_ep_rmii_rx("{name}_rx", {clk}, {ep["txd"]}, {ep["tx_en"]}, tbf_ep_done_sig);',
    ]


def _cyc(value) -> str:
    """A cycle count: an integer, or a VHDL expression over the rig generics."""
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    text = str(value).strip()
    if not text:
        raise RiggenError("empty cycle count")
    return text


def _ns(value) -> str:
    return f"{int(value)} ns"


def _time_expr(value, default: str = "0 ns") -> str:
    if value is None:
        return default
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{int(value)} ns"
    text = str(value).strip()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(fs|ps|ns|us|ms|s|sec)", text, re.IGNORECASE)
    if m:
        unit = m.group(2).lower()
        return f"{m.group(1)} {'sec' if unit == 's' else unit}"
    if text.isdigit():
        return f"{int(text)} ns"
    return text


def _quiet_ns(mon: dict):
    """Quiet time in ns, or None when the monitor does not name one."""
    if mon.get("t_quiet_ns") is not None:
        return int(mon["t_quiet_ns"])
    if mon.get("quiet_ns") is not None:
        return int(mon["quiet_ns"])
    raw = mon.get("t_quiet")
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    text = str(raw).strip().split()[0]
    return int(float(text))


def _psl_ident(name: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_]", "_", str(name))
    text = re.sub(r"_+", "_", text).strip("_")
    if not text or text[0].isdigit():
        text = "p_" + text
    return text or "p_mon"


def _int_lit(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        return int(value.strip())
    return None


def _period_ns(clk: dict) -> float | None:
    if not isinstance(clk, dict):
        return None
    if clk.get("period_ns") is not None:
        return float(clk["period_ns"])
    if clk.get("period_ps") is not None:
        return float(clk["period_ps"]) / 1000.0
    return None


def _clock_for(spec: dict, mon: dict, prefer: str | None = None) -> str | None:
    clocks = spec.get("clocks") or {}
    if mon.get("clk") and str(mon["clk"]) in clocks:
        return str(mon["clk"])
    if prefer and str(prefer) in clocks:
        return str(prefer)
    if mon.get("clk"):
        return str(mon["clk"])
    names = list(clocks.keys())
    return str(names[0]) if names else None


def _ns_to_cycles(ns: float, period_ns: float) -> int:
    if period_ns <= 0:
        return 1
    return max(1, math.ceil(float(ns) / float(period_ns) - 1e-12))


def _forbid_body(cond) -> str:
    text = str(cond).strip()
    if _BARE_IDENT.match(text):
        return f"not ({text} = '1')"
    return f"not ({text})"


def _render_psl(spec: dict, label: str) -> str:
    """VHDL-2008 PSL comments. One default-clock line per clock that has a property."""
    groups: dict[str, list[str]] = {}
    order: list[str] = []
    loose: list[str] = []

    def add(clk: str | None, line: str) -> None:
        if not clk:
            loose.append(line)
            return
        if clk not in groups:
            order.append(clk)
            groups[clk] = []
        groups[clk].append(line)

    clocks = spec.get("clocks") or {}
    for mon in spec.get("monitors") or []:
        kind = str(mon.get("kind", ""))
        name = _psl_ident(mon["name"])
        if kind == "forbid":
            clk = _clock_for(spec, mon)
            add(clk, f"-- psl {name} : assert always {_forbid_body(mon['cond'])};")
        elif kind == "window" and "min_cycles" in mon:
            clk = _clock_for(spec, mon)
            lo = _int_lit(mon.get("min_cycles"))
            hi = _int_lit(mon.get("max_cycles"))
            if lo is None or hi is None:
                add(clk, f"-- window {name}: min_cycles/max_cycles are not integer literals; skipped")
                continue
            if hi < lo:
                hi = lo
            trig = mon.get("trigger", "trigger")
            resp = mon.get("response", "response")
            add(
                clk,
                f"-- psl {name} : assert always (rose({trig}) -> next[{lo} to {hi}] ({resp} = '1'));",
            )
        elif kind == "window":
            t_min = float(mon.get("t_min_ns", 0))
            t_max = float(mon.get("t_max_ns", t_min))
            clk = _clock_for(spec, mon, prefer=str(mon.get("trigger") or ""))
            period = _period_ns(clocks.get(clk) or {}) if clk else None
            trig = mon.get("trigger", "trigger")
            resp = mon.get("response", "response")
            if period:
                lo = 1 if t_min <= 0 else _ns_to_cycles(t_min, period)
                hi = max(lo, _ns_to_cycles(t_max, period))
                add(clk, f"-- window {name}: t_min_ns={t_min:g} t_max_ns={t_max:g} period_ns={period:g}")
                add(
                    clk,
                    f"-- psl {name} : assert always (rose({trig}) -> next[{lo} to {hi}] ({resp} = '1'));",
                )
            else:
                add(
                    clk,
                    f"-- window {name}: t_min_ns={t_min:g} t_max_ns={t_max:g} (no clock period; cycle bounds not taken from ns)",
                )
                if clk:
                    add(
                        clk,
                        f"-- psl {name} : assert always (rose({trig}) -> next[1 to 1] ({resp} = '1'));",
                    )
        elif kind == "stable":
            clk = _clock_for(spec, mon)
            sig = mon.get("sig", "sig")
            qual = mon.get("qualifier", "qualifier")
            add(clk, f"-- psl {name} : assert always ({qual} = '1' -> stable({sig}));")
        elif kind == "quiet_window":
            ns = _quiet_ns(mon)
            clk = _clock_for(spec, mon)
            period = _period_ns(clocks.get(clk) or {}) if clk else None
            trig = mon.get("trigger", "trigger")
            sig = mon.get("sig", "sig")
            if period and ns is not None:
                n = _ns_to_cycles(ns, period)
                add(clk, f"-- quiet_window {name}: t_quiet_ns={ns:g} period_ns={period:g} cycles={n}")
            else:
                n = 1
                add(
                    clk,
                    f"-- quiet_window {name}: t_quiet_ns={ns} (no clock period; using 1 cycle)",
                )
            add(clk, f"-- psl {name} : assert always (rose({trig}) -> next[1 to {n}] (stable({sig})));")
        elif kind in ("cycle_time", "pulse_width", "sig", "glitch"):
            add(None, f"-- skipped {kind} {name} (no PSL)")

    lines = [f"-- Generated PSL from {label}"]
    for clk in order:
        lines.append(f"-- psl default clock is rising_edge({clk});")
        lines.extend(groups[clk])
    lines.extend(loose)
    lines.append("")
    return "\n".join(lines)


def _mon_call(mon: dict) -> str:
    kind = mon["kind"]
    name = mon["name"]
    if kind == "forbid":
        return f'tbf_mon_forbid("{name}", {mon["clk"]}, {mon["cond"]});'
    if kind == "glitch":
        mw = _time_expr(mon.get("min_width") if mon.get("min_width") is not None else mon.get("min_width_ns"), default="0 ns")
        cd = "true" if mon.get("check_delta", True) else "false"
        return f'tbf_mon_glitch("{name}", {mon["sig"]}, {mw}, {cd});'
    if kind == "window":
        if "min_cycles" in mon:
            return (
                f'tbf_mon_window("{name}", {mon["clk"]}, {mon["trigger"]}, {mon["response"]}, '
                f'{_cyc(mon["min_cycles"])}, {_cyc(mon["max_cycles"])});'
            )
        return (
            f'tbf_mon_window("{name}", {mon["trigger"]}, {mon["response"]}, '
            f'{_ns(mon["t_min_ns"])}, {_ns(mon["t_max_ns"])});'
        )
    if kind == "cycle_time":
        return f'tbf_mon_cycle_time("{name}", {mon["sig"]}, {_ns(mon["min_ns"])}, {_ns(mon["max_ns"])});'
    if kind == "stable":
        return f'tbf_mon_stable("{name}", {mon["sig"]}, {mon["qualifier"]});'
    if kind == "quiet_window":
        return f'tbf_mon_quiet_window("{name}", {mon["trigger"]}, {mon["sig"]}, {_ns(_quiet_ns(mon))});'
    if kind == "sig":
        skip = int(mon.get("skip", 0))
        return (
            f'tbf_mon_sig("{name}", {mon["clk"]}, {mon["en"]}, {mon["data"]}, '
            f'{int(mon["window"])}, {skip}, g_SIG_STOP);'
        )
    return f'tbf_mon_pulse_width("{name}", {mon["sig"]}, {_ns(mon["min_ns"])}, {_ns(mon["max_ns"])});'


def _tap_lines(tap: dict) -> list[str]:
    name = str(tap["name"])
    sig = str(tap["signal"])
    return [
        f"  p_tap_{name} : process",
        "    variable prev : std_logic := '0';",
        "  begin",
        "    loop",
        f"      wait on {sig};",
        f"      if prev /= '1' and {sig} = '1' then",
        f'        tbf_evt_post("{name}", "rise", 0);',
        f"      elsif prev /= '0' and {sig} = '0' then",
        f'        tbf_evt_post("{name}", "fall", 0);',
        "      end if;",
        f"      prev := {sig};",
        "    end loop;",
        "  end process;",
        "",
    ]


def _ext_taps_block(spec: dict, rig: str, ext_taps: list[dict]) -> list[str]:
    decls: list[str] = ["  b_taps : block"]
    body: list[str] = ["  begin"]
    for tap in ext_taps:
        name = str(tap["name"])
        raw_path = str(tap["path"]).strip()
        abs_path = raw_path if raw_path.startswith(".") else f".{rig}.{raw_path}"
        typ = str(tap.get("type", "std_logic")).strip()
        low = typ.replace(" ", "").lower()
        alias = f"a_tap_{name}"
        decls.append(f"    alias {alias} is << signal {abs_path} : {typ} >>;")
        pin_mon = bool(tap.get("pin_mon", low != "std_logic"))
        if low == "std_logic" and pin_mon:
            clk = _clk_of(spec, tap)
            vec = f"s_tap_{name}_v"
            decls.append(f"    signal {vec} : std_logic_vector(0 downto 0);")
            body.append(f"    {vec}(0) <= {alias};")
            body.append(f'    {name}_tap_mon : tbf_ep_pin_mon("{name}", {clk}, {vec}, tbf_ep_done_sig);')
        elif pin_mon:
            clk = _clk_of(spec, tap)
            body.append(f'    {name}_tap_mon : tbf_ep_pin_mon("{name}", {clk}, {alias}, tbf_ep_done_sig);')
        else:
            body.extend([
                f"    p_tap_{name} : process",
                "      variable prev : std_logic := '0';",
                "    begin",
                "      loop",
                f"        wait on {alias};",
                f"        if prev /= '1' and {alias} = '1' then",
                f'          tbf_evt_post("{name}", "rise", 0);',
                f"        elsif prev /= '0' and {alias} = '0' then",
                f'          tbf_evt_post("{name}", "fall", 0);',
                "        end if;",
                f"        prev := {alias};",
                "      end loop;",
                "    end process;",
            ])
    body.append("  end block b_taps;")
    body.append("")
    return decls + body
