/**
 * Split-screen race pane controller:
 * - Renders server-sanitized own article + active breadcrumb rollback
 * - Handles Driver clicks & keyboard activation using link_id only
 * - Mirrors approximate scroll position (throttled)
 * - Renders server-redacted opponent pane, click flashes, and drama alert toasts
 */

export class RaceViewController {
  constructor({ sendMessage }) {
    this.sendMessage = sendMessage;
    this.currentNodeId = null;
    this.isDriver = false;
    this.canNavigate = false;
    this.lastScrollSentAt = 0;
    this._flashActiveUntil = 0;
    this._pendingOppTimer = null;
    this._pulseTimer = null;

    this.ownTitleEl = document.getElementById("own-article-title");
    this.ownBodyEl = document.getElementById("own-article-body");
    this.ownScrollEl = document.getElementById("own-scroll");
    this.ownSourceLinkEl = document.getElementById("own-source-link");
    this.ownBreadcrumbEl = document.getElementById("own-breadcrumb");
    this.ownErrorEl = document.getElementById("own-pane-error");
    this.ownRoleBadgeEl = document.getElementById("own-role-badge");
    this.backBtn = document.getElementById("btn-back");

    this.oppTitleEl = document.getElementById("opp-article-title");
    this.oppBodyEl = document.getElementById("opp-article-body");
    this.oppScrollEl = document.getElementById("opp-scroll");
    this.oppActivityPillEl = document.getElementById("opp-activity-pill");
    this.toastStackEl = document.getElementById("drama-toast-stack");

    this._bindEvents();
  }

