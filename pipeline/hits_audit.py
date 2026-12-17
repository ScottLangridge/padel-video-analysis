#!/usr/bin/env python3
"""Ground-truth audit of the fused hits (are they real racket contacts, by whom, and when).

  .venv/bin/python pipeline/hits_audit.py sample [--match M] [--n 60] [--seed S]
        picks hits uniformly at random from data/<m>/match.json (plus the shot-type labels'
        `unclear` hits as a second set) -> work/<m>/hits_audit/sample.json
  .venv/bin/python pipeline/hits_audit.py sheets [--match M] [--keys k1,k2]
        one contact sheet per sampled hit -> work/<m>/hits_audit/<key>.jpg: source frames from
        -0.8 to +0.8 s around Astra's hit time in 0.1 s steps; a row of crops around the claimed
        hitter and a row around the partner; the ball track (conf >= 0.5) as a thin cyan ring; the
        tile nearest the ball tracker's refined time framed red; other Astra hits in the window
        listed in the header.
  .venv/bin/python pipeline/hits_audit.py collect answers.jsonl... [--match M] [--set-name S]
        merge labelling answers (JSON lines) into data/<m>/labels/hits_audit.json
  .venv/bin/python pipeline/hits_audit.py fit [--match M]
        fit the phantom score on the labels; prints the model for fusion/rallies.py PHANTOM_MODEL
  .venv/bin/python pipeline/hits_audit.py eval [--match M]
        phantom rate, timing errors (Astra / ball-refined vs truth), hitter accuracy, and the
        fuse phantom filter's precision / recall against data/<m>/labels/hits_audit.json.

A hit is keyed by its Astra rally id and Astra time (`r031@1138.42`), which survive fuse re-runs
(match.json's R ids do not). Labels: data/<m>/labels/hits_audit.json (schema padel-hit-audit/1).
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C  # noqa: E402
import artefacts  # noqa: E402
import lineup_rules  # noqa: E402
import match_cli  # noqa: E402
import jsonio  # noqa: E402
import media  # noqa: E402
import model  # noqa: E402
from player_tracks import PlayerTracks  # noqa: E402

OFFS = [round(-0.8 + 0.1 * i, 2) for i in range(17)]


def key_of(astra_rally, t_astra):
    return f"{astra_rally}@{float(t_astra):.2f}"


def load_docs(match):
    m = json.loads(artefacts.artefact(match, "match").read_text())
    b = json.loads(artefacts.artefact(match, "ball").read_text())
    p = json.loads(artefacts.artefact(match, "players").read_text())
    return m, b, p


def hit_records(m):
    """(hit event, its rally, Astra time, key) for every hit of match.json. The event t is
    Astra's unless fuse moved it; prov.time.astra_t keeps the original."""
    rally = {r["id"]: r for r in m["rallies"]}
    for e in m["events"]:
        if e["type"] != "hit":
            continue
        r = rally[e["rally_id"]]
        ta = ((e.get("prov") or {}).get("time") or {}).get("astra_t", e["t"])
        yield e, r, ta, key_of(r["ext"]["astra_id"], ta)


def fused_hits(m):
    """Every hit of match.json with its Astra rally id and Astra time."""
    out = []
    for e, r, ta, key in hit_records(m):
        out.append({"key": key, "astra_rally": r["ext"]["astra_id"],
                    "t_astra": ta, "rally_id": e["rally_id"], "shot_id": e["shot_id"],
                    "player": e["player"], "astra_player": ((e.get("prov") or {}).get("player") or {}).get("astra_player")})
    return out


def flight_index(b):
    """(astra rally, round(t_astra, 2)) -> flight."""
    return {(f["rally_id"], round(float(f["t_astra"]), 2)): f for f in b["flights"]}


def cmd_sample(a):
    m, b, _ = load_docs(a.match)
    hits = fused_hits(m)
    rng = random.Random(a.seed)
    rand = sorted(rng.sample(hits, a.n), key=lambda h: h["t_astra"])
    # the shot-type labeller's "unclear" hits (ids = ball flight ids)
    lab = json.loads((artefacts.data_dir(a.match) / "labels" / "shot_types.json").read_text())
    fl = {f["id"]: f for f in b["flights"]}
    by_key = {h["key"]: h for h in hits}
    flagged = []
    for l in lab["labels"]:
        if l["type"] != "unclear":
            continue
        f = fl[l["id"]]
        k = key_of(f["rally_id"], f["t_astra"])
        h = by_key.get(k) or {"key": k, "astra_rally": f["rally_id"], "t_astra": f["t_astra"], "rally_id": None,
                              "shot_id": None, "player": f["hitter"], "astra_player": f["hitter"],
                              "note": "not in match.json (dropped by fuse)"}
        flagged.append({**h, "flight_id": l["id"]})
    out = artefacts.work_dir(a.match) / "hits_audit"
    out.mkdir(parents=True, exist_ok=True)
    doc = {"seed": a.seed, "n": a.n, "random": rand, "flagged": flagged,
           "overlap": sorted({h["key"] for h in rand} & {h["key"] for h in flagged})}
    jsonio.write_json(out / "sample.json", doc)
    print(f"{len(rand)} random, {len(flagged)} flagged, overlap {len(doc['overlap'])} -> {out / 'sample.json'}")


