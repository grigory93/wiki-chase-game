/**
 * Interactive 2-Layer Hierarchical Treemap View (CSP-Safe Pure SVG):
 * - Top layer: exact Page Links sections; bottom layer: outgoing links sized by term_count
 * - 2-step Spotlight Zoom: Level 1 overview -> click section/tile to zoom Level 2 with Sibling Rail
 *   -> Level 2 click tile to hop (Driver) or suggest (Viewer). Level 1 never triggers hops.
 * - Clean separation between inspectTile() and activateTile() for future touch gestures
 * - Single-Tab-stop roving tabindex with arrow-key navigation in reading order + Escape zoom-out
 * - Live state patching (visited, dead-end page-wide; suggested section-scoped; located pulse)
 * - Docked fixed-height inspector bar + 350ms hover/focus-intent concept peek with 30s 429 backoff
 * - Compact Display popover: Color (Sections | Monochrome) & Scale (Balanced | Exact)
 */

import { fetchArticlePreview, getCachedArticlePreview } from "./previews.js";
import { computeSquarifiedLayout, sortReadingOrder, weightFor } from "./treemap_layout.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const COLOR_PREF_KEY = "wiki_chase_treemap_color";
const SCALE_PREF_KEY = "wiki_chase_treemap_scale";
const PEEK_DEBOUNCE_MS = 350;
const PEEK_BACKOFF_MS = 30000;
const LOCATE_PULSE_MS = 2800;
const HUE_COUNT = 8;

function normalizeCompare(value) {
  return String(value || "")
    .replace(/[\s_]+/g, " ")
    .trim()
    .toLowerCase();
}

function truncateText(text, maxChars) {
  const str = String(text || "");
  if (maxChars <= 1) return "";
  if (str.length <= maxChars) return str;
  return `${str.slice(0, Math.max(1, maxChars - 1))}…`;
}

/**
 * Wrap a tile label cleanly at word boundaries into up to 2 lines so multi-word
 * titles like "South Sudan" or "Nile River" read in full without ugly mid-word splits.
 */
function wrapLabelLines(text, maxChars, maxLines) {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  if (!clean || maxChars <= 1) return [];
  if (maxLines <= 1 || clean.length <= maxChars) {
    return [truncateText(clean, maxChars)];
  }
  const words = clean.split(" ");
  if (words.length === 1) {
    return [truncateText(clean, maxChars)];
  }
  const line1Words = [];
  let len1 = 0;
  let idx = 0;
  while (idx < words.length) {
    const word = words[idx];
    const nextLen = len1 === 0 ? word.length : len1 + 1 + word.length;
    if (nextLen <= maxChars) {
      line1Words.push(word);
      len1 = nextLen;
      idx += 1;
    } else {
      break;
    }
  }
  // Never slice a single long word mid-word; truncate cleanly on line 1 and put remaining words on line 2
  if (line1Words.length === 0) {
    const rest = words.slice(1).join(" ");
    return rest
      ? [truncateText(words[0], maxChars), truncateText(rest, maxChars)]
      : [truncateText(words[0], maxChars)];
  }
  const line1 = line1Words.join(" ");
  const rest = words.slice(idx).join(" ");
  return rest ? [line1, truncateText(rest, maxChars)] : [line1];
}

function computeProminenceTier(termCount, maxCount) {
  const count = Math.max(1, Number(termCount) || 1);
  if (maxCount <= 1 || count <= 1) return 0;
  const ratio = Math.log(count) / Math.log(maxCount);
  if (ratio >= 0.72) return 3;
  if (ratio >= 0.42) return 2;
  if (ratio >= 0.16) return 1;
  return 0;
}

export class TreemapController {
  constructor({
    canHop,
    canSuggest,
    isBusy,
    isWaitingTurn = () => false,
    onHop,
    onSuggest,
    onActiveSectionChange,
    canHandleEscape,
    liveAnnouncerEl = null,
  }) {
    this.canHop = canHop || (() => false);
    this.canSuggest = canSuggest || (() => false);
    this.isBusy = isBusy || (() => false);
    this.isWaitingTurn = isWaitingTurn || (() => false);
    this.onHop = onHop || (() => {});
    this.onSuggest = onSuggest || (() => {});
    this.onActiveSectionChange = onActiveSectionChange || (() => {});
    this.canHandleEscape = canHandleEscape || (() => true);
    this.liveAnnouncerEl = liveAnnouncerEl;

    this.rootEl = document.getElementById("own-treemap-view");
    this.summaryEl = document.getElementById("treemap-summary");
    this.siblingRailEl = document.getElementById("treemap-sibling-rail");
    this.backAllBtn = document.getElementById("btn-treemap-all");
    this.railScrollWrapEl = document.getElementById("treemap-rail-scroll-wrap");
    this.railListEl = document.getElementById("treemap-rail-list");
    this.displayWrapEl = document.getElementById("treemap-display-wrap");
    this.displayBtn = document.getElementById("btn-treemap-display");
    this.displayPopoverEl = document.getElementById("treemap-display-popover");
    this.colorSectionsBtn = document.getElementById("btn-tm-color-sections");
    this.colorMonoBtn = document.getElementById("btn-tm-color-mono");
    this.scaleBalancedBtn = document.getElementById("btn-tm-scale-balanced");
    this.scaleExactBtn = document.getElementById("btn-tm-scale-exact");
    this.stageWrapEl = document.getElementById("treemap-stage-wrap");
    this.svgHostEl = document.getElementById("treemap-svg-host");
    this.emptyEl = document.getElementById("treemap-empty");
    this.inspectorEl = document.getElementById("treemap-inspector");
    this.inspectorMainEl = document.getElementById("treemap-inspector-main");
    this.inspectorDescEl = document.getElementById("treemap-inspector-desc");

    const savedColor = sessionStorage.getItem(COLOR_PREF_KEY);
    this.colorMode = savedColor === "monochrome" ? "monochrome" : "sections";
    const savedScale = sessionStorage.getItem(SCALE_PREF_KEY);
    this.scaleMode = savedScale === "exact" ? "exact" : "balanced";

    this.isVisible = false;
    this.isDisplayOpen = false;
    this._hasArticle = false;
    this.articleTitle = "";
    this.sections = [];
    this.totalLinkCount = 0;
    this.maxTermCount = 1;
    this.linkStates = {};
    this.suggestions = [];
    this.suggestionByNavId = new Map();

    this.sectionById = new Map();
    this.sectionIndexById = new Map();
    this.topLinkBySectionId = new Map();
    this.tileMetaByLinkId = new Map();
    this.linkIdBySectionAndTarget = new Map();
    this.firstTileByTarget = new Map();

    this.activeSectionId = null;
    this.rovingSectionId = null;
    this.rovingTileId = null;
    this.selectedTileId = null;
    this.inspectedLinkId = null;
    this.locatedLinkId = null;
    this._locateTimer = null;

    this.sectionOrder = [];
    this.tileOrder = [];
    this.sectionElsById = new Map();
    this.tileElsByLinkId = new Map();
    this.railBtnBySectionId = new Map();

    this._peekTimer = null;
    this._peekController = null;
    this._peekActiveLinkId = null;
    this._peekBackoffUntil = 0;
    this._resizeRaf = 0;
    this._clipCounter = 0;
    this._lastWidth = 0;
    this._lastHeight = 0;
    this._spacePressedEl = null;

    this._syncDisplayControls();
    this._bindEvents();
    this._initResizeObserver();
  }

