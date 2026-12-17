// Subscriptions a view makes while it is mounted; each helper returns unsubscribe functions.

/** Subscribe to a player event; returns an unsubscribe function (or a no-op). */
export function listen(ctx, evt, cb) {
  try {
    const off = ctx?.player?.on?.(evt, cb);
    return typeof off === "function" ? off : () => {};
  } catch { return () => {}; }
}

/**
 * Re-render a view on state signals ("players": a rename, "results": a corrected rally), once
 * its analyses are memoised again (ctx.analyses.ready: after a correction they are recomputed,
 * in the analysis worker when there is one). render() runs only while isMounted(). Returns the
 * unsubscribe functions.
 */
export function rerenderOn(ctx, keys, isMounted, render, events = ["players", "results"]) {
  let ticket = 0;
  return events.map((evt) => {
    const off = ctx.state?.on?.(evt, () => {
      const mine = ++ticket;
      const go = () => { if (mine === ticket && isMounted()) render(ctx); };
      if (ctx.analyses?.ready) ctx.analyses.ready(keys).then(go, (e) => { console.error(e); go(); });
      else go();
    });
    return typeof off === "function" ? off : () => {};
  });
}
