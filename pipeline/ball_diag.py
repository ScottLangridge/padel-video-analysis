"""Diagnose video ball-marker errors against labelled stills (docs/BALL_BENCH.md).

  .venv/bin/python pipeline/ball_diag.py --labels data/<m>/labels/<file>.json [--ids ...]
        [--limit-px 12] [--out work/<m>/balldiag/<name>]
  .venv/bin/python pipeline/ball_diag.py --labels ... --bias

The marker is computed by the viewer's own code (scripts/ball-marker.mjs, the same path as
scripts/ball-bench.mjs) from data/<m>/match.json + tracks.json. For each labelled sample whose
marker is more than --limit-px from the label (or missing; or a marker on a status "none" sample)
it writes one record to summary.json and one PNG panel, and prints one summary line.

Record fields (source px unless stated; proxy frame k = round(t*25) = source frame 2k):
  d                distance marker - label (null: no marker)
  image_conf/run   of the drawn trail point at t; run_t0/run_t1 the time extent of that run in tracks.json
  timing           marker distance to the label when the marker is taken 1 and 2 proxy frames
                   earlier/later (-2..+2): small at +-1 means a timing (sync/phase) error
  label_cand       nearest tracker candidate to the label at source frames 2k-1..2k+1:
                   frame, dist, score (verifier; null = NaN, window edge), static (ball.mark_static)
  marker_cand      the same for the marker
  label_cand_by_frame, marker_cand_by_frame
                   the same per source frame 2k-1, 2k, 2k+1 (which half-frame phase each sits on)
  label_cand_kept  the label's candidate (within --cand-px) passed the 0.44 verifier cut of
                   ball_image.image_samples (null: no candidate within --cand-px)
  along/across     the offset marker - label projected on the track's own image velocity at t
                   (from the marker at t +- 1 proxy frame); across > 0 is to the right of the
                   motion as seen on screen (image v points down)
  hint             a first guess at the cause, by fixed rules (see hint()): verify on the panel

Panel: proxy frames k-1, k, k+1 cropped around label (green ring, frame k only) and marker (red
ring; thin red at k+-1), candidates of the matching source frames as dots (blue = low verifier
score, yellow = high, white = unscored, cross = static), and a full-frame thumbnail.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402

ROOT = config.ROOT
PROXY_FPS = 25.0
VERIFIER_CUT = 0.44            # ball_image.image_samples
SPEED_BINS = (0, 10, 30, 60, math.inf)   # source px per proxy frame (40 ms)


# ---------------------------------------------------------------- pure helpers

def along_across(offset, velocity, eps=1e-6):
    """Signed components of `offset` along and across the direction of `velocity` (2-vectors or
    (N, 2) arrays). across = d_x*o_y - d_y*o_x: > 0 is right of the motion on screen (image v down).
    NaN where the speed is below eps."""
    o = np.asarray(offset, float)
    v = np.asarray(velocity, float)
    speed = np.linalg.norm(v, axis=-1)
    with np.errstate(invalid="ignore", divide="ignore"):
        d = v / np.where(speed > eps, speed, np.nan)[..., None]
    along = np.sum(o * d, axis=-1)
    across = d[..., 0] * o[..., 1] - d[..., 1] * o[..., 0]
    return along, across


def velocity(prev, cur, nxt):
    """Central difference of three points (None = unknown), one-sided where one is missing."""
    if prev is not None and nxt is not None:
        return (np.subtract(nxt, prev)) / 2.
    if cur is not None and nxt is not None:
        return np.subtract(nxt, cur).astype(float)
    if cur is not None and prev is not None:
        return np.subtract(cur, prev).astype(float)
    return None


def hint(r, limit):
    """A first guess at the error's cause from the record (rules in order; check the panel)."""
    if r["label"] is None:
        return "false-marker"
    if r["marker"] is None:
        return "missing"
    near = [v for k, v in r["timing"].items() if k in ("-1", "+1") and v is not None]
    if near and min(near) <= limit:
        return "timing"
    lc = r["label_cand"]
    if r["d"] <= 2.5 * limit:
        # small error: mostly along the motion = sub-frame timing or streak centring; across = centring
        a, c = r.get("along"), r.get("across")
        if a is not None and abs(a) > 2 * abs(c):
            return "small-along"
        return "small-across" if a is not None else "small"
    if r["label_cand_kept"] is None:
        return "no-candidate"
    if not r["label_cand_kept"]:
        return "verifier-cut" + ("+static" if lc and lc["static"] else "")
    return "decoder"


