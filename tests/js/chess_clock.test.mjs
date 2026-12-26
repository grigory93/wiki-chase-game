import assert from "node:assert/strict";
import test from "node:test";

import {
  chessPresetLabel,
  chessVisibilityLabel,
  computeLiveChessClocks,
  formatChessClock,
  isLowTimeMs,
} from "../../src/wiki_chase/static/js/chess_clock.js";

test("formatChessClock formats M:SS for >= 10s, tenths under 10s, and clamps at 0:00", () => {
  assert.equal(formatChessClock(1_200_000), "20:00");
  assert.equal(formatChessClock(300_000), "5:00");
  assert.equal(formatChessClock(65_001), "1:06");
  assert.equal(formatChessClock(10_000), "0:10");
  assert.equal(formatChessClock(9_950), "0:09.9");
  assert.equal(formatChessClock(4_230), "0:04.2");
  assert.equal(formatChessClock(150), "0:00.1");
  assert.equal(formatChessClock(50), "0:00.1");
  assert.equal(formatChessClock(0), "0:00");
  assert.equal(formatChessClock(-500), "0:00");
});

test("computeLiveChessClocks ticks only active team, clamps at 0, and freezes in flight", () => {
  const base = { A: 180_000, B: 175_000 };

  const ticked = computeLiveChessClocks({
    clocksMs: base,
    activeTeamId: "A",
    syncedAtMs: 1_000,
    nowMs: 3_500,
    isRunning: true,
    moveInFlight: false,
  });
  assert.deepEqual(ticked, { A: 177_500, B: 175_000 });

  const frozen = computeLiveChessClocks({
    clocksMs: base,
    activeTeamId: "A",
    syncedAtMs: 1_000,
    nowMs: 9_000,
    isRunning: true,
    moveInFlight: true,
  });
  assert.deepEqual(frozen, { A: 180_000, B: 175_000 });

  const paused = computeLiveChessClocks({
    clocksMs: base,
    activeTeamId: "B",
    syncedAtMs: 1_000,
    nowMs: 9_000,
    isRunning: false,
    moveInFlight: false,
  });
  assert.deepEqual(paused, { A: 180_000, B: 175_000 });

  const clamped = computeLiveChessClocks({
    clocksMs: { A: 2_000, B: 50_000 },
    activeTeamId: "A",
    syncedAtMs: 1_000,
    nowMs: 10_000,
    isRunning: true,
    moveInFlight: false,
  });
  assert.deepEqual(clamped, { A: 0, B: 50_000 });
});

test("preset, visibility labels, and low-time threshold", () => {
  assert.equal(chessPresetLabel("blitz_3_3"), "Blitz 3+3");
  assert.equal(chessPresetLabel("rapid_5_5"), "Rapid 5+5");
  assert.equal(chessPresetLabel("rapid_10_10"), "Rapid 10+10");
  assert.equal(chessPresetLabel("classical_20_20"), "Classical 20+20");
  assert.equal(chessVisibilityLabel("fog"), "Fog of war");
  assert.equal(chessVisibilityLabel("open"), "Open board");

  assert.equal(isLowTimeMs(15_001), false);
  assert.equal(isLowTimeMs(15_000), true);
  assert.equal(isLowTimeMs(0), true);
});
