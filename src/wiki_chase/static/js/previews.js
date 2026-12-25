/**
 * Wikipedia Article Preview Cards & Dual-Trigger HUD Route Hovercard (CSP-Safe):
 * - Caches sanitized /api/wiki/preview responses in-memory per tab
 * - Double-checks https://upload.wikimedia.org thumbnail URLs client-side
 * - Renders dimension-reserved <img> thumbnails with graceful SVG monogram fallback
 * - Manages Page Pick preview cards (with dirty-input & Play Again reset safety)
 * - Manages Countdown Start/Target preview cards and Race HUD dual-trigger hover/click popover
 */

const SVG_NS = "http://www.w3.org/2000/svg";
const MAX_PREVIEW_CACHE_ENTRIES = 300;
const previewCache = new Map();

function normalizeKey(title) {
  return String(title || "")
    .replace(/[\s_]+/g, " ")
    .trim()
    .toLowerCase();
}

function cacheSetBounded(key, value) {
  if (!key) return;
  if (previewCache.has(key)) {
    previewCache.delete(key);
  } else if (previewCache.size >= MAX_PREVIEW_CACHE_ENTRIES) {
    const oldestKey = previewCache.keys().next().value;
    if (oldestKey !== undefined) {
      previewCache.delete(oldestKey);
    }
  }
  previewCache.set(key, value);
}

