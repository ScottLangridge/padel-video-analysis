// Shots view: shot-placement map. First bounce of every shot, coloured and
// shaped by outcome, filterable by hitter and shot type. By default the court is
// rotated so the hitter is at the near end (all shots travel up the page).
import { run } from "../analyses/index.js";
import {
  h, s, clear, court, P, chips, section, empty, tip, play, playable, playerName, playerColour, playerTag,
  fmtTime, fmtNum, legend, markerSwatch, marker, OUTCOMES, outcomeGroup,
} from "./common.js";
import { OUTCOME_LABELS } from "../config.js";

export default function shotsView() {
  let root = null;
  const state = { players: null, types: null, outcomes: new Set(OUTCOMES.map((o) => o.id)), mirror: true, lines: false, noServes: true };

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    const R = run(match, "placement");
    if (R.error) { root.append(empty(`Shot placement unavailable: ${R.error}`)); return; }
    const pids = Object.keys(R.players);
    const types = [...new Set(R.bounces.map((b) => b.type))].filter((t) => t !== "serve");
    state.players ??= new Set(pids);
    state.types ??= new Set(types);

    root.append(h("div.pv-toolbar",
      chips("Hitter", pids.map((p) => ({ id: p, label: playerName(match, p), colour: playerColour(match, p) })), state.players,
        (v) => { state.players = v; render(ctx); }, { multi: true }),
      types.length ? chips("Type", types.map((t) => ({ id: t, label: t })), state.types, (v) => { state.types = v; render(ctx); }, { multi: true }) : null,
    ), h("div.pv-toolbar",
      chips("Outcome", OUTCOMES.map((o) => ({ id: o.id, label: o.label })), state.outcomes, (v) => { state.outcomes = v; render(ctx); }, { multi: true }),
      h("label.pv-check", h("input", { type: "checkbox", checked: state.mirror || null, on: { change: (e) => { state.mirror = e.target.checked; render(ctx); } } }), "Hitter at near end"),
      h("label.pv-check", h("input", { type: "checkbox", checked: state.lines || null, on: { change: (e) => { state.lines = e.target.checked; render(ctx); } } }), "Show paths"),
      h("label.pv-check", h("input", { type: "checkbox", checked: !state.noServes || null, on: { change: (e) => { state.noServes = !e.target.checked; render(ctx); } } }), "Include serves"),
    ));

    const shown = R.bounces.filter((b) => state.players.has(b.player)
      && (b.type === "serve" ? !state.noServes : state.types.has(b.type))
      && state.outcomes.has(outcomeGroup(b.outcome))
      && (state.mirror ? b.norm : b.court));

    const { svg, layers } = court({ title: "Shot placement" });
    for (const b of shown) {
      const pt = state.mirror ? b.norm : b.court;
      const [x, y] = P(...pt);
      const o = OUTCOMES.find((q) => q.id === outcomeGroup(b.outcome));
      const g = s("g", { class: "pv-shot" });
      const from = state.mirror ? b.normContact : b.contact;
      if (state.lines && Array.isArray(from)) {
        const [fx, fy] = P(...from);
        g.append(s("line", { x1: fx, y1: fy, x2: x, y2: y, stroke: playerColour(match, b.player), class: "pv-traj" }));
      }
      g.append(marker(o.shape, x, y, 0.15, { class: `pv-mark ${o.cls}` }));
      g.append(s("circle", { cx: x, cy: y, r: 0.4, class: "pv-hit" }));
      tip(g, [`${playerName(match, b.player)}: ${b.type}`, `${OUTCOME_LABELS[b.outcome] ?? b.outcome}${b.landing !== "bounce" ? ` (no bounce: first ${b.landing} contact)` : ""}`, `Rally ${match.index?.rallies?.get?.(b.rally_id)?.index ?? "?"} at ${fmtTime(b.t)}`, "Click to play"]);
      g.addEventListener("click", () => play(ctx, [b.clip], `${playerName(match, b.player)} ${b.type}`));
      layers.data.append(g);
    }
    const playAll = h("button.pv-btn", { type: "button", disabled: !shown.length || null }, `Play these ${shown.length} shots`);
    playAll.addEventListener("click", () => play(ctx, shown.map((b) => b.clip), "Filtered shots"));

    // --- side panel: outcome counts and distributions for the filter
    const counts = h("table.pv-table.pv-compact");
    counts.append(h("tbody", OUTCOMES.map((o) => {
      const m = shown.filter((b) => outcomeGroup(b.outcome) === o.id);
      return h("tr", h("th", { scope: "row" }, markerSwatch(o.shape, o.cls), ` ${o.label}`),
        playable(h("td.pv-num", String(m.length)), ctx, m.map((b) => b.clip), `Shots: ${o.label}`),
        h("td.pv-num.pv-muted", fmtNum(shown.length ? m.length / shown.length : null, "pct")));
    })));

    const rallyShots = shown.filter((b) => b.landing === "bounce" && b.type !== "serve" && b.norm && b.norm[1] > 0 && b.in !== false);
    const dist = (title, items, key) => {
      const rows = items.map((it) => {
        const m = rallyShots.filter((b) => b[key] === it.id);
        const f = rallyShots.length ? m.length / rallyShots.length : null;
        return h("div.pv-hbar", h("span.pv-hbar-label", it.label),
          h("span.pv-hbar-track", h("span.pv-hbar-fill", { style: { width: `${(f ?? 0) * 100}%` } })),
          playable(h("span.pv-hbar-val", `${fmtNum(f, "pct")} (${m.length})`), ctx, m.map((b) => b.clip), `${title}: ${it.label}`));
      });
      return h("div.pv-dist", h("div.pv-card-title", title), rows);
    };

    const notShown = R.bounces.filter((b) => state.players.has(b.player) && !(state.mirror ? b.norm : b.court)).length;
    root.append(h("div.pv-split",
      section("Where the ball landed",
        h("div.pv-court-card", svg,
          legend(OUTCOMES.map((o) => ({ svg: markerSwatch(o.shape, o.cls), label: o.label }))),
          h("p.pv-note", `${shown.length} shots. ${state.mirror ? "Rotated so the hitter is at the near end: hitter's left is on the left. " : ""}Direct outs (no bounce) are drawn where the ball first hit the glass or fence. ${notShown ? `${notShown} shots have no usable position. ` : ""}Click a marker to play the shot.`),
          playAll)),
      section("Breakdown",
        h("div.pv-card", h("div.pv-card-title", "Outcome"), counts),
        h("div.pv-card", dist("Depth of rally shots in the opponents' half", R.zones, "zone")),
        h("div.pv-card", dist("Lane (hitter's view)", R.lanes, "lane")),
        h("div.pv-card", h("div.pv-card-title", "Per hitter"), perHitter(ctx, R, pids, state)))));
  }

  return {
    id: "shots",
    title: "Shots",
    mount(el, ctx) { root = h("div.pv-view.pv-shots"); el.append(root); render(ctx); },
    unmount() { root?.remove(); root = null; },
  };
}

function perHitter(ctx, R, pids, state) {
  const { match } = ctx;
  const t = h("table.pv-table.pv-compact");
  t.append(h("thead", h("tr", h("th", { scope: "col" }, "Hitter"), R.zones.map((z) => h("th.pv-num", { scope: "col" }, z.label)))));
  t.append(h("tbody", pids.filter((p) => state.players.has(p)).map((p) => h("tr", h("th", { scope: "row" }, playerTag(match, p)),
    R.zones.map((z) => { const st = R.players[p].zones[z.id]; return playable(h("td.pv-num", fmtNum(st?.v, "pct")), ctx, st?.clips, `${playerName(match, p)}: landed in ${z.label}`); })))));
  return h("div", h("p.pv-note", "Rally shots that landed in, by zone of the opponents' half (all types)."), t);
}
