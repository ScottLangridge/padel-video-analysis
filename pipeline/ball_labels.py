"""Blind, tracker-independent ball labels for the overlay benchmark (docs/BALL_BENCH.md).

  ball_labels.py sample                 # random live-play frames, split by rally into tune/test
  ball_labels.py sheets --split tune    # decode the proxy once, write proposal sheets
  ball_labels.py refine [--ids ...]     # zoomed sheets for "unlisted" answers -> balllab/refine/
  ball_labels.py zoom [--ids ...] [--status none]  # far/near zoom + motion sheets -> balllab/zoom/
  ball_labels.py merge                  # labeller answers -> data/<m>/labels/ball_random.json

Frames are uniform over live play (serve_t, or start_t without a serve, to end_t) in rallies
that no earlier label set used. Proposals come from the proxy pictures only: positive temporal
contrast of max(G, R) against frames k-1 and k+1 (a streak gives its weighted centre) and
yellow top-hat blobs for a slow ball, down-weighted inside the players stage's player boxes.
The sheets never show the tracker's marker (no ball.json / tracks.json input).
"""
import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

import config

ROOT = Path(__file__).resolve().parent.parent
SEED = 20261217
CROP = 32           # half window of the proposal crops, proxy px (64 x 64: shows the body or racket)
ZOOM = 2
PER_ROW = 3         # proposal crop triplets per row
S_GAIN = 0.125      # top-hat score factor (its contrast is not a frame difference)


def lab_dir(match):
    return config.work_dir(match) / "balllab"


def live_windows(match):
    raw = json.loads((ROOT / "data" / match / "match.json").read_text())
    used = set()
    for name in ("ball_stills", "ball_validation"):
        p = ROOT / "data" / match / "labels" / f"{name}.json"
        if p.exists():
            used |= set(json.loads(p.read_text())["rawIds"])
    out = []
    for r in raw["rallies"]:
        if r["id"] in used:
            continue
        t0 = r.get("serve_t") if r.get("serve_t") is not None else r["start_t"]
        if r["end_t"] > t0:
            out.append({"rally": r["id"], "t0": t0, "t1": r["end_t"], "phase": r.get("phase")})
    return out


def sample(match, n_tune=350, n_test=550, tune_share=0.4, rate=25):
    rng = np.random.default_rng(SEED)
    wins = live_windows(match)
    order = rng.permutation(len(wins))
    total = sum(w["t1"] - w["t0"] for w in wins)
    split, acc = {}, 0.
    for i in order:
        w = wins[i]
        split[w["rally"]] = "tune" if acc < tune_share * total else "test"
        acc += w["t1"] - w["t0"]
    samples = []
    for name, n in (("tune", n_tune), ("test", n_test)):
        frames = [(w, k) for w in wins if split[w["rally"]] == name
                  for k in range(int(np.ceil(w["t0"] * rate)), int(np.floor(w["t1"] * rate)) + 1)]
        pick = rng.choice(len(frames), size=min(n, len(frames)), replace=False)
        for j in sorted(pick, key=lambda j: frames[j][1]):
            w, k = frames[j]
            samples.append({"id": f"{name[:2]}{len(samples):04d}", "split": name, "rally": w["rally"],
                            "phase": w["phase"], "k": int(k), "t": round(k / rate, 2)})
    out = {"seed": SEED, "rate": rate, "split": split, "samples": samples,
           "seconds": {s: round(sum(w["t1"] - w["t0"] for w in wins if split[w["rally"]] == s), 1)
                       for s in ("tune", "test")}}
    d = lab_dir(match)
    d.mkdir(parents=True, exist_ok=True)
    (d / "samples.json").write_text(json.dumps(out, indent=1))
    print(len(samples), "samples;", out["seconds"], "s of play;",
          sum(v == "tune" for v in split.values()), "tune rallies of", len(split))


class PlayerBoxes:
    """Player boxes of the players stage (work/<m>/players.json, 5 Hz, source px) at time t, in
    proxy px. Independent of the ball tracker. Linear interpolation between two observed
    samples; the nearest one when only one of them exists."""

    def __init__(self, match):
        pj = config.players_json(match)
        self.rate, self.t0 = (pj["rate_hz"], pj["t0"]) if pj else (5., 0.)
        self.tracks = [[p[c] for c in ("bx", "by", "bw", "bh")] for p in (pj or {"players": {}})["players"].values()]

    def at(self, t):
        f = (t - self.t0) * self.rate
        i = int(np.floor(f))
        out = []
        for bx, by, bw, bh in self.tracks:
            vals = []
            for j in (i, i + 1):
                ok = 0 <= j < len(bx) and None not in (bx[j], by[j], bw[j], bh[j])
                vals.append((bx[j], by[j], bw[j], bh[j]) if ok else None)
            if vals[0] and vals[1]:
                a = f - i
                b = [(1 - a) * u + a * v for u, v in zip(*vals)]
            elif vals[0] or vals[1]:
                b = vals[0] or vals[1]
            else:
                continue
            x, y, w, h = (v / 1.5 for v in b)
            out.append((x, y, x + w, y + h))
        return out


