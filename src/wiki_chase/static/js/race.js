/**
 * Focused V4 Race Workspace Controller:
 * - Renders server-sanitized own article + delegates section links to scout-first LinkNavigator
 * - Coordinates shared deadlock-free pendingActionNodeId guard + indeterminate <progress id="hop-progress">
 * - Performs container-scoped Locate-in-Article scrolling + .is-located highlight pulse
 * - Opt-in Teammate Viewer Follow Driver scroll sync (false default, instant catch-up on toggle)
 * - Active Teammate Viewer link suggestions (prose click/Enter/Space & sidebar Suggest -> teammate_link_ping)
 * - Redirect-aware Visited (↺), Dead-End (✕), and Suggested (★) badges in prose and Page Links
 * - Owns Rival Telemetry status pill (#rival-status) with sticky finish time & drama pulses
 */

import { LinkNavigator } from "./link_nav.js";
import { TargetMatchesController } from "./target_matches.js";
import { clearTraceCache, formatMs, safeWikiUrl } from "./trace.js";
import { TreemapController } from "./treemap.js";

const ALERT_PRIORITY = {
  move: 1,
  rollback: 2,
  paths_crossed: 3,
  match_point: 4,
};

const SCROLL_KEYS = new Set([
  "ArrowUp",
  "ArrowDown",
  "PageUp",
  "PageDown",
  "Home",
  "End",
  " ",
]);

const FOLLOW_DRIVER_KEY = "wiki_chase_follow_driver";
const VIEW_MODE_KEY = "wiki_chase_article_view_mode";

export class RaceViewController {
  constructor({ sendMessage }) {
    this.sendMessage = sendMessage;
    this.currentNodeId = null;
    this.activeDepth = 0;
    this.isDriver = false;
    this.canNavigate = false;
    this.isRaceActive = false;
    this.isChess = false;
    this.isOwnTurn = true;
    this.isSolo = false;
    this.ownTeamId = "A";
    this.oppTeamId = "B";
    this.oppFinished = false;
    this.oppFinishedAtMs = null;

    this.pendingActionNodeId = null;
    this._pendingUnlockTimer = null;

    this.followDriverScroll = sessionStorage.getItem(FOLLOW_DRIVER_KEY) === "1";
    this.viewMode = sessionStorage.getItem(VIEW_MODE_KEY) === "treemap" ? "treemap" : "article";
    this._lastDriverScrollRatio = null;
    this.lastScrollSentAt = 0;
    this._viewerScrollPausedUntil = 0;

    this.currentLinkStates = {};
    this.currentSuggestions = [];

    this._locatedEl = null;
    this._locateTimer = null;
    this._locateCleanup = null;

    this._oppPulseTimer = null;
    this._oppPulseUntil = 0;
    this._oppPulsePriority = 0;
    this._lastSyncedLinkMode = null;

    this.ownTitleEl = document.getElementById("own-article-title");
    this.ownBodyEl = document.getElementById("own-article-body");
    this.ownScrollEl = document.getElementById("own-scroll");
    this.ownSourceLinkEl = document.getElementById("own-source-link");
    this.ownErrorEl = document.getElementById("own-pane-error");
    this.ownRoleBadgeEl = document.getElementById("own-role-badge");
    this.backBtn = document.getElementById("btn-back");
    this.hopProgressEl = document.getElementById("hop-progress");
    this.liveAnnouncerEl = document.getElementById("sr-live-announcer");
    this.viewArticleBtn = document.getElementById("btn-view-article");
    this.viewTreemapBtn = document.getElementById("btn-view-treemap");

    this.oppStatusPillEl = document.getElementById("rival-status");
    this.toastStackEl = document.getElementById("drama-toast-stack");

    this.linkNav = new LinkNavigator({
      canHop: () => this.isDriver && this.canNavigate,
      canSuggest: () => this.canViewerSuggest(),
      onHop: (linkId) => this.requestNavigate(linkId),
      onSuggest: (linkId) => this.requestSuggestLink(linkId),
      onLocate: (linkId, opts) => this.locateLinkInArticle(linkId, opts),
      onJumpSection: (sectionId) => this.jumpToSection(sectionId),
      scrollContainer: this.ownScrollEl,
      articleBody: this.ownBodyEl,
    });

    this.treemap = new TreemapController({
      canHop: () => this.isDriver && this.canNavigate,
      canSuggest: () => this.canViewerSuggest(),
      isBusy: () => this.pendingActionNodeId !== null,
      isWaitingTurn: () =>
        this.isDriver && this.isChess && !this.isOwnTurn && this.isRaceActive,
      onHop: (linkId) => this.requestNavigate(linkId),
      onSuggest: (linkId) => this.requestSuggestLink(linkId),
      onActiveSectionChange: (sectionId) => {
        if (this.viewMode === "treemap") {
          this.linkNav.setActiveSection(sectionId);
        }
      },
      canHandleEscape: () => {
        if (this.linkNav._isMobileViewport() && this.linkNav.isMobileOpen) return false;
        const handoff = document.getElementById("driver-handoff-menu");
        const routePreview = document.getElementById("hud-route-preview");
        const notes = document.getElementById("hud-team-notes-wrap");
        return Boolean(
          (!handoff || handoff.hidden) &&
            (!routePreview || routePreview.hidden) &&
            (!notes || !notes.open)
        );
      },
      liveAnnouncerEl: this.liveAnnouncerEl,
    });

    this.targetMatches = new TargetMatchesController({
      scrollContainer: this.ownScrollEl,
      articleBody: this.ownBodyEl,
      liveAnnouncerEl: this.liveAnnouncerEl,
      onWillJumpToMatch: () => {
        if (this.viewMode === "treemap") {
          this.setViewMode("article");
        }
        this._pauseViewerScrollSync();
        const wasMobileOpen =
          this.linkNav._isMobileViewport() && this.linkNav.isMobileOpen;
        this.linkNav.closeMobileDrawerIfOpen();
        return wasMobileOpen;
      },
    });

    this._bindEvents();
    this.setViewMode(this.viewMode, { persist: false });
  }