  _bindEvents() {
    this.backAllBtn?.addEventListener("click", () => {
      this.zoomOut({ restoreFocus: true });
    });

    this.displayBtn?.addEventListener("click", (event) => {
      event.stopPropagation();
      this.setDisplayPopoverOpen(!this.isDisplayOpen);
    });

    this.displayWrapEl?.addEventListener("focusout", (event) => {
      if (
        this.isDisplayOpen &&
        event.relatedTarget &&
        !this.displayWrapEl.contains(event.relatedTarget)
      ) {
        this.setDisplayPopoverOpen(false, { restoreFocus: false });
      }
    });

    this.colorSectionsBtn?.addEventListener("click", () => this.setColorMode("sections"));
    this.colorMonoBtn?.addEventListener("click", () => this.setColorMode("monochrome"));
    this.scaleBalancedBtn?.addEventListener("click", () => this.setScaleMode("balanced"));
    this.scaleExactBtn?.addEventListener("click", () => this.setScaleMode("exact"));

    this.railListEl?.addEventListener(
      "scroll",
      () => this._updateRailOverflowHints(),
      { passive: true }
    );

    document.addEventListener("click", (event) => {
      if (this.isDisplayOpen && this.displayWrapEl && !this.displayWrapEl.contains(event.target)) {
        this.setDisplayPopoverOpen(false, { restoreFocus: false });
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !this.isVisible) return;
      if (document.body.dataset.view !== "race") return;
      if (this.isDisplayOpen) {
        event.preventDefault();
        this.setDisplayPopoverOpen(false, { restoreFocus: true });
        return;
      }
      if (this.activeSectionId && this.sections.length > 1 && this.canHandleEscape()) {
        event.preventDefault();
        this.zoomOut({ restoreFocus: true });
      }
    });

    this._bindSvgDelegation();
  }

  _bindSvgDelegation() {
    if (!this.svgHostEl) return;

    this.svgHostEl.addEventListener("pointerleave", () => {
      this.cancelPendingPeek();
    });

    this.svgHostEl.addEventListener("pointerover", (event) => {
      const tileEl = event.target?.closest?.(".tm-tile[data-link-id]");
      if (!tileEl) return;
      const linkId = tileEl.getAttribute("data-link-id");
      if (linkId && linkId !== this.inspectedLinkId) {
        this.inspectTile(linkId, { triggerPeek: true });
      }
    });

    this.svgHostEl.addEventListener("click", (event) => {
      const tileEl = event.target?.closest?.(".tm-tile[data-link-id]");
      if (tileEl) {
        const linkId = tileEl.getAttribute("data-link-id");
        if (linkId) {
          this.activateTile(linkId, { fromKeyboard: false });
        }
        return;
      }
      if (!this.activeSectionId) {
        const secEl = event.target?.closest?.(".tm-section[data-section-id]");
        const secId = secEl?.getAttribute("data-section-id");
        if (secId) {
          this.zoomToSection(secId, { moveFocus: false });
        }
      }
    });

    this.svgHostEl.addEventListener("focusin", (event) => {
      const tileEl = event.target?.closest?.(".tm-tile-l2[data-link-id]");
      if (tileEl && this.activeSectionId) {
        const linkId = tileEl.getAttribute("data-link-id");
        if (linkId) {
          this.rovingTileId = linkId;
          this._syncRovingTabindex();
          this.inspectTile(linkId, { triggerPeek: true });
        }
        return;
      }
      const secEl = event.target?.closest?.(".tm-section[data-section-id]");
      if (secEl && !this.activeSectionId) {
        const secId = secEl.getAttribute("data-section-id");
        if (secId) {
          this.rovingSectionId = secId;
          this._syncRovingTabindex();
          const topLinkId = this.topLinkBySectionId.get(secId);
          if (topLinkId) {
            this.inspectTile(topLinkId, { triggerPeek: false });
          }
        }
      }
    });

    this.svgHostEl.addEventListener("focusout", () => {
      this._spacePressedEl = null;
    });

    this.svgHostEl.addEventListener("keydown", (event) => {
      if (!this.activeSectionId) {
        const secEl = event.target?.closest?.(".tm-section[data-section-id]");
        const secId = secEl?.getAttribute("data-section-id");
        if (secId) {
          this._handleLevel1Keydown(event, secId, secEl);
        }
      } else {
        const tileEl = event.target?.closest?.(".tm-tile-l2[data-link-id]");
        const linkId = tileEl?.getAttribute("data-link-id");
        if (linkId) {
          this._handleLevel2Keydown(event, linkId, tileEl);
        }
      }
    });

    this.svgHostEl.addEventListener("keyup", (event) => {
      if (event.key !== " " || !this._spacePressedEl) return;
      const pressed = this._spacePressedEl;
      this._spacePressedEl = null;
      if (event.target !== pressed) return;
      event.preventDefault();
      if (!this.activeSectionId) {
        const secId = pressed.getAttribute("data-section-id");
        if (secId) {
          this.zoomToSection(secId, { moveFocus: true });
        }
      } else {
        const linkId = pressed.getAttribute("data-link-id");
        if (linkId) {
          this.activateTile(linkId, { fromKeyboard: true });
        }
      }
    });
  }

  _initResizeObserver() {
    if (!this.svgHostEl || typeof ResizeObserver !== "function") return;
    this._resizeObserver = new ResizeObserver(() => {
      if (!this.isVisible || !this._hasArticle) return;
      if (this._resizeRaf) return;
      this._resizeRaf = window.requestAnimationFrame(() => {
        this._resizeRaf = 0;
        const rect = this.svgHostEl.getBoundingClientRect();
        const w = Math.floor(rect.width);
        const h = Math.floor(rect.height);
        if (w > 0 && h > 0 && (w !== this._lastWidth || h !== this._lastHeight)) {
          this.render();
        }
        this._updateRailOverflowHints();
      });
    });
    this._resizeObserver.observe(this.svgHostEl);
  }

  setVisible(visible) {
    const next = Boolean(visible);
    if (this.isVisible === next) return;
    this.isVisible = next;
    if (this.rootEl) {
      this.rootEl.hidden = !next;
    }
    if (!next) {
      this.cancelPendingPeek();
      this.setDisplayPopoverOpen(false, { restoreFocus: false });
      return;
    }
    window.requestAnimationFrame(() => {
      if (this.isVisible && this._hasArticle) {
        this.render();
      }
    });
  }

  setColorMode(mode) {
    const next = mode === "monochrome" ? "monochrome" : "sections";
    if (this.colorMode === next) return;
    this.colorMode = next;
    sessionStorage.setItem(COLOR_PREF_KEY, next);
    this._syncDisplayControls();
  }

  setScaleMode(mode) {
    const next = mode === "exact" ? "exact" : "balanced";
    if (this.scaleMode === next) return;
    this.scaleMode = next;
    sessionStorage.setItem(SCALE_PREF_KEY, next);
    this._syncDisplayControls();
    if (this.isVisible && this._hasArticle) {
      this.render();
    }
  }

  setDisplayPopoverOpen(open, { restoreFocus = false } = {}) {
    const next = Boolean(open);
    this.isDisplayOpen = next;
    if (this.displayPopoverEl) {
      this.displayPopoverEl.hidden = !next;
    }
    this.displayBtn?.setAttribute("aria-expanded", String(next));
    if (!next && restoreFocus) {
      this.displayBtn?.focus({ preventScroll: true });
    }
  }

  _syncDisplayControls() {
    if (this.rootEl) {
      this.rootEl.classList.toggle("tm-mode-mono", this.colorMode === "monochrome");
    }
    this.colorSectionsBtn?.setAttribute("aria-pressed", String(this.colorMode === "sections"));
    this.colorMonoBtn?.setAttribute("aria-pressed", String(this.colorMode === "monochrome"));
    this.scaleBalancedBtn?.setAttribute("aria-pressed", String(this.scaleMode === "balanced"));
    this.scaleExactBtn?.setAttribute("aria-pressed", String(this.scaleMode === "exact"));
  }