def logo_mask(h, w):
    m = np.ones((h, w), bool)
    m[int(h * .86):, :int(w * .14)] = False
    m[int(h * .925):, int(w * .77):] = False
    m[:int(h * .085), int(w * .875):] = False
    return m


def _components(d, gain, kind, thresh=9):
    """Connected bright-change blobs of d -> [(x, y, score, kind)], proxy px.

    A streak is long but thin: the size penalty uses the blob's mean thickness (area / length),
    not its area, so a 30 px streak of a fast ball ranks like a small round ball."""
    on = (d > thresh).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(on, connectivity=8)
    moving = cv2.blur(on.astype(np.float32), (41, 41))
    ys, xs = np.nonzero(on)
    ids = lab[ys, xs]
    wt = d[ys, xs].astype(np.float64)
    sw = np.bincount(ids, wt, n)
    cx = np.bincount(ids, wt * xs, n) / np.maximum(sw, 1)
    cy = np.bincount(ids, wt * ys, n) / np.maximum(sw, 1)
    peak = np.zeros(n)
    np.maximum.at(peak, ids, wt)
    out = []
    for i in range(1, n):
        x0, y0, bw, bh, area = stats[i]
        if sw[i] == 0 or max(bw, bh) > 60 or area > 500:
            continue
        thick = area / np.hypot(bw, bh)
        crowd = moving[int(cy[i]), int(cx[i])] * 41 * 41 - area
        score = gain * peak[i] / (1 + max(0, crowd) / CROWD) / (1 + max(0, thick - THICK) / THICK)
        out.append((cx[i], cy[i], score, kind))
    return out


SHOW = 10           # proposals shown per sheet
CROWD = 100         # other changing pixels in 41x41 that halve a blob's score
THICK = 6           # mean blob thickness (px) above which the score falls
BODY = 0.4          # score factor inside a (10 % padded) player box
BODY_SEP = 10       # proposals on one body closer than this are duplicates


def proposals(a, b, c, k=SHOW, boxes=()):
    """Tracker-independent ball proposals in frame b: [(x, y, score, kind)], proxy px, best first.

    m: brightness max(G, R) above both neighbouring frames (the ball on the dark court);
    y: yellowness min(G, R) - B above both neighbours (on white walls and sky);
    s: small bright blob (top-hat) that changed since a neighbouring frame (a slow ball).
    boxes: player boxes [(x0, y0, x1, y1)] proxy px; proposals inside one (padded 10 %) score
    x BODY and must be BODY_SEP apart on the same body. The scores of all kinds share one scale
    (the contrast of the blob, 0..255), so the best k are taken without quotas.
    """
    h, w = b.shape[:2]
    valid = logo_mask(h, w)
    lum = [np.maximum(f[..., 1], f[..., 2]).astype(np.int16) for f in (a, b, c)]
    yel = [np.clip(np.minimum(f[..., 1], f[..., 2]).astype(np.int16) - f[..., 0], 0, 255) for f in (a, b, c)]
    out = []
    for chan, gain, kind in ((lum, 1., "m"), (yel, 1., "y")):
        d = np.clip(chan[1] - np.maximum(chan[0], chan[2]), 0, 255).astype(np.uint8)
        d = cv2.blur(d, (3, 3))
        d[~valid] = 0
        out += _components(d, gain, kind)
    top = cv2.morphologyEx(lum[1].astype(np.uint8), cv2.MORPH_TOPHAT,
                           cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)))
    change = np.maximum(np.abs(lum[1] - lum[0]), np.abs(lum[1] - lum[2])).astype(np.uint8)
    change = cv2.dilate(cv2.blur(change, (3, 3)), np.ones((5, 5), np.uint8))
    top[~valid] = 0
    n, lab, stats, cen = cv2.connectedComponentsWithStats((top > 35).astype(np.uint8))
    for i in range(1, n):
        if 3 <= stats[i, 4] <= 60 and max(stats[i, 2:4]) <= 12:
            x0, y0, bw, bh, _ = stats[i]
            box = (slice(y0, y0 + bh), slice(x0, x0 + bw))
            m = lab[box] == i
            moved = min(1., float(change[box][m].max()) / 25)
            out.append((cen[i, 0], cen[i, 1], S_GAIN * float(top[box][m].max()) * moved ** 2, "s"))
    padded = [(x0 - .1 * (x1 - x0), y0 - .1 * (y1 - y0), x1 + .1 * (x1 - x0), y1 + .1 * (y1 - y0))
              for x0, y0, x1, y1 in boxes]

    def body(p):
        return {j for j, (x0, y0, x1, y1) in enumerate(padded) if x0 <= p[0] <= x1 and y0 <= p[1] <= y1}
    cands = []
    for p in out:
        on = body(p)
        cands.append(((float(p[0]), float(p[1]), float(p[2]) * (BODY if on else 1.), p[3]), on))
    keep = []
    for p, on in sorted(cands, key=lambda c: -c[0][2]):
        if len(keep) >= k:
            break
        if all(_d2(p, q) > 36 and not (on & qon and _d2(p, q) <= BODY_SEP ** 2) for q, qon in keep):
            keep.append((p, on))
    return [p for p, _ in keep]


