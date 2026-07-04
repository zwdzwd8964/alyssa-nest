// Nest StreetEasy Capture - background service worker (MV3).
//
// Responsibilities:
//   1. Receive capture payloads from the content script and POST them to the
//      configured Nest endpoint. G6.1 T3: the endpoint is configurable (Options
//      page, stored in chrome.storage.sync) and DEFAULTS to the Railway hub, so a
//      capture from ANY device flows to the shared database; the local machine then
//      pulls it via Nest's Develop -> Sync. We POST here (not in the content script)
//      because the extension/service-worker origin is not subject to the StreetEasy
//      page's CSP, and host_permissions grant this context cross-origin access.
//   2. Watch for StreetEasy SPA route changes via webNavigation and nudge the
//      content script to re-capture.
//
// We NEVER fetch StreetEasy from code — a human loaded the page. This worker only
// forwards the already-rendered DOM the content script handed it.
//
// IMPORTANT (MV3): this service worker can be torn down at any time. We keep no
// important state in globals; every message is handled statelessly.

var DEFAULT_ENDPOINT = "https://nest-production-10b7.up.railway.app/capture";

function getEndpoint() {
  return new Promise(function (resolve) {
    try {
      chrome.storage.sync.get({ captureEndpoint: DEFAULT_ENDPOINT }, function (items) {
        resolve((items && items.captureEndpoint) || DEFAULT_ENDPOINT);
      });
    } catch (e) {
      resolve(DEFAULT_ENDPOINT);
    }
  });
}

// Handle capture messages from the content script.
chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
  if (!msg || msg.type !== "nest-capture" || !msg.payload) {
    return; // not ours; let other listeners (if any) handle it
  }

  postCapture(msg.payload)
    .then(function (result) {
      sendResponse(result);
    })
    .catch(function (err) {
      sendResponse({ ok: false, error: String(err && err.message ? err.message : err) });
    });

  // Return true to keep the message channel open for the async sendResponse.
  return true;
});

function postCapture(payload) {
  var body;
  try {
    body = JSON.stringify(payload);
  } catch (e) {
    return Promise.resolve({ ok: false, error: "payload not serializable" });
  }

  return getEndpoint().then(function (endpoint) {
    return fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body
    })
      .then(function (resp) {
        if (!resp.ok) {
          return { ok: false, error: "server HTTP " + resp.status };
        }
        return resp
          .json()
          .then(function (data) {
            // Server contract: { ok, added, enriched, total }.
            if (data && typeof data === "object") {
              return { ok: data.ok !== false, added: data.added, total: data.total };
            }
            return { ok: true };
          })
          .catch(function () {
            // Non-JSON but 2xx response: still count it as accepted.
            return { ok: true };
          });
      })
      .catch(function (err) {
        // Server down / connection refused. Fail gracefully.
        return { ok: false, error: "server unreachable (" + (err && err.message ? err.message : err) + ")" };
      });
  });
}

// Nudge the content script to re-capture when StreetEasy performs an in-page
// (SPA) navigation. onHistoryStateUpdated fires on pushState/replaceState-style
// route changes without a full document load.
if (chrome.webNavigation && chrome.webNavigation.onHistoryStateUpdated) {
  chrome.webNavigation.onHistoryStateUpdated.addListener(
    function (details) {
      if (details.frameId !== 0) {
        return; // top frame only
      }
      chrome.tabs.sendMessage(details.tabId, { type: "nest-recapture" }, function () {
        // Swallow "receiving end does not exist" errors (content script may
        // not be present on that page yet).
        void chrome.runtime.lastError;
      });
    },
    { url: [{ hostSuffix: "streeteasy.com" }] }
  );
}
