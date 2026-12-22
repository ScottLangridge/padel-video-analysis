// The browser's calls to the worker API (src/api/jobs.js, src/api/matches.js): one place for the URLs.
// Every call throws an Error with the server's message on a non-2xx answer.

const JSON_HEADERS = { "Content-Type": "application/json" };

async function answer(res) {
  const text = await res.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { /* plain text */ }
  if (!res.ok) throw Object.assign(new Error(body?.error ?? (text || `HTTP ${res.status}`)), { status: res.status, body });
  return body;
}

const enc = encodeURIComponent;
export const listMatches = () => fetch("/api/matches", { cache: "no-store" }).then(answer);
export const jobStatus = (m) => fetch(`/api/jobs/${enc(m)}`, { cache: "no-store" }).then(answer);
/** kind: run | approve | confirm | retry | cancel, with its fields (docs/WORKER.md "Requests"). */
export const sendRequest = (m, body) => fetch(`/api/jobs/${enc(m)}/requests`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(answer);
export const saveFacts = (m, phases) => fetch(`/api/jobs/${enc(m)}/facts`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ phases }) }).then(answer);
export const playerCheck = (m, k = 0) => fetch(`/api/jobs/${enc(m)}/players?k=${k}`, { cache: "no-store" }).then(answer);
/** The overrides layer's player names ({P1: "Scott"}); none yet: {}. */
export async function playerNames(m) {
  const res = await fetch(`/data/${enc(m)}/overrides.json`, { cache: "no-store" });
  if (res.status === 204 || res.status === 404 || !res.ok) return {};
  const ov = await res.json().catch(() => ({}));
  return Object.fromEntries(Object.entries(ov.players ?? {}).filter(([, p]) => p?.name).map(([id, p]) => [id, p.name]));
}
