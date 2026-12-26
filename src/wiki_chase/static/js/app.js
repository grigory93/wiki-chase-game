/**
 * Main Wiki Chase V4 room application:
 * - Per-tab sessionStorage client_token for two-window local independence
 * - Auto-reconnecting WebSocket client with exponential backoff & boolean send confirmation
 * - Phase state router across Join, Lobby, Team Assignment, Page Pick, Countdown, Race, Reveal & Ended
 * - Wikipedia Article Previews on Page Pick, Countdown, and Dual-Trigger HUD Route Hovercard
 * - Full-Width Own Trace with overhanging floating inspector + compact Rival Telemetry HUD
 * - Focus-preserving Driver handoff popover & opt-in Follow Driver scroll toggle
 * - WAI-ARIA 1.2 compliant combobox autocomplete across all 3 picker inputs
 */

import { clearRevealCelebration, triggerRevealCelebration } from "./celebration.js";
import {
  chessPresetLabel,
  chessVisibilityLabel,
  computeLiveChessClocks,
  formatChessClock,
  isLowTimeMs,
} from "./chess_clock.js";
import {
  CountdownPreviewController,
  PagePickPreviewController,
  RoutePreviewPopoverController,
} from "./previews.js";
import { RaceViewController } from "./race.js";
import { getOrCreateTabToken, scrubCodeFromLocation } from "./session.js";
import {
  clampAndScrollTrace,
  formatMs,
  renderRevealView,
  renderTraceSvg,
  updateTraceScrollFades,
} from "./trace.js";

const roomCode = document.body.dataset.roomCode || "";
const DEFAULT_DOCUMENT_TITLE = document.title;
const SUPERSEDED_CLOSE_CODE = 4001;
scrubCodeFromLocation();

let ws = null;
let reconnectTimer = null;
let reconnectDelayMs = 600;
let roomState = null;
let lastPhase = null;
let hasEnded = false;
let clockInterval = null;
let serverOffsetMs = 0;
let countdownDeadlineLocalMs = 0;
let chessClockSyncedAtMs = 0;
let lastChessTurnAnnouncementKey = "";
let announcedOwnLowTime = false;
let minimapUserToggled = false;
let activeViewName = null;
let statusHideTimer = null;
let lastHandoffSignature = "";
let draftPickDebounce = null;
let viewerPreviewDebounce = null;
let lastSentDraftTitle = "";
let lastViewerDraftTitle = "";
let lastPickRoleWasDriver = false;

const views = {
  join: document.getElementById("view-join"),
  lobby: document.getElementById("view-lobby"),
  pick: document.getElementById("view-pick"),
  countdown: document.getElementById("view-countdown"),
  race: document.getElementById("view-race"),
  reveal: document.getElementById("view-reveal"),
  ended: document.getElementById("view-ended"),
};

const statusBar = document.getElementById("global-status-bar");
const skipLinkEl = document.getElementById("room-skip-link");
const comboboxControllers = [];
const raceView = new RaceViewController({ sendMessage });
const pickPreviews = new PagePickPreviewController();
const countdownPreviews = new CountdownPreviewController();
const routePreviewPopover = new RoutePreviewPopoverController();

const driverMenuWrapEl = document.getElementById("driver-menu-wrap");
const driverMenuBtnEl = document.getElementById("btn-driver-menu");
const driverHandoffMenuEl = document.getElementById("driver-handoff-menu");
const followDriverBtnEl = document.getElementById("btn-follow-driver");

function getStoredNickname() {
  return sessionStorage.getItem(`wiki_chase_nick_${roomCode}`) || "";
}

function isTwoTeamMode(state) {
  return state?.mode === "two_team" || state?.mode === "two_team_chess";
}

function isChessMode(state) {
  return state?.mode === "two_team_chess";
}

function safeHttpUrl(raw) {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

function setStoredNickname(nick) {
  sessionStorage.setItem(`wiki_chase_nick_${roomCode}`, nick);
}

function formatPaceMs(avgMoveMs) {
  if (typeof avgMoveMs !== "number" || !Number.isFinite(avgMoveMs) || avgMoveMs < 0) {
    return "—";
  }
  if (avgMoveMs < 1000) {
    return "<1s/move";
  }
  const totalSec = Math.round(avgMoveMs / 1000);
  if (totalSec < 60) {
    return `${totalSec}s/move`;
  }
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return secs > 0 ? `${mins}m ${secs}s/move` : `${mins}m/move`;
}

function closeDriverHandoffMenu({ restoreFocus = false } = {}) {
  if (!driverHandoffMenuEl || !driverMenuBtnEl) return;
  const wasOpen = !driverHandoffMenuEl.hidden;
  driverHandoffMenuEl.hidden = true;
  driverMenuBtnEl.setAttribute("aria-expanded", "false");
  if (wasOpen && restoreFocus && !driverMenuWrapEl?.hidden) {
    driverMenuBtnEl.focus({ preventScroll: true });
  }
}

function showView(name) {
  const viewChanged = activeViewName !== name;
  activeViewName = name;
  document.body.dataset.view = name;
  for (const [key, section] of Object.entries(views)) {
    section.hidden = key !== name;
  }
  if (skipLinkEl) {
    if (name === "race") {
      const isTreemap = raceView?.viewMode === "treemap";
      skipLinkEl.setAttribute("href", isTreemap ? "#own-treemap-view" : "#own-scroll");
      skipLinkEl.textContent = isTreemap ? "Skip to page treemap" : "Skip to article content";
    } else {
      skipLinkEl.setAttribute("href", "#room-main");
      skipLinkEl.textContent = "Skip to main content";
    }
  }
  if (name !== "race") {
    raceView?.treemap?.cancelPendingPeek();
    raceView?.treemap?.setDisplayPopoverOpen(false, { restoreFocus: false });
  }
  if (viewChanged) {
    queueMicrotask(() => {
      if (activeViewName !== name) return;
      const targetSection = views[name];
      if (!targetSection || targetSection.hidden) return;
      if (name === "join") {
        document.getElementById("direct-nickname")?.focus({ preventScroll: true });
        return;
      }
      const heading = targetSection.querySelector("h1");
      heading?.focus({ preventScroll: true });
    });
  }
}

function showStatus(text, { autoHideMs = 0 } = {}) {
  window.clearTimeout(statusHideTimer);
  statusHideTimer = null;
  statusBar.textContent = text;
  statusBar.hidden = false;
  if (autoHideMs > 0) {
    statusHideTimer = window.setTimeout(() => {
      statusHideTimer = null;
      hideStatus();
    }, autoHideMs);
  }
}

function hideStatus() {
  window.clearTimeout(statusHideTimer);
  statusHideTimer = null;
  statusBar.textContent = "";
  statusBar.hidden = true;
}

function sendMessage(payload) {
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    return false;
  }
  try {
    ws.send(JSON.stringify(payload));
    return true;
  } catch {
    return false;
  }
}

function closeAllComboboxes() {
  for (const ctl of comboboxControllers) {
    ctl.closeAndAbort();
  }
}

const compactTraceMediaQuery = window.matchMedia?.("(max-width: 767px)");

function syncDefaultMinimapForViewport() {
  if (minimapUserToggled) return;
  const panel = document.getElementById("minimap-panel");
  const toggleBtn = document.getElementById("btn-toggle-minimap");
  const wasHidden = panel.hidden;
  const isCompactMobile = Boolean(compactTraceMediaQuery?.matches);
  panel.hidden = isCompactMobile;
  toggleBtn.setAttribute("aria-expanded", String(!isCompactMobile));
  if (!isCompactMobile) {
    if (wasHidden && roomState && isRacePhase(roomState.phase)) {
      renderLiveTraces(roomState);
    }
    clampAndScrollTrace(document.getElementById("minimap-own"), { scrollToActive: wasHidden });
    if (!document.getElementById("minimap-rival-box")?.hidden) {
      clampAndScrollTrace(document.getElementById("minimap-rival"), { scrollToActive: wasHidden });
    }
  }
}

if (typeof compactTraceMediaQuery?.addEventListener === "function") {
  compactTraceMediaQuery.addEventListener("change", syncDefaultMinimapForViewport);
}

