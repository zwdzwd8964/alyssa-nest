// Nest Capture options: read/write the capture endpoint in chrome.storage.sync.
// Default is the Railway hub so the extension captures cross-device out of the box.
// G15.3: the access token (the server's NEST_ACCESS_TOKEN) lives in chrome.storage.LOCAL —
// a secret stays on this device and is never synced to the user's other browsers.
var DEFAULT_ENDPOINT = "https://nest-production-10b7.up.railway.app/capture";

var epInput = document.getElementById("ep");
// Not "status": a top-level var named status IS window.status (a string), so the element
// would be stringified and the "Saved." confirmation silently never shown.
var epStatus = document.getElementById("status");
var tokInput = document.getElementById("tok");
var tokStatus = document.getElementById("tokStatus");

// Invisible zero-width characters a copy from a chat app can carry; never part of a token.
var ZERO_WIDTH = new RegExp("[" + String.fromCharCode(0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF) + "]", "g");

function flash(el, msg, ms) {
  el.textContent = msg;
  setTimeout(function () { el.textContent = ""; }, ms || 1600);
}

function load() {
  chrome.storage.sync.get({ captureEndpoint: DEFAULT_ENDPOINT }, function (items) {
    epInput.value = (items && items.captureEndpoint) || DEFAULT_ENDPOINT;
  });
  chrome.storage.local.get({ accessToken: "" }, function (items) {
    // Never echo the stored token back into the page; just say whether one is saved.
    tokInput.value = "";
    tokInput.placeholder = (items && items.accessToken) ? "a token is saved (paste to replace)" : "paste the token";
  });
}

function save(value) {
  var v = (value || "").trim() || DEFAULT_ENDPOINT;
  chrome.storage.sync.set({ captureEndpoint: v }, function () {
    epInput.value = v;
    flash(epStatus, "Saved.");
  });
}

function saveToken(value) {
  var v = (value || "").replace(ZERO_WIDTH, "").trim();
  if (!v) { flash(tokStatus, "Paste a token first."); return; }
  // A header can only carry plain ASCII: a smart dash or quote from copy-paste would make every
  // capture fail before it reaches the server, so refuse it here instead of guessing a fix.
  if (/[^\x20-\x7E]/.test(v)) {
    flash(tokStatus, "That token contains characters a Nest token can't have (often a smart dash or " +
      "quote from copy-paste) — re-copy it from the source.", 8000);
    return;
  }
  chrome.storage.local.set({ accessToken: v }, function () {
    tokInput.value = "";
    tokInput.placeholder = "a token is saved (paste to replace)";
    flash(tokStatus, "Token saved.");
  });
}

function clearToken() {
  chrome.storage.local.remove("accessToken", function () {
    tokInput.value = "";
    tokInput.placeholder = "paste the token";
    flash(tokStatus, "Token cleared.");
  });
}

document.getElementById("save").addEventListener("click", function () { save(epInput.value); });
document.getElementById("reset").addEventListener("click", function () { save(DEFAULT_ENDPOINT); });
document.getElementById("saveTok").addEventListener("click", function () { saveToken(tokInput.value); });
document.getElementById("clearTok").addEventListener("click", clearToken);
load();
