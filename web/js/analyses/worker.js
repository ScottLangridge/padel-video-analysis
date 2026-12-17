// Module Web Worker that loads the match and computes the analyses off the main thread.
// The logic and the message protocol are in worker-core.js; client.js starts this.
//
// Every module the load needs is imported here, one level deep, so they are fetched in
// parallel rather than one import level after another (each level costs a round trip, and a
// worker's module requests wait on the busy page). The analysis modules load later, while the
// match is parsed (worker-core.js).
import "../config.js";
import "../geometry.js";
import "../score.js";
import "../model.js";
import "../corrections.js";
import { createWorkerHandler } from "./worker-core.js";

const handle = createWorkerHandler((msg) => self.postMessage(msg));
self.onmessage = (e) => { handle(e.data); };
