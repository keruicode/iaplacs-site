const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("app.js", "utf8");
const start = source.indexOf("function scheduleNextHourPrefetch(");
const pending = new Map();
const requested = [];
const panels = [
  { file: "rain1.webp" },
  { file: "rain2.webp", full_file: "rain2.png" },
  { file: "temperature3.png" },
];
const state = { imageRequestId: 1, hourlyPanelIndex: 0, imageSource: panels[0].file };
const context = vm.createContext({
  state, document: { hidden: false }, navigator: { connection: {} },
  window: {
    setTimeout(fn) { pending.set(fn, fn); return fn; },
    clearTimeout(id) { pending.delete(id); },
  },
  Image: class { set src(value) { requested.push(value); } },
  isHourlyView: () => context.hourly,
  hourlyFrames: () => panels,
  currentRun: () => ({}),
  forecastFrameSource: (_, frame) => frame.file,
  NEXT_HOUR_PREFETCH_DELAY_MS: 1200,
});
assert.notEqual(start, -1);
vm.runInContext(source.slice(start, source.indexOf("\nfunction ", start + 1)), context);
const request = () => context.scheduleNextHourPrefetch(state.imageRequestId);
const flush = () => { for (const fn of pending.values()) fn(); pending.clear(); };
request(); // Mosaic view.
context.hourly = true;
context.navigator.connection.saveData = true;
request();
context.navigator.connection.saveData = false;
context.navigator.connection.effectiveType = "3g";
request();
assert.equal(pending.size, 0);
context.navigator.connection.effectiveType = "4g";
request();
state.imageRequestId++;
flush();
context.document.hidden = true;
request();
flush();
assert.deepEqual(requested, []);
context.document.hidden = false;
request();
request();
flush();
request();
flush();
assert.deepEqual(requested, ["rain2.webp"]);
state.hourlyPanelIndex = 1;
request();
flush();
state.hourlyPanelIndex = 2;
request();
flush();
assert.deepEqual(requested, ["rain2.webp", "temperature3.png"]);
const assetFns = source.slice(source.indexOf("function forecastFrameSource("), start);
context.resolveAssetPath = (file) => file;
context.withAssetVersion = (file) => file;
vm.runInContext(assetFns, context);
for (const read of [context.forecastFrameSource, context.viewerFrameSource, context.highQualityFrameSource]) {
  assert.equal(read({}, panels[2]), "temperature3.png");
}
assert.equal(context.highQualityFrameSource({}, panels[1]), "rain2.png");
console.log("PASS: only next hour; no history, mosaics, slow links or stale views");

const fallbackStart = source.indexOf("function requestFrameImage(");
assert.notEqual(fallbackStart, -1);
vm.runInContext(source.slice(fallbackStart, source.indexOf("function setImageState(", fallbackStart)), context);
const loaded = [];
const image = { removeAttribute() {}, set src(value) { loaded.push(value); } };
let current = true;
let failures = 0;
const startFrame = (...files) => context.requestFrameImage(
  image, files, () => current, () => { failures++; },
);
startFrame("preview.webp", "preview.webp", "medium.webp", "frame.png");
assert.deepEqual(loaded, ["preview.webp"]);
image.onerror();
flush();
assert.match(loaded[1], /^preview\.webp\?retry=\d+-1$/);
image.onerror();
image.onerror();
assert.deepEqual(loaded.slice(2), ["medium.webp", "frame.png"]);
assert.equal(failures, 0);
image.onerror();
assert.equal(failures, 1);

// The only source of a PNG-only hour must not become its own fallback.
startFrame("hour.png?v=1", "hour.png?v=1", "hour.png?v=1");
image.onerror();
flush();
assert.match(loaded.at(-1), /^hour\.png\?v=1&retry=\d+-1$/);
image.onerror();
assert.equal(failures, 2);
startFrame("stale.webp", "stale.png");
image.onerror();
current = false;
flush();
image.onerror();
assert.equal(loaded.at(-1), "stale.webp");
assert.equal(failures, 2);
console.log("PASS: same-frame fallbacks only on failure, no stale or duplicate requests");