  reset() {
    this.cancelPendingPeek();
    this._clearLocatedState();
    this.setDisplayPopoverOpen(false, { restoreFocus: false });
    this._hasArticle = false;
    this.articleTitle = "";
    this.sections = [];
    this.totalLinkCount = 0;
    this.maxTermCount = 1;
    this.linkStates = {};
    this.suggestions = [];
    this.suggestionByNavId.clear();
    this.sectionById.clear();
    this.sectionIndexById.clear();
    this.topLinkBySectionId.clear();
    this.tileMetaByLinkId.clear();
    this.linkIdBySectionAndTarget.clear();
    this.firstTileByTarget.clear();
    this.activeSectionId = null;
    this.rovingSectionId = null;
    this.rovingTileId = null;
    this.selectedTileId = null;
    this.inspectedLinkId = null;
    this.sectionOrder = [];
    this.tileOrder = [];
    this.sectionElsById.clear();
    this.tileElsByLinkId.clear();
    this.railBtnBySectionId.clear();
    this._lastWidth = 0;
    this._lastHeight = 0;
    this._spacePressedEl = null;
    if (this.svgHostEl) {
      this.svgHostEl.textContent = "";
      this.svgHostEl.hidden = false;
    }
    if (this.railListEl) this.railListEl.textContent = "";
    if (this.emptyEl) this.emptyEl.hidden = true;
    if (this.siblingRailEl) this.siblingRailEl.hidden = true;
    if (this.summaryEl) {
      this.summaryEl.hidden = false;
      this.summaryEl.textContent = "0 sections, 0 links";
    }
    this._renderIdleInspector();
  }

  setArticle({ articleTitle = "", linkSections = [], linkStates = {}, suggestions = [] } = {}) {
    this.cancelPendingPeek();
    this._clearLocatedState();
    this.setDisplayPopoverOpen(false, { restoreFocus: false });

    this._hasArticle = true;
    this.articleTitle = String(articleTitle || "Wikipedia");
    this.sections = Array.isArray(linkSections)
      ? linkSections.filter((s) => s && Array.isArray(s.links) && s.links.length > 0)
      : [];
    this.linkStates = linkStates || {};
    this.suggestions = Array.isArray(suggestions) ? suggestions : [];
    this._rebuildSuggestionMap();

    this.sectionById.clear();
    this.sectionIndexById.clear();
    this.topLinkBySectionId.clear();
    this.tileMetaByLinkId.clear();
    this.linkIdBySectionAndTarget.clear();
    this.firstTileByTarget.clear();

    let totalLinks = 0;
    let maxCount = 1;
    for (const sec of this.sections) {
      for (const link of sec.links) {
        totalLinks += 1;
        const c = Math.max(1, Number(link.term_count) || 1);
        if (c > maxCount) maxCount = c;
      }
    }
    this.totalLinkCount = totalLinks;
    this.maxTermCount = maxCount;

    this.sections.forEach((sec, secIdx) => {
      this.sectionById.set(sec.section_id, sec);
      this.sectionIndexById.set(sec.section_id, secIdx);
      let topLink = sec.links[0] || null;
      let topCount = topLink ? Math.max(1, Number(topLink.term_count) || 1) : 0;
      for (const link of sec.links) {
        const count = Math.max(1, Number(link.term_count) || 1);
        if (count > topCount) {
          topCount = count;
          topLink = link;
        }
        const tier = computeProminenceTier(count, maxCount);
        this.tileMetaByLinkId.set(link.link_id, {
          link,
          section: sec,
          sectionIdx: secIdx,
          tier,
        });
        const targetNorm = normalizeCompare(link.target_title || link.label);
        if (targetNorm) {
          this.linkIdBySectionAndTarget.set(`${sec.section_id}:${targetNorm}`, link.link_id);
          if (!this.firstTileByTarget.has(targetNorm)) {
            this.firstTileByTarget.set(targetNorm, {
              linkId: link.link_id,
              sectionId: sec.section_id,
            });
          }
        }
      }
      if (topLink) {
        this.topLinkBySectionId.set(sec.section_id, topLink.link_id);
      }
    });

    // Single-section shortcut (Assumption 5): open directly in Level 2
    this.activeSectionId = this.sections.length === 1 ? this.sections[0].section_id : null;
    this.rovingSectionId = this.sections[0]?.section_id || null;
    this.rovingTileId = null;
    this.selectedTileId = null;
    this.inspectedLinkId = null;
    this._lastWidth = 0;
    this._lastHeight = 0;

    this._buildSiblingRail();
    this.onActiveSectionChange(this.activeSectionId);

    if (this.isVisible) {
      this.render();
    } else {
      this._syncToolbarChrome();
      this._renderIdleInspector();
    }
  }

  _rebuildSuggestionMap() {
    this.suggestionByNavId.clear();
    for (const s of this.suggestions) {
      const navId = s?.nav_link_id || s?.clicked_link_id;
      if (navId) {
        this.suggestionByNavId.set(navId, s);
      }
    }
  }

  updateLinkBadges({ linkStates, suggestions } = {}) {
    if (linkStates) {
      this.linkStates = linkStates;
    }
    if (Array.isArray(suggestions)) {
      this.suggestions = suggestions;
      this._rebuildSuggestionMap();
    }
    this._patchTileStates();
    if (this.inspectedLinkId && this.tileMetaByLinkId.has(this.inspectedLinkId)) {
      this._renderInspectorMeta(this.inspectedLinkId);
    }
  }

  syncPermissions() {
    const interactiveL2 = (this.canHop() && !this.isBusy()) || this.canSuggest();
    if (this.activeSectionId) {
      for (const [linkId, tileEl] of this.tileElsByLinkId.entries()) {
        const isBlocked = this.linkStates[linkId] === "blocked";
        if (interactiveL2 && !isBlocked) {
          tileEl.removeAttribute("aria-disabled");
        } else {
          tileEl.setAttribute("aria-disabled", "true");
        }
      }
    }
    if (!this.inspectedLinkId) {
      this._renderIdleInspector();
    } else if (this.tileMetaByLinkId.has(this.inspectedLinkId)) {
      this._renderInspectorMeta(this.inspectedLinkId);
    }
  }

  /**
   * Resolve a linkId (or fallback target title) into a concrete tile `{ linkId, sectionId }`.
   * Handles both nav link IDs and secondary prose anchor IDs per SPEC §6.5.2.
   */
  resolveTile(linkId, { sectionId = null, fallbackTargetTitle = null } = {}) {
    if (linkId) {
      if (sectionId && this.sectionById.has(sectionId)) {
        const sec = this.sectionById.get(sectionId);
        const direct = sec.links.find((l) => l.link_id === linkId);
        if (direct) {
          return { linkId: direct.link_id, sectionId };
        }
      }
      const meta = this.tileMetaByLinkId.get(linkId);
      if (meta) {
        return { linkId: meta.link.link_id, sectionId: meta.section.section_id };
      }
    }
    const targetNorm = normalizeCompare(fallbackTargetTitle);
    if (targetNorm) {
      if (sectionId) {
        const matchInSec = this.linkIdBySectionAndTarget.get(`${sectionId}:${targetNorm}`);
        if (matchInSec) {
          return { linkId: matchInSec, sectionId };
        }
      }
      const first = this.firstTileByTarget.get(targetNorm);
      if (first) {
        return first;
      }
    }
    return null;
  }

