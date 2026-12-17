// Serve stats: counts, first-serve-in %, faults, double faults, points won on serve,
// and every serve's bounce with direction (T / body / wide), depth and box, plus a
// consistency summary (spread ellipse) per server and box.
//
// Normalised coordinates ("norm") rotate each serve so the server stands at the
// near end and the ball travels into the far half. In norm coords the receiver's
// right box (deuce) is x < 0, the left box (ad) is x > 0.
import { settings } from "./settings.js";
import {
  perPlayer, rallies, rallyClip, shotClip, countStat, pctStat, teamPlayers, TEAMS,
  isServeFault, isServeLet, sideIn, toNear, isNum, mean, otherTeam,
} from "./util.js";
import { courtHalf } from "../config.js";

export const BOXES = [
  { id: "deuce", label: "Right box (deuce)" },
  { id: "ad", label: "Left box (ad)" },
];
export const DIRECTIONS = [{ id: "T", label: "T" }, { id: "body", label: "Body" }, { id: "wide", label: "Wide" }];

/** 1-sigma covariance ellipse of 2D points: {cx, cy, rx, ry, angle (rad)}, or null for < 3 points. */
export function ellipse(pts) {
  if (pts.length < 3) return null;
  const cx = mean(pts.map((p) => p[0])), cy = mean(pts.map((p) => p[1]));
  let sxx = 0, syy = 0, sxy = 0;
  for (const [x, y] of pts) { sxx += (x - cx) ** 2; syy += (y - cy) ** 2; sxy += (x - cx) * (y - cy); }
  const n = pts.length - 1;
  sxx /= n; syy /= n; sxy /= n;
  const tr = sxx + syy, det = sxx * syy - sxy * sxy;
  const disc = Math.sqrt(Math.max(0, tr * tr / 4 - det));
  const l1 = tr / 2 + disc, l2 = Math.max(0, tr / 2 - disc);
  const angle = Math.abs(sxy) < 1e-12 ? (sxx >= syy ? 0 : Math.PI / 2) : Math.atan2(l1 - sxx, sxy);
  return { cx, cy, rx: Math.sqrt(l1), ry: Math.sqrt(l2), angle };
}

/**
 * The box a serve had to land in ("deuce" | "ad"), diagonal from the server's half: served
 * from the right half (near-end view x >= 0) -> the receiver's right box = deuce. Falls back
 * to the box it landed in when there is no contact point; null when neither is known.
 */
export function servingBox(match, r, x) {
  const side = sideIn(match, r, x?.player) ?? courtHalf(x?.contact_court?.[1]) ?? null;
  const ok = (pt) => Array.isArray(pt) && isNum(pt[0]) && isNum(pt[1]);
  const nContact = side && ok(x?.contact_court) ? toNear(x.contact_court, side) : null;
  if (nContact) return nContact[0] >= 0 ? "deuce" : "ad";
  const nBounce = side && ok(x?.bounce?.court) ? toNear(x.bounce.court, side) : null;
  return nBounce ? (nBounce[0] < 0 ? "deuce" : "ad") : null;
}

