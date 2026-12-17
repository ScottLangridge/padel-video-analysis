// Partner spacing and formations: how far apart teammates are, and how often the
// pair is both at the net, both back, or split (one up, one back).
import { settings } from "./settings.js";
import { zoneOf } from "../config.js";
import { playerPlaySamples, teamPlayers, TEAMS, ratio, mean, median, dist } from "./util.js";

const FORMATIONS = [
  { id: "bothNet", label: "Both at net" },
  { id: "bothBack", label: "Both back" },
  { id: "split", label: "Split (one up, one back)" },
  { id: "other", label: "Other (someone in no-man's land)" },
];

function formationOf(za, zb) {
  if (za === "net" && zb === "net") return "bothNet";
  if (za === "back" && zb === "back") return "bothBack";
  if ((za === "net" && zb === "back") || (za === "back" && zb === "net")) return "split";
  return "other";
}

/** Runs of consecutive samples with a predicate, as clips (>= minLen seconds). */
function runs(samples, pred, rate, minLen, rally_id, label) {
  const out = [];
  let start = null, prevT = null;
  const close = () => {
    if (start !== null && prevT - start >= minLen) out.push({ t0: start - 1, t1: prevT + 1, rally_id, label });
    start = null;
  };
  for (const p of samples) {
    if (pred(p)) {
      if (start === null || p.t - prevT > 1.5 / rate) { close(); start = p.t; }
      prevT = p.t;
    } else close();
  }
  close();
  return out;
}

export default {
  id: "partners",
  title: "Partner spacing and formations",
  description: "Distance between teammates during play, and time in each pair formation (both at net, both back, split). Uses only moments where both partners are tracked.",
  compute(match, opts) {
    const s = settings(opts);
    const tp = teamPlayers(match);
    const teams = {};
    let available = false;
    for (const t of TEAMS) {
      const [a, b] = tp[t];
      const na = { spacing: { v: null }, spacingMedian: { v: null }, lateral: { v: null }, depthGap: { v: null },
                   time: { v: null }, formations: Object.fromEntries(FORMATIONS.map((f) => [f.id, { v: null }])),
                   formationShare: Object.fromEntries(FORMATIONS.map((f) => [f.id, { v: null }])) };
      const da = a && playerPlaySamples(match, a, s), db = b && playerPlaySamples(match, b, s);
      if (!da || !db) { teams[t] = na; continue; }
      available = true;
      const dt = 1 / da.rate;
      const d = [], lat = [], dep = [];
      const count = Object.fromEntries(FORMATIONS.map((f) => [f.id, 0]));
      const clips = Object.fromEntries(FORMATIONS.map((f) => [f.id, []]));
      const byRally = new Map(db.windows.map((w) => [`${w.t0}`, w]));
      for (const wa of da.windows) {
        const wb = byRally.get(`${wa.t0}`);
        if (!wb) continue;
        const bt = new Map(wb.samples.map((p) => [Math.round(p.t * 1000), p]));
        const pairs = [];
        for (const pa of wa.samples) {
          const pb = bt.get(Math.round(pa.t * 1000));
          if (!pb) continue;
          const f = formationOf(zoneOf(pa.y, s.zones), zoneOf(pb.y, s.zones));
          count[f]++;
          d.push(dist([pa.x, pa.y], [pb.x, pb.y]));
          lat.push(Math.abs(pa.x - pb.x));
          dep.push(Math.abs(Math.abs(pa.y) - Math.abs(pb.y)));
          pairs.push({ t: pa.t, f });
        }
        for (const f of ["bothNet", "bothBack", "split"]) {
          const lbl = FORMATIONS.find((x) => x.id === f).label;
          clips[f].push(...runs(pairs, (p) => p.f === f, da.rate, 1.0, wa.rally_id, `Team ${t}: ${lbl.toLowerCase()}`));
        }
      }
      const n = d.length;
      if (!n) { teams[t] = na; continue; }
      teams[t] = {
        players: [a, b],
        spacing: { v: mean(d) }, spacingMedian: { v: median(d) },
        lateral: { v: mean(lat) }, depthGap: { v: mean(dep) },
        time: { v: n * dt },
        formations: Object.fromEntries(FORMATIONS.map((f) => [f.id, { v: count[f.id] * dt, clips: clips[f.id] }])),
        formationShare: Object.fromEntries(FORMATIONS.map((f) => [f.id, { v: ratio(count[f.id], n), num: count[f.id] * dt, den: n * dt, clips: clips[f.id] }])),
      };
    }
    return { available, formations: FORMATIONS, teams };
  },
};
