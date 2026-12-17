/**
 * Shared per-tab session token and URL credential-scrubbing helpers.
 * Backed strictly by sessionStorage so two windows of the same browser act as independent players.
 */

function decodeKeySafe(raw) {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

function stripCodeFromPart(rawPart, prefix) {
  if (typeof rawPart !== "string" || rawPart.length <= 1) {
    return { stripped: false, value: rawPart || "" };
  }
  const body = rawPart.startsWith(prefix) ? rawPart.slice(1) : rawPart;
  if (!body.includes("=")) {
    return { stripped: false, value: rawPart };
  }
  const kept = [];
  let stripped = false;
  for (const seg of body.split("&")) {
    const eq = seg.indexOf("=");
    if (eq >= 0 && decodeKeySafe(seg.slice(0, eq)).toLowerCase() === "code") {
      stripped = true;
    } else {
      kept.push(seg);
    }
  }
  if (!stripped) {
    return { stripped: false, value: rawPart };
  }
  return { stripped: true, value: kept.length > 0 ? `${prefix}${kept.join("&")}` : "" };
}

export function scrubCodeFromLocation(win = window) {
  if (!win?.location || !win?.history?.replaceState) {
    return;
  }
  const cleanedSearch = stripCodeFromPart(win.location.search || "", "?");
  const cleanedHash = stripCodeFromPart(win.location.hash || "", "#");
  if (cleanedSearch.stripped || cleanedHash.stripped) {
    win.history.replaceState(
      null,
      "",
      `${win.location.pathname}${cleanedSearch.value}${cleanedHash.value}`
    );
  }
}

export function getOrCreateTabToken() {
  let token = sessionStorage.getItem("wiki_chase_client_token");
  if (!token) {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      token = crypto.randomUUID();
    } else if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
      const bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      token = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    } else {
      token = `tab-${Date.now()}`;
    }
    sessionStorage.setItem("wiki_chase_client_token", token);
  }
  return token;
}