export default {
  id: "serves",
  title: "Serves",
  description: "Per server: serves, first-serve-in %, faults, double faults, points won on serve (1st / 2nd), and bounce placement (box, T/body/wide, depth, spread).",
  compute(match, opts) {
    const s = settings(opts);
    const SL = s.court.serviceLine;
    const clip = (x, label) => shotClip(match, x, s.clip, label);

    // --- every serve, annotated
    const list = [];
    for (const r of rallies(match)) {
      const serves = (r.shots ?? []).filter((x) => x.type === "serve");
      serves.forEach((x, i) => {
        const fault = isServeFault(match, x);
        const isLet = isServeLet(x);
        const attempt = isNum(x.attempt) ? x.attempt : Math.min(2, i + 1);
        const side = sideIn(match, r, x.player) ?? courtHalf(x.contact_court?.[1]) ?? null;
        const contact = Array.isArray(x.contact_court) && isNum(x.contact_court[0]) ? x.contact_court : null;
        const bounce = Array.isArray(x.bounce?.court) && isNum(x.bounce.court[0]) && isNum(x.bounce.court[1]) ? x.bounce.court : null;
        const nContact = side ? toNear(contact, side) : null;
        const nBounce = side ? toNear(bounce, side) : null;
        // The box is the one the serve had to land in: diagonal from the server's half
        // (served from the right half -> receiver's right = deuce box). Only without a
        // contact point does the landing point decide.
        let box = nContact ? (nContact[0] >= 0 ? "deuce" : "ad") : null;
        let direction = null, depth = null, wrongBox = false;
        if (nBounce) {
          const landedBox = nBounce[0] < 0 ? "deuce" : "ad";
          box ??= landedBox;
          wrongBox = landedBox !== box;
          const ax = Math.abs(nBounce[0]);
          direction = ax < s.serve.tMax ? "T" : ax >= s.serve.wideMin ? "wide" : "body";
          depth = Math.abs(nBounce[1]) / SL > s.serve.deepFrac ? "deep" : "short";
        }
        list.push({
          shot_id: x.id, rally_id: r.id, rally_index: r.index, t: x.t ?? null, server: x.player ?? null,
          team: x.team ?? null, attempt, fault, let: isLet, outcome: x.outcome ?? null,
          fault_reason: fault ? (x.fault_reason ?? (x.outcome === "net" ? "net" : "unknown")) : null,
          in: fault ? false : isLet ? null : (x.outcome && x.outcome !== "unknown" ? true : (x.bounce?.in ?? null)),
          side, contact, bounce, norm: { contact: nContact, bounce: nBounce }, box, wrongBox, direction, depth,
          clip: clip(x, `${x.player ?? "?"} serve ${attempt}${isLet ? " (let)" : ""} (rally ${r.index ?? r.id})`),
        });
      });
    }

    const summarise = (mine, pid) => {
      const real = mine.filter((v) => !v.let);
      const first = real.filter((v) => v.attempt === 1 && v.outcome && v.outcome !== "unknown");
      const second = real.filter((v) => v.attempt >= 2 && v.outcome && v.outcome !== "unknown");
      const ok = (v) => !v.fault;
      const served = rallies(match).filter((r) => (pid ? r.server === pid : mine.some((v) => v.rally_id === r.id)) && r.winner_team);
      const won = served.filter((r) => r.winner_team === r.serving_team);
      const decidingAttempt = (r) => {      // attempt of the serve that started the point
        const sv = (r.shots ?? []).filter((x) => x.type === "serve");
        const last = sv[sv.length - 1];
        return !last ? null : isNum(last.attempt) ? last.attempt : Math.min(2, sv.filter((x) => !isServeLet(x)).length);
      };
      const won1 = won.filter((r) => decidingAttempt(r) === 1), on1 = served.filter((r) => decidingAttempt(r) === 1);
      const won2 = won.filter((r) => decidingAttempt(r) >= 2), on2 = served.filter((r) => decidingAttempt(r) >= 2);
      const rc = (rs) => rs.map((r) => rallyClip(r)).filter(Boolean);
      return {
        serves: countStat(real.map((v) => v.clip).filter(Boolean)),
        lets: countStat(mine.filter((v) => v.let).map((v) => v.clip).filter(Boolean)),
        firstIn: pctStat(first.filter(ok).length, first.length, first.filter(ok).map((v) => v.clip).filter(Boolean)),
        secondIn: pctStat(second.filter(ok).length, second.length, second.filter(ok).map((v) => v.clip).filter(Boolean)),
        faults: countStat(real.filter((v) => v.fault).map((v) => v.clip).filter(Boolean)),
        doubleFaults: countStat(rallies(match).filter((r) => r.end_reason === "double_fault" && (pid ? r.server === pid : mine.some((v) => v.rally_id === r.id))).map((r) => rallyClip(r)).filter(Boolean)),
        aces: countStat(real.filter((v) => v.outcome === "winner").map((v) => v.clip).filter(Boolean)),
        pointsWon: pctStat(won.length, served.length, rc(won)),
        firstPointsWon: pctStat(won1.length, on1.length, rc(won1)),
        secondPointsWon: pctStat(won2.length, on2.length, rc(won2)),
      };
    };

    const consistency = (mine) => Object.fromEntries(BOXES.map((b) => {
      const inBox = mine.filter((v) => v.box === b.id && v.norm.bounce && !v.let);
      const landed = inBox.filter((v) => !v.fault);
      const pts = landed.map((v) => v.norm.bounce);
      const e = ellipse(pts);
      const rms = pts.length ? Math.sqrt(mean(pts.map(([x, y]) => (x - e?.cx) ** 2 + (y - e?.cy) ** 2)) ?? NaN) : null;
      const dir = Object.fromEntries(DIRECTIONS.map((d) => {
        const m = landed.filter((v) => v.direction === d.id);
        return [d.id, pctStat(m.length, landed.length, m.map((v) => v.clip).filter(Boolean))];
      }));
      const deep = landed.filter((v) => v.depth === "deep");
      return [b.id, {
        n: { v: inBox.length }, in: pctStat(landed.length, inBox.length),
        directions: dir, deep: pctStat(deep.length, landed.length, deep.map((v) => v.clip).filter(Boolean)),
        ellipse: e, spread: { v: isNum(rms) && e ? rms : null },
      }];
    }));

    const players = perPlayer(match, (pid) => {
      const mine = list.filter((v) => v.server === pid);
      return { ...summarise(mine, pid), boxes: consistency(mine) };
    });
    const tp = teamPlayers(match);
    const teams = Object.fromEntries(TEAMS.map((t) => {
      const mine = list.filter((v) => tp[t].includes(v.server));
      const sm = summarise(mine, null);
      // Return points won: rallies the other team served that this team won.
      const opp = rallies(match).filter((r) => r.serving_team === otherTeam(t) && r.winner_team);
      const wonR = opp.filter((r) => r.winner_team === t);
      sm.returnPointsWon = pctStat(wonR.length, opp.length, wonR.map((r) => rallyClip(r)).filter(Boolean));
      return [t, { ...sm, boxes: consistency(mine) }];
    }));
    return { boxes: BOXES, directions: DIRECTIONS, thresholds: { ...s.serve }, serves: list, players, teams,
             unattributed: list.filter((v) => !v.server || !players[v.server]).length };
  },
};
