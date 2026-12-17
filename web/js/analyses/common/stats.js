// Statistics shared by the analyses and the insights (insights import this; never the other
// way round). Pure, no DOM, deterministic (seeded permutations), so the same match always gives
// the same numbers.
//
//   wilson(k, n, z)          Wilson score interval {p, lo, hi} (n = 0: {p: null, lo: 0, hi: 1})
//   pooled / kn / rate       {k, n} counts: sum, from a pct stat cell, rate (0 for n = 0)
//   fisher(a, b)             two-sided Fisher exact test of k/n against k/n (counts)
//   binomialTest(a, p0)      two-sided exact binomial test of k/n against a fixed rate p0
//   signFlipTest(diffs)      paired differences (one per rally): is their mean 0? (permutation)
//   permutationTest(x, y)    two groups of per-rally values: are their means equal? (permutation)
//   benjaminiHochberg(ps, q) which p-values survive a false discovery rate of q
//   rng(seed) / seedOf(str)  seeded PRNG and a stable seed from a string
import { isNum } from "../util.js";

/** z of a 95% two-sided interval. */
export const Z = 1.96;

/** Wilson score interval of k successes in n: { p, lo, hi } (p null when n = 0). */
export function wilson(k, n, z = Z) {
  if (!(n > 0)) return { p: null, lo: 0, hi: 1 };
  const p = k / n, z2 = z * z;
  const den = 1 + z2 / n;
  const centre = (p + z2 / (2 * n)) / den;
  const half = (z * Math.sqrt((p * (1 - p)) / n + z2 / (4 * n * n))) / den;
  return { p, lo: Math.max(0, centre - half), hi: Math.min(1, centre + half) };
}

/** Sum of {k, n} counts. */
export const pooled = (list) => list.reduce((acc, x) => ({ k: acc.k + (x?.k ?? 0), n: acc.n + (x?.n ?? 0) }), { k: 0, n: 0 });

/** Rate of {k, n}, or 0 for n = 0. */
export const rate = (x) => (x?.n > 0 ? x.k / x.n : 0);

/** {k, n} from a pct stat cell. */
export const kn = (st) => ({ k: st?.num ?? 0, n: st?.den ?? 0 });

const LOGF = [0];
function logFact(n) {
  for (let i = LOGF.length; i <= n; i++) LOGF[i] = LOGF[i - 1] + Math.log(i);
  return LOGF[n];
}
const logChoose = (n, k) => logFact(n) - logFact(k) - logFact(n - k);

/**
 * Two-sided Fisher exact test for a = {k, n} against b = {k, n}: the probability, with both
 * margins fixed, of a table at least as unlikely as the observed one. 1 when either n is 0.
 */
export function fisher(a, b) {
  const n1 = a?.n | 0, n2 = b?.n | 0, k1 = a?.k | 0, k2 = b?.k | 0;
  if (n1 <= 0 || n2 <= 0) return 1;
  const K = k1 + k2, N = n1 + n2;
  const lo = Math.max(0, K - n2), hi = Math.min(K, n1);
  const logP = (x) => logChoose(n1, x) + logChoose(n2, K - x) - logChoose(N, K);
  const obs = logP(k1);
  let p = 0;
  for (let x = lo; x <= hi; x++) { const lp = logP(x); if (lp <= obs + 1e-7) p += Math.exp(lp); }
  return Math.min(1, p);
}

/** Two-sided exact binomial test of a = {k, n} against the rate p0 (tables at most as likely). */
export function binomialTest(a, p0) {
  const n = a?.n | 0, k = a?.k | 0;
  if (n <= 0 || !(p0 > 0 && p0 < 1)) return 1;
  const logP = (x) => logChoose(n, x) + x * Math.log(p0) + (n - x) * Math.log(1 - p0);
  const obs = logP(k);
  let p = 0;
  for (let x = 0; x <= n; x++) { const lp = logP(x); if (lp <= obs + 1e-7) p += Math.exp(lp); }
  return Math.min(1, p);
}

