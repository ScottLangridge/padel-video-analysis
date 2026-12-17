// Filter bar: which rallies the ribbon highlights and condensed playback plays.
// Built once (rebuilt on player renames); sync() reflects state without touching the
// controls being used, so dragging the slider is never interrupted.
import { h } from "./dom.js";
import { END_REASON_LABELS } from "../config.js";
import { DEFAULT_FILTERS, rallyPasses, filtersActive } from "./rallyfilter.js";
import { rallyShotCount } from "../model.js";

export function renderFilters(el, match, state) {
  const reasons = [...new Set(match.rallies.map((r) => r.end_reason).filter(Boolean))];
  const maxShots = Math.max(1, ...match.rallies.map(rallyShotCount));
  const set = (k, v) => state.patch("filters", { [k]: v });
  let refs;

  const build = () => {
    const segBtns = [["all", "Both"], ["A", match.teams.A.name, "var(--team-a)"], ["B", match.teams.B.name, "var(--team-b)"]]
      .map(([v, text, colour]) => h("button", {
        dataset: { v }, style: colour ? { "--c": colour } : null, on: { click: () => set("winner", v) },
      }, colour ? h("i.dot") : null, text));
    const select = (key, options) => h("select", { on: { change: (e) => set(key, e.target.value) } },
      options.map(([v, text]) => h("option", { value: v }, text)));
    refs = {
      seg: segBtns,
      server: select("server", [["all", "Anyone"], ...match.players.map((p) => [p.id, p.name])]),
      reason: select("endReason", [["all", "Any way"], ...reasons.map((r) => [r, END_REASON_LABELS[r] ?? r])]),
      conf: select("confidence", [["all", "Any"], ["unsure", "Unsure only"], ["checked", "Checked by you"]]),
      range: h("input", { type: "range", min: 0, max: maxShots, step: 1, "aria-label": "Minimum shots",
                          on: { input: (e) => set("minShots", Number(e.target.value)) } }),
      out: h("output"),
      count: h("b"),
      reset: h("button.link", { on: { click: () => state.set("filters", { ...DEFAULT_FILTERS }) } }, "Reset"),
    };
    el.replaceChildren(
      h("div.fgroup", h("span.flabel", "Won by"), h("div.seg", { role: "group" }, segBtns)),
      h("label.fsel", h("span", "Served by"), refs.server),
      h("label.fsel", h("span", "Ended by"), refs.reason),
      h("label.fsel.range", h("span", "Min shots"), refs.range, refs.out),
      h("label.fsel.conf", { title: "Unsure: the detected winner has low confidence. Play only those to check them quickly (A / B set the winner)." },
        h("span", "Result"), refs.conf),
      h("div.fcount", refs.count, ` of ${match.rallies.length}`, refs.reset),
    );
    sync();
  };

  const sync = () => {
    const f = state.get("filters");
    for (const b of refs.seg) {
      b.classList.toggle("on", b.dataset.v === f.winner);
      b.setAttribute("aria-pressed", String(b.dataset.v === f.winner));
    }
    refs.server.value = f.server;
    refs.reason.value = f.endReason;
    refs.conf.value = f.confidence ?? "all";
    if (document.activeElement !== refs.range) refs.range.value = f.minShots;
    refs.out.textContent = f.minShots || "Any";
    refs.count.textContent = match.rallies.filter((r) => rallyPasses(r, f)).length;
    refs.reset.hidden = !filtersActive(f);
  };

  state.on("filters", sync);
  state.on("results", sync);
  state.on("players", build);
  build();
}
