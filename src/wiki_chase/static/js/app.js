/**
 * Main Wiki Chase V2 room application:
 * - Per-tab sessionStorage client_token for two-window local independence
 * - Auto-reconnecting WebSocket client with exponential backoff & boolean send confirmation
 * - Phase state router across Join, Lobby, Team Assignment, Page Pick, Countdown, Race, Reveal & Ended
 * - Interactive Dual-Trace wiring (ancestor rollback + visibility-aware label clamping)
 * - WAI-ARIA 1.2 compliant combobox autocomplete across all 3 picker inputs
 */

import { RaceViewController } from "./race.js";
import { getOrCreateTabToken } from "./session.js";
import { clampAndScrollTrace, formatMs, renderRevealView, renderTraceSvg } from "./trace.js";

const roomCode = document.body.dataset.roomCode || "";
const SUPERSEDED_CLOSE_CODE = 4001;

let ws = null;
let reconnectTimer = null;
let reconnectDelayMs = 600;
let roomState = null;
let lastPhase = null;
let hasEnded = false;
let clockInterval = null;
let serverOffsetMs = 0;
let countdownDeadlineLocalMs = 0;
let minimapUserToggled = false;
let activeViewName = null;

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

function getStoredNickname() {
  return sessionStorage.getItem(`wiki_chase_nick_${roomCode}`) || "";
}

function setStoredNickname(nick) {
  sessionStorage.setItem(`wiki_chase_nick_${roomCode}`, nick);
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
      skipLinkEl.setAttribute("href", "#own-scroll");
      skipLinkEl.textContent = "Skip to article content";
    } else {
      skipLinkEl.setAttribute("href", "#room-main");
      skipLinkEl.textContent = "Skip to main content";
    }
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

function showStatus(text) {
  statusBar.textContent = text;
  statusBar.hidden = false;
}

function hideStatus() {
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
    clampAndScrollTrace(document.getElementById("minimap-opp"), { scrollToActive: wasHidden });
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

      const phaseChanged = msg.phase !== lastPhase;
      if (
        phaseChanged &&
        (msg.phase === "LOBBY" || msg.phase === "TEAM_ASSIGNMENT" || msg.phase === "PAGE_PICK")
      ) {
        raceView.reset();
        minimapUserToggled = false;
      }
      if (
        phaseChanged &&
        (msg.phase === "LOBBY" ||
          (msg.phase === "PAGE_PICK" && (lastPhase === "REVEAL" || lastPhase === "COUNTDOWN")))
      ) {
        document.getElementById("pick-search-input").value = "";
        document.getElementById("solo-start-input").value = "";
        document.getElementById("solo-target-input").value = "";
      }
      if (phaseChanged && msg.phase !== "PAGE_PICK") {
        closeAllComboboxes();
      }

      lastPhase = msg.phase;
      renderRoomState(msg);
      break;
    }
    case "own_article":
      raceView.renderOwnArticle(msg);
      break;
    case "teammate_scroll":
      raceView.applyTeammateScroll(msg.scroll_ratio);
      break;
    case "drama_alert":
      raceView.showDramaAlert(msg);
      break;
    case "room_ended":
      hasEnded = true;
      raceView.clearPendingAction();
      closeAllComboboxes();
      document.getElementById("ended-reason").textContent =
        msg.reason || "Host disconnected. Game over.";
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
    errEl.textContent = msg.message;
    errEl.hidden = false;
    showView("join");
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
  showStatus(msg.message);
  window.setTimeout(hideStatus, 4000);
}

function renderRoomState(state) {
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

  if (
    state.phase === "RACING" ||
    state.phase === "WINNER_DECLARED" ||
    state.phase === "FINISHED_CONTINUE"
  ) {
    // Un-hide #view-race BEFORE rendering traces so SVG getComputedTextLength() measures live layout
    showView("race");
    syncDefaultMinimapForViewport();
    renderRaceHud(state);
    return;
  }

  if (state.phase === "REVEAL") {
    showView("reveal");
    renderReveal(state);
  }
}

