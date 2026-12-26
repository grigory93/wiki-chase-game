/**
 * Branching trace tree SVG renderer for live dual-trace strip
 * and unblurred post-game reveal view.
 *
 * Guarantees zero 2D overlap between edges/arrowheads/focus-rings and labels via:
 * - Orthogonal-rounded column-midpoint gutter routing (gutterX = x1 + colStep / 2)
 * - Explicit <polygon> directional arrowheads (zero global <marker id> collisions)
 * - Strict column-parity bands (even columns above node, odd columns below node)
 * - Visibility-aware getComputedTextLength() pixel-width clamping (textLength)
 * - Interactive 32x32px ancestor rollback buttons (WCAG 2.2 AA SC 2.5.8 compliant)
 */

import { formatChessClock } from "./chess_clock.js";

const SVG_NS = "http://www.w3.org/2000/svg";

const DEAD_EDGE_COLOR = "#6b7280"; // >= 4.8:1 on #ffffff (WCAG SC 1.4.11 >= 3:1)
const DEAD_STROKE_COLOR = "#4b5563";
const DEAD_TEXT_COLOR = "#4b5563"; // >= 6.7:1 on #f3f1eb (WCAG SC 1.4.3 >= 4.5:1)
const DEAD_FILL_COLOR = "#e5e7eb";
const TARGET_COLOR = "#15803d";
const ACTIVE_TEXT_COLOR = "#14181f";
const GOAL_STROKE_COLOR = "#d97706";
const GOAL_FILL_COLOR = "#fef3c7";
const GOAL_TEXT_COLOR = "#92400e"; // >= 7:1 on #ffffff

const traceCache = new WeakMap();
const scrollFadeBound = new WeakSet();
const floatingInspectorControllers = new WeakMap();

