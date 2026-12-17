import assert from "node:assert/strict";
import { MediaClock } from "../../web/js/viewer/clock.js";
import { ballTrail } from "../../web/js/viewer/overlay.js";

const video = {
  addEventListener() {},
  requestVideoFrameCallback(fn) { this.present = fn; return 42; },
  cancelVideoFrameCallback(id) { this.cancelled = id; },
};
const clock = new MediaClock(video, { duration: 20, offset: 2 });
assert.equal(clock.frameTime(3), 3);
clock.hasVideo = true;
video.present(0, {mediaTime: 1});
assert.equal(clock.frameTime(3.032), 3);
assert.equal(clock.frameTime(8), 8);
clock.destroy();
assert.equal(video.cancelled, 42);

const ball = {
  u: [10,20,200,NaN,300], v: [20,40,90,NaN,50],
  image_run: [0,0,1,NaN,1], image_conf: [.8,.3,.9,NaN,.8],
  flight: [0,1,1,1,1], conf: [.4,.4,.4,.4,.4],
};
const match = { tracks: { ball: { rate_hz: 25,
  spans: [{ t0: 10, t1: 10.16, n: 5, data: { ball } }] } } };
const at = t => ballTrail(match, t, 10).at(-1);
assert.ok(Math.abs(at(10.02).u - 15) < 1e-8);
assert.equal(at(10.02).conf, .3);
assert.equal(at(10.06).t, 10.04);
assert.equal(at(10.08).join, false);
assert.equal(at(10.12).t, 10.08);
assert.equal(at(10.16).join, false);
delete ball.image_run;
delete ball.image_conf;
assert.equal(at(10.02).t, 10);
assert.equal(at(10.04).conf, .4);
console.log("ball overlay ok");
