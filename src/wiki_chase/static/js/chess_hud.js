/**
 * Team Chess HUD controller:
 * - Dual Fischer chess clock rendering + low-time ARIA announcements
 * - Turn / Final Move banner + document title turn cue
 * - Lobby mode settings badge
 */

import {
  chessPresetLabel,
  chessVisibilityLabel,
  computeLiveChessClocks,
  formatChessClock,
  isLowTimeMs,
} from "./chess_clock.js";

export function isChessMode(state) {
  return state?.mode === "two_team_chess";
}

export function formatChessLastMoveText(state, chess) {
  const lm = chess?.last_move;
  if (!lm) return "";
  const moverName = state.teams?.[lm.team_id]?.name || `Team ${lm.team_id}`;
  if (lm.kind === "rollback") {
    const stepWord = lm.steps === 1 ? "step" : "steps";
    return lm.display_title
      ? `Last move: ${moverName} went back ${lm.steps} ${stepWord} to ${lm.display_title}`
      : `Last move: ${moverName} went back ${lm.steps} ${stepWord}`;
  }
  return lm.display_title
    ? `Last move: ${moverName} → ${lm.display_title}`
    : `Last move: ${moverName} moved`;
}

export class ChessHudController {
  constructor({ defaultTitle = document.title } = {}) {
    this.defaultTitle = defaultTitle;
    this.clockSyncedAtMs = 0;
    this.lastTurnAnnouncementKey = "";
    this.announcedOwnLowTime = false;
  }

  syncClockAnchor(nowMs = performance.now()) {
    this.clockSyncedAtMs = nowMs;
  }

  reset() {
    this.lastTurnAnnouncementKey = "";
    this.announcedOwnLowTime = false;
  }

  restoreTitle() {
    document.title = this.defaultTitle;
  }

  renderLobbyBadge(state) {
    const modeBadgeEl = document.getElementById("lobby-mode-badge");
    if (!modeBadgeEl) return;
    if (isChessMode(state) && state.chess) {
      modeBadgeEl.textContent =
        `Team chess · ${chessPresetLabel(state.chess.time_control)} · ` +
        chessVisibilityLabel(state.chess.visibility);
      modeBadgeEl.hidden = false;
    } else {
      modeBadgeEl.textContent = "";
      modeBadgeEl.hidden = true;
    }
  }

  renderTurnBanner(state, ownTeamId, oppTeamId, ownTeam, oppTeam) {
    const bannerEl = document.getElementById("chess-turn-banner");
    const indicatorEl = document.getElementById("chess-turn-indicator");
    const headlineEl = document.getElementById("chess-turn-headline");
    const subEl = document.getElementById("chess-turn-sub");
    const lastMoveEl = document.getElementById("chess-turn-last-move");
    if (!bannerEl) return;

    const isChess = isChessMode(state) && Boolean(state.chess) && state.phase === "RACING";
    if (!isChess) {
      bannerEl.hidden = true;
      this.restoreTitle();
      return;
    }

    const chess = state.chess;
    const activeId = chess.active_turn_team_id;
    const isOwnTurn = activeId === ownTeamId;
    const isFinalMove = Boolean(chess.final_move_team_id);
    const isOwnFinalMove = chess.final_move_team_id === ownTeamId;
    const moveNum = chess.turn_number || 1;
    const oppName = oppTeam?.name || `Team ${oppTeamId}`;
    const isDriver = Boolean(state.self?.is_driver);

    bannerEl.hidden = false;
    bannerEl.classList.toggle("is-own-turn", isOwnTurn && !isFinalMove);
    bannerEl.classList.toggle("is-waiting", !isOwnTurn && !isFinalMove);
    bannerEl.classList.toggle("is-final-move", isFinalMove);

    let headline = "";
    let sub = "";
    if (isOwnFinalMove) {
      indicatorEl.textContent = "⚑";
      headline = `Final move — reach ${state.target_title || "Target"} now to draw`;
      const oppMoves = oppTeam?.total_moves || moveNum;
      const oppMoveWord = oppMoves === 1 ? "move" : "moves";
      sub = isDriver
        ? `${oppName} reached the target in ${oppMoves} ${oppMoveWord}.`
        : "Suggest the target link to your Driver.";
    } else if (isFinalMove) {
      indicatorEl.textContent = "✓";
      headline = `You reached ${state.target_title || "Target"} — waiting for ${oppName}'s final move`;
      sub = `Move ${moveNum}`;
    } else if (isOwnTurn) {
      indicatorEl.textContent = "▶";
      headline = isDriver ? `Your turn — Move ${moveNum}` : `Your team's turn — Move ${moveNum}`;
      sub = isDriver ? "Pick a link or go back" : "Suggest a link for your Driver";
    } else {
      indicatorEl.textContent = "◷";
      headline = `Waiting for ${oppName} — Move ${moveNum}`;
      sub = isDriver ? "Browse and plan your next move" : "Browse and suggest links while waiting";
    }

    headlineEl.textContent = headline;
    subEl.textContent = sub;

    const lastMoveText = formatChessLastMoveText(state, chess);
    if (lastMoveText) {
      lastMoveEl.textContent = lastMoveText;
      lastMoveEl.title = lastMoveText;
      lastMoveEl.hidden = false;
    } else {
      lastMoveEl.textContent = "";
      lastMoveEl.removeAttribute("title");
      lastMoveEl.hidden = true;
    }

    document.title = isOwnTurn ? "● Your turn — Wiki Chase" : "Waiting — Wiki Chase";

    const turnKey = `${moveNum}:${activeId}:${chess.final_move_team_id || ""}:${chess.last_move?.team_id || ""}:${chess.last_move?.kind || ""}`;
    if (turnKey !== this.lastTurnAnnouncementKey) {
      this.lastTurnAnnouncementKey = turnKey;
      const turnAnnouncer = document.getElementById("sr-turn-announcer");
      if (turnAnnouncer) {
        turnAnnouncer.textContent = lastMoveText ? `${lastMoveText}. ${headline}.` : `${headline}.`;
      }
    }
  }