  _bindEvents() {
    this.ownBodyEl.addEventListener("click", (event) => {
      const link = event.target.closest("a.wiki-link");
      if (!link) return;
      event.preventDefault();
      this._triggerLink(link);
    });

    this.ownBodyEl.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      const link = event.target.closest("a.wiki-link");
      if (!link) return;
      event.preventDefault();
      this._triggerLink(link);
    });

    this.backBtn.addEventListener("click", () => {
      if (!this.isDriver || !this.canNavigate || !this.currentNodeId) return;
      this.clearPaneError();
      this.sendMessage({
        type: "rollback",
        expected_node_id: this.currentNodeId,
        target_ancestor_id: null,
      });
    });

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
  }

  _triggerLink(linkEl) {
    if (!this.isDriver || !this.canNavigate || !this.currentNodeId) return;
    const linkId = linkEl.getAttribute("data-link-id");
    if (!linkId) return;
    this.clearPaneError();
    this.sendMessage({
      type: "navigate",
      expected_node_id: this.currentNodeId,
      link_id: linkId,
    });
  }

  setPermissions({ isDriver, canNavigate }) {
    this.isDriver = isDriver;
    this.canNavigate = canNavigate;
    this.ownRoleBadgeEl.textContent = isDriver ? "Driver" : "Teammate Viewer (Read-Only)";
    this.ownRoleBadgeEl.classList.toggle("viewer", !isDriver);
    this.ownBodyEl.classList.toggle("viewer-readonly", !isDriver || !canNavigate);
    for (const btn of this.ownBreadcrumbEl.querySelectorAll(".crumb-btn")) {
      btn.disabled = !(this.isDriver && this.canNavigate);
    }
    this._updateBackEnabled();
  }

  reset() {
    window.clearTimeout(this._pendingOppTimer);
    this._pendingOppTimer = null;
    this._flashActiveUntil = 0;
    this.currentNodeId = null;
    this.ownTitleEl.textContent = "Loading…";
    this.ownBodyEl.textContent = "";
    this.ownBreadcrumbEl.textContent = "";
    this.oppBodyEl.textContent = "";
    this.toastStackEl.textContent = "";
    this.clearPaneError();
  }

  _updateBackEnabled() {
    const hasParent = this.ownBreadcrumbEl.querySelectorAll(".crumb-btn").length > 0;
    this.backBtn.disabled = !(this.isDriver && this.canNavigate && hasParent);
  }

  renderOwnArticle(msg) {
    this.currentNodeId = msg.node_id;
    this.ownTitleEl.textContent = msg.display_title || msg.canonical_title || "Wikipedia";
    this.ownSourceLinkEl.href = msg.source_url || "https://en.wikipedia.org/";
    // Server-sanitized HTML allowlisted by BeautifulSoup on the backend
    this.ownBodyEl.innerHTML = msg.html || "";
    this.ownScrollEl.scrollTop = 0;
    this.clearPaneError();
    this._renderBreadcrumb(msg.active_path || []);
    this._updateBackEnabled();
  }

  _renderBreadcrumb(path) {
    this.ownBreadcrumbEl.textContent = "";
    path.forEach((entry, idx) => {
      if (idx > 0) {
        const sep = document.createElement("span");
        sep.className = "crumb-sep";
        sep.setAttribute("aria-hidden", "true");
        sep.textContent = "›";
        this.ownBreadcrumbEl.appendChild(sep);
      }

      const isLast = idx === path.length - 1;
      if (isLast) {
        const current = document.createElement("span");
        current.className = "crumb-current";
        current.textContent = entry.display_title;
        this.ownBreadcrumbEl.appendChild(current);
      } else {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "crumb-btn";
        btn.textContent = entry.display_title;
        btn.disabled = !(this.isDriver && this.canNavigate);
        btn.title = `Roll back directly to ${entry.display_title}`;
        btn.addEventListener("click", () => {
          if (!this.isDriver || !this.canNavigate || !this.currentNodeId) return;
          this.clearPaneError();
          this.sendMessage({
            type: "rollback",
            expected_node_id: this.currentNodeId,
            target_ancestor_id: entry.node_id,
          });
        });
        this.ownBreadcrumbEl.appendChild(btn);
      }
    });
  }

  renderOpponentArticle(msg) {
    const remainingFlash = this._flashActiveUntil - Date.now();
    window.clearTimeout(this._pendingOppTimer);
    if (remainingFlash > 20) {
      this._pendingOppTimer = window.setTimeout(() => {
        this._pendingOppTimer = null;
        this._applyOpponentArticleNow(msg);
      }, remainingFlash);
      return;
    }
    this._applyOpponentArticleNow(msg);
  }

  _applyOpponentArticleNow(msg) {
    const blockCount = Math.max(4, Math.min(28, msg.redacted_title_chars || 12));
    this.oppTitleEl.textContent = "";
    const redactedSpan = document.createElement("span");
    redactedSpan.className = "redacted-block";
    redactedSpan.setAttribute("aria-hidden", "true");
    redactedSpan.textContent = "█".repeat(blockCount);
    this.oppTitleEl.appendChild(redactedSpan);

    // Server-redacted HTML (titles, links, and images stripped before serialization)
    this.oppBodyEl.innerHTML = msg.html || "";
    this.oppScrollEl.scrollTop = 0;
  }

  flashOpponentLink(linkId) {
    if (!linkId) return;
    const pill = this.oppBodyEl.querySelector(`.redacted-link[data-link-id="${CSS.escape(linkId)}"]`);
    if (pill) {
      pill.classList.add("click-flash");
      this._flashActiveUntil = Date.now() + 320;
      window.setTimeout(() => pill.classList.remove("click-flash"), 340);
    }
    this.pulseOpponentActivity("Clicked a link!");
  }

  pulseOpponentActivity(text) {
    this.oppActivityPillEl.textContent = text;
    this.oppActivityPillEl.classList.add("flash");
    window.clearTimeout(this._pulseTimer);
    this._pulseTimer = window.setTimeout(() => {
      this.oppActivityPillEl.textContent = "Watching live";
      this.oppActivityPillEl.classList.remove("flash");
    }, 1800);
  }

  applyOpponentScroll(ratio) {
    const maxScroll = this.oppScrollEl.scrollHeight - this.oppScrollEl.clientHeight;
    if (maxScroll > 0) {
      this.oppScrollEl.scrollTop = Math.round(maxScroll * ratio);
    }
  }

  applyTeammateScroll(ratio) {
    if (this.isDriver) return;
    const maxScroll = this.ownScrollEl.scrollHeight - this.ownScrollEl.clientHeight;
    if (maxScroll > 0) {
      this.ownScrollEl.scrollTop = Math.round(maxScroll * ratio);
    }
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

    if (alert.kind === "rollback") {
      this.pulseOpponentActivity(`Rolled back ${alert.steps}!`);
    } else if (alert.kind === "match_point") {
      this.pulseOpponentActivity("1 click from Target!");
    }

    window.setTimeout(() => {
      toast.remove();
    }, 4200);
  }

  showPaneError(message) {
    this.ownErrorEl.textContent = message;
    this.ownErrorEl.hidden = false;
  }

  clearPaneError() {
    this.ownErrorEl.textContent = "";
    this.ownErrorEl.hidden = true;
  }
}
