"""YAML test tables compiled to the same Flow objects as the DSL."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from tbf.configs.yaml_subset import load_yaml

from .flow import Flow, PostCheck, Rig
from .signals import parse_time_ns, to_vhdl_time_token


def _as_text(path_or_text: str | Path) -> str:
    if isinstance(path_or_text, Path):
        return path_or_text.read_text(encoding="utf-8")
    candidate = Path(path_or_text)
    if "\n" not in path_or_text and candidate.is_file():
        return candidate.read_text(encoding="utf-8")
    return path_or_text


def _dur(val: Any) -> int | str:
    if isinstance(val, int) and not isinstance(val, bool):
        return int(val)
    s = str(val).strip()
    if s.isdigit():
        return int(s)
    return to_vhdl_time_token(s)


def _norm_monitors(raw: Any) -> list[str]:
    if isinstance(raw, (list, tuple)):
        return [str(m).strip() for m in raw if str(m).strip()]
    text = str(raw).strip()
    if "," in text:
        return [p.strip() for p in text.split(",") if p.strip()]
    return [text] if text else []


def _apply_item(rig: Rig, item: dict) -> None:
    if ("watch" in item or "during" in item) and ("steps" in item or "do" in item):
        mons = _norm_monitors(item.get("watch") if "watch" in item else item.get("during"))
        body = item.get("steps") if "steps" in item else item.get("do")
        with rig.watch(*mons):
            for sub in body or []:
                _apply_item(rig, sub)
        return

    if "step" in item:
        watch_raw = item.get("watch") if "watch" in item else item.get("during")
        mons = _norm_monitors(watch_raw) if watch_raw is not None else []
        for m in mons:
            rig.mon.arm(m)
        try:
            with rig.step(str(item["step"])):
                if "cmd" in item and item["cmd"] is not None:
                    cmd = list(item["cmd"])
                    ep, op, *args = cmd
                    rig.ep(str(ep)).cmd(str(op), *args)
                if "run" in item:
                    rig.run(_dur(item["run"]))
                if "wait" in item:
                    _wait(rig, item["wait"])
                if "arm" in item:
                    rig.mon.arm(str(item["arm"]))
                if "disarm" in item:
                    rig.mon.disarm(str(item["disarm"]))
                if "expect_seq" in item:
                    win = item.get("within_ns") if "within_ns" in item else item.get("within")
                    _expect(rig, item["expect_seq"], win)
        finally:
            for m in reversed(mons):
                rig.mon.disarm(m)
        return

    if "cmd" in item and item["cmd"] is not None:
        cmd = list(item["cmd"])
        ep, op, *args = cmd
        rig.ep(str(ep)).cmd(str(op), *args)
    if "run" in item:
        rig.run(_dur(item["run"]))
    if "wait" in item:
        _wait(rig, item["wait"])
    if "arm" in item:
        rig.mon.arm(str(item["arm"]))
    if "disarm" in item:
        rig.mon.disarm(str(item["disarm"]))
    if "expect_seq" in item:
        win = item.get("within_ns") if "within_ns" in item else item.get("within")
        _expect(rig, item["expect_seq"], win)
    if "check_delta" in item:
        _delta(rig, item["check_delta"])
    if "parallel" in item:
        with rig.parallel():
            for sub in item["parallel"]:
                _apply_item(rig, sub)


def _wait(rig: Rig, spec) -> None:
    if isinstance(spec, (list, tuple)):
        rig.wait(str(spec[0]), _dur(spec[1]))
    else:
        parts = str(spec).split()
        rig.wait(parts[0], _dur(parts[1]))


def _expect(rig: Rig, spec, within) -> None:
    win = None if within is None else _dur(within)
    if isinstance(spec, str):
        items = [p.strip() for p in spec.split(",") if p.strip()]
        rig.expect_sequence(items, win)
        return
    items = [str(x) for x in spec]
    if win is None and items and items[-1].isdigit() and len(items) > 1:
        win = int(items[-1])
        items = items[:-1]
    rig.expect_sequence(items, win)


def _delta(rig: Rig, spec) -> None:
    src1, src2, lo, hi, what = spec
    rig.check_delta(str(src1), str(src2), parse_time_ns(lo), parse_time_ns(hi), str(what))


def _subst(obj: Any, params: dict[str, Any]) -> Any:
    if isinstance(obj, str):
        if obj.startswith("{") and obj.endswith("}") and obj[1:-1] in params:
            return params[obj[1:-1]]
        out = obj
        for k, v in params.items():
            out = out.replace("{" + str(k) + "}", str(v))
        return out
    if isinstance(obj, list):
        return [_subst(x, params) for x in obj]
    if isinstance(obj, tuple):
        return [_subst(x, params) for x in obj]
    if isinstance(obj, dict):
        return {k: _subst(v, params) for k, v in obj.items()}
    return obj


def _expand_entries(entry: dict) -> list[dict]:
    params_list = entry.get("params")
    if not params_list:
        return [entry]
    if not isinstance(params_list, list):
        raise ValueError(f"flow {entry.get('name')!r}: params must be a list of mappings")
    out: list[dict] = []
    base_name = str(entry["name"])
    for idx, pmap in enumerate(params_list):
        if not isinstance(pmap, dict):
            raise ValueError(f"flow {base_name!r}: params row {idx} must be a mapping")
        clone = deepcopy(entry)
        clone.pop("params", None)
        tag = pmap.get("tag", pmap.get("id", pmap.get("name")))
        if tag is None:
            tag = ",".join(f"{k}={v}" for k, v in pmap.items()) if pmap else str(idx)
        clone = _subst(clone, pmap)
        clone["name"] = f"{base_name}[{tag}]"
        out.append(clone)
    return out


def _one(entry: dict) -> Flow:
    tmo = entry.get("step_timeout_ns", entry.get("step_timeout", 100_000))
    rig = Rig(step_timeout_ns=parse_time_ns(tmo))
    for item in entry.get("steps") or []:
        if not isinstance(item, dict):
            raise ValueError(f"step entry must be a mapping, got {item!r}")
        _apply_item(rig, item)
    for check in entry.get("checks") or []:
        if isinstance(check, dict) and "check_delta" in check:
            _delta(rig, check["check_delta"])
        elif isinstance(check, (list, tuple)):
            _delta(rig, check)
    profiles = entry.get("profiles")
    return Flow(
        name=str(entry["name"]),
        ops=rig.ops,
        steps=list(rig.step_names),
        post_checks=list(rig.post_checks),
        profiles=None if profiles is None else [str(p) for p in profiles],
        step_timeout_ns=rig.step_timeout_ns,
    )


def load_table(path_or_text: str | Path) -> list[Flow]:
    data = load_yaml(_as_text(path_or_text))
    if isinstance(data, dict):
        entries = data.get("flows", [data])
    else:
        entries = data
    expanded: list[dict] = []
    for entry in entries:
        expanded.extend(_expand_entries(entry))
    return [_one(entry) for entry in expanded]