  zoomToSection(sectionId, { focusLinkId = null, moveFocus = false } = {}) {
    if (!sectionId || !this.sectionById.has(sectionId)) return false;
    this.cancelPendingPeek();
    this.activeSectionId = sectionId;
    this.rovingSectionId = sectionId;
    this.rovingTileId = focusLinkId || null;
    this.selectedTileId = focusLinkId || null;
    this.onActiveSectionChange(sectionId);
    this.render();

    const targetTileId =
      focusLinkId && this.tileElsByLinkId.has(focusLinkId)
        ? focusLinkId
        : this.rovingTileId;
    if (targetTileId) {
      this.inspectTile(targetTileId, { triggerPeek: true });
      if (moveFocus) {
        this._focusRovingElement();
      }
    }
    return true;
  }

  zoomOut({ restoreFocus = false } = {}) {
    if (!this.activeSectionId || this.sections.length <= 1) return false;
    const previousSectionId = this.activeSectionId;
    this.cancelPendingPeek();
    this._clearLocatedState();
    this.activeSectionId = null;
    this.rovingSectionId = previousSectionId;
    this.rovingTileId = null;
    this.selectedTileId = null;
    this.inspectedLinkId = null;
    this.onActiveSectionChange(null);
    this.render();
    this._renderIdleInspector();
    if (restoreFocus) {
      this._focusRovingElement();
    }
    return true;
  }

  locateTile(linkId, { sectionId = null, fallbackTargetTitle = null, moveFocus = false } = {}) {
    const resolved = this.resolveTile(linkId, { sectionId, fallbackTargetTitle });
    if (!resolved) return false;

    this._clearLocatedState();
    this.locatedLinkId = resolved.linkId;
    this.zoomToSection(resolved.sectionId, {
      focusLinkId: resolved.linkId,
      moveFocus,
    });

    const tileEl = this.tileElsByLinkId.get(resolved.linkId);
    if (tileEl) {
      tileEl.classList.remove("is-located");
      void tileEl.getBoundingClientRect();
      tileEl.classList.add("is-located");
    }
    this._locateTimer = window.setTimeout(() => {
      this._clearLocatedState();
    }, LOCATE_PULSE_MS);
    return true;
  }

  _clearLocatedState() {
    window.clearTimeout(this._locateTimer);
    this._locateTimer = null;
    if (this.locatedLinkId) {
      const prevEl = this.tileElsByLinkId.get(this.locatedLinkId);
      prevEl?.classList.remove("is-located");
      this.locatedLinkId = null;
    }
  }

  /* ---------- Inspect / Activate Separation (Extension Seam) ---------- */

  _setInspectorDescription(text) {
    if (!this.inspectorDescEl) return;
    const cleaned = String(text || "").trim();
    this.inspectorDescEl.textContent = cleaned;
    this.inspectorDescEl.classList.toggle("is-empty", cleaned.length === 0);
  }

  _renderInspectorMeta(linkId) {
    const meta = this.tileMetaByLinkId.get(linkId);
    if (!meta || !this.inspectorMainEl) return;

    const { link, section } = meta;
    const state = this.linkStates[link.link_id] || "";
    const isBlocked = state === "blocked";
    const isVisited = !isBlocked && state === "visited";
    const isDead = !isBlocked && !isVisited && state === "dead_end";
    const suggestion = !isBlocked ? this.suggestionByNavId.get(link.link_id) || null : null;
    const count = Math.max(1, Number(link.term_count) || 1);

    this.inspectorMainEl.textContent = "";

    const topRow = document.createElement("div");
    topRow.className = "tm-inspector-top";

    const titleWrap = document.createElement("div");
    titleWrap.className = "tm-inspector-title-wrap";

    const labelEl = document.createElement("strong");
    labelEl.className = "tm-inspector-label";
    labelEl.textContent = link.label;
    titleWrap.appendChild(labelEl);

    if (
      link.target_title &&
      normalizeCompare(link.label) !== normalizeCompare(link.target_title)
    ) {
      const targetEl = document.createElement("span");
      targetEl.className = "tm-inspector-target";
      targetEl.textContent = `→ ${link.target_title}`;
      titleWrap.appendChild(targetEl);
    }

    const metaWrap = document.createElement("div");
    metaWrap.className = "tm-inspector-meta";

    const secPill = document.createElement("span");
    secPill.className = "tm-inspector-pill tm-inspector-section";
    const secSwatch = document.createElement("span");
    secSwatch.className = `tm-inspector-swatch tm-swatch-${meta.sectionIdx % HUE_COUNT}`;
    secSwatch.setAttribute("aria-hidden", "true");
    const secName = document.createElement("span");
    secName.textContent = section.title;
    secPill.append(secSwatch, secName);
    metaWrap.appendChild(secPill);

    const countPill = document.createElement("span");
    countPill.className = "tm-inspector-pill tm-inspector-count";
    countPill.textContent = `×${count} across page`;
    metaWrap.appendChild(countPill);

    if (isBlocked) {
      const blkPill = document.createElement("span");
      blkPill.className = "link-state-pill pill-blocked";
      blkPill.textContent = "⊘ Claimed by the other team";
      metaWrap.appendChild(blkPill);
    }
    if (suggestion) {
      const sugPill = document.createElement("span");
      sugPill.className = "link-state-pill pill-suggested";
      sugPill.textContent = `★ ${suggestion.suggested_by}`;
      metaWrap.appendChild(sugPill);
    }
    if (isVisited) {
      const visPill = document.createElement("span");
      visPill.className = "link-state-pill pill-visited";
      visPill.textContent = "↺ Visited";
      metaWrap.appendChild(visPill);
    } else if (isDead) {
      const deadPill = document.createElement("span");
      deadPill.className = "link-state-pill pill-dead";
      deadPill.textContent = "✕ Dead end";
      metaWrap.appendChild(deadPill);
    }

    const hintEl = document.createElement("span");
    hintEl.className = "tm-inspector-hint";
    hintEl.textContent = isBlocked ? "Unavailable" : this._actionHintText();
    metaWrap.appendChild(hintEl);

    topRow.append(titleWrap, metaWrap);
    this.inspectorMainEl.appendChild(topRow);
  }

  inspectTile(linkId, { triggerPeek = true } = {}) {
    const meta = this.tileMetaByLinkId.get(linkId);
    if (!meta || !this.inspectorMainEl) return;
    if (this.selectedTileId && this.selectedTileId !== linkId) {
      this.tileElsByLinkId.get(this.selectedTileId)?.classList.remove("is-selected");
      this.selectedTileId = null;
    }
    this.inspectedLinkId = linkId;

    this._renderInspectorMeta(linkId);
    this._setInspectorDescription("");

    const targetTitle = meta.link.target_title || meta.link.label;
    const cached = getCachedArticlePreview(targetTitle);
    if (cached) {
      this.cancelPendingPeek();
      if (cached.description) {
        this._setInspectorDescription(cached.description);
      }
      return;
    }

    if (triggerPeek && targetTitle) {
      this._schedulePeek(meta.link.link_id, targetTitle);
    } else {
      this.cancelPendingPeek();
    }
  }

  activateTile(linkId, { fromKeyboard = false } = {}) {
    const meta = this.tileMetaByLinkId.get(linkId);
    if (!meta) return;

    // Level 1: NEVER hop or suggest; always zoom into the owning section with this tile selected
    if (!this.activeSectionId) {
      this.zoomToSection(meta.section.section_id, {
        focusLinkId: linkId,
        moveFocus: fromKeyboard,
      });
      return;
    }

    // Level 2: blocked tiles are inspect-only; Driver hops (when not busy), Viewer suggests
    if (this.linkStates[linkId] === "blocked") {
      this.inspectTile(linkId, { triggerPeek: true });
      return;
    }
    if (this.canHop()) {
      if (this.isBusy()) return;
      this.cancelPendingPeek();
      this.onHop(linkId);
    } else if (this.canSuggest()) {
      this.onSuggest(linkId);
    } else {
      this.inspectTile(linkId, { triggerPeek: true });
    }
  }

