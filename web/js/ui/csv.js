// CSV export: escaping plus the three tables the app offers for download (rallies, shots,
// per-player stats). Pure functions, no DOM; ui/share.js download() saves the text.
// Numbers are raw (seconds, metres, fractions 0..1 for percentages), so a spreadsheet can
// compute with them; names are the current (renamed) player names.
import { winnerConfidence, fieldConfidence, isManual } from "../confidence.js";
import { rallyLineup, setOf } from "../analyses/lineups.js";

const isNum = (x) => typeof x === "number" && Number.isFinite(x);

/** One CSV field: quoted when it holds a comma, quote, newline or leading/trailing space; formula-safe. */
export function csvField(v) {
  if (v == null) return "";
  if (typeof v === "number") return Number.isFinite(v) ? String(Math.round(v * 1e4) / 1e4) : "";
  if (typeof v === "boolean") return v ? "true" : "false";
  let s = String(v);
  // A cell starting with = + - @ is a formula in spreadsheet apps: prefix a quote (OWASP CSV injection).
  if (/^[=+\-@\t\r]/.test(s)) s = `'${s}`;
  return /[",\n\r]|^\s|\s$/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/** CSV text from rows and columns [{id, label?, get?(row)}] (CRLF line ends, header first). */
export function toCSV(rows, columns) {
  const head = columns.map((c) => csvField(c.label ?? c.id)).join(",");
  const body = rows.map((r) => columns.map((c) => csvField(c.get ? c.get(r) : r[c.id])).join(","));
  return [head, ...body].join("\r\n") + "\r\n";
}

const nameOf = (match, id) => (id ? match?.index?.players?.get?.(id)?.name ?? (match?.players ?? []).find((p) => p.id === id)?.name ?? id : null);
const pairOf = (match, r, t) => (t === "A" || t === "B" ? rallyLineup(match, r)[t].map((id) => nameOf(match, id)).join(" & ") : null);

function scoreString(sb) {
  if (!sb) return null;
  const sets = (sb.sets ?? []).map((s) => (Array.isArray(s) ? s.join("-") : s)).join(" ");
  const games = Array.isArray(sb.games) ? sb.games.join("-") : "";
  const pts = Array.isArray(sb.points) ? sb.points.join("-") : "";
  return [sets, games, pts].filter(Boolean).join(" | ");
}

/** Rallies table (one row per rally, in match order). */
export function ralliesCSV(match) {
  const rows = [...(match?.rallies ?? [])].sort((a, b) => (a.start_t ?? 0) - (b.start_t ?? 0));
  return toCSV(rows, [
    { id: "rally_id", get: (r) => r.id }, { id: "index" }, { id: "set", get: (r) => setOf(r) },
    { id: "start_s", get: (r) => r.start_t }, { id: "end_s", get: (r) => r.end_t },
    { id: "duration_s", get: (r) => (isNum(r.end_t) && isNum(r.start_t) ? r.end_t - r.start_t : null) },
    { id: "shots", get: (r) => r.rally_length ?? r.n_shots ?? null },
    { id: "server", get: (r) => nameOf(match, r.server) }, { id: "server_id", get: (r) => r.server },
    { id: "serving_pair", get: (r) => pairOf(match, r, r.serving_team) },
    { id: "winner_team", get: (r) => r.winner_team }, { id: "winner_pair", get: (r) => pairOf(match, r, r.winner_team) },
    { id: "winner_confidence", get: (r) => (isManual(r, "winner_team") ? 1 : winnerConfidence(r)) },
    { id: "checked_by_hand", get: (r) => isManual(r, "winner_team") || isManual(r, "end_reason") },
    { id: "end_reason" }, { id: "last_hitter", get: (r) => nameOf(match, r.last_hitter) },
    { id: "score_before", get: (r) => scoreString(r.score_before) },
    { id: "score_confidence", get: (r) => fieldConfidence(r, "score_before") },
  ]);
}

/** Shots table (one row per shot, serves included). */
export function shotsCSV(match) {
  const rallyIdx = new Map((match?.rallies ?? []).map((r) => [r.id, r.index]));
  const rows = [...(match?.shots ?? [])].sort((a, b) => (a.t ?? 0) - (b.t ?? 0) || (a.index ?? 0) - (b.index ?? 0));
  const xy = (pt, i) => (Array.isArray(pt) && isNum(pt[i]) ? pt[i] : null);
  return toCSV(rows, [
    { id: "shot_id", get: (x) => x.id }, { id: "rally_id", get: (x) => x.rally_id }, { id: "rally_index", get: (x) => rallyIdx.get(x.rally_id) ?? null },
    { id: "shot_index", get: (x) => x.index }, { id: "t_s", get: (x) => x.t },
    { id: "player", get: (x) => nameOf(match, x.player) }, { id: "player_id", get: (x) => x.player }, { id: "team", get: (x) => x.team },
    { id: "type" }, { id: "type_confidence", get: (x) => (x.prov?.type?.source === "manual" ? 1 : x.prov?.type?.confidence ?? null) },
    { id: "outcome" }, { id: "serve_attempt", get: (x) => (x.type === "serve" ? x.attempt ?? null : null) },
    { id: "fault_reason", get: (x) => x.fault_reason ?? null },
    { id: "contact_x_m", get: (x) => xy(x.contact_court, 0) }, { id: "contact_y_m", get: (x) => xy(x.contact_court, 1) },
    { id: "bounce_x_m", get: (x) => xy(x.bounce?.court, 0) }, { id: "bounce_y_m", get: (x) => xy(x.bounce?.court, 1) },
  ]);
}

const UNITS = { pct: "fraction", m: "m", m1: "m", s: "s", s2: "s", int: "count", ratio: "ratio", num1: "" };

/**
 * Per-player stats from the comparison analysis: one row per metric, a value column per
 * player and per team column, plus numerator / denominator columns for percentages.
 */
export function playerStatsCSV(match, cmp) {
  if (!cmp?.rows) return toCSV([], [{ id: "metric" }]);
  const pids = cmp.players ?? [];
  const tcols = cmp.teamCols ?? [];
  const cols = [
    { id: "group", get: (r) => r.group }, { id: "metric", get: (r) => r.label }, { id: "metric_id", get: (r) => r.id },
    { id: "unit", get: (r) => (r.label.includes("m/s") ? "m/s" : UNITS[r.fmt] ?? r.fmt) },
    { id: "better", get: (r) => r.better ?? "" },
  ];
  const label = (c) => `${c.label}${c.sub ? ` (${c.sub})` : ""}`;
  for (const p of pids) {
    cols.push({ id: p, label: nameOf(match, p), get: (r) => r.players[p]?.v ?? null });
  }
  for (const c of tcols) cols.push({ id: c.id, label: label(c), get: (r) => r.teams[c.id]?.v ?? null });
  for (const p of pids) {
    cols.push({ id: `${p}_num`, label: `${nameOf(match, p)} num`, get: (r) => (r.fmt === "pct" ? r.players[p]?.num ?? null : null) });
    cols.push({ id: `${p}_den`, label: `${nameOf(match, p)} den`, get: (r) => (r.fmt === "pct" ? r.players[p]?.den ?? null : null) });
  }
  return toCSV(cmp.rows, cols);
}

/** A file name: "<match id>_<what>.csv", filesystem-safe. */
export const csvName = (match, what) => `${String(match?.id ?? "match").replace(/[^\w.-]+/g, "_")}_${what}.csv`;
