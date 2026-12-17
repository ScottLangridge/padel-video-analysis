// Shared scaffolding of the node test suites (tests/**/*.mjs): the repo root, the real match id,
// a check counter with its summary line and exit code, match loading, and the skip convention.
// Plain node, no dependencies. scripts/test.sh does not run files under tests/lib/.
//
// Exit codes (scripts/test.sh): 0 = passed, 77 = skipped (its inputs are absent), else failed. A
// suite that runs but skips one part prints a line starting with "SKIP:" (skipPart); test.sh then
// reports a partial skip.
//
// tests/analyses/harness.mjs adds the analysis suites' number helpers and degraded fixture.
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

export const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
/** The committed real match (data/<id>/). Its work/<id>/ is gitignored. */
export const REAL_MATCH = "court7_2026-12-16";
/** Prefix of the temporary match folders tests create under data/ and work/. */
export const TEMP_PREFIX = "zz-test-";

let failures = 0, passes = 0;
/** Count a check; print FAIL and the message when it does not hold. */
export function check(cond, msg) { if (cond) passes++; else { failures++; console.error(`  FAIL ${msg}`); } }
/** Count a pass without a condition (a step that did not throw). */
export function pass() { passes++; }
/** Print "[label: ]N passed, M failed[suffix]" (after a blank line if blankLine) and exit 1 on a failure. */
export function done({ blankLine = true, label = "", suffix = "" } = {}) {
  console.log(`${blankLine ? "\n" : ""}${label ? `${label}: ` : ""}${passes} passed, ${failures} failed${suffix}`);
  process.exit(failures ? 1 : 0);
}

/** Report one skipped part of a suite that otherwise runs. */
export function skipPart(why) { console.log(`SKIP: ${why}`); }

/** Does data/<id>/match.json exist? */
export const hasMatch = (id) => existsSync(path.join(root, "data", id, "match.json"));

/** data/<id>/match.json, parsed. */
export const readMatch = (id) => JSON.parse(readFileSync(path.join(root, "data", id, "match.json"), "utf8"));

/** data/<id>: { raw: match.json, tracks: tracks.json groups or null }. */
export function loadMatch(id) {
  const dir = path.join(root, "data", id);
  const raw = readMatch(id);
  const tracks = existsSync(path.join(dir, "tracks.json")) ? JSON.parse(readFileSync(path.join(dir, "tracks.json"), "utf8")).groups : null;
  return { raw, tracks };
}
