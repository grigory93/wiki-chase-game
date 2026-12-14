/**
 * Focused V2 Race Workspace Controller:
 * - Renders server-sanitized own article + delegates section links to LinkNavigator
 * - Coordinates shared deadlock-free pendingActionNodeId guard across prose links,
 *   Left Link Navigator hops, ← Back button, and Your Team Trace ancestor clicks
 * - Performs container-scoped Locate-in-Article scrolling + .is-located highlight pulse
 * - Syncs Teammate Viewer scroll with a 4000ms user-gesture-only local grace pause
 * - Renders drama alert toasts & priority/sticky Opponent Trace status pill
 */

import { LinkNavigator } from "./link_nav.js";
import { clearTraceCache } from "./trace.js";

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

export class RaceViewController {
  constructor({ sendMessage }) {
    this.sendMessage = sendMessage;
    this.currentNodeId = null;
    this.activeDepth = 0;
    this.isDriver = false;
    this.canNavigate = false;
    this.ownTeamId = "A";
    this.oppTeamId = "B";
    this.oppFinished = false;

    this.pendingActionNodeId = null;
    this._pendingUnlockTimer = null;

    this.lastScrollSentAt = 0;
    this._viewerScrollPausedUntil = 0;

    this._locatedEl = null;
    this._locateTimer = null;
    this._locateCleanup = null;

    this._oppPulseTimer = null;
    this._oppPulseUntil = 0;
    this._oppPulsePriority = 0;
    this._lastSyncedDriverActive = null;

    this.ownTitleEl = document.getElementById("own-article-title");
    this.ownLinkSummaryEl = document.getElementById("own-link-summary");
    this.ownBodyEl = document.getElementById("own-article-body");
    this.ownScrollEl = document.getElementById("own-scroll");
    this.ownSourceLinkEl = document.getElementById("own-source-link");
    this.ownErrorEl = document.getElementById("own-pane-error");
    this.ownRoleBadgeEl = document.getElementById("own-role-badge");
    this.ownTraceHintEl = document.getElementById("minimap-own-hint");
    this.backBtn = document.getElementById("btn-back");
    this.liveAnnouncerEl = document.getElementById("sr-live-announcer");

    this.oppStatusPillEl = document.getElementById("opp-trace-status");
    this.toastStackEl = document.getElementById("drama-toast-stack");

    this.linkNav = new LinkNavigator({
      canHop: () => this.isDriver && this.canNavigate,
      onHop: (linkId) => this.requestNavigate(linkId),
      onLocate: (linkId, opts) => this.locateLinkInArticle(linkId, opts),
      onJumpSection: (sectionId) => this.jumpToSection(sectionId),
      scrollContainer: this.ownScrollEl,
      articleBody: this.ownBodyEl,
    });

    this._bindEvents();
  }

