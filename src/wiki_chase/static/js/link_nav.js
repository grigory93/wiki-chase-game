/**
 * Section-grouped Left Link Navigator:
 * - Groups deduplicated outgoing Wikipedia links by section (Overview, Quick Facts, body <h2>)
 * - Deliberately omits keyword search/filter input to preserve tactical link-racing gameplay
 * - Queries canHop() dynamically on click so Driver handoff/failover takes effect immediately
 * - Provides sibling Hop and Locate-in-Article (⌖) controls + accessible Jump-to-Section buttons
 * - Manages responsive < 960px overlay drawer (matchMedia sync, inert background, Escape/backdrop close)
 */

function normalizeCompareText(value) {
  return String(value || "")
    .replace(/[\s_]+/g, " ")
    .trim()
    .toLowerCase();
}

const LINK_NAV_WIDTH_KEY = "wiki_chase_link_nav_width";
const LINK_NAV_DEFAULT_WIDTH = 300;
const LINK_NAV_MIN_WIDTH = 220;
const LINK_NAV_MAX_WIDTH = 560;

export class LinkNavigator {
  constructor({ canHop, onHop, onLocate, onJumpSection, scrollContainer, articleBody }) {
    this.canHop = canHop;
    this.onHop = onHop;
    this.onLocate = onLocate;
    this.onJumpSection = onJumpSection;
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
    this.modeNoteEl = document.getElementById("link-nav-mode-note");
    this.bodyEl = document.getElementById("link-nav-body");
    this.resizerEl = document.getElementById("link-nav-resizer");
    this.workspaceEl = document.getElementById("race-workspace");
    this._widthSheet = null;
    this._dragState = null;

    this.mediaQuery = window.matchMedia("(max-width: 959px)");
    this.isDesktopOpen = true;
    this.isMobileOpen = false;
    this.sectionMap = new Map();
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
    // Always leave a comfortable reading column for the article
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

  setPermissions({ isDriver, canNavigate, isBusy = false }) {
    const driverActive = Boolean(isDriver && canNavigate);
    this.panelEl?.classList.toggle("is-viewer", !driverActive);
    this.panelEl?.classList.toggle("is-busy", Boolean(isBusy));
    if (this.modeNoteEl) {
      this.modeNoteEl.textContent = driverActive
        ? "Click to hop · ⌖ locate"
        : "Viewer: click to locate";
    }
  }

  reset() {
    window.cancelAnimationFrame(this._spyRaf);
    this._spyRaf = 0;
    this.sectionMap.clear();
    this.sectionControls = [];
    this.jumpBtnMap.clear();
    this._sectionHeadings = [];
    this.activeSectionId = null;
    this.isMobileOpen = false;
    this._syncPanelVisibility();
    this._syncBulkToggleButtons();
    if (this.summaryEl) {
      this.summaryEl.textContent = "Loading…";
    }
    if (this.bodyEl) {
      this.bodyEl.textContent = "";
    }
  }

  renderSections(sections = [], uniqueLinkCount = 0) {
    this.sectionMap.clear();
    this.sectionControls = [];
    this.jumpBtnMap.clear();
    this._sectionHeadings = [];
    this.activeSectionId = null;
    this.bodyEl.textContent = "";

    const destWord = uniqueLinkCount === 1 ? "destination" : "destinations";
    const secCount = sections.length;
    const secWord = secCount === 1 ? "section" : "sections";
    this.summaryEl.textContent =
      secCount > 0 ? `${uniqueLinkCount} ${destWord} · ${secCount} ${secWord}` : "0 destinations";

    if (!sections || sections.length === 0) {
      const empty = document.createElement("p");
      empty.className = "link-nav-empty";
      empty.textContent = "No outgoing Wikipedia links on this article.";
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

      const countSpan = document.createElement("span");
      countSpan.className = "link-section-count";
      countSpan.textContent = String((section.links || []).length);

      const chevronSpan = document.createElement("span");
      chevronSpan.className = "link-section-chevron";
      chevronSpan.setAttribute("aria-hidden", "true");
      chevronSpan.textContent = "▾";

      metaSpan.append(countSpan, chevronSpan);
      toggleBtn.append(nameSpan, metaSpan);

      const jumpBtn = document.createElement("button");
      jumpBtn.type = "button";
      jumpBtn.className = "link-section-jump";
      jumpBtn.setAttribute("aria-label", `Jump to ${section.title} section in article`);
      jumpBtn.title = `Scroll to ${section.title}`;
      jumpBtn.textContent = "§";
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
        li.appendChild(this._createLinkRow(item));
        listEl.appendChild(li);
      }

      headerRow.append(toggleBtn, jumpBtn);
      sectionEl.append(headerRow, listEl);
      this.bodyEl.appendChild(sectionEl);
      this.sectionMap.set(section.section_id, sectionEl);
      this.sectionControls.push({ listEl, toggleBtn });
      this.jumpBtnMap.set(section.section_id, jumpBtn);
    }

    this._sectionHeadings = this.articleBody
      ? Array.from(this.articleBody.querySelectorAll("h2[data-section-id]"))
      : [];
    this.bodyEl.scrollTop = 0;
    this._syncBulkToggleButtons();
    this.updateActiveSectionFromScroll();
  }

  _createLinkRow(item) {
    const row = document.createElement("div");
    row.className = "link-nav-item";

    const hopBtn = document.createElement("button");
    hopBtn.type = "button";
    hopBtn.className = "link-nav-hop";

    const labelSpan = document.createElement("span");
    labelSpan.className = "link-nav-label";
    labelSpan.textContent = item.label;
    hopBtn.appendChild(labelSpan);

    if (
      item.target_title &&
      normalizeCompareText(item.label) !== normalizeCompareText(item.target_title)
    ) {
      const targetSpan = document.createElement("span");
      targetSpan.className = "link-nav-target";
      targetSpan.textContent = `→ ${item.target_title}`;
      hopBtn.appendChild(targetSpan);
    }

    hopBtn.addEventListener("click", () => {
      const wasMobileDrawer = this._isMobileViewport() && this.isMobileOpen;
      if (wasMobileDrawer) {
        this._setMobileDrawerOpen(false, { restoreFocus: false });
      }
      if (this.canHop()) {
        this.onHop(item.link_id);
      } else {
        this.onLocate(item.link_id, { moveFocus: wasMobileDrawer });
      }
    });

    const locateBtn = document.createElement("button");
    locateBtn.type = "button";
    locateBtn.className = "link-nav-locate";
    locateBtn.setAttribute("aria-label", `Locate ${item.label} in article`);
    locateBtn.title = "Scroll to and highlight in article";
    locateBtn.textContent = "⌖";
    locateBtn.addEventListener("click", () => {
      const wasMobileDrawer = this._isMobileViewport() && this.isMobileOpen;
      if (wasMobileDrawer) {
        this._setMobileDrawerOpen(false, { restoreFocus: false });
      }
      this.onLocate(item.link_id, { moveFocus: true });
    });

    row.append(hopBtn, locateBtn);
    return row;
  }

  updateActiveSectionFromScroll() {
    if (this.sectionMap.size === 0 || !this.scrollContainer || !this.articleBody) {
      return;
    }

    const scrollRect = this.scrollContainer.getBoundingClientRect();
    const thresholdY = scrollRect.top + 96;

    // Default to Overview prior to the first body <h2> (avoids floated lead infobox hijack)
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
}