def _d2(p, q):
    return (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2


COLOURS = [(0, 0, 255), (0, 255, 255), (255, 0, 255), (0, 255, 0), (0, 140, 255), (255, 255, 255)]  # BGR, readable on blue


def _text(img, s, org, scale=.45, colour=(255, 255, 255)):
    # A thick black pass renders wider than the thin one with some cv2 fonts (a stray glyph at
    # the end), so the outline is the thin text shifted by one pixel.
    for dx, dy in ((-1, -1), (-1, 1), (1, -1), (1, 1), (0, 1), (0, -1), (1, 0), (-1, 0)):
        cv2.putText(img, s, (org[0] + dx, org[1] + dy), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 1, cv2.LINE_AA)
    cv2.putText(img, s, org, cv2.FONT_HERSHEY_SIMPLEX, scale, colour, 1, cv2.LINE_AA)


def sheet_over(b, props, title):
    """Frame k at full proxy scale, a faint 80 px grid labelled every 160 px on all four edges,
    and small numbered rings around the proposals (the centre stays visible)."""
    h, w = b.shape[:2]
    mx, my = 40, 24
    img = np.full((h + 2 * my, w + 2 * mx, 3), 40, np.uint8)
    pic = b.copy()
    grid = pic.copy()
    for x in range(80, w, 80):
        cv2.line(grid, (x, 0), (x, h - 1), (255, 255, 255), 1)
    for y in range(80, h, 80):
        cv2.line(grid, (0, y), (w - 1, y), (255, 255, 255), 1)
    pic = cv2.addWeighted(pic, 0.8, grid, 0.2, 0)
    for i, (x, y, _, _) in enumerate(props, 1):
        X, Y = int(round(x)), int(round(y))
        col = COLOURS[i % len(COLOURS)]
        cv2.circle(pic, (X, Y), 8, col, 1, cv2.LINE_AA)
        _text(pic, str(i), (X + 7, Y - 7), .4, col)
    img[my:my + h, mx:mx + w] = pic
    for x in range(0, w + 1, 80):
        for Y0, Y1 in ((my - 5, my), (my + h, my + h + 5)):
            cv2.line(img, (mx + x, Y0), (mx + x, Y1), (220, 220, 220), 1)
        if x % 160 == 0:
            _text(img, str(x), (mx + x - 12, my - 8), .35)
            _text(img, str(x), (mx + x - 12, my + h + 17), .35)
    for y in range(0, h + 1, 80):
        for X0, X1 in ((mx - 5, mx), (mx + w, mx + w + 5)):
            cv2.line(img, (X0, my + y), (X1, my + y), (220, 220, 220), 1)
        if y % 160 == 0:
            _text(img, str(y), (2, my + y + 4), .35)
            _text(img, str(y), (mx + w + 6, my + y + 4), .35)
    head = np.full((22, img.shape[1], 3), 40, np.uint8)
    _text(head, f"{title}   frame k, proxy px (grid 80 px)", (mx, 16), .45, (0, 255, 255))
    return np.vstack((head, img))


def sheet_crops(a, b, c, props, title):
    """Per proposal, frames k-1 | k | k+1 in a 2 CROP px window at xZOOM; red ticks point at the
    proposal in frame k."""
    cs = 2 * CROP * ZOOM
    cell, gap, head = 3 * cs, 16, 18
    rows = max(1, (len(props) + PER_ROW - 1) // PER_ROW)
    img = np.full((24 + rows * (cs + head), 8 + PER_ROW * (cell + gap), 3), 25, np.uint8)
    _text(img, f"{title}  crops {2 * CROP}x{2 * CROP} proxy px x{ZOOM}", (8, 15), .45, (0, 255, 255))
    pad = [cv2.copyMakeBorder(f, CROP, CROP, CROP, CROP, cv2.BORDER_CONSTANT) for f in (a, b, c)]
    for i, (x, y, _, kind) in enumerate(props, 1):
        r, col = divmod(i - 1, PER_ROW)
        X0, Y0 = 8 + col * (cell + gap), 24 + r * (cs + head) + head
        xi, yi = int(round(x)), int(round(y))
        for j, f in enumerate(pad):
            crop = cv2.resize(f[yi:yi + 2 * CROP, xi:xi + 2 * CROP], (cs, cs), interpolation=cv2.INTER_CUBIC)
            if j == 1:
                fx, fy = (x - xi + CROP) * ZOOM, (y - yi + CROP) * ZOOM
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    cv2.line(crop, (int(fx + dx * 8), int(fy + dy * 8)), (int(fx + dx * 14), int(fy + dy * 14)),
                             (0, 0, 255), 1)
            img[Y0:Y0 + cs, X0 + j * cs:X0 + (j + 1) * cs] = crop
            if j:
                cv2.line(img, (X0 + j * cs, Y0), (X0 + j * cs, Y0 + cs - 1), (25, 25, 25), 1)
        _text(img, f"{i}:  k-1 | k | k+1", (X0, Y0 - 5), .42, COLOURS[i % len(COLOURS)])
    return img


def sheets(match, split, rate=25, ids=None):
    """Proposal sheets sheets/<id>_over.png and <id>_crops.png, frames/<id>_{a,b,c}.png and
    proposals.json. Samples whose three frames were saved by an earlier run reuse them (no
    decoding); the rest are decoded from the 720p proxy in one pass."""
    d = lab_dir(match)
    info = json.loads((d / "samples.json").read_text())
    todo = [s for s in info["samples"] if (split == "all" or s["split"] == split) and (not ids or s["id"] in ids)]
    out = d / "sheets"
    frames = d / "frames"
    out.mkdir(parents=True, exist_ok=True)
    frames.mkdir(parents=True, exist_ok=True)
    players = PlayerBoxes(match)
    props = {}

    def emit(s, a, b, c):
        p = proposals(a, b, c, boxes=players.at(s["k"] / rate))
        props[s["id"]] = [[round(x, 1), round(y, 1), round(sc, 1), kind] for x, y, sc, kind in p]
        cv2.imwrite(str(out / f"{s['id']}_over.png"), sheet_over(b, p, s["id"]))
        cv2.imwrite(str(out / f"{s['id']}_crops.png"), sheet_crops(a, b, c, p, s["id"]))

    want = {}
    for s in todo:
        saved = [frames / f"{s['id']}_{tag}.png" for tag in "abc"]
        if all(f.exists() for f in saved):
            emit(s, *(cv2.imread(str(f)) for f in saved))
        else:
            want[s["k"]] = s
    need = set()
    for k in want:
        need |= {k - 1, k, k + 1}
    if need:
        path = str(config.media(match)["p720"])
        cap = cv2.VideoCapture(path, cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 4])
        last = max(need)
        first = min(need)
        buf = {}
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, first - 50))
        n = max(0, first - 50)
        # Seeking to a keyframe before the first needed frame, then reading on, keeps numbering
        # exact (frame n = pts n/25 in this CFR proxy; spot-checked against ffmpeg).
        while n <= last:
            if n in need:
                ok, f = cap.read()
                if not ok:
                    break
                buf[n] = f
            else:
                if not cap.grab():
                    break
            k = n - 1
            if k in want and all(j in buf for j in (k - 1, k, k + 1)):
                s = want[k]
                emit(s, buf[k - 1], buf[k], buf[k + 1])
                for j, tag in ((k - 1, "a"), (k, "b"), (k + 1, "c")):
                    cv2.imwrite(str(frames / f"{s['id']}_{tag}.png"), buf[j])
            for j in [j for j in buf if j < n - 2]:
                del buf[j]
            n += 1
        cap.release()
    pf = d / "proposals.json"
    allp = json.loads(pf.read_text()) if pf.exists() else {}
    allp.update(props)
    pf.write_text(json.dumps(allp))
    print(len(props), "sheets in", out)


