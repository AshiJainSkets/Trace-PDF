// Self-check for frontend/js/review/geometry.js.  Run:  node tools/check_geometry.mjs
import assert from "node:assert/strict";
import * as g from "../frontend/js/review/geometry.js";

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);

assert.equal(g.parseRatio("1:100"), 100);
assert.equal(g.parseRatio('1/4" = 1\'-0"'), 48);
assert.equal(g.parseRatio('1 1/2" = 1\'-0"'), 8);
assert.equal(g.parseRatio('1" = 20\''), 240);
assert.equal(g.parseRatio("nonsense"), null);
for (const { items } of g.PRESET_SCALES) for (const [label, ratio] of items) assert.equal(g.parseRatio(label), ratio, label);

// 1/4" = 1'-0": 72 pt of paper is 1 inch, i.e. 4 ft real.
near(g.quantity("length", [[0, 0], [72, 0]], { ratio: 48 })[0], 4 * .3048);
near(g.quantity("area", [[0, 0], [72, 0], [72, 72], [0, 72]], { ratio: 100 })[0], 2.54 ** 2);
near(g.quantity("volume", [[0, 0], [10, 0], [10, 10]], { distance: 10, unit: "m", points: [[0, 0], [10, 0]] }, .5)[0], 25);
assert.deepEqual(g.quantity("count", [[1, 1], [2, 2]]), [2, "ea"]);

assert.deepEqual(g.ortho([0, 0], [10, 1]).map(Math.round), [10, 0]);
assert.deepEqual(g.ortho([0, 0], [10, 9]).map(v => Math.round(v * 1000) / 1000), [9.5, 9.5]);
assert.deepEqual(g.ortho([0, 0], [1, -10]).map(Math.round), [0, -10]);

const snap = g.nearestSnap([10, 10], [[11, 10, 2], [10, 12, 1], [10.5, 10.5, 32]], 1 | 2 | 32, 5);
assert.equal(snap.kind, "Intersection");
assert.equal(g.nearestSnap([10, 10], [[11, 10, 2]], 1, 5), null);

assert.equal(g.feetInches(12.5), "12'-6\"");
assert.equal(g.feetInches(1 + 1.5 / 12), "1'-1 1/2\"");
assert.equal(g.formatQuantity(3.048, "m", "imperial"), "10'-0\"");
assert.ok(g.selfIntersects([[0, 0], [10, 10], [10, 0], [0, 10]]));
assert.ok(!g.selfIntersects([[0, 0], [10, 0], [10, 10], [0, 10]]));
assert.ok(g.insidePolygon([5, 5], [[0, 0], [10, 0], [10, 10], [0, 10]]));
near(g.heading([0, 0], [0, -5]), 90);
console.log("geometry checks passed");
