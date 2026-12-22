// The match facts step: a form (warm-up end, match start and end, best of, final set, played to the end,
// result, practice after) next to the match video, with "use current video time" buttons. The form
// becomes match_config `phases` (docs/SCHEMA.md §3.3); the server validates them again, writes them and
// sends `confirm facts` (PUT /api/jobs/<m>/facts).
import { h, fmtTime } from "../ui/dom.js";
import { saveFacts } from "../jobs/api.js";
import { teamsText } from "../jobs/status.js";

/** "1:02:03" / "62:03" / "3723" / "3723.5" -> seconds; "" -> null; anything else -> NaN. */
export function parseTime(text) {
  const s = String(text ?? "").trim();
  if (!s) return null;
  if (!/^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(s)) return NaN;
  return s.split(":").reduce((acc, part) => acc * 60 + Number(part), 0);
}

/** Seconds -> the form's text ("1:02:03.4"). */
export const showTime = (t) => (t == null ? "" : fmtTime(t, Math.abs(t % 1) >= 0.05));

/**
 * Form values -> {phases} or {error}. v: {warmupEnd, matchStart, matchEnd (seconds or null), bestOf,
 * finalSet, complete, winner ("" | "A" | "B"), setsA, setsB (numbers or null), practiceAfter, note}.
 */
export function formToPhases(v, duration) {
  const { warmupEnd, matchStart, matchEnd } = v;
  for (const [k, t] of Object.entries({ "Warm-up end": warmupEnd, "Match start": matchStart, "Match end": matchEnd })) {
    if (Number.isNaN(t)) return { error: `${k}: write a time like 9:30 or 1:02:03` };
    if (t != null && (t < 0 || (duration && t > duration + 1))) return { error: `${k} is outside the video (0 to ${fmtTime(duration)})` };
  }
  if (matchStart == null || matchEnd == null) return { error: "Match start and match end are needed" };
  if (!(matchStart < matchEnd)) return { error: "The match must end after it starts" };
  if (warmupEnd != null && warmupEnd > matchStart) return { error: "The warm-up must end before the match starts" };
  const bestOf = Number(v.bestOf) || 3;
  const match = { kind: "match", t0: matchStart, t1: matchEnd, format: { best_of: bestOf, final_set: v.finalSet || "set" }, complete: Boolean(v.complete) };
  if (v.note?.trim()) match.note = v.note.trim();
  const need = Math.floor(bestOf / 2) + 1;
  if (v.winner || v.setsA != null || v.setsB != null) {
    const result = {};
    if (v.winner) result.winner_team = v.winner;
    if (v.setsA != null || v.setsB != null) {
      const s = [v.setsA ?? 0, v.setsB ?? 0];
      if (Math.max(...s) !== need || Math.min(...s) >= need) return { error: `Sets won: in a best of ${bestOf} the winner has ${need}, the loser fewer` };
      const w = s[0] > s[1] ? "A" : "B";
      if (v.winner && v.winner !== w) return { error: "The sets won do not agree with the winner" };
      result.winner_team = w;
      result.sets_won = s;
    }
    result.source = "the players (web wizard)";
    match.result = result;
  }
  const phases = [];
  if (warmupEnd != null && warmupEnd > 0) phases.push({ kind: "warmup", t0: 0, t1: warmupEnd });
  phases.push(match);
  if (v.practiceAfter && duration && matchEnd < duration - 1) phases.push({ kind: "practice", t0: matchEnd, t1: duration });
  return { phases };
}

/** match_config phases -> form values (for an edit); null phases -> defaults. */
export function phasesToForm(phases) {
  const ph = phases ?? [];
  const m = ph.find((p) => p.kind === "match");
  const w = ph.find((p) => p.kind === "warmup" && (!m || p.t1 <= m.t0 + 1e-6));
  const r = m?.result ?? m?.result_given ?? {};
  return {
    warmupEnd: w ? w.t1 : null, matchStart: m?.t0 ?? null, matchEnd: m?.t1 ?? null,
    bestOf: m?.format?.best_of ?? 3, finalSet: m?.format?.final_set ?? "set", complete: m ? m.complete !== false : true,
    winner: r.winner_team ?? "", setsA: r.sets_won?.[0] ?? null, setsB: r.sets_won?.[1] ?? null,
    practiceAfter: ph.some((p) => p.kind === "practice" && m && p.t0 >= m.t1 - 1e-6), note: m?.note ?? "",
  };
}

const select = (name, options, value) => h("select", { name }, options.map(([v, label]) => h("option", { value: v, selected: String(v) === String(value) }, label)));

/**
 * The facts step into `el`. st: GET /api/jobs/<m>; names: {P1: "Scott", ...}; onSaved(): refresh.
 */
