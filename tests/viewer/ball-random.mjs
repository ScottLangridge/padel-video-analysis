// Random blind-set scoring helpers (scripts/ballbench-lib.mjs), on synthetic values only.
//   node tests/viewer/ball-random.mjs
import assert from "node:assert/strict";
import { wilson, scoreSample, summarize, rateText } from "../../scripts/ballbench-lib.mjs";

const near = (a, b, tol = 5e-4) => assert.ok(Math.abs(a - b) <= tol, `${a} vs ${b}`);

// Wilson 95 % interval: textbook values.
{
  const [lo, hi] = wilson(8, 10);
  near(lo, 0.4902); near(hi, 0.9433);
  const [lo0, hi0] = wilson(0, 10);
  near(lo0, 0); near(hi0, 0.2775);
  const [lo1, hi1] = wilson(10, 10);
  near(lo1, 0.7225); near(hi1, 1);
  const [l5, h5] = wilson(50, 100);
  near(l5, 0.4038); near(h5, 0.5962);
  assert.deepEqual(wilson(0, 0), [0, 1]);
  for (const [k, n] of [[1, 3], [17, 40], [399, 400]]) {
    const [l, h] = wilson(k, n);
    assert.ok(0 <= l && l <= k / n && k / n <= h && h <= 1);
  }
  assert.equal(rateText(8, 10), "8/10 80.0% [49.0, 94.3]");
}

// Per-sample classes.
{
  const ball = { status: "ball", u: 100, v: 200 };
  assert.equal(scoreSample(ball, undefined).cls, "missing");
  assert.equal(scoreSample(ball, [100, 212]).cls, "hit12");
  assert.equal(scoreSample(ball, [100, 212.1]).cls, "hit24");
  assert.equal(scoreSample(ball, [124, 200]).cls, "hit24");
  assert.equal(scoreSample(ball, [124.1, 200]).cls, "wrong");
  near(scoreSample(ball, [103, 204]).d, 5);
  assert.equal(scoreSample({ status: "none" }, [1, 2]).cls, "false");
  assert.equal(scoreSample({ status: "none" }, undefined).cls, "clear");
  assert.equal(scoreSample({ status: "ambiguous" }, [1, 2]).cls, "ambiguous");
  assert.equal(scoreSample({ status: "unlabelled" }, undefined).cls, "unlabelled");
}

// Summary counts: a missing marker and a wrong place are both misses, counted apart.
{
  const rows = ["hit12", "hit24", "wrong", "missing"].map(cls => ({ status: "ball", cls }))
    .concat([{ status: "none", cls: "false" }, { status: "none", cls: "clear" },
             { status: "ambiguous", cls: "ambiguous" }, { status: "unlabelled", cls: "unlabelled" }]);
  assert.deepEqual(summarize(rows), { ball: 4, within12: 1, within24: 2, wrong: 1, missing: 1,
                                      none: 2, falseMarker: 1, ambiguous: 1, unlabelled: 1 });
}
console.log("ball-random ok");
