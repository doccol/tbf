"""Render Flow objects to the rig script grammar."""

from __future__ import annotations

from typing import Callable

from .flow import Flow, materialize


def quote_token(token: object) -> str:
    text = str(token)
    if text == "" or any(ch.isspace() for ch in text) or '"' in text:
        return '"' + text.replace('"', "'") + '"'
    return text


def _render_op(op: tuple) -> str:
    kind = op[0]
    if kind == "step":
        return "step " + quote_token(op[1])
    if kind == "cmd":
        _k, ep, name, args = op
        parts = ["cmd", quote_token(ep), quote_token(name)]
        parts.extend(quote_token(a) for a in args)
        return " ".join(parts)
    if kind == "run":
        val = op[1]
        return "run " + (quote_token(val) if isinstance(val, str) else str(int(val)))
    if kind == "wait":
        val = op[2]
        return f"wait {quote_token(op[1])} " + (
            quote_token(val) if isinstance(val, str) else str(int(val))
        )
    if kind == "arm":
        return "arm " + quote_token(op[1])
    if kind == "disarm":
        return "disarm " + quote_token(op[1])
    if kind == "expect_seq":
        body = ", ".join(op[1])
        line = "expect_seq " + quote_token(body)
        if op[2] is not None:
            val = op[2]
            line += " " + (quote_token(val) if isinstance(val, str) else str(int(val)))
        return line
    if kind == "blob":
        return " ".join(quote_token(part) for part in ("blob", op[1], op[2], op[3]))
    if kind == "checkpoint":
        parts = ["checkpoint", quote_token(op[1])]
        parts.extend(quote_token(part) for part in op[2])
        return " ".join(parts)
    if kind == "capture":
        if len(op) > 1 and op[1]:
            return "capture " + quote_token(op[1])
        return "capture"
    if kind == "py_hook":
        parts = ["py_hook", quote_token(op[1])]
        parts.extend(quote_token(part) for part in op[2])
        return " ".join(parts)
    if kind == "if":
        return "if " + quote_token(op[1]) + " " + _render_op(op[2])
    if kind == "quit":
        return "quit"
    if kind == "raw":
        return " ".join(quote_token(part) for part in op[1])
    raise ValueError(f"unknown op {kind}")


def compile_flows(flows: list[Flow | Callable[[], Flow]], header: str | None = None) -> str:
    lines: list[str] = []
    if header:
        for raw in header.splitlines():
            text = raw.rstrip()
            if not text:
                continue
            lines.append(text if text.lstrip().startswith("#") else "# " + text)
    for item in flows:
        fl = materialize(item)
        lines.append("flow " + quote_token(fl.name))
        for op in fl.ops:
            lines.append(_render_op(op))
        lines.append("endflow")
    return "\n".join(lines) + ("\n" if lines else "")