  _actionHintText() {
    if (!this.activeSectionId) {
      return "Click section to zoom in";
    }
    if (this.canHop()) {
      return this.isBusy() ? "Loading…" : "Click to hop";
    }
    if (this.canSuggest()) {
      return "Click to suggest";
    }
    if (this.isWaitingTurn()) {
      return "Wait for your turn";
    }
    return "Inspect only";
  }

  _renderIdleInspector() {
    if (!this.inspectorMainEl) return;
    this.inspectorMainEl.textContent = "";
    const idle = document.createElement("span");
    idle.className = "tm-inspector-idle";
    if (this._hasArticle && this.sections.length === 0) {
      idle.textContent = "No outgoing Wikipedia links on this page.";
    } else if (!this.activeSectionId) {
      idle.textContent = "Hover or focus a tile to inspect · Click any section to zoom in";
    } else if (this.canHop()) {
      idle.textContent = "Hover or focus a tile to inspect · Click any tile to hop";
    } else if (this.canSuggest()) {
      idle.textContent = "Hover or focus a tile to inspect · Click any tile to suggest";
    } else {
      idle.textContent = "Hover or focus a tile to inspect";
    }
    this.inspectorMainEl.appendChild(idle);
    this._setInspectorDescription("");
  }

  /* ---------- Hover-Intent Concept Peek (350ms + 30s 429 Backoff) ---------- */

  cancelPendingPeek() {
    window.clearTimeout(this._peekTimer);
    this._peekTimer = null;
    if (this._peekController) {
      this._peekController.abort();
      this._peekController = null;
    }
    this._peekActiveLinkId = null;
  }

  _schedulePeek(linkId, targetTitle) {
    this.cancelPendingPeek();
    if (Date.now() < this._peekBackoffUntil) {
      return;
    }
    this._peekActiveLinkId = linkId;
    this._peekTimer = window.setTimeout(async () => {
      this._peekTimer = null;
      if (!this.isVisible || this._peekActiveLinkId !== linkId) return;
      if (Date.now() < this._peekBackoffUntil) return;

      const controller = new AbortController();
      this._peekController = controller;
      try {
        const preview = await fetchArticlePreview(targetTitle, { signal: controller.signal });
        if (
          controller.signal.aborted ||
          this._peekActiveLinkId !== linkId ||
          this.inspectedLinkId !== linkId
        ) {
          return;
        }
        this._peekController = null;
        if (preview?.rateLimited) {
          this._peekBackoffUntil = Date.now() + PEEK_BACKOFF_MS;
          return;
        }
        if (preview && !preview.notFound && preview.description) {
          this._setInspectorDescription(preview.description);
        }
      } catch {
        if (!controller.signal.aborted) {
          this._peekController = null;
          this._peekBackoffUntil = Date.now() + PEEK_BACKOFF_MS;
        }
      }
    }, PEEK_DEBOUNCE_MS);
  }

  /* ---------- Toolbar & Sibling Rail ---------- */

  _buildSiblingRail() {
    if (!this.railListEl) return;
    this.railListEl.textContent = "";
    this.railBtnBySectionId.clear();

    this.sections.forEach((sec, secIdx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "treemap-rail-pill";
      btn.dataset.sectionId = sec.section_id;

      const swatch = document.createElement("span");
      swatch.className = `treemap-rail-swatch tm-swatch-${secIdx % HUE_COUNT}`;
      swatch.setAttribute("aria-hidden", "true");

      const titleSpan = document.createElement("span");
      titleSpan.className = "treemap-rail-pill-title";
      titleSpan.textContent = sec.title;

      const countSpan = document.createElement("span");
      countSpan.className = "treemap-rail-pill-count";
      const visCount = document.createElement("span");
      visCount.setAttribute("aria-hidden", "true");
      visCount.textContent = String(sec.links.length);
      const srCount = document.createElement("span");
      srCount.className = "sr-only";
      const linkWord = sec.links.length === 1 ? "link" : "links";
      srCount.textContent = `, ${sec.links.length} ${linkWord}`;
      countSpan.append(visCount, srCount);

      btn.append(swatch, titleSpan, countSpan);
      btn.addEventListener("click", () => {
        this.zoomToSection(sec.section_id, { moveFocus: false });
      });
      this.railListEl.appendChild(btn);
      this.railBtnBySectionId.set(sec.section_id, btn);
    });
  }

  _syncToolbarChrome() {
    const hasSections = this.sections.length > 0;
    const isLevel2 = Boolean(this.activeSectionId && hasSections);
    const secWord = this.sections.length === 1 ? "section" : "sections";
    const linkWord = this.totalLinkCount === 1 ? "link" : "links";

    if (this.summaryEl) {
      this.summaryEl.hidden = isLevel2;
      this.summaryEl.textContent = hasSections
        ? `${this.sections.length} ${secWord}, ${this.totalLinkCount} ${linkWord}`
        : "0 links";
    }

    if (this.siblingRailEl) {
      this.siblingRailEl.hidden = !isLevel2;
    }

    if (this.backAllBtn) {
      this.backAllBtn.hidden = this.sections.length <= 1;
    }

    if (isLevel2) {
      for (const [sid, btn] of this.railBtnBySectionId.entries()) {
        const isCurrent = sid === this.activeSectionId;
        btn.classList.toggle("is-active", isCurrent);
        if (isCurrent) {
          btn.setAttribute("aria-current", "true");
          btn.scrollIntoView?.({ block: "nearest", inline: "nearest" });
        } else {
          btn.removeAttribute("aria-current");
        }
      }
      this._updateRailOverflowHints();
    }
  }

  _updateRailOverflowHints() {
    if (!this.railScrollWrapEl || !this.railListEl) return;
    const { scrollLeft, scrollWidth, clientWidth } = this.railListEl;
    this.railScrollWrapEl.classList.toggle("has-overflow-left", scrollLeft > 2);
    this.railScrollWrapEl.classList.toggle(
      "has-overflow-right",
      scrollLeft + clientWidth < scrollWidth - 2
    );
  }

  /* ---------- Pure SVG Rendering ---------- */