function createPlayerChip(player, { isDriver = false } = {}) {
  const li = document.createElement("li");
  li.className = "player-chip";

  const avatar = document.createElement("span");
  avatar.className = "player-avatar";
  avatar.setAttribute("aria-hidden", "true");
  const initial = (player.nickname || "?").trim().charAt(0) || "?";
  avatar.textContent = initial.toUpperCase();
  li.appendChild(avatar);

  const name = document.createElement("span");
  name.textContent = player.nickname;
  li.appendChild(name);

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
    ? "Team Assignment"
    : "Lobby — Waiting for Players";
  document.getElementById("lobby-player-count").textContent = String(state.players.length);

  const rosterList = document.getElementById("lobby-player-list");
  rosterList.textContent = "";
  for (const player of state.players) {
    rosterList.appendChild(createPlayerChip(player));
  }

  const assignSection = document.getElementById("team-assignment-section");
  const rosterSection = document.getElementById("lobby-roster-section");
  assignSection.hidden = !isAssign;
  rosterSection.hidden = isAssign;

  if (isAssign) {
    const isHost = Boolean(state.self.is_host);
    for (const [tid, listId, headingId, editWrapId, inputId] of [
      ["A", "assign-team-a", "assign-team-a-heading", "team-a-name-edit", "team-a-name-input"],
      ["B", "assign-team-b", "assign-team-b-heading", "team-b-name-edit", "team-b-name-input"],
    ]) {
      const ul = document.getElementById(listId);
      ul.textContent = "";
      const team = state.teams[tid];
      const heading = document.getElementById(headingId);
      const editWrap = document.getElementById(editWrapId);
      const nameInput = document.getElementById(inputId);
      heading.textContent = team.name;
      heading.hidden = isHost;
      editWrap.hidden = !isHost;
      if (isHost && document.activeElement !== nameInput) {
        nameInput.value = team.name;
      }
      const members = state.players.filter((p) => p.team_id === tid);
      for (const m of members) {
        ul.appendChild(
          createPlayerChip(m, { isDriver: team.driver_player_id === m.player_id })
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
  hostControls.hidden = !state.self.is_host;
  waitingHost.hidden = state.self.is_host;
  waitingHost.textContent = isAssign
    ? "Waiting for the host to name and confirm teams…"
    : "Waiting for the host to start team assignment…";
  document.getElementById("team-name-hint").hidden = !(isAssign && state.self.is_host);

  btnAssign.hidden = isAssign;
  btnAssign.disabled = connectedCount < 2;
  btnReshuffle.hidden = !isAssign;
  btnConfirm.hidden = !isAssign;
}

function renderPagePick(state) {
  const isSolo = state.mode === "solo";
  document.getElementById("two-team-picker").hidden = isSolo;
  document.getElementById("solo-picker").hidden = !isSolo;
  document.getElementById("pick-error").hidden = true;

  const pills = document.getElementById("pick-status-pills");
  pills.textContent = "";

  if (isSolo) {
    document.getElementById("pick-kicker").textContent = "Solo Time-Trial Setup";
    document.getElementById("pick-heading").textContent = "Choose Start & Target Articles";
    document.getElementById("pick-explanation").textContent =
      "Pick any two eligible English Wikipedia articles (or draw random ones) to race the clock.";
    return;
  }

  document.getElementById("pick-kicker").textContent =
    `Secret Page Selection · ${state.teams[state.self.team_id]?.name || ""}`;
  document.getElementById("pick-heading").textContent = "Secretly Pick 1 Wikipedia Article";
  document.getElementById("pick-explanation").textContent =
    "Each team secretly picks one English Wikipedia article. Once both lock in, a 50/50 coin flip decides Start and Target.";

  for (const tid of ["A", "B"]) {
    const team = state.teams[tid];
    const pill = document.createElement("span");
    pill.className = `status-pill ${team.has_picked ? "ready" : ""}`;
    pill.textContent = `${team.name}: ${team.has_picked ? "Locked ✓" : "Picking…"}`;
    pills.appendChild(pill);
  }

  const ownTeam = state.teams[state.self.team_id];
  const canPick = state.self.is_driver;
  if (!canPick) {
    twoTeamCombo.closeAndAbort();
  }
  document.getElementById("pick-search-input").disabled = !canPick;
  document.getElementById("btn-random-pick").disabled = !canPick;
  document.getElementById("btn-lock-pick").disabled = !canPick;
  document.getElementById("pick-viewer-note").hidden = canPick;

  const lockedBanner = document.getElementById("pick-locked-banner");
  if (ownTeam?.picked_display_title) {
    lockedBanner.textContent =
      `Your team locked in: "${ownTeam.picked_display_title}". Waiting for the other team…`;
    lockedBanner.hidden = false;
  } else {
    lockedBanner.hidden = true;
  }
}

function renderCountdown(state) {
  const isSolo = state.mode === "solo";
  document.getElementById("countdown-kicker").textContent = isSolo
    ? "Solo Time-Trial Route"
    : "Coin Flip Result";
  document.getElementById("countdown-start").textContent = state.start_title || "—";
  document.getElementById("countdown-target").textContent = state.target_title || "—";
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

function renderTraceTeamStats(prefix, teamId, team) {
  const badge = document.getElementById(`minimap-${prefix}-badge`);
  badge.textContent = team.name;
  badge.title = team.name;
  badge.className = `team-badge ${teamId === "A" ? "team-a-bg" : "team-b-bg"}`;
  const hopWord = team.active_hops === 1 ? "hop" : "hops";
  document.getElementById(`hops-${prefix}`).textContent = `${team.active_hops} ${hopWord}`;
  document.getElementById(`stats-${prefix}`).textContent =
    `${team.total_moves} moves · ${team.rollback_count} back`;
  const finishEl = document.getElementById(`finish-${prefix}`);
  if (team.finished_at_ms != null) {
    finishEl.textContent = `✓ ${formatMs(team.finished_at_ms)}`;
    finishEl.hidden = false;
  } else {
    finishEl.hidden = true;
  }
}

function renderRaceHud(state) {
  const isSolo = state.mode === "solo";
  const hudStartEl = document.getElementById("hud-start-title");
  const hudTargetEl = document.getElementById("hud-target-title");
  hudStartEl.textContent = state.start_title || "—";
  hudStartEl.title = state.start_title || "";
  hudTargetEl.textContent = state.target_title || "—";
  hudTargetEl.title = state.target_title || "";

  const oppMinimapBox = document.getElementById("minimap-opp-box");
  const minimapGrid = document.getElementById("minimap-grid");

  oppMinimapBox.hidden = isSolo;
  minimapGrid.classList.toggle("solo-only", isSolo);

  // Permissions, Team Context & Driver Handoff
  const ownTeamId = state.self.team_id || "A";
  const oppTeamId = ownTeamId === "A" ? "B" : "A";
  const ownTeam = state.teams[ownTeamId];
  const oppTeam = !isSolo ? state.teams[oppTeamId] : null;

  renderTraceTeamStats("own", ownTeamId, ownTeam);
  if (!isSolo && oppTeam) {
    renderTraceTeamStats("opp", oppTeamId, oppTeam);
  }

  const canNavigate =
    state.phase === "RACING" ||
    (state.phase === "FINISHED_CONTINUE" && state.winner_team_id !== ownTeamId);

  raceView.setPermissions({ isDriver: state.self.is_driver, canNavigate });  raceView.syncTeamContext({
    ownTeamId,
    oppTeamId,
    oppFinished: Boolean(oppTeam && oppTeam.finished_at_ms != null),
    activeHops: ownTeam?.active_hops,
    currentNodeId: ownTeam?.current_node_id,
  });

  const handoffWrap = document.getElementById("driver-handoff-wrap");
  const handoffSelect = document.getElementById("handoff-select");
  const teammates = state.players.filter(
    (p) => p.team_id === ownTeamId && p.connected && p.player_id !== state.self.player_id
  );
  if (state.self.is_driver && teammates.length > 0) {
    const previousChoice = handoffSelect.value;
    handoffWrap.hidden = false;
    handoffSelect.textContent = "";
    for (const mate of teammates) {
      const opt = document.createElement("option");
      opt.value = mate.player_id;
      opt.textContent = mate.nickname;
      handoffSelect.appendChild(opt);
    }
    if (teammates.some((m) => m.player_id === previousChoice)) {
      handoffSelect.value = previousChoice;
    }
  } else {
    handoffWrap.hidden = true;
  }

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
        : `${winnerTeam.name} won! Runner-up is continuing to finish (winner's path stays hidden until Reveal).`;
    runnerUpActions.hidden = !(state.phase === "WINNER_DECLARED" && isRunnerUpDriver);
    continuingActions.hidden = !(state.phase === "FINISHED_CONTINUE" && isRunnerUpDriver);
  } else {
    winnerBanner.hidden = true;
  }

  // Live Interactive Dual-Trace Strip (unreached Target pinned to the far right)
  document.getElementById("minimap-own-label").textContent = isSolo ? "Trace" : "Your Team";
  renderLiveTraces(state);
  updateTimers();
}

function renderLiveTraces(state) {
  if (!state) return;
  const isSolo = state.mode === "solo";
  const ownTeamId = state.self.team_id || "A";
  const oppTeamId = ownTeamId === "A" ? "B" : "A";
  const ownTeam = state.teams[ownTeamId];
  const oppTeam = !isSolo ? state.teams[oppTeamId] : null;
  if (!ownTeam) return;
  const canNavigate =
    state.phase === "RACING" ||
    (state.phase === "FINISHED_CONTINUE" && state.winner_team_id !== ownTeamId);
  const canRollback = Boolean(state.self.is_driver && canNavigate);

  renderTraceSvg(document.getElementById("minimap-own"), ownTeam.nodes, {
    showLabels: true,
    compact: true,
    teamColor: ownTeamId === "A" ? "#1d4ed8" : "#c2410c",
    onRollbackToNode: canRollback ? (ancestorId) => raceView.requestRollback(ancestorId) : null,
    targetTitle: state.target_title,
  });

  if (!isSolo && oppTeam) {
    // Once your team finishes, the server discloses the opponent's full path
    const oppRevealed = ownTeam.finished_at_ms != null;
    document.getElementById("minimap-opp-label").textContent = oppRevealed ? "Revealed" : "";
    renderTraceSvg(document.getElementById("minimap-opp"), oppTeam.nodes, {
      showLabels: oppRevealed,
      compact: true,
      teamColor: oppTeamId === "A" ? "#1d4ed8" : "#c2410c",
      targetTitle: state.target_title,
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

  const liveElapsedMs = roomState.race_started_epoch_ms
    ? Math.max(0, Date.now() - roomState.race_started_epoch_ms - serverOffsetMs)
    : roomState.elapsed_ms || 0;

  // Single race clock: freezes at the winning time once the game is decided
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

function renderReveal(state) {
  const headline = document.getElementById("reveal-headline");
  const routeSummary = document.getElementById("reveal-route-summary");
  const playAgainBtn = document.getElementById("btn-play-again");

  if (state.winner_team_id && state.teams[state.winner_team_id]) {
    headline.textContent = `${state.teams[state.winner_team_id].name} Wins!`;
  } else {
    headline.textContent = "Time Expired — Match Results";
  }
  routeSummary.textContent = `Route: ${state.start_title || "?"} → ${state.target_title || "?"}`;
  playAgainBtn.hidden = !state.self.is_host;

  renderRevealView(
    state,
    document.getElementById("reveal-awards"),
    document.getElementById("reveal-trees-grid")
  );
}

/* WAI-ARIA 1.2 Combobox Autocomplete Helper */
function attachAutocomplete(inputEl, listEl) {
  let debounceTimer = null;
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
    if (listEl.hidden) return;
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
      inputEl.value = items[activeIndex].textContent || "";
      closeListbox();
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeListbox();
    }
  });

  inputEl.addEventListener("input", () => {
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
    window.setTimeout(() => {
      closeAndAbort();
    }, 150);
  });

  const controllerHandle = { closeAndAbort };
  comboboxControllers.push(controllerHandle);
  return controllerHandle;
}

async function fetchRandomTitle(targetInput, comboboxHandle, buttonEl) {
  comboboxHandle?.closeAndAbort();
  const errEl = document.getElementById("pick-error");
  errEl.hidden = true;
  buttonEl.disabled = true;
  const orig = buttonEl.textContent;
  buttonEl.textContent = "Drawing…";
  try {
    const resp = await fetch("/api/wiki/random");
    const data = await resp.json();
    if (!resp.ok) {
      errEl.textContent = data?.error?.message || "Failed to fetch random article.";
      errEl.hidden = false;
      return;
    }
    targetInput.value = data.title;
  } catch {
    errEl.textContent = "Network error fetching random article.";
    errEl.hidden = false;
  } finally {
    buttonEl.disabled = false;
    buttonEl.textContent = orig;
  }
}

/* Wire Static Controls */
const twoTeamCombo = attachAutocomplete(
  document.getElementById("pick-search-input"),
  document.getElementById("pick-suggestions")
);
const soloStartCombo = attachAutocomplete(
  document.getElementById("solo-start-input"),
  document.getElementById("solo-start-suggestions")
);
const soloTargetCombo = attachAutocomplete(
  document.getElementById("solo-target-input"),
  document.getElementById("solo-target-suggestions")
);

document.getElementById("copy-link-btn").addEventListener("click", async () => {
  const feedback = document.getElementById("copy-feedback");
  try {
    await navigator.clipboard.writeText(window.location.href);
    feedback.textContent = "Copied!";
  } catch {
    feedback.textContent = window.location.href;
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

function sendTeamNames() {
  window.clearTimeout(teamNameDebounce);
  teamNameDebounce = null;
  const teamAName = document.getElementById("team-a-name-input").value;
  const teamBName = document.getElementById("team-b-name-input").value;
  sendMessage({
    type: "host_rename_teams",
    team_a_name: teamAName,
    team_b_name: teamBName,
  });
}

for (const inputId of ["team-a-name-input", "team-b-name-input"]) {
  const inputEl = document.getElementById(inputId);
  // Live-sync names to all players as the host types (debounced), and on blur / Enter
  inputEl.addEventListener("input", () => {
    window.clearTimeout(teamNameDebounce);
    teamNameDebounce = window.setTimeout(sendTeamNames, 400);
  });
  inputEl.addEventListener("change", sendTeamNames);
  inputEl.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      sendTeamNames();
      inputEl.blur();
    }
  });
}

document.getElementById("btn-confirm-teams").addEventListener("click", () => {
  window.clearTimeout(teamNameDebounce);
  teamNameDebounce = null;
  const teamAName = document.getElementById("team-a-name-input").value;
  const teamBName = document.getElementById("team-b-name-input").value;
  sendMessage({
    type: "host_confirm_teams",
    team_a_name: teamAName,
    team_b_name: teamBName,
  });
});

document.getElementById("btn-random-pick").addEventListener("click", (e) => {
  fetchRandomTitle(document.getElementById("pick-search-input"), twoTeamCombo, e.currentTarget);
});

document.getElementById("btn-lock-pick").addEventListener("click", () => {
  twoTeamCombo.closeAndAbort();
  const title = document.getElementById("pick-search-input").value.trim();
  const errEl = document.getElementById("pick-error");
  if (!title) {
    errEl.textContent = "Please choose or draw a Wikipedia article first.";
    errEl.hidden = false;
    return;
  }
  errEl.hidden = true;
  sendMessage({ type: "pick_page", title });
});

document.getElementById("btn-solo-random-start").addEventListener("click", (e) => {
  fetchRandomTitle(document.getElementById("solo-start-input"), soloStartCombo, e.currentTarget);
});

document.getElementById("btn-solo-random-target").addEventListener("click", (e) => {
  fetchRandomTitle(document.getElementById("solo-target-input"), soloTargetCombo, e.currentTarget);
});

document.getElementById("btn-solo-start").addEventListener("click", () => {
  closeAllComboboxes();
  const startTitle = document.getElementById("solo-start-input").value.trim();
  const targetTitle = document.getElementById("solo-target-input").value.trim();
  const errEl = document.getElementById("pick-error");
  if (!startTitle || !targetTitle) {
    errEl.textContent = "Please select both a Starting article and a Target article.";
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
    }
    clampAndScrollTrace(document.getElementById("minimap-own"), { scrollToActive: true });
    clampAndScrollTrace(document.getElementById("minimap-opp"), { scrollToActive: true });
  }
});

document.getElementById("btn-handoff").addEventListener("click", () => {
  const targetId = document.getElementById("handoff-select").value;
  if (targetId) {
    sendMessage({ type: "team_handoff_driver", target_player_id: targetId });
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
clockInterval = window.setInterval(updateTimers, 250);
window.addEventListener("beforeunload", () => window.clearInterval(clockInterval));

const initialNickname = getStoredNickname();
if (initialNickname) {
  connectWebSocket(initialNickname);
} else {
  showView("join");
}
