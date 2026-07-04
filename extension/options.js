// Nest Capture options: read/write the capture endpoint in chrome.storage.sync.
// Default is the Railway hub so the extension captures cross-device out of the box.
var DEFAULT_ENDPOINT = "https://nest-production-10b7.up.railway.app/capture";

var epInput = document.getElementById("ep");
var status = document.getElementById("status");

function flash(msg) {
  status.textContent = msg;
  setTimeout(function () { status.textContent = ""; }, 1600);
}

function load() {
  chrome.storage.sync.get({ captureEndpoint: DEFAULT_ENDPOINT }, function (items) {
    epInput.value = (items && items.captureEndpoint) || DEFAULT_ENDPOINT;
  });
}

function save(value) {
  var v = (value || "").trim() || DEFAULT_ENDPOINT;
  chrome.storage.sync.set({ captureEndpoint: v }, function () {
    epInput.value = v;
    flash("Saved.");
  });
}

document.getElementById("save").addEventListener("click", function () { save(epInput.value); });
document.getElementById("reset").addEventListener("click", function () { save(DEFAULT_ENDPOINT); });
load();