  render() {
    this._syncToolbarChrome();
    if (!this.svgHostEl || !this.emptyEl || !this._hasArticle) return;

    if (this.sections.length === 0) {
      this.svgHostEl.textContent = "";
      this.svgHostEl.hidden = true;
      this.emptyEl.hidden = false;
      this.sectionOrder = [];
      this.tileOrder = [];
      this.sectionElsById.clear();
      this.tileElsByLinkId.clear();
      this._renderIdleInspector();
      if (this.isVisible && this.liveAnnouncerEl) {
        this.liveAnnouncerEl.textContent = "No links on this page. Use Back to return.";
      }
      return;
    }

    this.svgHostEl.hidden = false;
    this.emptyEl.hidden = true;

    const hostRect = this.svgHostEl.getBoundingClientRect();
    const width = Math.floor(hostRect.width);
    const height = Math.floor(hostRect.height);
    if (width < 40 || height < 40) {
      return;
    }
    const hadFocusInside = Boolean(this.svgHostEl.contains(document.activeElement));
    this._lastWidth = width;
    this._lastHeight = height;

    this.sectionElsById.clear();
    this.tileElsByLinkId.clear();
    this.sectionOrder = [];
    this.tileOrder = [];
    this._clipCounter += 1;
    const clipPrefix = `tmc-${this._clipCounter}`;

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "treemap-svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("width", String(width));
    svg.setAttribute("height", String(height));
    svg.setAttribute("role", "group");
    svg.setAttribute("aria-describedby", "treemap-kbd-help");

    const defs = document.createElementNS(SVG_NS, "defs");
    svg.appendChild(defs);

    if (this.activeSectionId && this.sectionById.has(this.activeSectionId)) {
      const section = this.sectionById.get(this.activeSectionId);
      svg.setAttribute(
        "aria-label",
        `Page treemap: ${this.articleTitle}, section ${section.title}`
      );
      this._renderLevel2(svg, defs, clipPrefix, section, width, height);
    } else {
      svg.setAttribute("aria-label", `Page treemap: ${this.articleTitle}`);
      this._renderLevel1(svg, defs, clipPrefix, width, height);
    }

    this.svgHostEl.textContent = "";
    this.svgHostEl.appendChild(svg);

    if (hadFocusInside) {
      this._focusRovingElement();
    }

    if (!this.inspectedLinkId || !this.tileMetaByLinkId.has(this.inspectedLinkId)) {
      this._renderIdleInspector();
    }
  }

  _addClipRect(defs, id, x, y, width, height) {
    const clip = document.createElementNS(SVG_NS, "clipPath");
    clip.setAttribute("id", id);
    const r = document.createElementNS(SVG_NS, "rect");
    r.setAttribute("x", String(x));
    r.setAttribute("y", String(y));
    r.setAttribute("width", String(Math.max(0, width)));
    r.setAttribute("height", String(Math.max(0, height)));
    clip.appendChild(r);
    defs.appendChild(clip);
  }

  _tileStateClasses(linkId) {
    const state = this.linkStates[linkId] || "";
    const isBlocked = state === "blocked";
    const isVisited = !isBlocked && state === "visited";
    const isDead = !isBlocked && !isVisited && state === "dead_end";
    const suggestion = !isBlocked ? this.suggestionByNavId.get(linkId) || null : null;
    const isSuggested = Boolean(suggestion);
    const isLocated = this.locatedLinkId === linkId;
    const isSelected = Boolean(this.activeSectionId && this.selectedTileId === linkId);
    return { isBlocked, isVisited, isDead, isSuggested, suggestion, isLocated, isSelected };
  }

  _stateGlyphString({ isBlocked, isSuggested, isVisited, isDead }) {
    if (isBlocked) return "⊘";
    const parts = [];
    if (isSuggested) parts.push("★");
    if (isVisited) parts.push("↺");
    else if (isDead) parts.push("✕");
    return parts.join(" ");
  }

  _renderLabelTspans(labelEl, text, x, maxChars, maxLines, lineStep) {
    labelEl.textContent = "";
    const lines = wrapLabelLines(text, maxChars, maxLines);
    if (lines.length <= 1) {
      labelEl.textContent = lines[0] || "";
      return 1;
    }
    lines.forEach((line, idx) => {
      const tspan = document.createElementNS(SVG_NS, "tspan");
      tspan.setAttribute("x", String(x));
      if (idx > 0) {
        tspan.setAttribute("dy", String(lineStep));
      }
      tspan.textContent = line;
      labelEl.appendChild(tspan);
    });
    return lines.length;
  }

  _buildTileAriaLabel(link, section) {
    const { isBlocked, isVisited, isDead, suggestion } = this._tileStateClasses(link.link_id);
    const count = Math.max(1, Number(link.term_count) || 1);
    const parts = [link.label];
    if (
      link.target_title &&
      normalizeCompare(link.label) !== normalizeCompare(link.target_title)
    ) {
      parts.push(`links to ${link.target_title}`);
    }
    parts.push(`${count} ${count === 1 ? "mention" : "mentions"}`);
    parts.push(`in ${section.title}`);
    if (isBlocked) parts.push("claimed by the other team, unavailable");
    if (suggestion) parts.push(`suggested by ${suggestion.suggested_by}`);
    if (isVisited) parts.push("visited");
    else if (isDead) parts.push("dead end");
    return parts.join(", ");
  }

  _appendTileLabels(tileGroup, defs, clipId, link, tx, ty, tw, th, st, isLevel2) {
    const minLabelW = isLevel2 ? 40 : 44;
    const minMetaW = isLevel2 ? 54 : 68;
    const minMetaH = isLevel2 ? 36 : 32;
    const glyph = this._stateGlyphString(st);

    if (tw >= minLabelW && th >= 18) {
      const padX = isLevel2 ? 5 : 3;
      const padY = isLevel2 ? 2 : 1;
      this._addClipRect(
        defs,
        clipId,
        tx + padX,
        ty + padY,
        Math.max(0, tw - padX * 2),
        Math.max(0, th - padY * 2)
      );

      const showMeta = tw >= minMetaW && th >= minMetaH;
      const maxChars = Math.max(
        2,
        Math.floor((tw - (isLevel2 ? 14 : 10)) / (isLevel2 ? 7.0 : 6.5))
      );
      const canWrapTwoLines = isLevel2 ? th >= (showMeta ? 52 : 36) : th >= (showMeta ? 46 : 34);
      const maxLines = canWrapTwoLines ? 2 : 1;
      const labelX = tx + (isLevel2 ? 7 : 5);
      const labelY = ty + (isLevel2 ? 17 : 13);
      const lineStep = isLevel2 ? 14 : 12.5;

      const labelEl = document.createElementNS(SVG_NS, "text");
      labelEl.setAttribute("class", isLevel2 ? "tm-tile-label tm-tile-label-l2" : "tm-tile-label");
      labelEl.setAttribute("x", String(labelX));
      labelEl.setAttribute("y", String(labelY));
      labelEl.setAttribute("clip-path", `url(#${clipId})`);
      if (isLevel2) labelEl.setAttribute("aria-hidden", "true");
      labelEl.dataset.maxChars = String(maxChars);
      labelEl.dataset.maxLines = String(maxLines);
      labelEl.dataset.lineStep = String(lineStep);
      labelEl.dataset.labelX = String(labelX);
      labelEl.dataset.inlineGlyph = showMeta ? "0" : "1";

      const displaySource = showMeta
        ? link.label
        : glyph
          ? `${glyph} ${link.label}`
          : link.label;
      const renderedLines = this._renderLabelTspans(
        labelEl,
        displaySource,
        labelX,
        maxChars,
        maxLines,
        lineStep
      );
      tileGroup.appendChild(labelEl);

      if (showMeta) {
        const metaText = document.createElementNS(SVG_NS, "text");
        metaText.setAttribute("class", "tm-tile-meta");
        metaText.setAttribute("x", String(labelX));
        const metaY = labelY + (renderedLines - 1) * lineStep + (isLevel2 ? 15.5 : 13.5);
        metaText.setAttribute("y", String(metaY));
        metaText.setAttribute("clip-path", `url(#${clipId})`);
        if (isLevel2) metaText.setAttribute("aria-hidden", "true");
        const sep = isLevel2 ? "  " : " ";
        metaText.textContent = glyph
          ? `×${link.term_count}${sep}${glyph}`
          : `×${link.term_count}`;
        tileGroup.appendChild(metaText);
      }
    } else if (tw >= 18 && th >= 16) {
      const gText = document.createElementNS(SVG_NS, "text");
      gText.setAttribute("class", "tm-tile-glyph");
      gText.setAttribute("x", String(tx + tw / 2));
      gText.setAttribute("y", String(ty + th / 2 + 4));
      gText.setAttribute("text-anchor", "middle");
      if (isLevel2) gText.setAttribute("aria-hidden", "true");
      gText.textContent = glyph ? glyph.charAt(0) : "";
      tileGroup.appendChild(gText);
    }
  }

