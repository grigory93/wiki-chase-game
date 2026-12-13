/**
 * Branching trace tree SVG renderer for live dual-trace minimap
 * and unblurred post-game reveal view.
 */

const SVG_NS = "http://www.w3.org/2000/svg";

export function formatMs(ms) {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function createSvgEl(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    el.setAttribute(key, String(value));
  }
  return el;
}

function layoutTree(nodes) {
  if (!nodes || nodes.length === 0) {
    return { positions: new Map(), width: 180, height: 56 };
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

  // Assign row index via DFS (puts dead-end branches on their own rows)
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

    // Keep active/target/ancestor branch on the primary row; dead-end branches split below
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

/**
 * Render an SVG branching tree inside container.
 * @param {HTMLElement} container
 * @param {Array} nodes
 * @param {{ showLabels: boolean, compact: boolean, teamColor: string }} options
 */
export function renderTraceSvg(container, nodes, { showLabels, compact, teamColor }) {
  container.textContent = "";
  if (!nodes || nodes.length === 0) {
    const empty = document.createElement("span");
    empty.className = "helper-text";
    empty.textContent = "Waiting for race start…";
    container.appendChild(empty);
    return;
  }

  const { positions, maxDepth, rows } = layoutTree(nodes);
  const colStep = compact ? (showLabels ? 112 : 44) : 148;
  const rowStep = compact ? 28 : 42;
  const padX = 24;
  const padY = 18;
  const width = Math.max(220, padX * 2 + (maxDepth + 1) * colStep);
  const height = Math.max(54, padY * 2 + rows * rowStep);

  const svg = createSvgEl("svg", {
    width,
    height,
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": showLabels ? "Branching Wikipedia trace tree" : "Opponent branching trace tree",
  });

  // Edges
  for (const { col, row, node } of positions.values()) {
    if (!node.parent_id || !positions.has(node.parent_id)) {
      continue;
    }
    const parentPos = positions.get(node.parent_id);
    const x1 = padX + parentPos.col * colStep;
    const y1 = padY + parentPos.row * rowStep;
    const x2 = padX + col * colStep;
    const y2 = padY + row * rowStep;
    const isDead = node.status === "dead_end";

    svg.appendChild(
      createSvgEl("path", {
        d: `M ${x1} ${y1} C ${(x1 + x2) / 2} ${y1}, ${(x1 + x2) / 2} ${y2}, ${x2} ${y2}`,
        fill: "none",
        stroke: isDead ? "#9ca3af" : teamColor,
        "stroke-width": isDead ? 1.5 : 2.5,
        "stroke-dasharray": isDead ? "4 3" : "none",
      })
    );
  }

  // Nodes
  for (const { col, row, node } of positions.values()) {
    const cx = padX + col * colStep;
    const cy = padY + row * rowStep;
    const isDead = node.status === "dead_end";
    const isActive = node.status === "active";
    const isTarget = node.status === "target";

    let fill = "#ffffff";
    let stroke = teamColor;
    if (isDead) {
      fill = "#e5e7eb";
      stroke = "#6b7280";
    } else if (isTarget) {
      fill = "#15803d";
      stroke = "#15803d";
    } else if (isActive) {
      fill = teamColor;
      stroke = teamColor;
    }

    const r = compact ? 6 : 8;
    svg.appendChild(
      createSvgEl("circle", {
        cx,
        cy,
        r,
        fill,
        stroke,
        "stroke-width": 2,
      })
    );

    if (isDead) {
      // Cross mark so dead-end state doesn't rely solely on color
      svg.appendChild(
        createSvgEl("line", {
          x1: cx - 3,
          y1: cy - 3,
          x2: cx + 3,
          y2: cy + 3,
          stroke: "#4b5563",
          "stroke-width": 1.4,
        })
      );
      svg.appendChild(
        createSvgEl("line", {
          x1: cx + 3,
          y1: cy - 3,
          x2: cx - 3,
          y2: cy + 3,
          stroke: "#4b5563",
          "stroke-width": 1.4,
        })
      );
    }

    const label = showLabels
      ? truncate(node.display_title || "?", compact ? 14 : 18)
      : node.depth === 0
        ? "Start"
        : "?";

    const textEl = createSvgEl("text", {
      x: cx + r + 5,
      y: cy + 4,
      "font-size": compact ? 11 : 12,
      "font-weight": isActive || isTarget ? "700" : "500",
      fill: isDead ? "#6b7280" : "#1a1d21",
    });
    textEl.textContent = label;
    svg.appendChild(textEl);
  }

  container.appendChild(svg);
}

function truncate(str, max) {
  if (str.length <= max) return str;
  return `${str.slice(0, max - 1)}…`;
}

/**
 * Render the unblurred post-game Reveal view (awards + side-by-side trees with Wikipedia links).
 */
export function renderRevealView(state, awardsContainer, treesContainer) {
  awardsContainer.textContent = "";
  treesContainer.textContent = "";

  // Render deterministic V1 awards
  for (const award of state.awards || []) {
    const card = document.createElement("div");
    card.className = "award-card";
    const heading = document.createElement("h3");
    heading.textContent = award.title;
    const detail = document.createElement("p");
    detail.textContent = award.detail;
    card.append(heading, detail);
    awardsContainer.appendChild(card);
  }

  const teamOrder = state.mode === "solo" ? ["A"] : ["A", "B"];
  for (const tid of teamOrder) {
    const team = state.teams?.[tid];
    if (!team) continue;

    const card = document.createElement("div");
    card.className = `reveal-tree-card ${tid === "A" ? "team-a-accent" : "team-b-accent"}`;

    const title = document.createElement("h3");
    const isWinner = state.winner_team_id === tid;
    title.textContent = isWinner ? `${team.name} — Winner` : team.name;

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
    renderTraceSvg(svgHost, team.nodes, {
      showLabels: true,
      compact: false,
      teamColor: tid === "A" ? "#1d4ed8" : "#c2410c",
    });

    // Chronological unblurred node list with timestamps and Wikipedia attribution links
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
      depthSpan.textContent = `[depth ${node.depth}]`;

      const link = document.createElement("a");
      link.href = node.source_url || "https://en.wikipedia.org/";
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = node.display_title || node.canonical_title || "Article";

      const tag = document.createElement("span");
      tag.className = `node-status-tag ${node.status === "target" ? "target" : node.status === "dead_end" ? "dead-end" : ""}`;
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

    card.append(title, stats, svgHost, list);
    treesContainer.appendChild(card);
  }
}