  canViewerSuggest() {
    return Boolean(!this.isDriver && this.isRaceActive && !this.isSolo && this.currentNodeId);
  }

  _bindEvents() {
    const handleProseLinkActivation = (event) => {
      const link = event.target.closest("a.wiki-link");
      if (!link) return;
      event.preventDefault();
      const linkId = link.getAttribute("data-link-id");
      if (!linkId) return;
      if (this.currentLinkStates[linkId] === "blocked") return;
      if (this.isDriver && this.canNavigate) {
        this.requestNavigate(linkId);
      } else if (this.canViewerSuggest()) {
        this.requestSuggestLink(linkId);
      }
    };

    this.ownBodyEl.addEventListener("click", handleProseLinkActivation);

    this.ownBodyEl.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      if (event.repeat) {
        event.preventDefault();
        return;
      }
      handleProseLinkActivation(event);
    });

    this.backBtn.addEventListener("click", () => {
      this.requestRollback(null);
    });

    this.viewArticleBtn?.addEventListener("click", () => {
      this.setViewMode("article");
    });

    this.viewTreemapBtn?.addEventListener("click", () => {
      this.setViewMode("treemap");
    });

    // Driver outgoing scroll sync (throttled)
    this.ownScrollEl.addEventListener(
      "scroll",
      () => {
        if (!this.isDriver || !this.isRaceActive) return;
        const now = Date.now();
        if (now - this.lastScrollSentAt < 150) return;
        this.lastScrollSentAt = now;

        const maxScroll = this.ownScrollEl.scrollHeight - this.ownScrollEl.clientHeight;
        const ratio = maxScroll > 0 ? this.ownScrollEl.scrollTop / maxScroll : 0;
        this.sendMessage({ type: "scroll_sync", scroll_ratio: Number(ratio.toFixed(4)) });
      },
      { passive: true }
    );

    // Teammate Viewer local user-gesture scroll grace pause (when Follow Driver is opted in)
    const markViewerGesture = () => {
      if (!this.isDriver && this.followDriverScroll) {
        this._pauseViewerScrollSync();
      }
    };
    this.ownScrollEl.addEventListener("wheel", markViewerGesture, { passive: true });
    this.ownScrollEl.addEventListener("touchmove", markViewerGesture, { passive: true });
    this.ownScrollEl.addEventListener("pointerdown", markViewerGesture, { passive: true });
    this.ownScrollEl.addEventListener("keydown", (event) => {
      if (
        !this.isDriver &&
        this.followDriverScroll &&
        SCROLL_KEYS.has(event.key) &&
        !event.target.closest?.("a.wiki-link")
      ) {
        this._pauseViewerScrollSync();
      }
    });
  }

  setViewMode(mode, { persist = true } = {}) {
    const next = mode === "treemap" ? "treemap" : "article";
    const changed = this.viewMode !== next;
    this.viewMode = next;
    const isTreemap = next === "treemap";

    this.viewArticleBtn?.setAttribute("aria-pressed", String(!isTreemap));
    this.viewTreemapBtn?.setAttribute("aria-pressed", String(isTreemap));
    if (this.ownScrollEl) {
      this.ownScrollEl.hidden = isTreemap;
    }
    this.treemap.setVisible(isTreemap);

    if (persist) {
      sessionStorage.setItem(VIEW_MODE_KEY, next);
    }

    const skipLink = document.getElementById("room-skip-link");
    if (skipLink && document.body.dataset.view === "race") {
      skipLink.setAttribute("href", isTreemap ? "#own-treemap-view" : "#own-scroll");
      skipLink.textContent = isTreemap ? "Skip to page treemap" : "Skip to article content";
    }

    if (isTreemap) {
      this.linkNav.setActiveSection(this.treemap.activeSectionId);
    } else if (changed) {
      if (
        !this.isDriver &&
        this.followDriverScroll &&
        typeof this._lastDriverScrollRatio === "number"
      ) {
        this._applyScrollRatio(this._lastDriverScrollRatio);
      }
      this.linkNav.updateActiveSectionFromScroll();
    }
  }

  _pauseViewerScrollSync(durationMs = 4000) {
    this._viewerScrollPausedUntil = Date.now() + durationMs;
  }

  setFollowDriverScroll(enabled) {
    this.followDriverScroll = Boolean(enabled);
    sessionStorage.setItem(FOLLOW_DRIVER_KEY, this.followDriverScroll ? "1" : "0");
    if (this.followDriverScroll) {
      this._viewerScrollPausedUntil = 0;
      if (this.viewMode === "article" && typeof this._lastDriverScrollRatio === "number") {
        this._applyScrollRatio(this._lastDriverScrollRatio);
      }
    }
  }

  _applyScrollRatio(ratio) {
    const maxScroll = this.ownScrollEl.scrollHeight - this.ownScrollEl.clientHeight;
    if (maxScroll > 0) {
      this.ownScrollEl.scrollTop = Math.round(maxScroll * ratio);
    }
  }

  _lockPendingAction(nodeId) {
    window.clearTimeout(this._pendingUnlockTimer);
    this.pendingActionNodeId = nodeId;
    const timeoutMs = this.isChess ? 16000 : 5000;
    this._pendingUnlockTimer = window.setTimeout(() => {
      this.clearPendingAction();
    }, timeoutMs);
    this._syncInteractiveControls();
  }

  clearPendingAction() {
    window.clearTimeout(this._pendingUnlockTimer);
    this._pendingUnlockTimer = null;
    if (this.pendingActionNodeId !== null) {
      this.pendingActionNodeId = null;
      this._syncInteractiveControls();
    }
  }

  requestNavigate(linkId) {
    if (!this.isDriver || !this.canNavigate || !this.currentNodeId) return false;
    if (this.pendingActionNodeId !== null || !linkId) return false;
    if (this.currentLinkStates[linkId] === "blocked") return false;

    this.clearPaneError();
    const expectedNodeId = this.currentNodeId;
    const sent = this.sendMessage({
      type: "navigate",
      expected_node_id: expectedNodeId,
      link_id: linkId,
    });
    if (sent) {
      this._lockPendingAction(expectedNodeId);
    }
    return sent;
  }

  requestRollback(targetAncestorId = null) {
    if (!this.isDriver || !this.canNavigate || !this.currentNodeId) return false;
    if (this.activeDepth <= 0 || this.pendingActionNodeId !== null) return false;

    this.clearPaneError();
    const expectedNodeId = this.currentNodeId;
    const sent = this.sendMessage({
      type: "rollback",
      expected_node_id: expectedNodeId,
      target_ancestor_id: targetAncestorId,
    });
    if (sent) {
      this._lockPendingAction(expectedNodeId);
    }
    return sent;
  }

  requestSuggestLink(linkId) {
    if (!this.canViewerSuggest() || !linkId) return false;
    if (this.currentLinkStates[linkId] === "blocked") return false;
    return this.sendMessage({
      type: "suggest_link",
      expected_node_id: this.currentNodeId,
      link_id: linkId,
    });
  }

  setPermissions({
    isDriver,
    canNavigate,
    isRaceActive = undefined,
    isChess = false,
    isOwnTurn = true,
    isSolo = false,
  }) {
    this.isDriver = Boolean(isDriver);
    this.canNavigate = Boolean(canNavigate);
    this.isRaceActive = isRaceActive === undefined ? this.canNavigate : Boolean(isRaceActive);
    this.isChess = Boolean(isChess);
    this.isOwnTurn = Boolean(isOwnTurn);
    this.isSolo = Boolean(isSolo);
    if (!this.isDriver || !this.canNavigate) {
      this.clearPendingAction();
    }
    this._syncInteractiveControls();
  }

  _finishedPillText() {
    return this.oppFinishedAtMs !== null ? `✓ ${formatMs(this.oppFinishedAtMs)}` : "Finished ✓";
  }

  syncTeamContext({
    ownTeamId,
    oppTeamId,
    isSolo = false,
    oppFinished = false,
    oppFinishedAtMs = null,
    activeHops,
    currentNodeId,
  }) {
    this.ownTeamId = ownTeamId || "A";
    this.oppTeamId = oppTeamId || "B";
    this.isSolo = Boolean(isSolo);
    this.oppFinishedAtMs = typeof oppFinishedAtMs === "number" ? oppFinishedAtMs : null;

    if (currentNodeId && currentNodeId === this.currentNodeId && typeof activeHops === "number") {
      this.activeDepth = activeHops;
    }

    const becameFinished = Boolean(oppFinished);
    this.oppFinished = becameFinished;
    if (becameFinished) {
      window.clearTimeout(this._oppPulseTimer);
      this._oppPulseTimer = null;
      this._oppPulseUntil = 0;
      this._oppPulsePriority = 0;
      this._setOppPill(this._finishedPillText(), "is-finished");
    } else if (!this._oppPulseTimer) {
      this._setOppPill("Active", "");
    }
    this._syncInteractiveControls();
  }

  _syncInteractiveControls() {
    const driverActive = this.isDriver && this.canNavigate;
    const viewerSuggestActive = !this.isDriver && this.isRaceActive && !this.isSolo;
    const isBusy = this.pendingActionNodeId !== null;

    if (this.hopProgressEl) {
      this.hopProgressEl.hidden = !isBusy;
    }

    if (this.ownRoleBadgeEl) {
      this.ownRoleBadgeEl.textContent = this.isDriver ? "Driver" : "Viewer";
      this.ownRoleBadgeEl.classList.toggle("viewer", !this.isDriver);
    }

    this.ownBodyEl.classList.toggle("viewer-suggestable", viewerSuggestActive);
    this.ownBodyEl.classList.toggle("viewer-readonly", !driverActive && !viewerSuggestActive);
    this.backBtn.disabled = !(driverActive && this.activeDepth > 0 && !isBusy);
    this.backBtn.title =
      this.isDriver && this.isChess && !this.isOwnTurn && this.isRaceActive
        ? "Wait for your turn"
        : "";
    this._syncArticleLinkInteractivity(driverActive || viewerSuggestActive);

    this.linkNav.setPermissions({
      isDriver: this.isDriver,
      canNavigate: this.canNavigate,
      isRaceActive: this.isRaceActive,
      isSolo: this.isSolo,
      isBusy,
    });
    this.treemap.syncPermissions();
  }

  _syncArticleLinkInteractivity(linksInteractive) {
    // Memoized: rewriting every link (~2,000 on mega-articles) on each room_state is wasteful.
    // Callers reset _lastSyncedLinkMode whenever the article or its link states change.
    if (this._lastSyncedLinkMode === linksInteractive) {
      return;
    }
    this._lastSyncedLinkMode = linksInteractive;
    for (const link of this.ownBodyEl.querySelectorAll("a.wiki-link")) {
      const lid = link.getAttribute("data-link-id");
      const isBlocked = Boolean(lid && this.currentLinkStates[lid] === "blocked");
      if (isBlocked) {
        link.setAttribute("tabindex", linksInteractive ? "0" : "-1");
        link.setAttribute("aria-disabled", "true");
      } else if (linksInteractive) {
        link.setAttribute("tabindex", "0");
        link.removeAttribute("aria-disabled");
      } else {
        link.setAttribute("tabindex", "-1");
        link.setAttribute("aria-disabled", "true");
      }
    }
  }

  reset() {
    this.clearPendingAction();
    this._clearLocatedHighlight();
    window.clearTimeout(this._oppPulseTimer);
    this._oppPulseTimer = null;
    this._oppPulseUntil = 0;
    this._oppPulsePriority = 0;
    this.oppFinished = false;
    this.oppFinishedAtMs = null;
    this._viewerScrollPausedUntil = 0;
    this._lastDriverScrollRatio = null;
    this.currentLinkStates = {};
    this.currentSuggestions = [];

    this.currentNodeId = null;
    this.activeDepth = 0;
    this._lastSyncedLinkMode = null;
    this.ownTitleEl.textContent = "Loading…";
    this.ownBodyEl.textContent = "";
    this.toastStackEl.textContent = "";
    this._setOppPill("Active", "");
    this.clearPaneError();
    this.linkNav.reset();
    this.linkNav.setActiveTab("links");
    this.targetMatches.reset();
    this.treemap.reset();

    clearTraceCache(document.getElementById("minimap-own"));
    clearTraceCache(document.getElementById("minimap-rival"));
    const rivalBox = document.getElementById("minimap-rival-box");
    if (rivalBox) rivalBox.hidden = true;
    this._syncInteractiveControls();
  }

  _purgePingToasts() {
    if (!this.toastStackEl) return;
    for (const toast of this.toastStackEl.querySelectorAll("[data-ping-node-id]")) {
      toast.remove();
    }
  }

  applyProseBadges() {
    const suggestedByProseId = new Map();
    for (const s of this.currentSuggestions) {
      const ids =
        Array.isArray(s.prose_link_ids) && s.prose_link_ids.length > 0
          ? s.prose_link_ids
          : [s.clicked_link_id || s.nav_link_id];
      for (const pid of ids) {
        if (pid) {
          suggestedByProseId.set(pid, s);
        }
      }
    }

    for (const link of this.ownBodyEl.querySelectorAll("a.wiki-link[data-link-id]")) {
      const lid = link.getAttribute("data-link-id");
      if (!link.hasAttribute("data-base-title")) {
        link.setAttribute("data-base-title", link.getAttribute("title") || "");
      }
      const baseTitle = link.getAttribute("data-base-title") || "";
      const state = this.currentLinkStates[lid] || "";
      const suggestion = suggestedByProseId.get(lid) || null;
      const isBlocked = state === "blocked";
      const isVisited = !isBlocked && state === "visited";
      const isDead = !isBlocked && !isVisited && state === "dead_end";
      const isSuggested = !isBlocked && Boolean(suggestion);

      link.classList.toggle("is-blocked", isBlocked);
      link.classList.toggle("is-visited", isVisited);
      link.classList.toggle("is-dead-end", isDead);
      link.classList.toggle("is-suggested", isSuggested);
      if (isBlocked) {
        link.setAttribute("data-blocked", "true");
        link.setAttribute("aria-disabled", "true");
      } else {
        link.removeAttribute("data-blocked");
      }

      const notes = [];
      if (isBlocked) notes.push("Claimed by the other team");
      else if (isVisited) notes.push("Visited");
      else if (isDead) notes.push("Dead end");
      if (isSuggested) notes.push(`Suggested by ${suggestion.suggested_by}`);

      if (notes.length > 0) {
        link.setAttribute(
          "title",
          baseTitle ? `${baseTitle} — ${notes.join(" · ")}` : notes.join(" · ")
        );
      } else if (baseTitle) {
        link.setAttribute("title", baseTitle);
      } else {
        link.removeAttribute("title");
      }
    }
  }

  renderOwnArticle(msg) {
    const activeEl = document.activeElement;
    const minimapOwnEl = document.getElementById("minimap-own");
    const focusInPingToast = Boolean(
      activeEl &&
        this.toastStackEl?.contains(activeEl) &&
        activeEl.closest?.("[data-ping-node-id]")
    );
    const shouldMoveFocusToTitle = Boolean(
      activeEl &&
        (activeEl === document.body ||
          focusInPingToast ||
          this.ownBodyEl.contains(activeEl) ||
          this.treemap.rootEl?.contains(activeEl) ||
          this.linkNav.bodyEl?.contains(activeEl) ||
          minimapOwnEl?.contains(activeEl) ||
          activeEl === this.backBtn)
    );

    this.clearPendingAction();
    this._clearLocatedHighlight();
    this._purgePingToasts();
    this._viewerScrollPausedUntil = 0;
    this._lastDriverScrollRatio = null;

    this.currentNodeId = msg.node_id;
    const pathLen = Array.isArray(msg.active_path) ? msg.active_path.length : 1;
    this.activeDepth = Math.max(0, pathLen - 1);

    const articleTitle = msg.display_title || msg.canonical_title || "Wikipedia";
    this.ownTitleEl.textContent = articleTitle;
    this.ownSourceLinkEl.href = safeWikiUrl(msg.source_url) || "https://en.wikipedia.org/";

    const uniqueCount =
      typeof msg.unique_link_count === "number"
        ? msg.unique_link_count
        : (msg.link_sections || []).reduce((acc, s) => acc + (s.links?.length || 0), 0);
    const linkWord = uniqueCount === 1 ? "link" : "links";

    // Server-sanitized HTML allowlisted by BeautifulSoup on the backend
    this.ownBodyEl.innerHTML = msg.html || "";
    for (const img of this.ownBodyEl.querySelectorAll("img:not([alt])")) {
      img.setAttribute("alt", "");
    }
    this.ownScrollEl.scrollTop = 0;
    this.clearPaneError();

    this.currentLinkStates = msg.link_states || {};
    this.currentSuggestions = Array.isArray(msg.suggestions) ? msg.suggestions : [];
    this.applyProseBadges();

    this._lastSyncedLinkMode = null;
    this.linkNav.renderSections(msg.link_sections || [], uniqueCount, {
      linkStates: this.currentLinkStates,
      suggestions: this.currentSuggestions,
    });
    this.treemap.setArticle({
      articleTitle,
      linkSections: msg.link_sections || [],
      linkStates: this.currentLinkStates,
      suggestions: this.currentSuggestions,
    });
    this.targetMatches.indexArticle();
    this._syncInteractiveControls();

    if (this.liveAnnouncerEl) {
      this.liveAnnouncerEl.textContent = `Loaded ${articleTitle}, ${uniqueCount} ${linkWord}.`;
    }
    if (shouldMoveFocusToTitle && document.body.dataset.view === "race") {
      this.ownTitleEl?.focus({ preventScroll: true });
    }
  }

  handleLinkStatesUpdate(msg) {
    if (!msg || !this.currentNodeId || msg.node_id !== this.currentNodeId) {
      return;
    }
    this.currentLinkStates = msg.link_states || {};
    if (Array.isArray(msg.suggestions)) {
      this.currentSuggestions = msg.suggestions;
      const validNavIds = new Set(
        this.currentSuggestions.map((s) => s.nav_link_id || s.clicked_link_id).filter(Boolean)
      );
      if (this.toastStackEl) {
        for (const toast of this.toastStackEl.querySelectorAll("[data-ping-nav-id]")) {
          const navId = toast.dataset.pingNavId;
          if (navId && !validNavIds.has(navId)) {
            toast.remove();
          }
        }
      }
    }
    this.applyProseBadges();
    const linksInteractive =
      (this.isDriver && this.canNavigate) ||
      (!this.isDriver && this.isRaceActive && !this.isSolo);
    this._lastSyncedLinkMode = null;
    this._syncArticleLinkInteractivity(linksInteractive);
    this.linkNav.updateLinkBadges({
      linkStates: this.currentLinkStates,
      suggestions: this.currentSuggestions,
    });
    this.treemap.updateLinkBadges({
      linkStates: this.currentLinkStates,
      suggestions: this.currentSuggestions,
    });
  }

  handleTeammateLinkPing(msg) {
    if (!msg || !this.currentNodeId || msg.node_id !== this.currentNodeId) {
      return;
    }
    this.currentSuggestions = Array.isArray(msg.suggestions) ? msg.suggestions : [];
    this.applyProseBadges();
    this.linkNav.updateLinkBadges({
      linkStates: this.currentLinkStates,
      suggestions: this.currentSuggestions,
    });
    this.treemap.updateLinkBadges({
      linkStates: this.currentLinkStates,
      suggestions: this.currentSuggestions,
    });

    const ping = msg.ping;
    if (!ping || !this.toastStackEl) return;

    const navKey = ping.nav_link_id || ping.clicked_link_id || "";
    if (navKey) {
      const priorSame = this.toastStackEl.querySelector(
        `[data-ping-nav-id="${CSS.escape(navKey)}"]`
      );
      if (priorSame) {
        if (priorSame.contains(document.activeElement)) {
          this.ownTitleEl?.focus({ preventScroll: true });
        }
        priorSame.remove();
      }
    }
    const activePingToasts = Array.from(this.toastStackEl.querySelectorAll("[data-ping-node-id]"));
    while (activePingToasts.length >= 3) {
      const oldest = activePingToasts.shift();
      if (oldest) {
        if (oldest.contains(document.activeElement)) {
          this.ownTitleEl?.focus({ preventScroll: true });
        }
        oldest.remove();
      }
    }

    const toast = document.createElement("div");
    toast.className = "drama-toast kind-link_ping";
    toast.dataset.pingNodeId = msg.node_id;
    if (navKey) {
      toast.dataset.pingNavId = navKey;
    }

    const copySpan = document.createElement("span");
    copySpan.className = "drama-toast-copy";
    const sameTitle =
      !ping.target_title ||
      ping.target_title.trim().toLowerCase() === String(ping.label || "").trim().toLowerCase();
    const targetSuffix = sameTitle ? "" : ` (${ping.target_title})`;
    copySpan.textContent = `★ ${ping.suggested_by} suggested “${ping.label}”${targetSuffix}`;

    const locateBtn = document.createElement("button");
    locateBtn.type = "button";
    locateBtn.className = "btn btn-xs drama-toast-action";
    locateBtn.textContent = "Locate";
    locateBtn.setAttribute("aria-label", `Locate suggested link ${ping.label} in article`);
    locateBtn.addEventListener("click", () => {
      if (this.viewMode === "treemap") {
        this.locateLinkInArticle(ping.nav_link_id || ping.clicked_link_id, {
          moveFocus: true,
          sectionId: ping.section_id || null,
          fallbackTargetTitle: ping.target_title || null,
        });
      } else {
        this.locateLinkInArticle(ping.clicked_link_id || ping.nav_link_id, { moveFocus: true });
      }
    });

    toast.append(copySpan, locateBtn);
    this.toastStackEl.appendChild(toast);

    let dismissTimer = null;
    const armDismiss = (delayMs = 6500) => {
      window.clearTimeout(dismissTimer);
      dismissTimer = window.setTimeout(() => {
        if (!toast.isConnected) return;
        if (toast.matches(":hover") || toast.contains(document.activeElement)) {
          armDismiss(2500);
          return;
        }
        toast.remove();
      }, delayMs);
    };
    toast.addEventListener("pointerenter", () => window.clearTimeout(dismissTimer));
    toast.addEventListener("pointerleave", () => armDismiss(2500));
    toast.addEventListener("focusin", () => window.clearTimeout(dismissTimer));
    toast.addEventListener("focusout", (event) => {
      if (!toast.contains(event.relatedTarget)) {
        armDismiss(2500);
      }
    });
    armDismiss(6500);
  }

  _clearLocatedHighlight() {
    window.clearTimeout(this._locateTimer);
    this._locateTimer = null;
    if (this._locateCleanup) {
      this._locateCleanup();
      this._locateCleanup = null;
    }
    if (this._locatedEl) {
      this._locatedEl.classList.remove("is-located");
      this._locatedEl = null;
    }
  }

  _scrollContainerToOffset(targetEl, offsetPx) {
    if (!targetEl || !this.ownScrollEl) return;
    const scrollRect = this.ownScrollEl.getBoundingClientRect();
    const targetRect = targetEl.getBoundingClientRect();
    const nextTop = Math.max(
      0,
      Math.round(targetRect.top - scrollRect.top + this.ownScrollEl.scrollTop - offsetPx)
    );
    const prefersReduced = Boolean(
      window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches
    );
    this.ownScrollEl.scrollTo({
      top: nextTop,
      behavior: prefersReduced ? "auto" : "smooth",
    });
  }

  _scrollContainerToElement(targetEl, verticalRatio = 0.32) {
    if (!targetEl || !this.ownScrollEl) return;
    this._scrollContainerToOffset(targetEl, this.ownScrollEl.clientHeight * verticalRatio);
  }

  locateLinkInArticle(
    linkId,
    { moveFocus = false, sectionId = null, fallbackTargetTitle = null } = {}
  ) {
    if (!linkId) return;
    this.linkNav.closeMobileDrawerIfOpen();

    if (this.viewMode === "treemap") {
      let resolvedId = linkId;
      let resolvedSectionId = sectionId;
      let resolvedTarget = fallbackTargetTitle;
      if (!this.treemap.tileMetaByLinkId.has(linkId)) {
        const matchSuggestion = this.currentSuggestions.find(
          (s) =>
            s.clicked_link_id === linkId ||
            (Array.isArray(s.prose_link_ids) && s.prose_link_ids.includes(linkId))
        );
        if (matchSuggestion) {
          resolvedId = matchSuggestion.nav_link_id || linkId;
          resolvedSectionId = resolvedSectionId || matchSuggestion.section_id || null;
          resolvedTarget = resolvedTarget || matchSuggestion.target_title || null;
        }
        if (!resolvedTarget) {
          const proseAnchor = this.ownBodyEl.querySelector(
            `a.wiki-link[data-link-id="${CSS.escape(linkId)}"]`
          );
          if (proseAnchor) {
            resolvedTarget = proseAnchor.textContent?.trim() || null;
          }
        }
      }
      this.treemap.locateTile(resolvedId, {
        sectionId: resolvedSectionId,
        fallbackTargetTitle: resolvedTarget,
        moveFocus,
      });
      return;
    }

    const target = this.ownBodyEl.querySelector(
      `a.wiki-link[data-link-id="${CSS.escape(linkId)}"]`
    );
    if (!target) return;

    this._pauseViewerScrollSync();
    this._clearLocatedHighlight();
    this._scrollContainerToElement(target, 0.34);

    target.classList.add("is-located");
    this._locatedEl = target;
    if (moveFocus) {
      target.focus({ preventScroll: true });
    }

    const scroller = this.ownScrollEl;
    let settled = false;
    let fallbackTimer = null;
    const cleanup = () => {
      scroller.removeEventListener("scrollend", onSettled);
      window.clearTimeout(fallbackTimer);
      fallbackTimer = null;
    };
    const onSettled = () => {
      if (settled) return;
      settled = true;
      cleanup();
      if (this._locateCleanup === cleanup) {
        this._locateCleanup = null;
      }
      if (this._locatedEl !== target) return;
      target.classList.remove("is-located");
      void target.getBoundingClientRect();
      target.classList.add("is-located");
      window.clearTimeout(this._locateTimer);
      this._locateTimer = window.setTimeout(() => {
        if (this._locatedEl === target) {
          target.classList.remove("is-located");
          this._locatedEl = null;
        }
        this._locateTimer = null;
      }, 2800);
    };
    this._locateCleanup = cleanup;
    scroller.addEventListener("scrollend", onSettled);
    fallbackTimer = window.setTimeout(onSettled, 900);
  }

  jumpToSection(sectionId) {
    if (!sectionId) return;
    if (this.viewMode === "treemap") {
      this.linkNav.closeMobileDrawerIfOpen();
      this.treemap.zoomToSection(sectionId, { moveFocus: true });
      return;
    }
    if (!this.ownScrollEl) return;
    this._pauseViewerScrollSync();
    if (sectionId === "sec-overview") {
      const prefersReduced = Boolean(
        window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches
      );
      this.ownScrollEl.scrollTo({ top: 0, behavior: prefersReduced ? "auto" : "smooth" });
      this.ownTitleEl?.focus({ preventScroll: true });
      this.linkNav.updateActiveSectionFromScroll();
      return;
    }
    const target = this.ownBodyEl.querySelector(`[data-section-id="${CSS.escape(sectionId)}"]`);
    if (target) {
      this._scrollContainerToOffset(target, 28);
      if (!target.hasAttribute("tabindex")) {
        target.setAttribute("tabindex", "-1");
      }
      target.focus({ preventScroll: true });
    }
  }

  applyTeammateScroll(ratio) {
    if (typeof ratio !== "number" || !Number.isFinite(ratio)) return;
    this._lastDriverScrollRatio = Math.max(0, Math.min(1, ratio));
    if (this.isDriver || !this.followDriverScroll || this.viewMode !== "article") return;
    if (Date.now() < this._viewerScrollPausedUntil) return;
    this._applyScrollRatio(this._lastDriverScrollRatio);
  }

  _setOppPill(text, modifierClass) {
    if (!this.oppStatusPillEl) return;
    this.oppStatusPillEl.textContent = text;
    this.oppStatusPillEl.className = modifierClass
      ? `opp-status-pill ${modifierClass}`
      : "opp-status-pill";
  }

  _pulseOpponentStatus(kind, steps = 0) {
    if (this.oppFinished) return;
    const priority = ALERT_PRIORITY[kind] || 1;
    const now = Date.now();
    if (now < this._oppPulseUntil && priority < this._oppPulsePriority) {
      return;
    }

    const labelMap = {
      move: "Moved",
      rollback: steps > 0 ? `Back ${steps}` : "Went back",
      paths_crossed: "Paths Crossed",
      match_point: "Match Point!",
    };
    this._setOppPill(labelMap[kind] || "Active", `pulse-${kind}`);
    this._oppPulsePriority = priority;
    this._oppPulseUntil = now + 2400;

    window.clearTimeout(this._oppPulseTimer);
    this._oppPulseTimer = window.setTimeout(() => {
      this._oppPulseTimer = null;
      this._oppPulseUntil = 0;
      this._oppPulsePriority = 0;
      if (this.oppFinished) {
        this._setOppPill(this._finishedPillText(), "is-finished");
      } else {
        this._setOppPill("Active", "");
      }
    }, 2400);
  }

  showDramaAlert(alert) {
    const toast = document.createElement("div");
    toast.className = `drama-toast kind-${alert.kind}`;
    toast.textContent = alert.message || "";
    this.toastStackEl.appendChild(toast);

    if (alert.team_id === this.oppTeamId || alert.kind === "paths_crossed") {
      this._pulseOpponentStatus(alert.kind, alert.steps || 0);
    }

    window.setTimeout(() => {
      toast.remove();
    }, 4200);
  }

  showJoinToast(message) {
    if (!this.toastStackEl || !message) return;
    const toast = document.createElement("div");
    toast.className = "drama-toast kind-player_joined";
    toast.textContent = message;
    this.toastStackEl.appendChild(toast);
    window.setTimeout(() => {
      toast.remove();
    }, 3500);
  }

  showPaneError(message) {
    this.clearPendingAction();
    this.ownErrorEl.textContent = message;
    this.ownErrorEl.hidden = false;
  }

  clearPaneError() {
    this.ownErrorEl.textContent = "";
    this.ownErrorEl.hidden = true;
  }
}
