#!/usr/bin/env python3
"""tbf MCP server: newline-delimited JSON-RPC 2.0 on stdio.

Fixed allow-list of nineteen tools. Each tool runs ``[sys.executable, -m, tbf, ...]``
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
SIMS = ["ghdl", "nvc", "fork", "questa", "forkline"]
COVER_SIMS = ["nvc", "fork", "forkline"]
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
                "filter": {
                    "type": "string",
                    "maxLength": 128,
                    "pattern": r"^[A-Za-z0-9_.*?][A-Za-z0-9_.*?,:-]*$",
                    "description": "sub-test filter pattern (-k)",
                },
                "isolate_tests": {
                    "type": "boolean",
                    "description": "run each tbf_run() sub-test in isolation",
                },
                "timeout": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 600,
                    "description": "wall-clock timeout per simulator step in seconds",
                },
                "cover": {"type": "boolean", "description": "enable code coverage collection"},
                "cobertura": {**_PATH_NEW, "description": "Cobertura XML output path inside --root"},
                "triage": {"type": "boolean", "description": "attach failure root-cause triage"},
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
                "kinds": {
                    "type": "string",
                    "maxLength": 128,
                    "pattern": r"^[A-Za-z0-9_][A-Za-z0-9_, -]*$",
                    "description": "comma-separated fault kinds",
                },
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
        "description": "Stuck-at, Forkline native fault, or source-mutation fault (tbf verify fault).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "sim": _SIM,
                "signal": {"type": "string", "pattern": IDENT, "description": "signal to stick or include"},
                "value": {"type": "string", "enum": ["0", "1"], "description": "stuck-at value"},
                "mutate": {"type": "boolean", "description": "force the source-mutation fallback"},
                "dut": {**_PATH, "description": "DUT VHDL inside --root"},
                "model": {
                    "type": "string",
                    "enum": ["seu", "sa0", "sa1", "set"],
                    "description": "Forkline fault model (default seu, or sa0/sa1 when signal is given)",
                },
                "scope": {
                    "type": "string",
                    "maxLength": 256,
                    "pattern": r"^[A-Za-z0-9_./:][A-Za-z0-9_./:-]*$",
                    "description": "hierarchical scope filter (Forkline)",
                },
                "at": {
                    "type": "string",
                    "maxLength": 64,
                    "pattern": r"^[0-9]+(\.[0-9]+)?(fs|ps|ns|us|ms|s)$",
                    "description": "injection timestamp, e.g. 50ns (Forkline)",
                },
                "coi_prune": {
                    "type": "boolean",
                    "description": "enable Cone-of-Influence fault pruning (Forkline, default true)",
                },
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
                    "pattern": r"^(ghdl|nvc|fork|questa|forkline)(,(ghdl|nvc|fork|questa|forkline))*$",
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
                "elim_equiv": {
                    "type": "string",
                    "enum": ["auto", "z3", "bitwuzla", "cvc5"],
                    "description": "SMT solver for Forkline equivalent-mutant elimination",
                },
                "workdir": _PATH_NEW,
            },
            ("tb", "sim", "dut"),
        ),
    },
    "tbf_discover": {
        "description": "Discover workspace testbenches matching an optional glob pattern.",
        "inputSchema": _obj(
            {
                "pattern": {
                    "type": "string",
                    "maxLength": 128,
                    "pattern": r"^[A-Za-z0-9_.*?/][A-Za-z0-9_.*?/-]*$",
                    "description": "optional testbench name or glob pattern",
                },
            },
        ),
    },
    "tbf_doctor": {
        "description": "Inspect available simulators, native ABI, OSVVM, probe, and viewer health.",
        "inputSchema": _obj({}),
    },
    "tbf_cover": {
        "description": "Merge code-coverage databases (.ncdb or .fcov.json) and export Cobertura XML.",
        "inputSchema": _obj(
            {
                "merge": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 64,
                    "items": _PATH,
                    "description": "coverage database files or directories inside --root",
                },
                "sim": {
                    "type": "string",
                    "enum": COVER_SIMS,
                    "description": "simulator owning the coverage databases (default: nvc)",
                },
                "out": {**_PATH_NEW, "description": "merged database path inside --root"},
                "cobertura": {**_PATH_NEW, "description": "Cobertura XML output path inside --root"},
                "merge_mode": {
                    "type": "string",
                    "enum": ["union", "intersect"],
                    "description": "merge mode for NVC databases",
                },
                "workdir": _PATH_NEW,
            },
            ("merge",),
        ),
    },
    "tbf_probe": {
        "description": "Run optional probe-tool full-design logging/triage (with portable fallback).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "action": {
                    "type": "string",
                    "enum": ["tree", "changes", "triage", "why"],
                    "description": "probe action (default: triage)",
                },
                "sim": _SIM,
                "src": _SRC,
                "sig": {
                    "type": "string",
                    "maxLength": 256,
                    "pattern": r"^[A-Za-z0-9_./:][A-Za-z0-9_./:-]*$",
                    "description": "target signal path",
                },
                "time": {
                    "type": "string",
                    "maxLength": 64,
                    "pattern": r"^[0-9]+(\.[0-9]+)?(fs|ps|ns|us|ms|s)$",
                    "description": "target failure timestamp (e.g. 1305ns)",
                },
                "workdir": _PATH_NEW,
            },
            ("tb",),
        ),
    },
    "tbf_cdc": {
        "description": "Static Clock-Domain-Crossing and async-reset glitch analysis on Forkline (tbf verify cdc).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "src": _SRC,
                "generic": _GENERIC,
                "related_clocks": {
                    "type": "array",
                    "maxItems": 16,
                    "items": {"type": "string", "maxLength": 128, "pattern": r"^[A-Za-z0-9_.,:][A-Za-z0-9_.,:-]*$"},
                    "description": "comma-separated related clock groups",
                },
                "sdc": {**_PATH, "description": "SDC constraints file inside --root"},
                "waive": {
                    "type": "array",
                    "maxItems": 32,
                    "items": {"type": "string", "maxLength": 256, "pattern": r"^[A-Za-z0-9_.*:/][A-Za-z0-9_.*:/-]*$"},
                    "description": "CDC waiver rules",
                },
                "async_inputs": {"type": "boolean", "description": "treat primary inputs as asynchronous"},
                "workdir": _PATH_NEW,
            },
            ("tb",),
        ),
    },
    "tbf_chaos": {
        "description": "Power-up randomization, X-propagation, and BRAM RDW check on Forkline (tbf verify chaos).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "src": _SRC,
                "generic": _GENERIC,
                "scope": {
                    "type": "string",
                    "maxLength": 256,
                    "pattern": r"^[A-Za-z0-9_./:][A-Za-z0-9_./:-]*$",
                    "description": "hierarchy scope filter",
                },
                "at": {
                    "type": "string",
                    "maxLength": 64,
                    "pattern": r"^[0-9]+(\.[0-9]+)?(fs|ps|ns|us|ms|s)$",
                    "description": "perturbation timestamp (e.g. 20ns)",
                },
                "stop_time": {
                    "type": "string",
                    "maxLength": 64,
                    "pattern": r"^[0-9]+(\.[0-9]+)?(fs|ps|ns|us|ms|s)$",
                    "description": "simulation stop-time ceiling (e.g. 10us)",
                },
                "xprop": {"type": "boolean", "description": "enable X-propagation chaos pairs (default true)"},
                "rdw": {"type": "boolean", "description": "check BRAM read-during-write collisions"},
                "seeds": {"type": "integer", "minimum": 1, "maximum": 1024, "description": "number of chaos seeds"},
                "workdir": _PATH_NEW,
            },
            ("tb",),
        ),
    },
    "tbf_fuzz": {
        "description": "Coverage-guided RTL fuzzing with optional oracle replay on Forkline (tbf verify fuzz).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "sim": _SIM,
                "src": _SRC,
                "budget": {
                    "type": "string",
                    "maxLength": 32,
                    "pattern": r"^[0-9]+(s|ms|m|sec)$",
                    "description": "fuzz budget duration (e.g. 5s)",
                },
                "iterations": {"type": "integer", "minimum": 1, "maximum": 100000, "description": "max fuzz iterations"},
                "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647, "description": "PRNG seed"},
                "clock": {"type": "string", "pattern": IDENT, "maxLength": 128, "description": "clock port name"},
                "reset": {"type": "string", "pattern": IDENT, "maxLength": 128, "description": "reset port name"},
                "xguard": {"type": "boolean", "description": "enable X-propagation guard"},
                "target": {
                    "type": "string",
                    "maxLength": 256,
                    "pattern": r"^[A-Za-z0-9_./:'\"=]+$",
                    "description": "target signal/value coverpoint",
                },
                "emit_tb": {**_PATH_NEW, "description": "output VHDL reproducer testbench inside --root"},
                "oracle": {"type": "string", "enum": ["nvc", "ghdl"], "description": "oracle simulator for repro replay"},
                "workdir": _PATH_NEW,
            },
            ("tb",),
        ),
    },
    "tbf_rewind": {
        "description": "Single-pass flight-recorder or soak-and-replay failure triage (tbf verify rewind).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "sim": _SIM,
                "src": _SRC,
                "generic": _GENERIC,
                "stop_time": {
                    "type": "string",
                    "maxLength": 64,
                    "pattern": r"^[0-9]+(\.[0-9]+)?(fs|ps|ns|us|ms|s)$",
                    "description": "simulation stop-time ceiling (e.g. 10us)",
                },
                "workdir": _PATH_NEW,
            },
            ("tb", "sim"),
        ),
    },
    "tbf_slice": {
        "description": "Dynamic backward causal slice for a signal (tbf verify slice).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "sig": {
                    "type": "string",
                    "maxLength": 256,
                    "pattern": r"^[A-Za-z0-9_./:][A-Za-z0-9_./:-]*$",
                    "description": "target signal hierarchical path",
                },
                "at": {
                    "type": "string",
                    "maxLength": 64,
                    "pattern": r"^[0-9]+(\.[0-9]+)?(fs|ps|ns|us|ms|s)$",
                    "description": "slice timestamp (e.g. 50ns)",
                },
                "stop_time": {
                    "type": "string",
                    "maxLength": 64,
                    "pattern": r"^[0-9]+(\.[0-9]+)?(fs|ps|ns|us|ms|s)$",
                    "description": "simulation stop-time ceiling",
                },
                "depth": {"type": "integer", "minimum": 1, "maximum": 256, "description": "max causal hops"},
                "src": _SRC,
                "generic": _GENERIC,
                "workdir": _PATH_NEW,
            },
            ("tb", "sig"),
        ),
    },
    "tbf_fix": {
        "description": "Proposal-only CEGAR VHDL patch synthesis via Forkline (tbf verify fix).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "src": _SRC,
                "generic": _GENERIC,
                "scope": {
                    "type": "string",
                    "maxLength": 256,
                    "pattern": r"^[A-Za-z0-9_./:][A-Za-z0-9_./:-]*$",
                    "description": "hierarchy scope filter",
                },
                "stop_time": {
                    "type": "string",
                    "maxLength": 64,
                    "pattern": r"^[0-9]+(\.[0-9]+)?(fs|ps|ns|us|ms|s)$",
                    "description": "simulation horizon",
                },
                "psl": {"type": "boolean", "description": "verify repairs with PSL k-induction"},
                "prove": {"type": "boolean", "description": "unbounded k-induction proof"},
                "cycles": {"type": "integer", "minimum": 1, "maximum": 128, "description": "max k-induction cycles"},
                "solver": {"type": "string", "enum": ["auto", "z3", "bitwuzla", "cvc5"], "description": "SMT solver"},
                "workdir": _PATH_NEW,
            },
            ("tb",),
        ),
    },
    "tbf_formal": {
        "description": "Forkline native BMC, k-induction, PSL, and reachability checking (tbf verify formal --sim forkline).",
        "inputSchema": _obj(
            {
                "tb": _TB,
                "src": _SRC,
                "generic": _GENERIC,
                "psl": {"type": "boolean", "description": "check embedded -- psl properties"},
                "prove": {"type": "boolean", "description": "run unbounded k-induction proof"},
                "cycles": {"type": "integer", "minimum": 1, "maximum": 256, "description": "BMC/k-induction depth"},
                "clock": {"type": "string", "pattern": IDENT, "maxLength": 128, "description": "primary clock port"},
                "target": {
                    "type": "string",
                    "maxLength": 256,
                    "pattern": r"^[A-Za-z0-9_./:]+=[A-Za-z0-9_'\"]+",
                    "description": "reachability target PATH=VAL",
                },
                "solver": {"type": "string", "enum": ["auto", "z3", "bitwuzla", "cvc5"], "description": "SMT solver"},
                "verify_witness": {"type": "boolean", "description": "replay SAT witness in 9-state simulator"},
                "workdir": _PATH_NEW,
            },
            ("tb",),
        ),
    },
    "tbf_eq": {
        "description": "Formal combinational/sequential equivalence checking on Forkline (tbf verify eq).",
        "inputSchema": _obj(
            {
                "ref": {"type": "string", "pattern": IDENT, "description": "reference RTL entity"},
                "impl": {"type": "string", "pattern": IDENT, "description": "implementation RTL entity"},
                "src": _SRC,
                "generic": _GENERIC,
                "cycles": {"type": "integer", "minimum": 1, "maximum": 256, "description": "bounded/k-induction depth"},
                "prove": {"type": "boolean", "description": "run unbounded k-induction equivalence proof"},
                "output": {
                    "type": "array",
                    "maxItems": 32,
                    "items": {"type": "string", "pattern": IDENT, "maxLength": 128},
                    "description": "restrict comparison to specific output ports",
                },
                "clock": {"type": "string", "pattern": IDENT, "maxLength": 128, "description": "primary clock port"},
                "solver": {"type": "string", "enum": ["auto", "z3", "bitwuzla", "cvc5"], "description": "SMT solver"},
                "workdir": _PATH_NEW,
            },
            ("ref", "impl"),
        ),
    },
    "tbf_signoff": {
        "description": "Composite sequential verification sign-off (run+triage -> xsim -> cdc -> chaos -> adequacy -> formal -> [fuzz]) or workspace batch discover.",
        "inputSchema": _obj(
            {
                "tb": {
                    "type": "string",
                    "maxLength": 128,
                    "pattern": r"^[A-Za-z0-9_.*?/][A-Za-z0-9_.*?/-]*$",
                    "description": "testbench entity, relative path, or glob pattern (with discover=true)",
                },
                "dut": {**_PATH, "description": "DUT VHDL inside --root for adequacy/formal"},
                "dut_top": {"type": "string", "pattern": IDENT, "maxLength": 128, "description": "DUT entity name"},
                "src": _SRC,
                "generic": _GENERIC,
                "sims": {
                    "type": "string",
                    "maxLength": 64,
                    "pattern": r"^(auto|all|(nvc|ghdl|forkline|fork|questa)(,(nvc|ghdl|forkline|fork|questa))*)$",
                    "description": "simulators for run/xsim (auto, all, or comma list)",
                },
                "stages": {
                    "type": "string",
                    "maxLength": 128,
                    "pattern": r"^(default|all|(run|xsim|cdc|chaos|adequacy|formal|fuzz)(,(run|xsim|cdc|chaos|adequacy|formal|fuzz))*)$",
                    "description": "comma-separated signoff stages, default, or all",
                },
                "repeat": {"type": "integer", "minimum": 1, "maximum": 20, "description": "repeat count per sim"},
                "min_score": {"type": "integer", "minimum": 0, "maximum": 100, "description": "min mutation score %"},
                "budget": {"type": "integer", "minimum": 0, "maximum": 10000, "description": "adequacy mutant budget"},
                "chaos_seeds": {"type": "integer", "minimum": 1, "maximum": 256, "description": "chaos seeds"},
                "rdw": {"type": "boolean", "description": "enable BRAM RDW check in chaos"},
                "formal_cycles": {"type": "integer", "minimum": 1, "maximum": 256, "description": "formal depth"},
                "prove": {"type": "boolean", "description": "use k-induction in formal stage"},
                "solver": {"type": "string", "enum": ["auto", "z3", "bitwuzla", "cvc5"], "description": "SMT solver"},
                "related_clocks": {
                    "type": "array",
                    "maxItems": 16,
                    "items": {"type": "string", "maxLength": 128, "pattern": r"^[A-Za-z0-9_.,:][A-Za-z0-9_.,:-]*$"},
                    "description": "comma-separated related clock groups for CDC",
                },
                "sdc": {**_PATH, "description": "SDC constraints file inside --root"},
                "waive": {
                    "type": "array",
                    "maxItems": 32,
                    "items": {"type": "string", "maxLength": 256, "pattern": r"^[A-Za-z0-9_.*:/][A-Za-z0-9_.*:/-]*$"},
                    "description": "CDC waiver rules",
                },
                "stop_time": {
                    "type": "string",
                    "maxLength": 64,
                    "pattern": r"^[0-9]+(\.[0-9]+)?(fs|ps|ns|us|ms|s)$",
                    "description": "simulation stop-time ceiling",
                },
                "fail_fast": {"type": "boolean", "description": "stop downstream stages if run fails"},
                "require_multi_sim": {"type": "boolean", "description": "require >=2 simulators"},
                "strict_stages": {"type": "boolean", "description": "error instead of skipping missing tool stages"},
                "discover": {"type": "boolean", "description": "discover and sign off workspace benches matching tb"},
                "affected_since": {
                    "type": "string",
                    "maxLength": 128,
                    "pattern": r"^[A-Za-z0-9_./^~@{}][A-Za-z0-9_./^~@{}-]*$",
                    "description": "skip benches whose VHDL closure is unchanged since git ref",
                },
                "tag": {
                    "type": "array",
                    "maxItems": 16,
                    "items": {"type": "string", "maxLength": 64, "pattern": r"^[A-Za-z0-9_.][A-Za-z0-9_.-]*$"},
                    "description": "filter workspace benches by .tbf.yaml tag",
                },
                "include_skipped": {"type": "boolean", "description": "include skip: true benches when discovering"},
                "format": {"type": "string", "enum": ["llm", "json"], "description": "output format (default: llm)"},
                "workdir": _PATH_NEW,
            },
            (),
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
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise ArgError(f"{where}: too few items")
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
            out[key] = [confine(root_real, item, must_exist=items.get("x-path") != "out") for item in value]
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
    if args.get("filter"):
        argv.extend(["-k", args["filter"]])
    if args.get("isolate_tests"):
        argv.append("--isolate-tests")
    if args.get("timeout") is not None:
        argv.extend(["--timeout", str(args["timeout"])])
    if args.get("cover"):
        argv.append("--cover")
    if args.get("cobertura"):
        argv.extend(["--cobertura", args["cobertura"]])
    if args.get("triage"):
        argv.append("--triage")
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
    base = [sys.executable, "-m", "tbf"]
    if name == "tbf_discover":
        argv = base + ["run"]
        if args.get("pattern"):
            argv.append(args["pattern"])
        argv.extend(["--discover", "--list", "--format", "json"])
        return argv
    if name == "tbf_doctor":
        return base + ["env", "doctor", "--format", "json"]
    sim = args.get("sim")
    if name == "tbf_cover":
        argv = base + [
            "verify",
            "cover",
            "--sim",
            str(sim or "nvc"),
            "--merge",
            *(args.get("merge") or []),
        ]
        if args.get("out"):
            argv.extend(["-o", args["out"]])
        if args.get("cobertura"):
            argv.extend(["--cobertura", args["cobertura"]])
        if args.get("merge_mode"):
            argv.extend(["--merge-mode", args["merge_mode"]])
        argv.extend(["--format", "json"])
        return argv

    if name == "tbf_signoff" and not args.get("tb") and not args.get("discover"):
        raise ArgError("tbf_signoff requires 'tb' or discover=true")
    raw_tb = args.get("tb")
    ws_leaf = (
        "workspace"
        if (name == "tbf_signoff" and args.get("discover") and (not raw_tb or any(c in str(raw_tb) for c in "*?/")))
        else raw_tb
    )
    workdir_leaf = ws_leaf or (f"{args.get('ref')}_{args.get('impl')}" if args.get("ref") and args.get("impl") else None)
    workdir = args.get("workdir") or default_workdir(root_real, name, workdir_leaf)
    # A caller-supplied workdir is already confined to the root. Defaults sit
    # under <root>/build/mcp. Either location is accepted.
    workdir_real = Path(workdir)
    try:
        workdir_real.relative_to(root_real)
    except ValueError:
        raise ArgError(f"workdir {workdir!r} resolves outside the project root") from None
    tb = args.get("tb")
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
        if args.get("model"):
            argv.extend(["--model", str(args["model"])])
        if args.get("scope"):
            argv.extend(["--scope", str(args["scope"])])
        if args.get("at"):
            argv.extend(["--at", str(args["at"])])
        if "coi_prune" in args:
            argv.append("--coi-prune" if args["coi_prune"] else "--no-coi-prune")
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
        if args.get("elim_equiv"):
            argv.extend(["--elim-equiv", str(args["elim_equiv"])])
        return argv
    if name == "tbf_probe":
        argv = base + [
            "verify",
            "probe",
            tb,
            "--action",
            str(args.get("action") or "triage"),
            "--workdir",
            workdir,
        ]
        if sim:
            argv.extend(["--sim", sim])
        for src in args.get("src") or []:
            argv.extend(["--src", src])
        if args.get("sig"):
            argv.extend(["--sig", args["sig"]])
        if args.get("time"):
            argv.extend(["--time", args["time"]])
        argv.extend(["--format", "json"])
        return argv
    if name == "tbf_cdc":
        argv = base + ["verify", "cdc", tb, "--sim", "forkline", "--workdir", workdir]
        _extend_flags(argv, args)
        for rc in args.get("related_clocks") or []:
            argv.extend(["--related-clocks", str(rc)])
        if args.get("sdc"):
            argv.extend(["--sdc", str(args["sdc"])])
        for w in args.get("waive") or []:
            argv.extend(["--waive", str(w)])
        if args.get("async_inputs"):
            argv.append("--async-inputs")
        argv.extend(["--format", "json"])
        return argv
    if name == "tbf_chaos":
        argv = base + ["verify", "chaos", tb, "--sim", "forkline", "--workdir", workdir]
        _extend_flags(argv, args)
        if args.get("scope"):
            argv.extend(["--scope", str(args["scope"])])
        if args.get("at"):
            argv.extend(["--at", str(args["at"])])
        if args.get("stop_time"):
            argv.extend(["--stop-time", str(args["stop_time"])])
        if "xprop" in args:
            argv.append("--xprop" if args["xprop"] else "--no-xprop")
        if args.get("rdw"):
            argv.append("--rdw")
        if args.get("seeds") is not None:
            argv.extend(["--seeds", str(args["seeds"])])
        argv.extend(["--format", "json"])
        return argv
    if name == "tbf_fuzz":
        argv = base + ["verify", "fuzz", tb, "--sim", str(sim or "forkline"), "--workdir", workdir]
        _extend_flags(argv, args)
        if args.get("budget"):
            argv.extend(["--budget", str(args["budget"])])
        if args.get("iterations") is not None:
            argv.extend(["--iterations", str(args["iterations"])])
        if args.get("seed") is not None:
            argv.extend(["--seed", str(args["seed"])])
        if args.get("clock"):
            argv.extend(["--clock", str(args["clock"])])
        if args.get("reset"):
            argv.extend(["--reset", str(args["reset"])])
        if args.get("xguard"):
            argv.append("--xguard")
        if args.get("target"):
            argv.extend(["--target", str(args["target"])])
        if args.get("emit_tb"):
            argv.extend(["--emit-tb", str(args["emit_tb"])])
        if args.get("oracle"):
            argv.extend(["--oracle", str(args["oracle"])])
        argv.extend(["--format", "json"])
        return argv
    if name == "tbf_rewind":
        argv = base + ["verify", "rewind", tb, "--sim", sim, "--workdir", workdir]
        _extend_flags(argv, args)
        if args.get("stop_time"):
            argv.extend(["--stop-time", str(args["stop_time"])])
        argv.extend(["--format", "json"])
        return argv
    if name == "tbf_slice":
        argv = base + ["verify", "slice", tb, "--sim", "forkline", "--workdir", workdir, "--sig", str(args["sig"])]
        _extend_flags(argv, args)
        if args.get("at"):
            argv.extend(["--at", str(args["at"])])
        if args.get("stop_time"):
            argv.extend(["--stop-time", str(args["stop_time"])])
        if args.get("depth") is not None:
            argv.extend(["--depth", str(args["depth"])])
        argv.extend(["--format", "json"])
        return argv
    if name == "tbf_fix":
        argv = base + ["verify", "fix", tb, "--sim", "forkline", "--workdir", workdir]
        _extend_flags(argv, args)
        if args.get("scope"):
            argv.extend(["--scope", str(args["scope"])])
        if args.get("stop_time"):
            argv.extend(["--stop-time", str(args["stop_time"])])
        if args.get("psl"):
            argv.append("--psl")
        if args.get("prove"):
            argv.append("--prove")
        if args.get("cycles") is not None:
            argv.extend(["--cycles", str(args["cycles"])])
        if args.get("solver"):
            argv.extend(["--solver", str(args["solver"])])
        argv.extend(["--format", "json"])
        return argv
    if name == "tbf_formal":
        argv = base + ["verify", "formal", "--sim", "forkline", "--top", tb, "--workdir", workdir]
        _extend_flags(argv, args)
        if args.get("psl"):
            argv.append("--psl")
        if args.get("prove"):
            argv.append("--prove")
        if args.get("cycles") is not None:
            argv.extend(["--cycles", str(args["cycles"])])
        if args.get("clock"):
            argv.extend(["--clock", str(args["clock"])])
        if args.get("target"):
            argv.extend(["--target", str(args["target"])])
        if args.get("solver"):
            argv.extend(["--solver", str(args["solver"])])
        if args.get("verify_witness"):
            argv.append("--verify-witness")
        argv.extend(["--format", "json"])
        return argv
    if name == "tbf_eq":
        argv = base + [
            "verify",
            "eq",
            "--sim",
            "forkline",
            "--ref",
            str(args["ref"]),
            "--impl",
            str(args["impl"]),
            "--workdir",
            workdir,
        ]
        _extend_flags(argv, args)
        if args.get("cycles") is not None:
            argv.extend(["--cycles", str(args["cycles"])])
        if args.get("prove"):
            argv.append("--prove")
        for port in args.get("output") or []:
            argv.extend(["--output", str(port)])
        if args.get("clock"):
            argv.extend(["--clock", str(args["clock"])])
        if args.get("solver"):
            argv.extend(["--solver", str(args["solver"])])
        argv.extend(["--format", "json"])
        return argv
    if name == "tbf_signoff":
        argv = base + ["verify", "signoff"]
        if tb:
            argv.append(tb)
        argv.extend(["--workdir", workdir])
        _extend_flags(argv, args)
        if args.get("dut_top"):
            argv.extend(["--dut-top", str(args["dut_top"])])
        if args.get("sims"):
            argv.extend(["--sims", str(args["sims"])])
        if args.get("stages"):
            argv.extend(["--stages", str(args["stages"])])
        if args.get("repeat") is not None:
            argv.extend(["--repeat", str(args["repeat"])])
        if args.get("min_score") is not None:
            argv.extend(["--min-score", str(args["min_score"])])
        if args.get("budget") is not None:
            argv.extend(["--budget", str(args["budget"])])
        if args.get("chaos_seeds") is not None:
            argv.extend(["--chaos-seeds", str(args["chaos_seeds"])])
        if args.get("rdw"):
            argv.append("--rdw")
        if args.get("formal_cycles") is not None:
            argv.extend(["--formal-cycles", str(args["formal_cycles"])])
        if args.get("prove"):
            argv.append("--prove")
        if args.get("solver"):
            argv.extend(["--solver", str(args["solver"])])
        for grp in args.get("related_clocks") or []:
            argv.extend(["--related-clocks", str(grp)])
        if args.get("sdc"):
            argv.extend(["--sdc", str(args["sdc"])])
        for rule in args.get("waive") or []:
            argv.extend(["--waive", str(rule)])
        if args.get("stop_time"):
            argv.extend(["--stop-time", str(args["stop_time"])])
        if args.get("fail_fast"):
            argv.append("--fail-fast")
        if args.get("require_multi_sim"):
            argv.append("--require-multi-sim")
        if args.get("strict_stages"):
            argv.append("--strict-stages")
        if args.get("discover"):
            argv.append("--discover")
        if args.get("affected_since"):
            argv.extend(["--affected-since", str(args["affected_since"])])
        for tag in args.get("tag") or []:
            argv.extend(["--tag", str(tag)])
        if args.get("include_skipped"):
            argv.append("--include-skipped")
        argv.extend(["--format", str(args.get("format") or "llm")])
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
