import test from "node:test";
import assert from "node:assert/strict";
import {Episode, calibrate, classify, stablePoint} from "../exams/static/exams/gaze/estimate.js";

test("unclear and stale gaps reset duration; only sustained return re-arms", () => {
    const detector = new Episode(4000);
    let now = 0;
    const events = [];
    function feed(state, count) {
        for (let i = 0; i<count; i++) {
            const duration = detector.observe(state, now);
            if (duration) events.push(duration);
            now += 200;
        }
    }
    feed("possible_look_away",18);
    feed("tracking_unclear",1);
    feed("possible_look_away",18);
    now += 2500;
    feed("possible_look_away",18);
    assert.deepEqual(events,[]);
    feed("possible_look_away",25);
    feed("tracking_unclear",2);
    feed("on_screen",2);
    feed("possible_look_away",24);
    assert.deepEqual(events,[4000]);
    feed("on_screen",7);
    feed("possible_look_away",22);
    assert.deepEqual(events,[4000,4000]);
});
test("calibration requires stability and measurable span", () => {
    const center = [.5,.5,0,0];
    const reading = point => ({point, noise:[0,0]});
    assert.deepEqual(stablePoint(Array(7).fill(center)),reading(center));
    assert.equal(stablePoint([...Array(6).fill(center), [1,.5,0,0]]),null);
    assert.deepEqual(stablePoint([...Array(7).fill(center), [1,.5,0,0]]),reading(center));
    assert.equal(calibrate(Array(5).fill(reading(center))),null);
    const bounds = calibrate([center,[.3,.3,0,0],[.7,.3,0,0],[.3,.7,0,0],[.7,.7,0,0]].map(reading));
    assert.equal(classify(null,bounds),"tracking_unclear");
    assert.equal(classify(center,bounds),"on_screen");
    assert.equal(classify([.5,.5,.6,0],bounds),"possible_look_away");
});

test("small corner movements must repeat on both edges above the measured noise", () => {
    const points = [[.5,.5],[.49,.49],[.51,.49],[.49,.51],[.51,.51]];
    function measure(jitter) {
        return points.map(([x,y]) => stablePoint([-1,1,-1,0,1,-1,1].map(k =>
            [x+k*jitter,y+k*jitter,0,0])));
    }
    assert.ok(calibrate(measure(.002)));
    assert.equal(calibrate(measure(.010)),null);
    points[4] = [.48,.51];
    assert.equal(calibrate(measure(.002)),null);
});
