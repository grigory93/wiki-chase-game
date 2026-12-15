/**
 * Minimal, CSP-safe Reveal-screen victory celebration:
 * - Animated trophy badge + subtle header pulse
 * - Single-shot pure-CSS confetti burst (zero inline styles, zero audio)
 * - Suppressed cleanly under prefers-reduced-motion via stylesheet rules
 */

const CONFETTI_PIECE_COUNT = 24;
const CELEBRATION_DURATION_MS = 3200;

let celebrationTimer = null;

export function clearRevealCelebration({ headerEl, confettiEl, trophyEl } = {}) {
  window.clearTimeout(celebrationTimer);
  celebrationTimer = null;
  if (headerEl) {
    headerEl.classList.remove("is-victory", "is-pulsing", "victory-team-a", "victory-team-b");
  }
  if (trophyEl) {
    trophyEl.hidden = true;
  }
  if (confettiEl) {
    confettiEl.classList.remove("is-active");
    confettiEl.textContent = "";
    confettiEl.hidden = true;
  }
}

export function triggerRevealCelebration({
  headerEl,
  confettiEl,
  trophyEl,
  winnerTeamId,
  animate = false,
} = {}) {
  if (!winnerTeamId) {
    clearRevealCelebration({ headerEl, confettiEl, trophyEl });
    return;
  }

  if (trophyEl) {
    trophyEl.hidden = false;
  }
  if (headerEl) {
    headerEl.classList.add("is-victory");
    headerEl.classList.toggle("victory-team-a", winnerTeamId === "A");
    headerEl.classList.toggle("victory-team-b", winnerTeamId === "B");
  }

  if (!animate) {
    return;
  }

  window.clearTimeout(celebrationTimer);
  celebrationTimer = null;

  if (headerEl) {
    headerEl.classList.remove("is-pulsing");
    void headerEl.offsetWidth;
    headerEl.classList.add("is-pulsing");
  }

  if (confettiEl) {
    confettiEl.textContent = "";
    const fragment = document.createDocumentFragment();
    for (let i = 0; i < CONFETTI_PIECE_COUNT; i += 1) {
      const piece = document.createElement("span");
      piece.className = "confetti-piece";
      fragment.appendChild(piece);
    }
    confettiEl.appendChild(fragment);
    confettiEl.hidden = false;
    confettiEl.classList.remove("is-active");
    void confettiEl.offsetWidth;
    confettiEl.classList.add("is-active");
  }

  celebrationTimer = window.setTimeout(() => {
    celebrationTimer = null;
    if (headerEl) {
      headerEl.classList.remove("is-pulsing");
    }
    if (confettiEl) {
      confettiEl.classList.remove("is-active");
      confettiEl.textContent = "";
      confettiEl.hidden = true;
    }
  }, CELEBRATION_DURATION_MS);
}