# ---------------------------------------------------------------- data

def load_tracks(path):
    g = json.load(open(path))
    g = g["groups"]["ball"] if "groups" in g else g["group"]
    rate, cols = g["rate_hz"], g["columns"]
    spans = []
    for s in g["spans"]:
        d = s["data"]["ball"]
        arr = {k: np.array([np.nan if x is None else x * cols[k]["scale"] for x in d[k]], float)
               for k in ("u", "v", "image_conf", "image_run")}
        arr["t"] = s["t0"] + np.arange(s["n"]) / rate
        spans.append({"rally_id": s["rally_id"], "t0": s["t0"], "n": s["n"], **arr})
    return spans, rate


def span_at(spans, t, rate):
    for s in spans:
        i = int(round((t - s["t0"]) * rate))
        if 0 <= i < s["n"]:
            return s, i
    return None, None


def run_extent(s, i):
    """Time extent of the image run containing sample i (contiguous drawn samples, same run id)."""
    if s is None or not np.isfinite(s["u"][i]):
        return None, None
    run = s["image_run"][i]
    same = lambda j: np.isfinite(s["u"][j]) and (s["image_run"][j] == run or
                                                 (np.isnan(run) and np.isnan(s["image_run"][j])))
    a = b = i
    while a > 0 and same(a - 1):
        a -= 1
    while b < s["n"] - 1 and same(b + 1):
        b += 1
    return round(float(s["t"][a]), 3), round(float(s["t"][b]), 3)


class Window:
    """Candidates + verifier scores + static flags of one rally window (ball.overlay_samples)."""
    _cache: dict = {}

    @classmethod
    def get(cls, match, rally_id):
        if rally_id not in cls._cache:
            cls._cache[rally_id] = cls(match, rally_id)
        return cls._cache[rally_id]

    def __init__(self, match, rally_id):
        from ball_cache import BallCache, load_calibration, window_tag
        from ball_camera import Camera
        from ball_detect import Cands
        d = Path(BallCache(match).root)
        self.ok = False
        rp = d / "rallies" / f"{rally_id}.json"
        if not rp.exists():
            return
        rec = json.load(open(rp))
        if "error" in rec:
            return
        tag = window_tag(rec["t0"], rec["t1"])
        cp, vp = d / "cands" / f"cands_{tag}.npz", d / "verif" / f"verif_{tag}.npy"
        if not cp.exists() or not vp.exists():
            return
        with np.load(cp) as z:
            arr = z["cands"].astype(np.float64)
        self.score = np.load(vp).astype(float)
        self.frame, self.uv = arr[:, 0].astype(np.int64), arr[:, 1:3]
        cam = Camera(load_calibration(match))
        c = Cands(arr.astype(np.float32), cam, rec["fps"])
        c.mark_static()
        self.static = np.zeros(len(arr), bool)
        self.static[c.order] = c.static
        self.ok = True

    def at(self, frames):
        m = np.isin(self.frame, frames)
        return np.flatnonzero(m)

    def nearest(self, frames, uv):
        idx = self.at(frames)
        if uv is None or not len(idx):
            return None
        dist = np.hypot(*(self.uv[idx] - uv).T)
        j = idx[np.argmin(dist)]
        sc = self.score[j]
        return {"frame": int(self.frame[j]), "uv": [round(float(x), 1) for x in self.uv[j]],
                "dist": round(float(dist.min()), 1), "score": None if not np.isfinite(sc) else round(float(sc), 3),
                "static": bool(self.static[j])}


