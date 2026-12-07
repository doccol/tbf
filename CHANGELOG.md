# Changelog

## 1.4.0 — 2026-12-07

- RTL localization (`tbf.rtl_loc`) for diagnostics and `--format llm`
  file:line + source digests.
- Workspace sign-off scale-out: `.tbf.yaml` `signoff:` inheritance, auto-DAG
  and single-DUT inference, `tbf signoff --discover` / `--affected-since` /
  `--tag` / `--include-skipped`, and matching MCP `tbf_signoff` options.
- Human CLI UX: project-aware quickstart guides, Did-you-mean typo recovery,
  decluttered `tbf --help`, top-level `tbf signoff`, try-next hints on
  FAIL/compile ERROR cards, and fast schema/bench-cached `<Tab>` completion
  (`tbf env completion` / `tbf _complete`) for Bash and Windows PowerShell
  5.1/7.
- YAML flow-value parsing no longer splits on top-level commas inside a
  complete flow.
- Simulator discovery uses `$GHDL` / `$NVC` / `PATH`, then `~/.local/bin`,
  with no hard-coded machine paths.

## 1.3.0 — 2026-12-06

- VUnit compatibility: 77/82 fpga-library benches pass unchanged on NVC
  (82/82 with per-bench `.tbf.yaml`); was 65/80.
- Code-coverage merge with Cobertura/HTML reports, and OSVVM auto-discovery
  and caching.
- Workspace discovery/CI: tags and skip, JUnit, merged coverage, watch /
  affected-since.
- Deeper optional Forkline integration (wave, coverage, what-if, rewind,
  CDC, chaos, fuzz, fault, formal, equivalence, sign-off) and an expanded
  MCP tool list (19 tools).
- Compile-diagnostics hardening, cache recovery, and a `--no-cache` fix.
- Composite `tbf verify signoff` and a 12-scenario LLM RTL benchmark.
- Public-sync hygiene: empty `TBF_FORK_ABI_NVC` default, `TBF_FPGA_LIBRARY`
  for the fpga-library path, and docs counts kept in agreement with the
  conformance report.

## 1.2.0 — 2026-12-04

Previous release (see git history).
