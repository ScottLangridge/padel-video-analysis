// Highlights view: the automatic reels of analyses/highlights.js (longest rallies, most hits,
// best points, winners per player, comebacks). "Play reel" plays the whole reel in condensed
// mode (each rally padded like condensed playback, gaps skipped); a rally row plays that
// rally alone; "Copy link" copies a deep link that reopens the reel (?playlist=<id>).
import { run } from "../analyses/index.js";
import { playlistLabel } from "../analyses/highlights.js";
import { buildUrl } from "../ui/urlstate.js";
import { copyLink } from "../ui/share.js";
import { h, clear } from "./kit/dom.js";
import { fmtNum, fmtTime } from "./kit/format.js";
import { playerTag, playerName } from "./kit/labels.js";
import { play } from "./kit/play.js";
import { section, empty } from "./kit/controls.js";
import { listen, rerenderOn } from "./kit/lifecycle.js";

// Analysis keys this view reads (analyses/jobs.js); the shell waits for them before mount.
const NEEDS = ["highlights"];

const isNum = (x) => typeof x === "number" && Number.isFinite(x);

export default function highlightsView() {
  let root = null, offs = [];
  const state = { open: new Set(["best"]), current: null };

  function playReel(ctx, pl) {
    ctx.player.playlist(pl.rallyIds, { label: playlistLabel(ctx.match, pl), id: pl.id });
  }

  function reelCard(ctx, pl) {
    const { match } = ctx;
    const n = pl.items.length;
    const open = state.open.has(pl.id);
    const list = h("ol.pv-hl-list", pl.items.map((it, i) => {
      const r = match.index?.rallies?.get?.(it.rally_id);
      const li = h("li.pv-hl-item", { dataset: { rally: it.rally_id } },
        h("span.pv-hl-rank", pl.id === "comebacks" || pl.player ? "" : String(i + 1)),
        h("span.pv-hl-rally", `Rally ${it.index ?? it.rally_id}`),
        h("span.pv-hl-time.pv-muted", fmtTime(r?.start_t)),
        h("span.pv-hl-note", it.note ?? ""));
      if (it.rally_id === state.current) li.classList.add("pv-current");
      if (it.clip) {
        li.classList.add("pv-play"); li.tabIndex = 0; li.setAttribute("role", "button");
        li.title = "Play this rally";
        const go = () => play(ctx, [it.clip], `${pl.title}: rally ${it.index ?? it.rally_id}`);
        li.addEventListener("click", go);
        li.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
      }
      return li;
    }));
    list.hidden = !open;
    const toggle = h("button.pv-hl-toggle", { type: "button", "aria-expanded": String(open) }, open ? "Hide rallies" : `Show ${n} rall${n === 1 ? "y" : "ies"}`);
    toggle.addEventListener("click", () => {
      if (state.open.has(pl.id)) state.open.delete(pl.id); else state.open.add(pl.id);
      const o = state.open.has(pl.id);
      list.hidden = !o; toggle.setAttribute("aria-expanded", String(o));
      toggle.textContent = o ? "Hide rallies" : `Show ${n} rall${n === 1 ? "y" : "ies"}`;
    });
    const playBtn = h("button.pv-btn.pv-hl-play", { type: "button", disabled: !n || null, title: n ? "Play the whole reel (condensed)" : "Nothing to play" }, "▶ Play reel");
    playBtn.addEventListener("click", () => playReel(ctx, pl));
    const linkBtn = h("button.pv-hl-link", { type: "button", disabled: !n || null, title: "Copy a link that opens this reel" }, "Copy link");
    linkBtn.addEventListener("click", () => copyLink(buildUrl(location.href, { match: ctx.state?.get?.("matchId") ?? match.id, view: "viewer", t: null, rally: null, playlist: pl.id }), "Reel link"));
    return h(`article.pv-card.pv-hl-card${pl.player ? ".pv-hl-player" : ""}`, { dataset: { reel: pl.id } },
      h("div.pv-hl-head",
        h("div.pv-hl-title", pl.player ? playerTag(match, pl.player) : null, h("span", pl.player ? "winners" : pl.title)),
        h("div.pv-hl-meta", `${n} rall${n === 1 ? "y" : "ies"} · ${isNum(pl.duration) && pl.duration > 0 ? fmtTime(pl.duration) : "0:00"}`)),
      h("p.pv-note", pl.player ? `Every rally ${playerName(match, pl.player)} ended with a winner, in match order.` : pl.description),
      h("div.pv-hl-actions", playBtn, linkBtn, n ? toggle : null),
      n ? list : h("div.pv-hl-none", pl.id === "comebacks" ? "No game was won from 2 or more points down (or the score is missing)." : "None in this match."));
  }

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    const H = run(match, "highlights");
    if (H.error) { root.append(empty(`Highlights unavailable: ${H.error}`)); return; }
    if (!match.rallies?.length) { root.append(empty("No rallies in this match yet, so there are no highlights.")); return; }
    const main = H.playlists.filter((p) => !p.player);
    const winners = H.playlists.filter((p) => p.player);
    const total = winners.reduce((a, p) => a + p.items.length, 0);
    root.append(
      section("Highlight reels",
        h("p.pv-note", "Each reel plays in condensed mode: every rally with the usual pre- and post-roll, gaps skipped, in match order. Click a rally to play just that one."),
        h("div.pv-hl-grid", main.map((pl) => reelCard(ctx, pl)))),
      section(`Winners per player (${fmtNum(total)})`,
        h("div.pv-hl-grid", winners.map((pl) => reelCard(ctx, pl)))));
  }

  return {
    id: "highlights", title: "Highlights", needs: NEEDS,
    mount(el, ctx) {
      root = h("div.pv-view.pv-highlights"); el.append(root); render(ctx);
      offs.push(listen(ctx, "rally", (r) => {
        state.current = r?.id ?? null;
        for (const li of root?.querySelectorAll("li.pv-hl-item") ?? []) li.classList.toggle("pv-current", li.dataset.rally === state.current);
      }));
      offs.push(...rerenderOn(ctx, NEEDS, () => !!root, render));
    },
    unmount() { offs.forEach((f) => f()); offs = []; root?.remove(); root = null; },
  };
}