/**
 * Sequential stopping for the permutation tests (Besag & Clifford 1991): once `STOP_AT`
 * permuted statistics reach the observed one, the p-value is clearly large and the estimate
 * hits / permutations so far is valid; only the promising tests run all permutations.
 */
const STOP_AT = 40;

/** Small seeded PRNG (mulberry32). */
export function rng(seed) {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6D2B79F5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
/** A stable seed from a string (FNV-1a). */
export function seedOf(str) {
  let h = 2166136261;
  for (const ch of String(str)) { h ^= ch.charCodeAt(0); h = Math.imul(h, 16777619); }
  return h >>> 0;
}

/**
 * Sign-flip permutation test of paired differences (e.g. per rally: this pair's share minus
 * the opponents' share in the same rally). Two-sided p = (#|mean*| >= |mean| + 1) / (iters + 1).
 */
export function signFlipTest(diffs, { iters = 2000, seed = 1, stopAt = STOP_AT } = {}) {
  const d = diffs.filter(isNum);
  if (d.length < 2) return { p: 1, mean: d[0] ?? null, n: d.length };
  const obs = Math.abs(d.reduce((a, b) => a + b, 0));
  const rand = rng(seed);
  let hits = 0;
  for (let i = 0; i < iters; i++) {
    let s = 0;
    for (const x of d) s += rand() < 0.5 ? -x : x;
    if (Math.abs(s) >= obs - 1e-12 && ++hits >= stopAt) return { p: hits / (i + 1), mean: d.reduce((a, b) => a + b, 0) / d.length, n: d.length };
  }
  return { p: (hits + 1) / (iters + 1), mean: obs === 0 ? 0 : d.reduce((a, b) => a + b, 0) / d.length, n: d.length };
}

/**
 * Permutation test of the difference of means between two groups of per-rally values.
 * Two-sided p = (#|diff*| >= |diff| + 1) / (iters + 1).
 */
export function permutationTest(x, y, { iters = 2000, seed = 1, stopAt = STOP_AT } = {}) {
  const a = x.filter(isNum), b = y.filter(isNum);
  if (a.length < 2 || b.length < 2) return { p: 1, diff: null };
  const all = [...a, ...b], na = a.length;
  const mean = (arr) => arr.reduce((s, v) => s + v, 0) / arr.length;
  const obs = mean(b) - mean(a);
  const total = all.reduce((s, v) => s + v, 0);
  const rand = rng(seed);
  let hits = 0;
  for (let i = 0; i < iters; i++) {
    // Partial Fisher-Yates: the first na elements become group a.
    let sa = 0;
    for (let j = 0; j < na; j++) {
      const k = j + Math.floor(rand() * (all.length - j));
      [all[j], all[k]] = [all[k], all[j]];
      sa += all[j];
    }
    const d = (total - sa) / (all.length - na) - sa / na;
    if (Math.abs(d) >= Math.abs(obs) - 1e-12 && ++hits >= stopAt) return { p: hits / (i + 1), diff: obs };
  }
  return { p: (hits + 1) / (iters + 1), diff: obs };
}

/**
 * Benjamini–Hochberg step-up procedure: for p-values `ps`, a boolean per entry, true when it
 * is a discovery at false discovery rate q. Also returns the adjusted p-values (q-values).
 */
export function benjaminiHochberg(ps, q = 0.1) {
  const m = ps.length;
  const order = ps.map((p, i) => [isNum(p) ? p : 1, i]).sort((a, b) => a[0] - b[0]);
  let kMax = -1;
  order.forEach(([p], r) => { if (p <= ((r + 1) / m) * q) kMax = r; });
  const pass = new Array(m).fill(false);
  for (let r = 0; r <= kMax; r++) pass[order[r][1]] = true;
  const adj = new Array(m).fill(1);
  let min = 1;
  for (let r = m - 1; r >= 0; r--) { min = Math.min(min, (order[r][0] * m) / (r + 1)); adj[order[r][1]] = Math.min(1, min); }
  return { pass, adjusted: adj };
}