function connectWebSocket(nickname) {
  window.clearTimeout(reconnectTimer);
  reconnectTimer = null;

  if (ws) {
    const oldSocket = ws;
    ws = null;
    try {
      oldSocket.close();
    } catch {
      // ignore close errors on replaced sockets
    }
  }

  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const url = `${proto}//${window.location.host}/ws/${encodeURIComponent(roomCode)}`;
  const socket = new WebSocket(url);
  ws = socket;

  socket.addEventListener("open", () => {
    if (socket !== ws) return;
    reconnectDelayMs = 600;
    hideStatus();
    sendMessage({
      type: "join",
      nickname,
      client_token: getOrCreateTabToken(),
    });
  });

  socket.addEventListener("message", (event) => {
    if (socket !== ws) return;
    const msg = JSON.parse(event.data);
    handleServerMessage(msg);
  });

  socket.addEventListener("close", (event) => {
    if (socket !== ws || hasEnded) return;
    raceView.clearPendingAction();
    if (event.code === SUPERSEDED_CLOSE_CODE) {
      showStatus("This game is open in another tab. Close this tab or reload to take over.");
      return;
    }
    if (!roomState) {
      ws = null;
      const errEl = document.getElementById("room-join-error");
      if (errEl && (errEl.hidden || !errEl.textContent)) {
        errEl.textContent = "Room does not exist or could not be joined. Check the link and retry.";
        errEl.hidden = false;
        showView("join");
      }
      return;
    }
    showStatus("Connection lost — reconnecting…");
    reconnectTimer = window.setTimeout(() => {
      reconnectDelayMs = Math.min(reconnectDelayMs * 1.6, 6000);
      connectWebSocket(nickname);
    }, reconnectDelayMs);
  });
}

function handleServerMessage(msg) {
  switch (msg.type) {
    case "room_state": {
      roomState = msg;
      if (msg.race_started_epoch_ms) {
        serverOffsetMs = Date.now() - msg.race_started_epoch_ms - (msg.elapsed_ms || 0);
      }
      if (msg.phase === "COUNTDOWN" && typeof msg.countdown_remaining_ms === "number") {
        countdownDeadlineLocalMs = Date.now() + msg.countdown_remaining_ms;
      }
      if (msg.chess) {
        chessClockSyncedAtMs = performance.now();
      }

      const phaseChanged = msg.phase !== lastPhase;
      if (
        phaseChanged &&
        (msg.phase === "LOBBY" || msg.phase === "TEAM_ASSIGNMENT" || msg.phase === "PAGE_PICK")
      ) {
        raceView.reset();
        minimapUserToggled = false;
        lastChessTurnAnnouncementKey = "";
        announcedOwnLowTime = false;
      }
      if (
        phaseChanged &&
        (msg.phase === "LOBBY" ||
          (msg.phase === "PAGE_PICK" && (lastPhase === "REVEAL" || lastPhase === "COUNTDOWN")))
      ) {
        document.getElementById("pick-search-input").value = "";
        document.getElementById("solo-start-input").value = "";
        document.getElementById("solo-target-input").value = "";
        pickPreviews.reset();
      }
      if (phaseChanged && msg.phase !== "PAGE_PICK") {
        window.clearTimeout(draftPickDebounce);
        draftPickDebounce = null;
        window.clearTimeout(viewerPreviewDebounce);
        viewerPreviewDebounce = null;
        lastSentDraftTitle = "";
        lastViewerDraftTitle = "";
        lastPickRoleWasDriver = false;
        closeAllComboboxes();
      }
      if (phaseChanged && msg.phase !== "COUNTDOWN") {
        countdownPreviews.reset();
      }
      if (phaseChanged && !isRacePhase(msg.phase)) {
        routePreviewPopover.close();
        closeDriverHandoffMenu();
        raceView.targetMatches.reset();
      }
      if (phaseChanged && msg.phase !== "REVEAL") {
        clearRevealCelebration({
          headerEl: document.getElementById("reveal-header"),
          confettiEl: document.getElementById("reveal-confetti"),
          trophyEl: document.getElementById("reveal-trophy"),
        });
      }

      const justEnteredReveal = phaseChanged && msg.phase === "REVEAL";
      lastPhase = msg.phase;
      renderRoomState(msg, { justEnteredReveal });
      break;
    }
    case "own_article":
      raceView.renderOwnArticle(msg);
      break;
    case "link_states_update":
      raceView.handleLinkStatesUpdate(msg);
      break;
    case "teammate_scroll":
      raceView.applyTeammateScroll(msg.scroll_ratio);
      break;
    case "teammate_link_ping":
      raceView.handleTeammateLinkPing(msg);
      break;
    case "drama_alert":
      raceView.showDramaAlert(msg);
      break;
    case "player_joined": {
      const joinedText = `${msg.nickname || "A player"} joined ${msg.team_name || "the match"}`;
      const announcer = document.getElementById("sr-live-announcer");
      if (announcer) {
        announcer.textContent = joinedText;
      }
      if (activeViewName === "race") {
        raceView.showJoinToast(joinedText);
      } else {
        showStatus(joinedText, { autoHideMs: 3500 });
      }
      break;
    }
    case "room_ended":
      hasEnded = true;
      document.title = DEFAULT_DOCUMENT_TITLE;
      raceView.clearPendingAction();
      raceView.targetMatches.reset();
      closeAllComboboxes();
      routePreviewPopover.close();
      closeDriverHandoffMenu();
      document.getElementById("ended-reason").textContent =
        msg.reason || "The host left and the room was closed.";
      showView("ended");
      break;
    case "error":
      raceView.clearPendingAction();
      handleError(msg);
      break;
    default:
      break;
  }
}

function handleError(msg) {
  const phase = roomState?.phase;
  if (!roomState || views.join.hidden === false) {
    const errEl = document.getElementById("room-join-error");
    if (msg.code === "JOIN_TIMEOUT" && !errEl.hidden && errEl.textContent) {
      return;
    }
    errEl.textContent = msg.message;
    errEl.hidden = false;
    showView("join");
    return;
  }
  if (phase === "TEAM_ASSIGNMENT") {
    const teamErr = document.getElementById("lobby-team-error");
    teamErr.textContent = msg.message;
    teamErr.hidden = false;
    return;
  }
  if (phase === "PAGE_PICK") {
    const pickErr = document.getElementById("pick-error");
    pickErr.textContent = msg.message;
    pickErr.hidden = false;
    return;
  }
  if (phase === "RACING" || phase === "FINISHED_CONTINUE" || phase === "WINNER_DECLARED") {
    raceView.showPaneError(msg.message);
    return;
  }
  showStatus(msg.message, { autoHideMs: 4000 });
}

function syncHeaderPlayerIdentity(state) {
  const pill = document.getElementById("header-player-pill");
  if (!pill) return;
  const nickname = state?.self?.nickname || "";
  if (nickname) {
    pill.textContent = nickname;
    pill.title = `Playing as ${nickname}`;
    pill.hidden = false;
  } else {
    pill.textContent = "";
    pill.hidden = true;
  }
}

function renderRoomState(state, { justEnteredReveal = false } = {}) {
  syncHeaderPlayerIdentity(state);
  if (state.phase !== "RACING") {
    document.title = DEFAULT_DOCUMENT_TITLE;
  }
  if (state.phase === "ENDED") {
    hasEnded = true;
    document.getElementById("ended-reason").textContent = state.end_reason || "Game over.";
    showView("ended");
    return;
  }

  if (state.phase === "LOBBY" || state.phase === "TEAM_ASSIGNMENT") {
    showView("lobby");
    renderLobby(state);
    return;
  }

  if (state.phase === "PAGE_PICK") {
    showView("pick");
    renderPagePick(state);
    return;
  }

  if (state.phase === "COUNTDOWN") {
    showView("countdown");
    renderCountdown(state);
    return;
  }

  if (isRacePhase(state.phase)) {
    // Un-hide #view-race BEFORE rendering trace so SVG getComputedTextLength() measures live layout
    showView("race");
    syncDefaultMinimapForViewport();
    renderRaceHud(state);
    return;
  }

  if (state.phase === "REVEAL") {
    showView("reveal");
    renderReveal(state, { animateCelebration: justEnteredReveal });
  }
}

