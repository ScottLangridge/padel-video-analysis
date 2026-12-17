// Deep links (ui/urlstate.js) and CSV export (ui/csv.js). Plain node, no DOM:
//   node tests/viewer/share.mjs
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { buildModel } from "../../web/js/model.js";
import { parseUrlState, buildUrl, momentUrl, URL_KEYS } from "../../web/js/ui/urlstate.js";
import { csvField, toCSV, ralliesCSV, shotsCSV, playerStatsCSV, csvName } from "../../web/js/ui/csv.js";
import { run } from "../../web/js/analyses/index.js";

globalThis.requestAnimationFrame = () => 0;
globalThis.cancelAnimationFrame = () => {};
const { Player } = await import("../../web/js/viewer/player.js");

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
let failures = 0, passes = 0;
const check = (c, msg) => { if (c) passes++; else { failures++; console.error(`  FAIL ${msg}`); } };

console.log("URL state: parse / build round trip");
{
  const base = "http://localhost:3000/?video=/work/qa/x.webm&video_offset=1245";
  const st = { match: "court7_2026-12-16", view: "highlights", t: 1234.56, rally: "R012", playlist: "winners-P2" };
  const url = buildUrl(base, st);
  const back = parseUrlState(new URL(url).search);
  check(back.match === st.match && back.view === st.view && back.rally === st.rally && back.playlist === st.playlist, "ids round-trip");
  check(back.t === 1234.6, `t rounded to 0.1 s (${back.t})`);
  const u = new URL(url);
  check(u.searchParams.get("video") === "/work/qa/x.webm" && u.searchParams.get("video_offset") === "1245", "other params kept");
  check(parseUrlState(new URL(buildUrl(url, { t: null, rally: "", playlist: undefined })).search).t === null, "null removes t");
  const cleared = new URL(buildUrl(url, { t: null, rally: "" }));
  check(!cleared.searchParams.has("t") && !cleared.searchParams.has("rally") && cleared.searchParams.get("playlist") === "winners-P2", "null / empty remove a key; absent keys stay");
  check(!new URL(buildUrl(base, { view: "viewer" })).searchParams.has("view"), "view=viewer is the default and dropped");
  check(parseUrlState("?t=abc&rally=<script>&match=a/b&view=").t === null, "bad t -> null");
  const bad = parseUrlState("?t=-3&rally=<script>&match=a/b&view=");
  check(bad.t === null && bad.rally === null && bad.match === null && bad.view === null, "bad ids rejected");
  check(parseUrlState("").t === null && URL_KEYS.length === 5, "empty search");
  check(parseUrlState("?t=0").t === 0, "t = 0 is kept");
  const m = momentUrl("http://localhost:3000/?view=stats", { match: "m1", t: 61.04, rally: "R003", playlist: null });
  const mp = parseUrlState(new URL(m).search);
  check(mp.view === null && mp.t === 61 && mp.rally === "R003" && mp.playlist === null && mp.match === "m1", "moment link: viewer, t, rally, no playlist");
}

console.log("URL state: a named playlist survives the player and the link");
{
  const raw = JSON.parse(readFileSync(path.join(root, "data/synthetic/match.json"), "utf8"));
  const match = buildModel(raw);
  const s = { condensed: true, filters: { winner: "all", server: "all", endReason: "all", minShots: 0 }, padBefore: 1, padAfter: 1, rate: 1 };
  const state = { get: (k) => s[k], set(k, v) { s[k] = v; }, on() {}, emit() {} };
  const p = new Player({ addEventListener() {} }, match, state);
  p.clock = { t: 0, paused: true, seeking: false, duration: match.video.source.duration, seek(t) { this.t = t; }, play() { this.paused = false; }, pause() { this.paused = true; } };
  const H = run(match, "highlights");
  const pl = H.byId.longest;
  check(pl && pl.rallyIds.length > 0, "highlights has the longest-rallies reel");
  p.playlist(pl.rallyIds, { label: pl.title, id: pl.id, autoplay: false });
  check(p.custom?.id === "longest" && p.clock.paused, "player keeps the playlist id, paused");
  const link = momentUrl("http://localhost:3000/", { match: match.id, t: p.t, rally: p.rallyNow()?.id, playlist: p.custom?.id });
  const st = parseUrlState(new URL(link).search);
  check(st.playlist === "longest" && H.byId[st.playlist] === pl, "the link names a playlist that resolves again");
  check(Math.abs(st.t - p.t) <= 0.05, "the link's t is the player's time");
  p.clearPlaylist();
  check(p.custom === null, "cleared playlist has no id");
}

console.log("CSV");
{
  check(csvField("a,b") === '"a,b"' && csvField('say "hi"') === '"say ""hi"""' && csvField("x\ny") === '"x\ny"', "quoting");
  check(csvField(null) === "" && csvField(NaN) === "" && csvField(0.123456) === "0.1235" && csvField(-3.87) === "-3.87", "numbers");
  check(csvField("=HYPERLINK(1)") === "'=HYPERLINK(1)" && csvField("+1") === "'+1", "formula injection neutralised");
  check(toCSV([{ a: 1, b: "x" }], [{ id: "a" }, { id: "b", label: "B col" }]) === "a,B col\r\n1,x\r\n", "toCSV");
  const real = "court7_2026-12-16", dir = path.join(root, "data", real);
  const id = existsSync(path.join(dir, "match.json")) ? real : "synthetic";
  const d = path.join(root, "data", id);
  const raw = JSON.parse(readFileSync(path.join(d, "match.json"), "utf8"));
  const tracks = existsSync(path.join(d, "tracks.json")) ? JSON.parse(readFileSync(path.join(d, "tracks.json"), "utf8")).groups : null;
  const match = buildModel({ ...raw, tracks });
  const rows = (t) => t.trim().split("\r\n");
  const rc = rows(ralliesCSV(match));
  check(rc.length === match.rallies.length + 1 && rc[0].startsWith("rally_id,index,set"), `${id}: rallies CSV has a row per rally`);
  const sc = rows(shotsCSV(match));
  check(sc.length === match.shots.length + 1 && sc[0].includes("contact_x_m"), `${id}: shots CSV has a row per shot`);
  const cmp = run(match, "comparison");
  const pc = rows(playerStatsCSV(match, cmp));
  check(pc.length === cmp.rows.length + 1 && pc[0].includes(match.players[0].name), `${id}: stats CSV has a row per metric and player names`);
  const cols = pc[0].split(",").length;
  check(pc.every((l) => !l.includes('"') ? l.split(",").length === cols : true), `${id}: stats CSV rows are rectangular`);
  check(csvName({ id: "a b/c" }, "rallies") === "a_b_c_rallies.csv", "file name is filesystem-safe");
  check(rows(playerStatsCSV(match, { error: "x" })).length === 1, "no comparison -> header only");
}

console.log(`\n${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
