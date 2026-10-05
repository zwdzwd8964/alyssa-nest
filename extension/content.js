// Nest StreetEasy Capture - content script.
//
// Runs on *.streeteasy.com/* at document_idle. StreetEasy is a React/Next.js
// single-page app, so navigating between pages usually does NOT reload this
// content script. We therefore watch for in-page navigation in addition to the
// initial load, and re-capture the freshly rendered DOM.
//
// NOTE: we do NOT monkey-patch history.pushState/replaceState here. A content
// script runs in an ISOLATED world with its own copy of `history` — patching it
// never sees the page's real (MAIN-world) pushState calls, so that hook was
// dead code. Instead we rely on: (a) the popstate listener below (works for
// back/forward, which IS shared with the page), and (b) a message from the
// background service worker's chrome.webNavigation.onHistoryStateUpdated
// listener, which DOES observe MAIN-world SPA route changes.
//
// What we do on each capture:
//   1. Decide whether the page looks like a "search" results page or a
//      "detail" (single listing) page.
//   2. Wait (with a few short retries) until the page has actually hydrated
//      enough to contain the data we care about.
//   3. Grab {url, title, kind, html} and hand it to the background service
//      worker, which POSTs it to the local Nest server. The content script
//      itself never talks to the server (keeps CORS/CSP simple).
//   4. Show a tiny unobtrusive toast so the user knows it worked.
//
// Everything fails silently (console only) if the server is down. We never
// fetch StreetEasy from code; a human is loading these pages.