  renderClocks(state, { isMovePending = false } = {}) {
    const clocksWrap = document.getElementById("chess-clocks");
    const raceClockEl = document.getElementById("race-clock");
    const capEl = document.getElementById("hud-time-cap");
    const isChess = isChessMode(state) && Boolean(state.chess);

    if (!isChess) {
      if (clocksWrap) clocksWrap.hidden = true;
      if (raceClockEl) raceClockEl.hidden = false;
      return false;
    }

    if (clocksWrap) clocksWrap.hidden = false;
    if (raceClockEl) raceClockEl.hidden = true;
    if (capEl) capEl.hidden = true;

    const ownTeamId = state.self?.team_id || "A";
    const oppTeamId = ownTeamId === "A" ? "B" : "A";
    const ownTeam = state.teams?.[ownTeamId];
    const oppTeam = state.teams?.[oppTeamId];
    const chess = state.chess;

    const live = computeLiveChessClocks({
      clocksMs: chess.clocks_ms,
      activeTeamId: chess.active_turn_team_id,
      syncedAtMs: this.clockSyncedAtMs,
      nowMs: performance.now(),
      isRunning: state.phase === "RACING",
      moveInFlight: Boolean(chess.move_in_flight) || isMovePending,
    });

    const slots = [
      {
        tid: ownTeamId,
        isOwn: true,
        team: ownTeam,
        pill: document.getElementById("chess-clock-own"),
        nameEl: document.getElementById("chess-clock-own-name"),
        timeEl: document.getElementById("chess-clock-own-time"),
        lowEl: document.getElementById("chess-clock-own-low"),
        stateEl: document.getElementById("chess-clock-own-state"),
      },
      {
        tid: oppTeamId,
        isOwn: false,
        team: oppTeam,
        pill: document.getElementById("chess-clock-rival"),
        nameEl: document.getElementById("chess-clock-rival-name"),
        timeEl: document.getElementById("chess-clock-rival-time"),
        lowEl: document.getElementById("chess-clock-rival-low"),
        stateEl: document.getElementById("chess-clock-rival-state"),
      },
    ];

    for (const slot of slots) {
      if (!slot.pill || !slot.nameEl || !slot.timeEl) continue;
      const ms = live[slot.tid] ?? 0;
      const isActive = state.phase === "RACING" && chess.active_turn_team_id === slot.tid;
      const isLow = isLowTimeMs(ms);
      const teamName = slot.team?.name || `Team ${slot.tid}`;
      slot.nameEl.textContent = teamName;
      slot.nameEl.title = teamName;
      const formatted = formatChessClock(ms);
      if (slot.timeEl.textContent !== formatted) {
        slot.timeEl.textContent = formatted;
      }
      slot.pill.classList.toggle("is-active-turn", isActive);
      slot.pill.classList.toggle("is-low-time", isLow);
      slot.pill.classList.toggle("team-a-clock", slot.tid === "A");
      slot.pill.classList.toggle("team-b-clock", slot.tid === "B");
      if (slot.lowEl) {
        slot.lowEl.hidden = !isLow;
      }
      if (slot.stateEl) {
        const stateParts = [];
        if (isActive) stateParts.push("active turn");
        if (isLow) stateParts.push("low time");
        const nextState = stateParts.length ? `, ${stateParts.join(", ")}` : "";
        if (slot.stateEl.textContent !== nextState) {
          slot.stateEl.textContent = nextState;
        }
      }
      if (slot.isOwn && isActive) {
        if (isLow && ms > 0 && !this.announcedOwnLowTime) {
          this.announcedOwnLowTime = true;
          const turnAnnouncer = document.getElementById("sr-turn-announcer");
          if (turnAnnouncer) {
            turnAnnouncer.textContent = "Low time: 15 seconds remaining.";
          }
        } else if (!isLow) {
          this.announcedOwnLowTime = false;
        }
      }
    }
    return true;
  }
}
