/**
 * Isolated zero-log URL fragment unlock controller (`/#code=<ENCODED>`).
 *
 * RFC 3986 URI fragments never leave the browser in the HTTP request line, keeping the
 * GCP Secret Manager passcode out of Cloud Run Google Front End (GFE) request logs.
 */

function decodeUriPartSafe(raw) {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw.replace(/%(?:[0-9A-Fa-f]{2})|%/g, (tok) => {
      if (tok.length === 3) {
        try {
          return decodeURIComponent(tok);
        } catch {
          return "\uFFFD";
        }
      }
      return "\uFFFD";
    });
  }
}

function findCodeInFragment(rawHash) {
  if (typeof rawHash !== "string" || rawHash.length <= 1) {
    return null;
  }
  const body = rawHash.startsWith("#") ? rawHash.slice(1) : rawHash;
  if (!body.includes("=")) {
    return null;
  }
  for (const seg of body.split("&")) {
    const eq = seg.indexOf("=");
    if (eq >= 0 && decodeUriPartSafe(seg.slice(0, eq)).toLowerCase() === "code") {
      return decodeUriPartSafe(seg.slice(eq + 1));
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
  const kept = [];
  let stripped = false;
  for (const seg of body.split("&")) {
    const eq = seg.indexOf("=");
    if (eq >= 0 && decodeUriPartSafe(seg.slice(0, eq)).toLowerCase() === "code") {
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

export function hasCodeFragment(rawHash) {
  return findCodeInFragment(rawHash) !== null;
}

export function extractFragmentAccessCode(rawHash) {
  const found = findCodeInFragment(rawHash);
  if (found === null) {
    return null;
  }
  const trimmed = found.trim();
  return trimmed || null;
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
  // Auto-submit strictly on the passcode prompt (/ or /access/unlock), never on 404 room pages
  const allowedPaths = new Set(["/", "/access/unlock"]);
  if (
    document.body?.dataset?.gateMode !== "passcode" ||
    !allowedPaths.has(window.location.pathname)
  ) {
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

if (
  typeof window !== "undefined" &&
  typeof document !== "undefined" &&
  document.getElementById?.("access-unlock-form")
) {
  void runBrowserFragmentUnlock();
}
