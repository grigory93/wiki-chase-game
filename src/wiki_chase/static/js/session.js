/**
 * Shared per-tab session token helper backed strictly by sessionStorage
 * so two windows of the same browser act as independent players.
 */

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
