"""Stage `check`: check images (boxes, ids, court positions, minimap) -> work/<m>/players/check/."""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from .common import RATE, Ctx, media

PCOL = {"P1": (60, 80, 230), "P2": (40, 200, 250), "P3": (230, 120, 40), "P4": (200, 60, 200)}  # BGR


def grab(video: Path, t: float, size) -> np.ndarray:
    out = media.grab_frame_raw(video, t, log_flag="-v")
    return np.frombuffer(out, np.uint8).reshape(size[1], size[0], 3).copy()


def minimap(data: dict, k: int, scale=22, trail=25) -> np.ndarray:
    W, H = int(10 * scale) + 40, int(20 * scale) + 40
    img = np.full((H, W, 3), 40, np.uint8)
    def P(x, y):
        return int(20 + (x + 5) * scale), int(20 + (10 - y) * scale)
    cv2.rectangle(img, P(-5, 10), P(5, -10), (200, 200, 200), 1)
    for y in (0, 6.95, -6.95):
        cv2.line(img, P(-5, y), P(5, y), (200, 200, 200) if y else (255, 255, 255), 1 if y else 2)
    cv2.line(img, P(0, 6.95), P(0, -6.95), (200, 200, 200), 1)
    for pid, d in data["players"].items():
        pts = [(d["x"][j], d["y"][j]) for j in range(max(0, k - trail), k + 1) if d["x"][j] is not None]
        for a, b in zip(pts, pts[1:]):
            cv2.line(img, P(*a), P(*b), PCOL[pid], 1)
        if d["x"][k] is not None:
            cv2.circle(img, P(d["x"][k], d["y"][k]), 6, PCOL[pid], -1)
            cv2.putText(img, pid, (P(d["x"][k], d["y"][k])[0] + 7, P(d["x"][k], d["y"][k])[1] + 4),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
    return img


def render_check(ctx: Ctx, data: dict, t: float, label: str) -> Path:
    img = grab(ctx.video, t, ctx.size)
    k = int(round(t * RATE))
    for pid, d in data["players"].items():
        if d["bx"][k] is None:
            continue
        x, y, w, h = d["bx"][k], d["by"][k], d["bw"][k], d["bh"][k]
        col = PCOL[pid]
        cv2.rectangle(img, (x, y), (x + w, y + h), col, 2 if not d["interpolated"][k] else 1)
        txt = f"{pid}{'*' if d['interpolated'][k] else ''} ({d['x'][k]:+.1f},{d['y'][k]:+.1f})"
        cv2.putText(img, txt, (x, max(12, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 3)
        cv2.putText(img, txt, (x, max(12, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 1)
    mm = minimap(data, k)
    W = img.shape[1]
    img[10:10 + mm.shape[0], W - mm.shape[1] - 10:W - 10] = mm
    lu = next((x for x in data["lineups"] if x["t0"] <= t < x["t1"]), None)
    lu_txt = f"A={'+'.join(lu['teams']['A'])} {'near' if lu['near'] == 'A' else 'far'}" if lu else "A=?"
    head = f"t={t:.1f}s {label} on_court={data['on_court_count'][k]} {lu_txt}"
    cv2.putText(img, head, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 5)
    cv2.putText(img, head, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    y0 = 80
    for pid, d in data["players"].items():
        s = f"{pid}: {d['appearance']}"
        cv2.putText(img, s, (20, y0), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 4)
        cv2.putText(img, s, (20, y0), cv2.FONT_HERSHEY_SIMPLEX, 0.6, PCOL[pid], 2)
        y0 += 26
    out = ctx.check_dir / f"check_{int(t):05d}_{label}.jpg"
    cv2.imwrite(str(out), img[:, :, :], [cv2.IMWRITE_JPEG_QUALITY, 85])
    return out


def stage_check(ctx: Ctx, times=None):
    data = json.loads(ctx.out.read_text())
    if times is None:
        dur = data["n"] / RATE
        times = [(dur * f, "spread") for f in (0.12, 0.3, 0.5, 0.7, 0.88)]
        for c in data["changeovers"][:3]:
            times.append((c["t_to"] + 15.0, "after_changeover"))
    for t, label in times:
        print("check:", render_check(ctx, data, t, label))
