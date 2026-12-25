import assert from "node:assert/strict";
import test from "node:test";

import {
  computeSquarifiedLayout,
  sortReadingOrder,
  weightFor,
} from "../../src/wiki_chase/static/js/treemap_layout.js";

function assertValidTiling(placed, rect, { expectedTotalWeight, checkOverlap = true } = {}) {
  const rectArea = rect.width * rect.height;
  let areaSum = 0;

  for (const box of placed) {
    assert.ok(Number.isFinite(box.x) && Number.isFinite(box.y), "finite coords");
    assert.ok(Number.isFinite(box.width) && Number.isFinite(box.height), "finite size");
    assert.ok(box.width >= 0 && box.height >= 0, "non-negative size");
    assert.ok(box.x >= rect.x - 1e-6, `x out of bounds: ${box.x} < ${rect.x}`);
    assert.ok(box.y >= rect.y - 1e-6, `y out of bounds: ${box.y} < ${rect.y}`);
    assert.ok(
      box.x + box.width <= rect.x + rect.width + 1e-6,
      `right edge out of bounds: ${box.x + box.width} > ${rect.x + rect.width}`
    );
    assert.ok(
      box.y + box.height <= rect.y + rect.height + 1e-6,
      `bottom edge out of bounds: ${box.y + box.height} > ${rect.y + rect.height}`
    );
    const boxArea = box.width * box.height;
    areaSum += boxArea;

    if (expectedTotalWeight) {
      const expectedArea = (box.weight / expectedTotalWeight) * rectArea;
      assert.ok(
        Math.abs(boxArea - expectedArea) <= Math.max(1e-5, expectedArea * 1e-6),
        `area mismatch for ${box.item?.id}: got ${boxArea}, expected ${expectedArea}`
      );
    }
  }

  assert.ok(
    Math.abs(areaSum - rectArea) <= Math.max(1e-4, rectArea * 1e-6),
    `total area mismatch: got ${areaSum}, expected ${rectArea}`
  );

  if (checkOverlap) {
    for (let i = 0; i < placed.length; i += 1) {
      const a = placed[i];
      for (let j = i + 1; j < placed.length; j += 1) {
        const b = placed[j];
        const overlapW = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
        const overlapH = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
        assert.ok(
          overlapW <= 1e-5 || overlapH <= 1e-5,
          `rectangles ${i} and ${j} overlap by ${overlapW}x${overlapH}`
        );
      }
    }
  }
}

test("weightFor handles balanced, exact, and clamped minimum values", () => {
  assert.equal(weightFor(1, "balanced"), 1);
  assert.equal(weightFor(1, "exact"), 1);
  assert.equal(weightFor(10, "exact"), 10);
  assert.ok(Math.abs(weightFor(10, "balanced") - Math.pow(10, 0.65)) < 1e-12);
  assert.ok(weightFor(100, "balanced") < weightFor(100, "exact"));
  assert.equal(weightFor(0, "balanced"), 1);
  assert.equal(weightFor(-5, "exact"), 1);
  assert.equal(weightFor(Number.NaN, "balanced"), 1);
});

test("computeSquarifiedLayout handles empty inputs and degenerate containers", () => {
  assert.deepEqual(computeSquarifiedLayout([], { x: 0, y: 0, width: 400, height: 300 }), []);
  assert.deepEqual(
    computeSquarifiedLayout([{ id: "a", weight: 5 }], { x: 0, y: 0, width: 0, height: 300 }),
    []
  );
  assert.deepEqual(
    computeSquarifiedLayout([{ id: "a", weight: 5 }], { x: 0, y: 0, width: 400, height: 0 }),
    []
  );
});

test("computeSquarifiedLayout fills rect exactly for a single item", () => {
  const rect = { x: 10, y: 20, width: 320, height: 180 };
  const placed = computeSquarifiedLayout([{ id: "only", weight: 7 }], rect);
  assert.equal(placed.length, 1);
  assert.deepEqual(
    { x: placed[0].x, y: placed[0].y, width: placed[0].width, height: placed[0].height },
    rect
  );
  assert.equal(placed[0].item.id, "only");
});

