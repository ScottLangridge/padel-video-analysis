// Chunked, resumable upload of a match video (src/api/uploads.js). The server holds how many bytes it
// has; the client sends the next chunk from there and, after any failure (Wi-Fi drop, phone asleep, a
// server restart), asks again and goes on. Picking the same file again (same name and size) resumes
// the unfinished upload, from any device. When every byte is there it submits the `new` request.

export const CHUNK = 8 * 1024 * 1024;
const RETRY_MAX_S = 30;

/** The next chunk [start, end) after `received` bytes of `size`. */
export const nextChunk = (received, size, chunk = CHUNK) => ({ start: received, end: Math.min(size, received + chunk) });

/** Retry delay in seconds after `n` failures in a row: 1, 2, 4, ... up to RETRY_MAX_S. */
export const backoff = (n) => Math.min(RETRY_MAX_S, 2 ** Math.max(0, n - 1));

const sleep = (s, signal) => new Promise((res, rej) => {
  const t = setTimeout(res, s * 1000);
  signal?.addEventListener("abort", () => { clearTimeout(t); rej(new DOMException("Paused", "AbortError")); }, { once: true });
});

async function json(res) {
  const text = await res.text();
  let body = null; try { body = JSON.parse(text); } catch { /* text */ }
  return { ok: res.ok, status: res.status, body, text };
}

/**
 * Upload `file` (a File or Blob with name/size). onProgress({received, size, rate, retrying}).
 * Resolves with the server's upload record after the submit; rejects on a refusal (4xx other than
 * 409) or when `signal` aborts (pause). Network errors and 5xx are retried with backoff.
 */
export async function uploadFile(file, { title, astra = true, onProgress = () => {}, signal, fetchImpl = globalThis.fetch, chunk = CHUNK } = {}) {
  const post = (url, body) => fetchImpl(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  const created = await json(await post("/api/uploads", { name: file.name, size: file.size, title: title || undefined, astra }));
  if (!created.ok) throw new Error(created.body?.error ?? created.text);
  const up = created.body;
  let received = up.received, fails = 0, complete = up.complete;
  const t0 = performance.now(), r0 = received;
  while (received < file.size && !complete) {
    signal?.throwIfAborted();
    const { start, end } = nextChunk(received, file.size, chunk);
    try {
      const res = await json(await fetchImpl(`/api/uploads/${up.id}?offset=${start}`, {
        method: "PUT", headers: { "Content-Type": "application/octet-stream" }, body: file.slice(start, end), signal }));
      if (res.ok || res.status === 409) {
        received = res.body?.received ?? received;
        complete = Boolean(res.body?.complete);
        fails = 0;
      } else if ((res.status >= 500 && res.status !== 507) || res.status === 408) throw new Error(res.text);   // 507: disk full, stop
      else throw Object.assign(new Error(res.body?.error ?? res.text), { fatal: true });
    } catch (e) {
      if (e.fatal || e.name === "AbortError") throw e;
      fails++;
      onProgress({ received, size: file.size, rate: null, retrying: backoff(fails) });
      await sleep(backoff(fails), signal);
      const now = await json(await fetchImpl(`/api/uploads/${up.id}`, { cache: "no-store", signal }).catch(() => new Response(null, { status: 599 })));
      if (now.ok) received = now.body.received;
      continue;
    }
    const secs = (performance.now() - t0) / 1000;
    onProgress({ received, size: file.size, rate: secs > 0 ? (received - r0) / secs : null, retrying: null });
  }
  const done = await json(await post(`/api/uploads/${up.id}/submit`, { title: title || undefined, astra }));
  if (!done.ok) throw new Error(done.body?.error ?? done.text);
  return done.body;
}

/** Send a complete upload to the worker again, after it refused it (e.g. another match was running). */
export async function resubmit(id, { fetchImpl = globalThis.fetch } = {}) {
  const r = await json(await fetchImpl(`/api/uploads/${encodeURIComponent(id)}/submit`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }));
  if (!r.ok) throw new Error(r.body?.error ?? r.text);
  return r.body;
}

/** Poll the upload until the worker has named its match: resolves {match} or {error}. */
export async function waitForMatch(id, { every = 3, signal, fetchImpl = globalThis.fetch, onTick = () => {} } = {}) {
  for (;;) {
    const r = await json(await fetchImpl(`/api/uploads/${id}`, { cache: "no-store", signal }).catch(() => new Response(null, { status: 599 })));
    if (r.ok) {
      onTick(r.body);
      if (r.body.match) return { match: r.body.match };
      if (r.body.error) return { error: r.body.error };
    }
    await sleep(every, signal);
  }
}

/** 1.5e9 -> "1.5 GB". */
export const fmtBytes = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(2)} GB` : b >= 1e6 ? `${(b / 1e6).toFixed(0)} MB` : `${Math.round(b / 1e3)} kB`);