def markers(match_dir, times):
    p = subprocess.run(["node", str(ROOT / "scripts" / "ball-marker.mjs"), str(match_dir)],
                       input=json.dumps(times), capture_output=True, text=True, check=True, cwd=ROOT)
    return {round(r["t"], 4): r for r in json.loads(p.stdout)}


def load_samples(path):
    """Labelled samples with a ball position, plus status "none" samples (id, rally, t, label)."""
    out = []
    for s in json.load(open(path))["samples"]:
        st = s.get("status")
        sid = s.get("id") or f"{s['rally']}@{s['t']}"
        if s.get("u") is not None and st in (None, "ball"):
            out.append({"id": sid, "rally": s.get("rally"), "t": s["t"], "label": [s["u"], s["v"]]})
        elif st == "none":
            out.append({"id": sid, "rally": s.get("rally"), "t": s["t"], "label": None})
    return out


# ---------------------------------------------------------------- analysis

OFFS = (-2, -1, 0, 1, 2)


def analyse(samples, match, match_dir, limit, cand_px, errors_only=True):
    spans, rate = load_tracks(match_dir / "tracks.json")
    times = sorted({round(s["t"] + o / PROXY_FPS, 4) for s in samples for o in OFFS})
    mk = markers(match_dir, times)
    out = []
    for s in samples:
        k = int(round(s["t"] * PROXY_FPS))
        m = {o: mk[round(s["t"] + o / PROXY_FPS, 4)] for o in OFFS}
        pt = {o: m[o]["point"] for o in OFFS}
        label, marker = s["label"], pt[0]
        d = None if (label is None or marker is None) else math.hypot(marker[0] - label[0], marker[1] - label[1])
        if errors_only:
            if label is None and marker is None:
                continue
            if label is not None and d is not None and d <= limit:
                continue
        vel = velocity(pt[-1], pt[0], pt[1])
        r = {"id": s["id"], "rally": s["rally"], "t": s["t"], "proxy_frame": k,
             "label": label, "marker": None if marker is None else [round(x, 1) for x in marker],
             "d": None if d is None else round(d, 1),
             "image_conf": m[0]["conf"], "image_run": m[0]["run"],
             "timing": {f"{o:+d}" if o else "0": (None if label is None or pt[o] is None else
                        round(math.hypot(pt[o][0] - label[0], pt[o][1] - label[1]), 1)) for o in OFFS},
             "markers": {f"{o:+d}" if o else "0": pt[o] for o in OFFS},
             "velocity": None if vel is None else [round(float(x), 1) for x in vel]}
        sp, i = span_at(spans, s["t"], rate)
        r["track_rally"] = sp["rally_id"] if sp else None
        r["run_t0"], r["run_t1"] = run_extent(sp, i) if sp else (None, None)
        if label is not None and marker is not None:
            off = np.subtract(marker, label)
            r["du"], r["dv"] = round(float(off[0]), 1), round(float(off[1]), 1)
            if vel is not None:
                a, c = along_across(off, vel)
                r["along"] = None if np.isnan(a) else round(float(a), 1)
                r["across"] = None if np.isnan(c) else round(float(c), 1)
        frames = [2 * k - 1, 2 * k, 2 * k + 1]
        w = Window.get(match, sp["rally_id"]) if sp else None
        if errors_only and w is not None and w.ok:
            r["label_cand"] = w.nearest(frames, label)
            r["marker_cand"] = w.nearest(frames, marker)
            # per source frame: which of 2k-1, 2k, 2k+1 the label and the marker sit on (half-frame phase)
            r["label_cand_by_frame"] = {f"{o:+d}" if o else "0": w.nearest([2 * k + o], label) for o in (-1, 0, 1)}
            r["marker_cand_by_frame"] = {f"{o:+d}" if o else "0": w.nearest([2 * k + o], marker) for o in (-1, 0, 1)}
            lc = r["label_cand"]
            r["label_cand_kept"] = (None if lc is None or lc["dist"] > cand_px else
                                    bool(lc["score"] is not None and lc["score"] >= VERIFIER_CUT))
        elif errors_only:
            r["label_cand"] = r["marker_cand"] = r["label_cand_kept"] = None
            r["label_cand_by_frame"] = r["marker_cand_by_frame"] = None
        if errors_only:
            r["hint"] = hint(r, limit)
        out.append(r)
    return out


