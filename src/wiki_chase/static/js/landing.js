/**
 * Landing page controller: create or join a Wiki Chase room.
 * Stores per-tab nickname in sessionStorage so two windows in the same browser
 * operate as independent players without session collision.
 */

import { getOrCreateTabToken, scrubCodeFromLocation } from "./session.js";

scrubCodeFromLocation();

const createForm = document.getElementById("create-room-form");
const createBtn = document.getElementById("create-btn");
const createError = document.getElementById("create-error");
const timeLimitField = document.getElementById("time-limit-field");
const chessOptionsEl = document.getElementById("chess-options");

const joinForm = document.getElementById("join-room-form");
const joinError = document.getElementById("join-error");

function syncCreateModeFields() {
  const mode = createForm?.querySelector('input[name="mode"]:checked')?.value || "two_team";
  const isChess = mode === "two_team_chess";
  if (timeLimitField) timeLimitField.hidden = isChess;
  if (chessOptionsEl) chessOptionsEl.hidden = !isChess;
}

createForm?.querySelectorAll('input[name="mode"]').forEach((radio) => {
  radio.addEventListener("change", syncCreateModeFields);
});
syncCreateModeFields();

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
  const isChess = mode === "two_team_chess";
  const rawLimit = document.getElementById("time-limit").value;
  const timeLimitSeconds = !isChess && rawLimit ? Number.parseInt(rawLimit, 10) : null;
  const chessTimeControl = isChess
    ? document.getElementById("chess-time-control")?.value || "rapid_5_5"
    : null;
  const chessVisibility = isChess
    ? createForm.querySelector('input[name="chess_visibility"]:checked')?.value || "fog"
    : null;

  if (!nickname) {
    showError(createError, "Please enter a nickname.", nickInput);
    return;
  }

  createBtn.disabled = true;
  createBtn.textContent = "Creating…";

  try {
    const payload = isChess
      ? {
          mode,
          chess_time_control: chessTimeControl,
          chess_visibility: chessVisibility,
        }
      : { mode, time_limit_seconds: timeLimitSeconds };
    const resp = await fetch("/api/rooms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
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
