/**
 * Target-Word Matcher & Highlighter for the Race Workspace:
 * - Parses unique meaningful words from the Target article title (excluding common stop words)
 * - Highlights exact whole-word (case-insensitive) matches across all article text (prose & links)
 * - Uses the CSS Custom Highlight API (zero DOM mutation) with a clean <mark> fallback
 * - Renders per-word color swatches, on/off toggles (persisted across hops in a match),
 *   match counts, and Prev/Next occurrence jump controls inside the sidebar "Matches" tab
 */

const SVG_NS = "http://www.w3.org/2000/svg";
const PALETTE_SIZE = 6;

const STOP_WORDS = new Set([
  "a",
  "an",
  "and",
  "are",
  "as",
  "at",
  "be",
  "by",
  "for",
  "from",
  "in",
  "is",
  "it",
  "of",
  "on",
  "or",
  "that",
  "the",
  "this",
  "to",
  "was",
  "were",
  "with",
]);

function escapeRegExp(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * Split a Target article title into unique lowercase words, excluding common stop words.
 * Falls back to keeping all parsed tokens if every token is a stop word (e.g., "It").
 */
export function parseTargetWords(targetTitle) {
  const raw = String(targetTitle || "").trim();
  if (!raw) return [];

  // Strip English possessive/contraction clitics ("Newton's" -> "Newton") before tokenizing
  // so "'s" does not become a standalone 1-letter word matching every possessive in the article.
  const stripped = raw.replace(
    /([\p{L}\p{N}\p{M}])['’](?:s|t|d|m|re|ve|ll)(?![\p{L}\p{N}\p{M}])/giu,
    "$1"
  );
  const matches = stripped.match(/[\p{L}\p{N}\p{M}]+/gu) || [];
  const allUnique = [];
  const seen = new Set();
  for (const token of matches) {
    const lower = token.toLowerCase();
    if (!seen.has(lower)) {
      seen.add(lower);
      allUnique.push(lower);
    }
  }

  const filtered = allUnique.filter((w) => !STOP_WORDS.has(w));
  return filtered.length > 0 ? filtered : allUnique;
}

function setSummaryVisualAndSrText(el, count) {
  if (!el) return;
  const word = count === 1 ? "match" : "matches";
  el.textContent = "";
  const vis = document.createElement("span");
  vis.setAttribute("aria-hidden", "true");
  vis.textContent = String(count);
  const sr = document.createElement("span");
  sr.className = "sr-only";
  sr.textContent = `, ${count} ${word}`;
  el.append(vis, sr);
}

function supportsCustomHighlights() {
  return (
    typeof CSS !== "undefined" &&
    CSS !== null &&
    "highlights" in CSS &&
    typeof Highlight === "function"
  );
}

function createArrowIcon(direction) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "icon-svg icon-xs");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(SVG_NS, "path");
  path.setAttribute("d", direction === "prev" ? "M4 10l4-4 4 4" : "M4 6l4 4 4-4");
  svg.appendChild(path);
  return svg;
}

export class TargetMatchesController {
  constructor({ scrollContainer, articleBody, liveAnnouncerEl = null, onWillJumpToMatch = null }) {
    this.scrollContainer = scrollContainer;
    this.articleBody = articleBody;
    this.liveAnnouncerEl = liveAnnouncerEl;
    this.onWillJumpToMatch = onWillJumpToMatch || (() => false);

    this.bodyEl = document.getElementById("matches-nav-body");
    this.summaryEl = document.getElementById("matches-nav-summary");

    this.targetTitle = "";
    this.words = [];
    this.enabledByWord = new Map();
    this.occurrencesByWord = new Map(); // word -> Array<{ range, markEl? }>
    this.activeWord = null;
    this.activeIndex = -1;
    this._hasIndexedArticle = false;
    this._useCustomHighlights = supportsCustomHighlights();
  }

  setTargetTitle(title) {
    const cleaned = String(title || "").trim();
    if (cleaned === this.targetTitle) return;

    this.targetTitle = cleaned;
    this.words = parseTargetWords(cleaned);
    this.enabledByWord = new Map(this.words.map((w) => [w, true]));
    this.occurrencesByWord = new Map(this.words.map((w) => [w, []]));
    this.activeWord = null;
    this.activeIndex = -1;

    if (this._hasIndexedArticle && this.articleBody) {
      this.indexArticle();
    } else {
      this._clearHighlights();
      this._renderPanel();
    }
  }