def ball_px(b, t):
    s = model.track_sample(b["group"], "ball", t)
    if not s or s.get("u") is None or (s.get("conf") or 0) < 0.5:
        return None
    return s["u"], s["v"]


def crop_rect(box, W, H):
    bx, by, bw, bh = box
    cx, cy = bx + bw / 2, by + bh / 2
    hh = max(bh * 2.0, 160)
    x0, x1 = cx - hh * 0.75, cx + hh * 0.75
    y0, y1 = cy - hh * 0.62, cy + hh * 0.42
    return int(max(0, x0)), int(max(0, y0)), int(min(W, x1)), int(min(H, y1))


def decode(video, t0, dur, W, H, idx):
    """Frames (BGR) at the frame indices idx (relative to t0) of the source video."""
    import numpy as np
    want, got = set(idx), {}
    frames = media.pipe_frames(media.window_argv(video, t0, dur, log_flag="-v", nostdin=True), W * H * 3, kill=True)
    try:
        for k, buf in enumerate(frames):
            if k in want:
                got[k] = np.frombuffer(buf, np.uint8).reshape(H, W, 3).copy()
            if k + 1 > max(want):
                break
    finally:
        frames.close()
    last = max(got) if got else None
    return {i: got.get(i, got.get(last)) for i in idx}


def source_geometry(match: str, video: str) -> tuple[int, int, float]:
    """(width, height, fps) of the source video: match_config `video.source` (written by `run.py
    new`), else probed from the video. No 1920x1080 / 50 fps guess: a wrong fps picks the wrong
    frames for every crop."""
    src = (C.load(match).get("video") or {}).get("source") or {}
    if src.get("width") and src.get("height") and src.get("fps"):
        return int(src["width"]), int(src["height"]), float(src["fps"])
    w, h, rate = media.probe_csv(video, "stream=width,height,r_frame_rate")
    num, den = rate.split("/")
    return int(w), int(h), float(num) / float(den)