  _renderLevel1(svg, defs, clipPrefix, width, height) {
    const weightedSections = this.sections.map((section) => {
      const weight = section.links.reduce(
        (sum, link) => sum + weightFor(link.term_count, this.scaleMode),
        0
      );
      return { section, weight };
    });

    const placedSections = computeSquarifiedLayout(weightedSections, {
      x: 0,
      y: 0,
      width,
      height,
    });
    const orderedSections = sortReadingOrder(placedSections);
    this.sectionOrder = orderedSections.map((p) => p.item.section.section_id);
    if (!this.rovingSectionId || !this.sectionOrder.includes(this.rovingSectionId)) {
      this.rovingSectionId = this.sectionOrder[0] || null;
    }

    let clipIdx = 0;
    for (const secBox of orderedSections) {
      const section = secBox.item.section;
      const secIdx = this.sectionIndexById.get(section.section_id) || 0;
      const hueIdx = secIdx % HUE_COUNT;

      const gap = 4;
      const sx = secBox.x + gap / 2;
      const sy = secBox.y + gap / 2;
      const sw = Math.max(0, secBox.width - gap);
      const sh = Math.max(0, secBox.height - gap);
      if (sw < 1 || sh < 1) continue;

      const secGroup = document.createElementNS(SVG_NS, "g");
      secGroup.setAttribute("class", `tm-section tm-hue-${hueIdx}`);
      secGroup.setAttribute("data-section-id", section.section_id);
      secGroup.setAttribute("role", "button");
      secGroup.setAttribute(
        "tabindex",
        section.section_id === this.rovingSectionId ? "0" : "-1"
      );
      const linkWord = section.links.length === 1 ? "link" : "links";
      secGroup.setAttribute(
        "aria-label",
        `${section.title}, ${section.links.length} ${linkWord}. Open section`
      );

      const frame = document.createElementNS(SVG_NS, "rect");
      frame.setAttribute("class", "tm-section-frame");
      frame.setAttribute("x", String(sx));
      frame.setAttribute("y", String(sy));
      frame.setAttribute("width", String(sw));
      frame.setAttribute("height", String(sh));
      frame.setAttribute("rx", "5");
      secGroup.appendChild(frame);

      const showHeader = sh >= 28 && sw >= 54;
      const headerH = showHeader ? 21 : 0;

      if (showHeader) {
        const hdrBg = document.createElementNS(SVG_NS, "rect");
        hdrBg.setAttribute("class", "tm-section-header-bg");
        hdrBg.setAttribute("x", String(sx + 0.75));
        hdrBg.setAttribute("y", String(sy + 0.75));
        hdrBg.setAttribute("width", String(Math.max(0, sw - 1.5)));
        hdrBg.setAttribute("height", String(headerH));
        hdrBg.setAttribute("rx", "4");
        secGroup.appendChild(hdrBg);

        clipIdx += 1;
        const hdrClipId = `${clipPrefix}-h${clipIdx}`;
        this._addClipRect(defs, hdrClipId, sx + 5, sy, Math.max(0, sw - 10), headerH);

        const hdrText = document.createElementNS(SVG_NS, "text");
        hdrText.setAttribute("class", "tm-section-header-text");
        hdrText.setAttribute("x", String(sx + 7));
        hdrText.setAttribute("y", String(sy + 14.5));
        hdrText.setAttribute("clip-path", `url(#${hdrClipId})`);
        hdrText.setAttribute("aria-hidden", "true");
        const countStr = String(section.links.length);
        const maxTitleChars = Math.max(3, Math.floor((sw - 16) / 6.7) - countStr.length - 1);
        const titleSpan = document.createElementNS(SVG_NS, "tspan");
        titleSpan.textContent = truncateText(section.title, maxTitleChars);
        const countSpan = document.createElementNS(SVG_NS, "tspan");
        countSpan.setAttribute("class", "tm-section-header-count");
        countSpan.textContent = ` ${countStr}`;
        hdrText.append(titleSpan, countSpan);
        secGroup.appendChild(hdrText);
      }

      const innerPad = 2;
      const innerRect = {
        x: sx + innerPad,
        y: sy + headerH + innerPad,
        width: Math.max(0, sw - innerPad * 2),
        height: Math.max(0, sh - headerH - innerPad * 2),
      };

      if (innerRect.width > 1 && innerRect.height > 1) {
        const weightedLinks = section.links.map((link) => ({
          link,
          weight: weightFor(link.term_count, this.scaleMode),
        }));
        const placedLinks = computeSquarifiedLayout(weightedLinks, innerRect);

        for (const tileBox of placedLinks) {
          const link = tileBox.item.link;
          const tilePad = tileBox.width > 6 && tileBox.height > 6 ? 1 : 0;
          const tx = tileBox.x + tilePad / 2;
          const ty = tileBox.y + tilePad / 2;
          const tw = Math.max(0.5, tileBox.width - tilePad);
          const th = Math.max(0.5, tileBox.height - tilePad);

          const meta = this.tileMetaByLinkId.get(link.link_id);
          const tier = meta ? meta.tier : 0;
          const st = this._tileStateClasses(link.link_id);

          const tileGroup = document.createElementNS(SVG_NS, "g");
          tileGroup.setAttribute("class", this._tileClassList(hueIdx, tier, st, false));
          tileGroup.setAttribute("data-link-id", link.link_id);
          tileGroup.setAttribute("data-section-id", section.section_id);
          // Level 1 inner tiles are pointer-only targets inside the section button (WCAG 4.1.2)
          tileGroup.setAttribute("aria-hidden", "true");

          const rectEl = document.createElementNS(SVG_NS, "rect");
          rectEl.setAttribute("class", "tm-tile-rect");
          rectEl.setAttribute("x", String(tx));
          rectEl.setAttribute("y", String(ty));
          rectEl.setAttribute("width", String(tw));
          rectEl.setAttribute("height", String(th));
          rectEl.setAttribute("rx", tw > 10 && th > 10 ? "2" : "0");
          tileGroup.appendChild(rectEl);

          clipIdx += 1;
          this._appendTileLabels(
            tileGroup,
            defs,
            `${clipPrefix}-t${clipIdx}`,
            link,
            tx,
            ty,
            tw,
            th,
            st,
            false
          );

          secGroup.appendChild(tileGroup);
          this.tileElsByLinkId.set(link.link_id, tileGroup);
        }
      }

      svg.appendChild(secGroup);
      this.sectionElsById.set(section.section_id, secGroup);
    }
  }