  indexArticle() {
    this._hasIndexedArticle = true;
    this.activeWord = null;
    this.activeIndex = -1;
    this._clearHighlights();

    this.occurrencesByWord = new Map(this.words.map((w) => [w, []]));
    if (!this.articleBody || this.words.length === 0) {
      this._renderPanel();
      return;
    }

    // Build a single whole-word Unicode regex matching any parsed target word
    // (excluding clitic tails like "world's" even if a target word is a single letter)
    const sortedForRegex = [...this.words].sort((a, b) => b.length - a.length);
    const pattern = `(?<![\\p{L}\\p{N}\\p{M}])(?<![\\p{L}\\p{N}\\p{M}]['’])(${sortedForRegex.map(escapeRegExp).join("|")})(?![\\p{L}\\p{N}\\p{M}])`;
    const regex = new RegExp(pattern, "giu");

    const walker = document.createTreeWalker(this.articleBody, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        const parent = node.parentElement;
        if (!parent) return NodeFilter.FILTER_REJECT;
        const tag = parent.tagName;
        if (tag === "SCRIPT" || tag === "STYLE" || tag === "NOSCRIPT") {
          return NodeFilter.FILTER_REJECT;
        }
        return node.nodeValue && node.nodeValue.trim().length > 0
          ? NodeFilter.FILTER_ACCEPT
          : NodeFilter.FILTER_SKIP;
      },
    });

    const textNodes = [];
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      textNodes.push(n);
    }

    if (this._useCustomHighlights) {
      for (const textNode of textNodes) {
        const text = textNode.nodeValue || "";
        regex.lastIndex = 0;
        let match;
        while ((match = regex.exec(text)) !== null) {
          const word = match[1].toLowerCase();
          const list = this.occurrencesByWord.get(word);
          if (!list) continue;
          const range = new Range();
          range.setStart(textNode, match.index);
          range.setEnd(textNode, match.index + match[1].length);
          list.push({ range });
        }
      }
    } else {
      // Fallback for browsers without CSS Custom Highlight API: wrap matches in <mark>
      const colorByWord = new Map(this.words.map((w, i) => [w, i % PALETTE_SIZE]));
      for (const textNode of textNodes) {
        const text = textNode.nodeValue || "";
        regex.lastIndex = 0;
        let match;
        let lastIndex = 0;
        let frag = null;

        while ((match = regex.exec(text)) !== null) {
          const word = match[1].toLowerCase();
          const list = this.occurrencesByWord.get(word);
          if (!list) continue;
          if (!frag) {
            frag = document.createDocumentFragment();
          }
          if (match.index > lastIndex) {
            frag.append(text.slice(lastIndex, match.index));
          }
          const mark = document.createElement("mark");
          const slot = colorByWord.get(word) ?? 0;
          mark.className = `target-word-mark target-word-color-${slot}`;
          mark.dataset.matchWord = word;
          mark.textContent = text.slice(match.index, match.index + match[1].length);
          frag.append(mark);
          list.push({ markEl: mark });
          lastIndex = match.index + match[1].length;
        }

        if (frag) {
          if (lastIndex < text.length) {
            frag.append(text.slice(lastIndex));
          }
          textNode.replaceWith(frag);
        }
      }
    }

    this._applyHighlights();
    this._renderPanel();
  }

  toggleWord(word, enabled) {
    if (!this.enabledByWord.has(word)) return;
    const next = Boolean(enabled);
    this.enabledByWord.set(word, next);
    if (!next && this.activeWord === word) {
      this.activeWord = null;
      this.activeIndex = -1;
    }
    this._applyHighlights();
    this._renderPanel();
  }

  setAllEnabled(enabled) {
    const next = Boolean(enabled);
    for (const word of this.words) {
      this.enabledByWord.set(word, next);
    }
    if (!next) {
      this.activeWord = null;
      this.activeIndex = -1;
    }
    this._applyHighlights();
    this._renderPanel();
  }

  jumpToOccurrence(word, delta = 1) {
    if (!this.enabledByWord.get(word)) return;
    const list = this.occurrencesByWord.get(word) || [];
    if (list.length === 0) return;

    let nextIdx;
    if (this.activeWord === word && this.activeIndex >= 0) {
      nextIdx = (this.activeIndex + delta + list.length) % list.length;
    } else {
      nextIdx = delta >= 0 ? 0 : list.length - 1;
    }

    this.activeWord = word;
    this.activeIndex = nextIdx;
    this._applyHighlights();
    const closedMobileDrawer = Boolean(this.onWillJumpToMatch());
    this._scrollToEntry(list[nextIdx]);
    this._renderPanel({ restoreFocus: !closedMobileDrawer });
    if (closedMobileDrawer) {
      this.scrollContainer?.focus({ preventScroll: true });
    }

    if (this.liveAnnouncerEl) {
      this.liveAnnouncerEl.textContent = `Match ${nextIdx + 1} of ${list.length} for "${word}"`;
    }
  }

  _scrollToEntry(entry) {
    if (!entry || !this.scrollContainer) return;
    let rect = null;
    if (entry.range) {
      rect = entry.range.getBoundingClientRect();
    } else if (entry.markEl) {
      rect = entry.markEl.getBoundingClientRect();
    }
    if (!rect || (rect.width === 0 && rect.height === 0)) return;

    const containerRect = this.scrollContainer.getBoundingClientRect();
    const targetTop =
      this.scrollContainer.scrollTop +
      (rect.top - containerRect.top) -
      this.scrollContainer.clientHeight * 0.35;
    const prefersReducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    this.scrollContainer.scrollTo({
      top: Math.max(0, targetTop),
      behavior: prefersReducedMotion ? "auto" : "smooth",
    });
  }

  _clearHighlights() {
    if (this._useCustomHighlights) {
      for (let i = 0; i < PALETTE_SIZE; i += 1) {
        CSS.highlights.delete(`target-word-${i}`);
      }
      CSS.highlights.delete("target-match-active");
    } else if (this.articleBody) {
      const marks = this.articleBody.querySelectorAll("mark.target-word-mark");
      for (const mark of marks) {
        const text = document.createTextNode(mark.textContent || "");
        mark.replaceWith(text);
      }
      if (marks.length > 0) {
        this.articleBody.normalize();
      }
    }
  }

  _applyHighlights() {
    if (this._useCustomHighlights) {
      for (let i = 0; i < PALETTE_SIZE; i += 1) {
        CSS.highlights.delete(`target-word-${i}`);
      }
      CSS.highlights.delete("target-match-active");

      const rangesBySlot = Array.from({ length: PALETTE_SIZE }, () => []);
      this.words.forEach((word, idx) => {
        if (!this.enabledByWord.get(word)) return;
        const slot = idx % PALETTE_SIZE;
        const list = this.occurrencesByWord.get(word) || [];
        for (const item of list) {
          if (item.range) {
            rangesBySlot[slot].push(item.range);
          }
        }
      });

      rangesBySlot.forEach((ranges, slot) => {
        if (ranges.length === 0) return;
        const hl = new Highlight(...ranges);
        hl.priority = 1;
        CSS.highlights.set(`target-word-${slot}`, hl);
      });

      if (this.activeWord && this.activeIndex >= 0 && this.enabledByWord.get(this.activeWord)) {
        const activeList = this.occurrencesByWord.get(this.activeWord) || [];
        const activeEntry = activeList[this.activeIndex];
        if (activeEntry?.range) {
          const activeHl = new Highlight(activeEntry.range);
          activeHl.priority = 2;
          CSS.highlights.set("target-match-active", activeHl);
        }
      }
    } else {
      for (const word of this.words) {
        const isEnabled = Boolean(this.enabledByWord.get(word));
        const list = this.occurrencesByWord.get(word) || [];
        list.forEach((item, idx) => {
          if (!item.markEl) return;
          item.markEl.classList.toggle("is-disabled-match", !isEnabled);
          item.markEl.classList.toggle(
            "is-active-match",
            isEnabled && this.activeWord === word && this.activeIndex === idx
          );
        });
      }
    }
  }

  _renderPanel({ restoreFocus = true } = {}) {
    let totalEnabledMatches = 0;
    for (const word of this.words) {
      if (this.enabledByWord.get(word)) {
        totalEnabledMatches += (this.occurrencesByWord.get(word) || []).length;
      }
    }

    if (this.summaryEl) {
      setSummaryVisualAndSrText(this.summaryEl, totalEnabledMatches);
      this.summaryEl.title = `${totalEnabledMatches} highlighted ${totalEnabledMatches === 1 ? "match" : "matches"} on this page`;
    }

    if (!this.bodyEl) return;
    const prevFocusEl =
      restoreFocus && this.bodyEl.contains(document.activeElement)
        ? document.activeElement
        : null;
    const prevFocusKey = prevFocusEl?.dataset?.focusKey || null;
    this.bodyEl.textContent = "";

    if (this.words.length === 0) {
      const empty = document.createElement("p");
      empty.className = "matches-empty-note";
      empty.textContent = "Target words will appear here once the race starts.";
      this.bodyEl.appendChild(empty);
      return;
    }

    const toolbar = document.createElement("div");
    toolbar.className = "matches-toolbar";

    const targetMeta = document.createElement("span");
    targetMeta.className = "matches-target-label";
    targetMeta.textContent = `From "${this.targetTitle}"`;
    targetMeta.title = this.targetTitle;
    toolbar.appendChild(targetMeta);

    if (this.words.length >= 2) {
      const anyEnabled = this.words.some((w) => this.enabledByWord.get(w));
      const toggleAllBtn = document.createElement("button");
      toggleAllBtn.type = "button";
      toggleAllBtn.className = "btn-text-subtle";
      toggleAllBtn.dataset.focusKey = "toggle-all";
      toggleAllBtn.textContent = anyEnabled ? "All off" : "All on";
      toggleAllBtn.addEventListener("click", () => {
        this.setAllEnabled(!anyEnabled);
      });
      toolbar.appendChild(toggleAllBtn);
    }

    this.bodyEl.appendChild(toolbar);

    const listEl = document.createElement("ul");
    listEl.className = "matches-word-list";

    this.words.forEach((word, idx) => {
      const slot = idx % PALETTE_SIZE;
      const isEnabled = Boolean(this.enabledByWord.get(word));
      const occurrences = this.occurrencesByWord.get(word) || [];
      const count = occurrences.length;
      const isWordActive = isEnabled && this.activeWord === word && this.activeIndex >= 0;

      const li = document.createElement("li");
      li.className = "match-word-row";
      li.classList.toggle("is-zero", count === 0);
      li.classList.toggle("is-off", !isEnabled);

      const label = document.createElement("label");
      label.className = "match-word-toggle";

      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.className = "match-word-checkbox";
      checkbox.checked = isEnabled;
      checkbox.dataset.focusKey = `toggle:${word}`;
      checkbox.setAttribute("aria-label", `Highlight "${word}"`);
      checkbox.addEventListener("change", () => {
        this.toggleWord(word, checkbox.checked);
      });

      const swatch = document.createElement("span");
      swatch.className = `match-swatch match-swatch-${slot}`;
      swatch.setAttribute("aria-hidden", "true");

      const wordText = document.createElement("span");
      wordText.className = "match-word-text";
      wordText.textContent = word;

      label.append(checkbox, swatch, wordText);
      li.appendChild(label);

      const controls = document.createElement("div");
      controls.className = "match-word-controls";

      const countEl = document.createElement("span");
      countEl.className = "match-word-count";
      countEl.textContent = isWordActive ? `${this.activeIndex + 1}/${count}` : String(count);
      countEl.title = `${count} ${count === 1 ? "match" : "matches"} on this page`;
      controls.appendChild(countEl);

      const prevBtn = document.createElement("button");
      prevBtn.type = "button";
      prevBtn.className = "btn-icon-subtle match-jump-btn";
      prevBtn.disabled = !isEnabled || count === 0;
      prevBtn.dataset.focusKey = `prev:${word}`;
      prevBtn.setAttribute("aria-label", `Previous match for "${word}"`);
      prevBtn.title = "Previous match";
      prevBtn.appendChild(createArrowIcon("prev"));
      prevBtn.addEventListener("click", () => this.jumpToOccurrence(word, -1));

      const nextBtn = document.createElement("button");
      nextBtn.type = "button";
      nextBtn.className = "btn-icon-subtle match-jump-btn";
      nextBtn.disabled = !isEnabled || count === 0;
      nextBtn.dataset.focusKey = `next:${word}`;
      nextBtn.setAttribute("aria-label", `Next match for "${word}"`);
      nextBtn.title = "Next match";
      nextBtn.appendChild(createArrowIcon("next"));
      nextBtn.addEventListener("click", () => this.jumpToOccurrence(word, 1));

      controls.append(prevBtn, nextBtn);
      li.appendChild(controls);
      listEl.appendChild(li);
    });

    this.bodyEl.appendChild(listEl);

    if (totalEnabledMatches === 0 && this._hasIndexedArticle) {
      const hint = document.createElement("p");
      hint.className = "matches-empty-note";
      const anyEnabled = this.words.some((w) => this.enabledByWord.get(w));
      hint.textContent = anyEnabled
        ? "No exact matches on this page."
        : "Turn on a word above to highlight matches.";
      this.bodyEl.appendChild(hint);
    }

    if (prevFocusKey) {
      const target = this.bodyEl.querySelector(`[data-focus-key="${CSS.escape(prevFocusKey)}"]`);
      if (target && !target.disabled) {
        target.focus({ preventScroll: true });
      }
    }
  }

  reset() {
    this._clearHighlights();
    this.targetTitle = "";
    this.words = [];
    this.enabledByWord.clear();
    this.occurrencesByWord.clear();
    this.activeWord = null;
    this.activeIndex = -1;
    this._hasIndexedArticle = false;
    if (this.summaryEl) {
      setSummaryVisualAndSrText(this.summaryEl, 0);
    }
    if (this.bodyEl) {
      this.bodyEl.textContent = "";
    }
  }
}