  _bindEvents() {
    this.ownBodyEl.addEventListener("click", (event) => {
      const link = event.target.closest("a.wiki-link");
      if (!link) return;
      event.preventDefault();
      const linkId = link.getAttribute("data-link-id");
      if (linkId) {
        this.requestNavigate(linkId);
      }
    });

    this.ownBodyEl.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      const link = event.target.closest("a.wiki-link");
      if (!link) return;
      event.preventDefault();
      const linkId = link.getAttribute("data-link-id");
      if (linkId) {
        this.requestNavigate(linkId);
      }
    });

    this.backBtn.addEventListener("click", () => {
      this.requestRollback(null);
    });

    // Driver outgoing scroll sync (throttled)
    this.ownScrollEl.addEventListener(
      "scroll",
      () => {
        if (!this.isDriver || !this.canNavigate) return;
        const now = Date.now();
        if (now - this.lastScrollSentAt < 150) return;
        this.lastScrollSentAt = now;

        const maxScroll = this.ownScrollEl.scrollHeight - this.ownScrollEl.clientHeight;
        const ratio = maxScroll > 0 ? this.ownScrollEl.scrollTop / maxScroll : 0;
        this.sendMessage({ type: "scroll_sync", scroll_ratio: Number(ratio.toFixed(4)) });
      },
      { passive: true }
    );

    // Teammate Viewer local user-gesture scroll grace pause (never triggered by programmatic scrollTop)
    const markViewerGesture = () => {
      if (!this.isDriver) {
        this._pauseViewerScrollSync();
      }
    };
    this.ownScrollEl.addEventListener("wheel", markViewerGesture, { passive: true });
    this.ownScrollEl.addEventListener("touchmove", markViewerGesture, { passive: true });
    this.ownScrollEl.addEventListener("pointerdown", markViewerGesture, { passive: true });
    this.ownScrollEl.addEventListener("keydown", (event) => {
      if (!this.isDriver && SCROLL_KEYS.has(event.key)) {
        this._pauseViewerScrollSync();
      }
    });
  }

  _pauseViewerScrollSync(durationMs = 4000) {
    this._viewerScrollPausedUntil = Date.now() + durationMs;
  }

  _lockPendingAction(nodeId) {
    window.clearTimeout(this._pendingUnlockTimer);
    this.pendingActionNodeId = nodeId;
    this._pendingUnlockTimer = window.setTimeout(() => {
      this.clearPendingAction();
    }, 5000);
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

  setPermissions({ isDriver, canNavigate }) {
    this.isDriver = Boolean(isDriver);
    this.canNavigate = Boolean(canNavigate);
    if (!this.isDriver || !this.canNavigate) {
      this.clearPendingAction();
    }
    this._syncInteractiveControls();
  }

  syncTeamContext({ ownTeamId, oppTeamId, oppFinished, activeHops, currentNodeId }) {
    this.ownTeamId = ownTeamId || "A";
    this.oppTeamId = oppTeamId || "B";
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
      this._setOppPill("Finished ✓", "is-finished");
    } else if (!this._oppPulseTimer && this.oppStatusPillEl?.classList.contains("is-finished")) {
      this._setOppPill("Watching", "");
    }
    this._syncInteractiveControls();
  }

  _syncInteractiveControls() {
    const driverActive = this.isDriver && this.canNavigate;
    const isBusy = this.pendingActionNodeId !== null;

    this.ownRoleBadgeEl.textContent = this.isDriver ? "Driver" : "Viewer";
    this.ownRoleBadgeEl.classList.toggle("viewer", !this.isDriver);
    this.ownBodyEl.classList.toggle("viewer-readonly", !driverActive);
    this.backBtn.disabled = !(driverActive && this.activeDepth > 0 && !isBusy);
    this._syncArticleLinkInteractivity(driverActive);

    if (this.ownTraceHintEl) {
      this.ownTraceHintEl.textContent = driverActive
        ? "Click an earlier node to roll back"
        : "Active branching path";
    }

    this.linkNav.setPermissions({
      isDriver: this.isDriver,
      canNavigate: this.canNavigate,
      isBusy,
    });
  }

  _syncArticleLinkInteractivity(driverActive) {
    if (this._lastSyncedDriverActive === driverActive) {
      return;
    }
    this._lastSyncedDriverActive = driverActive;
    for (const link of this.ownBodyEl.querySelectorAll("a.wiki-link")) {
      if (driverActive) {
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
    this._viewerScrollPausedUntil = 0;

    this.currentNodeId = null;
    this.activeDepth = 0;
    this._lastSyncedDriverActive = null;
    this.ownTitleEl.textContent = "Loading…";
    if (this.ownLinkSummaryEl) {
      this.ownLinkSummaryEl.textContent = "";
    }
    this.ownBodyEl.textContent = "";
    this.toastStackEl.textContent = "";
    this._setOppPill("Watching", "");
    this.clearPaneError();
    this.linkNav.reset();

    clearTraceCache(document.getElementById("minimap-own"));
    clearTraceCache(document.getElementById("minimap-opp"));
    const ownInspector = document.getElementById("inspector-own");
    const oppInspector = document.getElementById("inspector-opp");
    if (ownInspector) ownInspector.textContent = "";
    if (oppInspector) oppInspector.textContent = "";
    this._syncInteractiveControls();
  }

  renderOwnArticle(msg) {
    const activeEl = document.activeElement;
    const minimapOwnEl = document.getElementById("minimap-own");
    const shouldMoveFocusToTitle = Boolean(
      activeEl &&
        (activeEl === document.body ||
          this.ownBodyEl.contains(activeEl) ||
          this.linkNav.panelEl?.contains(activeEl) ||
          minimapOwnEl?.contains(activeEl) ||
          activeEl === this.backBtn)
    );

    this.clearPendingAction();
    this._clearLocatedHighlight();
    this._viewerScrollPausedUntil = 0;

    this.currentNodeId = msg.node_id;
    const pathLen = Array.isArray(msg.active_path) ? msg.active_path.length : 1;
    this.activeDepth = Math.max(0, pathLen - 1);

    const articleTitle = msg.display_title || msg.canonical_title || "Wikipedia";
    this.ownTitleEl.textContent = articleTitle;
    this.ownSourceLinkEl.href = msg.source_url || "https://en.wikipedia.org/";

    const uniqueCount =
      typeof msg.unique_link_count === "number"
        ? msg.unique_link_count
        : (msg.link_sections || []).reduce((acc, s) => acc + (s.links?.length || 0), 0);
    const destWord = uniqueCount === 1 ? "destination" : "destinations";
    if (this.ownLinkSummaryEl) {
      this.ownLinkSummaryEl.textContent = `${uniqueCount} ${destWord}`;
    }

    // Server-sanitized HTML allowlisted by BeautifulSoup on the backend
    this.ownBodyEl.innerHTML = msg.html || "";
    for (const img of this.ownBodyEl.querySelectorAll("img:not([alt])")) {
      img.setAttribute("alt", "");
    }
    this.ownScrollEl.scrollTop = 0;
    this.clearPaneError();

    this._lastSyncedDriverActive = null;
    this.linkNav.renderSections(msg.link_sections || [], uniqueCount);
    this._syncInteractiveControls();

    if (this.liveAnnouncerEl) {
      this.liveAnnouncerEl.textContent = `Loaded ${articleTitle}, ${uniqueCount} ${destWord}.`;
    }
    if (shouldMoveFocusToTitle && document.body.dataset.view === "race") {
      this.ownTitleEl?.focus({ preventScroll: true });
    }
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

  locateLinkInArticle(linkId, { moveFocus = false } = {}) {
    if (!linkId) return;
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

    // Restart the pulse once scrolling settles so it is visible on arrival in every engine
    // (Firefox's smooth scroll can outlast a highlight started at click time).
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
      void target.getBoundingClientRect(); // force reflow so the animation replays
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
    if (!sectionId || !this.ownScrollEl) return;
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
      // Fixed 28px top offset ensures h2 always crosses the 96px scroll-spy threshold on tall screens
      this._scrollContainerToOffset(target, 28);
      if (!target.hasAttribute("tabindex")) {
        target.setAttribute("tabindex", "-1");
      }
      target.focus({ preventScroll: true });
    }
  }

  applyTeammateScroll(ratio) {
    if (this.isDriver) return;
    if (Date.now() < this._viewerScrollPausedUntil) return;
    const maxScroll = this.ownScrollEl.scrollHeight - this.ownScrollEl.clientHeight;
    if (maxScroll > 0) {
      this.ownScrollEl.scrollTop = Math.round(maxScroll * ratio);
    }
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
      rollback: steps > 0 ? `Rolled back ${steps}` : "Rolled back",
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
        this._setOppPill("Finished ✓", "is-finished");
      } else {
        this._setOppPill("Watching", "");
      }
    }, 2400);
  }

  showDramaAlert(alert) {
    const toast = document.createElement("div");
    toast.className = `drama-toast kind-${alert.kind}`;
    const prefixMap = {
      move: "Move · ",
      rollback: "Rollback · ",
      paths_crossed: "Paths Crossed · ",
      match_point: "Match Point · ",
    };
    toast.textContent = `${prefixMap[alert.kind] || ""}${alert.message}`;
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