  _renderLevel2(svg, defs, clipPrefix, section, width, height) {
    const secIdx = this.sectionIndexById.get(section.section_id) || 0;
    const hueIdx = secIdx % HUE_COUNT;

    const weightedLinks = section.links.map((link) => ({
      link,
      weight: weightFor(link.term_count, this.scaleMode),
    }));
    const placedLinks = computeSquarifiedLayout(weightedLinks, {
      x: 0,
      y: 0,
      width,
      height,
    });
    const orderedLinks = sortReadingOrder(placedLinks);
    this.tileOrder = orderedLinks.map((p) => p.item.link.link_id);

    // Default roving focus to the largest tile if unset or not in this section
    if (!this.rovingTileId || !this.tileOrder.includes(this.rovingTileId)) {
      this.rovingTileId = placedLinks[0]?.item.link.link_id || this.tileOrder[0] || null;
    }

    const interactive = (this.canHop() && !this.isBusy()) || this.canSuggest();
    let clipIdx = 0;

    for (const tileBox of orderedLinks) {
      const link = tileBox.item.link;
      const pad = tileBox.width > 8 && tileBox.height > 8 ? 2 : 1;
      const tx = tileBox.x + pad / 2;
      const ty = tileBox.y + pad / 2;
      const tw = Math.max(1, tileBox.width - pad);
      const th = Math.max(1, tileBox.height - pad);

      const meta = this.tileMetaByLinkId.get(link.link_id);
      const tier = meta ? meta.tier : 0;
      const st = this._tileStateClasses(link.link_id);

      const tileGroup = document.createElementNS(SVG_NS, "g");
      tileGroup.setAttribute("class", this._tileClassList(hueIdx, tier, st, true));
      tileGroup.setAttribute("data-link-id", link.link_id);
      tileGroup.setAttribute("data-section-id", section.section_id);
      tileGroup.setAttribute("role", "button");
      tileGroup.setAttribute(
        "tabindex",
        link.link_id === this.rovingTileId ? "0" : "-1"
      );
      tileGroup.setAttribute("aria-label", this._buildTileAriaLabel(link, section));
      if (!interactive || st.isBlocked) {
        tileGroup.setAttribute("aria-disabled", "true");
      }

      const rectEl = document.createElementNS(SVG_NS, "rect");
      rectEl.setAttribute("class", "tm-tile-rect");
      rectEl.setAttribute("x", String(tx));
      rectEl.setAttribute("y", String(ty));
      rectEl.setAttribute("width", String(tw));
      rectEl.setAttribute("height", String(th));
      rectEl.setAttribute("rx", tw > 12 && th > 12 ? "3" : "1");
      tileGroup.appendChild(rectEl);

      clipIdx += 1;
      this._appendTileLabels(
        tileGroup,
        defs,
        `${clipPrefix}-l2-${clipIdx}`,
        link,
        tx,
        ty,
        tw,
        th,
        st,
        true
      );

      svg.appendChild(tileGroup);
      this.tileElsByLinkId.set(link.link_id, tileGroup);
    }
  }

  _tileClassList(hueIdx, tier, st, isLevel2) {
    const classes = ["tm-tile", `tm-hue-${hueIdx}`, `tm-tier-${tier}`];
    if (isLevel2) classes.push("tm-tile-l2");
    if (st.isBlocked) classes.push("is-blocked");
    if (st.isVisited) classes.push("is-visited");
    if (st.isDead) classes.push("is-dead-end");
    if (st.isSuggested) classes.push("is-suggested");
    if (st.isSelected) classes.push("is-selected");
    if (st.isLocated) classes.push("is-located");
    return classes.join(" ");
  }

  _patchTileStates() {
    const interactiveL2 = (this.canHop() && !this.isBusy()) || this.canSuggest();
    for (const [linkId, tileEl] of this.tileElsByLinkId.entries()) {
      const meta = this.tileMetaByLinkId.get(linkId);
      if (!meta) continue;
      const st = this._tileStateClasses(linkId);
      const glyph = this._stateGlyphString(st);
      tileEl.classList.toggle("is-blocked", st.isBlocked);
      tileEl.classList.toggle("is-visited", st.isVisited);
      tileEl.classList.toggle("is-dead-end", st.isDead);
      tileEl.classList.toggle("is-suggested", st.isSuggested);
      tileEl.classList.toggle("is-located", st.isLocated);
      if (this.activeSectionId) {
        tileEl.setAttribute("aria-label", this._buildTileAriaLabel(meta.link, meta.section));
        if (interactiveL2 && !st.isBlocked) {
          tileEl.removeAttribute("aria-disabled");
        } else {
          tileEl.setAttribute("aria-disabled", "true");
        }
      }
      const metaText = tileEl.querySelector(".tm-tile-meta");
      if (metaText) {
        const sep = this.activeSectionId ? "  " : " ";
        metaText.textContent = glyph
          ? `×${meta.link.term_count}${sep}${glyph}`
          : `×${meta.link.term_count}`;
      }
      const labelEl = tileEl.querySelector(".tm-tile-label");
      if (labelEl && labelEl.dataset.inlineGlyph === "1") {
        const maxChars = Number(labelEl.dataset.maxChars) || 12;
        const maxLines = Number(labelEl.dataset.maxLines) || 1;
        const lineStep = Number(labelEl.dataset.lineStep) || 13;
        const labelX = Number(labelEl.dataset.labelX) || 0;
        const displaySource = glyph ? `${glyph} ${meta.link.label}` : meta.link.label;
        this._renderLabelTspans(labelEl, displaySource, labelX, maxChars, maxLines, lineStep);
      }
      const glyphEl = tileEl.querySelector(".tm-tile-glyph");
      if (glyphEl) {
        glyphEl.textContent = glyph ? glyph.charAt(0) : "";
      }
    }
  }

  /* ---------- Roving Tabindex & Keyboard Navigation ---------- */

  _syncRovingTabindex() {
    if (!this.activeSectionId) {
      for (const [sid, el] of this.sectionElsById.entries()) {
        el.setAttribute("tabindex", sid === this.rovingSectionId ? "0" : "-1");
      }
    } else {
      for (const [lid, el] of this.tileElsByLinkId.entries()) {
        el.setAttribute("tabindex", lid === this.rovingTileId ? "0" : "-1");
      }
    }
  }

  _focusRovingElement() {
    if (!this.activeSectionId) {
      this.sectionElsById.get(this.rovingSectionId)?.focus({ preventScroll: true });
    } else {
      this.tileElsByLinkId.get(this.rovingTileId)?.focus({ preventScroll: true });
    }
  }

  _moveFocusInOrder(order, currentId, key, onSelect) {
    if (!order.length) return false;
    const idx = Math.max(0, order.indexOf(currentId));
    let nextIdx = null;
    if (key === "ArrowRight" || key === "ArrowDown") {
      nextIdx = (idx + 1) % order.length;
    } else if (key === "ArrowLeft" || key === "ArrowUp") {
      nextIdx = (idx - 1 + order.length) % order.length;
    } else if (key === "Home") {
      nextIdx = 0;
    } else if (key === "End") {
      nextIdx = order.length - 1;
    }
    if (nextIdx === null) return false;
    onSelect(order[nextIdx]);
    return true;
  }

  _handleLevel1Keydown(event, sectionId, targetEl) {
    if (event.key === "Enter") {
      if (event.repeat) return;
      event.preventDefault();
      this.zoomToSection(sectionId, { moveFocus: true });
      return;
    }
    if (event.key === " ") {
      event.preventDefault();
      this._spacePressedEl = targetEl;
      return;
    }
    const moved = this._moveFocusInOrder(this.sectionOrder, sectionId, event.key, (nextId) => {
      this.rovingSectionId = nextId;
      this._syncRovingTabindex();
      this.sectionElsById.get(nextId)?.focus({ preventScroll: true });
    });
    if (moved) {
      event.preventDefault();
    }
  }

  _handleLevel2Keydown(event, linkId, targetEl) {
    if (event.key === "Enter") {
      if (event.repeat) return;
      event.preventDefault();
      this.activateTile(linkId, { fromKeyboard: true });
      return;
    }
    if (event.key === " ") {
      event.preventDefault();
      this._spacePressedEl = targetEl;
      return;
    }
    const moved = this._moveFocusInOrder(this.tileOrder, linkId, event.key, (nextId) => {
      this.rovingTileId = nextId;
      this._syncRovingTabindex();
      this.tileElsByLinkId.get(nextId)?.focus({ preventScroll: true });
    });
    if (moved) {
      event.preventDefault();
    }
  }
}
