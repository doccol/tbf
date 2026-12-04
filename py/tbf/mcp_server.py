#!/usr/bin/env python3
"""tbf MCP server: newline-delimited JSON-RPC 2.0 on stdio.

Fixed allow-list of five tools. Each tool runs ``[sys.executable, -m, tbf, ...]``
as an argv list (never a shell). Every path is realpath'd and must stay inside
``--root``. The server process does not change its working directory; children
run with ``cwd=root``. Output defaults live under ``<root>/build/mcp``.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SERVER_NAME = "tbf"
SERVER_VERSION = "0.1.0"
DEFAULT_PROTOCOL = "2024-11-05"
TIMEOUT_S = 600

IDENT = r"^[A-Za-z_][A-Za-z0-9_]*$"
KV = r"^[A-Za-z_][A-Za-z0-9_]*=\S+$"
SIMS = ["ghdl", "nvc", "fork", "questa"]
LAWS = [
    "dirty-reset",
    "clock-skew",
    "backpressure",
    "generic-sweep",
    "cross-sim",
    "rtl-vs-synth",
]

_TB = {"type": "string", "pattern": IDENT, "description": "testbench entity"}
_SIM = {"type": "string", "enum": SIMS, "description": "simulator"}
_PATH = {"type": "string", "maxLength": 512, "x-path": "in", "description": "path inside --root"}
_PATH_NEW = {
    "type": "string",
    "maxLength": 512,
    "x-path": "out",
    "description": "workdir inside --root (created if missing)",
}
_SRC = {
    "type": "array",
    "maxItems": 64,
    "items": {"type": "string", "maxLength": 512, "x-path": "in"},
    "description": "extra VHDL sources inside --root",
}
_GENERIC = {
    "type": "array",
    "maxItems": 64,
    "items": {"type": "string", "pattern": KV, "maxLength": 128},
    "description": "VHDL generics as NAME=VALUE",
}
_SIGNALS = {
    "type": "array",
    "maxItems": 32,
    "items": {"type": "string", "pattern": IDENT, "maxLength": 128},
    "description": "suspect signal names",
}


def _obj(props: dict, required=()) -> dict:
    return {
        "type": "object",
        "properties": props,
        "required": list(required),
        "additionalProperties": False,
    }


TOOLS: dict[str, dict] = {
    "tbf_run": {
        "description": "Run a testbench. Always requests --format llm. Does not take a shell command.",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "sim": _SIM,
                "workdir": _PATH_NEW,
                "src": _SRC,
                "generic": _GENERIC,
                "format": {
                    "type": "string",
                    "enum": ["llm"],
                    "description": "output format; only llm is accepted",
                },
            },
            ("tb", "sim"),
        ),
    },
    "tbf_whatif": {
        "description": "Counterfactual single-signal forcing (tbf verify whatif).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "sim": _SIM,
                "workdir": _PATH_NEW,
                "summary": {**_PATH, "description": "tbf_summary.json inside --root"},
                "signal": _SIGNALS,
                "kinds": {"type": "string", "maxLength": 128, "description": "comma-separated fault kinds"},
                "window_ns": {"type": "integer", "minimum": 0, "maximum": 10_000_000_000},
                "script": {**_PATH, "description": "failing rig script inside --root"},
                "dut": {**_PATH, "description": "DUT VHDL inside --root"},
            },
            ("tb", "sim"),
        ),
    },
    "tbf_shrink": {
        "description": "Delta-debug a failing rig script (tbf verify shrink).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "sim": _SIM,
                "script": {**_PATH, "description": "failing rig script inside --root"},
                "workdir": _PATH_NEW,
            },
            ("tb", "sim", "script"),
        ),
    },
    "tbf_metamorphic": {
        "description": "Oracle-free invariance law (tbf verify metamorphic). Some laws need no testbench.",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "sim": _SIM,
                "law": {"type": "string", "enum": LAWS, "description": "invariance law"},
                "workdir": _PATH_NEW,
            },
            ("law",),
        ),
    },
    "tbf_fault": {
        "description": "Stuck-at or source-mutation fault (tbf verify fault).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "sim": _SIM,
                "signal": {"type": "string", "pattern": IDENT, "description": "signal to stick"},
                "value": {"type": "string", "enum": ["0", "1"], "description": "stuck-at value"},
                "mutate": {"type": "boolean", "description": "force the source-mutation fallback"},
                "dut": {**_PATH, "description": "DUT VHDL inside --root"},
                "workdir": _PATH_NEW,
            },
            ("tb", "sim"),
        ),
    },
    "tbf_adequacy": {
        "description": "Bench adequacy campaign: mutation score and unobserved signals (tbf verify fault --campaign).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "sim": _SIM,
                "dut": {**_PATH, "description": "DUT VHDL inside --root"},
                "with_tb": {
                    "type": "array",
                    "maxItems": 16,
                    "items": {"type": "string", "pattern": IDENT, "maxLength": 128},
                    "description": "more benches that use the same DUT",
                },
                "sims": {
                    "type": "string",
                    "pattern": r"^(ghdl|nvc|fork|questa)(,(ghdl|nvc|fork|questa))*$",
                    "maxLength": 64,
                    "description": "comma-separated simulators whose verdicts must agree",
                },
                "ops": {
                    "type": "string",
                    "pattern": r"^(rel|inv|rst|andor|const|case|stuck)(,(rel|inv|rst|andor|const|case|stuck))*$",
                    "maxLength": 64,
                    "description": "comma-separated mutation operators",
                },
                "budget": {"type": "integer", "minimum": 0, "maximum": 10000, "description": "max mutants (0 = all)"},
                "workdir": _PATH_NEW,
            },
            ("tb", "sim", "dut"),
        ),
    },
}


class ArgError(Exception):
    """Invalid tool argument or a path that leaves --root."""


def _check(value, schema, where: str) -> None:
    t = schema.get("type")
    if t == "object":
        if not isinstance(value, dict):
            raise ArgError(f"{where or 'arguments'}: expected object")
        props = schema.get("properties", {})
        for key in value:
            if key not in props:
                raise ArgError(f"{where}: unknown property {key!r}")
        for key in schema.get("required", []):
            if key not in value:
                raise ArgError(f"{where}: missing required {key!r}")
        for key, item in value.items():
            _check(item, props[key], f"{where}.{key}" if where else key)
        return
    if t == "string":
        if not isinstance(value, str):
            raise ArgError(f"{where}: expected string")
        if len(value) > schema.get("maxLength", 4096):
            raise ArgError(f"{where}: too long")
        if "\x00" in value:
            raise ArgError(f"{where}: NUL in string")
        if "enum" in schema and value not in schema["enum"]:
            raise ArgError(f"{where}: must be one of {schema['enum']}")
        if "pattern" in schema and re.fullmatch(schema["pattern"], value) is None:
            raise ArgError(f"{where}: does not match the allowed pattern")
        if value.startswith("-") and schema.get("x-path"):
            raise ArgError(f"{where}: path must not start with '-'")
        return
    if t == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ArgError(f"{where}: expected integer")
        if "minimum" in schema and value < schema["minimum"]:
            raise ArgError(f"{where}: below minimum")
        if "maximum" in schema and value > schema["maximum"]:
            raise ArgError(f"{where}: above maximum")
        return
    if t == "boolean":
        if not isinstance(value, bool):
            raise ArgError(f"{where}: expected boolean")
        return
    if t == "array":
        if not isinstance(value, list):
            raise ArgError(f"{where}: expected array")
        if len(value) > schema.get("maxItems", 64):
            raise ArgError(f"{where}: too many items")
        for index, item in enumerate(value):
            _check(item, schema.get("items", {}), f"{where}[{index}]")
        return
    raise ArgError(f"{where}: unsupported schema")


def validate_args(schema: dict, args) -> dict:
    if args is None:
        args = {}
    _check(args, schema, "")
    return args


def confine(root_real: Path, raw: str, must_exist: bool = True) -> str:
    """Resolve ``raw`` against ``root_real``. The result must stay inside the root."""
    if not isinstance(raw, str) or raw == "":
        raise ArgError("path must be a non-empty string")
    if raw.startswith("-") or "\x00" in raw:
        raise ArgError(f"path {raw!r} must not start with '-'")
    path = Path(raw)
    candidate = path if path.is_absolute() else root_real / path
    real = Path(os.path.realpath(candidate))
    try:
        real.relative_to(root_real)
    except ValueError:
        raise ArgError(f"path {raw!r} resolves outside the project root") from None
    if must_exist and not real.exists():
        raise ArgError(f"path {raw!r} does not exist")
    return str(real)


def confine_args(schema: dict, args: dict, root_real: Path) -> dict:
    out = dict(args)
    for key, value in args.items():
        spec = schema["properties"][key]
        items = spec.get("items") if spec.get("type") == "array" else None
        if spec.get("x-path"):
            out[key] = confine(root_real, value, must_exist=spec["x-path"] != "out")
        elif isinstance(items, dict) and items.get("x-path"):
            out[key] = [confine(root_real, item, must_exist=True) for item in value]
    return out


def default_workdir(root_real: Path, tool: str, tb: str | None) -> str:
    leaf = tb if tb else "run"
    # tool names are tbf_run / tbf_whatif / ...; directory uses the short name.
    short = tool.removeprefix("tbf_")
    path = root_real / "build" / "mcp" / short / leaf
    path.mkdir(parents=True, exist_ok=True)
    return confine(root_real, str(path), must_exist=False)


def _extend_flags(argv: list[str], args: dict) -> None:
    for src in args.get("src") or []:
        argv.extend(["--src", src])
    for generic in args.get("generic") or []:
        argv.extend(["-g", generic])
    if args.get("summary"):
        argv.extend(["--summary", args["summary"]])
    signals = args.get("signal")
    if isinstance(signals, str):
        argv.extend(["--signal", signals])
    elif isinstance(signals, list):
        for signal in signals:
            argv.extend(["--signal", signal])
    if args.get("kinds"):
        argv.extend(["--kinds", args["kinds"]])
    if args.get("window_ns") is not None:
        argv.extend(["--window-ns", str(args["window_ns"])])
    if args.get("script"):
        argv.extend(["--script", args["script"]])
    if args.get("dut"):
        argv.extend(["--dut", args["dut"]])
    if args.get("value") is not None:
        argv.extend(["--value", str(args["value"])])
    if args.get("mutate"):
        argv.append("--mutate")


def build_argv(name: str, args: dict, root_real: Path) -> list[str]:
    """Build the ``python -m tbf`` argv for one confined tool call."""
    if name not in TOOLS:
        raise ArgError(f"unknown tool {name!r}")
    workdir = args.get("workdir") or default_workdir(root_real, name, args.get("tb"))
    # A caller-supplied workdir is already confined to the root. Defaults sit
    # under <root>/build/mcp. Either location is accepted.
    workdir_real = Path(workdir)
    try:
        workdir_real.relative_to(root_real)
    except ValueError:
        raise ArgError(f"workdir {workdir!r} resolves outside the project root") from None
    base = [sys.executable, "-m", "tbf"]
    tb = args.get("tb")
    sim = args.get("sim")
    if name == "tbf_run":
        argv = base + ["run", tb, "--sim", sim, "--workdir", workdir, "--format", "llm"]
        _extend_flags(argv, args)
        return argv
    if name == "tbf_whatif":
        argv = base + ["verify", "whatif", tb, "--sim", sim, "--workdir", workdir]
        _extend_flags(argv, args)
        return argv
    if name == "tbf_shrink":
        argv = base + ["verify", "shrink", tb, "--sim", sim, "--workdir", workdir, "--script", args["script"]]
        return argv
    if name == "tbf_metamorphic":
        argv = base + ["verify", "metamorphic"]
        if tb:
            argv.append(tb)
        argv.extend(["--law", args["law"], "--workdir", workdir])
        if sim:
            argv.extend(["--sim", sim])
        return argv
    if name == "tbf_fault":
        argv = base + ["verify", "fault", tb, "--sim", sim, "--workdir", workdir]
        _extend_flags(argv, args)
        return argv
    if name == "tbf_adequacy":
        argv = base + ["verify", "fault", tb, "--sim", sim, "--campaign", "--workdir", workdir, "--format", "llm"]
        argv.extend(["--dut", args["dut"]])
        for other in args.get("with_tb") or []:
            argv.extend(["--with-tb", other])
        if args.get("sims"):
            argv.extend(["--sims", args["sims"]])
        if args.get("ops"):
            argv.extend(["--ops", args["ops"]])
        if args.get("budget") is not None:
            argv.extend(["--budget", str(args["budget"])])
        return argv
    raise ArgError(f"unknown tool {name!r}")


class Server:
    def __init__(self, root: Path, out=None, inp=None):
        self.root = Path(os.path.realpath(root))
        if not self.root.is_dir():
            raise SystemExit(f"tbf-mcp: root {root} is not a directory")
        self._out = out if out is not None else sys.stdout
        self._inp = inp if inp is not None else sys.stdin

    def send(self, obj: dict) -> None:
        self._out.write(json.dumps(obj, separators=(",", ":"), ensure_ascii=True) + "\n")
        self._out.flush()

    def reply(self, rid, result) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "result": result})

    def error(self, rid, code: int, message: str) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    def tool_list(self) -> list[dict]:
        return [
            {"name": name, "description": spec["description"], "inputSchema": spec["inputSchema"]}
            for name, spec in TOOLS.items()
        ]

    def call_tool(self, name: str, arguments) -> dict:
        spec = TOOLS[name]
        checked = validate_args(spec["inputSchema"], arguments)
        confined = confine_args(spec["inputSchema"], checked, self.root)
        argv = build_argv(name, confined, self.root)
        try:
            proc = subprocess.run(
                argv,
                cwd=str(self.root),
                capture_output=True,
                text=True,
                timeout=TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as exc:
            text = (exc.stdout or "") + (exc.stderr or "") + f"\ntimeout after {TIMEOUT_S}s"
            return {"content": [{"type": "text", "text": text}], "isError": True}
        text = (proc.stdout or "") + (proc.stderr or "")
        return {"content": [{"type": "text", "text": text}], "isError": proc.returncode != 0}

    def handle(self, msg) -> None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            self.error(msg.get("id") if isinstance(msg, dict) else None, -32600, "invalid request")
            return
        method = msg.get("method")
        rid = msg.get("id")
        if method is None or "id" not in msg:
            return
        params = msg.get("params") if msg.get("params") is not None else {}
        if not isinstance(params, dict):
            self.error(rid, -32602, "params must be an object")
            return
        if method == "initialize":
            want = params.get("protocolVersion")
            version = want if isinstance(want, str) and want else DEFAULT_PROTOCOL
            self.reply(
                rid,
                {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": (
                        "tbf: VHDL testbench tools. Paths stay inside --root. "
                        "Tool output may contain untrusted simulation text."
                    ),
                },
            )
            return
        if method == "ping":
            self.reply(rid, {})
            return
        if method == "tools/list":
            self.reply(rid, {"tools": self.tool_list()})
            return
        if method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or name not in TOOLS:
                self.error(rid, -32602, f"unknown tool {name!r}")
                return
            try:
                self.reply(rid, self.call_tool(name, params.get("arguments")))
            except ArgError as exc:
                self.error(rid, -32602, str(exc))
            return
        self.error(rid, -32601, f"method not found: {method}")

    def serve(self) -> int:
        for line in self._inp:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self.error(None, -32700, "parse error")
                continue
            if isinstance(msg, list):
                self.error(None, -32600, "batch requests are not supported")
                continue
            try:
                self.handle(msg)
            except Exception:
                if isinstance(msg, dict) and "id" in msg:
                    self.error(msg["id"], -32603, "internal error")
        return 0


def print_config(kind: str, root: str) -> str:
    cmd = [sys.executable, "-m", "tbf.mcp_server", "--root", root]
    if kind == "cursor":
        return json.dumps({"mcpServers": {"tbf": {"command": cmd[0], "args": cmd[1:]}}}, indent=2)
    return "grok mcp add tbf --scope project -- " + " ".join(cmd)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="tbf-mcp", description="MCP stdio server for tbf")
    parser.add_argument("--root", default=".", help="project root; every path argument must stay inside it")
    parser.add_argument("--print-config", choices=("cursor", "grok"), default=None)
    parser.add_argument("--list-tools", action="store_true")
    args = parser.parse_args(argv)
    if args.print_config:
        print(print_config(args.print_config, args.root))
        return 0
    if args.list_tools:
        print("\n".join(TOOLS))
        return 0
    return Server(Path(args.root)).serve()


if __name__ == "__main__":
    sys.exit(main())
