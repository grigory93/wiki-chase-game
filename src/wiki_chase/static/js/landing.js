/**
 * Landing page controller: create or join a Wiki Chase room.
 * Stores per-tab nickname in sessionStorage so two windows in the same browser
 * operate as independent players without session collision.
 */

import { getOrCreateTabToken } from "./session.js";

// If an already-authenticated host opens a bookmarked /#code=... link (or legacy ?code=),
// scrub any code parameter immediately so it never lingers in the address bar or browser history.
function scrubUrlCodeParams() {
  const cleanPart = (raw, prefix) => {
    if (!raw || raw.length <= 1 || !raw.includes("=")) return { changed: false, out: raw || "" };
    const params = new URLSearchParams(raw.startsWith(prefix) ? raw.slice(1) : raw);
    const matches = [...params.keys()].filter((k) => k.toLowerCase() === "code");
    if (matches.length === 0) return { changed: false, out: raw };
    for (const k of matches) params.delete(k);
    const s = params.toString();
    return { changed: true, out: s ? `${prefix}${s}` : "" };
  };
  const sRes = cleanPart(window.location.search, "?");
  const hRes = cleanPart(window.location.hash, "#");
  if (sRes.changed || hRes.changed) {
    window.history.replaceState(null, "", `${window.location.pathname}${sRes.out}${hRes.out}`);
  }
}
scrubUrlCodeParams();

const createForm = document.getElementById("create-room-form");
const createBtn = document.getElementById("create-btn");
const createError = document.getElementById("create-error");

const joinForm = document.getElementById("join-room-form");
const joinError = document.getElementById("join-error");

function showError(el, message, invalidInput = null) {
  el.textContent = message;
  el.hidden = false;
  if (invalidInput) {
    invalidInput.setAttribute("aria-invalid", "true");
    invalidInput.focus();
  }
}

function hideError(el, inputs = []) {
  el.textContent = "";
  el.hidden = true;
  for (const input of inputs) {
    input?.removeAttribute("aria-invalid");
  }
}

createForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const nickInput = document.getElementById("create-nickname");
  hideError(createError, [nickInput]);

  const nickname = nickInput.value.trim();
  const mode = createForm.querySelector('input[name="mode"]:checked')?.value || "two_team";
  const rawLimit = document.getElementById("time-limit").value;
  const timeLimitSeconds = rawLimit ? Number.parseInt(rawLimit, 10) : null;

  if (!nickname) {
    showError(createError, "Please enter a nickname.", nickInput);
    return;
  }

  createBtn.disabled = true;
  createBtn.textContent = "Creating…";

  try {
    const resp = await fetch("/api/rooms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode, time_limit_seconds: timeLimitSeconds }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      showError(createError, data?.error?.message || "Couldn't create the room.");
      return;
    }
    getOrCreateTabToken();
    sessionStorage.setItem(`wiki_chase_nick_${data.room_code}`, nickname);
    window.location.href = data.join_url;
  } catch {
    showError(createError, "Couldn't reach the server. Try again.");
  } finally {
    createBtn.disabled = false;
    createBtn.textContent = "Create Room";
  }
});

joinForm?.addEventListener("submit", (event) => {
  event.preventDefault();
  const codeInput = document.getElementById("join-code");
  const nickInput = document.getElementById("join-nickname");
  hideError(joinError, [codeInput, nickInput]);

  const code = codeInput.value
    .trim()
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "");
  const nickname = nickInput.value.trim();

  if (!code) {
    showError(joinError, "Enter a valid room code.", codeInput);
    return;
  }
  if (!nickname) {
    showError(joinError, "Please enter a nickname.", nickInput);
    return;
  }

  getOrCreateTabToken();
  sessionStorage.setItem(`wiki_chase_nick_${code}`, nickname);
  window.location.href = `/room/${encodeURIComponent(code)}`;
});