# --- refinement sheets ---------------------------------------------------------------------
RWIN = 40           # half window of a refinement sheet, proxy px (80 x 80)
RZOOM = 5


def answer_files(d):
    """[(path, entries)] of the labeller answers (answers/*.json without refine_), oldest first.

    Ordered by modification time, then name, so a later file overrides an earlier one."""
    out = []
    for p in sorted((d / "answers").glob("*.json"), key=lambda p: (p.stat().st_mtime, p.name)):
        try:
            entries = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError) as e:
            print(f"skipping unreadable {p.name}: {e}", file=sys.stderr)
            continue
        out.append((p, entries))
    return out


def refine_sheet(frames, ax, ay, title):
    """frames k-1, k, k+1 around (ax, ay) proxy px, magnified, with a proxy px tick grid.

    Nearest-neighbour zoom, so proxy pixel i spans RZOOM sheet px and its centre (coordinate i,
    the convention of the proposal centroids) sits at the tick labelled i."""
    x0, y0 = int(round(ax)) - RWIN, int(round(ay)) - RWIN
    side = 2 * RWIN * RZOOM
    ml, mt, gap = 44, 54, 24
    img = np.full((mt + side + 30, ml + 3 * side + 2 * gap + 10, 3), 30, np.uint8)
    pos = lambda i: int((i + 0.5) * RZOOM)   # sheet offset of the centre of window pixel i
    for j, f in enumerate(frames):
        h, w = f.shape[:2]
        pad = cv2.copyMakeBorder(f, 2 * RWIN, 2 * RWIN, 2 * RWIN, 2 * RWIN, cv2.BORDER_CONSTANT)
        crop = pad[y0 + 2 * RWIN:y0 + 4 * RWIN, x0 + 2 * RWIN:x0 + 4 * RWIN]
        crop = cv2.resize(crop, (side, side), interpolation=cv2.INTER_NEAREST)
        grid = crop.copy()
        for i in range(2 * RWIN):
            if (x0 + i) % 10 == 0:
                cv2.line(grid, (pos(i), 0), (pos(i), side - 1), (200, 200, 200), 1)
            if (y0 + i) % 10 == 0:
                cv2.line(grid, (0, pos(i)), (side - 1, pos(i)), (200, 200, 200), 1)
        crop = cv2.addWeighted(crop, 0.75, grid, 0.25, 0)
        X0 = ml + j * (side + gap)
        img[mt:mt + side, X0:X0 + side] = crop
        for i in range(2 * RWIN):
            major = (x0 + i) % 10 == 0
            if major or (x0 + i) % 2 == 0:
                cv2.line(img, (X0 + pos(i), mt - (8 if major else 4)), (X0 + pos(i), mt - 1), (220, 220, 220), 1)
            if major:
                _text(img, str(x0 + i), (X0 + pos(i) - 12, mt - 12), .35)
        _text(img, ("k-1", "k", "k+1")[j], (X0 + side // 2 - 10, mt + side + 20), .5,
              (0, 255, 255) if j == 1 else (200, 200, 200))
    for i in range(2 * RWIN):
        major = (y0 + i) % 10 == 0
        if major or (y0 + i) % 2 == 0:
            cv2.line(img, (ml - (8 if major else 4), mt + pos(i)), (ml - 1, mt + pos(i)), (220, 220, 220), 1)
        if major:
            _text(img, str(y0 + i), (2, mt + pos(i) + 4), .35)
    _text(img, f"{title}   proxy px (ticks 2 px, grid 10 px, at pixel centres)", (ml, 18), .5)
    return img


def refine(match, ids=None):
    d = lab_dir(match)
    props = json.loads((d / "proposals.json").read_text())
    centre = {}
    for path, entries in answer_files(d):
        if path.name.startswith("refine_"):
            continue
        for e in entries:
            if ids and e["id"] in ids and e.get("answer") == "proposal" and e.get("proposal"):
                p = props.get(e["id"], [])
                if 1 <= e["proposal"] <= len(p):
                    centre.setdefault(e["id"], p[e["proposal"] - 1][:2])
            if e.get("approx") and (e.get("answer") == "unlisted" or ids):
                centre[e["id"]] = e["approx"]
    todo = [i for i in (ids or sorted(centre))]
    out = d / "refine"
    out.mkdir(parents=True, exist_ok=True)
    done = 0
    for i in todo:
        if i not in centre:
            print(f"{i}: no approx position in any answer, skipped", file=sys.stderr)
            continue
        paths = [d / "frames" / f"{i}_{t}.png" for t in "abc"]
        if not all(p.exists() for p in paths):
            print(f"{i}: frames missing (run sheets first), skipped", file=sys.stderr)
            continue
        ax, ay = centre[i]
        img = refine_sheet([cv2.imread(str(p)) for p in paths], ax, ay, i)
        cv2.imwrite(str(out / f"{i}.png"), img)
        done += 1
    print(done, "refinement sheets in", out)


# --- zoom sheets (second blind pass over "none") -------------------------------------------
# Far half of our court and the air above it, proxy px [x0, x1) x [y0, y1): far glass, far
# baseline (y ~175), net (y ~230-265) and the first metres on our side; y from 0 because lob
# labels reach y 7. x 300..980 holds every far label of the three label sets but one (x 242).
FAR = (300, 0, 980, 330)
FAR_ZOOM = 1.5      # x2 would make the two-panel sheet ~1.9 MP; x1.5 keeps it ~1.1 MP
NEAR = (0, 320, 1280, 720)  # overlaps FAR by 10 px
NEAR_ZOOM = 1.0
ZTICK, ZLABEL = 20, 40  # tick / label spacing, proxy px


def motion_map(a, b, c):
    """max(G, R) of frame k minus the max of the same at k-1 and k+1, clipped at 0 (float)."""
    g = [np.maximum(f[..., 1], f[..., 2]).astype(np.float32) for f in (a, b, c)]
    return np.clip(g[1] - np.maximum(g[0], g[2]), 0, None)


def motion_panel(b, m):
    """A moving bright thing in a warm colour over a dimmed grey copy of frame k. m is contrast
    stretched to its own 99.95th percentile (at least 12 levels, so a still frame stays dark)."""
    grey = cv2.cvtColor(cv2.cvtColor(b, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR).astype(np.float32) * .4
    alpha = np.clip(m / max(float(np.percentile(m, 99.95)), 12.), 0, 1) ** .7
    warm = np.empty_like(grey)
    warm[...] = (40, 170, 255)                     # orange (BGR), yellower where strongest
    warm[..., 1] += 85 * alpha
    out = grey * (1 - alpha[..., None]) + warm * alpha[..., None]
    return np.clip(out, 0, 255).astype(np.uint8)


def zoom_sheet(frames, region, zoom, title):
    """Frame k over its motion map, both cut to region (x0, y0, x1, y1) proxy px and scaled by
    zoom, with proxy px ticks every ZTICK (labelled every ZLABEL) on the left and top edges of
    each panel. Proxy pixel i spans [(i - x0) * zoom, (i - x0 + 1) * zoom) sheet px, so a tick
    labelled i sits at the centre of pixel i."""
    a, b, c = frames
    x0, y0, x1, y1 = region
    H, W = b.shape[:2]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    m = motion_map(*(f[y0:y1, x0:x1] for f in (a, b, c)))
    pw, ph = int(round((x1 - x0) * zoom)), int(round((y1 - y0) * zoom))
    size = (pw, ph)
    interp = cv2.INTER_NEAREST if float(zoom).is_integer() else cv2.INTER_LINEAR
    panels = [cv2.resize(b[y0:y1, x0:x1], size, interpolation=interp),
              cv2.resize(motion_panel(b[y0:y1, x0:x1], m), size, interpolation=interp)]
    ml, mt, gap = 36, 34, 34      # title row above the tick labels of each panel
    img = np.full((mt + 2 * ph + gap + 4, ml + pw + 4, 3), 30, np.uint8)
    pos = lambda i, o: int((i - o + .5) * zoom)
    for j, p in enumerate(panels):
        Y0 = mt + j * (ph + gap)
        img[Y0:Y0 + ph, ml:ml + pw] = p
        for x in range(-(-x0 // ZTICK) * ZTICK, x1, ZTICK):
            lab = x % ZLABEL == 0
            cv2.line(img, (ml + pos(x, x0), Y0 - (7 if lab else 3)), (ml + pos(x, x0), Y0 - 1), (220, 220, 220), 1)
            if lab:
                _text(img, str(x), (ml + pos(x, x0) - 10, Y0 - 9), .33)
        for y in range(-(-y0 // ZTICK) * ZTICK, y1, ZTICK):
            lab = y % ZLABEL == 0
            cv2.line(img, (ml - (7 if lab else 3), Y0 + pos(y, y0)), (ml - 1, Y0 + pos(y, y0)), (220, 220, 220), 1)
            if lab:
                _text(img, str(y), (1, Y0 + pos(y, y0) + 4), .33)
    _text(img, f"{title}: frame k  (proxy px, ticks 20, labels 40)", (ml, 11), .4, (0, 255, 255))
    _text(img, "motion: max(G,R) of k above both k-1 and k+1", (ml, mt + ph + gap - 23), .4, (0, 200, 255))
    return img


def zoom_ids(match, status="none", split=None):
    """Sample ids with the given merged status in data/<m>/labels/ball_random.json."""
    out = json.loads((ROOT / "data" / match / "labels" / "ball_random.json").read_text())
    return [s["id"] for s in out["samples"] if s["status"] == status and (not split or s["split"] == split)]


def zoom(match, ids=None, status="none", split=None):
    """zoom/<id>_far.png and zoom/<id>_near.png from the saved frames k-1, k, k+1 only."""
    d = lab_dir(match)
    todo = ids or zoom_ids(match, status, split)
    out = d / "zoom"
    out.mkdir(parents=True, exist_ok=True)
    done = 0
    for i in todo:
        paths = [d / "frames" / f"{i}_{t}.png" for t in "abc"]
        if not all(p.exists() for p in paths):
            print(f"{i}: frames missing (run sheets first), skipped", file=sys.stderr)
            continue
        fr = [cv2.imread(str(p)) for p in paths]
        cv2.imwrite(str(out / f"{i}_far.png"), zoom_sheet(fr, FAR, FAR_ZOOM, f"{i} far"))
        cv2.imwrite(str(out / f"{i}_near.png"), zoom_sheet(fr, NEAR, NEAR_ZOOM, f"{i} near"))
        done += 1
    print(done, "zoom sheet pairs in", out)


# --- merge ---------------------------------------------------------------------------------
AGREE_PX = 6        # two ball answers agree when within this many proxy px
SRC = 1.5           # proxy px -> source px


def labeller_of(path, entry):
    """Who gave an answer: the entry's "labeller" field, else the file stem up to its first ".".

    So answers/b03.json and a rerun answers/b03.rerun1.json are one labeller (the newer file
    wins per id); answers/b03x.json is another labeller (a double label)."""
    return entry.get("labeller") or Path(path).name.split(".")[0]


def short(who, e):
    a = e.get("answer")
    s = f"{who}:" + {"proposal": f"p{e.get('proposal')}", "unlisted": "unlisted"}.get(a, str(a))
    if a == "unlisted" and e.get("approx"):
        s += "({:.0f},{:.0f})".format(*e["approx"])
    if e.get("confidence") == "low":
        s += "/low"
    return s


def resolve(e, props, ref):
    """One answer -> (status, xy proxy px or None, how). status: ball | none | ambiguous | unlabelled."""
    a = e.get("answer")
    if a == "proposal":
        n = e.get("proposal")
        if not isinstance(n, int) or not 1 <= n <= len(props):
            return "invalid", None, None
        return "ball", tuple(props[n - 1][:2]), "proposal"
    if a == "unlisted":
        r = ref.get("answer") if ref else None
        if r == "point" and ref.get("xy"):
            return "ball", tuple(ref["xy"]), "refined"
        if r in ("none", "ambiguous"):
            return r, None, None
        return "unlabelled", tuple(e["approx"]) if e.get("approx") else None, None
    if a in ("none", "ambiguous"):
        return a, None, None
    return "invalid", None, None


def _dist(p, q):
    return ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** .5


def combine(res):
    """Several labellers' resolved answers -> (status, xy, how, disagreement reason or None)."""
    if len(res) == 1:
        return (*res[0], None)
    st = {r[0] for r in res}
    placed = [r for r in res if r[0] in ("ball", "unlabelled")]
    if st == {"ambiguous"}:
        return "ambiguous", None, None, None
    if "ambiguous" in st:
        return "ambiguous", None, None, "ambiguous"
    if "none" in st and placed:
        return "ambiguous", None, None, "presence"
    if st == {"none"}:
        return "none", None, None, None
    if "unlabelled" in st:      # an unrefined rough position (+-10 px): compare after refinement
        return "unlabelled", None, None, "pending"
    if any(_dist(p[1], q[1]) > AGREE_PX for p in placed for q in placed):
        return "ambiguous", None, None, "position"
    balls = placed
    xy = (sum(r[1][0] for r in balls) / len(balls), sum(r[1][1] for r in balls) / len(balls))
    return "ball", xy, "refined" if any(r[2] == "refined" for r in balls) else "proposal", None


def zoom_override(r):
    """A zoom-pass answer on a sample whose first-pass answers were all "none" -> (status, xy,
    how). point -> ball (how "zoom"), ambiguous -> ambiguous, anything else stays none."""
    if r.get("answer") == "point" and r.get("xy"):
        return "ball", tuple(r["xy"]), "zoom"
    if r.get("answer") == "ambiguous":
        return "ambiguous", None, None
    return "none", None, None


def merge_labels(info, props, answers, refines, method=""):
    """Pure merge (tested on synthetic fixtures).

    info: samples.json; props: proposals.json; answers: [(file name, [entries])] oldest first;
    refines: [(file name, [entries])] oldest first. Later files win per (labeller, id) and per
    refine id. A refine entry for a sample whose first-pass answers are all "none" is a zoom-pass
    answer and overrides that "none" (zoom_override); it never overrides a proposal, unlisted or
    ambiguous first pass."""
    by = {}
    for path, entries in answers:
        for e in entries:
            by.setdefault(e["id"], {})[labeller_of(path, e)] = e
    ref = {}
    for _, entries in refines:
        for e in entries:
            ref[e["id"]] = e
    samples, double, agreed, disagreed, invalid, pending = [], 0, 0, {}, [], []
    for s in info["samples"]:
        got = by.get(s["id"], {})
        row = {k: s[k] for k in ("id", "split", "rally", "phase", "t", "k")}
        res = []
        for who, e in sorted(got.items()):
            r = resolve(e, props.get(s["id"], []), ref.get(s["id"]))
            if r[0] == "invalid":
                invalid.append(f"{s['id']}:{who}")
            else:
                res.append(r)
        labels = [short(w, e) for w, e in sorted(got.items())]
        # every first-pass answer "none": a refine entry can only be a zoom-pass answer
        zoomed = s["id"] in ref and bool(got) and all(e.get("answer") == "none" for e in got.values())
        if s["id"] in ref:
            r = ref[s["id"]]
            labels.append(f"{'zoom' if zoomed else 'refine'}:{r.get('answer')}" +
                          ("({:.1f},{:.1f})".format(*r["xy"]) if r.get("answer") == "point" and r.get("xy") else ""))
        if not res:
            row["status"] = "unlabelled"
        else:
            status, xy, how, why = combine(res)
            if zoomed and status == "none":
                status, xy, how = zoom_override(ref[s["id"]])
            if len(res) > 1:
                double += 1
                if why == "pending":
                    pending.append(s["id"])
                elif why:
                    disagreed[s["id"]] = why
                else:
                    agreed += 1
            row["status"] = status
            if status == "ball":
                row["u"], row["v"] = round(xy[0] * SRC, 1), round(xy[1] * SRC, 1)
                row["how"] = how
        row["labels"] = labels
        samples.append(row)
    return {"method": method, "seed": info.get("seed"), "split": info["split"], "samples": samples,
            "agreement": {"double_labelled": double, "agreed": agreed, "disagreed": len(disagreed),
                          "disagreed_ids": disagreed, "pending_refinement": pending,
                          "tolerance_proxy_px": AGREE_PX},
            "invalid_answers": invalid}


METHOD = ("Blind random frames for the video ball marker (pipeline/ball_labels.py, docs/BALL_BENCH.md). "
          "Sampling: NumPy default_rng seed {seed}; rallies split by rally into tune/test (about 40% of "
          "live seconds tune, random order); proxy frames k drawn uniformly without replacement from live "
          "play, ceil(25 t0)..floor(25 end_t) with t0 = serve_t (start_t without a serve), t = k/25; "
          "rallies already in ball_stills/ball_validation excluded ({excluded}). Proposals from the 720p "
          "proxy only (temporal contrast of max(G,R) and yellowness against frames k-1/k+1, small moving "
          "top-hat blobs); the sheets never show the tracker. Protocol: labellers pick the proposal on our "
          "court's in-play ball, or none (not visible; other courts do not count), ambiguous, or unlisted "
          "with a rough position refined on an 80x80 px x5 sheet. Double labels must agree (same presence, "
          "positions within {tol} proxy px, an unlisted position compared after refinement) or the sample "
          "becomes ambiguous; unlisted without refinement stays unlabelled. Samples all labellers called none "
          "can get a second blind zoom pass (far court x1.5 and near court x1, each over a motion map); its "
          "point overrides none (how zoom). u, v in source px (proxy x 1.5).")


def merge(match):
    d = lab_dir(match)
    info = json.loads((d / "samples.json").read_text())
    pf = d / "proposals.json"
    props = json.loads(pf.read_text()) if pf.exists() else {}
    files = answer_files(d)
    answers = [(p.name, e) for p, e in files if not p.name.startswith("refine_")]
    refines = [(p.name, e) for p, e in files if p.name.startswith("refine_")]
    excluded = []
    for name in ("ball_stills", "ball_validation"):
        p = ROOT / "data" / match / "labels" / f"{name}.json"
        if p.exists():
            excluded += sorted(json.loads(p.read_text())["rawIds"])
    method = METHOD.format(seed=info.get("seed"), excluded=", ".join(sorted(set(excluded))), tol=AGREE_PX)
    out = merge_labels(info, props, answers, refines, method)
    dest = ROOT / "data" / match / "labels" / "ball_random.json"
    dest.write_text(json.dumps(out, indent=1) + "\n")
    print(summary(out))
    print("wrote", dest)


def summary(out):
    lines = []
    for split in ("tune", "test"):
        rows = [s for s in out["samples"] if s["split"] == split]
        c = {k: sum(s["status"] == k for s in rows) for k in ("ball", "none", "ambiguous", "unlabelled")}
        refined = sum(s.get("how") == "refined" for s in rows)
        zoomed = sum(s.get("how") == "zoom" for s in rows)
        pending = sum(s["status"] == "unlabelled" and any(":unlisted" in l for l in s["labels"]) for s in rows)
        lines.append(f"{split}: {len(rows)} samples, ball {c['ball']} ({refined} refined"
                     + (f", {zoomed} from the zoom pass" if zoomed else "") + f"), none {c['none']}, "
                     f"ambiguous {c['ambiguous']}, unlabelled {c['unlabelled']} ({pending} unlisted awaiting refinement)")
    a = out["agreement"]
    lines.append(f"double-labelled {a['double_labelled']}: agreed {a['agreed']}, disagreed {a['disagreed']}"
                 + (f" {a['disagreed_ids']}" if a["disagreed_ids"] else "")
                 + f", awaiting refinement {len(a['pending_refinement'])}")
    if out["invalid_answers"]:
        lines.append(f"invalid answers ignored: {out['invalid_answers']}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["sample", "sheets", "refine", "zoom", "merge"])
    ap.add_argument("--match", default="court7_2026-12-16")
    ap.add_argument("--split", default="tune")
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--status", default="none", help="zoom: merged status to render (default none)")
    a = ap.parse_args(argv)
    if a.cmd == "sample":
        sample(a.match)
    elif a.cmd == "refine":
        refine(a.match, ids=a.ids)
    elif a.cmd == "zoom":
        zoom(a.match, ids=a.ids, status=a.status, split=a.split if a.split != "all" else None)
    elif a.cmd == "merge":
        merge(a.match)
    else:
        sheets(a.match, a.split, ids=a.ids)


if __name__ == "__main__":
    sys.exit(main())