export function renderFacts(el, st, { names = {}, onSaved = () => {} } = {}) {
  const duration = st.config?.duration ?? null;
  const init = phasesToForm(st.config?.phases);
  const video = st.config?.proxy ? h("video.wz-video", { src: st.config.proxy, controls: true, preload: "metadata", playsinline: true }) : null;
  const teams = teamsText(st.lineup, names);
  const timeField = (key, label, hint) => {
    const input = h("input.wz-time", { name: key, inputmode: "decimal", placeholder: "m:ss", value: showTime(init[key]), autocomplete: "off" });
    const now = video ? h("button.wz-btn.wz-small", { type: "button", title: "Use the video's current time", on: { click: () => { input.value = showTime(Math.round(video.currentTime * 10) / 10); } } }, "Use video time") : null;
    const go = video ? h("button.wz-btn.wz-small.wz-ghost", { type: "button", title: "Show this time in the video", on: { click: () => { const t = parseTime(input.value); if (Number.isFinite(t)) video.currentTime = t; } } }, "Show") : null;
    return h("label.wz-field", h("span.wz-label", label), h("span.wz-row", input, now, go), hint ? h("span.wz-hint", hint) : null);
  };
  const num = (name, value) => select(name, [["", "?"], [0, "0"], [1, "1"], [2, "2"], [3, "3"]], value ?? "");
  const form = h("form.wz-form",
    timeField("warmupEnd", "Warm-up ends", "Leave empty when there was no warm-up."),
    timeField("matchStart", "Match starts", "The first serve that counts."),
    timeField("matchEnd", "Match ends", "Just after the last point."),
    h("div.wz-grid",
      h("label.wz-field", h("span.wz-label", "Best of"), select("bestOf", [[1, "1 set"], [3, "3 sets"], [5, "5 sets"]], init.bestOf)),
      h("label.wz-field", h("span.wz-label", "Final set"), select("finalSet", [["set", "A normal set"], ["super_tiebreak", "Super tie-break"]], init.finalSet))),
    h("label.wz-check", h("input", { type: "checkbox", name: "complete", checked: init.complete }), "Played to the end (the last set was finished)"),
    h("fieldset.wz-fieldset", h("legend", "Result (if you know it)"),
      h("label.wz-field", h("span.wz-label", "Winner"), select("winner", [["", "Not given"], ["A", `Team A (${teams.A})`], ["B", `Team B (${teams.B})`]], init.winner)),
      h("div.wz-grid",
        h("label.wz-field", h("span.wz-label", "Sets won by A"), num("setsA", init.setsA)),
        h("label.wz-field", h("span.wz-label", "Sets won by B"), num("setsB", init.setsB))),
      h("p.wz-hint", teams.hint)),
    h("label.wz-check", h("input", { type: "checkbox", name: "practiceAfter", checked: init.practiceAfter }), "They kept playing after the match without scoring (practice until the end of the video)"),
    h("label.wz-field", h("span.wz-label", "Note (optional)"), h("textarea", { name: "note", rows: 2, maxlength: 1000 }, init.note)));
  const msg = h("p.wz-msg", { role: "status" });
  const save = h("button.wz-btn.wz-primary", { type: "submit" }, "Save and confirm the facts");
  form.append(msg, save);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    const n = (k) => (fd.get(k) === "" ? null : Number(fd.get(k)));
    const r = formToPhases({ warmupEnd: parseTime(fd.get("warmupEnd")), matchStart: parseTime(fd.get("matchStart")), matchEnd: parseTime(fd.get("matchEnd")),
      bestOf: fd.get("bestOf"), finalSet: fd.get("finalSet"), complete: fd.get("complete") === "on", winner: fd.get("winner"),
      setsA: n("setsA"), setsB: n("setsB"), practiceAfter: fd.get("practiceAfter") === "on", note: fd.get("note") }, duration);
    if (r.error) { msg.textContent = r.error; msg.className = "wz-msg wz-error"; return; }
    save.disabled = true; msg.textContent = "Saving…"; msg.className = "wz-msg";
    try {
      const res = await saveFacts(st.match, r.phases);
      msg.textContent = res?.deferred ? "Saved. The worker is waiting for something else now: confirm them here once it asks for the facts." : "Saved and confirmed.";
      onSaved();
    } catch (err) {
      msg.textContent = `Not saved: ${err.message}`; msg.className = "wz-msg wz-error";
    } finally { save.disabled = false; }
  });
  el.replaceChildren(h("div.wz-facts", video ? h("div.wz-video-wrap", video, h("p.wz-hint", "Find each moment in the video, then press its \"Use video time\".")) : h("p.wz-hint", "The video is not prepared yet: you can still type the times."), form));
}
