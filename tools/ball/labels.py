"""Blind, tracker-independent ball labels for the overlay benchmark (docs/BALL_BENCH.md).

  .venv/bin/python -m tools.ball.labels <cmd> [--match M]
  sample                 # random live-play frames, split by rally into tune/test
  sheets --split tune    # decode the proxy once, write proposal sheets
  refine [--ids ...]     # zoomed sheets for "unlisted" answers -> balllab/refine/
  zoom [--ids ...] [--status none]  # far/near zoom + motion sheets -> balllab/zoom/
  merge                  # labeller, adjudicator and human answers -> data/<m>/labels/ball_random.json
  strips [--ids ...] [--tracks P] [--out D]  # tracker-assisted adjudication strips

Frames are uniform over live play (serve_t, or start_t without a serve, to end_t) in rallies
that no earlier label set used. Proposals come from the proxy pictures only: positive temporal
contrast of max(G, R) against frames k-1 and k+1 (a streak gives its weighted centre) and
yellow top-hat blobs for a slow ball, down-weighted inside the players stage's player boxes.
The sheets never show the tracker's marker (no ball.json / tracks.json input). Only the human
files (answers/human_*.json, judged on the marker of tracks.json at AUDIT_REV or their
"tracks_rev"), the adjudication strips and the adjudicator answers (answers/adj_<group><A|B>.json,
judged on the marker of tracks.json at ADJ_REV) use the tracker.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

from tools.pipeline_path import add_pipeline_to_path

add_pipeline_to_path()   # before the first pipeline import
from artefacts import ROOT  # noqa: E402
from tools.ball.markers import viewer_markers  # noqa: E402

import ball_config  # noqa: E402
from ball_config import BURNED_IN_MASKS  # noqa: E402
import config  # noqa: E402
import artefacts  # noqa: E402
import match_cli  # noqa: E402
import jsonio  # noqa: E402
from ball_camera import apply_masks  # noqa: E402

SEED = 20261217
CROP = 32           # half window of the proposal crops, proxy px (64 x 64: shows the body or racket)
ZOOM = 2
PER_ROW = 3         # proposal crop triplets per row
S_GAIN = 0.125      # top-hat score factor (its contrast is not a frame difference)
SRC = 1.5           # proxy px -> source px (1280 x 720 proxy of the 1920 x 1080 source)


def lab_dir(match):
    return artefacts.work_dir(match) / "balllab"


def live_windows(match):
    raw = json.loads(artefacts.artefact(match, "match").read_text())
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
    jsonio.write_json(d / "samples.json", out)
    print(len(samples), "samples;", out["seconds"], "s of play;",
          sum(v == "tune" for v in split.values()), "tune rallies of", len(split))


class PlayerBoxes:
    """Player boxes of the players stage (work/<m>/players.json, 5 Hz, source px) at time t, in
    proxy px. Independent of the ball tracker. Linear interpolation between two observed
    samples; the nearest one when only one of them exists."""

    def __init__(self, match):
        pj = artefacts.players_json(match)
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
            x, y, w, h = (v / SRC for v in b)
            out.append((x, y, x + w, y + h))
        return out


def logo_mask(h, w, masks=BURNED_IN_MASKS):
    """True where proposals may lie: everywhere but the burned-in overlays (ball_config.burned_in_masks)."""
    return apply_masks(np.ones((h, w), bool), masks, False)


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


def proposals(a, b, c, k=SHOW, boxes=(), masks=BURNED_IN_MASKS):
    """Tracker-independent ball proposals in frame b: [(x, y, score, kind)], proxy px, best first.

    m: brightness max(G, R) above both neighbouring frames (the ball on the dark court);
    y: yellowness min(G, R) - B above both neighbours (on white walls and sky);
    s: small bright blob (top-hat) that changed since a neighbouring frame (a slow ball).
    boxes: player boxes [(x0, y0, x1, y1)] proxy px; proposals inside one (padded 10 %) score
    x BODY and must be BODY_SEP apart on the same body. The scores of all kinds share one scale
    (the contrast of the blob, 0..255), so the best k are taken without quotas.
    masks: burned-in overlays where no proposal may lie (ball_config.burned_in_masks).
    """
    h, w = b.shape[:2]
    valid = logo_mask(h, w, masks)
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
    masks = ball_config.burned_in_masks(match)
    props = {}

    def emit(s, a, b, c):
        p = proposals(a, b, c, boxes=players.at(s["k"] / rate), masks=masks)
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
    jsonio.write_json(pf, allp, indent=None)
    print(len(props), "sheets in", out)


# --- refinement sheets ---------------------------------------------------------------------
RWIN = 40           # half window of a refinement sheet, proxy px (80 x 80)
RZOOM = 5


def answer_files(d):
    """[(path, entries)] of the agent labeller answers (answers/*.json, refine_ files included),
    oldest first. Ordered by modification time, then name, so a later file overrides an earlier
    one. Only JSON lists whose entries carry an "answer" count: a human audit file (a JSON object,
    see human_files) and other notes in answers/ are left out, and so are the tracker-assisted
    adjudicator files (adj_*, see adj_files) and their calibration runs (adjcal_*)."""
    out = []
    for p in sorted((d / "answers").glob("*.json"), key=lambda p: (p.stat().st_mtime, p.name)):
        if p.name.startswith(("adj_", "adjcal_")):
            continue
        try:
            entries = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError) as e:
            print(f"skipping unreadable {p.name}: {e}", file=sys.stderr)
            continue
        if not isinstance(entries, list):
            continue
        if entries and not any(isinstance(e, dict) and "answer" in e for e in entries):
            print(f"skipping {p.name}: no \"answer\" entries (not a labeller answer file)", file=sys.stderr)
            continue
        out.append((p, entries))
    return out


def human_files(d):
    """[(path, doc)] of the human files, oldest first (a later file wins per id): every
    answers/human_*.json (human_audit.json, human_test.json, ...) and any other answers/*.json,
    holding a JSON object with a "frames" list (other files need labeller "human")."""
    out = []
    for p in sorted((d / "answers").glob("*.json"), key=lambda p: (p.stat().st_mtime, p.name)):
        try:
            doc = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError) as e:
            if p.name.startswith("human_"):
                print(f"skipping unreadable {p.name}: {e}", file=sys.stderr)
            continue
        if not (isinstance(doc, dict) and isinstance(doc.get("frames"), list)):
            continue
        if p.name.startswith("human_") or doc.get("labeller") == "human":
            out.append((p, doc))
    return out


ADJ_RE = re.compile(r"adj_(.+)([AB])\.json$")


def adj_files(d):
    """[(path, adjudicator "A" | "B", entries)] of answers/adj_<group><A|B>.json, oldest first (a
    later file wins per (adjudicator, id)). Unreadable or non-list files are skipped."""
    out = []
    for p in sorted((d / "answers").glob("adj_*.json"), key=lambda p: (p.stat().st_mtime, p.name)):
        m = ADJ_RE.match(p.name)
        if not m:
            print(f"skipping {p.name}: not adj_<group><A|B>.json", file=sys.stderr)
            continue
        try:
            entries = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError) as e:
            print(f"skipping unreadable {p.name}: {e}", file=sys.stderr)
            continue
        if not isinstance(entries, list):
            print(f"skipping {p.name}: not a JSON list", file=sys.stderr)
            continue
        out.append((p, m.group(2), entries))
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


# --- tracker markers (human audit and adjudication strips only) ------------------------------
AUDIT_REV = "7c984ff"   # the human audit's rings came from tracks.json at this commit
ADJ_REV = "4d242ac"     # the adjudication strips' rings: the frozen v4 tracks.json


def ref_tracks(match, rev=AUDIT_REV):
    """Path of data/<m>/tracks.json as committed at rev, extracted once to balllab/ref/."""
    dest = lab_dir(match) / "ref" / f"tracks_{rev}.json"
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        blob = subprocess.run(["git", "show", f"{rev}:data/{match}/tracks.json"], cwd=ROOT,
                              capture_output=True, check=True).stdout
        dest.write_bytes(blob)
    return dest


def tracker_markers(match, times, tracks=None):
    """The viewer's ball marker at each time (s) -> [(x, y) proxy px or None], by the code path
    of scripts/ball-marker.mjs (data/<m>/match.json with the given tracks sidecar; default the
    tracks.json of AUDIT_REV)."""
    if not times:
        return []
    tracks = tracks or ref_tracks(match)
    return [None if r["point"] is None else (r["point"][0] / SRC, r["point"][1] / SRC)
            for r in viewer_markers(ROOT / "data" / match, times, tracks)]


# --- adjudication strips (tracker-assisted) --------------------------------------------------
STRIP_OFFS = (-20, -15, -10, -5, 0, 5, 10, 15, 20)   # proxy frames around k, 3 x 3, row-major
STRIP_W, STRIP_H = 200, 140   # crop window, proxy px, centred on the frame-k marker
STRIP_ZOOM = 2
STRIP_RING = 7                # ring radius, proxy px (a ring around the ball, centre visible)
STRIP_GAP = 2
STRIP_HEAD = 106              # header row: full-frame thumbnail of k + text
ORANGE, RED = (0, 150, 255), (0, 0, 255)


def read_frames(path, wanted):
    """{n: BGR frame} for the proxy frame numbers in wanted, one seek per cluster of nearby frames
    (a seek before the first, then reading on keeps numbering exact; see sheets)."""
    wanted = sorted(set(wanted))
    out = {}
    cap = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 4])
    i = 0
    while i < len(wanted):
        j = i
        while j + 1 < len(wanted) and wanted[j + 1] - wanted[j] <= 100:
            j += 1
        first, last = wanted[i], wanted[j]
        n = max(0, first - 50)
        cap.set(cv2.CAP_PROP_POS_FRAMES, n)
        need = set(wanted[i:j + 1])
        while n <= last:
            if n in need:
                ok, f = cap.read()
                if not ok:
                    break
                out[n] = f
            elif not cap.grab():
                break
            n += 1
        i = j + 1
    cap.release()
    return out


def strip_sheet(frames, marks, title):
    """frames / marks: lists over STRIP_OFFS (BGR frame, (x, y) proxy px or None). A 3 x 3 grid of
    STRIP_W x STRIP_H windows centred on the frame-k marker (the frame centre without one) at
    xSTRIP_ZOOM, the marker as a thin ring in each (orange; red at k, whose crop has a red border),
    under a header with a full-frame thumbnail of k and its ring."""
    k = STRIP_OFFS.index(0)
    H, W = frames[k].shape[:2]
    cx, cy = marks[k] if marks[k] else (W / 2, H / 2)
    x0, y0 = int(round(cx - STRIP_W / 2)), int(round(cy - STRIP_H / 2))
    cw, ch = STRIP_W * STRIP_ZOOM, STRIP_H * STRIP_ZOOM
    G = STRIP_GAP
    img = np.full((STRIP_HEAD + 3 * ch + 3 * G, 3 * cw + 2 * G, 3), 30, np.uint8)
    for j, (f, m, o) in enumerate(zip(frames, marks, STRIP_OFFS)):
        r, c = divmod(j, 3)
        X0, Y0 = c * (cw + G), STRIP_HEAD + G + r * (ch + G)
        if f is None:
            _text(img, f"{o:+d}: no frame", (X0 + 10, Y0 + 24), .5, (0, 0, 255))
            continue
        pad = cv2.copyMakeBorder(f, STRIP_H, STRIP_H, STRIP_W, STRIP_W, cv2.BORDER_CONSTANT)
        crop = pad[y0 + STRIP_H:y0 + 2 * STRIP_H, x0 + STRIP_W:x0 + 2 * STRIP_W]
        crop = cv2.resize(crop, (cw, ch), interpolation=cv2.INTER_CUBIC)
        col = RED if o == 0 else ORANGE
        if m is not None:
            cv2.circle(crop, (int(round((m[0] - x0 + .5) * STRIP_ZOOM)), int(round((m[1] - y0 + .5) * STRIP_ZOOM))),
                       STRIP_RING * STRIP_ZOOM, col, 1, cv2.LINE_AA)
        if o == 0:
            cv2.rectangle(crop, (0, 0), (cw - 1, ch - 1), RED, 2)
        _text(crop, "k" if o == 0 else f"k{o:+d}", (6, 18), .55, (0, 255, 255) if o == 0 else (255, 255, 255))
        if m is None or not (x0 <= m[0] < x0 + STRIP_W and y0 <= m[1] < y0 + STRIP_H):
            _text(crop, "no marker" if m is None else "marker off crop ({:.0f}, {:.0f})".format(*m),
                  (6, ch - 8), .45, (180, 180, 180))
        img[Y0:Y0 + ch, X0:X0 + cw] = crop
    th = STRIP_HEAD - 4
    tw = int(round(W * th / H))
    thumb = cv2.resize(frames[k], (tw, th), interpolation=cv2.INTER_AREA)
    sc = th / H
    cv2.rectangle(thumb, (int(x0 * sc), int(y0 * sc)), (int((x0 + STRIP_W) * sc), int((y0 + STRIP_H) * sc)),
                  (255, 255, 255), 1)
    if marks[k]:
        cv2.circle(thumb, (int(marks[k][0] * sc), int(marks[k][1] * sc)), 5, RED, 1, cv2.LINE_AA)
    img[2:2 + th, 2:2 + tw] = thumb
    tx = tw + 14
    _text(img, title, (tx, 22), .55, (0, 255, 255))
    _text(img, f"crops: {STRIP_W}x{STRIP_H} proxy px from x {x0}, y {y0}, x{STRIP_ZOOM}; frames k-20..k+20 step 5 "
               "(0.2 s at 25 fps)", (tx, 48), .45)
    _text(img, "ring = tracker marker (orange; red at k); white box on the thumbnail = crop window", (tx, 72), .45)
    mk = "marker at k: " + ("({:.0f}, {:.0f}) proxy px".format(*marks[k]) if marks[k] else "none (crops centred)")
    _text(img, mk, (tx, 96), .45)
    return img


def strips(match, ids=None, tracks=None, out=None, rate=25):
    """balllab/strips/<id>.png (or out/<id>.png) for each sample id; default ids: the frames of
    the human audit files. Default tracks: tracks.json at AUDIT_REV (what the human saw)."""
    d = lab_dir(match)
    info = json.loads((d / "samples.json").read_text())
    by = {s["id"]: s for s in info["samples"]}
    if not ids:
        ids = [e["id"] for _, doc in human_files(d) for e in doc.get("frames", []) if e.get("id")]
        ids = list(dict.fromkeys(ids))
    todo = [by[i] for i in ids if i in by]
    for i in ids:
        if i not in by:
            print(f"{i}: unknown sample, skipped", file=sys.stderr)
    out = Path(out) if out else d / "strips"
    out.mkdir(parents=True, exist_ok=True)
    nums = [s["k"] + o for s in todo for o in STRIP_OFFS]
    marks = tracker_markers(match, [n / rate for n in nums], tracks)
    mk = dict(zip(nums, marks))
    frames = read_frames(config.media(match)["p720"], nums)
    for s in todo:
        fr = [frames.get(s["k"] + o) for o in STRIP_OFFS]
        if fr[STRIP_OFFS.index(0)] is None:
            print(f"{s['id']}: frame k not decoded, skipped", file=sys.stderr)
            continue
        title = f"{s['id']}  rally {s['rally']}  k {s['k']}  t {s['t']:.2f} s"
        cv2.imwrite(str(out / f"{s['id']}.png"), strip_sheet(fr, [mk[s["k"] + o] for o in STRIP_OFFS], title))
    print(len(todo), "strips in", out)


# --- merge ---------------------------------------------------------------------------------
AGREE_PX = 6        # two ball answers agree when within this many proxy px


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


def human_rev(doc):
    """The commit whose tracks.json drew the ring a human file judged (its "tracks_rev")."""
    return doc.get("tracks_rev") or AUDIT_REV


def human_answers(human, markers):
    """Human docs -> {id: (status, xy proxy px or None, how, label)}.

    human: [(file name, doc)] oldest first; markers: {rev: {id: (x, y) proxy px or None}}, the
    marker of tracks.json at rev at the sample's frame k; a doc uses the markers of human_rev(doc).
    Per doc, "extra" entries apply first and "frames" entries win;
    a later doc wins per id. frames: yes -> ball at the marker (how human_marker), elsewhere_at
    -> ball at xy (how human_click), none -> none, unclear -> ambiguous. extra: answer ball ->
    ball at the marker (how human_marker). A yes or ball without a marker stays unlabelled."""
    out = {}

    def at_marker(i, tag, mk):
        m = mk.get(i)
        if m is None:
            return "unlabelled", None, None, f"human:{tag}(no marker)"
        return "ball", tuple(m), "human_marker", f"human:{tag}@marker({m[0]:.1f},{m[1]:.1f})"

    for _, doc in human:
        mk = markers.get(human_rev(doc), {})
        at = lambda i, tag: at_marker(i, tag, mk)  # noqa: E731
        for e in doc.get("extra", []):
            if e.get("id") and e.get("answer") == "ball":
                out[e["id"]] = at(e["id"], "ball")
        for e in doc.get("frames", []):
            i, a = e.get("id"), e.get("answer")
            if not i:
                continue
            if a == "yes":
                out[i] = at(i, "yes")
            elif a == "elsewhere_at" and e.get("xy"):
                xy = tuple(e["xy"])
                out[i] = ("ball", xy, "human_click", "human:elsewhere_at({:.0f},{:.0f})".format(*xy))
            elif a == "none":
                out[i] = ("none", None, None, "human:none")
            elif a == "unclear":
                out[i] = ("ambiguous", None, None, "human:unclear")
    return out


ADJ_ANSWERS = ("yes", "elsewhere", "none", "unclear")
ADJ_CLICK_PX = 12   # two "elsewhere" clicks agree when within this many proxy px


def _adj_short(who, e):
    a = e.get("answer")
    s = f"adj{who}:{a}"
    if a == "elsewhere" and e.get("xy"):
        s += "({:.0f},{:.0f})".format(*e["xy"])
    return s


def adjudicate(adj, markers, ids):
    """Two tracker-assisted adjudicators -> (results, stats, queue, invalid).

    adj: [(file name, "A" | "B", entries)] oldest first (a later file wins per (adjudicator, id));
    markers: {id: (x, y) proxy px or None}, the frozen (ADJ_REV) marker at frame k; ids: the known
    sample ids (others are reported invalid). results: {id: (status, xy, how, labels, reason)} for
    each id answered by both A and B:
      yes + yes             -> ball at the marker (how adjudicated_marker; ambiguous "no marker"
                               without one)
      none + none           -> none
      elsewhere + elsewhere -> ball at the mean xy (how adjudicated_click) when both gave xy within
                               ADJ_CLICK_PX proxy px, else ambiguous "elsewhere position"
      any unclear, or different answers -> ambiguous "adjudicators disagree", queued for a human.
    An id answered by one adjudicator only is not adjudicated (stats "one_only")."""
    by = {}
    invalid = []
    for name, who, entries in adj:
        for e in entries:
            i = e.get("id") if isinstance(e, dict) else None
            if i not in ids or e.get("answer") not in ADJ_ANSWERS:
                invalid.append(f"{i}:{Path(name).stem}")
                continue
            by.setdefault(i, {})[who] = e
    results, queue = {}, []
    agree_by, disagree_by, one_only = {}, {}, []
    for i in sorted(by):
        got = by[i]
        if set(got) != {"A", "B"}:
            one_only.append(i)
            continue
        a, b = got["A"], got["B"]
        aa, ba = a["answer"], b["answer"]
        labels = [_adj_short("A", a), _adj_short("B", b)]
        if aa == ba and aa != "unclear":
            if aa == "yes":
                m = markers.get(i)
                r = ("ball", tuple(m), "adjudicated_marker", None) if m else ("ambiguous", None, None, "no marker")
            elif aa == "none":
                r = ("none", None, None, None)
            else:
                pa, pb = a.get("xy"), b.get("xy")
                if pa and pb and _dist(pa, pb) <= ADJ_CLICK_PX:
                    r = ("ball", ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2), "adjudicated_click", None)
                else:
                    r = ("ambiguous", None, None, "elsewhere position")
            if r[3] is None:
                agree_by[aa] = agree_by.get(aa, 0) + 1
            else:
                disagree_by[r[3]] = disagree_by.get(r[3], 0) + 1
        else:
            r = ("ambiguous", None, None, "adjudicators disagree")
            kind = "/".join(sorted((aa, ba)))
            disagree_by[kind] = disagree_by.get(kind, 0) + 1
            queue.append({"id": i, "A": {k: a.get(k) for k in ("answer", "xy", "note")},
                          "B": {k: b.get(k) for k in ("answer", "xy", "note")}})
        results[i] = (*r[:3], labels, r[3])
    stats = {"both_present": len(results), "agreed": sum(agree_by.values()),
             "agreed_by_answer": agree_by, "disagreed": sum(disagree_by.values()),
             "disagreed_by_type": disagree_by, "one_only": one_only, "human_queue": [q["id"] for q in queue],
             "click_tolerance_proxy_px": ADJ_CLICK_PX}
    return results, stats, queue, invalid


def merge_labels(info, props, answers, refines, method="", human=(), markers=None, adj=(), adj_markers=None):
    """Pure merge (tested on synthetic fixtures).

    info: samples.json; props: proposals.json; answers: [(file name, [entries])] oldest first;
    refines: [(file name, [entries])] oldest first. Later files win per (labeller, id) and per
    refine id. A refine entry for a sample whose first-pass answers are all "none" is a zoom-pass
    answer and overrides that "none" (zoom_override); it never overrides a proposal, unlisted or
    ambiguous first pass. adj / adj_markers: see adjudicate; an adjudicated sample overrides the
    first-pass and zoom result. human / markers: see human_answers; a human answer overrides
    every agent and adjudicator answer for its sample (the other labels stay in "labels" for the
    record). The adjudicators' human queue is returned in out["adjudication"]["queue"]."""
    hum = human_answers(human, markers or {})
    adjr, adj_stats, queue, adj_invalid = adjudicate(list(adj), adj_markers or {},
                                                     {x["id"] for x in info["samples"]})
    by = {}
    for path, entries in answers:
        for e in entries:
            by.setdefault(e["id"], {})[labeller_of(path, e)] = e
    ref = {}
    for _, entries in refines:
        for e in entries:
            ref[e["id"]] = e
    samples, double, agreed, disagreed, invalid, pending = [], 0, 0, {}, [], []
    changed, adj_changed = {}, {}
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
        if s["id"] in adjr:
            status, xy, how, lab, why = adjr[s["id"]]
            ch = _override(row, status, xy, how)
            if ch:
                adj_changed[s["id"]] = ch
            if why:
                row["adj_reason"] = why
            labels += lab
        if s["id"] in hum:
            status, xy, how, lab = hum[s["id"]]
            ch = _override(row, status, xy, how)
            if ch:
                changed[s["id"]] = ch
            row.pop("adj_reason", None)
            labels.append(lab)
        row["labels"] = labels
        samples.append(row)
    return {"method": method, "seed": info.get("seed"), "split": info["split"], "samples": samples,
            "agreement": {"double_labelled": double, "agreed": agreed, "disagreed": len(disagreed),
                          "disagreed_ids": disagreed, "pending_refinement": pending,
                          "tolerance_proxy_px": AGREE_PX, "adjudicators": adj_stats},
            "adjudication": {"changed_from_agents": adj_changed, "queue": queue},
            "human": {"answered": sum(i in hum for i in (x["id"] for x in info["samples"])),
                      "changed_from_agents": changed},
            "invalid_answers": invalid + adj_invalid}


def _override(row, status, xy, how):
    """Replace row's status / position with an overriding answer; the change it made (None,
    "<before>-><after>" or "ball moved": a ball more than AGREE_PX proxy px away)."""
    before, ch = row["status"], None
    if before != status:
        ch = f"{before}->{status}"
    elif status == "ball" and _dist((row["u"] / SRC, row["v"] / SRC), xy) > AGREE_PX:
        ch = "ball moved"
    for k in ("u", "v", "how"):
        row.pop(k, None)
    row["status"] = status
    if status == "ball":
        row["u"], row["v"] = round(xy[0] * SRC, 1), round(xy[1] * SRC, 1)
        row["how"] = how
    return ch


# Written into ball_random.json by merge: frozen benchmark content (it still names the module's old
# path, pipeline/ball_labels.py); changing the text changes that file.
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
          "point overrides none (how zoom). Human audit answers (answers/human_audit.json; the user judged "
          "the tracker ring of tracks.json at {rev} on +-1 s clips) override every agent answer: yes -> ball "
          "at that marker (how human_marker: presence human-verified, position from the marker, accepted as "
          "within ~1 ball width), elsewhere_at -> ball at the clicked xy (how human_click), none -> none, "
          "unclear -> ambiguous. Tracker-assisted adjudication (answers/adj_<group><A|B>.json): two independent "
          "adjudicators judged the ring of the frozen tracks.json at {adj_rev} on +-0.8 s strips for frames "
          "contested between the blind label and the tracker; it overrides the first-pass and zoom answers. "
          "Both yes -> ball at that marker (how adjudicated_marker), both none -> none, both elsewhere -> ball "
          "at the mean of their xy when within {click} proxy px (how adjudicated_click; else ambiguous), any "
          "unclear or disagreement -> ambiguous and queued for the human (balllab/human_queue.json). Human "
          "files (answers/human_*.json; ring of tracks.json at the file's tracks_rev, default {rev}) override "
          "everything. u, v in source px (proxy x 1.5).")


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
    method = METHOD.format(seed=info.get("seed"), excluded=", ".join(sorted(set(excluded))), tol=AGREE_PX,
                           rev=AUDIT_REV, adj_rev=ADJ_REV, click=ADJ_CLICK_PX)
    kt = {x["id"]: x["k"] / info.get("rate", 25) for x in info["samples"]}

    def markers_at(ids, rev):
        ids = sorted(set(ids) & set(kt))
        return dict(zip(ids, tracker_markers(match, [kt[i] for i in ids], ref_tracks(match, rev))))

    human = [(p.name, doc) for p, doc in human_files(d)]
    markers = {}
    for name, doc in human:
        if "tracks_rev" not in doc and name != "human_audit.json":
            print(f"{name}: no tracks_rev, its rings are taken as tracks.json at {AUDIT_REV}", file=sys.stderr)
        want = {e["id"] for e in doc.get("frames", []) + doc.get("extra", [])
                if e.get("id") and e.get("answer") in ("yes", "ball")}
        unknown = sorted(want - set(kt))
        if unknown:
            print(f"{name}: answers for unknown samples ignored: {unknown}", file=sys.stderr)
        markers.setdefault(human_rev(doc), set()).update(want)
    markers = {rev: markers_at(ids, rev) for rev, ids in markers.items()}
    adj = [(p.name, who, e) for p, who, e in adj_files(d)]
    adj_ids = {e.get("id") for _, _, entries in adj for e in entries if isinstance(e, dict)}
    adj_markers = markers_at(adj_ids, ADJ_REV)
    out = merge_labels(info, props, answers, refines, method, human=human, markers=markers,
                       adj=adj, adj_markers=adj_markers)
    queue = out["adjudication"].pop("queue")
    out["adjudication"]["files"] = [name for name, _, _ in adj]
    dest = ROOT / "data" / match / "labels" / "ball_random.json"
    jsonio.write_json(dest, out, newline=True)
    qf = d / "human_queue.json"
    jsonio.write_json(qf, queue, newline=True)
    print(summary(out))
    print("wrote", dest)
    print(f"wrote {qf} ({len(queue)} samples for a human)")


def summary(out):
    lines = []
    for split in ("tune", "test"):
        rows = [s for s in out["samples"] if s["split"] == split]
        c = {k: sum(s["status"] == k for s in rows) for k in ("ball", "none", "ambiguous", "unlabelled")}
        refined = sum(s.get("how") == "refined" for s in rows)
        zoomed = sum(s.get("how") == "zoom" for s in rows)
        human = sum(any(l.startswith("human:") for l in s["labels"]) for s in rows)
        adjudicated = sum(any(l.startswith("adjA:") for l in s["labels"])
                          and any(l.startswith("adjB:") for l in s["labels"]) for s in rows)
        pending = sum(s["status"] == "unlabelled" and any(":unlisted" in l for l in s["labels"]) for s in rows)
        lines.append(f"{split}: {len(rows)} samples, ball {c['ball']} ({refined} refined"
                     + (f", {zoomed} from the zoom pass" if zoomed else "") + f"), none {c['none']}, "
                     f"ambiguous {c['ambiguous']}, unlabelled {c['unlabelled']} ({pending} unlisted awaiting refinement)"
                     + (f"; {adjudicated} adjudicated" if adjudicated else "")
                     + (f"; {human} set by the human audit" if human else ""))
    a = out["agreement"]
    lines.append(f"double-labelled {a['double_labelled']}: agreed {a['agreed']}, disagreed {a['disagreed']}"
                 + (f" {a['disagreed_ids']}" if a["disagreed_ids"] else "")
                 + f", awaiting refinement {len(a['pending_refinement'])}")
    j = a.get("adjudicators") or {}
    if j.get("both_present") or j.get("one_only"):
        lines.append(f"adjudicators: both present {j['both_present']}: agreed {j['agreed']} {j['agreed_by_answer']}, "
                     f"disagreed {j['disagreed']} {j['disagreed_by_type']}; one only {len(j['one_only'])}; "
                     f"human queue {len(j['human_queue'])}")
        ch = (out.get("adjudication") or {}).get("changed_from_agents") or {}
        kinds = {}
        for v in ch.values():
            kinds[v] = kinds.get(v, 0) + 1
        lines.append(f"adjudication changed {len(ch)} first-pass results {kinds}")
    h = out.get("human") or {}
    if h.get("answered"):
        ch = h["changed_from_agents"]
        lines.append(f"human audit: {h['answered']} samples override the agents; changed {len(ch)}"
                     + (f" {ch}" if ch else ""))
    if out["invalid_answers"]:
        lines.append(f"invalid answers ignored: {out['invalid_answers']}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["sample", "sheets", "refine", "zoom", "merge", "strips"])
    match_cli.add_match_arg(ap, help="default: the only match (config.default_match)")  # help text as before
    ap.add_argument("--split", default="tune")
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--status", default="none", help="zoom: merged status to render (default none)")
    ap.add_argument("--tracks", help=f"strips: tracks sidecar (default tracks.json at {AUDIT_REV})")
    ap.add_argument("--out", help="strips: output directory (default balllab/strips)")
    a = ap.parse_args(argv)
    a.match = match_cli.match_arg(a)
    if a.cmd == "sample":
        sample(a.match)
    elif a.cmd == "refine":
        refine(a.match, ids=a.ids)
    elif a.cmd == "zoom":
        zoom(a.match, ids=a.ids, status=a.status, split=a.split if a.split != "all" else None)
    elif a.cmd == "merge":
        merge(a.match)
    elif a.cmd == "strips":
        strips(a.match, ids=a.ids, tracks=a.tracks, out=a.out)
    else:
        sheets(a.match, a.split, ids=a.ids)


if __name__ == "__main__":
    sys.exit(main())
