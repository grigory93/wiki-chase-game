/**
 * Scout-First Section-Grouped Left Link Navigator (V4):
 * - Groups deduplicated outgoing Wikipedia links by section (Overview, Quick Facts, body <h2>)
 * - Deliberately omits keyword search/filter input to preserve tactical link-racing gameplay
 * - Clicking a link's label scrolls to and highlights the link in the article (never auto-hops)
 * - Trailing action button dynamically switches between Hop (Driver) and Suggest (Teammate Viewer)
 * - Displays per-team visited (↺), dead-end (✕), and teammate-suggested (★) badges in-place
 * - Manages responsive < 960px overlay drawer (matchMedia sync, inert background, Escape/backdrop close)
 */

const SVG_NS = "http://www.w3.org/2000/svg";

function normalizeCompareText(value) {
  return String(value || "")
    .replace(/[\s_]+/g, " ")
    .trim()
    .toLowerCase();
}

function createIconSvg(pathList, className = "icon-svg icon-xs") {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", className);
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.9");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  for (const d of pathList) {
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("d", d);
    svg.appendChild(p);
  }
  return svg;
}

function setVisualAndSrText(el, visualText, srText) {
  if (!el) return;
  el.textContent = "";
  const vis = document.createElement("span");
  vis.setAttribute("aria-hidden", "true");
  vis.textContent = visualText;
  const sr = document.createElement("span");
  sr.className = "sr-only";
  sr.textContent = srText;
  el.append(vis, sr);
}

const LINK_NAV_WIDTH_KEY = "wiki_chase_link_nav_width";
const LINK_NAV_DEFAULT_WIDTH = 300;
const LINK_NAV_MIN_WIDTH = 220;
const LINK_NAV_MAX_WIDTH = 560;

export class LinkNavigator {
  constructor({
    canHop,
    canSuggest,
    onHop,
    onSuggest,
    onLocate,
    onJumpSection,
    scrollContainer,
    articleBody,
  }) {
    this.canHop = canHop || (() => false);
    this.canSuggest = canSuggest || (() => false);
    this.onHop = onHop || (() => {});
    this.onSuggest = onSuggest || (() => {});
    this.onLocate = onLocate || (() => {});
    this.onJumpSection = onJumpSection || (() => {});
    this.scrollContainer = scrollContainer;
    this.articleBody = articleBody;
    this.wikiPaneEl = scrollContainer?.closest(".wiki-pane") || scrollContainer;

    this.panelEl = document.getElementById("link-nav-panel");
    this.backdropEl = document.getElementById("link-nav-backdrop");
    this.expandRailBtn = document.getElementById("btn-expand-links");
    this.collapseBtn = document.getElementById("btn-collapse-links");
    this.collapseAllBtn = document.getElementById("btn-collapse-all-links");
    this.expandAllBtn = document.getElementById("btn-expand-all-links");
    this.summaryEl = document.getElementById("link-nav-summary");
    this.bodyEl = document.getElementById("link-nav-body");
    this.matchesBodyEl = document.getElementById("matches-nav-body");
    this.tabLinksBtn = document.getElementById("tab-page-links");
    this.tabMatchesBtn = document.getElementById("tab-matches");
    this.sectionActionsEl = document.getElementById("link-nav-section-actions");
    this.activeTab = "links";
    this.resizerEl = document.getElementById("link-nav-resizer");
    this.workspaceEl = document.getElementById("race-workspace");
    this._widthSheet = null;
    this._dragState = null;

    this.mediaQuery = window.matchMedia("(max-width: 959px)");
    this.isDesktopOpen = true;
    this.isMobileOpen = false;
    this._permState = {
      isDriver: false,
      canNavigate: false,
      isSolo: false,
      isBusy: false,
    };

    this.sectionMap = new Map();
    this.sectionRecords = new Map();
    this.rowRecords = new Map();
    this.sectionControls = [];
    this.jumpBtnMap = new Map();
    this._sectionHeadings = [];
    this.activeSectionId = null;
    this._spyRaf = 0;

    this._bindEvents();
    this._initResizer();
    this._syncPanelVisibility();
  }

  /* ---------- Resizable width (CSP-safe constructable stylesheet, no inline styles) ---------- */

