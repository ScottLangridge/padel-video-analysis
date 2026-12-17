// Prewarm: run the analyses in idle time after the match loads, one small task per idle
// callback, so a stats tab opened later finds its results memoised (analyses/index.js run).
// Order: what Insights needs, then the Stats table (each line-up slice), then the rest.
import { analyses, run } from "./index.js";
import { DEPENDS } from "./comparison.js";
import { teamColumns } from "./lineups.js";
import { rules } from "../insights/rules/index.js";
import { report } from "../insights/engine.js";

/** The task list: [() => void], cheapest-to-skip last. */
export function prewarmTasks(match) {
  const tasks = [], seen = new Set();
  const add = (m, id) => { const k = `${m === match ? "" : m.lineup?.key}|${id}`; if (!seen.has(k)) { seen.add(k); tasks.push(() => run(m, id)); } };
  for (const id of new Set(rules.flatMap((r) => r.needs ?? []))) add(match, id);
  tasks.push(() => report(match));
  for (const c of teamColumns(match)) for (const d of DEPENDS) add(c.slice, d.id);
  for (const d of DEPENDS) add(match, d.id);
  add(match, "comparison");
  for (const a of analyses) add(match, a.id);
  return tasks;
}

/**
 * Start prewarming. canRun() is asked before each task (e.g. only while the video is paused).
 * Returns a cancel function.
 */
export function prewarm(match, { canRun = () => true, idle = globalThis.requestIdleCallback, delay = 1500 } = {}) {
  const tasks = prewarmTasks(match);
  let i = 0, stopped = false, timer = null;
  const schedule = (ms = 0) => {
    if (stopped || i >= tasks.length) return;
    timer = idle ? null : setTimeout(step, ms || 30);
    if (idle) setTimeout(() => { if (!stopped) idle(step, { timeout: 2000 }); }, ms);
  };
  function step(deadline) {
    if (stopped) return;
    if (!canRun()) { schedule(1000); return; }
    // At least one task per callback; more while the idle period lasts.
    do {
      try { tasks[i](); } catch (e) { console.warn("prewarm task failed", e); }
      i++;
    } while (i < tasks.length && deadline?.timeRemaining?.() > 20);
    schedule();
  }
  schedule(delay);
  return () => { stopped = true; if (timer) clearTimeout(timer); };
}