def bias(records):
    def stats(rows, name):
        if not rows:
            return
        a = np.array([[r["du"], r["dv"], r.get("along", np.nan) if r.get("along") is not None else np.nan,
                       r.get("across") if r.get("across") is not None else np.nan] for r in rows], float)
        mean, med = np.nanmean(a, axis=0), np.nanmedian(a, axis=0)
        print(f"  {name:<14} n {len(rows):4d}  mean du {mean[0]:+6.2f} dv {mean[1]:+6.2f} along {mean[2]:+6.2f} "
              f"across {mean[3]:+6.2f} | median du {med[0]:+6.2f} dv {med[1]:+6.2f} along {med[2]:+6.2f} across {med[3]:+6.2f}")
    rows = [r for r in records if r.get("du") is not None]
    print(f"Signed offset marker - label (source px). along/across the track velocity; across > 0 = right of motion on screen.")
    for name, sub in (("all", rows), ("d <= 24 px", [r for r in rows if r["d"] <= 24])):
        print(name)
        stats(sub, "all speeds")
        for lo, hi in zip(SPEED_BINS, SPEED_BINS[1:]):
            sel = [r for r in sub if r["velocity"] is not None and lo <= math.hypot(*r["velocity"]) < hi]
            stats(sel, f"speed {lo}-{hi if hi < math.inf else 'inf'}")
        stats([r for r in sub if r["velocity"] is None], "speed unknown")


# ---------------------------------------------------------------- panels

def _colour(score):
    if score is None or not np.isfinite(score):
        return (255, 255, 255)
    s = float(np.clip(score, 0, 1))
    return (int(255 * (1 - s)), int(255 * s), int(255 * s))   # BGR: blue -> yellow


def _read(cap, k):
    import cv2
    cap.set(cv2.CAP_PROP_POS_FRAMES, k)
    ok, frame = cap.read()
    return frame if ok else None


