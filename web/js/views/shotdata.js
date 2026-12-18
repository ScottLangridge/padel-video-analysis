// Shot Explorer data (pure; no DOM): one record per shot with its filter keys, its ball flight
// and a few measures, plus the filter and the summary.

import { zoneOf, ZONES, COURT } from "../config.js";
import { sideIn, toNear, shotClip, rallies } from "../analyses/util.js";
import { matchCache } from "../analyses/common/cache.js";
import { outcomeGroup, OUTCOMES } from "./kit/outcomes.js";
import { shotFlight, netCrossing, isConfident, ballSamples } from "../ballpath.js";

/** Zone id of a shot without a contact position. */
export const NO_ZONE = "none";

export const PHASES = [
  { id: "serve", label: "Serve" }, { id: "return", label: "Return" }, { id: "rally", label: "Rally" },
];
export { OUTCOMES, ZONES };

/** Lanes of the landing point across the court, from the hitter's view (three equal lanes). */
export const LANES = [{ id: "left", label: "Left" }, { id: "middle", label: "Middle" }, { id: "right", label: "Right" }];
const LANE_EDGE = COURT.halfWidth / 3;

const fin = Number.isFinite;
const okPt = (p) => Array.isArray(p) && fin(p[0]) && fin(p[1]);
const cache = matchCache();   // match -> Map("records" -> records); forgotten on invalidate: a corrected result can make a rally (not) a point

/** Rally phase of a shot: the serves, the first shot after the deciding serve, then the rest. */
export function phaseOf(shot, rally) {
  if (shot?.type === "serve") return "serve";
  const list = (rally?.shots ?? []).filter(Boolean);
  const i = list.indexOf(shot);
  const prev = i > 0 ? list[i - 1] : list.filter((s) => fin(s.index) && fin(shot?.index) && s.index < shot.index).pop();
  return prev?.type === "serve" ? "return" : "rally";
}

/**
 * One record per shot (cached per match object):
 * { id, shot, rally, player, team, type, outcome, group, phase, zone (of contact), side, t,
 *   path: [{t, x, y, z, conf}] the flight (mirrored with the hitter at the near end when
 *   `norm` points are asked for, see pathOf), iBounce, bounce: {court, in, t} | null,
 *   depth (m from the net, a bounce not called out in the opponents' half), netZ / netClear / netConfident
 *   (height where the flight crossed the net, its clearance over the tape, seen or not), tracked (has a ball flight),
 *   landing: {court, kind} where the ball first landed: the bounce, else (a direct out) the first
 *   wall / out / net contact, or null; landZone (depth zone of a rally shot that landed in the
 *   opponents' half, else null), lane (of that landing, hitter's view), clip: {t0, t1, rally_id} }
 */
export function shotRecords(match) {
  const memo = cache.peek(match);
  if (memo?.has("records")) return memo.get("records");
  const out = [];
  for (const r of rallies(match)) {   // points only, like every stat (util.js isPoint)
    const list = (r.shots ?? []).filter(Boolean);
    const rallyBall = fin(r.start_t) && fin(r.end_t) ? ballSamples(match, r.start_t - 1.5, r.end_t + 4.5) : null;
    for (let i = 0; i < list.length; i++) {
      const s = list[i];
      if (!fin(s.t)) continue;
      const next = list.slice(i + 1).find((x) => fin(x.t) && x.t > s.t);
      const tEnd = next ? next.t : Math.min(fin(r.end_t) ? r.end_t : s.t + 3, s.t + 3.5);
      const side = sideIn(match, r, s.player) ?? (okPt(s.contact_court) ? (s.contact_court[1] < 0 ? "near" : "far") : null);
      const path = shotFlight(match, s.t, tEnd, rallyBall && s.t >= r.start_t - 1 && tEnd <= r.end_t + 4 ? rallyBall : null).map(({ t, x, y, z, conf }) => ({ t, x, y, z, conf }));
      const bounce = okPt(s.bounce?.court) ? { court: s.bounce.court, in: s.bounce.in ?? null, t: s.bounce.t } : null;
      // Split the path at the first bounce (the shot proper, then what happened after it).
      let iBounce = -1;
      if (bounce && fin(bounce.t)) iBounce = path.findIndex((p) => p.t >= bounce.t);
      const nc = netCrossing(iBounce > 0 ? path.slice(0, iBounce + 1) : path);
      const opp = side && bounce && bounce.in !== false ? (side === "near" ? bounce.court[1] > 0 : bounce.court[1] < 0) : false;
      // The clip: from 1 s before the hit to 1 s after the bounce (else the first contact, else
      // the next hit).
      const firstContact = (s.events ?? []).find((e) => e !== s.hit && fin(e.t) && e.t > s.t && ["bounce", "wall", "net", "out"].includes(e.type) && !e.pre_serve);
      const tLand = bounce?.t ?? firstContact?.t ?? next?.t ?? s.t + 2;
      const landing = bounce ? { court: bounce.court, kind: "bounce" }
        : firstContact && firstContact.type !== "bounce" && okPt(firstContact.court) ? { court: firstContact.court, kind: firstContact.type } : null;
      const depth = opp ? Math.abs(bounce.court[1]) : null;
      const rallyIn = depth != null && s.type !== "serve";
      const landX = rallyIn ? (side === "far" ? -bounce.court[0] : bounce.court[0]) : null;
      out.push({
        id: s.id, shot: s, rally: r, player: s.player ?? null, team: s.team ?? null,
        type: s.type ?? "unknown", outcome: s.outcome ?? "unknown", group: outcomeGroup(s.outcome ?? "unknown"),
        phase: phaseOf(s, r), zone: okPt(s.contact_court) ? zoneOf(s.contact_court) : NO_ZONE, side, t: s.t,
        contact: okPt(s.contact_court) ? s.contact_court : null,
        path, iBounce, bounce, tracked: path.length > 1,
        depth, landing, landZone: rallyIn ? zoneOf(bounce.court) : null,
        lane: rallyIn ? (landX < -LANE_EDGE ? "left" : landX > LANE_EDGE ? "right" : "middle") : null,
        netZ: nc && fin(nc.z) ? nc.z : null, netConfident: nc ? isConfident(nc) : false,
        netClear: nc && fin(nc.z) && fin(nc.x) ? nc.z - netTape(nc.x) : null,
        clip: { t0: Math.max(0, s.t - 1), t1: Math.max(s.t + 0.5, tLand + 1), rally_id: r.id,
                label: shotClip(match, s)?.label },
      });
    }
  }
  cache.of(match).set("records", out);
  return out;
}

