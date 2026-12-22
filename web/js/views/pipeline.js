// Pipeline view: how far the processing of this match got. Per stage the state from
// `pipeline/run.py status --json` (GET /api/status?match=<id>: fresh / stale / missing /
// incomplete, by content fingerprints, else file mtimes), data coverage (players, ball,
// rallies, Astra chunks), the Astra usage totals from the cached answers, calibration quality
// and the fuse report's counts.
// The "Worker" section (views/pipeline-job.js) shows the unattended worker's job and sends it
// retry / run / cancel requests; the stage table itself stays read-only.
import { hAttr, clear } from "./kit/dom.js";
import { workerCard } from "./pipeline-job.js";
import { fmtNum } from "./kit/format.js";
import { section, empty, tile } from "./kit/controls.js";

const STATE_LABEL = { fresh: "done", stale: "stale", missing: "not run", incomplete: "incomplete" };
const KIND_LABEL = { local: "local", astra: "Astra (credits)", needs_astra: "needs Astra" };
const kTok = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : String(n ?? 0));
const ago = (iso) => {
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return "";
  const m = Math.round((Date.now() - t) / 60000);
  return m < 1 ? "just now" : m < 90 ? `${m} min ago` : m < 48 * 60 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
};
const size = (b) => (b == null ? "" : b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : b >= 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} kB`);

export default function pipelineView() {
  let root = null, seq = 0;

  function stagesTable(st) {
    return hAttr("div.pv-table-wrap", hAttr("table.pv-table.pv-pipe-table",
      hAttr("thead", hAttr("tr", hAttr("th", "Stage"), hAttr("th", "Kind"), hAttr("th", "State"), hAttr("th", "Why"), hAttr("th", "Outputs"))),
      hAttr("tbody", st.stages.map((s) => {
        const outs = s.outputs.filter((o) => o.exists);
        const newest = outs.map((o) => o.mtime).sort().at(-1);
        return hAttr("tr", { dataset: { stage: s.name } },
          hAttr("td", hAttr("strong", s.name)),
          hAttr("td.pv-muted", KIND_LABEL[s.kind] ?? s.kind),
          hAttr("td", hAttr(`span.pv-pipe-state.pv-pipe-${s.state}`, STATE_LABEL[s.state] ?? s.state)),
          hAttr("td.pv-pipe-why", s.why),
          hAttr("td.pv-muted", { title: s.outputs.map((o) => `${o.path}${o.exists ? ` (${size(o.bytes)}, ${o.mtime})` : " (missing)"}`).join("\n") },
            outs.length ? `${outs.length}/${s.outputs.length} · ${size(outs.reduce((a, o) => a + (o.bytes ?? 0), 0))}${newest ? ` · ${ago(newest)}` : ""}` : "none"));
      }))));
  }

  function coverageTiles(st) {
    const c = st.coverage ?? {}, v = c.video_s;
    const pct = (x) => (v && x != null ? `${Math.round(100 * x / v)} % of the video` : "");
    const m = c.match;
    return hAttr("div.pv-tiles",
      tile("Video", v ? `${Math.round(v / 60)} min` : "?", st.title ?? st.match),
      tile("Player tracks", c.players ? `${fmtNum(c.players.pct_all4_with_interp_when_on_court, "dec1")} %` : "none",
        c.players ? `all 4 tracked when on court · to ${Math.round(c.players.tracked_to_s / 60)} min` : "players stage not run"),
      tile("Ball track", c.ball ? `${fmtNum(c.ball.windows)} rallies` : "none", c.ball ? `${Math.round(c.ball.seconds)} s · ${fmtNum(c.ball.events)} events` : "needs Astra rally windows"),
      tile("Rallies (local)", c.rallies_local ? fmtNum(c.rallies_local.windows) : "none", c.rallies_local ? `${Math.round(c.rallies_local.seconds)} s in play · ${pct(c.rallies_local.seconds)}` : "rallies_local not run"),
      tile("Astra chunks", c.astra_chunks ? `${c.astra_chunks.answered}/${c.astra_chunks.planned}` : "none", c.astra_chunks ? "answered / planned" : "not planned"),
      tile("Match data", m ? `${fmtNum(m.rallies)} rallies` : "none",
        m ? `${fmtNum(m.shots)} shots · ${fmtNum(m.rallies_with_winner)} winners${m.astra ? "" : " · no Astra"}` : "fuse not run"));
  }

  function astraCard(st) {
    const u = st.astra_usage ?? {};
    const kinds = Object.entries(u.by_kind ?? {}).sort((a, b) => b[1].input_tokens - a[1].input_tokens);
    return hAttr("div.pv-card",
      hAttr("div.pv-tiles",
        tile("Calls", fmtNum(u.calls ?? 0), "cached answers, paid once"),
        tile("Input tokens", kTok(u.input_tokens), `${kTok(u.cached_input_tokens)} of them cached`),
        tile("Output tokens", kTok(u.output_tokens))),
      kinds.length ? hAttr("p.pv-note", "By kind: ", kinds.map(([k, x]) => `${k} ${x.calls} (${kTok(x.input_tokens)} in)`).join(" · ")) : null);
  }

  function calibrationCard(st, id) {
    const c = st.calibration ?? {};
    const link = hAttr("a", { href: `/calibrate.html?match=${encodeURIComponent(id)}` }, "Open the calibration page");
    return hAttr("div.pv-card",
      hAttr("p.pv-note", c.reprojection_error_px != null
        ? `Landmark fit ${c.reprojection_error_px} px RMS, drift over the match ${c.drift_max_px ?? "?"} px, confidence ${c.confidence ?? "?"}.`
        : "Not calibrated yet."),
      c.reuse ? hAttr("p.pv-note", `Same-camera check: ${c.reuse}`) : null,
      hAttr("p.pv-note", c.guides ? "Guide lines exist" : "No guide lines", c.points ? (c.points_status === "proposed" ? " · AI proposal, not confirmed" : " · clicked landmarks saved") : "", " · ", link));
  }

  async function render(ctx) {
    const my = ++seq;
    const id = ctx.state?.get?.("matchId") ?? ctx.match.id;
    clear(root).append(hAttr("p.pv-note", "Reading the pipeline state…"));
    let st, worker;
    try {
      // A match without data/<id>/match_config.json (synthetic or hand-made data) has no pipeline
      // to report on: say so instead of asking /api/status for it (that answers 404).
      const list = await fetch("/api/matches", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null), () => null);
      if (my !== seq || !root) return;
      if (list?.find?.((m) => m.id === id)?.pipeline === false) {
        clear(root).append(empty(`No pipeline for this match: data/${id}/ has no match_config.json (synthetic or hand-made data).`));
        return;
      }
      const workerP = workerCard(id, () => render(ctx));
      const r = await fetch(`/api/status?match=${encodeURIComponent(id)}`, { cache: "no-store" });
      if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
      st = await r.json();
      worker = await workerP;
    } catch (err) {
      if (my === seq && root) clear(root).append(empty(`Pipeline state unavailable (${err.message}). It needs the dev server (node src/server.js) and python3.`));
      return;
    }
    if (my !== seq || !root) return;
    const refresh = hAttr("button.pv-btn", { type: "button" }, "Refresh");
    refresh.addEventListener("click", () => render(ctx));
    const pending = st.stages.filter((s) => s.state !== "fresh");
    const fr = st.fuse_report?.counts ?? [];
    clear(root).append(
      section("Worker", worker),
      section("Pipeline",
        hAttr("div.pv-pipe-head", hAttr("p.pv-note", `State of every stage for ${st.match}, from file times (${ago(st.generated)}). `,
          pending.length ? `${pending.length} stage${pending.length === 1 ? "" : "s"} not done.` : "Everything is up to date."), refresh),
        stagesTable(st),
        hAttr("p.pv-note", "Run what is missing: ", hAttr("code", `python3 pipeline/run.py all --match ${st.match}`),
          " (asks before spending Astra credits; ", hAttr("code", "--no-astra"), " skips them).")),
      section("Coverage", coverageTiles(st)),
      section("Astra usage", astraCard(st)),
      section("Calibration", calibrationCard(st, st.match)),
      fr.length ? section("Fuse report", hAttr("div.pv-card", hAttr("ul.pv-pipe-report", fr.map((x) => hAttr("li", x))),
        hAttr("p.pv-note", `Full report: ${st.fuse_report.path}`))) : null);
  }

  return {
    id: "pipeline", title: "Pipeline",
    mount(el, ctx) { root = hAttr("div.pv-view.pv-pipeline"); el.append(root); render(ctx); },
    unmount() { seq++; root?.remove(); root = null; },
  };
}
