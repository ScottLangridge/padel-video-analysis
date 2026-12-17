// Review queue view: hand-check the points that matter, one key per answer.
//
// Pick a queue (points a player lost, their errors, unsure winners, every rally, the rallies
// the pipeline flagged). Each item loops its clip (the last 6 s + 1.5 s, or the whole rally)
// next to what the data says. A key answers (1 / 2 won by A / B; E / F / W unforced error,
// forced error, winner by the last hitter; X not a point; U skip; H then 1-4 the last hitter);
// the answer is saved to overrides.json at once (ui/results.js writeRallyFields) and the next
// clip starts from the preloaded second video (review-deck.js). Z undoes, ← / → move.
// Logic: review-data.js (pure). The queue and its position live in localStorage.
import { hAttr, clear } from "./kit/dom.js";
import { fmtTime } from "./kit/format.js";
import { playerName, playerColour, teamColour } from "./kit/labels.js";
import {
  QUEUES, buildQueue, clipFor, answerFields, changedFields, progress, nextOpen, inconsistency,
  pipelineFlags, teamOf, loadSession, saveSession, restoreQueue, sessionId,
} from "./review-data.js";
import { writeRallyFields, undoRallyFields } from "../ui/results.js";
import { winnerConfidence, winnerCandidates, confText, isVerified, endReasonLabel, scoreSure } from "../confidence.js";
import { rallyTeamLabel } from "../analyses/lineups.js";
import { scoreLine } from "../ui/scoreboard.js";
import { isTyping } from "../ui/dom.js";
import { helpOpen } from "../ui/help.js";
import { isPoint } from "../model.js";
import { ClipDeck } from "./review-deck.js";

if (typeof document !== "undefined" && !document.querySelector("link[data-pv-review]")) {
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("../../css/review.css", import.meta.url).href;
  link.dataset.pvReview = "";
  document.head.append(link);
}

const FIELD_LABELS = { winner_team: "winner", end_reason: "end reason", last_hitter: "last hitter", not_a_point: "not a point" };

/** The proxy URL and offset the Viewer uses (same ?video / ?video_offset dev aids as app.js). */
function videoSource(match) {
  const q = new URLSearchParams(globalThis.location?.search ?? "");
  const proxy = match.video?.proxy?.path ?? null;
  return { url: q.get("video") ?? (proxy ? `/${proxy}` : null), offset: Number(q.get("video_offset")) || 0 };
}