def panel(r, cap, win, scale, out_path):
    import cv2
    k = r["proxy_frame"]
    frames = {o: _read(cap, k + o) for o in (-1, 0, 1)}
    h, w = next(f for f in frames.values() if f is not None).shape[:2]
    P = lambda uv: None if uv is None else (uv[0] * scale, uv[1] * scale)
    lab, mar = P(r["label"]), P(r["marker"])
    pts = [p for p in (lab, mar) if p is not None]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    if max(xs) - min(xs) > 200 or max(ys) - min(ys) > 200:
        centres = [p for p in (lab, mar) if p is not None]          # two crops, one per ring
        boxes = [(c[0] - 80, c[1] - 80, c[0] + 80, c[1] + 80) for c in centres]
    else:
        pad = 40
        x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
        side = max(160, x1 - x0, y1 - y0)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        boxes = [(cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2)]
    H = 320
    rows = []
    for (bx0, by0, bx1, by1) in boxes:
        bw, bh = int(round(bx1 - bx0)), int(round(by1 - by0))
        x0, y0 = int(max(0, min(w - bw, bx0))), int(max(0, min(h - bh, by0)))
        x1, y1 = min(w, x0 + bw), min(h, y0 + bh)
        z = H / (y1 - y0)
        tiles = []
        for o in (-1, 0, 1):
            f = frames[o]
            if f is None:
                tiles.append(np.zeros((H, int((x1 - x0) * z), 3), np.uint8))
                continue
            tile = cv2.resize(f[y0:y1, x0:x1], (int((x1 - x0) * z), H), interpolation=cv2.INTER_CUBIC)
            T = lambda p: (int(round((p[0] - x0) * z)), int(round((p[1] - y0) * z)))
            if win is not None and win.ok:
                for j in win.at([2 * (k + o) - 1, 2 * (k + o), 2 * (k + o) + 1]):
                    p = T((win.uv[j][0] * scale, win.uv[j][1] * scale))
                    if 0 <= p[0] < tile.shape[1] and 0 <= p[1] < tile.shape[0]:
                        c = _colour(win.score[j])
                        if win.static[j]:
                            cv2.drawMarker(tile, p, c, cv2.MARKER_TILTED_CROSS, 8, 1)
                        else:
                            cv2.circle(tile, p, 3, c, -1)
            mo = P(r["markers"]["0" if o == 0 else f"{o:+d}"])
            if mo is not None:
                cv2.circle(tile, T(mo), int(6 * z), (0, 0, 255), 2 if o == 0 else 1)
            if o == 0 and lab is not None:
                cv2.circle(tile, T(lab), int(6 * z) + 3, (0, 255, 0), 2)
            cv2.putText(tile, f"k{o:+d}" if o else "k", (6, 20), cv2.FONT_HERSHEY_SIMPLEX, .6, (255, 255, 255), 2)
            tiles.append(tile)
        rows.append(np.hstack(tiles))
    width = max(t.shape[1] for t in rows)
    rows = [np.pad(t, ((0, 0), (0, width - t.shape[1]), (0, 0))) for t in rows]
    # full-frame thumbnail with both rings
    th_w = min(width, 480)
    th_h = int(h * th_w / w)
    thumb = cv2.resize(frames[0] if frames[0] is not None else np.zeros((h, w, 3), np.uint8), (th_w, th_h))
    s2 = th_w / w
    if mar is not None:
        cv2.circle(thumb, (int(mar[0] * s2), int(mar[1] * s2)), 8, (0, 0, 255), 2)
    if lab is not None:
        cv2.circle(thumb, (int(lab[0] * s2), int(lab[1] * s2)), 11, (0, 255, 0), 2)
    text = np.zeros((th_h, width - th_w, 3), np.uint8)
    def cand(c):
        if c is None:
            return "-"
        return f"{c['dist']:.0f}px s{'nan' if c['score'] is None else format(c['score'], '.2f')}" + \
            (" static" if c["static"] else "")
    by = lambda key: " | ".join(cand(c) for c in (r.get(key) or {}).values()) or "-"
    conf = "-" if r["image_conf"] is None else f"{r['image_conf']:.2f}"
    lines = [f"{r['id']}  k {k}  hint: {r.get('hint')}",
             f"d {r['d']}  conf {conf}  run {r['image_run']} [{r['run_t0']}, {r['run_t1']}]",
             "timing k-2..k+2: " + " ".join(str(r["timing"][x]) for x in ("-2", "-1", "0", "+1", "+2")),
             f"along {r.get('along')}  across {r.get('across')}  vel {r['velocity']}",
             f"label cand: {cand(r.get('label_cand'))}  kept {r.get('label_cand_kept')}",
             "  2k-1|2k|2k+1: " + by("label_cand_by_frame"),
             f"marker cand: {cand(r.get('marker_cand'))}",
             "  2k-1|2k|2k+1: " + by("marker_cand_by_frame"),
             "green label, red marker; dots blue..yellow = score, x static"]
    for i, line in enumerate(lines):
        cv2.putText(text, line, (6, 18 + 19 * i), cv2.FONT_HERSHEY_SIMPLEX, .42, (255, 255, 255), 1, cv2.LINE_AA)
    img = np.vstack(rows + [np.hstack((thumb, text))])
    if img.shape[0] * img.shape[1] > 1_000_000:
        f = math.sqrt(1_000_000 / (img.shape[0] * img.shape[1]))
        img = cv2.resize(img, (int(img.shape[1] * f), int(img.shape[0] * f)), interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(out_path), img)


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--labels", required=True)
    ap.add_argument("--ids", nargs="*", help="sample ids (random set) or <rally>@<t>, or rally ids")
    ap.add_argument("--limit-px", type=float, default=12.)
    ap.add_argument("--cand-px", type=float, default=12., help="label candidate match radius (source px)")
    ap.add_argument("--out")
    ap.add_argument("--bias", action="store_true", help="signed offset statistics over all labelled samples")
    ap.add_argument("--no-panels", action="store_true")
    a = ap.parse_args(argv)
    lp = Path(a.labels).resolve()
    match_dir = lp.parent.parent
    match = match_dir.name
    samples = load_samples(lp)
    if a.ids:
        ids = set(a.ids)
        samples = [s for s in samples if s["id"] in ids or s["rally"] in ids]
    if a.bias:
        recs = analyse([s for s in samples if s["label"] is not None], match, match_dir, a.limit_px, a.cand_px,
                       errors_only=False)
        bias(recs)
        return
    recs = analyse(samples, match, match_dir, a.limit_px, a.cand_px)
    out = Path(a.out) if a.out else ROOT / "work" / match / "balldiag" / lp.stem
    out.mkdir(parents=True, exist_ok=True)
    cap = None
    if not a.no_panels:
        import cv2
        video = config.media(match)["p720"]
        cap = cv2.VideoCapture(str(video))
        src = json.load(open(match_dir / "match.json"))["video"]
        scale = src["proxy"]["width"] / src["source"]["width"]
    print(f"{len(recs)} errors > {a.limit_px:g} px of {len(samples)} samples -> {out}")
    print(f"{'id':<16} {'t':>8} {'d':>6} {'conf':>5} {'run':>4} {'t-1':>6} {'t+1':>6} {'along':>6} {'across':>6} "
          f"{'lab.cand d/score':>17} {'kept':>5} {'lab@2k-1/2k/2k+1':>17}  hint")
    for r in recs:
        lc = r.get("label_cand")
        if r["label"] is None:          # false marker: show the candidate under the marker (m:)
            lc = r.get("marker_cand")
        cand = None if lc is None else ("m:" if r["label"] is None else "") + f"{lc['dist']}/{lc['score']}"
        byf = "/".join("-" if c is None else f"{c['dist']:.0f}" for c in (r.get("label_cand_by_frame") or {}).values())
        name = "".join(c if c.isalnum() or c in "._-" else "_" for c in f"{r['id']}")
        if cap is not None:
            r["panel"] = str(out / f"{name}.png")
            panel(r, cap, Window.get(match, r["track_rally"]) if r["track_rally"] else None, scale, r["panel"])
        f = lambda x, w=6: f"{'-' if x is None else x:>{w}}"
        print(f"{r['id']:<16} {r['t']:>8} {f(r['d'])} {f(r['image_conf'] and round(r['image_conf'], 2), 5)} "
              f"{f(r['image_run'], 4)} {f(r['timing']['-1'])} {f(r['timing']['+1'])} {f(r.get('along'))} "
              f"{f(r.get('across'))} {f(cand, 17)} "
              f"{f(r.get('label_cand_kept'), 5)} {byf:>17}  {r['hint']}")
    if cap is not None:
        cap.release()
    counts = {}
    for r in recs:
        counts[r["hint"]] = counts.get(r["hint"], 0) + 1
    print("hints:", ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])))
    json.dump({"labels": str(lp), "limit_px": a.limit_px, "records": recs}, open(out / "summary.json", "w"), indent=1)


if __name__ == "__main__":
    main()
