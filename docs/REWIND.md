# tbf rewind

`tbf verify rewind` is the canonical command. `tbf rewind` is a justified alias of that command. It does not print a deprecation warning. `tbf run --rewind` is the same soak-and-replay on the run parser only.

The soak runs in `<workdir>/rewind_soak` with `TBF_WAVE=0`, so fork NVC does not pass `--wave=fail.fst`. A passing soak copies that summary to `<workdir>/tbf_summary.json` and adds a `rewind` object. Exit status is 0 and there is no replay.

A failing soak (exit 1) replays in `<workdir>/rewind_replay` with waves on and `TBF_CONE_JSON_PATH` pointed at the replay `tbf_cone.json`. When `fail.fst` appears it is copied to `<workdir>/fail.fst`. The visible summary is the replay summary plus `rewind`. A tool error (exit 2) does not replay.

The default `rewind.mode` is `elab-cache` on GHDL, stock NVC, Questa, Windows, and fork. Linux fork copy-on-write is used only when a checkpoint is actually still live in this process (`TBF_CAP_CKPT` and open checkpoint pipes). The checkpoint API has no persistent on-disk image after the parent exits, so a finished soak degrades to elab-cache.

`TBF_WAVE=0` (also `off` or `no`) keeps waves off for an ordinary `tbf run` as well. The default remains waves on for fork.

See also [WHATIF.md](WHATIF.md) and [LLM_REFERENCE.md](LLM_REFERENCE.md).
