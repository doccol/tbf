"""Per-verb CLI command modules extracted from `tbf.cli`."""

from .configs_cmd import (
    _alias,
    _cmd_configs_run,
    _cmd_configs_show,
    _cmd_configs_sweep,
    _cmd_cosim_serve,
    _cmd_daemon,
    _cmd_flow,
    _need_tb,
    _require_tb,
)
from .env import _cmd_cache, _cmd_env_doctor, _cmd_env_sources, _cmd_sims, _sim_rows
from .formatters import (
    _clip,
    _diag_lines,
    _failure_line,
    _int_field,
    _short_reason,
    _verdict,
    format_llm,
)
from .forkline_cmds import (
    cmd_cdc,
    cmd_chaos,
    cmd_forkline_fault,
    cmd_forkline_fuzz,
)
from .forkline_verify_cmds import (
    cmd_close,
    cmd_diff,
    cmd_eq,
    cmd_fix,
    cmd_forkline_formal,
    cmd_hw_replay,
    cmd_mine,
    cmd_slice,
)
from .gate import cmd_gate
from .init import cmd_init
from .junit_out import (
    _deliver_junit,
    _emit_junit,
    _emit_junit_dirs,
    _junit_exit,
    _junit_wanted,
    _load_junit_summary,
)
from .probe import cmd_probe
from .signoff import cmd_signoff
from .watch import _plan_next_runs, run_watch_loop
from .wave import (
    _GUI_MARGIN_NS,
    _WAVE_FAIL_ONLY,
    _WAVE_REQUEST,
    _WAVE_SETTLED,
    ViewerCommand,
    _arm_wave_request,
    attach_fail_events,
    _default_wave_name,
    _focus_window,
    _gui_headless,
    _inject_wave_flags,
    _maybe_open_gui,
    _pick_viewer,
    _prepare_wave_dir,
    _questa_tcl_path,
    _safe_signal,
    _wave_arg,
    _wave_artifact,
    build_viewer_command,
    clip_events_for_fail,
    cone_signals,
    gui_focus,
    open_wave_gui,
    wave_path_for,
)
from .workspace_cmd import run_workspace_discover
from .xsim import cmd_xsim

__all__ = [
    "ViewerCommand",
    "build_viewer_command",
    "cmd_cdc",
    "cmd_chaos",
    "cmd_close",
    "cmd_diff",
    "cmd_eq",
    "cmd_fix",
    "cmd_forkline_fault",
    "cmd_forkline_formal",
    "cmd_forkline_fuzz",
    "cmd_gate",
    "cmd_hw_replay",
    "cmd_init",
    "cmd_mine",
    "cmd_probe",
    "cmd_signoff",
    "cmd_slice",
    "cmd_xsim",
    "cone_signals",
    "format_llm",
    "gui_focus",
    "open_wave_gui",
    "run_watch_loop",
    "run_workspace_discover",
    "wave_path_for",
]
