// App state: a flat key/value store with change events. Keys listed in PERSIST are
// saved to localStorage (UI preferences survive reloads; match data never goes here).
//
//   state.get("condensed"); state.set("condensed", false); state.on("condensed", (v) => ...)
//   state.on("*", (key, value) => ...)   // any change

import { Emitter } from "./emitter.js";
import { PLAYBACK } from "../config.js";

const STORAGE_KEY = "padel.ui.v1";
const PERSIST = ["condensed", "rate", "layers", "padBefore", "padAfter", "muted"];

export const DEFAULT_FILTERS = Object.freeze({ winner: "all", server: "all", endReason: "all", minShots: 0, confidence: "all" });

const DEFAULTS = {
  condensed: true,            // skip non-play time
  rate: 1,
  muted: false,
  padBefore: PLAYBACK.padBefore,
  padAfter: PLAYBACK.padAfter,
  layers: {},                 // overlay layer id -> boolean (missing = layer default)
  filters: { ...DEFAULT_FILTERS },
  view: "viewer",
};

export function createStore(initial = {}) {
  const em = new Emitter();
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}"); } catch { /* ignore */ }
  const data = { ...DEFAULTS, ...pick(saved, PERSIST), ...initial };

  const persist = () => {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(pick(data, PERSIST))); } catch { /* ignore */ }
  };
  return {
    get: (k) => data[k],
    set(k, v) {
      if (Object.is(data[k], v)) return;
      data[k] = v;
      if (PERSIST.includes(k)) persist();
      em.emit(k, v);
      em.emit("*", k, v);
    },
    /** Shallow-merge into an object-valued key. */
    patch(k, partial) { this.set(k, { ...(data[k] ?? {}), ...partial }); },
    on: (k, cb) => em.on(k, cb),
    emit: (evt, ...a) => em.emit(evt, ...a),   // for app-level signals (e.g. "players")
    snapshot: () => structuredClone(data),
  };
}

function pick(obj, keys) {
  const o = {};
  for (const k of keys) if (obj && k in obj) o[k] = obj[k];
  return o;
}