function createPlayerChip(player, { isDriver = false, isSelf = false } = {}) {
  const li = document.createElement("li");
  li.className = isSelf ? "player-chip is-self" : "player-chip";

  const avatar = document.createElement("span");
  avatar.className = "player-avatar";
  avatar.setAttribute("aria-hidden", "true");
  const initial = (player.nickname || "?").trim().charAt(0) || "?";
  avatar.textContent = initial.toUpperCase();
  li.appendChild(avatar);

  const name = document.createElement("span");
  name.textContent = player.nickname;
  li.appendChild(name);

  if (isSelf) {
    const you = document.createElement("span");
    you.className = "tag-badge tag-self";
    you.textContent = "you";
    li.appendChild(you);
  }

  if (isDriver) {
    const drv = document.createElement("span");
    drv.className = "tag-badge tag-driver";
    drv.textContent = "Driver";
    li.appendChild(drv);
  }
  if (player.is_host) {
    const badge = document.createElement("span");
    badge.className = "tag-badge";
    badge.textContent = "Host";
    li.appendChild(badge);
  }
  if (!player.connected) {
    const off = document.createElement("span");
    off.className = "tag-badge tag-offline";
    off.textContent = "Offline";
    li.appendChild(off);
  }
  return li;
}

function renderLobby(state) {
  const isAssign = state.phase === "TEAM_ASSIGNMENT";
  document.getElementById("lobby-phase-label").textContent = isAssign
    ? "Teams"
    : "Lobby";
  const modeBadgeEl = document.getElementById("lobby-mode-badge");
  if (modeBadgeEl) {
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
  document.getElementById("lobby-player-count").textContent = String(state.players.length);

  const rosterList = document.getElementById("lobby-player-list");
  rosterList.textContent = "";
  for (const player of state.players) {
    rosterList.appendChild(
      createPlayerChip(player, { isSelf: player.player_id === state.self.player_id })
    );
  }

  const assignSection = document.getElementById("team-assignment-section");
  const rosterSection = document.getElementById("lobby-roster-section");
  assignSection.hidden = !isAssign;
  rosterSection.hidden = isAssign;

  const lobbyTeamErr = document.getElementById("lobby-team-error");
  if (!isAssign) {
    lobbyTeamErr.hidden = true;
    lobbyTeamErr.textContent = "";
  }

  if (isAssign) {
    const isHost = Boolean(state.self.is_host);
    const teamCardSlots = [
      {
        tid: "A",
        list: document.getElementById("assign-team-a"),
        heading: document.getElementById("assign-team-a-heading"),
        editWrap: document.getElementById("team-a-name-edit"),
        nameInput: document.getElementById("team-a-name-input"),
        details: document.getElementById("team-a-details"),
        badge: document.getElementById("team-a-details-badge"),
        linkInput: document.getElementById("team-a-link-input"),
        notesInput: document.getElementById("team-a-notes-input"),
        preview: document.getElementById("team-a-info-preview"),
      },
      {
        tid: "B",
        list: document.getElementById("assign-team-b"),
        heading: document.getElementById("assign-team-b-heading"),
        editWrap: document.getElementById("team-b-name-edit"),
        nameInput: document.getElementById("team-b-name-input"),
        details: document.getElementById("team-b-details"),
        badge: document.getElementById("team-b-details-badge"),
        linkInput: document.getElementById("team-b-link-input"),
        notesInput: document.getElementById("team-b-notes-input"),
        preview: document.getElementById("team-b-info-preview"),
      },
    ];

    for (const slot of teamCardSlots) {
      slot.list.textContent = "";
      const team = state.teams[slot.tid];

      slot.heading.textContent = team.name;
      slot.heading.hidden = isHost;
      slot.editWrap.hidden = !isHost;
      slot.details.hidden = !isHost;

      if (isHost) {
        if (document.activeElement !== slot.nameInput) {
          slot.nameInput.value = team.name;
        }
        if (document.activeElement !== slot.linkInput) {
          slot.linkInput.value = team.meeting_url || "";
        }
        if (document.activeElement !== slot.notesInput) {
          slot.notesInput.value = team.notes || "";
        }
        const hasExtras = Boolean(team.meeting_url || team.notes);
        slot.badge.textContent = hasExtras ? "saved" : "optional";
        slot.badge.classList.toggle("is-saved", hasExtras);
        slot.preview.hidden = true;
        slot.preview.textContent = "";
      } else {
        renderTeamInfoPreview(slot.preview, team);
      }

      const members = state.players.filter((p) => p.team_id === slot.tid);
      for (const m of members) {
        slot.list.appendChild(
          createPlayerChip(m, {
            isDriver: team.driver_player_id === m.player_id,
            isSelf: m.player_id === state.self.player_id,
          })
        );
      }
    }
  }

  const hostControls = document.getElementById("lobby-host-controls");
  const waitingHost = document.getElementById("lobby-waiting-host");
  const btnAssign = document.getElementById("btn-assign-teams");
  const btnReshuffle = document.getElementById("btn-reshuffle-teams");
  const btnConfirm = document.getElementById("btn-confirm-teams");

  const connectedCount = state.players.filter((p) => p.connected).length;
  const lobbyHint = document.getElementById("lobby-hint");
  if (lobbyHint) {
    if (connectedCount < 2) {
      lobbyHint.textContent = "Waiting for at least 2 players.";
      lobbyHint.hidden = false;
    } else if (state.self.is_host) {
      lobbyHint.textContent = "Ready — assign teams when everyone's in.";
      lobbyHint.hidden = false;
    } else {
      lobbyHint.hidden = true;
    }
  }

  hostControls.hidden = !state.self.is_host;
  waitingHost.hidden = state.self.is_host;
  waitingHost.textContent = isAssign
    ? "Waiting for the host to confirm teams…"
    : "Waiting for the host to assign teams…";

  btnAssign.hidden = isAssign;
  btnAssign.disabled = connectedCount < 2;
  btnReshuffle.hidden = !isAssign;
  btnConfirm.hidden = !isAssign;
}

function renderTeamInfoPreview(container, team) {
  container.textContent = "";
  const safeUrl = safeHttpUrl(team?.meeting_url);
  const notes = team?.notes || "";
  if (!safeUrl && !notes) {
    container.hidden = true;
    return;
  }
  if (safeUrl) {
    const link = document.createElement("a");
    link.className = "team-call-link";
    link.href = safeUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "Join Team Call ↗";
    container.appendChild(link);
  }
  if (notes) {
    const noteEl = document.createElement("p");
    noteEl.className = "team-notes-text";
    noteEl.textContent = notes;
    container.appendChild(noteEl);
  }
  container.hidden = false;
}

function renderPagePick(state) {
  const isSolo = state.mode === "solo";
  document.getElementById("two-team-picker").hidden = isSolo;
  document.getElementById("solo-picker").hidden = !isSolo;
  document.getElementById("pick-error").hidden = true;

  const pills = document.getElementById("pick-status-pills");
  pills.textContent = "";

  if (isSolo) {
    document.getElementById("pick-kicker").textContent = "Solo Run";
    document.getElementById("pick-heading").textContent = "Pick Start & Target articles";
    document.getElementById("pick-driver-badge").hidden = true;
    document.getElementById("pick-driver-prompt").hidden = true;
    return;
  }

  document.getElementById("pick-kicker").textContent =
    state.teams[state.self.team_id]?.name || "Page Selection";
  document.getElementById("pick-heading").textContent = "Pick a secret article";

  for (const tid of ["A", "B"]) {
    const team = state.teams[tid];
    const pill = document.createElement("span");
    pill.className = `status-pill ${team.has_picked ? "ready" : ""}`;
    pill.textContent = `${team.name}: ${team.has_picked ? "Locked ✓" : "Picking…"}`;
    pills.appendChild(pill);
  }

  const ownTeam = state.teams[state.self.team_id];
  const pickTeamInfo = document.getElementById("pick-team-info");
  const pickTeamLink = document.getElementById("pick-team-link");
  const pickTeamNotes = document.getElementById("pick-team-notes");
  const ownSafeUrl = safeHttpUrl(ownTeam?.meeting_url);
  const ownNotes = ownTeam?.notes || "";
  if (ownSafeUrl) {
    pickTeamLink.href = ownSafeUrl;
    pickTeamLink.hidden = false;
  } else {
    pickTeamLink.hidden = true;
  }
  if (ownNotes) {
    pickTeamNotes.textContent = ownNotes;
    pickTeamNotes.hidden = false;
  } else {
    pickTeamNotes.textContent = "";
    pickTeamNotes.hidden = true;
  }
  pickTeamInfo.hidden = !ownSafeUrl && !ownNotes;

  const canPick = state.self.is_driver;
  if (!canPick) {
    twoTeamCombo.closeAndAbort();
  }
  const pickInput = document.getElementById("pick-search-input");
  pickInput.disabled = !canPick;
  document.getElementById("btn-random-pick").disabled = !canPick;
  document.getElementById("btn-lock-pick").disabled = !canPick;
  document.getElementById("pick-driver-badge").hidden = !canPick;
  document.getElementById("pick-driver-prompt").hidden = !canPick || Boolean(ownTeam?.has_picked);
  const viewerNoteEl = document.getElementById("pick-viewer-note");
  const driverPlayer = state.players.find((p) => p.player_id === ownTeam?.driver_player_id);
  viewerNoteEl.textContent = driverPlayer
    ? `Waiting for ${driverPlayer.nickname} (Driver) to pick and lock in.`
    : "Your team's Driver locks in the pick.";
  viewerNoteEl.hidden = canPick || Boolean(ownTeam?.has_picked);

  const lockedBanner = document.getElementById("pick-locked-banner");
  if (ownTeam?.picked_display_title) {
    window.clearTimeout(viewerPreviewDebounce);
    viewerPreviewDebounce = null;
    lastViewerDraftTitle = "";
    lastSentDraftTitle = "";
    lockedBanner.textContent =
      `Locked in: "${ownTeam.picked_display_title}". Waiting for the other team…`;
    lockedBanner.hidden = false;
    pickPreviews.syncLockedTeamPick(ownTeam.picked_display_title, {
      canPick,
      currentInputValue: pickInput.value,
    });
  } else {
    lockedBanner.hidden = true;
    const serverDraft = ownTeam?.draft_pick_title || "";
    if (canPick) {
      window.clearTimeout(viewerPreviewDebounce);
      viewerPreviewDebounce = null;
      lastViewerDraftTitle = "";
      if (!lastPickRoleWasDriver) {
        lastSentDraftTitle = serverDraft;
        if (
          !pickInput.value.trim() &&
          serverDraft &&
          document.activeElement !== pickInput &&
          !draftPickDebounce
        ) {
          pickInput.value = serverDraft;
          void pickPreviews.showForTitle("twoTeam", serverDraft);
        }
      }
    } else {
      window.clearTimeout(draftPickDebounce);
      draftPickDebounce = null;
      lastSentDraftTitle = "";
      pickInput.value = serverDraft;
      if (!serverDraft) {
        window.clearTimeout(viewerPreviewDebounce);
        viewerPreviewDebounce = null;
        lastViewerDraftTitle = "";
        pickPreviews.handleInputEdit("twoTeam", "");
      } else if (serverDraft !== lastViewerDraftTitle) {
        lastViewerDraftTitle = serverDraft;
        window.clearTimeout(viewerPreviewDebounce);
        pickPreviews.handleInputEdit("twoTeam", serverDraft);
        viewerPreviewDebounce = window.setTimeout(() => {
          viewerPreviewDebounce = null;
          if (
            roomState?.phase === "PAGE_PICK" &&
            !roomState.self?.is_driver &&
            !roomState.teams?.[roomState.self?.team_id]?.picked_display_title
          ) {
            void pickPreviews.showForTitle("twoTeam", serverDraft);
          }
        }, 450);
      }
    }
  }
  lastPickRoleWasDriver = canPick;
}

function renderCountdown(state) {
  const isSolo = state.mode === "solo";
  document.getElementById("countdown-kicker").textContent = isSolo
    ? "Solo Run"
    : "Coin Flip";
  countdownPreviews.render(state.start_title, state.target_title);
  updateCountdownDisplay();
}

function updateCountdownDisplay() {
  if (!roomState || roomState.phase !== "COUNTDOWN") return;
  const remaining = Math.max(0, Math.ceil((countdownDeadlineLocalMs - Date.now()) / 1000));
  const nextText = remaining > 0 ? String(remaining) : "GO!";
  const el = document.getElementById("countdown-number");
  if (el.textContent !== nextText) {
    el.textContent = nextText;
  }
}

function renderOwnTraceStats(teamId, team) {
  const badge = document.getElementById("minimap-own-badge");
  badge.textContent = team.name;
  badge.title = team.name;
  badge.className = `team-badge ${teamId === "A" ? "team-a-bg" : "team-b-bg"}`;
  const hopWord = team.active_hops === 1 ? "hop" : "hops";
  document.getElementById("hops-own").textContent = `${team.active_hops} ${hopWord}`;
  document.getElementById("stats-own").textContent =
    `${team.total_moves} moves · ${team.rollback_count} back`;
  const finishEl = document.getElementById("finish-own");
  if (team.finished_at_ms != null) {
    finishEl.textContent = `✓ ${formatMs(team.finished_at_ms)}`;
    finishEl.hidden = false;
  } else {
    finishEl.hidden = true;
  }
}

function syncDriverMenuAndFollowControls({ isSolo, isDriver, canNavigate, teammates }) {
  const staticRoleBadge = document.getElementById("own-role-badge");
  const showDriverMenu = Boolean(!isSolo && isDriver && teammates.length > 0);
  const showFollowBtn = Boolean(!isSolo && !isDriver && canNavigate);

  if (showDriverMenu) {
    staticRoleBadge.hidden = true;
    driverMenuWrapEl.hidden = false;

    const sig = teammates.map((m) => `${m.player_id}:${m.nickname}`).join("|");
    if (sig !== lastHandoffSignature) {
      const focusedPlayerId = driverHandoffMenuEl.contains(document.activeElement)
        ? document.activeElement?.getAttribute("data-player-id")
        : null;
      lastHandoffSignature = sig;
      driverHandoffMenuEl.textContent = "";

      const header = document.createElement("div");
      header.className = "hud-dropdown-label";
      header.textContent = "Pass Driver to";
      driverHandoffMenuEl.appendChild(header);

      for (const mate of teammates) {
        const itemBtn = document.createElement("button");
        itemBtn.type = "button";
        itemBtn.className = "hud-dropdown-item";
        itemBtn.dataset.playerId = mate.player_id;
        itemBtn.textContent = mate.nickname;
        itemBtn.addEventListener("click", () => {
          closeDriverHandoffMenu({ restoreFocus: true });
          sendMessage({ type: "team_handoff_driver", target_player_id: mate.player_id });
        });
        driverHandoffMenuEl.appendChild(itemBtn);
      }

      if (focusedPlayerId && !driverHandoffMenuEl.hidden) {
        const match =
          driverHandoffMenuEl.querySelector(
            `.hud-dropdown-item[data-player-id="${CSS.escape(focusedPlayerId)}"]`
          ) || driverHandoffMenuEl.querySelector(".hud-dropdown-item");
        match?.focus({ preventScroll: true });
      }
    }
  } else {
    const focusWasInsideMenu = Boolean(
      driverMenuWrapEl && driverMenuWrapEl.contains(document.activeElement)
    );
    closeDriverHandoffMenu();
    lastHandoffSignature = "";
    driverMenuWrapEl.hidden = true;
    staticRoleBadge.hidden = false;
    if (focusWasInsideMenu) {
      queueMicrotask(() => {
        const fallback = !followDriverBtnEl.hidden
          ? followDriverBtnEl
          : document.getElementById("own-scroll");
        fallback?.focus({ preventScroll: true });
      });
    }
  }

  followDriverBtnEl.hidden = !showFollowBtn;
  followDriverBtnEl.setAttribute("aria-pressed", String(raceView.followDriverScroll));
}

function renderRivalTelemetry(state, ownTeam, oppTeamId, oppTeam, isSolo) {
  const rivalEl = document.getElementById("rival-telemetry");
  if (isSolo || !oppTeam) {
    rivalEl.hidden = true;
    return;
  }
  rivalEl.hidden = false;

  const badgeEl = document.getElementById("rival-badge");
  badgeEl.textContent = oppTeam.name;
  badgeEl.title = oppTeam.name;
  badgeEl.className = `team-badge ${oppTeamId === "A" ? "team-a-bg" : "team-b-bg"}`;

  const hopWord = oppTeam.active_hops === 1 ? "hop" : "hops";
  const moveWord = oppTeam.total_moves === 1 ? "move" : "moves";
  const hopsText = `${oppTeam.active_hops} ${hopWord}`;
  const movesText = `${oppTeam.total_moves} ${moveWord} · ${oppTeam.rollback_count} back`;
  const paceText = formatPaceMs(oppTeam.avg_move_ms);

  document.getElementById("rival-hops").textContent = hopsText;
  document.getElementById("rival-moves").textContent = movesText;
  document.getElementById("rival-pace").textContent = paceText;

  const currentPageEl = document.getElementById("rival-current-page");
  const isOpenChessRacing =
    isChessMode(state) && state.chess?.visibility === "open" && state.phase === "RACING";
  let disclosedTitle = "";
  if (
    (ownTeam?.finished_at_ms != null && oppTeam.finished_at_ms == null) ||
    isOpenChessRacing
  ) {
    const activeOppNode = (oppTeam.nodes || []).find(
      (n) => n.node_id === oppTeam.current_node_id || n.status === "active"
    );
    disclosedTitle = activeOppNode?.display_title || activeOppNode?.canonical_title || "";
  }
  if (disclosedTitle) {
    currentPageEl.textContent = `· On: ${disclosedTitle}`;
    currentPageEl.title = `Currently on ${disclosedTitle}`;
    currentPageEl.hidden = false;
  } else {
    currentPageEl.textContent = "";
    currentPageEl.hidden = true;
  }

  const backWord = oppTeam.rollback_count === 1 ? "time back" : "times back";
  const paceSpoken = paceText === "—" ? "no moves yet" : `pace ${paceText}`;
  const pageSpoken = disclosedTitle ? `, currently on ${disclosedTitle}` : "";
  rivalEl.setAttribute(
    "aria-label",
    `${oppTeam.name}: ${hopsText}, ${oppTeam.total_moves} ${moveWord}, ${oppTeam.rollback_count} ${backWord}, ${paceSpoken}${pageSpoken}`
  );
}

function formatChessLastMoveText(state, chess) {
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

function renderChessTurnBanner(state, ownTeamId, oppTeamId, ownTeam, oppTeam) {
  const bannerEl = document.getElementById("chess-turn-banner");
  const indicatorEl = document.getElementById("chess-turn-indicator");
  const headlineEl = document.getElementById("chess-turn-headline");
  const subEl = document.getElementById("chess-turn-sub");
  const lastMoveEl = document.getElementById("chess-turn-last-move");
  if (!bannerEl) return;

  const isChess = isChessMode(state) && Boolean(state.chess) && state.phase === "RACING";
  if (!isChess) {
    bannerEl.hidden = true;
    document.title = DEFAULT_DOCUMENT_TITLE;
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
  if (turnKey !== lastChessTurnAnnouncementKey) {
    lastChessTurnAnnouncementKey = turnKey;
    const turnAnnouncer = document.getElementById("sr-turn-announcer");
    if (turnAnnouncer) {
      turnAnnouncer.textContent = lastMoveText ? `${lastMoveText}. ${headline}.` : `${headline}.`;
    }
  }
}

function renderChessClocks(state) {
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
    syncedAtMs: chessClockSyncedAtMs,
    nowMs: performance.now(),
    isRunning: state.phase === "RACING",
    moveInFlight: Boolean(chess.move_in_flight) || raceView.pendingActionNodeId !== null,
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
      if (isLow && ms > 0 && !announcedOwnLowTime) {
        announcedOwnLowTime = true;
        const turnAnnouncer = document.getElementById("sr-turn-announcer");
        if (turnAnnouncer) {
          turnAnnouncer.textContent = "Low time: 15 seconds remaining.";
        }
      } else if (!isLow) {
        announcedOwnLowTime = false;
      }
    }
  }
  return true;
}

function renderRaceHud(state) {
  const isSolo = state.mode === "solo";
  const isChess = isChessMode(state);
  const hudStartEl = document.getElementById("hud-start-title");
  const hudTargetEl = document.getElementById("hud-target-title");
  hudStartEl.textContent = state.start_title || "—";
  hudStartEl.title = state.start_title || "";
  hudTargetEl.textContent = state.target_title || "—";
  hudTargetEl.title = state.target_title || "";

  routePreviewPopover.setRouteTitles(state.start_title, state.target_title);
  raceView.targetMatches.setTargetTitle(state.target_title || "");

  const ownTeamId = state.self.team_id || "A";
  const oppTeamId = ownTeamId === "A" ? "B" : "A";
  const ownTeam = state.teams[ownTeamId];
  const oppTeam = !isSolo ? state.teams[oppTeamId] : null;

  renderOwnTraceStats(ownTeamId, ownTeam);
  renderRivalTelemetry(state, ownTeam, oppTeamId, oppTeam, isSolo);
  renderChessTurnBanner(state, ownTeamId, oppTeamId, ownTeam, oppTeam);

  const isOwnTurn = !isChess || state.chess?.active_turn_team_id === ownTeamId;
  const isRaceActive =
    (state.phase === "RACING" && (!isChess || ownTeam?.finished_at_ms == null)) ||
    (state.phase === "FINISHED_CONTINUE" && state.winner_team_id !== ownTeamId);
  const canNavigate = isRaceActive && isOwnTurn;

  raceView.setPermissions({
    isDriver: state.self.is_driver,
    canNavigate,
    isRaceActive,
    isChess,
    isOwnTurn,
    isSolo,
  });
  raceView.syncTeamContext({
    ownTeamId,
    oppTeamId,
    isSolo,
    oppFinished: Boolean(oppTeam && oppTeam.finished_at_ms != null),
    oppFinishedAtMs: oppTeam?.finished_at_ms ?? null,
    activeHops: ownTeam?.active_hops,
    currentNodeId: ownTeam?.current_node_id,
  });

  const teammates = state.players.filter(
    (p) => p.team_id === ownTeamId && p.connected && p.player_id !== state.self.player_id
  );
  syncDriverMenuAndFollowControls({
    isSolo,
    isDriver: state.self.is_driver,
    canNavigate: isRaceActive,
    teammates,
  });

  // Read-only Team Call Link & Note chips in Race HUD (hidden completely when unset)
  const hudTeamInfo = document.getElementById("hud-team-info");
  const hudTeamLink = document.getElementById("hud-team-link");
  const hudNotesWrap = document.getElementById("hud-team-notes-wrap");
  const hudNotesText = document.getElementById("hud-team-notes-text");
  const raceSafeUrl = !isSolo ? safeHttpUrl(ownTeam?.meeting_url) : null;
  const raceNotes = !isSolo ? ownTeam?.notes || "" : "";
  if (raceSafeUrl) {
    hudTeamLink.href = raceSafeUrl;
    hudTeamLink.hidden = false;
  } else {
    hudTeamLink.hidden = true;
  }
  if (raceNotes) {
    hudNotesText.textContent = raceNotes;
    hudNotesWrap.hidden = false;
  } else {
    hudNotesText.textContent = "";
    hudNotesWrap.open = false;
    hudNotesWrap.hidden = true;
  }
  hudTeamInfo.hidden = !raceSafeUrl && !raceNotes;

  // Winner / Runner-up continue banner
  const winnerBanner = document.getElementById("winner-banner");
  const winnerText = document.getElementById("winner-banner-text");
  const runnerUpActions = document.getElementById("runner-up-actions");
  const continuingActions = document.getElementById("continuing-actions");

  if (state.phase === "WINNER_DECLARED" || state.phase === "FINISHED_CONTINUE") {
    const winnerTeam = state.teams[state.winner_team_id];
    const isRunnerUpDriver = state.self.is_driver && ownTeamId !== state.winner_team_id;
    winnerBanner.hidden = false;
    const winHopWord = winnerTeam.active_hops === 1 ? "hop" : "hops";
    const winMoveWord = winnerTeam.total_moves === 1 ? "move" : "moves";
    winnerText.textContent =
      state.phase === "WINNER_DECLARED"
        ? `${winnerTeam.name} reached "${state.target_title}" in ${formatMs(winnerTeam.finished_at_ms)} (${winnerTeam.active_hops} ${winHopWord}, ${winnerTeam.total_moves} ${winMoveWord})!`
        : `${winnerTeam.name} won! The other team is still finishing—paths unlock when they're done.`;
    runnerUpActions.hidden = !(state.phase === "WINNER_DECLARED" && isRunnerUpDriver);
    continuingActions.hidden = !(state.phase === "FINISHED_CONTINUE" && isRunnerUpDriver);
  } else {
    winnerBanner.hidden = true;
  }

  renderLiveTraces(state);
  updateTimers();
}

function renderLiveTraces(state) {
  if (!state) return;
  const ownTeamId = state.self.team_id || "A";
  const oppTeamId = ownTeamId === "A" ? "B" : "A";
  const ownTeam = state.teams[ownTeamId];
  if (!ownTeam) return;
  const isChess = isChessMode(state);
  const isOwnTurn = !isChess || state.chess?.active_turn_team_id === ownTeamId;
  const canNavigate =
    (state.phase === "RACING" && (!isChess || ownTeam.finished_at_ms == null)) ||
    (state.phase === "FINISHED_CONTINUE" && state.winner_team_id !== ownTeamId);
  const canRollback = Boolean(state.self.is_driver && canNavigate && isOwnTurn);

  renderTraceSvg(document.getElementById("minimap-own"), ownTeam.nodes, {
    showLabels: true,
    compact: true,
    teamColor: ownTeamId === "A" ? "#1d4ed8" : "#c2410c",
    onRollbackToNode: canRollback ? (ancestorId) => raceView.requestRollback(ancestorId) : null,
    targetTitle: state.target_title,
    inspectorEl: document.getElementById("inspector-own"),
    floatingInspector: true,
  });

  const rivalBox = document.getElementById("minimap-rival-box");
  const oppTeam = state.teams?.[oppTeamId];
  const showOpenRivalTrace = Boolean(
    rivalBox &&
      isChess &&
      state.chess?.visibility === "open" &&
      state.phase === "RACING" &&
      oppTeam
  );
  if (rivalBox) {
    rivalBox.hidden = !showOpenRivalTrace;
  }
  document
    .getElementById("minimap-panel")
    ?.setAttribute(
      "aria-label",
      showOpenRivalTrace ? "Team branching traces" : "Your team branching trace"
    );
  if (showOpenRivalTrace && oppTeam) {
    const rivalBadge = document.getElementById("minimap-rival-badge");
    if (rivalBadge) {
      rivalBadge.textContent = oppTeam.name;
      rivalBadge.className = `team-badge ${oppTeamId === "A" ? "team-a-bg" : "team-b-bg"}`;
    }
    const hopWord = oppTeam.active_hops === 1 ? "hop" : "hops";
    document.getElementById("hops-rival-trace").textContent = `${oppTeam.active_hops} ${hopWord}`;
    document.getElementById("stats-rival-trace").textContent =
      `${oppTeam.total_moves} moves · ${oppTeam.rollback_count} back`;
    renderTraceSvg(document.getElementById("minimap-rival"), oppTeam.nodes, {
      showLabels: true,
      compact: true,
      teamColor: oppTeamId === "A" ? "#1d4ed8" : "#c2410c",
      onRollbackToNode: null,
      targetTitle: state.target_title,
      inspectorEl: document.getElementById("inspector-rival"),
      floatingInspector: true,
    });
  }
}

function isRacePhase(phase) {
  return phase === "RACING" || phase === "WINNER_DECLARED" || phase === "FINISHED_CONTINUE";
}

let traceResizeRaf = 0;
window.addEventListener("resize", () => {
  if (traceResizeRaf) return;
  traceResizeRaf = window.requestAnimationFrame(() => {
    traceResizeRaf = 0;
    if (roomState && isRacePhase(roomState.phase)) {
      renderLiveTraces(roomState);
    } else if (roomState && roomState.phase === "REVEAL") {
      for (const host of document.querySelectorAll("#reveal-trees-grid .reveal-svg-host")) {
        updateTraceScrollFades(host);
      }
    }
  });
});

function updateTimers() {
  if (!roomState) return;
  if (roomState.phase === "COUNTDOWN") {
    updateCountdownDisplay();
    return;
  }
  if (!isRacePhase(roomState.phase)) {
    return;
  }
  if (renderChessClocks(roomState)) {
    return;
  }

  const liveElapsedMs = roomState.race_started_epoch_ms
    ? Math.max(0, Date.now() - roomState.race_started_epoch_ms - serverOffsetMs)
    : roomState.elapsed_ms || 0;

  const winner = roomState.winner_team_id ? roomState.teams?.[roomState.winner_team_id] : null;
  const clockMs = winner && winner.finished_at_ms != null ? winner.finished_at_ms : liveElapsedMs;
  const clockEl = document.getElementById("race-clock");
  const clockText = formatMs(clockMs);
  if (clockEl.textContent !== clockText) {
    clockEl.textContent = clockText;
  }
  clockEl.classList.toggle("is-stopped", Boolean(winner));

  const capEl = document.getElementById("hud-time-cap");
  if (roomState.time_limit_seconds && !winner) {
    const remMs = Math.max(0, roomState.time_limit_seconds * 1000 - liveElapsedMs);
    capEl.textContent = `Left ${formatMs(remMs)}`;
    capEl.hidden = false;
  } else {
    capEl.hidden = true;
  }
}

function renderReveal(state, { animateCelebration = false } = {}) {
  const headline = document.getElementById("reveal-headline");
  const outcomeDetail = document.getElementById("reveal-outcome-detail");
  const routeSummary = document.getElementById("reveal-route-summary");
  const crossingsSummary = document.getElementById("reveal-crossings-summary");
  const playAgainBtn = document.getElementById("btn-play-again");

  document.title = DEFAULT_DOCUMENT_TITLE;

  const isChess = isChessMode(state);
  const chessOutcome = state.chess?.outcome || null;
  if (isChess && chessOutcome === "draw") {
    headline.textContent = "Draw";
  } else if (isChess && chessOutcome === "win_on_time" && state.winner_team_id && state.teams[state.winner_team_id]) {
    headline.textContent = `${state.teams[state.winner_team_id].name} wins on time`;
  } else if (isChess && state.winner_team_id && state.teams[state.winner_team_id]) {
    const winner = state.teams[state.winner_team_id];
    const moveWord = winner.total_moves === 1 ? "move" : "moves";
    headline.textContent = `${winner.name} wins in ${winner.total_moves} ${moveWord}`;
  } else if (state.winner_team_id && state.teams[state.winner_team_id]) {
    headline.textContent = `${state.teams[state.winner_team_id].name} Wins!`;
  } else {
    headline.textContent = "Time's up — Results";
  }

  if (outcomeDetail) {
    if (isChess && state.end_reason) {
      outcomeDetail.textContent = state.end_reason;
      outcomeDetail.hidden = false;
    } else {
      outcomeDetail.textContent = "";
      outcomeDetail.hidden = true;
    }
  }
  routeSummary.textContent = `Route: ${state.start_title || "?"} → ${state.target_title || "?"}`;
  playAgainBtn.hidden = !state.self.is_host;

  triggerRevealCelebration({
    headerEl: document.getElementById("reveal-header"),
    confettiEl: document.getElementById("reveal-confetti"),
    trophyEl: document.getElementById("reveal-trophy"),
    winnerTeamId: state.winner_team_id || null,
    animate: animateCelebration && Boolean(state.winner_team_id),
  });

  renderRevealView(
    state,
    document.getElementById("reveal-awards"),
    document.getElementById("reveal-trees-grid"),
    crossingsSummary
  );
}

function broadcastDraftPick(rawTitle, { immediate = false } = {}) {
  const canSendDraft = () =>
    Boolean(
      roomState &&
        roomState.phase === "PAGE_PICK" &&
        isTwoTeamMode(roomState) &&
        roomState.self?.is_driver &&
        !roomState.teams?.[roomState.self.team_id]?.has_picked
    );

  if (!canSendDraft()) return;

  const cleaned = String(rawTitle || "")
    .trim()
    .replace(/\s+/g, " ")
    .slice(0, 200);

  const dispatch = () => {
    draftPickDebounce = null;
    if (!canSendDraft()) return;
    if (cleaned === lastSentDraftTitle) return;
    if (sendMessage({ type: "pick_draft", title: cleaned })) {
      lastSentDraftTitle = cleaned;
    }
  };

  window.clearTimeout(draftPickDebounce);
  draftPickDebounce = null;
  if (immediate) {
    dispatch();
  } else {
    draftPickDebounce = window.setTimeout(dispatch, 300);
  }
}

/* WAI-ARIA 1.2 Combobox Autocomplete Helper */
function attachAutocomplete(inputEl, listEl, { previewSlot = null } = {}) {
  let debounceTimer = null;
  let blurTimer = null;
  let activeController = null;
  let activeIndex = -1;

  function closeListbox() {
    listEl.hidden = true;
    activeIndex = -1;
    inputEl.setAttribute("aria-expanded", "false");
    inputEl.removeAttribute("aria-activedescendant");
  }

  function closeAndAbort() {
    window.clearTimeout(debounceTimer);
    debounceTimer = null;
    window.clearTimeout(blurTimer);
    blurTimer = null;
    if (activeController) {
      activeController.abort();
      activeController = null;
    }
    closeListbox();
    listEl.textContent = "";
  }

  function highlightOption(index) {
    const items = Array.from(listEl.querySelectorAll("li"));
    if (items.length === 0) {
      inputEl.removeAttribute("aria-activedescendant");
      activeIndex = -1;
      return;
    }
    activeIndex = ((index % items.length) + items.length) % items.length;
    items.forEach((li, idx) => {
      const selected = idx === activeIndex;
      li.setAttribute("aria-selected", String(selected));
      if (selected) {
        inputEl.setAttribute("aria-activedescendant", li.id);
        li.scrollIntoView?.({ block: "nearest" });
      }
    });
  }

  inputEl.addEventListener("keydown", (event) => {
    if (listEl.hidden) {
      if (event.key === "Enter" && previewSlot && inputEl.value.trim().length >= 2) {
        void pickPreviews.showForTitle(previewSlot, inputEl.value.trim());
        if (previewSlot === "twoTeam") {
          broadcastDraftPick(inputEl.value, { immediate: true });
        }
      }
      return;
    }
    const items = Array.from(listEl.querySelectorAll("li"));
    if (items.length === 0) return;

    if (event.key === "ArrowDown") {
      event.preventDefault();
      highlightOption(activeIndex + 1);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      highlightOption(activeIndex < 0 ? items.length - 1 : activeIndex - 1);
    } else if (event.key === "Enter" && activeIndex >= 0 && items[activeIndex]) {
      event.preventDefault();
      const chosen = items[activeIndex].textContent || "";
      inputEl.value = chosen;
      closeListbox();
      if (previewSlot && chosen) {
        void pickPreviews.showForTitle(previewSlot, chosen);
      }
      if (previewSlot === "twoTeam") {
        broadcastDraftPick(chosen, { immediate: true });
      }
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeListbox();
    }
  });

  inputEl.addEventListener("input", () => {
    window.clearTimeout(blurTimer);
    blurTimer = null;
    if (previewSlot) {
      pickPreviews.handleInputEdit(previewSlot, inputEl.value);
    }
    if (previewSlot === "twoTeam") {
      broadcastDraftPick(inputEl.value, { immediate: !inputEl.value.trim() });
    }
    window.clearTimeout(debounceTimer);
    const query = inputEl.value.trim();
    if (query.length < 2) {
      closeAndAbort();
      return;
    }
    debounceTimer = window.setTimeout(async () => {
      if (activeController) activeController.abort();
      const controller = new AbortController();
      activeController = controller;
      try {
        const resp = await fetch(`/api/wiki/search?q=${encodeURIComponent(query)}`, {
          signal: controller.signal,
        });
        if (!resp.ok) {
          closeListbox();
          listEl.textContent = "";
          return;
        }
        const data = await resp.json();
        if (
          controller.signal.aborted ||
          (roomState && roomState.phase !== "PAGE_PICK") ||
          inputEl.disabled ||
          document.activeElement !== inputEl
        ) {
          closeListbox();
          listEl.textContent = "";
          return;
        }
        listEl.textContent = "";
        const results = data.results || [];
        if (results.length === 0) {
          closeListbox();
          return;
        }
        results.forEach((item, idx) => {
          const li = document.createElement("li");
          li.id = `${listEl.id}-opt-${idx}`;
          li.setAttribute("role", "option");
          li.setAttribute("aria-selected", "false");
          li.textContent = item.title;
          li.addEventListener("mousedown", (e) => {
            e.preventDefault();
            inputEl.value = item.title;
            closeListbox();
            if (previewSlot) {
              void pickPreviews.showForTitle(previewSlot, item.title);
            }
            if (previewSlot === "twoTeam") {
              broadcastDraftPick(item.title, { immediate: true });
            }
          });
          listEl.appendChild(li);
        });
        activeIndex = -1;
        inputEl.removeAttribute("aria-activedescendant");
        listEl.hidden = false;
        inputEl.setAttribute("aria-expanded", "true");
      } catch (err) {
        if (err?.name !== "AbortError") {
          closeListbox();
        }
      }
    }, 220);
  });

  inputEl.addEventListener("blur", () => {
    window.clearTimeout(blurTimer);
    blurTimer = window.setTimeout(() => {
      blurTimer = null;
      closeAndAbort();
      const val = inputEl.value.trim();
      if (previewSlot && val.length >= 2 && roomState?.phase === "PAGE_PICK" && !inputEl.disabled) {
        void pickPreviews.showForTitle(previewSlot, val);
        if (previewSlot === "twoTeam") {
          broadcastDraftPick(val, { immediate: true });
        }
      }
    }, 150);
  });

  const controllerHandle = { closeAndAbort };
  comboboxControllers.push(controllerHandle);
  return controllerHandle;
}

async function fetchRandomTitle(targetInput, comboboxHandle, buttonEl, previewSlot = null) {
  comboboxHandle?.closeAndAbort();
  const errEl = document.getElementById("pick-error");
  errEl.hidden = true;
  const hadFocus = document.activeElement === buttonEl;
  buttonEl.disabled = true;
  const orig = buttonEl.textContent;
  buttonEl.textContent = "Picking…";
  try {
    const resp = await fetch("/api/wiki/random");
    const data = await resp.json();
    if (!resp.ok) {
      errEl.textContent = data?.error?.message || "Couldn't load a random article.";
      errEl.hidden = false;
      return;
    }
    targetInput.value = data.title;
    if (previewSlot) {
      void pickPreviews.showForTitle(previewSlot, data.title, data.preview || null);
    }
    if (previewSlot === "twoTeam") {
      broadcastDraftPick(data.title, { immediate: true });
    }
    const announcer = document.getElementById("sr-live-announcer");
    if (announcer) {
      announcer.textContent = `Selected random article: ${data.title}`;
    }
  } catch {
    errEl.textContent = "Couldn't reach the server for a random article.";
    errEl.hidden = false;
  } finally {
    buttonEl.disabled = !roomState || (roomState.mode !== "solo" && !roomState.self?.is_driver);
    buttonEl.textContent = orig;
    if (hadFocus && !buttonEl.disabled) {
      buttonEl.focus({ preventScroll: true });
    }
  }
}

/* Wire Static Controls */
const twoTeamCombo = attachAutocomplete(
  document.getElementById("pick-search-input"),
  document.getElementById("pick-suggestions"),
  { previewSlot: "twoTeam" }
);
const soloStartCombo = attachAutocomplete(
  document.getElementById("solo-start-input"),
  document.getElementById("solo-start-suggestions"),
  { previewSlot: "soloStart" }
);
const soloTargetCombo = attachAutocomplete(
  document.getElementById("solo-target-input"),
  document.getElementById("solo-target-suggestions"),
  { previewSlot: "soloTarget" }
);

document.getElementById("copy-link-btn").addEventListener("click", async () => {
  const feedback = document.getElementById("copy-feedback");
  const cleanInviteUrl = `${window.location.origin}${window.location.pathname}`;
  try {
    await navigator.clipboard.writeText(cleanInviteUrl);
    feedback.textContent = "Copied!";
  } catch {
    feedback.textContent = cleanInviteUrl;
  }
  window.setTimeout(() => {
    feedback.textContent = "";
  }, 2500);
});

document.getElementById("btn-assign-teams").addEventListener("click", () => {
  sendMessage({ type: "host_assign_teams" });
});

document.getElementById("btn-reshuffle-teams").addEventListener("click", () => {
  sendMessage({ type: "host_reshuffle_teams" });
});

let teamNameDebounce = null;

function collectTeamSettingsPayload() {
  return {
    team_a_name: document.getElementById("team-a-name-input").value,
    team_b_name: document.getElementById("team-b-name-input").value,
    team_a_meeting_url: document.getElementById("team-a-link-input").value,
    team_b_meeting_url: document.getElementById("team-b-link-input").value,
    team_a_notes: document.getElementById("team-a-notes-input").value,
    team_b_notes: document.getElementById("team-b-notes-input").value,
  };
}

function clearLobbyTeamError() {
  const errEl = document.getElementById("lobby-team-error");
  errEl.textContent = "";
  errEl.hidden = true;
}

function sendTeamSettings({ includeLinks = false } = {}) {
  window.clearTimeout(teamNameDebounce);
  teamNameDebounce = null;
  clearLobbyTeamError();
  const full = collectTeamSettingsPayload();
  const payload = {
    type: "host_rename_teams",
    team_a_name: full.team_a_name,
    team_b_name: full.team_b_name,
    team_a_notes: full.team_a_notes,
    team_b_notes: full.team_b_notes,
  };
  if (includeLinks) {
    payload.team_a_meeting_url = full.team_a_meeting_url;
    payload.team_b_meeting_url = full.team_b_meeting_url;
  }
  sendMessage(payload);
}

for (const inputId of ["team-a-name-input", "team-b-name-input"]) {
  const inputEl = document.getElementById(inputId);
  inputEl.addEventListener("input", () => {
    window.clearTimeout(teamNameDebounce);
    teamNameDebounce = window.setTimeout(() => sendTeamSettings(), 400);
  });
  inputEl.addEventListener("change", () => sendTeamSettings());
  inputEl.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      sendTeamSettings();
      inputEl.blur();
    }
  });
}