/** Mirror a court point so the hitter is at the near end (far-side hitters are rotated 180°). */
export function mirrored(rec, pt) {
  if (!pt) return null;
  return rec.side === "far" ? toNear(pt, "far") : pt;
}

/**
 * Filter records. f: { players, types, zones, groups, phases } — each a Set of allowed ids, or
 * null for "any". A shot without a contact position has zone NO_ZONE.
 */
export function filterRecords(recs, f = {}) {
  const ok = (set, v) => !set || set.has(v);
  return recs.filter((r) => ok(f.players, r.player) && ok(f.types, r.type) && ok(f.groups, r.group)
    && ok(f.phases, r.phase) && ok(f.zones, r.zone));
}

/**
 * Height of the net tape at court x: 0.88 m at the centre rising to 0.92 m at the posts as a
 * parabola in x / halfWidth (post height beyond them). Same shape as pipeline/court.py
 * net_tape_height (a tensioned cable's sag), so the web and the pipeline agree on clearances.
 */
export const netTape = (x) => {
  const u = Math.min(1, Math.abs(x) / COURT.halfWidth);
  return COURT.netHeightCentre + (COURT.netHeightPost - COURT.netHeightCentre) * u * u;
};

const mean = (xs) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);

/**
 * Summary of a set: { n, nKnown, inShare (in or winner among known outcomes), avgDepth, nDepth,
 * avgNetZ (height where the flight crossed the net), avgNetClear (that height minus the tape),
 * nNetZ, nNetConfident (crossings between two seen samples), tracked }.
 */
export function summarise(recs) {
  const known = recs.filter((r) => r.group !== "unknown");
  const inn = known.filter((r) => r.group === "in" || r.group === "winner");
  const depths = recs.map((r) => r.depth).filter(fin);
  const nets = recs.filter((r) => fin(r.netZ));
  return {
    n: recs.length, nKnown: known.length, inShare: known.length ? inn.length / known.length : null,
    avgDepth: mean(depths), nDepth: depths.length,
    avgNetZ: mean(nets.map((r) => r.netZ)), avgNetClear: mean(nets.map((r) => r.netClear).filter(fin)), nNetZ: nets.length, nNetConfident: nets.filter((r) => r.netConfident).length,
    tracked: recs.filter((r) => r.tracked).length,
  };
}

/**
 * The placement breakdown of a set (what the old Shots tab showed), each bucket with its records
 * so a view can play them:
 *   outcomes: [{...OUTCOMES[i], recs}]
 *   rally: the rally shots (not serves) that bounced in the opponents' half, not called out;
 *   depth: [{id, label, recs, f}] by ZONES of that bounce; lanes: [{id, label, recs, f}];
 *   hitters: [{player, n, depth: {zoneId: {recs, f}}}] (sorted by player id).
 */
export function breakdown(recs) {
  const rally = recs.filter((r) => r.landZone != null);
  const share = (m, of) => ({ recs: m, f: of.length ? m.length / of.length : null });
  const players = [...new Set(recs.map((r) => r.player).filter(Boolean))].sort();
  return {
    outcomes: OUTCOMES.map((o) => ({ ...o, recs: recs.filter((r) => r.group === o.id) })),
    rally,
    depth: ZONES.map((z) => ({ id: z.id, label: z.label, ...share(rally.filter((r) => r.landZone === z.id), rally) })),
    lanes: LANES.map((l) => ({ ...l, ...share(rally.filter((r) => r.lane === l.id), rally) })),
    hitters: players.map((p) => {
      const mine = rally.filter((r) => r.player === p);
      return { player: p, n: mine.length, depth: Object.fromEntries(ZONES.map((z) => [z.id, share(mine.filter((r) => r.landZone === z.id), mine)])) };
    }),
  };
}
