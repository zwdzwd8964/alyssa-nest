// Nest Capture options: read/write the capture endpoint in chrome.storage.sync.
// Default is the Railway hub so the extension captures cross-device out of the box.
// G15.3: the access token (the server's NEST_ACCESS_TOKEN) lives in chrome.storage.LOCAL —
// a secret stays on this device and is never synced to the user's other browsers.
var DEFAULT_ENDPOINT = "https://nest-production-10b7.up.railway.app/capture";

var epInput = document.getElementById("ep");
var status = document.getElementById("status");
var tokInput = document.getElementById("tok");
var tokStatus = document.getElementById("tokStatus");

function flash(el, msg) {
  el.textContent = msg;
  setTimeout(function () { el.textContent = ""; }, 1600);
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
    flash(status, "Saved.");
  });
}

function saveToken(value) {
  var v = (value || "").trim();
  if (!v) { flash(tokStatus, "Paste a token first."); return; }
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
