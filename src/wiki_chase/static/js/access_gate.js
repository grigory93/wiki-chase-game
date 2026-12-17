/**
 * Isolated zero-log URL fragment unlock controller (`/#code=<ENCODED>`).
 *
 * RFC 3986 URI fragments never leave the browser in the HTTP request line, keeping the
 * GCP Secret Manager passcode out of Cloud Run Google Front End (GFE) request logs.
 */

function findCodeParam(params) {
  for (const [key, val] of params.entries()) {
    if (key.toLowerCase() === "code") {
      return val;
    }
  }
  return null;
}

function stripCodeParam(rawPart, prefix) {
  if (typeof rawPart !== "string" || rawPart.length <= 1) {
    return { stripped: false, value: rawPart || "" };
  }
  const body = rawPart.startsWith(prefix) ? rawPart.slice(1) : rawPart;
  if (!body.includes("=")) {
    return { stripped: false, value: rawPart };
  }
  const params = new URLSearchParams(body);
  const keysToDelete = [];
  for (const key of params.keys()) {
    if (key.toLowerCase() === "code") {
      keysToDelete.push(key);
    }
  }
  if (keysToDelete.length === 0) {
    return { stripped: false, value: rawPart };
  }
  for (const key of keysToDelete) {
    params.delete(key);
  }
  const serialized = params.toString();
  return { stripped: true, value: serialized ? `${prefix}${serialized}` : "" };
}

export function hasCodeFragment(rawHash) {
  if (typeof rawHash !== "string" || rawHash.length <= 1) {
    return false;
  }
  const body = rawHash.startsWith("#") ? rawHash.slice(1) : rawHash;
  if (!body.includes("=")) {
    return false;
  }
  return findCodeParam(new URLSearchParams(body)) !== null;
}

export function extractFragmentAccessCode(rawHash) {
  if (!hasCodeFragment(rawHash)) {
    return null;
  }
  const body = rawHash.startsWith("#") ? rawHash.slice(1) : rawHash;
  const rawCode = (findCodeParam(new URLSearchParams(body)) || "").trim();
  return rawCode || null;
}

export async function runBrowserFragmentUnlock() {
  const hash = window.location.hash || "";
  const search = window.location.search || "";
  const codeFromHash = extractFragmentAccessCode(hash);
  const cleanedSearch = stripCodeParam(search, "?");
  const cleanedHash = stripCodeParam(hash, "#");

  if (cleanedSearch.stripped || cleanedHash.stripped) {
    window.history.replaceState(
      null,
      "",
      `${window.location.pathname}${cleanedSearch.value}${cleanedHash.value}`
    );
  }

  if (!codeFromHash) {
    return;
  }
  // Only auto-submit on the root passcode prompt (never on /room/<DEAD>#code=... 404 pages)
  if (document.body?.dataset?.gateMode !== "passcode" || window.location.pathname !== "/") {
    return;
  }

  const submitBtn = document.getElementById("access-unlock-btn");
  const errorEl = document.getElementById("access-gate-error");
  const codeInput = document.getElementById("access-code-input");

  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = "Unlocking…";
  }
  if (errorEl) {
    errorEl.textContent = "";
    errorEl.hidden = true;
  }

  let didRedirect = false;
  try {
    const resp = await fetch("/access/unlock", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      credentials: "same-origin",
      body: JSON.stringify({ code: codeFromHash }),
    });
    if (resp.ok) {
      didRedirect = true;
      window.location.replace("/");
      return;
    }
    let message = "Invalid access code. Please check with the host and try again.";
    try {
      const data = await resp.json();
      if (data?.error?.message) {
        message = data.error.message;
      }
    } catch {
      // keep fallback message
    }
    if (errorEl) {
      errorEl.textContent = message;
      errorEl.hidden = false;
    }
    codeInput?.focus();
  } catch {
    if (errorEl) {
      errorEl.textContent = "Couldn't reach the server. Please try entering the code again.";
      errorEl.hidden = false;
    }
  } finally {
    if (!didRedirect && submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = "Continue";
    }
  }
}

if (typeof window !== "undefined" && typeof document !== "undefined") {
  void runBrowserFragmentUnlock();
}
