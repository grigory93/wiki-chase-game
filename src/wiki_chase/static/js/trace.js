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

export function formatMs(ms) {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function clearTraceCache(container) {
  if (container) {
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

function getTraceMetrics({ showLabels, compact }) {
  if (!showLabels) {
    // Wide enough to read the publicly known Start / Target titles
    return {
      colStep: 104,
      rowStep: 56,
      r: 6.5,
      padX: 54,
      padTop: 30,
      padBottom: 34,
      maxChars: 14,
      maxLabelPx: 92,
      fontSize: 10.5,
    };
  }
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
  { showLabels, compact, teamColor, onRollbackToNode = null, targetTitle = null }
) {
  if (!container) return;

  if (!nodes || nodes.length === 0) {
    traceCache.delete(container);
    container.textContent = "";
    const empty = document.createElement("span");
    empty.className = "helper-text trace-empty";
    empty.textContent = "Waiting for race start…";
    container.appendChild(empty);
    return;
  }

  const isInteractive = typeof onRollbackToNode === "function";
  const hasReachedTarget = nodes.some((n) => n.status === "target");
  const showIsolatedGoal = Boolean(targetTitle && !hasReachedTarget);
  const activeEntry =
    nodes.find((n) => n.status === "active" || n.status === "target") || nodes[nodes.length - 1];
  const activeNodeId = activeEntry ? activeEntry.node_id : null;
  const hostWidth = Math.floor(container.clientWidth || 0);

  const signature = JSON.stringify({
    showLabels,
    compact,
    teamColor,
    isInteractive,
    targetTitle: showIsolatedGoal ? targetTitle : "",
    hostBucket: showIsolatedGoal ? Math.round(hostWidth / 12) : 0,
    nodes: nodes.map((n) => [n.node_id, n.parent_id, n.depth, n.status, n.display_title || ""]),
  });

  const prev = traceCache.get(container);
  if (prev && prev.signature === signature && container.querySelector("svg")) {
    clampAndScrollTrace(container, { scrollToActive: prev.activeNodeId !== activeNodeId });
    prev.activeNodeId = activeNodeId;
    return;
  }

  const activeChanged = !prev || prev.activeNodeId !== activeNodeId;
  container.textContent = "";

  const { positions, maxDepth, rows } = layoutTree(nodes);
  const metrics = getTraceMetrics({ showLabels, compact });
  const { colStep, rowStep, r, padX, padTop, padBottom, maxChars, maxLabelPx, fontSize } = metrics;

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

  const svgAttrs = {
    width,
    height,
    viewBox: `0 0 ${width} ${height}`,
    class: "trace-svg",
  };
  const deadCount = nodes.filter((n) => n.status === "dead_end").length;
  const activeDepth = activeEntry ? activeEntry.depth : maxDepth;
  const hopWord = activeDepth === 1 ? "hop" : "hops";
  const detourWord = deadCount === 1 ? "detour" : "detours";
  if (showLabels) {
    svgAttrs.role = "group";
    svgAttrs["aria-label"] = isInteractive
      ? "Your team branching trace (select an earlier article to roll back)"
      : `Branching Wikipedia trace: ${activeDepth} active ${hopWord}, ${deadCount} ${detourWord}`;
  } else {
    svgAttrs.role = "img";
    svgAttrs["aria-label"] =
      `Opponent trace (intermediate titles hidden): ${activeDepth} active ${hopWord}, ` +
      `${deadCount} ${detourWord}` +
      (targetTitle ? `, target ${targetTitle}` : "");
  }
  const svg = createSvgEl("svg", svgAttrs);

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

    const knownTitle = node.display_title || node.canonical_title || "";
    const stateLabel = isTarget
      ? "Target reached"
      : isActive
        ? "Current article"
        : isDead
          ? "Rolled-back detour"
          : node.depth === 0
            ? "Start article"
            : "Path article";
    const tooltipText = canClickRollback
      ? `Roll back to ${knownTitle}`
      : knownTitle
        ? `${knownTitle} — ${stateLabel}`
        : `Hidden article · hop ${node.depth} — ${stateLabel}`;

    const groupAttrs = {
      class: canClickRollback
        ? "trace-node trace-node-btn"
        : `trace-node status-${node.status || "active"}`,
      "data-node-id": node.node_id,
      "data-cx": cx,
    };
    if (isActive || isTarget) {
      groupAttrs["data-node-focus"] = "true";
    }
    if (canClickRollback) {
      groupAttrs.role = "button";
      groupAttrs.tabindex = "0";
      groupAttrs["aria-label"] = `Roll back to ${knownTitle}`;
    } else if (showLabels) {
      groupAttrs.role = "img";
      groupAttrs["aria-label"] = `${knownTitle || "Article"} (${stateLabel})`;
    }

    const nodeGroup = createSvgEl("g", groupAttrs);
    const tooltip = createSvgEl("title");
    tooltip.textContent = tooltipText;
    nodeGroup.appendChild(tooltip);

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
      // Generous invisible hover area so native <title> tooltips trigger reliably
      nodeGroup.appendChild(
        createSvgEl("rect", {
          x: cx - 14,
          y: cy - 14,
          width: 28,
          height: 28,
          rx: 6,
          fill: "transparent",
        })
      );
      if (isActive || isTarget) {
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
    const labelText = knownTitle ? truncate(knownTitle, maxChars) : showLabels ? "Article" : "?";
    const textAttrs = {
      x: cx,
      y: labelY,
      "text-anchor": "middle",
      "font-size": fontSize,
      "font-weight": isActive || isTarget ? "700" : canClickRollback ? "600" : "500",
      fill: isDead ? DEAD_TEXT_COLOR : canClickRollback ? teamColor : ACTIVE_TEXT_COLOR,
      class: "trace-node-label",
      "data-max-label-px": maxLabelPx,
    };
    if (showLabels) {
      textAttrs["aria-hidden"] = "true";
    }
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
    };
    if (showLabels) {
      goalGroupAttrs.role = "img";
      goalGroupAttrs["aria-label"] = goalTooltip;
    }
    const goalGroup = createSvgEl("g", goalGroupAttrs);
    const tooltip = createSvgEl("title");
    tooltip.textContent = goalTooltip;
    goalGroup.appendChild(tooltip);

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
  traceCache.set(container, { signature, activeNodeId, clamped });

  if (activeChanged) {
    clampAndScrollTrace(container, { scrollToActive: true });
  }
}

/**
 * Render the unblurred post-game Reveal view (awards + side-by-side trees with Wikipedia links).
 */
export function renderRevealView(state, awardsContainer, treesContainer) {
  awardsContainer.textContent = "";
  treesContainer.textContent = "";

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
    kicker.textContent = `${awardIcons[award.key] || "★"} Match Award`;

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
    const timeLabel =
      team.finished_at_ms != null
        ? `Finished in ${formatMs(team.finished_at_ms)}`
        : "Did not reach target";
    stats.textContent =
      `${timeLabel} · ${team.active_hops} active hops · ` +
      `${team.total_moves} total moves · ${team.rollback_count} rollbacks · ` +
      `${team.dead_end_count} dead-end nodes`;

    const svgHost = document.createElement("div");
    svgHost.className = "reveal-svg-host";

    const list = document.createElement("ul");
    list.className = "reveal-node-list";
    const orderedNodes = [...(team.nodes || [])].sort(
      (a, b) => a.entered_at_ms - b.entered_at_ms
    );

    for (const node of orderedNodes) {
      const li = document.createElement("li");
      li.className = `reveal-node-item ${node.status === "dead_end" ? "dead-end" : ""}`;

      const timeSpan = document.createElement("span");
      timeSpan.className = "node-time";
      timeSpan.textContent = formatMs(node.entered_at_ms);

      const depthSpan = document.createElement("span");
      depthSpan.className = "node-depth";
      depthSpan.textContent = `Hop ${node.depth}`;

      const link = document.createElement("a");
      link.href = node.source_url || "https://en.wikipedia.org/";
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
      list.appendChild(li);
    }

    // Mount card in live DOM BEFORE rendering SVG so getComputedTextLength() clamps accurately
    card.append(headerRow, stats, svgHost, list);
    treesContainer.appendChild(card);

    renderTraceSvg(svgHost, team.nodes, {
      showLabels: true,
      compact: false,
      teamColor: tid === "A" ? "#1d4ed8" : "#c2410c",
      targetTitle: state.target_title,
    });
  }
}
