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
// G15.3: a Nest server with an access token (NEST_ACCESS_TOKEN) refuses captures that
// do not carry it. The token is set on the Options page, kept in chrome.storage.local
// (never synced), and sent as the X-Nest-Token header. A 401 (or a 429 — the server only
// throttles wrong tokens), or a saved token no header can carry, is reported back to the
// content script with auth:true so it can tell the user what to do.
//
// IMPORTANT (MV3): this service worker can be torn down at any time. We keep no
// important state in globals; every message is handled statelessly (the endpoint and
// token are re-read from storage for each capture).

var DEFAULT_ENDPOINT = "https://nest-production-10b7.up.railway.app/capture";
var AUTH_HELP = "Nest needs your access token — open the Nest Capture extension Options and paste it.";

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

function getToken() {
  return new Promise(function (resolve) {
    try {
      chrome.storage.local.get({ accessToken: "" }, function (items) {
        resolve(((items && items.accessToken) || "").trim());
      });
    } catch (e) {
      resolve("");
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

  return Promise.all([getEndpoint(), getToken()]).then(function (cfg) {
    var endpoint = cfg[0];
    var token = cfg[1];
    // A header can only carry plain ASCII; fetch() would throw before sending, which used to be
    // reported as "server unreachable" (a quiet failure). It is a token problem: say so.
    if (token && /[^\x20-\x7E]/.test(token)) {
      return {
        ok: false,
        auth: true,
        error: "The saved Nest access token contains characters a token can't have (often an invisible " +
          "or smart character from copy-paste) — open the Nest Capture extension Options and paste it again."
      };
    }
    var headers = { "Content-Type": "application/json" };
    if (token) {
      headers["X-Nest-Token"] = token;
    }
    return fetch(endpoint, {
      method: "POST",
      headers: headers,
      body: body
    })
      .then(function (resp) {
        if (!resp.ok) {
          // Read the server's own message (e.g. the 401 'needs your access token') when it sent one.
          return resp
            .json()
            .catch(function () { return null; })
            .then(function (data) {
              var serverMsg = data && typeof data.error === "string" ? data.error : "";
              if (resp.status === 401) {
                return {
                  ok: false,
                  auth: true,
                  error: token ? "Nest rejected the saved access token — open the Nest Capture extension Options and paste the current one." : (serverMsg || AUTH_HELP)
                };
              }
              if (resp.status === 429) {
                // The server only throttles WRONG tokens, so this is a token problem too: show it.
                return { ok: false, auth: true, error: "Nest: " + (serverMsg || "too many wrong access tokens — wait a minute") +
                  ". Check the access token in the Nest Capture extension Options." };
              }
              return { ok: false, error: serverMsg ? ("server HTTP " + resp.status + ": " + serverMsg) : ("server HTTP " + resp.status) };
            });
        }
        return resp
          .json()
          .then(function (data) {
            // Server contract: { ok, added, enriched, total }.
            if (data && typeof data === "object") {
              var out = { ok: data.ok !== false, added: data.added, total: data.total };
              // G17 (1.3.0): a G17 server names the dataset the capture went into.
              if (typeof data.database === "string" && data.database) {
                out.database = data.database;
              }
              if (typeof data.database_warning === "string" && data.database_warning) {
                out.database_warning = data.database_warning;   // the dataset registry needs attention
              }
              return out;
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
