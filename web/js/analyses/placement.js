// Shot placement: where each hitter's shots first bounced, with outcome and type.
// `norm` mirrors the court so the hitter is always at the near end and the
// target half is the far half (+y); the hitter's left is then -x.
import { settings } from "./settings.js";
import { zoneOf } from "../config.js";
import { perPlayer, shots, rallyById, shotClip, sideIn, toNear, isNum, pctStat, countStat, teamPlayers, TEAMS } from "./util.js";

const LANES = [{ id: "left", label: "Left" }, { id: "middle", label: "Middle" }, { id: "right", label: "Right" }];

export default {
  id: "placement",
  title: "Shot placement",
  description: "Landing point (first bounce, or first wall/fence contact for direct outs) of every shot per hitter, coloured by outcome; depth (zone) and lane distribution of rally shots that landed in the opponents' half.",
  compute(match, opts) {
    const s = settings(opts);
    const laneEdge = s.court.width / 6;   // three equal lanes across the 10 m width
    const bounces = [];
    for (const x of shots(match)) {
      // Landing point: the first bounce; if the ball never bounced (e.g. hit straight into
      // the glass or fence: a direct out), the first wall / out / net contact instead.
      const ok = (pt) => Array.isArray(pt) && isNum(pt[0]) && isNum(pt[1]);
      let c = x.bounce?.court, landing = "bounce";
      if (!ok(c)) {
        const alt = (x.events ?? []).find((e) => ["wall", "out", "net"].includes(e.type) && ok(e.court)
          && !(isNum(x.t) && e.t < x.t));
        if (!alt) continue;
        c = alt.court; landing = alt.type;
      }
      const r = rallyById(match, x.rally_id);
      const side = sideIn(match, r, x.player) ?? (Array.isArray(x.contact_court) && isNum(x.contact_court[1]) ? (x.contact_court[1] < 0 ? "near" : "far") : null);
      const norm = side ? toNear(c, side) : null;
      bounces.push({
        shot_id: x.id, rally_id: x.rally_id, t: x.t ?? null, player: x.player ?? null, team: x.team ?? null,
        type: x.type ?? "unknown", outcome: x.outcome ?? "unknown", in: landing === "bounce" ? x.bounce.in ?? null : null, landing,
        court: c, contact: x.contact_court ?? null, side, norm,
        normContact: side ? toNear(x.contact_court, side) : null,
        zone: zoneOf(c, s.zones),
        lane: norm ? (norm[0] < -laneEdge ? "left" : norm[0] > laneEdge ? "right" : "middle") : null,
        clip: shotClip(match, x, s.clip),
      });
    }
    const summarise = (mine) => {
      const rallyShots = mine.filter((b) => b.landing === "bounce" && b.type !== "serve" && b.norm && b.norm[1] > 0 && b.in !== false);
      return {
        bounces: countStat(mine.map((b) => b.clip).filter(Boolean)),
        zones: Object.fromEntries(s.zones.map((z) => {
          const m = rallyShots.filter((b) => b.zone === z.id);
          return [z.id, pctStat(m.length, rallyShots.length, m.map((b) => b.clip).filter(Boolean))];
        })),
        lanes: Object.fromEntries(LANES.map((l) => {
          const m = rallyShots.filter((b) => b.lane === l.id);
          return [l.id, pctStat(m.length, rallyShots.length, m.map((b) => b.clip).filter(Boolean))];
        })),
      };
    };
    const players = perPlayer(match, (pid) => summarise(bounces.filter((b) => b.player === pid)));
    const tp = teamPlayers(match);
    const teams = Object.fromEntries(TEAMS.map((t) => [t, summarise(bounces.filter((b) => tp[t].includes(b.player)))]));
    return { zones: s.zones.map((z) => ({ id: z.id, label: z.label })), lanes: LANES, bounces, players, teams };
  },
};
