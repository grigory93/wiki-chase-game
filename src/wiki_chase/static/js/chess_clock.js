/**
 * Pure, DOM-free chess clock formatting and local interpolation helpers.
 * Kept DOM-free so `node --test tests/js/chess_clock.test.mjs` can verify it directly.
 */

export const CHESS_LOW_TIME_MS = 15_000;

const PRESET_LABELS = {
  blitz_3_3: "Blitz 3+3",
  rapid_5_5: "Rapid 5+5",
  rapid_10_10: "Rapid 10+10",
  classical_20_20: "Classical 20+20",
};

const VISIBILITY_LABELS = {
  fog: "Fog of war",
  open: "Open board",
};

export function chessPresetLabel(timeControl) {
  return PRESET_LABELS[timeControl] || "Rapid 5+5";
}

export function chessVisibilityLabel(visibility) {
  return VISIBILITY_LABELS[visibility] || "Fog of war";
}

export function isLowTimeMs(ms) {
  return Math.max(0, Number(ms) || 0) <= CHESS_LOW_TIME_MS;
}

/**
 * Format remaining chess clock milliseconds:
 * - 0 or negative -> "0:00"
 * - (0, 10_000) -> "0:0S.t" (tenths of a second, minimum "0:00.1" while > 0)
 * - >= 10_000 -> "M:SS" (rounded up so 5:00.0 displays 5:00 and never flashes 0:09 early)
 */
export function formatChessClock(ms) {
  const clamped = Math.max(0, Number(ms) || 0);
  if (clamped <= 0) {
    return "0:00";
  }
  if (clamped < 10_000) {
    const tenths = Math.max(1, Math.floor(clamped / 100));
    const secs = Math.floor(tenths / 10);
    const frac = tenths % 10;
    return `0:0${secs}.${frac}`;
  }
  const totalSeconds = Math.ceil(clamped / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

/**
 * Interpolate live per-team remaining clocks from the latest server snapshot.
 * Only the active team's clock ticks down, and ticking pauses while a move fetch is in flight.
 */
export function computeLiveChessClocks({
  clocksMs,
  activeTeamId,
  syncedAtMs,
  nowMs,
  isRunning,
  moveInFlight,
}) {
  const result = {
    A: Math.max(0, Number(clocksMs?.A) || 0),
    B: Math.max(0, Number(clocksMs?.B) || 0),
  };
  if (!isRunning || moveInFlight || !activeTeamId || !(activeTeamId in result)) {
    return result;
  }
  const elapsed = Math.max(0, (Number(nowMs) || 0) - (Number(syncedAtMs) || 0));
  result[activeTeamId] = Math.max(0, result[activeTeamId] - elapsed);
  return result;
}