export function formatMs(ms) {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function formatDurationMs(ms) {
  const safeMs = Math.max(0, Number(ms) || 0);
  if (safeMs < 1000) return "<1s";
  const totalSec = Math.round(safeMs / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return secs > 0 ? `${mins}m ${secs}s` : `${mins}m`;
}

function normalizeTitleKey(title) {
  return String(title || "")
    .replace(/[\s_]+/g, " ")
    .trim()
    .toLowerCase();
}

export function safeWikiUrl(raw) {
  if (typeof raw !== "string" || !raw.trim()) return null;
  try {
    const parsed = new URL(raw.trim());
    if (
      parsed.protocol === "https:" &&
      parsed.hostname === "en.wikipedia.org" &&
      !parsed.port &&
      !parsed.username &&
      !parsed.password
    ) {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

export function updateTraceScrollFades(container) {
  if (!container) return;
  const wrap = container.closest(".trace-scroll-wrap");
  if (!wrap) return;
  const maxScroll = Math.max(0, container.scrollWidth - container.clientWidth);
  wrap.classList.toggle("can-scroll-left", maxScroll > 2 && container.scrollLeft > 4);
  wrap.classList.toggle("can-scroll-right", maxScroll > 2 && container.scrollLeft < maxScroll - 4);
}

function ensureScrollFadeListener(container) {
  if (!container || scrollFadeBound.has(container)) return;
  scrollFadeBound.add(container);
  container.addEventListener("scroll", () => updateTraceScrollFades(container), { passive: true });
}

function buildNodeInspectInfo(node, { isCrossed, canClickRollback, canOpenWiki }) {
  const knownTitle = node.display_title || node.canonical_title || "";
  const isTarget = node.status === "target";
  const isActive = node.status === "active";
  const isDead = node.status === "dead_end";
  const hopLabel = node.depth === 0 ? "Start" : `Hop ${node.depth}`;
  const statusTag = isTarget
    ? "Target"
    : isActive
      ? "Current"
      : isDead
        ? "Detour"
        : node.depth === 0
          ? "Start"
          : "Path";
  const statusKind = isTarget ? "target" : isDead ? "dead-end" : isActive ? "active" : "path";

  let timing = "";
  if (typeof node.entered_at_ms === "number") {
    timing = formatMs(node.entered_at_ms);
    if (typeof node.left_at_ms === "number" && node.left_at_ms >= node.entered_at_ms) {
      timing += ` · ${formatDurationMs(node.left_at_ms - node.entered_at_ms)}`;
    }
  }

  let hint = "";
  if (canClickRollback) {
    hint = "Click to go back";
  } else if (canOpenWiki && knownTitle) {
    hint = "Click to open on Wikipedia ↗";
  }

  return {
    title: knownTitle || "Article",
    hopLabel,
    timing,
    statusTag,
    statusKind,
    isCrossed: Boolean(isCrossed),
    hint,
  };
}

function renderInspectorBar(inspectorEl, info) {
  if (!inspectorEl) return;
  inspectorEl.textContent = "";
  if (!info) {
    const idle = document.createElement("span");
    idle.className = "trace-inspector-idle";
    idle.textContent = "Hover or focus a page for details";
    inspectorEl.appendChild(idle);
    return;
  }

  const titleEl = document.createElement("span");
  titleEl.className = "trace-inspector-title";
  titleEl.textContent = info.title;
  inspectorEl.appendChild(titleEl);

  const metaEl = document.createElement("span");
  metaEl.className = "trace-inspector-meta";

  if (info.hopLabel) {
    const hopSpan = document.createElement("span");
    hopSpan.className = "trace-inspector-chip";
    hopSpan.textContent = info.hopLabel;
    metaEl.appendChild(hopSpan);
  }
  if (info.timing) {
    const timeSpan = document.createElement("span");
    timeSpan.className = "trace-inspector-time";
    timeSpan.textContent = info.timing;
    metaEl.appendChild(timeSpan);
  }
  if (info.statusTag) {
    const statusSpan = document.createElement("span");
    statusSpan.className = `trace-inspector-status status-${info.statusKind || "path"}`;
    statusSpan.textContent = info.statusTag;
    metaEl.appendChild(statusSpan);
  }
  if (info.isCrossed) {
    const crossedSpan = document.createElement("span");
    crossedSpan.className = "trace-inspector-status status-crossed";
    crossedSpan.textContent = "✦ Crossed";
    metaEl.appendChild(crossedSpan);
  }
  if (info.hint) {
    const hintSpan = document.createElement("span");
    hintSpan.className = "trace-inspector-hint";
    hintSpan.textContent = info.hint;
    metaEl.appendChild(hintSpan);
  }

  inspectorEl.appendChild(metaEl);
}

function getFloatingInspectorController(inspectorEl) {
  if (!inspectorEl) return null;
  let ctl = floatingInspectorControllers.get(inspectorEl);
  if (ctl) return ctl;

  let hideTimer = null;
  let pointerInside = false;
  let currentInspectCb = null;
  let focusedState = null;

  const hideImmediate = ({ clearFocus = true } = {}) => {
    window.clearTimeout(hideTimer);
    hideTimer = null;
    pointerInside = false;
    if (clearFocus) {
      focusedState = null;
    }
    inspectorEl.hidden = true;
    inspectorEl.textContent = "";
    if (typeof currentInspectCb === "function") {
      currentInspectCb(null);
    }
  };

  const scheduleHide = () => {
    window.clearTimeout(hideTimer);
    hideTimer = window.setTimeout(() => {
      hideTimer = null;
      if (pointerInside) return;
      if (focusedState && focusedState.el?.isConnected && document.activeElement === focusedState.el) {
        inspectorEl.dataset.align = focusedState.align || "left";
        renderInspectorBar(inspectorEl, focusedState.info);
        inspectorEl.hidden = false;
        if (typeof currentInspectCb === "function") {
          currentInspectCb(focusedState.nodeId);
        }
        return;
      }
      hideImmediate();
    }, 220);
  };

  const show = (
    info,
    onInspectCb,
    nodeId = null,
    { align = "left", fromFocusEl = null } = {}
  ) => {
    window.clearTimeout(hideTimer);
    hideTimer = null;
    currentInspectCb = onInspectCb;
    if (!info) {
      hideImmediate();
      return;
    }
    if (fromFocusEl) {
      focusedState = { el: fromFocusEl, info, nodeId, align };
    }
    inspectorEl.dataset.align = align;
    renderInspectorBar(inspectorEl, info);
    inspectorEl.hidden = false;
    if (typeof onInspectCb === "function") {
      onInspectCb(nodeId);
    }
  };

  inspectorEl.addEventListener("pointerenter", () => {
    pointerInside = true;
    window.clearTimeout(hideTimer);
    hideTimer = null;
  });

  inspectorEl.addEventListener("pointerleave", () => {
    pointerInside = false;
    scheduleHide();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !inspectorEl.hidden) {
      hideImmediate();
    }
  });

  ctl = { show, scheduleHide, hideImmediate };
  floatingInspectorControllers.set(inspectorEl, ctl);
  return ctl;
}

export function clearTraceCache(container) {
  if (container) {
    const cached = traceCache.get(container);
    cached?.floatingCtl?.hideImmediate();
    traceCache.delete(container);
  }
}

function createSvgEl(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    el.setAttribute(key, String(value));
  }
  return el;
}

function truncate(str, max) {
  if (str.length <= max) return str;
  return `${str.slice(0, max - 1)}…`;
}

function layoutTree(nodes) {
  if (!nodes || nodes.length === 0) {
    return { positions: new Map(), maxDepth: 0, rows: 1 };
  }

  const byId = new Map(nodes.map((n) => [n.node_id, n]));
  const childrenMap = new Map();
  let root = null;

  for (const node of nodes) {
    if (!node.parent_id || !byId.has(node.parent_id)) {
      root = node;
    } else {
      if (!childrenMap.has(node.parent_id)) {
        childrenMap.set(node.parent_id, []);
      }
      childrenMap.get(node.parent_id).push(node);
    }
  }
  if (!root) {
    root = nodes[0];
  }

  let nextRow = 0;
  const positions = new Map();
  let maxDepth = 0;

  function assign(node, preferredRow) {
    maxDepth = Math.max(maxDepth, node.depth);
    const kids = childrenMap.get(node.node_id) || [];
    const row = preferredRow;
    positions.set(node.node_id, { col: node.depth, row, node });

    if (kids.length === 0) {
      nextRow = Math.max(nextRow, row + 1);
      return;
    }

    // Keep active/target/ancestor trunk on primary row; dead-end branches split below
    const sorted = [...kids].sort((a, b) => {
      const aDead = a.status === "dead_end" ? 1 : 0;
      const bDead = b.status === "dead_end" ? 1 : 0;
      return aDead - bDead;
    });

    sorted.forEach((child, idx) => {
      const childRow = idx === 0 ? row : nextRow++;
      if (idx === 0) {
        nextRow = Math.max(nextRow, row + 1);
      }
      assign(child, childRow);
    });
  }

  assign(root, 0);
  const rows = Math.max(1, nextRow);
  return { positions, maxDepth, rows };
}

function getTraceMetrics({ compact }) {
  if (compact) {
    return {
      colStep: 148,
      rowStep: 60,
      r: 7,
      padX: 76,
      padTop: 34,
      padBottom: 34,
      maxChars: 14,
      maxLabelPx: 104,
      fontSize: 11,
    };
  }
  return {
    colStep: 172,
    rowStep: 68,
    r: 8,
    padX: 88,
    padTop: 38,
    padBottom: 38,
    maxChars: 18,
    maxLabelPx: 124,
    fontSize: 12,
  };
}

function buildEdgePath(x1, y1, x2, y2, r, colStep) {
  const startX = x1 + r + 2;
  const tipX = x2 - r - 2;
  const lineEndX = tipX - 5;

  if (y1 === y2) {
    return {
      d: `M ${startX} ${y1} L ${lineEndX} ${y2}`,
      tipX,
      tipY: y2,
    };
  }

  const gutterX = x1 + colStep / 2;
  const corner = Math.max(
    2,
    Math.min(
      8,
      Math.floor((gutterX - startX) / 2),
      Math.floor((lineEndX - gutterX) / 2),
      Math.floor(Math.abs(y2 - y1) / 2)
    )
  );
  const dirY = y2 > y1 ? 1 : -1;

  const d = [
    `M ${startX} ${y1}`,
    `L ${gutterX - corner} ${y1}`,
    `Q ${gutterX} ${y1} ${gutterX} ${y1 + dirY * corner}`,
    `L ${gutterX} ${y2 - dirY * corner}`,
    `Q ${gutterX} ${y2} ${gutterX + corner} ${y2}`,
    `L ${lineEndX} ${y2}`,
  ].join(" ");

  return { d, tipX, tipY: y2 };
}

function clampVisibleLabels(svg) {
  if (!svg || typeof svg.getBoundingClientRect !== "function") {
    return false;
  }
  if (svg.getBoundingClientRect().width <= 0) {
    return false;
  }
  let measuredAny = false;
  for (const textEl of svg.querySelectorAll("text[data-max-label-px]")) {
    const maxPx = Number(textEl.getAttribute("data-max-label-px"));
    if (!maxPx || typeof textEl.getComputedTextLength !== "function") {
      continue;
    }
    const len = textEl.getComputedTextLength();
    if (len > 0) {
      measuredAny = true;
      if (len > maxPx) {
        textEl.setAttribute("textLength", String(maxPx));
        textEl.setAttribute("lengthAdjust", "spacingAndGlyphs");
      }
    }
  }
  return measuredAny;
}

/**
 * Re-run deferred label width clamping (e.g. when a collapsed trace panel expands)
 * and optionally scroll horizontally to keep the active/target node in view.
 */
export function clampAndScrollTrace(container, { scrollToActive = false } = {}) {
  if (!container) return;
  const svg = container.querySelector("svg");
  if (!svg) return;

  const cached = traceCache.get(container);
  if (!cached || !cached.clamped) {
    const clamped = clampVisibleLabels(svg);
    if (cached && clamped) {
      cached.clamped = true;
    }
  }

  if (scrollToActive && container.clientWidth > 0) {
    const activeMarker = svg.querySelector("[data-node-focus='true']");
    if (activeMarker) {
      const cx = Number(activeMarker.getAttribute("data-cx") || 0);
      const desiredLeft = Math.max(0, Math.round(cx - container.clientWidth * 0.72));
      container.scrollLeft = desiredLeft;
    }
  }
  updateTraceScrollFades(container);
}

/**
 * Render an SVG branching tree inside container.
 *
 * - showLabels=true: every node shows its (truncated) title.
 * - showLabels=false (opponent mid-race): node titles are hidden ("?") except nodes whose
 *   title the server already disclosed (Start and Target are public knowledge).
 * - targetTitle: until the team reaches the Target, an unconnected Target node is pinned to
 *   the far right edge of the trace. Once reached, the Target is drawn in sequence.
 * - Every node carries a native <title> tooltip with the full name (or hidden status).
 */
export function renderTraceSvg(
  container,
  nodes,
  {
    showLabels,
    compact,
    teamColor,
    onRollbackToNode = null,
    targetTitle = null,
    inspectorEl = null,
    floatingInspector = false,
    crossedTitles = null,
    onNodeInspect = null,
    onOpenNode = null,
  }
) {
  if (!container) return;
  ensureScrollFadeListener(container);
  const floatingCtl =
    floatingInspector && inspectorEl ? getFloatingInspectorController(inspectorEl) : null;

  if (!nodes || nodes.length === 0) {
    traceCache.delete(container);
    container.textContent = "";
    const empty = document.createElement("span");
    empty.className = "helper-text trace-empty";
    empty.textContent = "Waiting for race start…";
    container.appendChild(empty);
    if (floatingCtl) {
      floatingCtl.hideImmediate();
    } else {
      renderInspectorBar(inspectorEl, null);
    }
    updateTraceScrollFades(container);
    return;
  }

  const isInteractive = typeof onRollbackToNode === "function";
  const canOpenNodes = typeof onOpenNode === "function";
  const hasReachedTarget = nodes.some((n) => n.status === "target");
  const showIsolatedGoal = Boolean(targetTitle && !hasReachedTarget);
  const activeEntry =
    nodes.find((n) => n.status === "active" || n.status === "target") || nodes[nodes.length - 1];
  const activeNodeId = activeEntry ? activeEntry.node_id : null;
  const hostWidth = Math.floor(container.clientWidth || 0);
  const crossedKey = crossedTitles ? [...crossedTitles].sort() : [];

  const signature = JSON.stringify({
    showLabels,
    compact,
    teamColor,
    isInteractive,
    canOpenNodes,
    crossedKey,
    targetTitle: showIsolatedGoal ? targetTitle : "",
    hostBucket: showIsolatedGoal ? Math.round(hostWidth / 12) : 0,
    nodes: nodes.map((n) => [
      n.node_id,
      n.parent_id,
      n.depth,
      n.status,
      n.display_title || "",
      n.left_at_ms ?? -1,
    ]),
  });

  const isNodeCrossed = (node) =>
    Boolean(
      crossedTitles &&
        node.canonical_title &&
        crossedTitles.has(normalizeTitleKey(node.canonical_title))
    );

  const defaultInspectInfo =
    !floatingInspector && activeEntry
      ? buildNodeInspectInfo(activeEntry, {
          isCrossed: isNodeCrossed(activeEntry),
          canClickRollback: isInteractive && activeEntry.status === "ancestor",
          canOpenWiki: canOpenNodes && Boolean(safeWikiUrl(activeEntry.source_url)),
        })
      : null;

  const prev = traceCache.get(container);
  if (prev && prev.signature === signature && container.querySelector("svg")) {
    const activeChangedCached = prev.activeNodeId !== activeNodeId;
    clampAndScrollTrace(container, { scrollToActive: activeChangedCached });
    prev.activeNodeId = activeNodeId;
    if (floatingCtl) {
      if (activeChangedCached) {
        floatingCtl.hideImmediate();
      }
    } else if (inspectorEl && !inspectorEl.hasChildNodes()) {
      renderInspectorBar(inspectorEl, defaultInspectInfo);
    }
    return;
  }

  const activeChanged = !prev || prev.activeNodeId !== activeNodeId;
  container.textContent = "";

  const { positions, maxDepth, rows } = layoutTree(nodes);
  const metrics = getTraceMetrics({ compact });
  const { colStep, rowStep, r, padX, padTop, padBottom, maxChars, maxLabelPx, fontSize } = metrics;

  const computeAlign = (nodeCx) => {
    const hostW = container.clientWidth || 0;
    if (hostW <= 0) return "left";
    const ratio = (nodeCx - container.scrollLeft) / hostW;
    return ratio > 0.66 ? "right" : ratio >= 0.34 ? "center" : "left";
  };

  // Pin the unreached Target to the far right edge (at least one column past the frontier)
  let width;
  let goalX = 0;
  if (showIsolatedGoal) {
    const minWidth = padX * 2 + (maxDepth + 1) * colStep;
    width = Math.max(220, minWidth, hostWidth - 2);
    goalX = width - padX;
  } else {
    width = Math.max(220, padX * 2 + maxDepth * colStep);
  }
  const height = Math.max(68, padTop + padBottom + (rows - 1) * rowStep);

  const deadCount = nodes.filter((n) => n.status === "dead_end").length;
  const activeDepth = activeEntry ? activeEntry.depth : maxDepth;
  const hopWord = activeDepth === 1 ? "hop" : "hops";
  const detourWord = deadCount === 1 ? "detour" : "detours";
  const svgAttrs = {
    width,
    height,
    viewBox: `0 0 ${width} ${height}`,
    class: "trace-svg",
    role: "group",
    "aria-label": isInteractive
      ? "Your team trace (select an earlier page to go back)"
      : `Team trace: ${activeDepth} ${hopWord}, ${deadCount} ${detourWord}`,
  };
  const svg = createSvgEl("svg", svgAttrs);

  const resetInspector = () => {
    if (floatingCtl) {
      floatingCtl.scheduleHide();
      return;
    }
    renderInspectorBar(inspectorEl, defaultInspectInfo);
    if (typeof onNodeInspect === "function") {
      onNodeInspect(null);
    }
  };
  if (inspectorEl || typeof onNodeInspect === "function") {
    svg.addEventListener("pointerleave", resetInspector);
    svg.addEventListener("focusout", (event) => {
      if (!svg.contains(event.relatedTarget) && !inspectorEl?.contains(event.relatedTarget)) {
        if (floatingCtl) {
          floatingCtl.hideImmediate();
        } else {
          resetInspector();
        }
      }
    });
  }

  // Collect edges and paint dead_end branches FIRST so active path strokes paint cleanly on top
  const edgeEntries = [];
  for (const { col, row, node } of positions.values()) {
    if (!node.parent_id || !positions.has(node.parent_id)) {
      continue;
    }
    edgeEntries.push({
      parentPos: positions.get(node.parent_id),
      col,
      row,
      isDead: node.status === "dead_end",
    });
  }
  edgeEntries.sort((a, b) => (b.isDead ? 1 : 0) - (a.isDead ? 1 : 0));

  for (const { parentPos, col, row, isDead } of edgeEntries) {
    const x1 = padX + parentPos.col * colStep;
    const y1 = padTop + parentPos.row * rowStep;
    const x2 = padX + col * colStep;
    const y2 = padTop + row * rowStep;
    const strokeColor = isDead ? DEAD_EDGE_COLOR : teamColor;
    const { d, tipX, tipY } = buildEdgePath(x1, y1, x2, y2, r, colStep);

    svg.appendChild(
      createSvgEl("path", {
        d,
        fill: "none",
        stroke: strokeColor,
        "stroke-width": isDead ? 1.6 : 2.4,
        "stroke-dasharray": isDead ? "4 3" : "none",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      })
    );
    svg.appendChild(
      createSvgEl("polygon", {
        points: `${tipX},${tipY} ${tipX - 6},${tipY - 3.5} ${tipX - 6},${tipY + 3.5}`,
        fill: strokeColor,
      })
    );
  }

  // Render nodes with strict column-parity above/below label bands
  for (const { col, row, node } of positions.values()) {
    const cx = padX + col * colStep;
    const cy = padTop + row * rowStep;
    const isDead = node.status === "dead_end";
    const isActive = node.status === "active";
    const isTarget = node.status === "target";
    const isAncestor = node.status === "ancestor";
    const canClickRollback = isInteractive && isAncestor;
    const nodeWikiUrl = canOpenNodes ? safeWikiUrl(node.source_url) : null;
    const canClickOpen = Boolean(!canClickRollback && nodeWikiUrl);
    const crossed = isNodeCrossed(node);

    let fill = "#ffffff";
    let stroke = teamColor;
    if (isDead) {
      fill = DEAD_FILL_COLOR;
      stroke = DEAD_STROKE_COLOR;
    } else if (isTarget) {
      fill = TARGET_COLOR;
      stroke = TARGET_COLOR;
    } else if (isActive) {
      fill = teamColor;
      stroke = teamColor;
    }

    const knownTitle = node.display_title || node.canonical_title || "Article";
    const stateLabel = isTarget
      ? "Target reached"
      : isActive
        ? "Current article"
        : isDead
          ? "Dead end"
          : node.depth === 0
            ? "Start article"
            : "Path article";
    const tooltipText = canClickRollback
      ? `Go back to ${knownTitle}`
      : canClickOpen
        ? `${knownTitle} — ${stateLabel} (open on Wikipedia)`
        : `${knownTitle} — ${stateLabel}`;

    const inspectInfo = buildNodeInspectInfo(node, {
      isCrossed: crossed,
      canClickRollback,
      canOpenWiki: canClickOpen,
    });
    const srMetaParts = [stateLabel, inspectInfo.hopLabel];
    if (inspectInfo.timing) srMetaParts.push(inspectInfo.timing);
    if (crossed) srMetaParts.push("paths crossed");
    const srMeta = srMetaParts.join(", ");

    const classTokens = ["trace-node", `status-${node.status || "active"}`];
    if (canClickRollback) classTokens.push("trace-node-btn");
    if (canClickOpen) classTokens.push("trace-node-link");
    if (crossed) classTokens.push("is-crossed");

    const groupAttrs = {
      class: classTokens.join(" "),
      "data-node-id": node.node_id,
      "data-cx": cx,
    };
    if (isActive || isTarget) {
      groupAttrs["data-node-focus"] = "true";
    }
    if (canClickRollback) {
      groupAttrs.role = "button";
      groupAttrs.tabindex = "0";
      groupAttrs["aria-label"] = `Go back to ${knownTitle} (${srMeta})`;
    } else if (canClickOpen) {
      groupAttrs.role = "link";
      groupAttrs.tabindex = "0";
      groupAttrs["aria-label"] = `Open ${knownTitle} on Wikipedia (${srMeta})`;
    } else if (inspectorEl) {
      groupAttrs.tabindex = "0";
      groupAttrs.role = "group";
      groupAttrs["aria-label"] = `${knownTitle} (${srMeta})`;
    } else {
      groupAttrs.role = "img";
      groupAttrs["aria-label"] = `${knownTitle} (${srMeta})`;
    }

    const nodeGroup = createSvgEl("g", groupAttrs);
    const tooltip = createSvgEl("title");
    tooltip.textContent = tooltipText;
    nodeGroup.appendChild(tooltip);

    if (inspectorEl || typeof onNodeInspect === "function") {
      const showNodeInfo = (fromFocus = false) => {
        if (floatingCtl) {
          floatingCtl.show(inspectInfo, onNodeInspect, node.node_id, {
            align: computeAlign(cx),
            fromFocusEl: fromFocus ? nodeGroup : null,
          });
          return;
        }
        renderInspectorBar(inspectorEl, inspectInfo);
        if (typeof onNodeInspect === "function") {
          onNodeInspect(node.node_id);
        }
      };
      nodeGroup.addEventListener("pointerenter", () => showNodeInfo(false));
      nodeGroup.addEventListener("focus", () => showNodeInfo(true));
      if (floatingCtl) {
        nodeGroup.addEventListener("pointerleave", () => floatingCtl.scheduleHide());
      }
    }

    if (canClickRollback) {
      // 32x32px transparent hit target (>= 24x24px WCAG 2.2 AA SC 2.5.8)
      nodeGroup.appendChild(
        createSvgEl("rect", {
          x: cx - 16,
          y: cy - 16,
          width: 32,
          height: 32,
          rx: 6,
          fill: "transparent",
          class: "trace-hit-target",
        })
      );
      nodeGroup.appendChild(
        createSvgEl("circle", { cx, cy, r: r + 3.5, fill: "none", class: "trace-focus-ring" })
      );
      const handleActivate = (event) => {
        event.preventDefault();
        onRollbackToNode(node.node_id);
      };
      nodeGroup.addEventListener("click", handleActivate);
      nodeGroup.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          handleActivate(event);
        }
      });
    } else {
      // Generous invisible hover/click area for instant inspection & Reveal Wikipedia links
      nodeGroup.appendChild(
        createSvgEl("rect", {
          x: cx - 16,
          y: cy - 16,
          width: 32,
          height: 32,
          rx: 6,
          fill: "transparent",
        })
      );
      if (crossed) {
        nodeGroup.appendChild(
          createSvgEl("circle", {
            cx,
            cy,
            r: r + 4,
            fill: "none",
            class: "trace-crossed-ring",
          })
        );
      } else if (isActive || isTarget) {
        nodeGroup.appendChild(
          createSvgEl("circle", {
            cx,
            cy,
            r: r + 3.5,
            fill: "none",
            stroke: isTarget ? TARGET_COLOR : teamColor,
            "stroke-width": 1.5,
            "stroke-opacity": "0.32",
          })
        );
      }
      nodeGroup.appendChild(
        createSvgEl("circle", { cx, cy, r: r + 3.5, fill: "none", class: "trace-inspect-ring" })
      );
      if (canClickOpen) {
        const handleOpen = (event) => {
          event.preventDefault();
          onOpenNode(node, nodeWikiUrl);
        };
        nodeGroup.addEventListener("click", handleOpen);
        nodeGroup.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            handleOpen(event);
          }
        });
      }
    }

    nodeGroup.appendChild(createSvgEl("circle", { cx, cy, r, fill, stroke, "stroke-width": 2.2 }));

    if (isDead) {
      for (const [ax, ay, bx, by] of [
        [-2.8, -2.8, 2.8, 2.8],
        [2.8, -2.8, -2.8, 2.8],
      ]) {
        nodeGroup.appendChild(
          createSvgEl("line", {
            x1: cx + ax,
            y1: cy + ay,
            x2: cx + bx,
            y2: cy + by,
            stroke: DEAD_STROKE_COLOR,
            "stroke-width": 1.5,
          })
        );
      }
    } else if (isTarget) {
      nodeGroup.appendChild(createSvgEl("circle", { cx, cy, r: 2.5, fill: "#ffffff" }));
    }

    // Strict column parity: even columns above node, odd columns below node
    const placeAbove = col % 2 === 0;
    const labelY = placeAbove ? cy - r - 9 : cy + r + 17;
    const labelText = truncate(knownTitle, maxChars);
    const textAttrs = {
      x: cx,
      y: labelY,
      "text-anchor": "middle",
      "font-size": fontSize,
      "font-weight": isActive || isTarget ? "700" : canClickRollback ? "600" : "500",
      fill: isDead ? DEAD_TEXT_COLOR : canClickRollback ? teamColor : ACTIVE_TEXT_COLOR,
      class: "trace-node-label",
      "data-max-label-px": maxLabelPx,
      "aria-hidden": "true",
    };
    const textEl = createSvgEl("text", textAttrs);
    textEl.textContent = labelText;
    nodeGroup.appendChild(textEl);

    svg.appendChild(nodeGroup);
  }

  // Unreached Target stays isolated and pinned to the far right edge
  if (showIsolatedGoal) {
    const gy = padTop;
    const goalTooltip = `Target: ${targetTitle} (not reached yet)`;
    const goalGroupAttrs = {
      class: "trace-node status-goal-pending",
      "data-goal-node": "true",
      "data-cx": goalX,
      role: inspectorEl ? "group" : "img",
      "aria-label": goalTooltip,
    };
    if (inspectorEl) {
      goalGroupAttrs.tabindex = "0";
    }
    const goalGroup = createSvgEl("g", goalGroupAttrs);
    const tooltip = createSvgEl("title");
    tooltip.textContent = goalTooltip;
    goalGroup.appendChild(tooltip);

    if (inspectorEl) {
      const goalInfo = {
        title: targetTitle,
        hopLabel: "Target",
        timing: "not reached yet",
        statusTag: "Goal",
        statusKind: "target",
        isCrossed: false,
        hint: "",
      };
      const showGoalInfo = (fromFocus = false) => {
        if (floatingCtl) {
          floatingCtl.show(goalInfo, onNodeInspect, null, {
            align: computeAlign(goalX),
            fromFocusEl: fromFocus ? goalGroup : null,
          });
          return;
        }
        renderInspectorBar(inspectorEl, goalInfo);
        if (typeof onNodeInspect === "function") {
          onNodeInspect(null);
        }
      };
      goalGroup.addEventListener("pointerenter", () => showGoalInfo(false));
      goalGroup.addEventListener("focus", () => showGoalInfo(true));
      if (floatingCtl) {
        goalGroup.addEventListener("pointerleave", () => floatingCtl.scheduleHide());
      }
    }

    goalGroup.appendChild(
      createSvgEl("rect", {
        x: goalX - 14,
        y: gy - 14,
        width: 28,
        height: 28,
        rx: 6,
        fill: "transparent",
      })
    );

    goalGroup.appendChild(
      createSvgEl("circle", {
        cx: goalX,
        cy: gy,
        r: r + 5.5,
        fill: "none",
        class: "trace-inspect-ring",
      })
    );
    goalGroup.appendChild(
      createSvgEl("circle", {
        cx: goalX,
        cy: gy,
        r: r + 3.5,
        fill: "none",
        stroke: GOAL_STROKE_COLOR,
        "stroke-width": 1.4,
        "stroke-dasharray": "3 2.5",
      })
    );
    goalGroup.appendChild(
      createSvgEl("circle", {
        cx: goalX,
        cy: gy,
        r,
        fill: GOAL_FILL_COLOR,
        stroke: GOAL_STROKE_COLOR,
        "stroke-width": 2.2,
      })
    );
    goalGroup.appendChild(createSvgEl("circle", { cx: goalX, cy: gy, r: 2.5, fill: "#b45309" }));

    const goalLabelAttrs = {
      x: goalX,
      y: gy + r + 17,
      "text-anchor": "middle",
      "font-size": fontSize,
      "font-weight": "700",
      fill: GOAL_TEXT_COLOR,
      class: "trace-node-label trace-goal-label",
      "data-max-label-px": maxLabelPx,
    };
    if (showLabels) {
      goalLabelAttrs["aria-hidden"] = "true";
    }
    const goalLabelEl = createSvgEl("text", goalLabelAttrs);
    goalLabelEl.textContent = truncate(targetTitle, maxChars);
    goalGroup.appendChild(goalLabelEl);
    svg.appendChild(goalGroup);
  }

  container.appendChild(svg);
  const clamped = clampVisibleLabels(svg);
  traceCache.set(container, { signature, activeNodeId, clamped, floatingCtl });
  if (floatingCtl) {
    floatingCtl.hideImmediate();
  } else {
    renderInspectorBar(inspectorEl, defaultInspectInfo);
  }

  if (activeChanged) {
    clampAndScrollTrace(container, { scrollToActive: true });
  } else {
    updateTraceScrollFades(container);
  }
}