export default function reviewView() {
  let root = null, deck = null, ctx = null, offs = [];
  let session = null;          // localStorage state (review-data.js loadSession)
  let q = null;                // { ids, why, pos, skipped }
  let hMode = false;           // H pressed: waiting for 1-4
  let undoStack = [];          // [{ id, before, pos }]
  let status = null;           // { text, kind }
  const ui = {};

  const match = () => ctx.match;
  const rallyAt = (i) => match().index.rallies.get(q?.ids[i]);
  const current = () => rallyAt(q?.pos ?? 0);
  const kindDef = () => QUEUES.find((x) => x.id === session.kind) ?? QUEUES[0];

  // ------------------------------------------------------------------ session

  function persist() {
    if (!q) return;
    session.sessions[sessionId(session.kind, session.player)] = {
      ids: q.ids, pos: q.pos, at: q.ids[q.pos] ?? null, skipped: [...q.skipped],
    };
    saveSession(match().id, session);
  }

  function openQueue(kind, player = session.player, { fresh = false } = {}) {
    session.kind = kind;
    session.player = player;
    if (fresh) delete session.sessions[sessionId(kind, player)];
    q = kindDef().needsPlayer && !player ? { ids: [], why: new Map(), pos: 0, skipped: new Set() }
      : restoreQueue(match(), session, kind, player);
    undoStack = [];
    hMode = false;
    status = null;
    persist();
    renderHead();
    go(q.pos, { force: true });
  }

  // ------------------------------------------------------------------ navigation

  function go(i, { force = false } = {}) {
    if (!q) return;
    if (!q.ids.length) { deck?.clear(); renderItem(); return; }
    const pos = Math.max(0, Math.min(q.ids.length - 1, i));
    const moved = pos !== q.pos;
    q.pos = pos;
    hMode = false;
    persist();
    if (moved || force) playCurrent();
    renderItem();
  }

  /** The item an answer moves to: the next one not checked or skipped yet (wrapping), or -1. */
  const nextOpenPos = () => (q.ids.length ? nextOpen(match(), q.ids, (q.pos + 1) % q.ids.length, q.skipped) : -1);

  function playCurrent() {
    const r = current();
    if (!r || !deck) return;
    // Preload where an answer will go (the next open item), else the next item.
    const n = nextOpenPos();
    const nextR = rallyAt(n >= 0 && n !== q.pos ? n : q.pos + 1);
    deck.show(clipFor(match(), r, { whole: session.whole }), nextR ? clipFor(match(), nextR, { whole: session.whole }) : null);
  }

  /** After an answer: the next item that is not checked or skipped yet; when none is left, done. */
  function advance() {
    const n = nextOpenPos();
    if (n >= 0 && n !== q.pos) go(n);
    else renderItem({ finished: true });
  }

  // ------------------------------------------------------------------ answers

  function answer(key, arg = null) {
    const r = current();
    if (!r) return;
    const a = answerFields(match(), r, key, arg);
    if (a.error) { setStatus(a.error, "warn"); return; }
    if (key === "skip") {
      q.skipped.add(r.id);
      setStatus(`Rally ${r.index}: skipped`);
      persist();
      advance();
      return;
    }
    q.skipped.delete(r.id);
    const { before, saved } = writeRallyFields(match(), ctx.state, r, a.set, a.remove);
    undoStack.push({ id: r.id, before, pos: q.pos });
    if (undoStack.length > 200) undoStack.shift();
    const changed = changedFields(match(), r);
    setStatus(`Rally ${r.index}: ${describe(r)}${changed.length ? ` (changed: ${changed.map((f) => FIELD_LABELS[f] ?? f).join(", ")})` : ""} · Z to undo`);
    saved.then((res) => {
      if (res?.saved !== "server") setStatus(`Rally ${r.index}: saved in this browser only (${res?.why ?? "?"})`, "warn");
    }).catch((e) => setStatus(`Rally ${r.index}: not saved (${e.message})`, "warn"));
    persist();
    if (a.advance) advance(); else renderItem();
  }

  function undo() {
    const u = undoStack.pop();
    if (!u) { setStatus("Nothing to undo"); return; }
    const r = match().index.rallies.get(u.id);
    if (!r) return;
    undoRallyFields(match(), ctx.state, r, u.before)
      .then((res) => { if (res?.saved !== "server") setStatus(`Undo saved in this browser only (${res?.why ?? "?"})`, "warn"); })
      .catch(() => {});
    setStatus(`Rally ${r.index}: undone, ${describe(r)}`);
    go(q.ids.indexOf(u.id) >= 0 ? q.ids.indexOf(u.id) : u.pos, { force: true });
  }

  function describe(r) {
    if (r.not_a_point === true) return "not a point";
    if (!r.winner_team) return r.end_reason === "let" ? "let" : "result unknown";
    const how = r.end_reason === "winner" ? "winner" : r.error_type ? `${r.error_type} error` : endReasonLabel(r.end_reason).toLowerCase();
    return `${rallyTeamLabel(match(), r, r.winner_team)} won (${how}${r.last_hitter ? `, ${playerName(match(), r.last_hitter)}` : ""})`;
  }

  function setStatus(text, kind = "info") {
    status = { text, kind };
    if (ui.status) { ui.status.textContent = text; ui.status.dataset.kind = kind; }
  }

  // ------------------------------------------------------------------ keys

  function onKey(e) {
    if (!root || e.ctrlKey || e.metaKey || e.altKey || isTyping(e.target) || helpOpen()) return;
    const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    const answerKey = ["1", "2", "3", "4", "e", "f", "w", "x", "u"].includes(k);
    if (e.repeat && answerKey) { e.preventDefault(); return; }   // a held key must not answer the next clip too
    let fn = null;
    if (hMode && /^[1-4]$/.test(k)) {
      const p = match().players[Number(k) - 1];
      fn = () => { hMode = false; answer("hitter", p?.id); };
    } else if (hMode && k === "Escape") fn = () => { hMode = false; renderItem(); };
    else {
      fn = {
        1: () => answer("A"), 2: () => answer("B"),
        e: () => answer("unforced"), f: () => answer("forced"), w: () => answer("winner"),
        x: () => answer("not_point"), u: () => answer("skip"),
        h: () => { hMode = !hMode; renderItem(); },
        z: () => undo(),
        ArrowLeft: () => go(q.pos - 1), ArrowRight: () => go(q.pos + 1),
        " ": () => { deck?.toggle(); renderTransport(); }, k: () => { deck?.toggle(); renderTransport(); },
        r: () => toggleWhole(),
        s: () => { deck?.setRate(deck.rate === 1 ? 0.5 : 1); renderTransport(); },
        ",": () => deck?.seekBy(-2), ".": () => deck?.seekBy(2),
      }[k] ?? null;
    }
    if (!fn) return;
    e.preventDefault();
    if (document.activeElement?.tagName === "BUTTON") document.activeElement.blur();
    fn();
  }

  function toggleWhole() {
    session.whole = !session.whole;
    persist();
    const r = current();
    if (r && deck) {
      const n = nextOpenPos();
      const nextR = rallyAt(n >= 0 && n !== q.pos ? n : q.pos + 1);
      deck.reclip(clipFor(match(), r, { whole: session.whole }), nextR ? clipFor(match(), nextR, { whole: session.whole }) : null);
    }
    renderHead();
  }

  // ------------------------------------------------------------------ rendering

  function build(el) {
    root = hAttr("div.pv-view.rv");
    ui.head = hAttr("div.rv-head");
    ui.progress = hAttr("div.rv-progress");
    ui.stage = hAttr("div.rv-stage");
    ui.noVideo = hAttr("div.rv-novideo", { hidden: true });
    ui.stage.append(ui.noVideo);
    ui.chip = hAttr("div.rv-chip");
    ui.stage.append(ui.chip);
    ui.scrub = hAttr("div.rv-scrub", { title: "Click to seek in the clip" }, ui.scrubFill = hAttr("div.rv-scrub-fill"), ui.scrubEnd = hAttr("div.rv-scrub-end"));
    ui.scrub.addEventListener("click", (e) => {
      const b = ui.scrub.getBoundingClientRect();
      deck?.seekFraction((e.clientX - b.left) / b.width);
    });
    ui.transport = hAttr("div.rv-transport");
    ui.card = hAttr("aside.rv-card");
    ui.keys = hAttr("div.rv-keys");
    ui.status = hAttr("div.rv-status", { role: "status", "aria-live": "polite" });
    ui.strip = hAttr("div.rv-strip", { role: "list", "aria-label": "Queue" });
    root.append(ui.head, ui.progress,
      hAttr("div.rv-main",
        hAttr("div.rv-player", ui.stage, ui.scrub, ui.transport),
        hAttr("div.rv-side", ui.card, ui.keys)),
      ui.status, ui.strip);
    el.append(root);
  }

  function renderHead() {
    const m = match();
    clear(ui.head);
    const qs = hAttr("div.rv-queues", { role: "group", "aria-label": "Queue" },
      QUEUES.map((x) => hAttr(`button.pv-chip${x.id === session.kind ? ".on" : ""}`, {
        type: "button", "aria-pressed": x.id === session.kind,
        on: { click: () => openQueue(x.id) } }, x.label)));
    ui.head.append(qs);
    if (kindDef().needsPlayer) {
      ui.head.append(hAttr("div.rv-players", { role: "group", "aria-label": "Player" },
        hAttr("span.pv-chips-label", "Player"),
        m.players.map((p) => hAttr(`button.pv-chip${p.id === session.player ? ".on" : ""}`, {
          type: "button", "aria-pressed": p.id === session.player, on: { click: () => openQueue(session.kind, p.id) } },
          hAttr("i.pv-dot", { style: { background: playerColour(m, p.id) } }), playerName(m, p.id)))));
    }
    ui.head.append(hAttr("div.rv-opts",
      hAttr("label.rv-toggle", hAttr("input", { type: "checkbox", checked: session.whole || null, on: { change: toggleWhole } }), "Whole rally ", hAttr("kbd", "R")),
      hAttr("button.pv-chip", { type: "button", title: "Build this queue again from the current data (forgets skips and position)",
        on: { click: () => openQueue(session.kind, session.player, { fresh: true }) } }, "Rebuild")));
  }

  function renderProgress() {
    clear(ui.progress);
    if (!q?.ids.length) return;
    const p = progress(match(), q.ids, q.skipped);
    const pct = (n) => `${(100 * n / p.total).toFixed(2)}%`;
    ui.progress.append(
      hAttr("div.rv-bar", { role: "progressbar", "aria-valuemin": 0, "aria-valuemax": p.total, "aria-valuenow": p.done,
        "aria-label": "Checked" },
        hAttr("div.rv-bar-ok", { style: { width: pct(p.verified - p.changed) } }),
        hAttr("div.rv-bar-changed", { style: { width: pct(p.changed) } }),
        hAttr("div.rv-bar-skip", { style: { width: pct(p.skipped) } })),
      hAttr("div.rv-counts",
        hAttr("span", hAttr("b", `${q.pos + 1}`), ` of ${p.total}`),
        hAttr("span.rv-c-ok", hAttr("b", p.verified), " checked"),
        hAttr("span.rv-c-changed", hAttr("b", p.changed), " changed vs the pipeline"),
        p.skipped ? hAttr("span.rv-c-skip", hAttr("b", p.skipped), " skipped") : null));
  }

  function renderStrip() {
    clear(ui.strip);
    if (!q?.ids.length) return;
    const m = match();
    q.ids.forEach((id, i) => {
      const r = m.index.rallies.get(id);
      const v = isVerified(r), ch = v && changedFields(m, r).length;
      const cls = `${v ? (ch ? ".changed" : ".ok") : q.skipped.has(id) ? ".skip" : ""}${i === q.pos ? ".cur" : ""}`;
      ui.strip.append(hAttr(`button.rv-cell${cls}`, { type: "button", role: "listitem",
        title: `Rally ${r?.index ?? id}${v ? ch ? ": checked, changed" : ": checked" : q.skipped.has(id) ? ": skipped" : ""}`,
        "aria-label": `Rally ${r?.index ?? id}`, on: { click: () => go(i) } }));
    });
  }

  function renderTransport() {
    clear(ui.transport);
    if (!deck) return;
    ui.transport.append(
      hAttr("button.rv-tbtn", { type: "button", title: "Play / pause (Space)", on: { click: () => { deck.toggle(); renderTransport(); } } }, deck.paused ? "▶" : "❚❚"),
      hAttr("button.rv-tbtn", { type: "button", title: "Replay the clip", on: { click: () => playCurrent() } }, "↺"),
      hAttr("button.rv-tbtn", { type: "button", title: "Slow motion (S)", "aria-pressed": deck.rate !== 1,
        on: { click: () => { deck.setRate(deck.rate === 1 ? 0.5 : 1); renderTransport(); } } }, deck.rate === 1 ? "1×" : "½×"),
      ui.clock = hAttr("span.rv-clock"),
      hAttr("span.rv-loop", "loops"));
  }

  function onFrame(t, clip) {
    if (!ui.scrubFill) return;
    const f = Math.max(0, Math.min(1, (t - clip.t0) / (clip.t1 - clip.t0)));
    ui.scrubFill.style.width = `${(f * 100).toFixed(2)}%`;
    const r = match().index.rallies.get(clip.rally_id);
    if (r) ui.scrubEnd.style.left = `${(100 * Math.max(0, Math.min(1, (r.end_t - clip.t0) / (clip.t1 - clip.t0)))).toFixed(2)}%`;
    if (ui.clock) ui.clock.textContent = `${fmtTime(t)}${r && t > r.end_t ? " · after the rally end" : ""}`;
  }

  function row(label, ...value) { return [hAttr("dt", label), hAttr("dd", ...value)]; }

  function renderItem({ finished = false } = {}) {
    if (!root) return;
    renderProgress();
    renderStrip();
    clear(ui.card); clear(ui.keys);
    if (status) setStatus(status.text, status.kind);
    const m = match();
    if (!q?.ids.length) {
      ui.chip.textContent = "";
      ui.card.append(hAttr("div.rv-empty", kindDef().needsPlayer && !session.player ? "Pick a player above."
        : "Nothing in this queue."));
      return;
    }
    const r = current();
    if (!r) return;
    const p = progress(m, q.ids, q.skipped);
    if (finished || p.done === p.total) {
      ui.card.append(hAttr("div.rv-done", hAttr("b", "Queue done. "), `${p.verified} checked, ${p.changed} changed${p.skipped ? `, ${p.skipped} skipped` : ""}.`,
        p.skipped ? hAttr("button.pv-chip", { type: "button", on: { click: () => { q.skipped.clear(); persist(); const i = nextOpen(m, q.ids, 0); go(i >= 0 ? i : 0, { force: true }); } } }, "Review the skipped") : null));
    }
    ui.chip.textContent = `Rally ${r.index}`;

    const verified = isVerified(r);
    const changed = changedFields(m, r);
    const c = winnerConfidence(r);
    const team = (t) => hAttr("span.rv-team", { style: { "--c": teamColour(t) } }, rallyTeamLabel(m, r, t));
    const winner = r.not_a_point === true ? hAttr("span.rv-nap", "Not a point")
      : r.winner_team ? team(r.winner_team)
      : hAttr("span.pv-muted", r.end_reason === "let" ? "Let (no point)" : "Unknown");
    const why = [...(q.why.get(r.id) ?? []), ...(session.kind === "flagged" ? [] : pipelineFlags(r, m.pipelineResults?.get(r.id)).map((f) => f.label))];
    const odd = inconsistency(m, r);
    const cands = winnerCandidates(r);
    const nonPoint = !isPoint(r) && r.not_a_point !== true;

    ui.card.append(...[
      hAttr("div.rv-card-head",
        hAttr("b", `Rally ${r.index}`), hAttr("span.pv-muted", fmtTime(r.start_t)),
        r.score_before ? hAttr(`span.rv-score${scoreSure(r) ? "" : ".unsure"}`, scoreLine(r.score_before)) : null,
        verified ? hAttr("span.rv-badge.ok", { title: "You checked this rally" }, "✓ verified") : null,
        changed.length ? hAttr("span.rv-badge.changed", { title: `Changed vs the pipeline: ${changed.join(", ")}` }, "changed") : null,
        q.skipped.has(r.id) ? hAttr("span.rv-badge.skip", "skipped") : null),
      hAttr("dl.rv-data",
        row("Winner", winner, r.winner_team && !verified ? hAttr("span.rv-conf", { title: "Winner confidence" }, confText(c)) : null),
        row("Ended", r.end_reason && r.end_reason !== "unknown" ? endReasonLabel(r.end_reason) : hAttr("span.pv-muted", "unknown"),
          r.error_type ? hAttr("span.rv-etype", ` · ${r.error_type}`) : null),
        row("Last hitter", r.last_hitter ? hAttr("span.pv-ptag", hAttr("i.pv-dot", { style: { background: playerColour(m, r.last_hitter) } }), playerName(m, r.last_hitter))
          : hAttr("span.pv-muted", "unknown")),
        row("Served by", r.server ? playerName(m, r.server) : hAttr("span.pv-muted", "?")),
        row("Shots", String(r.rally_length ?? r.n_shots ?? "?"))),
      odd ? hAttr("div.rv-warn", `⚠ The data says ${odd}.`) : null,
      nonPoint ? hAttr("div.rv-warn", "The pipeline does not count this rally as a point.") : null,
      why.length ? hAttr("ul.rv-why", why.map((w) => hAttr("li", w))) : null,
      !verified && cands.length ? hAttr("div.rv-cands", hAttr("span.pv-muted", "Methods: "),
        cands.map((x) => hAttr("span.rv-cand", { style: { "--c": teamColour(x.team) } }, `${x.label} → ${x.team}`))) : null,
    ].filter(Boolean));

    renderKeys(r);
  }

  function key(k, label, fn, { cls = "", sub = null, title = null } = {}) {
    return hAttr(`button.rv-key${cls}`, { type: "button", title, on: { click: fn } }, hAttr("kbd", k), hAttr("span", label), sub ? hAttr("small", sub) : null);
  }

  function renderKeys(r) {
    const m = match();
    const lh = r.last_hitter ? playerName(m, r.last_hitter) : "last hitter?";
    const lhTeam = teamOf(m, r, r.last_hitter);
    if (hMode) {
      ui.keys.append(hAttr("div.rv-keys-title", "Who hit the last ball?"),
        hAttr("div.rv-keyrow", m.players.slice(0, 4).map((p, i) => key(String(i + 1), playerName(m, p.id),
          () => { hMode = false; answer("hitter", p.id); }, { cls: p.id === r.last_hitter ? ".on" : "" }))),
        hAttr("div.rv-hint", "Esc cancels"));
      return;
    }
    ui.keys.append(
      hAttr("div.rv-keys-title", "Who won the point?"),
      hAttr("div.rv-keyrow",
        key("1", rallyTeamLabel(m, r, "A"), () => answer("A"), { cls: `.team-a${r.winner_team === "A" && r.not_a_point !== true ? ".on" : ""}` }),
        key("2", rallyTeamLabel(m, r, "B"), () => answer("B"), { cls: `.team-b${r.winner_team === "B" && r.not_a_point !== true ? ".on" : ""}` })),
      hAttr("div.rv-keys-title", "How did it end? ", hAttr("span.pv-muted", `(last hitter: ${lh})`)),
      hAttr("div.rv-keyrow",
        key("E", "Unforced error", () => answer("unforced"), { sub: lhTeam ? `${lh}` : null, cls: r.error_type === "unforced" ? ".on" : "" }),
        key("F", "Forced error", () => answer("forced"), { sub: lhTeam ? `${lh}` : null, cls: r.error_type === "forced" ? ".on" : "" }),
        key("W", "Winner", () => answer("winner"), { sub: lhTeam ? `${lh}` : null, cls: r.end_reason === "winner" && r.verified ? ".on" : "" })),
      hAttr("div.rv-keyrow",
        key("H", "Change last hitter", () => { hMode = true; renderItem(); }),
        key("X", "Not a point", () => answer("not_point"), { cls: r.not_a_point === true ? ".on" : "" }),
        key("U", "Unsure / skip", () => answer("skip"))),
      hAttr("div.rv-nav",
        key("←", "Previous", () => go(q.pos - 1)), key("→", "Next", () => go(q.pos + 1)), key("Z", "Undo", () => undo()),
        hAttr("span.rv-hint", "Space play · S slow · , . ±2 s")));
  }

  return {
    id: "review", title: "Review",
    mount(el, c) {
      ctx = c;
      session = loadSession(match().id);
      build(el);
      const src = videoSource(match());
      const proxy = match().video?.proxy ?? match().video?.source;
      deck = new ClipDeck(ui.stage, {
        url: src.url, offset: src.offset, duration: match().video.source.duration, fps: proxy?.fps ?? 25,
        muted: !!ctx.state?.get?.("muted"), onFrame,
        onSource: (s) => {
          ui.noVideo.hidden = s.hasVideo;
          ui.noVideo.textContent = s.hasVideo ? "" : "No video: the clip times still run (simulated clock).";
        },
      });
      renderTransport();
      openQueue(session.kind, session.player);
      window.addEventListener("keydown", onKey);
      offs.push(() => window.removeEventListener("keydown", onKey));
      for (const [evt, fn] of [["players", () => { renderHead(); renderItem(); }], ["results", () => renderItem()]]) {
        const off = ctx.state?.on?.(evt, () => { if (root) fn(); });
        if (typeof off === "function") offs.push(off);
      }
      const offM = ctx.state?.on?.("muted", (v) => deck?.setMuted(!!v));
      if (typeof offM === "function") offs.push(offM);
    },
    unmount() {
      offs.forEach((f) => f()); offs = [];
      deck?.destroy(); deck = null;
      root?.remove(); root = null;
      for (const k of Object.keys(ui)) delete ui[k];
    },
  };
}