test("computeSquarifiedLayout produces low-aspect-ratio non-overlapping tiling on classic dataset", () => {
  const rect = { x: 0, y: 0, width: 600, height: 400 };
  const items = [6, 6, 4, 3, 2, 2, 1].map((weight, idx) => ({ id: `n${idx}`, weight }));
  const totalWeight = items.reduce((acc, it) => acc + it.weight, 0);
  const placed = computeSquarifiedLayout(items, rect);

  assert.equal(placed.length, items.length);
  assertValidTiling(placed, rect, { expectedTotalWeight: totalWeight });

  const worstAspect = Math.max(
    ...placed.map((b) => Math.max(b.width / b.height, b.height / b.width))
  );
  // Exact Bruls-Huizing-van Wijk result on [6,6,4,3,2,2,1] in 6x4 has worst aspect 25/9 (~2.78)
  assert.ok(worstAspect <= 2.8, `expected good squarification aspect ratio, got ${worstAspect}`);
});

test("computeSquarifiedLayout sorts descending deterministically with stable tie-breaking", () => {
  const rect = { x: 0, y: 0, width: 400, height: 200 };
  const items = [
    { id: "small", weight: 1 },
    { id: "tieA", weight: 5 },
    { id: "big", weight: 10 },
    { id: "tieB", weight: 5 },
  ];
  const placed = computeSquarifiedLayout(items, rect);
  assert.deepEqual(
    placed.map((p) => p.item.id),
    ["big", "tieA", "tieB", "small"]
  );
  assertValidTiling(placed, rect, { expectedTotalWeight: 21 });
});

test("computeSquarifiedLayout handles extreme Zipf skew and 500 items cleanly", () => {
  const rect = { x: 4, y: 8, width: 960, height: 540 };
  const items = Array.from({ length: 500 }, (_, i) => ({
    id: `L${i + 1}`,
    weight: i === 0 ? 120 : i < 10 ? 25 - i : 1,
  }));
  const totalWeight = items.reduce((acc, it) => acc + it.weight, 0);
  const placed = computeSquarifiedLayout(items, rect);

  assert.equal(placed.length, 500);
  assertValidTiling(placed, rect, { expectedTotalWeight: totalWeight, checkOverlap: false });

  // Spot-check pairwise non-overlap on first 60 tiles (highest weight + transition into tail)
  for (let i = 0; i < 60; i += 1) {
    for (let j = i + 1; j < 60; j += 1) {
      const a = placed[i];
      const b = placed[j];
      const overlapW = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
      const overlapH = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
      assert.ok(overlapW <= 1e-5 || overlapH <= 1e-5);
    }
  }
});

test("sortReadingOrder orders placed rectangles top-to-bottom then left-to-right", () => {
  const boxes = [
    { item: { id: "br" }, x: 100, y: 100, width: 80, height: 50 },
    { item: { id: "tr" }, x: 100, y: 0, width: 80, height: 50 },
    { item: { id: "bl" }, x: 0, y: 100, width: 80, height: 50 },
    { item: { id: "tl" }, x: 0, y: 0, width: 80, height: 50 },
  ];
  const ordered = sortReadingOrder(boxes);
  assert.deepEqual(
    ordered.map((b) => b.item.id),
    ["tl", "tr", "bl", "br"]
  );
});

test("sortReadingOrder maintains strict weak ordering across 0.8px-spaced y coordinates", () => {
  const boxes = [
    { item: { id: "a" }, x: 200, y: 10.0, width: 40, height: 20 },
    { item: { id: "b" }, x: 100, y: 10.8, width: 40, height: 20 },
    { item: { id: "c" }, x: 0, y: 11.6, width: 40, height: 20 },
  ];
  const forward = sortReadingOrder(boxes).map((b) => b.item.id);
  const reversed = sortReadingOrder([...boxes].reverse()).map((b) => b.item.id);
  assert.deepEqual(forward, reversed);
  assert.deepEqual(forward, ["a", "b", "c"]);
});

test("computeSquarifiedLayout ignores invalid weights mixed with valid items", () => {
  const rect = { x: 0, y: 0, width: 300, height: 200 };
  const items = [
    { id: "bad0", weight: 0 },
    { id: "ok1", weight: 3 },
    { id: "badNeg", weight: -2 },
    { id: "badNaN", weight: Number.NaN },
    { id: "ok2", weight: 1 },
  ];
  const placed = computeSquarifiedLayout(items, rect);
  assert.deepEqual(
    placed.map((p) => p.item.id),
    ["ok1", "ok2"]
  );
  assertValidTiling(placed, rect, { expectedTotalWeight: 4 });
});