for (const linkId of ["team-a-link-input", "team-b-link-input"]) {
  const linkEl = document.getElementById(linkId);
  linkEl.addEventListener("input", clearLobbyTeamError);
  linkEl.addEventListener("change", () => sendTeamSettings({ includeLinks: true }));
  linkEl.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      sendTeamSettings({ includeLinks: true });
      linkEl.blur();
    }
  });
}

for (const notesId of ["team-a-notes-input", "team-b-notes-input"]) {
  const notesEl = document.getElementById(notesId);
  notesEl.addEventListener("input", () => {
    clearLobbyTeamError();
    window.clearTimeout(teamNameDebounce);
    teamNameDebounce = window.setTimeout(() => sendTeamSettings(), 450);
  });
  notesEl.addEventListener("change", () => sendTeamSettings());
}

document.getElementById("btn-confirm-teams").addEventListener("click", () => {
  window.clearTimeout(teamNameDebounce);
  teamNameDebounce = null;
  clearLobbyTeamError();
  sendMessage({
    type: "host_confirm_teams",
    ...collectTeamSettingsPayload(),
  });
});

/* Driver Handoff Menu & Follow Driver Button */
driverMenuBtnEl.addEventListener("click", (event) => {
  const willOpen = driverHandoffMenuEl.hidden;
  driverHandoffMenuEl.hidden = !willOpen;
  driverMenuBtnEl.setAttribute("aria-expanded", String(willOpen));
  if (willOpen && event.detail === 0) {
    driverHandoffMenuEl.querySelector(".hud-dropdown-item")?.focus({ preventScroll: true });
  }
});

