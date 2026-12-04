# tbf-mcp

`tbf-mcp` is a separate console script installed by `pip install -e .`, not a `tbf` sub-command.

```bash
python -m tbf.mcp_server --root /path/to/project
tbf-mcp --root . --list-tools
tbf-mcp --root . --print-config cursor
tbf-mcp --root . --print-config grok
```

The server speaks newline-delimited JSON-RPC 2.0 on stdio (`initialize`, `tools/list`, `tools/call`, `ping`). Notifications are ignored. Each tool runs `[python, -m, tbf, ...]` as an argument list. The child working directory is `--root`. The server process does not change directory.

## Tools

| Tool | CLI |
| --- | --- |
| `tbf_run` | `tbf run <tb> --sim <sim> --format llm` |
| `tbf_whatif` | `tbf verify whatif ...` |
| `tbf_shrink` | `tbf verify shrink ... --script` |
| `tbf_metamorphic` | `tbf verify metamorphic --law ...` |
| `tbf_fault` | `tbf verify fault ...` |
| `tbf_adequacy` | `tbf verify fault <tb> --campaign --dut ... --format llm` (see [ADEQUACY.md](ADEQUACY.md)) |

`tbf_run` always passes `--format llm`. `tbf_metamorphic` may omit `tb` and `sim` when the law does not need them.

## Path confinement

`--root` is resolved with `realpath` and must be a directory. Every path argument (`workdir`, `src` entries, `summary`, `script`, `dut`) is resolved the same way and must stay inside that root. A path that starts with `-` is rejected. When `workdir` is omitted, the tool uses `<root>/build/mcp/<tool>/<tb>`.
