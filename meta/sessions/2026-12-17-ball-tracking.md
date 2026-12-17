# Ball overlay handoff, 17 December 2026

Branch `improve/ball-tracking` off b4faaf5. User wants ~99% on normal shots, economical Astra playback checks and local tracking in routine use. Preserve unrelated pre-existing edits to meta/ASTRA_USAGE.md and untracked court7 overrides.json. Do not merge to main.

- v4 decodes 50 Hz candidate paths across hit boundaries, bridges short gaps using both velocities, aligns to 25 Hz proxy motion, centres blurred streaks and renders at presented video timestamps. Separate image_conf and image_run keep the marker independent of 3D. Existing flight checkpoints retained. See docs/BALL.md. New matches now automatically score missing verifier caches (CPU hours, --skip-verifier for a quick pass).
- Development easy marker within 12 / 24 source px improved from 37 / 47 to 63 / 66 of 67 in scratch (work/sync/refine.json). Missing markers count as errors. Frame sample biased toward visible motion, not whole-shot accuracy. Original validation 105 / 145 of 211. See docs/BALL_BENCH.md. No final validation yet. Simultaneous balls still fool it, e.g. R165 pre-serve at 4780.76. Supplemental detector experiments in work/vision were stopped, no production dependency.
- Local full export and fuse launched via bash work/sync/finish.sh redirected to work/sync/final.log, alongside proxy cache prefill work/sync/cache.py (101/195 windows at handoff). Check processes and logs first. If interrupted, rerun finish.sh once, caches resume automatically. Baselines work/sync/baseline.json and baseline-match.json. Check match differences (expect provenance only), review tracks.json and run node scripts/ball-bench.mjs data/court7_2026-12-16 with and without --validation. Run scripts/test.sh again after regeneration (all 29 passed before final edits outside sandbox, sandbox Node spawn EPERM). Commit generated files explicitly.
- No Astra calls or continuous video review this session. User specifically wants native Astra video review. Next, follow AGENTS.md and meta/ASTRA.md for a short Playwright playback audit of actual v4 overlay, including fast shots and reacquisition, delegate footage to Astra, cache and log usage. Inspect notes and delivery. Compare with measured errors. Do not claim 99% from stills alone.

## Completion update

Both background jobs finished successfully (exit 0). Cache generation, full export, fusion and marker benchmarks completed. Only provenance changed in match.json. Results in work/sync/final.log supersede scratch scores above.

| Final sample | Marker shown | Within 12 px | Within 24 px |
|---|---:|---:|---:|
| Development easy | 100% | 62/67 (92.5%) | 65/67 (97.0%) |
| Validation easy | 99.1% | 194/211 (91.9%) | 203/211 (96.2%) |
| Validation easy outside original verifier training | 100% | 81/87 (93.1%) | 86/87 (98.9%) |
| All labelled validation frames | 99.2% | 227/244 (93.0%) | 236/244 (96.7%) |

The strict 99% target remains open. The user requested only this log update after completion. Generated files remain uncommitted. Post-export suite and Astra playback review remain pending.
