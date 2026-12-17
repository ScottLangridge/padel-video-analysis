// Minimal event emitter. on() returns an unsubscribe function.
export class Emitter {
  #handlers = new Map();
  on(evt, cb) {
    (this.#handlers.get(evt) ?? this.#handlers.set(evt, new Set()).get(evt)).add(cb);
    return () => this.#handlers.get(evt)?.delete(cb);
  }
  emit(evt, ...args) {
    for (const cb of [...(this.#handlers.get(evt) ?? [])]) {
      try { cb(...args); } catch (err) { console.error(`[${evt}] handler failed`, err); }
    }
  }
}