(function () {
  "use strict";

  // Guard against double-injection (e.g. if the script somehow runs twice).
  if (window.__nestCaptureLoaded) {
    return;
  }
  window.__nestCaptureLoaded = true;

  // URLs already captured during this tab's lifetime, so we don't spam the
  // server with duplicates when the SPA fires multiple navigation events for
  // the same rendered page.
  var sentUrls = new Set();

  // G15.3: show the "needs your access token" toast at most once per tab.
  var authWarned = false;

  var DEBOUNCE_MS = 700;
  var debounceTimer = null;

  // ---- kind detection -----------------------------------------------------

  function hasListingCards() {
    return document.querySelector('[data-testid="listing-card"]') !== null;
  }

  function hasNextData() {
    return document.getElementById("__NEXT_DATA__") !== null;
  }

  // A StreetEasy unit detail URL looks like /building/<slug>/<unit> (i.e. at
  // least two path segments after /building/). A bare /building/<slug> is a
  // building overview, and rental detail pages also exist under /rental/...
  function looksLikeDetailUrl() {
    var path = location.pathname || "";
    var m = path.match(/^\/building\/([^\/]+)\/([^\/]+)/);
    if (m) {
      return true;
    }
    if (/^\/(rental|sale)\//.test(path)) {
      return true;
    }
    return false;
  }

  // Returns "search", "detail", or "auto" (let the server decide).
  function detectKind() {
    if (hasListingCards()) {
      return "search";
    }
    if (looksLikeDetailUrl()) {
      return "detail";
    }
    // No cards, unknown URL shape: if there's a single-listing __NEXT_DATA__
    // blob it's most likely a detail page; otherwise let the server heuristics
    // decide.
    if (hasNextData()) {
      return "detail";
    }
    return "auto";
  }

  var MAX_ATTEMPTS = 6;

  // Is the page hydrated enough for the given kind that capturing is worthwhile?
  function isReady(kind, attempt) {
    if (kind === "search") {
      return hasListingCards();
    }
    if (kind === "detail") {
      // __NEXT_DATA__ carries the structured detail data we ultimately want;
      // gate on it alone (document.body is trivially always true and would
      // make this readiness check meaningless). Only once retries are
      // exhausted do we fall back to a body-only capture, so we still send
      // *something* rather than silently giving up on a page that never
      // hydrates __NEXT_DATA__.
      if (hasNextData()) {
        return true;
      }
      return attempt >= MAX_ATTEMPTS && document.body !== null;
    }
    // "auto": accept anything with a body.
    return document.body !== null;
  }

  // ---- toast --------------------------------------------------------------

  function showToast(text, isError) {
    try {
      var id = "nest-capture-toast";
      var existing = document.getElementById(id);
      if (existing) {
        existing.remove();
      }
      var el = document.createElement("div");
      el.id = id;
      el.textContent = text;
      el.style.cssText = [
        "position:fixed",
        "z-index:2147483647",
        "right:18px",
        "bottom:18px",
        "max-width:260px",
        "padding:10px 14px",
        "border-radius:10px",
        "font:600 13px/1.35 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif",
        "color:#fff",
        "background:" + (isError ? "#b3261e" : "#2f7d55"),
        "box-shadow:0 4px 16px rgba(0,0,0,.25)",
        "opacity:0",
        "transform:translateY(8px)",
        "transition:opacity .18s ease,transform .18s ease",
        "pointer-events:none"
      ].join(";");
      document.documentElement.appendChild(el);
      // Force reflow then animate in.
      // eslint-disable-next-line no-unused-expressions
      el.offsetHeight;
      el.style.opacity = "1";
      el.style.transform = "translateY(0)";
      setTimeout(function () {
        el.style.opacity = "0";
        el.style.transform = "translateY(8px)";
        setTimeout(function () {
          if (el && el.parentNode) {
            el.remove();
          }
        }, 220);
      }, isError ? 6000 : 2200); // an error the user must act on stays long enough to read
    } catch (e) {
      // Toast is best-effort only.
    }
  }

  // ---- capture ------------------------------------------------------------

  function doCapture(attempt) {
    attempt = attempt || 0;
    var url = location.href;

    if (sentUrls.has(url)) {
      return; // already captured this rendered URL in this tab session
    }

    var kind = detectKind();

    if (!isReady(kind, attempt)) {
      if (attempt < MAX_ATTEMPTS) {
        // Not hydrated yet; retry with backoff (0.5s * attempts, capped).
        setTimeout(function () {
          doCapture(attempt + 1);
        }, 500 + attempt * 300);
      }
      return;
    }

    var payload = {
      url: url,
      title: document.title || "",
      kind: kind,
      html: document.documentElement.outerHTML
    };

    // Mark as sent optimistically so overlapping events don't double-send.
    // If the send fails we clear it so a later navigation can retry.
    sentUrls.add(url);

    try {
      chrome.runtime.sendMessage({ type: "nest-capture", payload: payload }, function (resp) {
        if (chrome.runtime.lastError) {
          // Extension context invalidated / SW gone. Allow retry later.
          sentUrls.delete(url);
          console.debug("[Nest] sendMessage failed:", chrome.runtime.lastError.message);
          return;
        }
        if (resp && resp.ok) {
          var n = typeof resp.added === "number" ? resp.added : "";
          var t = typeof resp.total === "number" ? resp.total : "";
          var label = "Nest captured ✓";
          if (n !== "" && t !== "") {
            label = "Nest captured ✓  +" + n + " (" + t + " total)";
          }
          // G17 (1.3.0): name the dataset it went into, so a capture never lands unseen.
          if (resp.database) {
            var dsName = String(resp.database);
            label += " · " + (dsName.length > 60 ? dsName.slice(0, 59) + "…" : dsName);
          }
          if (resp.database_warning) {
            // The server could not read its dataset list: say so, in the error style.
            showToast(label + " — " + String(resp.database_warning).slice(0, 160), true);
          } else {
            showToast(label, false);
          }
          console.debug("[Nest] captured", kind, "->", resp);
        } else {
          // Server unreachable or returned an error. Fail quietly on-page;
          // allow a future navigation to the same URL to retry.
          sentUrls.delete(url);
          var msg = resp && resp.error ? resp.error : "server unreachable";
          console.debug("[Nest] capture not stored:", msg);
          // G15.3: a missing/wrong access token is the one failure the user must act on, so
          // it is NOT quiet — an error toast says what to do (once per tab, never a nag).
          if (resp && resp.auth && !authWarned) {
            authWarned = true;
            showToast(msg, true);
          }
        }
      });
    } catch (e) {
      sentUrls.delete(url);
      console.debug("[Nest] capture threw:", e);
    }
  }

  function scheduleCapture() {
    if (debounceTimer) {
      clearTimeout(debounceTimer);
    }
    debounceTimer = setTimeout(function () {
      debounceTimer = null;
      doCapture(0);
    }, DEBOUNCE_MS);
  }

  // ---- SPA navigation detection ------------------------------------------

  function hookHistory() {
    // popstate fires on real back/forward navigation and IS visible to the
    // content script's isolated world (unlike pushState/replaceState calls
    // made by the page's own MAIN-world script, which we cannot observe here).
    window.addEventListener("popstate", function () {
      window.dispatchEvent(new Event("nest:locationchange"));
    });

    window.addEventListener("nest:locationchange", function () {
      scheduleCapture();
    });
  }

  // Message from the background worker (nudged by webNavigation on SPA route
  // changes it observed). We re-evaluate and capture if the URL is new.
  chrome.runtime.onMessage.addListener(function (msg) {
    if (msg && msg.type === "nest-recapture") {
      scheduleCapture();
    }
  });

  // G15.3: after the "needs your access token" toast the user pastes the token in Options and
  // comes back — capture THIS page then, without a reload. Only a page that failed is retried
  // (a captured url stays in sentUrls), and a new token may warn again if it is wrong too.
  try {
    chrome.storage.onChanged.addListener(function (changes, area) {
      if (area === "local" && changes.accessToken && changes.accessToken.newValue) {
        authWarned = false;
        scheduleCapture();
      }
    });
  } catch (e) {
    // Best-effort: a reload still captures.
  }

  hookHistory();

  // Initial capture for the page as loaded.
  scheduleCapture();
})();
