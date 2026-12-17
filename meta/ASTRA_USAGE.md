# Astra usage ledger

Credits refresh every 5h. Log every `codex exec` call here.

| time | purpose | input (clip len/res/fps) | tokens | useful? |
|---|---|---|---|---|
| 00:20 | smoke test: describe localhost:3000 via record_localhost | 15s webm | 9,331 | yes, worked |
| 2026-12-17 01:31 | exp1 rally list (overhead probe) | 60s @ 1140s, view 0-60s, res 240, fps 2, frames | in 52,323 (cached 35,643) / out 318 (reasoning 10) | partial: model looped pages itself in 4 requests; exec cap kept 35 of 120 frames (17.5 s); 1 rally |
| 2026-12-17 01:34 | exp2 shot list, one rally, dense | 12s @ 1159s, view 0-12s, res 360, fps 10, frames+audio | in 29,230 (cached 11,579) / out 716 (reasoning 31) | partial: exec max_output_tokens=10000 dropped 99/120 frames; audio-only times after 2 s |
| 2026-12-17 01:36 | exp3 = exp2 with code-mode output cap lifted | 12s @ 1159s, view 0-12s, res 360, fps 10, frames+audio | in 48,639 (cached 11,579) / out 733 (reasoning 34) | YES: all 120 frames; 5 hits, times within ~0.05 s of visual contact, near hitters correct |
| 2026-12-17 01:39 | exp4 batched 3-min rally+hit list, sparse frames + audio | 180s @ 1140s, view 0-180s, res 240, fps 2, frames+audio | in 50,849 (cached 11,598) / out 1,103 (reasoning 20) | partial: exec yielded at 30 s, model answered from 103.5 s; fps2+audio hits MAD 0.07 s |
| 2026-12-17 01:44 | exp5 = exp4 with exec yield/output limits lifted | 180s @ 1140s, view 0-180s, res 240, fps 2, frames+audio | in 23,690 (cached 11,646) / out 393 (reasoning 0) | NO: 94 MB output > 64 MiB exec cap, nothing delivered (wasted ~24k tokens) |
| 2026-12-17 01:47 | exp6 batched 3-min rally+hit list, fps1 + audio | 180s @ 1140s, view 0-180s, res 240, fps 1, frames+audio | in 50,930 (cached 11,705) / out 1,787 (reasoning 41) | YES: 7 rallies/52 hits in 3 min; MAD 0.12 s, p90 0.26 s; near hitters 5/5 correct |
