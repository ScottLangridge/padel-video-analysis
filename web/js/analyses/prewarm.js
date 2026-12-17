// Main-thread fallback (no module workers): run the analyses in idle time after the match
// loads, one small task per idle callback, so a stats tab opened later finds its results
// memoised (analyses/index.js run). Order: jobs.js planKeys (Insights first). With a worker
// (client.js) the worker computes the same keys instead and this is not used.
import { planKeys, computeKey } from "./jobs.js";

/** The task list: [() => void], cheapest-to-skip last. */
export function prewarmTasks(match) {
  return planKeys(match).map((key) => () => computeKey(match, key));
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