driverMenuWrapEl.addEventListener("keydown", (event) => {
  if (driverHandoffMenuEl.hidden) {
    if (event.key === "ArrowDown" && event.target === driverMenuBtnEl) {
      event.preventDefault();
      driverHandoffMenuEl.hidden = false;
      driverMenuBtnEl.setAttribute("aria-expanded", "true");
      driverHandoffMenuEl.querySelector(".hud-dropdown-item")?.focus({ preventScroll: true });
    }
    return;
  }
  const items = Array.from(driverHandoffMenuEl.querySelectorAll(".hud-dropdown-item"));
  if (items.length === 0) return;
  const idx = items.indexOf(document.activeElement);
  if (event.key === "ArrowDown") {
    event.preventDefault();
    items[(idx + 1) % items.length]?.focus({ preventScroll: true });
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    items[(idx - 1 + items.length) % items.length]?.focus({ preventScroll: true });
  }
});

followDriverBtnEl.addEventListener("click", () => {
  const next = !raceView.followDriverScroll;
  raceView.setFollowDriverScroll(next);
  followDriverBtnEl.setAttribute("aria-pressed", String(next));
});

// Close Race HUD popovers (team-notes & driver handoff) on Escape, focusout, or outside click
const hudNotesPopoverEl = document.getElementById("hud-team-notes-wrap");
driverMenuWrapEl.addEventListener("focusout", (event) => {
  if (
    !driverHandoffMenuEl.hidden &&
    event.relatedTarget &&
    !driverMenuWrapEl.contains(event.relatedTarget)
  ) {
    closeDriverHandoffMenu();
  }
});
hudNotesPopoverEl.addEventListener("focusout", (event) => {
  if (
    hudNotesPopoverEl.open &&
    event.relatedTarget &&
    !hudNotesPopoverEl.contains(event.relatedTarget)
  ) {
    hudNotesPopoverEl.open = false;
  }
});
document.addEventListener("click", (event) => {
  if (hudNotesPopoverEl.open && !hudNotesPopoverEl.contains(event.target)) {
    hudNotesPopoverEl.open = false;
  }
  if (!driverHandoffMenuEl.hidden && !driverMenuWrapEl.contains(event.target)) {
    closeDriverHandoffMenu();
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    if (!driverHandoffMenuEl.hidden) {
      closeDriverHandoffMenu({ restoreFocus: true });
    }
    if (hudNotesPopoverEl.open) {
      hudNotesPopoverEl.open = false;
      hudNotesPopoverEl.querySelector("summary")?.focus();
    }
  }
});

