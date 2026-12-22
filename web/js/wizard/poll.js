// One polling loop for the wizard: refresh() runs tick() now and schedules the next run after delay().
// A refresh() while a tick is in flight does not start a second loop: it makes the running one tick once
// more as soon as it finishes (the answer may be stale by then), and that one schedules the next run.

/** poller(tick, delay) -> {refresh, stop}. tick: async () => void; delay: () => ms. timers: for tests. */
export function poller(tick, delay, { setTimer = globalThis.setTimeout, clearTimer = globalThis.clearTimeout } = {}) {
  let timer = 0, running = null, again = false, stopped = false;
  async function refresh() {
    if (stopped) return;
    if (running) { again = true; return running; }
    clearTimer(timer);
    timer = 0;
    running = (async () => {
      do {
        again = false;
        try { await tick(); } catch { /* tick reports its own errors */ }
      } while (again && !stopped);
      if (!stopped) timer = setTimer(refresh, delay());
    })();
    try { await running; } finally { running = null; }
  }
  return { refresh, stop() { stopped = true; clearTimer(timer); } };
}
