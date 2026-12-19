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
| 2026-12-17 01:57 | overview part 1 (0-2680s) | 2680s @ 0s, view 0-2680s, res 240, fps 0.08, frames | in 53,831 (cached 11,929) / out 1,069 (reasoning 0) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:03 | overview part 2 (2680-5354s) | 2674.04s @ 2680s, view 0-2674.04s, res 240, fps 0.08, frames | in 53,658 (cached 12,003) / out 1,006 (reasoning 10) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:06 | chunk c05 (chunk_template.txt) | 150s @ 1175s, view 0-150s, res 240, fps 1, frames+audio | in 46,720 (cached 12,411) / out 2,346 (reasoning 60) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:08 | chunk c13 (chunk_template.txt) | 170s @ 2474s, view 0-170s, res 240, fps 1, frames+audio | in 49,811 (cached 12,410) / out 2,561 (reasoning 45) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:10 | chunk c26 (chunk_template.txt) | 164s @ 4561s, view 0-164s, res 240, fps 1, frames+audio | in 48,957 (cached 12,411) / out 2,570 (reasoning 37) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:16 | chunk c01 (v2) | 165.5s @ 537.5s, view 0-165.5s, res 240, fps 1, frames+audio | in 49,178 (cached 12,461) / out 2,388 (reasoning 55) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:18 | chunk c02 (v2) | 161s @ 695s, view 0-161s, res 240, fps 1, frames+audio | in 48,781 (cached 12,456) / out 2,661 (reasoning 43) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:21 | chunk c03 (v2) | 176s @ 848s, view 0-176s, res 240, fps 1, frames+audio | in 51,528 (cached 12,457) / out 2,984 (reasoning 60) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:23 | chunk c04 (v2) | 167s @ 1016s, view 0-167s, res 240, fps 1, frames+audio | in 49,719 (cached 12,458) / out 2,430 (reasoning 92) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:25 | chunk c06 (v2) | 177s @ 1317s, view 0-177s, res 240, fps 1, frames+audio | in 51,405 (cached 12,458) / out 3,126 (reasoning 142) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:27 | chunk c07 (v2) | 165s @ 1486s, view 0-165s, res 240, fps 1, frames+audio | in 49,430 (cached 12,458) / out 2,780 (reasoning 94) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:30 | chunk c08 (v2) | 182s @ 1643s, view 0-182s, res 240, fps 1, frames+audio | in 51,902 (cached 22,440) / out 2,764 (reasoning 30) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:32 | chunk c09 (v2) | 169s @ 1850s, view 0-169s, res 240, fps 1, frames+audio | in 49,549 (cached 12,457) / out 2,470 (reasoning 51) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:34 | chunk c10 (v2) | 160s @ 2011s, view 0-160s, res 240, fps 1, frames+audio | in 48,484 (cached 12,456) / out 3,088 (reasoning 56) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:35 | chunk c11 (v2) | 150s @ 2163s, view 0-150s, res 240, fps 1, frames+audio | in 46,512 (cached 12,457) / out 1,685 (reasoning 56) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:37 | chunk c12 (v2) | 177s @ 2305s, view 0-177s, res 240, fps 1, frames+audio | in 50,646 (cached 12,458) / out 2,683 (reasoning 53) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:39 | chunk c14 (v2) | 159s @ 2636s, view 0-159s, res 240, fps 1, frames+audio | in 48,126 (cached 12,460) / out 2,399 (reasoning 91) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:47 | chunk c15 (v2) | 171s @ 2787s, view 0-171s, res 240, fps 1, frames+audio | in 50,077 (cached 24,914) / out 2,899 (reasoning 196) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:48 | chunk c16 (v2) | 180s @ 2950s, view 0-180s, res 240, fps 1, frames+audio | in 26,989 (cached 12,457) / out 633 (reasoning 23) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:50 | chunk c17 (v2) | 160s @ 3122s, view 0-160s, res 240, fps 1, frames+audio | in 48,306 (cached 12,458) / out 2,302 (reasoning 36) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:52 | chunk c18 (v2) | 168s @ 3274s, view 0-168s, res 240, fps 1, frames+audio | in 49,870 (cached 12,457) / out 2,706 (reasoning 30) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:54 | chunk c19 (v2) | 161s @ 3434s, view 0-161s, res 240, fps 1, frames+audio | in 48,327 (cached 22,442) / out 2,701 (reasoning 89) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:56 | chunk c20 (v2) | 177s @ 3587s, view 0-177s, res 240, fps 1, frames+audio | in 51,033 (cached 12,458) / out 2,705 (reasoning 57) | ok (verdict: see ASTRA.md) |
| 2026-12-17 02:58 | chunk c21 (v2) | 105.25s @ 3756s, view 0-105.25s, res 240, fps 1, frames+audio | in 40,869 (cached 12,459) / out 1,740 (reasoning 42) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:00 | chunk c22 (v2) | 176.5s @ 3917.5s, view 0-176.5s, res 240, fps 1, frames+audio | in 50,770 (cached 12,461) / out 2,416 (reasoning 63) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:02 | chunk c23 (v2) | 163s @ 4086s, view 0-163s, res 240, fps 1, frames+audio | in 49,013 (cached 22,441) / out 2,769 (reasoning 78) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:04 | chunk c24 (v2) | 166s @ 4241s, view 0-166s, res 240, fps 1, frames+audio | in 49,324 (cached 12,457) / out 2,901 (reasoning 50) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:06 | chunk c25 (v2) | 170s @ 4399s, view 0-170s, res 240, fps 1, frames+audio | in 50,098 (cached 12,459) / out 3,116 (reasoning 58) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:08 | chunk c27 (v2) | 169s @ 4717s, view 0-169s, res 240, fps 1, frames+audio | in 50,052 (cached 22,441) / out 3,166 (reasoning 83) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:10 | chunk c28 (v2) | 151s @ 4878s, view 0-151s, res 240, fps 1, frames+audio | in 47,624 (cached 12,456) / out 3,041 (reasoning 72) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:13 | chunk c29 (v2) | 170s @ 5021s, view 0-170s, res 240, fps 1, frames+audio | in 50,283 (cached 12,459) / out 3,401 (reasoning 75) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:15 | chunk c30 (v2) | 165.75s @ 5183s, view 0-165.75s, res 240, fps 1, frames+audio | in 49,397 (cached 12,459) / out 2,833 (reasoning 101) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:16 | chunk c05 (v2) | 150s @ 1175s, view 0-150s, res 240, fps 1, frames+audio | in 46,813 (cached 12,457) / out 2,597 (reasoning 95) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:18 | chunk c13 (v2) | 170s @ 2474s, view 0-170s, res 240, fps 1, frames+audio | in 49,904 (cached 12,458) / out 2,608 (reasoning 43) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:20 | chunk c26 (v2) | 164s @ 4561s, view 0-164s, res 240, fps 1, frames+audio | in 49,048 (cached 12,457) / out 2,740 (reasoning 113) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:23 | chunk c16 (v2) | 180s @ 2950s, view 0-180s, res 240, fps 1, frames+audio | in 51,112 (cached 12,459) / out 2,687 (reasoning 65) | ok (verdict: see ASTRA.md) |
| 2026-12-17 03:20 | SUMMARY of the full-match run (rows 01:55–03:20 above) | 2 overview + 3 pilot v1 + 31 chunk v2 (c16 re-asked: first answer lost frames after page 1) | in 1,757,146 (cached 499,749) / out 90,971 | yes: data/court7_2026-12-16/astra/annotations.json; pilot v1 answers superseded by v2 but kept in cache |
| 2026-12-17 04:25 | endings e01 (v1, 9 rallies) | 42s @ 0s, view 0-42s, res 240, fps 4, frames | in 61,495 (cached 12,611) / out 1,236 (reasoning 27) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:31 | endings e02 (v2, 10 rallies) | 40.5s @ 0s, view 0-40.5s, res 240, fps 4, frames | in 60,617 (cached 12,754) / out 1,434 (reasoning 40) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:33 | endings e03 (v2, 10 rallies) | 44s @ 0s, view 0-44s, res 240, fps 4, frames | in 64,085 (cached 12,756) / out 1,412 (reasoning 18) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:35 | endings e04 (v2, 10 rallies) | 40.25s @ 0s, view 0-40.25s, res 240, fps 4, frames | in 61,330 (cached 12,757) / out 1,431 (reasoning 42) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:37 | endings e05 (v2, 10 rallies) | 40.5s @ 0s, view 0-40.5s, res 240, fps 4, frames | in 60,518 (cached 12,755) / out 1,463 (reasoning 70) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:38 | endings e06 (v2, 9 rallies) | 42s @ 0s, view 0-42s, res 240, fps 4, frames | in 61,921 (cached 12,724) / out 1,323 (reasoning 68) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:40 | endings e07 (v2, 10 rallies) | 40.5s @ 0s, view 0-40.5s, res 240, fps 4, frames | in 60,748 (cached 12,756) / out 1,508 (reasoning 52) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:42 | endings e08 (v2, 10 rallies) | 42.5s @ 0s, view 0-42.5s, res 240, fps 4, frames | in 62,123 (cached 12,755) / out 1,405 (reasoning 41) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:45 | endings e09 (v2, 10 rallies) | 43.25s @ 0s, view 0-43.25s, res 240, fps 4, frames | in 62,970 (cached 12,756) / out 1,431 (reasoning 33) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:48 | endings e10 (v2, 10 rallies) | 42.5s @ 0s, view 0-42.5s, res 240, fps 4, frames | in 62,266 (cached 12,757) / out 1,480 (reasoning 104) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:51 | endings e11 (v2, 10 rallies) | 42s @ 0s, view 0-42s, res 240, fps 4, frames | in 62,034 (cached 12,756) / out 1,466 (reasoning 68) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:54 | endings e12 (v2, 10 rallies) | 41.75s @ 0s, view 0-41.75s, res 240, fps 4, frames | in 62,024 (cached 22,484) / out 1,438 (reasoning 49) | ok (verdict: see ASTRA.md) |
| 2026-12-17 04:57 | endings e13 (v2, 10 rallies) | 40.5s @ 0s, view 0-40.5s, res 240, fps 4, frames | in 60,685 (cached 12,756) / out 1,434 (reasoning 51) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:00 | endings e14 (v2, 10 rallies) | 44s @ 0s, view 0-44s, res 240, fps 4, frames | in 63,761 (cached 12,755) / out 1,429 (reasoning 23) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:02 | endings e15 (v2, 9 rallies) | 41.25s @ 0s, view 0-41.25s, res 240, fps 4, frames | in 61,140 (cached 12,724) / out 1,314 (reasoning 26) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:05 | endings e16 (v2, 10 rallies) | 43.5s @ 0s, view 0-43.5s, res 240, fps 4, frames | in 63,478 (cached 22,483) / out 1,411 (reasoning 38) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:08 | endings e17 (v2, 10 rallies) | 43.25s @ 0s, view 0-43.25s, res 240, fps 4, frames | in 63,187 (cached 12,756) / out 1,473 (reasoning 68) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:09 | endings e18 (v2, 10 rallies) | 42.75s @ 0s, view 0-42.75s, res 240, fps 4, frames | in 62,918 (cached 12,755) / out 1,381 (reasoning 22) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:11 | endings e19 (v2, 10 rallies) | 43.75s @ 0s, view 0-43.75s, res 240, fps 4, frames | in 64,276 (cached 12,756) / out 1,395 (reasoning 44) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:13 | endings e20 (v2, 8 rallies) | 31.75s @ 0s, view 0-31.75s, res 240, fps 4, frames | in 53,204 (cached 12,695) / out 1,216 (reasoning 25) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:13 | SUMMARY of the rally-endings pass (rows 04:25–05:13 above) | 20 calls (e01 v1 validation + e02–e20 v2), 195 rally endings, 4 fps, 838x240 two-panel source clips, frames only | in 1,234,780 (cached 274,301) / out 28,080 | yes: data/court7_2026-12-16/astra/endings.json; 33 windows started after the point ended (re-plan those) |
| 2026-12-17 05:19 | endings e21 (v3, 7 rallies) | 36.5s @ 0s, view 0-36.5s, res 240, fps 4, frames | in 57,534 (cached 22,390) / out 1,196 (reasoning 97) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:22 | endings e22 (v3, 7 rallies) | 36.5s @ 0s, view 0-36.5s, res 240, fps 4, frames | in 56,987 (cached 12,665) / out 1,194 (reasoning 65) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:24 | endings e23 (v3, 7 rallies) | 36.5s @ 0s, view 0-36.5s, res 240, fps 4, frames | in 57,038 (cached 12,663) / out 1,195 (reasoning 72) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:27 | endings e24 (v3, 7 rallies) | 36.5s @ 0s, view 0-36.5s, res 240, fps 4, frames | in 57,053 (cached 12,665) / out 1,183 (reasoning 79) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:29 | endings e25 (v3, 5 rallies) | 26s @ 0s, view 0-26s, res 240, fps 4, frames | in 48,052 (cached 12,602) / out 1,022 (reasoning 91) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:45 | SUMMARY of the endings redo (rows e21–e25 above) | 5 calls, 33 rallies whose first window began after the point, 5 s windows before it, prompt v3 | in 276,664 / out 5,790 | yes: 27/33 now have a winner, 5 still look already over; endings.json `superseded` keeps the first answers |
| 2026-12-17 05:43 | adjudication j1 (winners, 4 segments) | 48s @ 0s, view 0-48s, res 240, fps 3, frames | in 55,451 (cached 12,043) / out 873 (reasoning 47) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:45 | adjudication j2 (real_point, 5 segments) | 54.333s @ 0s, view 0-54.333s, res 240, fps 3, frames | in 59,412 (cached 12,087) / out 795 (reasoning 88) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:46 | adjudication j3 (gap, 5 segments) | 130.4s @ 0s, view 0-130.4s, res 240, fps 1.25, frames | in 62,117 (cached 12,123) / out 624 (reasoning 0) | ok (verdict: see ASTRA.md) |
| 2026-12-17 05:49 | SUMMARY adjudication j1-j3 (fuse v2 questions) | 3 calls: 4 whole rallies 3 fps, 5 possible non-points 3 fps, 5 gaps 1.25 fps; 838x240 two-panel | in 176,980 | yes: data/court7_2026-12-16/astra/adjudication.json |
| 2026-12-17 06:10 | visual QA v1: viewer condensed (real H.264) | 27.04s @ 0s, view 0-27.04s, res 600, fps 2, frames | in 54,275 (cached 11,675) / out 1,605 (reasoning 0) | ok (verdict: see ASTRA.md) |
| 2026-12-17 06:12 | visual QA v2: viewer vs rally replay | 42.52s @ 0s, view 0-42.52s, res 480, fps 2, frames | in 51,089 (cached 11,754) / out 1,781 (reasoning 0) | INCOMPLETE_DELIVERY: 86/85 frames, 13 pages, final page True (cached, not re-asked) |
| 2026-12-17 06:30 | SUMMARY visual QA (rows 06:10–06:12 above) | 2 calls: screen recordings of the app (Viewer condensed, Viewer vs Rally replay), fps 2, res 600/480, frames | in 105,364 (cached 23,429) / out 3,386 | yes: meta/reviews/2026-12-17-astra-visual-qa.md; the v2 "INCOMPLETE_DELIVERY" is a false alarm (all 86 frames arrived; the token floor assumes 16:9, these frames are 16:10) |
| 2026-12-17 08:22 | adjudication round 2 k01 (8 rallies) | 67.6s @ 0s, view 0-67.6s, res 240, fps 2.5, frames | in 61,673 (cached 12,237) / out 1,148 (reasoning 92) | ok (verdict: see ASTRA.md) |
| 2026-12-17 08:26 | adjudication round 2 k02 (8 rallies) | 72s @ 0s, view 0-72s, res 240, fps 2.5, frames | in 64,633 (cached 12,251) / out 1,203 (reasoning 90) | ok (verdict: see ASTRA.md) |
| 2026-12-17 08:32 | adjudication round 2 k03 (8 rallies) | 71.6s @ 0s, view 0-71.6s, res 240, fps 2.5, frames | in 65,362 (cached 12,251) / out 1,166 (reasoning 88) | ok (verdict: see ASTRA.md) |
| 2026-12-17 08:36 | adjudication round 2 k04 (8 rallies) | 73.2s @ 0s, view 0-73.2s, res 240, fps 2.5, frames | in 65,594 (cached 12,260) / out 1,149 (reasoning 42) | ok (verdict: see ASTRA.md) |
| 2026-12-17 08:40 | adjudication round 2 k05 (8 rallies) | 72.4s @ 0s, view 0-72.4s, res 240, fps 2.5, frames | in 65,232 (cached 12,250) / out 1,146 (reasoning 70) | ok (verdict: see ASTRA.md) |
| 2026-12-17 08:45 | adjudication round 2 k06 (8 rallies) | 72.4s @ 0s, view 0-72.4s, res 240, fps 2.5, frames | in 65,046 (cached 12,256) / out 1,152 (reasoning 74) | ok (verdict: see ASTRA.md) |
| 2026-12-17 08:50 | adjudication round 2 k07 (8 rallies) | 70.4s @ 0s, view 0-70.4s, res 240, fps 2.5, frames | in 63,534 (cached 12,249) / out 1,139 (reasoning 73) | ok (verdict: see ASTRA.md) |
| 2026-12-17 08:54 | adjudication round 2 k08 (8 rallies) | 72.8s @ 0s, view 0-72.8s, res 240, fps 2.5, frames | in 64,816 (cached 12,256) / out 1,135 (reasoning 69) | ok (verdict: see ASTRA.md) |
| 2026-12-17 08:55 | SUMMARY adjudication round 2 k01-k08 | 64 rallies, 2.5 fps whole-rally clips (last 7 s of long ones), 838x240 two-panel | in 515,890 / out 9,238 | yes: adjudication.json round2; 19 flips (10 at conf >= 0.7) |
| 2026-12-17 10:07 | Browser MCP inspection (direct video_view, c4024f54) | 15s WebM, res 300, 0.6 fps, silent | unavailable (no nested codex exec) | 9/9 samples, loads paused on Rally 1 |
| 2026-12-17 10:10 | Direct Playwright rally navigation (video_view a43d1409) | 18.6s WebM, 4–18.6s, 0.5 fps res 320 | unavailable | 8/8 samples, play and skip confirmed |
| 2026-12-17 | Visual-only player identification (36fd1a8b) | Playwright WebM, metadata and frame request interrupted | unavailable | No frames reviewed |
| 2026-12-17 (time not logged) | R111 Playwright visual count | Native Video Understanding, silent browser recordings 1a59719e (0–29.5s 1 fps) and b52470c5 (3–13s 3 fps, 11.5–12.9s 5 fps, 12.75–13.85s 3 fps). Two metadata uploads, four windows plus pagination. Cache work/court7_2026-12-16/astra/browser/r111.txt. | not logged | see cache |
| 2026-12-17 15:08 | ball overlay playback audit (step E), 5 viewer clips | 32.4s @ 0s, view 0-32.4s, res 340, fps 4, frames | in 0 (cached 0) / out 0 (reasoning 0) | FAILED rc=1: 'Error loading config.toml: invalid transport\nin `mcp_servers.local-video`\n\n' |
| 2026-12-17 15:10 | ball overlay playback audit (step E), 5 viewer clips | 32.4s @ 0s, view 0-32.4s, res 340, fps 4, frames | in 52,856 (cached 12,094) / out 2,624 (reasoning 0) | ok (verdict: see ASTRA.md) |
| 2026-12-17 15:12 | SUMMARY ball overlay playback audit (step E) | 1 paid call (the 15:08 row failed at codex config load, 0 tokens: ~/.codex/config.toml no longer defines local-video, so the wrapper flag `-c mcp_servers.local-video.enabled=false` breaks it; dropped for this run) | in 52,856 (cached 12,094) / out 2,624 | yes: 130/130 frames delivered; cache work/court7_2026-12-16/astra/browser/overlay_audit/ |
| 2026-12-19 18:26 | homeserver Docker smoke test | 20s @ 1159s, view 0-20s, res 240, fps 1, frames | in 0 (cached 0) / out 0 (reasoning 0) | FAILED rc=1: '{"type":"turn.failed","error":{"message":"Your access token could not be refreshed. Please log out and sign in again."}}' |
| 2026-12-19 18:27 | SUMMARY homeserver Docker smoke test | 1 call, 0 tokens: codex on homeserver holds a ChatGPT login from 2026-05-28 whose refresh token is dead (models list, codex_apps MCP and the turn all 401); no model request was made. No sandbox error before the turn | in 0 / out 0 | no: needs `codex login` on homeserver, then re-run (TASKS "Infrastructure") |