  _initResizer() {
    if (!this.resizerEl) return;
    const supportsSheets =
      typeof CSSStyleSheet === "function" &&
      "adoptedStyleSheets" in document &&
      typeof CSSStyleSheet.prototype.replaceSync === "function";
    if (!supportsSheets) {
      this.resizerEl.remove();
      this.resizerEl = null;
      return;
    }
    this._widthSheet = new CSSStyleSheet();
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, this._widthSheet];

    const saved = Number(sessionStorage.getItem(LINK_NAV_WIDTH_KEY));
    this.setPanelWidth(Number.isFinite(saved) && saved > 0 ? saved : LINK_NAV_DEFAULT_WIDTH, {
      persist: false,
    });

    this.resizerEl.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || this._isMobileViewport()) return;
      event.preventDefault();
      this.resizerEl.setPointerCapture(event.pointerId);
      this._dragState = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startWidth: this.panelEl.getBoundingClientRect().width,
      };
      document.body.classList.add("is-resizing-nav");
    });
    this.resizerEl.addEventListener("pointermove", (event) => {
      if (!this._dragState || event.pointerId !== this._dragState.pointerId) return;
      const delta = event.clientX - this._dragState.startX;
      this.setPanelWidth(this._dragState.startWidth + delta, { persist: false });
    });
    const endDrag = (event) => {
      if (!this._dragState || event.pointerId !== this._dragState.pointerId) return;
      this._dragState = null;
      document.body.classList.remove("is-resizing-nav");
      this.setPanelWidth(this.currentWidth, { persist: true });
    };
    this.resizerEl.addEventListener("pointerup", endDrag);
    this.resizerEl.addEventListener("pointercancel", endDrag);
    this.resizerEl.addEventListener("dblclick", () => {
      this.setPanelWidth(LINK_NAV_DEFAULT_WIDTH, { persist: true });
    });
    this.resizerEl.addEventListener("keydown", (event) => {
      const step = event.shiftKey ? 64 : 16;
      let next = null;
      if (event.key === "ArrowLeft") next = this.currentWidth - step;
      else if (event.key === "ArrowRight") next = this.currentWidth + step;
      else if (event.key === "Home") next = LINK_NAV_MIN_WIDTH;
      else if (event.key === "End") next = this._maxPanelWidth();
      else if (event.key === "Enter") next = LINK_NAV_DEFAULT_WIDTH;
      if (next !== null) {
        event.preventDefault();
        this.setPanelWidth(next, { persist: true });
      }
    });
    window.addEventListener("resize", () => {
      if (this.currentWidth > this._maxPanelWidth()) {
        this.setPanelWidth(this.currentWidth, { persist: false });
      }
    });
  }

  _maxPanelWidth() {
    const workspaceWidth = this.workspaceEl?.clientWidth || window.innerWidth;
    return Math.max(LINK_NAV_MIN_WIDTH, Math.min(LINK_NAV_MAX_WIDTH, workspaceWidth - 380));
  }

  setPanelWidth(width, { persist = true } = {}) {
    if (!this._widthSheet) return;
    const clamped = Math.round(
      Math.min(this._maxPanelWidth(), Math.max(LINK_NAV_MIN_WIDTH, Number(width) || 0))
    );
    this.currentWidth = clamped;
    this._widthSheet.replaceSync(`:root { --link-nav-width: ${clamped}px; }`);
    this.resizerEl?.setAttribute("aria-valuenow", String(clamped));
    this.resizerEl?.setAttribute("aria-valuemax", String(this._maxPanelWidth()));
    if (persist) {
      sessionStorage.setItem(LINK_NAV_WIDTH_KEY, String(clamped));
    }
  }

  setActiveTab(tabName) {
    const next = tabName === "matches" ? "matches" : "links";
    this.activeTab = next;
    const isLinks = next === "links";
    if (this.tabLinksBtn) {
      this.tabLinksBtn.setAttribute("aria-selected", String(isLinks));
      this.tabLinksBtn.tabIndex = isLinks ? 0 : -1;
    }
    if (this.tabMatchesBtn) {
      this.tabMatchesBtn.setAttribute("aria-selected", String(!isLinks));
      this.tabMatchesBtn.tabIndex = !isLinks ? 0 : -1;
    }
    if (this.bodyEl) this.bodyEl.hidden = !isLinks;
    if (this.matchesBodyEl) this.matchesBodyEl.hidden = isLinks;
    if (this.sectionActionsEl) this.sectionActionsEl.hidden = !isLinks;
  }

  _isMobileViewport() {
    return Boolean(this.mediaQuery?.matches);
  }

  _bindEvents() {
    this.expandRailBtn?.addEventListener("click", () => {
      if (this._isMobileViewport()) {
        this._setMobileDrawerOpen(true);
      } else {
        this.isDesktopOpen = true;
        this._syncPanelVisibility();
        this.collapseBtn?.focus();
      }
    });

    this.collapseBtn?.addEventListener("click", () => {
      if (this._isMobileViewport()) {
        this._setMobileDrawerOpen(false, { restoreFocus: true });
      } else {
        this.isDesktopOpen = false;
        this._syncPanelVisibility();
        this.expandRailBtn?.focus();
      }
    });

    this.collapseAllBtn?.addEventListener("click", () => {
      this.collapseAll();
    });

    this.expandAllBtn?.addEventListener("click", () => {
      this.expandAll();
    });

    const tabs = [this.tabLinksBtn, this.tabMatchesBtn].filter(Boolean);
    for (const tab of tabs) {
      tab.addEventListener("click", () => {
        this.setActiveTab(tab === this.tabMatchesBtn ? "matches" : "links");
      });
      tab.addEventListener("keydown", (event) => {
        if (tabs.length < 2) return;
        const idx = tabs.indexOf(tab);
        let nextIdx = null;
        if (event.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
        else if (event.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
        else if (event.key === "Home") nextIdx = 0;
        else if (event.key === "End") nextIdx = tabs.length - 1;
        if (nextIdx !== null) {
          event.preventDefault();
          const nextTab = tabs[nextIdx];
          this.setActiveTab(nextTab === this.tabMatchesBtn ? "matches" : "links");
          nextTab.focus();
        }
      });
    }

    this.backdropEl?.addEventListener("click", () => {
      this._setMobileDrawerOpen(false, { restoreFocus: true });
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && this._isMobileViewport() && this.isMobileOpen) {
        event.preventDefault();
        this._setMobileDrawerOpen(false, { restoreFocus: true });
      }
    });

    const handleViewportChange = () => {
      if (!this._isMobileViewport()) {
        this.isMobileOpen = false;
      }
      this._syncPanelVisibility();
    };
    if (typeof this.mediaQuery.addEventListener === "function") {
      this.mediaQuery.addEventListener("change", handleViewportChange);
    }

    this.scrollContainer?.addEventListener(
      "scroll",
      () => {
        if (this._spyRaf) return;
        this._spyRaf = window.requestAnimationFrame(() => {
          this._spyRaf = 0;
          this.updateActiveSectionFromScroll();
        });
      },
      { passive: true }
    );
  }

  _setMobileDrawerOpen(open, { restoreFocus = false } = {}) {
    this.isMobileOpen = open;
    this._syncPanelVisibility();
    if (open) {
      this.collapseBtn?.focus();
    } else if (restoreFocus) {
      this.expandRailBtn?.focus();
    }
  }

  closeMobileDrawerIfOpen() {
    if (this._isMobileViewport() && this.isMobileOpen) {
      this._setMobileDrawerOpen(false, { restoreFocus: false });
    }
  }

  _syncPanelVisibility() {
    if (!this.panelEl) return;
    const isMobile = this._isMobileViewport();
    const isOpen = isMobile ? this.isMobileOpen : this.isDesktopOpen;

    this.panelEl.hidden = !isOpen;
    if (this.resizerEl) {
      this.resizerEl.hidden = !isOpen || isMobile;
    }
    if (this.expandRailBtn) {
      this.expandRailBtn.hidden = isOpen;
      this.expandRailBtn.setAttribute("aria-expanded", String(isOpen));
    }
    if (this.collapseBtn) {
      this.collapseBtn.setAttribute("aria-expanded", String(isOpen));
    }
    if (this.backdropEl) {
      this.backdropEl.hidden = !(isMobile && isOpen);
    }
    if (this.wikiPaneEl) {
      this.wikiPaneEl.inert = Boolean(isMobile && isOpen);
    }
  }

  collapseAll() {
    for (const { listEl, toggleBtn } of this.sectionControls) {
      listEl.hidden = true;
      toggleBtn.setAttribute("aria-expanded", "false");
    }
    this._syncBulkToggleButtons();
  }

  expandAll() {
    for (const { listEl, toggleBtn } of this.sectionControls) {
      listEl.hidden = false;
      toggleBtn.setAttribute("aria-expanded", "true");
    }
    this._syncBulkToggleButtons();
  }

  _syncBulkToggleButtons() {
    if (!this.collapseAllBtn || !this.expandAllBtn) return;
    if (this.sectionControls.length === 0) {
      this.collapseAllBtn.disabled = true;
      this.expandAllBtn.disabled = true;
      return;
    }
    const anyExpanded = this.sectionControls.some(({ listEl }) => !listEl.hidden);
    const anyCollapsed = this.sectionControls.some(({ listEl }) => listEl.hidden);
    this.collapseAllBtn.disabled = !anyExpanded;
    this.expandAllBtn.disabled = !anyCollapsed;
  }

  setPermissions({
    isDriver,
    canNavigate,
    isRaceActive = undefined,
    isSolo = false,
    isBusy = false,
  }) {
    const raceActive = isRaceActive === undefined ? Boolean(canNavigate) : Boolean(isRaceActive);
    this._permState = {
      isDriver: Boolean(isDriver),
      canNavigate: Boolean(canNavigate),
      isRaceActive: raceActive,
      isSolo: Boolean(isSolo),
      isBusy: Boolean(isBusy),
    };
    const driverActive = this._permState.isDriver && this._permState.canNavigate;
    const viewerCanSuggest =
      !this._permState.isDriver && this._permState.isRaceActive && !this._permState.isSolo;
    const linkStates = this._linkStates || {};

    for (const [linkId, rec] of this.rowRecords.entries()) {
      const isBlocked = linkStates[linkId] === "blocked";
      rec.hopBtn.hidden = !driverActive;
      rec.hopBtn.disabled = this._permState.isBusy || isBlocked;
      rec.pingBtn.hidden = !viewerCanSuggest;
      rec.pingBtn.disabled = isBlocked;
    }
  }

  reset() {
    window.cancelAnimationFrame(this._spyRaf);
    this._spyRaf = 0;
    this.sectionMap.clear();
    this.sectionRecords.clear();
    this.rowRecords.clear();
    this.sectionControls = [];
    this.jumpBtnMap.clear();
    this._sectionHeadings = [];
    this.activeSectionId = null;
    this.isMobileOpen = false;
    this._syncPanelVisibility();
    this._syncBulkToggleButtons();
    if (this.summaryEl) {
      this.summaryEl.title = "0 links";
      setVisualAndSrText(this.summaryEl, "0", "0 links");
    }
    if (this.bodyEl) {
      this.bodyEl.textContent = "";
    }
  }

  renderSections(
    sections = [],
    uniqueLinkCount = 0,
    { linkStates = {}, suggestions = [] } = {}
  ) {
    this.sectionMap.clear();
    this.sectionRecords.clear();
    this.rowRecords.clear();
    this.sectionControls = [];
    this.jumpBtnMap.clear();
    this._sectionHeadings = [];
    this.activeSectionId = null;
    this.bodyEl.textContent = "";

    const linkWord = uniqueLinkCount === 1 ? "link" : "links";
    const secCount = sections.length;
    const secWord = secCount === 1 ? "section" : "sections";
    const summaryLabel =
      secCount > 0
        ? `${uniqueLinkCount} ${linkWord} across ${secCount} ${secWord}`
        : "0 links";
    if (this.summaryEl) {
      this.summaryEl.title = summaryLabel;
      setVisualAndSrText(this.summaryEl, String(uniqueLinkCount), summaryLabel);
    }

    if (!sections || sections.length === 0) {
      const empty = document.createElement("p");
      empty.className = "link-nav-empty";
      empty.textContent = "No Wikipedia links on this page.";
      this.bodyEl.appendChild(empty);
      this._syncBulkToggleButtons();
      return;
    }

    for (const section of sections) {
      const sectionEl = document.createElement("section");
      sectionEl.className = "link-section";
      sectionEl.dataset.sectionId = section.section_id;

      const headerRow = document.createElement("div");
      headerRow.className = "link-section-header";

      const listId = `nav-list-${section.section_id}`;
      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "link-section-toggle";
      toggleBtn.setAttribute("aria-expanded", "false");
      toggleBtn.setAttribute("aria-controls", listId);

      const nameSpan = document.createElement("span");
      nameSpan.className = "link-section-name";
      nameSpan.textContent = section.title;

      const metaSpan = document.createElement("span");
      metaSpan.className = "link-section-meta";

      const badgeSuggestedEl = document.createElement("span");
      badgeSuggestedEl.className = "sec-state-badge sec-badge-suggested";
      badgeSuggestedEl.hidden = true;

      const badgeVisitedEl = document.createElement("span");
      badgeVisitedEl.className = "sec-state-badge sec-badge-visited";
      badgeVisitedEl.hidden = true;

      const badgeDeadEl = document.createElement("span");
      badgeDeadEl.className = "sec-state-badge sec-badge-dead";
      badgeDeadEl.hidden = true;

      const countSpan = document.createElement("span");
      countSpan.className = "link-section-count";
      const secLinkCount = (section.links || []).length;
      setVisualAndSrText(
        countSpan,
        String(secLinkCount),
        `, ${secLinkCount} ${secLinkCount === 1 ? "link" : "links"}`
      );

      const chevronSpan = document.createElement("span");
      chevronSpan.className = "link-section-chevron";
      chevronSpan.setAttribute("aria-hidden", "true");
      chevronSpan.appendChild(createIconSvg(["M4.5 6.2L8 9.8 11.5 6.2"]));

      metaSpan.append(badgeSuggestedEl, badgeVisitedEl, badgeDeadEl, countSpan, chevronSpan);
      toggleBtn.append(nameSpan, metaSpan);

      const jumpBtn = document.createElement("button");
      jumpBtn.type = "button";
      jumpBtn.className = "link-section-jump";
      jumpBtn.setAttribute("aria-label", `Jump to ${section.title} section in article`);
      jumpBtn.title = `Scroll to ${section.title}`;
      jumpBtn.appendChild(
        createIconSvg(["M3.5 4.5h9M3.5 8h5.5M3.5 11.5h9M11.2 6.5L13 8.2l-1.8 1.8"])
      );
      jumpBtn.addEventListener("click", () => {
        if (this._isMobileViewport() && this.isMobileOpen) {
          this._setMobileDrawerOpen(false, { restoreFocus: false });
        }
        this.onJumpSection(section.section_id);
      });

      const listEl = document.createElement("ul");
      listEl.id = listId;
      listEl.className = "link-section-list";
      listEl.hidden = true;

      toggleBtn.addEventListener("click", () => {
        const willHide = !listEl.hidden;
        listEl.hidden = willHide;
        toggleBtn.setAttribute("aria-expanded", String(!willHide));
        this._syncBulkToggleButtons();
      });

      for (const item of section.links || []) {
        const li = document.createElement("li");
        li.appendChild(this._createLinkRow(item, section.section_id));
        listEl.appendChild(li);
      }

      headerRow.append(toggleBtn, jumpBtn);
      sectionEl.append(headerRow, listEl);
      this.bodyEl.appendChild(sectionEl);
      this.sectionMap.set(section.section_id, sectionEl);
      this.sectionRecords.set(section.section_id, {
        section,
        sectionEl,
        badgeSuggestedEl,
        badgeVisitedEl,
        badgeDeadEl,
      });
      this.sectionControls.push({ listEl, toggleBtn });
      this.jumpBtnMap.set(section.section_id, jumpBtn);
    }

    this.updateLinkBadges({ linkStates, suggestions });

    this._sectionHeadings = this.articleBody
      ? Array.from(this.articleBody.querySelectorAll("h2[data-section-id]"))
      : [];
    this.bodyEl.scrollTop = 0;
    this._syncBulkToggleButtons();
    this.updateActiveSectionFromScroll();
  }

  _createLinkRow(item, sectionId) {
    const row = document.createElement("div");
    row.className = "link-nav-item";
    row.dataset.linkId = item.link_id;

    const locateBtn = document.createElement("button");
    locateBtn.type = "button";
    locateBtn.className = "link-nav-locate-btn";
    locateBtn.title = "Find in article";

    const labelSpan = document.createElement("span");
    labelSpan.className = "link-nav-label";
    labelSpan.textContent = item.label;
    locateBtn.appendChild(labelSpan);

    if (
      item.target_title &&
      normalizeCompareText(item.label) !== normalizeCompareText(item.target_title)
    ) {
      const targetSpan = document.createElement("span");
      targetSpan.className = "link-nav-target";
      setVisualAndSrText(targetSpan, `→ ${item.target_title}`, `, links to ${item.target_title}`);
      locateBtn.appendChild(targetSpan);
    }

    const badgesEl = document.createElement("span");
    badgesEl.className = "link-nav-badges";
    badgesEl.hidden = true;
    locateBtn.appendChild(badgesEl);

    locateBtn.addEventListener("click", (event) => {
      const wasMobileDrawer = this._isMobileViewport() && this.isMobileOpen;
      if (wasMobileDrawer) {
        this._setMobileDrawerOpen(false, { restoreFocus: false });
      }
      this.onLocate(item.link_id, {
        moveFocus: wasMobileDrawer || event.detail === 0,
        sectionId,
      });
    });

    const driverActive = this._permState.isDriver && this._permState.canNavigate;
    const viewerCanSuggest =
      !this._permState.isDriver &&
      (this._permState.isRaceActive ?? this._permState.canNavigate) &&
      !this._permState.isSolo;

    const hopBtn = document.createElement("button");
    hopBtn.type = "button";
    hopBtn.className = "link-nav-hop-btn";
    const hopTarget = item.target_title || item.label;
    hopBtn.setAttribute("aria-label", `Hop to ${hopTarget}`);
    hopBtn.title = `Hop to ${hopTarget}`;
    hopBtn.hidden = !driverActive;
    hopBtn.disabled = this._permState.isBusy;
    const hopText = document.createElement("span");
    hopText.textContent = "Hop";
    hopBtn.append(hopText, createIconSvg(["M3.5 8h8.5M8.5 4.5L12 8l-3.5 3.5"]));
    hopBtn.addEventListener("click", () => {
      if (this._isMobileViewport() && this.isMobileOpen) {
        this._setMobileDrawerOpen(false, { restoreFocus: false });
      }
      if (this.canHop()) {
        this.onHop(item.link_id);
      }
    });

    const pingBtn = document.createElement("button");
    pingBtn.type = "button";
    pingBtn.className = "link-nav-ping-btn";
    pingBtn.setAttribute("aria-label", `Suggest ${item.label} to Driver`);
    pingBtn.title = `Suggest ${item.label} to your team`;
    pingBtn.hidden = !viewerCanSuggest;
    const pingText = document.createElement("span");
    pingText.textContent = "Suggest";
    pingBtn.appendChild(pingText);
    pingBtn.addEventListener("click", () => {
      if (this._isMobileViewport() && this.isMobileOpen) {
        this._setMobileDrawerOpen(false, { restoreFocus: false });
      }
      if (this.canSuggest()) {
        this.onSuggest(item.link_id);
      }
    });

    row.append(locateBtn, hopBtn, pingBtn);
    this.rowRecords.set(item.link_id, {
      item,
      sectionId,
      rowEl: row,
      locateBtn,
      badgesEl,
      hopBtn,
      pingBtn,
    });
    return row;
  }

  updateLinkBadges({ linkStates = {}, suggestions = [] } = {}) {
    this._linkStates = linkStates || {};
    const suggestionByNavId = new Map();
    for (const s of suggestions || []) {
      const navId = s.nav_link_id || s.clicked_link_id;
      if (navId) {
        suggestionByNavId.set(navId, s);
      }
    }

    const countsBySection = new Map();
    for (const secId of this.sectionRecords.keys()) {
      countsBySection.set(secId, { suggested: 0, visited: 0, dead: 0 });
    }

    for (const [linkId, rec] of this.rowRecords.entries()) {
      const state = this._linkStates[linkId] || "";
      const isBlocked = state === "blocked";
      const isVisited = !isBlocked && state === "visited";
      const isDead = !isBlocked && !isVisited && state === "dead_end";
      const suggestion = !isBlocked ? suggestionByNavId.get(linkId) || null : null;
      const isSuggested = Boolean(suggestion);

      rec.rowEl.classList.toggle("is-blocked", isBlocked);
      rec.rowEl.classList.toggle("is-visited", isVisited);
      rec.rowEl.classList.toggle("is-dead-end", isDead);
      rec.rowEl.classList.toggle("is-suggested", isSuggested);
      rec.hopBtn.disabled = this._permState.isBusy || isBlocked;
      rec.pingBtn.disabled = isBlocked;
      const hopTarget = rec.item.target_title || rec.item.label;
      rec.hopBtn.title = isBlocked ? "Claimed by the other team" : `Hop to ${hopTarget}`;
      rec.pingBtn.title = isBlocked
        ? "Claimed by the other team"
        : `Suggest ${rec.item.label} to your team`;

      rec.badgesEl.textContent = "";
      if (isBlocked) {
        const pill = document.createElement("span");
        pill.className = "link-state-pill pill-blocked";
        setVisualAndSrText(pill, "⊘ Claimed", ", claimed by the other team");
        rec.badgesEl.appendChild(pill);
      }
      if (isSuggested) {
        const pill = document.createElement("span");
        pill.className = "link-state-pill pill-suggested";
        setVisualAndSrText(
          pill,
          `★ ${suggestion.suggested_by}`,
          `, suggested by ${suggestion.suggested_by}`
        );
        rec.badgesEl.appendChild(pill);
      }
      if (isVisited) {
        const pill = document.createElement("span");
        pill.className = "link-state-pill pill-visited";
        setVisualAndSrText(pill, "↺ Visited", ", visited");
        rec.badgesEl.appendChild(pill);
      } else if (isDead) {
        const pill = document.createElement("span");
        pill.className = "link-state-pill pill-dead";
        setVisualAndSrText(pill, "✕ Dead end", ", dead end");
        rec.badgesEl.appendChild(pill);
      }
      rec.badgesEl.hidden = rec.badgesEl.childElementCount === 0;

      const secCounts = countsBySection.get(rec.sectionId);
      if (secCounts) {
        if (isSuggested) secCounts.suggested += 1;
        if (isVisited) secCounts.visited += 1;
        else if (isDead) secCounts.dead += 1;
      }
    }

    for (const [secId, secRec] of this.sectionRecords.entries()) {
      const counts = countsBySection.get(secId) || { suggested: 0, visited: 0, dead: 0 };

      if (counts.suggested > 0) {
        secRec.badgeSuggestedEl.title = `${counts.suggested} suggested by teammates`;
        setVisualAndSrText(
          secRec.badgeSuggestedEl,
          `★ ${counts.suggested}`,
          `, ${counts.suggested} suggested`
        );
        secRec.badgeSuggestedEl.hidden = false;
      } else {
        secRec.badgeSuggestedEl.textContent = "";
        secRec.badgeSuggestedEl.hidden = true;
      }

      if (counts.visited > 0) {
        secRec.badgeVisitedEl.title = `${counts.visited} visited`;
        setVisualAndSrText(
          secRec.badgeVisitedEl,
          `↺ ${counts.visited}`,
          `, ${counts.visited} visited`
        );
        secRec.badgeVisitedEl.hidden = false;
      } else {
        secRec.badgeVisitedEl.textContent = "";
        secRec.badgeVisitedEl.hidden = true;
      }

      if (counts.dead > 0) {
        const deadWord = counts.dead === 1 ? "dead end" : "dead ends";
        secRec.badgeDeadEl.title = `${counts.dead} ${deadWord}`;
        setVisualAndSrText(
          secRec.badgeDeadEl,
          `✕ ${counts.dead}`,
          `, ${counts.dead} dead ends`
        );
        secRec.badgeDeadEl.hidden = false;
      } else {
        secRec.badgeDeadEl.textContent = "";
        secRec.badgeDeadEl.hidden = true;
      }
    }
  }

  setActiveSection(sectionId) {
    const matchedId = sectionId && this.sectionMap.has(sectionId) ? sectionId : null;
    if (matchedId === this.activeSectionId) {
      return;
    }
    this.activeSectionId = matchedId;
    for (const [sid, el] of this.sectionMap.entries()) {
      const isCurrent = sid === matchedId;
      el.classList.toggle("is-active", isCurrent);
      const jumpBtn = this.jumpBtnMap.get(sid);
      if (jumpBtn) {
        if (isCurrent) {
          jumpBtn.setAttribute("aria-current", "location");
        } else {
          jumpBtn.removeAttribute("aria-current");
        }
      }
    }
  }

  updateActiveSectionFromScroll() {
    if (this.sectionMap.size === 0 || !this.scrollContainer || !this.articleBody) {
      return;
    }

    const scrollRect = this.scrollContainer.getBoundingClientRect();
    const thresholdY = scrollRect.top + 96;

    let matchedId = this.sectionMap.has("sec-overview")
      ? "sec-overview"
      : this.sectionMap.keys().next().value;

    for (const h2 of this._sectionHeadings) {
      const sid = h2.getAttribute("data-section-id");
      if (!sid || !this.sectionMap.has(sid)) continue;
      if (h2.getBoundingClientRect().top <= thresholdY) {
        matchedId = sid;
      } else {
        break;
      }
    }

    this.setActiveSection(matchedId);
  }
}
