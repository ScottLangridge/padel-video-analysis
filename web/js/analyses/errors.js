// Error map: where each player was when they hit the shot that lost the point on an error
// (net, out, or an error of unknown kind), mirrored to the near end, with the depth zone,
// the lane in the player's own view, the kind of error and the shot type. Also the error
// rate per zone: errors / rally shots hit from that zone.
import { settings } from "./settings.js";
import { zoneOf, laneOf, courtHalf } from "../config.js";
import { rallies, shots, shotClip, rallyClip, countStat, pctStat, isNum, playerIds, sideIn, toNear, pointEnder, errorTypeOf } from "./util.js";
import { ERROR_END_REASONS } from "./common/vocab.js";

export const ERROR_KINDS = [
  { id: "net", label: "into the net" }, { id: "out_back", label: "long (out the back)" },
  { id: "out_left", label: "out left" }, { id: "out_right", label: "out right" }, { id: "error", label: "error (kind unknown)" },
];

export default {
  id: "error-map",
  title: "Error map",
  description: "Contact position of every point-ending error per player (mirrored to the near end), by depth zone, lane, kind and shot type, and the error rate per zone.",
  compute(match, opts) {
    const s = settings(opts);
    const zoneIds = s.zones.map((z) => z.id);
    const list = [];
    for (const r of rallies(match)) {
      if (!ERROR_END_REASONS.includes(r.end_reason) || !r.last_hitter) continue;
      // A hand-set last hitter wins; a point that ended on a serve is a fault (serve stats).
      const end = pointEnder(r);
      if (!end && r.shots?.length) continue;
      const x = end?.shot ?? null;
      const contact = Array.isArray(x?.contact_court) && isNum(x.contact_court[0]) && isNum(x.contact_court[1]) ? x.contact_court : null;
      const side = sideIn(match, r, r.last_hitter) ?? (contact ? courtHalf(contact[1]) : null);
      const norm = contact && side ? toNear(contact, side) : null;
      list.push({
        rally_id: r.id, shot_id: x?.id ?? null, player: r.last_hitter, type: x?.type ?? "unknown", kind: r.end_reason,
        errorType: errorTypeOf(r),   // "forced" | "unforced" from the Review queue, else null
        t: x?.t ?? null, contact, norm, zone: contact ? zoneOf(contact[1], s.zones) : null,
        lane: norm ? laneOf(norm[0], "near") : null,
        clip: x ? shotClip(match, x, s.clip, `${r.last_hitter} error: ${r.end_reason} (rally ${r.index ?? r.id})`) : rallyClip(r),
      });
    }
    const rallyShots = shots(match).filter((x) => x.type !== "serve" && x.player && Array.isArray(x.contact_court) && isNum(x.contact_court[1]));
    const players = Object.fromEntries(playerIds(match).map((p) => {
      const mine = list.filter((e) => e.player === p);
      const c = (l) => l.map((e) => e.clip).filter(Boolean);
      const myShots = rallyShots.filter((x) => x.player === p);
      const byZone = Object.fromEntries(zoneIds.map((z) => {
        const errs = mine.filter((e) => e.zone === z);
        const n = myShots.filter((x) => zoneOf(x.contact_court[1], s.zones) === z).length;
        return [z, { errors: countStat(c(errs)), shots: { v: n }, rate: pctStat(errs.length, n, c(errs)) }];
      }));
      const byKind = Object.fromEntries(ERROR_KINDS.map((k) => [k.id, countStat(c(mine.filter((e) => e.kind === k.id)))]));
      const types = [...new Set(mine.map((e) => e.type))];
      const byType = Object.fromEntries(types.map((t) => [t, countStat(c(mine.filter((e) => e.type === t)))]));
      const lanes = Object.fromEntries(["left", "right"].map((l) => [l, countStat(c(mine.filter((e) => e.lane === l)))]));
      return [p, { errors: countStat(c(mine)), located: { v: mine.filter((e) => e.norm).length }, byZone, byKind, byType, lanes,
                   points: mine.filter((e) => e.norm) }];
    }));
    return { kinds: ERROR_KINDS, zones: zoneIds, errors: list, players };
  },
};