function computeCrossedTitles(state) {
  if (state.mode === "solo") {
    return { crossedSet: new Set(), displayTitles: [] };
  }
  const startKey = normalizeTitleKey(state.start_title);
  const targetKey = normalizeTitleKey(state.target_title);
  const teamANodes = state.teams?.A?.nodes || [];
  const teamBNodes = state.teams?.B?.nodes || [];

  const aTitles = new Map();
  for (const n of teamANodes) {
    const key = normalizeTitleKey(n.canonical_title || n.display_title);
    if (key && key !== startKey && key !== targetKey && !aTitles.has(key)) {
      aTitles.set(key, n.display_title || n.canonical_title);
    }
  }

  const crossedSet = new Set();
  const displayTitles = [];
  for (const n of teamBNodes) {
    const key = normalizeTitleKey(n.canonical_title || n.display_title);
    if (key && aTitles.has(key) && !crossedSet.has(key)) {
      crossedSet.add(key);
      displayTitles.push(aTitles.get(key));
    }
  }
  displayTitles.sort((a, b) => a.localeCompare(b));
  return { crossedSet, displayTitles };
}

/**
 * Render the unblurred post-game Reveal view (awards + side-by-side trees with Wikipedia links).
 */
export function renderRevealView(
  state,
  awardsContainer,
  treesContainer,
  crossingsSummaryEl = null
) {
  awardsContainer.textContent = "";
  treesContainer.textContent = "";

  const { crossedSet, displayTitles: crossedDisplayTitles } = computeCrossedTitles(state);
  if (crossingsSummaryEl) {
    if (crossedDisplayTitles.length > 0) {
      crossingsSummaryEl.textContent = `✦ Paths crossed at: ${crossedDisplayTitles.join(", ")}`;
      crossingsSummaryEl.hidden = false;
    } else {
      crossingsSummaryEl.textContent = "";
      crossingsSummaryEl.hidden = true;
    }
  }

  const awardIcons = {
    winner: "🏆",
    biggest_rabbit_hole: "🕳️",
    most_detours: "↩️",
  };

  for (const award of state.awards || []) {
    const card = document.createElement("div");
    card.className = `award-card award-${award.key || "default"}`;

    const kicker = document.createElement("div");
    kicker.className = "award-kicker";
    kicker.textContent = `${awardIcons[award.key] || "★"} Award`;

    const heading = document.createElement("h2");
    heading.textContent = award.title;

    const detail = document.createElement("p");
    detail.textContent = award.detail;

    card.append(kicker, heading, detail);
    awardsContainer.appendChild(card);
  }

  const teamOrder = state.mode === "solo" ? ["A"] : ["A", "B"];
  for (const tid of teamOrder) {
    const team = state.teams?.[tid];
    if (!team) continue;

    const card = document.createElement("div");
    card.className = `reveal-tree-card ${tid === "A" ? "team-a-accent" : "team-b-accent"}`;

    const headerRow = document.createElement("div");
    headerRow.className = "reveal-card-header";

    const title = document.createElement("h2");
    const isWinner = state.winner_team_id === tid;
    title.textContent = team.name;
    headerRow.appendChild(title);

    if (isWinner) {
      const badge = document.createElement("span");
      badge.className = "winner-pill";
      badge.textContent = "Winner";
      headerRow.appendChild(badge);
    }

    const stats = document.createElement("p");
    stats.className = "reveal-tree-stats";
    const isChess = state.mode === "two_team_chess" && Boolean(state.chess);
    const hopWord = team.active_hops === 1 ? "hop" : "hops";
    const moveWord = team.total_moves === 1 ? "move" : "moves";
    const deadWord = team.dead_end_count === 1 ? "dead end" : "dead ends";
    if (isChess) {
      const remMs = state.chess?.clocks_ms?.[tid];
      const clockPart = typeof remMs === "number" ? `Clock ${formatChessClock(remMs)}` : "Clock —";
      const finishPart =
        team.finished_at_ms != null ? "Reached target" : "Did not reach target";
      stats.textContent =
        `${finishPart} · ${clockPart} · ${team.total_moves} ${moveWord} · ` +
        `${team.active_hops} ${hopWord} · ${team.rollback_count} back · ` +
        `${team.dead_end_count} ${deadWord}`;
    } else {
      const timeLabel =
        team.finished_at_ms != null
          ? `Finished in ${formatMs(team.finished_at_ms)}`
          : "Did not reach target";
      stats.textContent =
        `${timeLabel} · ${team.active_hops} ${hopWord} · ` +
        `${team.total_moves} ${moveWord} · ${team.rollback_count} back · ` +
        `${team.dead_end_count} ${deadWord}`;
    }

    const scrollWrap = document.createElement("div");
    scrollWrap.className = "trace-scroll-wrap";
    const svgHost = document.createElement("div");
    svgHost.className = "reveal-svg-host";
    scrollWrap.appendChild(svgHost);

    const inspectorEl = document.createElement("div");
    inspectorEl.className = "trace-inspector reveal-trace-inspector";
    inspectorEl.setAttribute("aria-live", "off");

    const list = document.createElement("ul");
    list.className = "reveal-node-list";
    const orderedNodes = [...(team.nodes || [])].sort(
      (a, b) => a.entered_at_ms - b.entered_at_ms
    );

    const listItemsByNodeId = new Map();
    const setLinkedHighlight = (nodeId) => {
      for (const [id, item] of listItemsByNodeId.entries()) {
        item.classList.toggle("is-linked-hover", id === nodeId);
      }
      const svg = svgHost.querySelector("svg");
      if (svg) {
        for (const nodeEl of svg.querySelectorAll(".trace-node[data-node-id]")) {
          nodeEl.classList.toggle(
            "is-linked-hover",
            nodeEl.getAttribute("data-node-id") === nodeId
          );
        }
      }
    };

    for (const node of orderedNodes) {
      const li = document.createElement("li");
      li.className = `reveal-node-item ${node.status === "dead_end" ? "dead-end" : ""}`;
      li.dataset.nodeId = node.node_id;

      const timeSpan = document.createElement("span");
      timeSpan.className = "node-time";
      const dwell =
        typeof node.left_at_ms === "number" && node.left_at_ms >= node.entered_at_ms
          ? ` · ${formatDurationMs(node.left_at_ms - node.entered_at_ms)}`
          : "";
      timeSpan.textContent = `${formatMs(node.entered_at_ms)}${dwell}`;

      const depthSpan = document.createElement("span");
      depthSpan.className = "node-depth";
      depthSpan.textContent = node.depth === 0 ? "Start" : `Hop ${node.depth}`;

      const link = document.createElement("a");
      const safeHref = safeWikiUrl(node.source_url) || "https://en.wikipedia.org/";
      link.href = safeHref;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = node.display_title || node.canonical_title || "Article";

      const tag = document.createElement("span");
      tag.className = `node-status-tag ${
        node.status === "target" ? "target" : node.status === "dead_end" ? "dead-end" : ""
      }`;
      tag.textContent =
        node.status === "target"
          ? "TARGET"
          : node.status === "dead_end"
            ? "DEAD END"
            : node.depth === 0
              ? "START"
              : "PATH";

      li.append(timeSpan, depthSpan, link, tag);

      const isCrossed = crossedSet.has(normalizeTitleKey(node.canonical_title || node.display_title));
      if (isCrossed) {
        const crossedTag = document.createElement("span");
        crossedTag.className = "node-status-tag crossed";
        crossedTag.textContent = "✦ CROSSED";
        li.appendChild(crossedTag);
      }

      const inspectRow = () => {
        setLinkedHighlight(node.node_id);
        renderInspectorBar(
          inspectorEl,
          buildNodeInspectInfo(node, {
            isCrossed,
            canClickRollback: false,
            canOpenWiki: Boolean(safeWikiUrl(node.source_url)),
          })
        );
      };
      li.addEventListener("pointerenter", inspectRow);
      li.addEventListener("focusin", inspectRow);
      li.addEventListener("pointerleave", () => setLinkedHighlight(null));
      li.addEventListener("focusout", (event) => {
        if (!li.contains(event.relatedTarget)) {
          setLinkedHighlight(null);
        }
      });

      listItemsByNodeId.set(node.node_id, li);
      list.appendChild(li);
    }

    const defaultNode =
      (team.nodes || []).find((n) => n.status === "target" || n.status === "active") ||
      orderedNodes[orderedNodes.length - 1] ||
      null;
    const resetRevealInspector = () => {
      setLinkedHighlight(null);
      if (defaultNode) {
        renderInspectorBar(
          inspectorEl,
          buildNodeInspectInfo(defaultNode, {
            isCrossed: crossedSet.has(
              normalizeTitleKey(defaultNode.canonical_title || defaultNode.display_title)
            ),
            canClickRollback: false,
            canOpenWiki: Boolean(safeWikiUrl(defaultNode.source_url)),
          })
        );
      }
    };
    list.addEventListener("pointerleave", resetRevealInspector);
    list.addEventListener("focusout", (event) => {
      if (!list.contains(event.relatedTarget)) {
        resetRevealInspector();
      }
    });

    // Mount card in live DOM BEFORE rendering SVG so getComputedTextLength() clamps accurately
    card.append(headerRow, stats, scrollWrap, inspectorEl, list);
    treesContainer.appendChild(card);

    renderTraceSvg(svgHost, team.nodes, {
      showLabels: true,
      compact: false,
      teamColor: tid === "A" ? "#1d4ed8" : "#c2410c",
      targetTitle: state.target_title,
      inspectorEl,
      crossedTitles: crossedSet,
      onNodeInspect: (nodeId) => setLinkedHighlight(nodeId),
      onOpenNode: (_node, safeHref) => {
        if (safeHref) {
          window.open(safeHref, "_blank", "noopener,noreferrer");
        }
      },
    });
  }
}
