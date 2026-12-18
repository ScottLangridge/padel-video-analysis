import json
import sys
sys.path.insert(0, "/home/scott/personal/padel-video-coach")
from pathlib import Path
from pipeline import astra
D = Path(__file__).parent
Q = Path("/home/scott/personal/padel-video-coach/work/qa")
which = sys.argv[1]
cfg = {"1": ("astra_viewer_condensed.webm", "p1.txt", 27.04, 600, 51.7e6, "visual QA v1: viewer condensed (real H.264)"),
       "2": ("astra_viewer_vs_replay.webm", "p2.txt", 42.52, 480, 31.5e6, "visual QA v2: viewer vs rally replay")}[which]
clip, pf, dur, res, est, purpose = cfg
r = astra.ask("court7_2026-12-16", (D / pf).read_text(), json.load(open(D / "schema.json")), start=0, dur=dur,
              fps=2, res=res, clip=Q / clip, payload_est=est, purpose=purpose, tag=f"visual_qa_{which}")
(D / f"result_{which}.json").write_text(json.dumps(r, indent=1))
print(r["status"], r["usage"], r["delivery"])
print(json.dumps(r["answer"], indent=1))
