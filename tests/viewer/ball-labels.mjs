import assert from "node:assert/strict";
import fs from "node:fs";

// Keep frozen frame labels independent of any subsequent changes to rally IDs or tracks.
for (const dir of fs.readdirSync("data")) {
  const seen = new Set();
  for (const file of ["ball_stills", "ball_validation"]) {
    const path = `data/${dir}/labels/${file}.json`;
    if (!fs.existsSync(path)) continue;
    const { samples, rawIds, outsideTraining } = JSON.parse(fs.readFileSync(path));
    assert.ok(samples.some(s => s.easy));
    for (const rally of outsideTraining) assert.ok(rawIds[rally]);
    for (const s of samples) {
      assert.ok(rawIds[s.rally]);
      assert.ok(Number.isFinite(s.t) && !seen.has(s.t));
      seen.add(s.t);
      if (s.u == null) {
        assert.equal(s.v, undefined);
        assert.equal(s.easy, undefined);
      } else {
        assert.ok(Number.isFinite(s.u) && Number.isFinite(s.v));
        assert.equal(typeof s.easy, "boolean");
      }
    }
  }
}
console.log("ball labels ok");
