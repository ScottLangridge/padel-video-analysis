// The header's match switcher: every match from /api/matches (src/api/matches.js). A ready match opens in
// the app; a match still being processed (no match.json yet) opens its Add match wizard. "+ Add match"
// opens the wizard's upload step.
import { h } from "./dom.js";
import { buildUrl } from "./urlstate.js";
import { STATE_TEXT, wizardUrl } from "../jobs/status.js";

/** The option text of a match: its title, plus the job state while it is being processed. */
export function matchLabel(m) {
  const title = m.title ?? m.id;
  if (m.ready !== false) return title;
  return `${title} (${m.job ? (m.job.state === "needs_you" ? "needs you" : (STATE_TEXT[m.job.state] ?? m.job.state).toLowerCase()) : "processing"})`;
}

/** Where choosing a match goes: the app for a ready match, else the wizard. */
export const switchTarget = (m, href) => (m.ready === false ? wizardUrl(m.id) : buildUrl(href, { match: m.id, t: null, rally: null, playlist: null }));

/** The first match the app can open. */
export const firstReady = (matches) => matches.find((m) => m.ready !== false) ?? null;

/** [select, "+ Add match" link] for the header. */
export function matchSwitcher(matches, currentId) {
  const ready = matches.filter((m) => m.ready !== false), busy = matches.filter((m) => m.ready === false);
  const opt = (m) => h("option", { value: m.id, selected: m.id === currentId }, matchLabel(m));
  const select = h("select.match-picker", {
    "aria-label": "Match",
    on: { change: (e) => { const m = matches.find((x) => x.id === e.target.value); if (m) location.href = switchTarget(m, location.href); } },
  }, busy.length ? [h("optgroup", { label: "Being added" }, busy.map(opt)), h("optgroup", { label: "Matches" }, ready.map(opt))] : ready.map(opt));
  const add = h("a.add-match", { href: "/wizard.html", title: "Upload a new match video" }, "+ Add match");
  return [select, add];
}