document.getElementById("btn-random-pick").addEventListener("click", (e) => {
  fetchRandomTitle(
    document.getElementById("pick-search-input"),
    twoTeamCombo,
    e.currentTarget,
    "twoTeam"
  );
});

document.getElementById("btn-lock-pick").addEventListener("click", () => {
  window.clearTimeout(draftPickDebounce);
  draftPickDebounce = null;
  twoTeamCombo.closeAndAbort();
  const title = document.getElementById("pick-search-input").value.trim();
  const errEl = document.getElementById("pick-error");
  if (!title) {
    errEl.textContent = "Pick an article or click Random first.";
    errEl.hidden = false;
    return;
  }
  errEl.hidden = true;
  sendMessage({ type: "pick_page", title });
});

document.getElementById("btn-solo-random-start").addEventListener("click", (e) => {
  fetchRandomTitle(
    document.getElementById("solo-start-input"),
    soloStartCombo,
    e.currentTarget,
    "soloStart"
  );
});

document.getElementById("btn-solo-random-target").addEventListener("click", (e) => {
  fetchRandomTitle(
    document.getElementById("solo-target-input"),
    soloTargetCombo,
    e.currentTarget,
    "soloTarget"
  );
});

document.getElementById("btn-solo-start").addEventListener("click", () => {
  closeAllComboboxes();
  const startTitle = document.getElementById("solo-start-input").value.trim();
  const targetTitle = document.getElementById("solo-target-input").value.trim();
  const errEl = document.getElementById("pick-error");
  if (!startTitle || !targetTitle) {
    errEl.textContent = "Pick both a Start and a Target article.";
    errEl.hidden = false;
    return;
  }
  errEl.hidden = true;
  sendMessage({ type: "pick_page", start_title: startTitle, target_title: targetTitle });
});