def cmd_sheets(a):
    import cv2
    import numpy as np
    m, b, p = load_docs(a.match)
    tracks = PlayerTracks(p)
    smp = json.loads((artefacts.work_dir(a.match) / "hits_audit" / "sample.json").read_text())
    items = {h["key"]: h for h in fused_hits(m)}       # any fused hit can be drawn by key
    items.update({h["key"]: h for h in smp["random"] + smp["flagged"] + smp.get("extra", [])})
    keys = a.keys.split(",") if a.keys else list(items)
    video = str(C.video(a.match))
    W, H, FPS = source_geometry(a.match, video)
    fl = flight_index(b)
    lus = lineup_rules.lineups(a.match)
    ann = json.loads(artefacts.artefact(a.match, "annotations").read_text())
    ahits = sorted((h["t"], h["player"], h["shot_type"], r["id"]) for r in ann["rallies"] for h in r["hits"])
    outd = artefacts.work_dir(a.match) / "hits_audit"
    for k in keys:
        h = items[k]
        t = float(h["t_astra"])
        f = fl.get((h["astra_rally"], round(t, 2)))
        t_ball = f["t0"] if f else None
        hitter = h.get("player")
        lu = lineup_rules.lineup_at(lus, t)
        team = lineup_rules.team_in(lu["teams"], hitter)
        mates = [hitter] + [q for q in lu["teams"].get(team, []) if q != hitter]
        t0 = t + OFFS[0] - 0.02
        idx = [int(round((t + o - t0) * FPS)) for o in OFFS]
        frames = decode(video, t0, OFFS[-1] - OFFS[0] + 0.1, W, H, idx)
        others = [f"{tt - t:+.2f} {pp} {st}" for tt, pp, st, rid in ahits if rid == h["astra_rally"] and 0.01 < abs(tt - t) <= 1.0]
        rows = []
        for pid in mates:
            box = tracks.box_near(pid, t)
            if not box:
                continue
            x0, y0, x1, y1 = crop_rect(box, W, H)
            tiles = []
            for o, i in zip(OFFS, idx):
                im = frames[i][y0:y1, x0:x1].copy()
                bp = ball_px(b, t + o)
                if bp and x0 <= bp[0] < x1 and y0 <= bp[1] < y1:
                    cv2.circle(im, (int(bp[0] - x0), int(bp[1] - y0)), 11, (255, 255, 0), 1)
                sc = 200 / im.shape[0]
                im = cv2.resize(im, (int(im.shape[1] * sc), 200), interpolation=cv2.INTER_CUBIC)
                if t_ball is not None and abs(t + o - t_ball) <= 0.05 + 1e-6:
                    cv2.rectangle(im, (0, 0), (im.shape[1] - 1, im.shape[0] - 1), (0, 0, 255), 3)
                col = (0, 255, 0) if abs(o) < 1e-6 else (0, 255, 255)
                cv2.putText(im, f"{o:+.1f}", (4, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 2)
                if o == OFFS[0]:
                    cv2.putText(im, pid, (4, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
                tiles.append(im)
            # two lines of tiles per player: -0.8..0.0, +0.1..+0.8 (left-aligned)
            l1, l2 = np.hstack(tiles[:9]), np.hstack(tiles[9:])
            l2 = np.pad(l2, ((0, 0), (0, l1.shape[1] - l2.shape[1]), (0, 0)))
            rows.append(np.vstack([l1, l2]))
        if not rows:
            print(k, "no player boxes")
            continue
        # context: full frames every 0.2 s (is a point in play? where is the ball?)
        wmax = max(x.shape[1] for x in rows)
        ctx = []
        for o, i in list(zip(OFFS, idx))[::2]:
            im = cv2.resize(frames[i], (wmax // 9, int(H * (wmax // 9) / W)), interpolation=cv2.INTER_AREA)
            cv2.putText(im, f"{o:+.1f}", (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
            ctx.append(im)
        rows.append(np.hstack(ctx))
        rows = [np.pad(x, ((0, 6), (0, wmax - x.shape[1]), (0, 0))) for x in rows]
        head = np.zeros((28, wmax, 3), np.uint8)
        tb = f"tb {t_ball - t:+.2f}" if t_ball is not None else "tb -"
        txt = f"{k} {h.get('shot_id') or '-'} claimed {hitter}  {tb}  others: {'; '.join(others) or '-'}"
        cv2.putText(head, txt[:150], (4, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1)
        sheet = np.vstack([head] + rows)
        cv2.imwrite(str(outd / f"{k.replace('@', '_')}.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 82])
        print(outd / f"{k.replace('@', '_')}.jpg", flush=True)


# ============================================================================ labels, fit, eval
LABELS = "hits_audit.json"
REAL = ("hit_claimed", "hit_partner", "hit_opponent")
FEATURES = ("astra_conf", "ball_quality", "to_end_s", "post_endings")


def labels_path(match):
    return artefacts.data_dir(match) / "labels" / LABELS


def cmd_collect(a):
    """Merge labelling answers (JSON lines: key, verdict, off, sure, phase, contacts, note) into
    data/<m>/labels/hits_audit.json with the sample facts (set, claimed player, ball time).
    Keys outside sample.json go to the set --set-name."""
    m, b, _ = load_docs(a.match)
    smp = json.loads((artefacts.work_dir(a.match) / "hits_audit" / "sample.json").read_text())
    fl = flight_index(b)
    hits = {h["key"]: h for h in fused_hits(m)}
    sets = {}
    for name in ("random", "flagged"):
        for h in smp[name]:
            sets.setdefault(h["key"], (name, h))
    path = labels_path(a.match)
    doc = json.loads(path.read_text()) if path.exists() else {"labels": []}
    by_key = {l["key"]: l for l in doc["labels"]}
    for fn in a.files:
        for line in Path(fn).read_text().splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            name, h = sets.get(d["key"], (a.set_name, hits.get(d["key"])))
            old = by_key.get(d["key"]) or {}
            rid, ta = d["key"].split("@")
            f = fl.get((rid, round(float(ta), 2)))
            by_key[d["key"]] = {"key": d["key"], "set": old.get("set", name), "astra_rally": rid, "t_astra": float(ta),
                                "flight_id": old.get("flight_id", f["id"] if f else None),
                                "t_ball_at_audit": old.get("t_ball_at_audit", f["t0"] if f else None),
                                "claimed": old.get("claimed", (h or {}).get("player")),
                                "shot_id_at_audit": old.get("shot_id_at_audit", (h or {}).get("shot_id")),
                                **{k: d.get(k) for k in ("verdict", "off", "sure", "phase", "contacts", "note")}}
    doc.update({
        "match": a.match, "schema": "padel-hit-audit/1",
        "notes": ("Hand audit of fused hits (pipeline/hits_audit.py; docs/PIPELINE.md 'Phantom hits'). Contact "
                  "sheets of source frames (1080p50) from -0.8 to +0.8 s around Astra's hit time in 0.1 s steps: "
                  "crops of the claimed hitter and the partner, plus full frames every 0.2 s. key = <Astra "
                  "rally>@<Astra time>. verdict: hit_claimed | hit_partner | hit_opponent (a racket contact within "
                  "0.5 s that is not another claimed hit) | no_hit (phantom: no racket contact) | unclear. off = "
                  "contact time - Astra time (s, 0.1 s resolution). phase at the time: play | dead (between "
                  "points) | unclear. claimed = match.json's hitter at audit time (after fuse's hitter choice). "
                  "t_ball_at_audit = the ball tracker's refined time then. Sets: random = 60 hits drawn uniformly "
                  "from match.json (seed 1217); flagged = the 23 'unclear' hits of labels/shot_types.json; "
                  "post_endings = hits after the endings pass's last hit, chosen to test that rule (not random). "
                  "Labelled by eye in independent passes over shuffled sheets, blind to the set."),
        "labelled_at": "2026-12-17", "labels": sorted(by_key.values(), key=lambda l: (l["set"], l["key"]))})
    jsonio.write_json(path, doc, newline=True)
    print(f"{len(doc['labels'])} labels -> {path}")


def audit_rows(match):
    """Labels joined with fuse's output: [(label, record or None)]; record = {kept, t, phantom,
    dropped} (dropped: phantom | post_point_trim | dead_ball)."""
    m = json.loads(artefacts.artefact(match, "match").read_text())
    lab = json.loads(labels_path(match).read_text())["labels"]
    rec = {}
    shots = {s["id"]: s for s in m["shots"]}
    for e, _, _, key in hit_records(m):
        rec[key] = {"kept": True, "t": e["t"], "phantom": shots[e["shot_id"]]["ext"].get("phantom")}
    for r in m["rallies"]:
        aid = r["ext"]["astra_id"]
        for d in r["ext"].get("dropped_hits") or []:
            rec[key_of(aid, d["t"])] = {"kept": False, "phantom": d, "dropped": "phantom"}
        for d in ((r["ext"].get("end_trim") or {}).get("hits") or []):
            rec.setdefault(key_of(aid, d["t"]), {"kept": False, "dropped": "post_point_trim"})
        for d in r["ext"].get("dead_ball_hits") or []:
            rec.setdefault(key_of(aid, d["t"]), {"kept": False, "dropped": "dead_ball"})
    return [(l, rec.get(l["key"])) for l in lab]


def cmd_fit(a):
    """Fit the phantom score (L2 logistic regression on standardised features; leave-one-out AUC)
    on the audit labels and the terms fuse wrote; prints fusion/rallies.py PHANTOM_MODEL. The audit mixes
    targeted samples, so the intercept is moved to the random set's phantom rate."""
    import numpy as np
    rows = [(l, r) for l, r in audit_rows(a.match)
            if l["verdict"] != "unclear" and r and (r.get("phantom") or {}).get("terms")]
    X = np.array([[r["phantom"]["terms"][k] for k in FEATURES] for _, r in rows])
    y = np.array([l["verdict"] == "no_hit" for l, _ in rows], float)
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = (X - mu) / sd

    def fit(Z, y, lam=1.0):
        w = np.zeros(Z.shape[1] + 1)
        Zb = np.c_[Z, np.ones(len(Z))]
        R = lam * np.diag(np.r_[np.ones(Z.shape[1]), 0])
        for _ in range(30):
            p = 1 / (1 + np.exp(-Zb @ w))
            w -= np.linalg.solve(Zb.T @ (Zb * (p * (1 - p))[:, None]) + R, Zb.T @ (p - y) + R @ w)
        return w
    loo = np.zeros(len(y))
    for i in range(len(y)):
        msk = np.arange(len(y)) != i
        loo[i] = np.r_[Z[i], 1] @ fit(Z[msk], y[msk])
    P, N = loo[y == 1], loo[y == 0]
    auc = float(np.mean([(p > n) + 0.5 * (p == n) for p in P for n in N]))
    w = fit(Z, y)
    lab = json.loads(labels_path(a.match).read_text())["labels"]
    rnd = [l for l in lab if l["set"] == "random" and l["verdict"] != "unclear"]
    rate = sum(l["verdict"] == "no_hit" for l in rnd) / max(1, len(rnd))
    shift = math.log(rate / (1 - rate)) - math.log(y.mean() / (1 - y.mean()))
    phantom_model = {"mu": dict(zip(FEATURES, np.round(mu, 3).tolist())),
                     "sd": dict(zip(FEATURES, np.round(sd, 3).tolist())),
                     "w": dict(zip(FEATURES, np.round(w[:-1], 3).tolist())), "bias": round(float(w[-1] + shift), 3),
                     "fit": {"n": len(y), "phantoms": int(y.sum()), "loo_auc": round(auc, 3),
                             "random_set_phantom_rate": round(rate, 3)}}
    print(json.dumps(phantom_model))


def wilson(k, n, z=1.96):
    if not n:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def cmd_eval(a):
    rows = audit_rows(a.match)
    print(f"labels: {len(rows)}")
    for name in ("random", "flagged", "post_endings"):
        L = [l for l, _ in rows if l["set"] == name]
        if not L:
            continue
        c = Counter(l["verdict"] for l in L)
        n_dec = sum(v for k, v in c.items() if k != "unclear")
        lo, hi = wilson(c["no_hit"], n_dec)
        real = [l for l in L if l["verdict"] in REAL]
        print(f"[{name}] {len(L)} hits: {dict(c)}; phantom rate {c['no_hit']}/{n_dec} = "
              f"{c['no_hit'] / max(1, n_dec):.0%} (95 % {lo:.0%}-{hi:.0%}); hitter = named player "
              f"{sum(l['verdict'] == 'hit_claimed' for l in real)}/{len(real)}")
    real = [(l, r) for l, r in rows if l["verdict"] in REAL and l["off"] is not None]
    ea = sorted(abs(l["off"]) for l, _ in real)
    eb = sorted(abs(l["off"] - (l["t_ball_at_audit"] - l["t_astra"])) for l, _ in real if l["t_ball_at_audit"] is not None)
    ef = sorted(abs(l["t_astra"] + l["off"] - r["t"]) for l, r in real if r and r.get("kept"))
    pct = lambda v: " / ".join(f"{v[int(q * (len(v) - 1))]:.2f}" for q in (0.5, 0.75, 0.9, 1.0)) if v else "-"
    within = lambda v, x: f"{sum(e <= x + 1e-9 for e in v)}/{len(v)}"
    print("timing, real hits of all sets: |truth - time| median / p75 / p90 / max; within 0.1 s; within 0.2 s")
    for nm, v in (("Astra", ea), ("ball refined (at audit)", eb), ("fused event t (now)", ef)):
        print(f"  {nm:24s} {pct(v)}   {within(v, 0.1)}   {within(v, 0.2)}")
    dec = [(l, r) for l, r in rows if l["verdict"] != "unclear" and r]
    for scope, D in (("all labels", dec), ("random set", [x for x in dec if x[0]["set"] == "random"])):
        tp = sum(1 for l, r in D if not r["kept"] and l["verdict"] == "no_hit")
        fp = sum(1 for l, r in D if not r["kept"] and l["verdict"] != "no_hit")
        fn = sum(1 for l, r in D if r["kept"] and l["verdict"] == "no_hit")
        print(f"fuse drops vs labels ({scope}): phantoms dropped {tp}, real hits dropped {fp}, phantoms kept {fn}; "
              f"precision {tp / max(1, tp + fp):.2f}, recall {tp / max(1, tp + fn):.2f}; by (rule, verdict): "
              f"{dict(Counter((r.get('dropped'), l['verdict']) for l, r in D if not r['kept']))}")
    sc = [(l, r["phantom"]["score"]) for l, r in dec if (r.get("phantom") or {}).get("score") is not None]
    print("phantom score (in-sample):", "; ".join(
        f">= {th}: {sum(1 for l, s_ in sc if s_ >= th and l['verdict'] == 'no_hit')} phantoms, "
        f"{sum(1 for l, s_ in sc if s_ >= th and l['verdict'] != 'no_hit')} real" for th in (0.2, 0.3, 0.5)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["sample", "sheets", "collect", "fit", "eval"])
    ap.add_argument("files", nargs="*", help="collect: labelling answers (JSON lines)")
    ap.add_argument("--set-name", default="post_endings", help="collect: set of keys not in the sample")
    match_cli.add_match_arg(ap)
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--seed", type=int, default=1217)
    ap.add_argument("--keys")
    a = ap.parse_args(argv)
    a.match = match_cli.match_arg(a)
    {"sample": cmd_sample, "sheets": cmd_sheets, "collect": cmd_collect, "fit": cmd_fit, "eval": cmd_eval}[a.cmd](a)


if __name__ == "__main__":
    main()