export function safeWikimediaThumbUrl(raw) {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed || trimmed.includes("\\") || trimmed.split("/").includes("..")) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (
      parsed.protocol === "https:" &&
      parsed.hostname === "upload.wikimedia.org" &&
      !parsed.port &&
      !parsed.username &&
      !parsed.password &&
      parsed.pathname.length > 1 &&
      !parsed.pathname.split("/").includes("..")
    ) {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

export function seedPreviewCache(preview) {
  if (!preview || typeof preview.title !== "string") return;
  cacheSetBounded(normalizeKey(preview.title), preview);
  cacheSetBounded(normalizeKey(preview.display_title), preview);
}

export function getCachedArticlePreview(title) {
  const key = normalizeKey(title);
  if (!key) return null;
  return previewCache.get(key) || null;
}

export async function fetchArticlePreview(title, { signal } = {}) {
  const cleaned = String(title || "").trim();
  const key = normalizeKey(cleaned);
  if (!key) return null;
  if (previewCache.has(key)) {
    return previewCache.get(key);
  }
  const resp = await fetch(`/api/wiki/preview?title=${encodeURIComponent(cleaned)}`, { signal });
  if (resp.status === 429) {
    return { rateLimited: true };
  }
  if (resp.status === 404 || resp.status === 422) {
    return { notFound: true };
  }
  if (!resp.ok) {
    return null;
  }
  const data = await resp.json();
  seedPreviewCache(data);
  if (!previewCache.has(key)) {
    cacheSetBounded(key, data);
  }
  return data;
}

function createMonogramBadge(titleText) {
  const wrap = document.createElement("div");
  wrap.className = "preview-monogram";
  wrap.setAttribute("aria-hidden", "true");

  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.6");
  svg.setAttribute("class", "preview-monogram-svg");

  const circle = document.createElementNS(SVG_NS, "circle");
  circle.setAttribute("cx", "12");
  circle.setAttribute("cy", "12");
  circle.setAttribute("r", "9");

  const globeH = document.createElementNS(SVG_NS, "path");
  globeH.setAttribute("d", "M3.5 12h17M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z");

  svg.append(circle, globeH);
  const letter = document.createElement("span");
  letter.className = "preview-monogram-letter";
  const ch = String(titleText || "W").trim().charAt(0).toUpperCase() || "W";
  letter.textContent = ch;

  wrap.append(svg, letter);
  return wrap;
}

function mountThumbnailSlot(mediaSlot, displayTitle, safeThumb, sizePx) {
  const monogram = createMonogramBadge(displayTitle);
  if (!safeThumb) {
    mediaSlot.appendChild(monogram);
    return;
  }
  const img = document.createElement("img");
  img.className = "preview-thumb-img";
  img.alt = "";
  img.width = sizePx;
  img.height = sizePx;
  img.decoding = "async";
  const revealImage = () => {
    if (img.naturalWidth > 0) {
      img.classList.add("is-loaded");
      monogram.hidden = true;
    }
  };
  img.addEventListener("load", revealImage);
  img.addEventListener("error", () => {
    img.remove();
    monogram.hidden = false;
  });
  img.src = safeThumb;
  if (img.complete && img.naturalWidth > 0) {
    revealImage();
  }
  mediaSlot.append(monogram, img);
}

export function renderPreviewMediaAndCopy(
  container,
  preview,
  { fallbackTitle = "", kicker = "", compact = false } = {}
) {
  if (!container) return;
  container.textContent = "";

  const displayTitle =
    preview?.display_title || preview?.title || String(fallbackTitle || "").trim() || "Wikipedia";
  const description = preview?.description || "";
  const safeThumb = safeWikimediaThumbUrl(preview?.thumbnail_url);

  const row = document.createElement("div");
  row.className = compact ? "preview-media-row is-compact" : "preview-media-row";

  const mediaSlot = document.createElement("div");
  mediaSlot.className = "preview-thumb-slot";
  mountThumbnailSlot(mediaSlot, displayTitle, safeThumb, compact ? 56 : 64);

  const copy = document.createElement("div");
  copy.className = "preview-copy";

  if (kicker) {
    const kickerEl = document.createElement("span");
    kickerEl.className = "preview-kicker";
    kickerEl.textContent = kicker;
    copy.appendChild(kickerEl);
  }

  const titleEl = document.createElement("strong");
  titleEl.className = "preview-title";
  titleEl.textContent = displayTitle;
  copy.appendChild(titleEl);

  if (description) {
    const descEl = document.createElement("p");
    descEl.className = "preview-desc";
    descEl.textContent = description;
    copy.appendChild(descEl);
  }

  row.append(mediaSlot, copy);
  container.appendChild(row);
}

export class PagePickPreviewController {
  constructor() {
    this.slots = {
      twoTeam: {
        cardEl: document.getElementById("pick-preview-card"),
        activeTitle: "",
        isDirty: false,
        controller: null,
      },
      soloStart: {
        cardEl: document.getElementById("solo-start-preview"),
        activeTitle: "",
        isDirty: false,
        controller: null,
      },
      soloTarget: {
        cardEl: document.getElementById("solo-target-preview"),
        activeTitle: "",
        isDirty: false,
        controller: null,
      },
    };
  }

  reset() {
    for (const slot of Object.values(this.slots)) {
      if (slot.controller) {
        slot.controller.abort();
        slot.controller = null;
      }
      slot.activeTitle = "";
      slot.isDirty = false;
      if (slot.cardEl) {
        slot.cardEl.textContent = "";
        slot.cardEl.hidden = true;
      }
    }
  }

  handleInputEdit(slotName, currentRawValue) {
    const slot = this.slots[slotName];
    if (!slot) return;
    const normCurrent = normalizeKey(currentRawValue);
    const normActive = normalizeKey(slot.activeTitle);
    if (!normCurrent || normCurrent !== normActive) {
      slot.isDirty = true;
      if (slot.controller) {
        slot.controller.abort();
        slot.controller = null;
      }
      slot.activeTitle = "";
      if (slot.cardEl) {
        slot.cardEl.textContent = "";
        slot.cardEl.hidden = true;
      }
    }
  }

  async showForTitle(slotName, title, preloadedPreview = null) {
    const slot = this.slots[slotName];
    if (!slot || !slot.cardEl) return;
    const cleaned = String(title || "").trim();
    if (!cleaned) {
      this.handleInputEdit(slotName, "");
      return;
    }

    if (
      !preloadedPreview &&
      !slot.isDirty &&
      !slot.controller &&
      normalizeKey(slot.activeTitle) === normalizeKey(cleaned) &&
      !slot.cardEl.hidden
    ) {
      return;
    }

    if (slot.controller) {
      slot.controller.abort();
      slot.controller = null;
    }
    slot.isDirty = false;
    slot.activeTitle = cleaned;

    if (preloadedPreview) {
      seedPreviewCache(preloadedPreview);
      renderPreviewMediaAndCopy(slot.cardEl, preloadedPreview, { fallbackTitle: cleaned });
      slot.cardEl.hidden = false;
      return;
    }

    const cached = previewCache.get(normalizeKey(cleaned));
    if (cached) {
      renderPreviewMediaAndCopy(slot.cardEl, cached, { fallbackTitle: cleaned });
      slot.cardEl.hidden = false;
      return;
    }

    renderPreviewMediaAndCopy(slot.cardEl, null, { fallbackTitle: cleaned });
    slot.cardEl.hidden = false;

    const controller = new AbortController();
    slot.controller = controller;
    try {
      const preview = await fetchArticlePreview(cleaned, { signal: controller.signal });
      if (controller.signal.aborted || normalizeKey(slot.activeTitle) !== normalizeKey(cleaned)) {
        return;
      }
      slot.controller = null;
      if (preview?.notFound) {
        slot.activeTitle = "";
        slot.cardEl.textContent = "";
        slot.cardEl.hidden = true;
        return;
      }
      if (preview && !preview.rateLimited) {
        renderPreviewMediaAndCopy(slot.cardEl, preview, { fallbackTitle: cleaned });
        slot.cardEl.hidden = false;
      }
    } catch {
      // Aborted or offline; fallback monogram title card stays usable
    }
  }

  syncLockedTeamPick(lockedDisplayTitle, { canPick = true, currentInputValue = "" } = {}) {
    const slot = this.slots.twoTeam;
    if (!slot || !slot.cardEl || !lockedDisplayTitle) return;
    const trimmedInput = String(currentInputValue || "").trim();
    if (
      canPick &&
      (slot.isDirty ||
        (trimmedInput && normalizeKey(trimmedInput) !== normalizeKey(lockedDisplayTitle)))
    ) {
      return;
    }
    if (normalizeKey(slot.activeTitle) === normalizeKey(lockedDisplayTitle) && !slot.cardEl.hidden) {
      return;
    }
    void this.showForTitle("twoTeam", lockedDisplayTitle);
  }
}

export class CountdownPreviewController {
  constructor() {
    this.startHostEl = document.getElementById("countdown-start-preview");
    this.targetHostEl = document.getElementById("countdown-target-preview");
    this._renderedStart = "";
    this._renderedTarget = "";
    this._controller = null;
  }

  reset() {
    if (this._controller) {
      this._controller.abort();
      this._controller = null;
    }
    this._renderedStart = "";
    this._renderedTarget = "";
  }

  render(startTitle, targetTitle) {
    const sClean = String(startTitle || "").trim();
    const tClean = String(targetTitle || "").trim();
    if (sClean === this._renderedStart && tClean === this._renderedTarget) {
      return;
    }
    this.reset();
    this._renderedStart = sClean;
    this._renderedTarget = tClean;

    const controller = new AbortController();
    this._controller = controller;

    this._renderStop(this.startHostEl, "countdown-start", sClean, controller.signal);
    this._renderStop(this.targetHostEl, "countdown-target", tClean, controller.signal);
  }

  async _renderStop(hostEl, strongId, title, signal) {
    if (!hostEl) return;
    const cached = previewCache.get(normalizeKey(title));
    this._mountStopDom(hostEl, strongId, title, cached || null);
    if (cached || !title) return;
    try {
      const fetched = await fetchArticlePreview(title, { signal });
      if (!signal.aborted && fetched && !fetched.notFound && !fetched.rateLimited) {
        this._mountStopDom(hostEl, strongId, title, fetched);
      }
    } catch {
      // Keep title + monogram fallback on abort/offline
    }
  }

  _mountStopDom(hostEl, strongId, title, preview) {
    hostEl.textContent = "";
    const row = document.createElement("div");
    row.className = "preview-media-row is-compact";

    const displayTitle = preview?.display_title || preview?.title || title || "—";
    const safeThumb = safeWikimediaThumbUrl(preview?.thumbnail_url);

    const mediaSlot = document.createElement("div");
    mediaSlot.className = "preview-thumb-slot";
    mountThumbnailSlot(mediaSlot, displayTitle, safeThumb, 56);

    const copy = document.createElement("div");
    copy.className = "preview-copy";
    const strong = document.createElement("strong");
    strong.id = strongId;
    strong.className = "preview-title";
    strong.textContent = displayTitle;
    copy.appendChild(strong);

    if (preview?.description) {
      const desc = document.createElement("p");
      desc.className = "preview-desc";
      desc.textContent = preview.description;
      copy.appendChild(desc);
    }

    row.append(mediaSlot, copy);
    hostEl.appendChild(row);
  }
}

export class RoutePreviewPopoverController {
  constructor() {
    this.groupEl = document.getElementById("hud-route-group");
    this.startBtn = document.getElementById("btn-hud-start");
    this.targetBtn = document.getElementById("btn-hud-target");
    this.popoverEl = document.getElementById("hud-route-preview");
    this.hoverQuery = window.matchMedia?.("(hover: hover)");

    this.titles = { start: "", target: "" };
    this.pinnedKind = null;
    this.activeKind = null;
    this._openTimer = null;
    this._closeTimer = null;
    this._fetchController = null;

    this._bindEvents();
  }

  setRouteTitles(startTitle, targetTitle) {
    const nextStart = String(startTitle || "").trim();
    const nextTarget = String(targetTitle || "").trim();
    const changed = nextStart !== this.titles.start || nextTarget !== this.titles.target;
    this.titles.start = nextStart;
    this.titles.target = nextTarget;
    if (changed) {
      this.close();
      // Warm cache quietly in background once race route is public
      if (nextStart) void fetchArticlePreview(nextStart).catch(() => {});
      if (nextTarget) void fetchArticlePreview(nextTarget).catch(() => {});
    }
  }

  _canHover() {
    return Boolean(this.hoverQuery?.matches);
  }

  _bindEvents() {
    const wireTrigger = (btn, kind) => {
      if (!btn) return;
      btn.addEventListener("click", () => {
        window.clearTimeout(this._openTimer);
        window.clearTimeout(this._closeTimer);
        if (this.pinnedKind === kind) {
          this.close();
        } else {
          this.pinnedKind = kind;
          this._open(kind);
        }
      });

      btn.addEventListener("pointerenter", () => {
        if (!this._canHover() || this.pinnedKind) return;
        window.clearTimeout(this._closeTimer);
        window.clearTimeout(this._openTimer);
        const delay = this.activeKind ? 40 : 180;
        this._openTimer = window.setTimeout(() => {
          if (!this.pinnedKind) {
            this._open(kind);
          }
        }, delay);
      });

      btn.addEventListener("pointerleave", () => {
        if (!this._canHover() || this.pinnedKind) return;
        window.clearTimeout(this._openTimer);
        this._scheduleHoverClose();
      });
    };

    wireTrigger(this.startBtn, "start");
    wireTrigger(this.targetBtn, "target");

    this.popoverEl?.addEventListener("pointerenter", () => {
      if (!this._canHover() || this.pinnedKind) return;
      window.clearTimeout(this._closeTimer);
    });

    this.popoverEl?.addEventListener("pointerleave", () => {
      if (!this._canHover() || this.pinnedKind) return;
      this._scheduleHoverClose();
    });

    this.groupEl?.addEventListener("focusout", (event) => {
      if (this.activeKind && event.relatedTarget && !this.groupEl.contains(event.relatedTarget)) {
        this.close();
      }
    });

    document.addEventListener("click", (event) => {
      if (!this.activeKind) return;
      if (this.groupEl && !this.groupEl.contains(event.target)) {
        this.close();
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && this.activeKind) {
        this.close();
      }
    });
  }

  _scheduleHoverClose() {
    window.clearTimeout(this._closeTimer);
    this._closeTimer = window.setTimeout(() => {
      if (!this.pinnedKind) {
        this.close();
      }
    }, 150);
  }

  async _open(kind) {
    if (!this.popoverEl) return;
    const title = this.titles[kind];
    if (!title) return;

    this.activeKind = kind;
    this._syncAria();

    if (this._fetchController) {
      this._fetchController.abort();
      this._fetchController = null;
    }

    const kicker = kind === "target" ? "Target" : "Start";
    const cached = previewCache.get(normalizeKey(title));
    renderPreviewMediaAndCopy(this.popoverEl, cached || null, {
      fallbackTitle: title,
      kicker,
    });
    this.popoverEl.dataset.align = kind;
    this.popoverEl.hidden = false;

    if (cached) return;
    const controller = new AbortController();
    this._fetchController = controller;
    try {
      const preview = await fetchArticlePreview(title, { signal: controller.signal });
      if (
        !controller.signal.aborted &&
        this.activeKind === kind &&
        preview &&
        !preview.notFound &&
        !preview.rateLimited
      ) {
        renderPreviewMediaAndCopy(this.popoverEl, preview, {
          fallbackTitle: title,
          kicker,
        });
      }
    } catch {
      // Keep title + monogram fallback
    }
  }

  close() {
    window.clearTimeout(this._openTimer);
    window.clearTimeout(this._closeTimer);
    if (this._fetchController) {
      this._fetchController.abort();
      this._fetchController = null;
    }
    this.pinnedKind = null;
    this.activeKind = null;
    this._syncAria();
    if (this.popoverEl) {
      this.popoverEl.hidden = true;
      this.popoverEl.textContent = "";
    }
  }

  _syncAria() {
    this.startBtn?.setAttribute("aria-expanded", String(this.activeKind === "start"));
    this.targetBtn?.setAttribute("aria-expanded", String(this.activeKind === "target"));
  }
}