document.getElementById("btn-toggle-minimap").addEventListener("click", (e) => {
  minimapUserToggled = true;
  const panel = document.getElementById("minimap-panel");
  const isNowHidden = !panel.hidden;
  panel.hidden = isNowHidden;
  e.currentTarget.setAttribute("aria-expanded", String(!isNowHidden));
  if (!isNowHidden) {
    if (roomState && isRacePhase(roomState.phase)) {
      renderLiveTraces(roomState);
    } else if (roomState && roomState.phase === "REVEAL") {
      for (const host of document.querySelectorAll("#reveal-trees-grid .reveal-svg-host")) {
        updateTraceScrollFades(host);
      }
    }
    clampAndScrollTrace(document.getElementById("minimap-own"), { scrollToActive: true });
    if (!document.getElementById("minimap-rival-box")?.hidden) {
      clampAndScrollTrace(document.getElementById("minimap-rival"), { scrollToActive: true });
    }
  }
});

document.getElementById("btn-keep-playing").addEventListener("click", () => {
  sendMessage({ type: "runner_up_action", action: "continue" });
});

document.getElementById("btn-go-reveal").addEventListener("click", () => {
  sendMessage({ type: "runner_up_action", action: "reveal" });
});

document.getElementById("btn-stop-and-reveal").addEventListener("click", () => {
  sendMessage({ type: "runner_up_action", action: "reveal" });
});

document.getElementById("btn-play-again").addEventListener("click", () => {
  sendMessage({ type: "host_play_again" });
});

document.getElementById("room-join-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const nick = document.getElementById("direct-nickname").value.trim();
  const errEl = document.getElementById("room-join-error");
  if (!nick) {
    errEl.textContent = "Please enter a nickname.";
    errEl.hidden = false;
    return;
  }
  errEl.hidden = true;
  setStoredNickname(nick);
  connectWebSocket(nick);
});

/* Bootstrap */
clockInterval = window.setInterval(updateTimers, 100);
window.addEventListener("beforeunload", () => window.clearInterval(clockInterval));

const initialNickname = getStoredNickname();
if (initialNickname) {
  connectWebSocket(initialNickname);
} else {
  showView("join");
}
