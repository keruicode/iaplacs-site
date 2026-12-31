const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync("app.js", "utf8");
function createApp() {
  const state = {};
  const pageConfig = {
    service: "ningxia", autoSelectLatestSource: true,
    sources: [{ id: "huan" }, { id: "tianhe" }],
  };
  const context = vm.createContext({
    state, pageConfig, document: { body: { dataset: {} } },
    console: { error: assert.fail, warn: assert.fail },
    setupImageViewer() {}, setupDataSourceSwitch() {}, setupForecastViewMode() {},
    setupAirportFeedback() {}, render() {}, setRefreshState() {}, showError: assert.fail,
    normalizeForecastData: (data) => data,
    currentSelection: () => ({}), chooseRunIndex: () => 0, chooseProductIndex: () => 0,
    chooseLeadIndex: () => 0, currentRun() {}, currentProduct() {},
    limitCatalogRuns: (data) => data,
    addNationalFallbackToLatestRun: (data, ids, frame) => ({ ...data, fallback: frame.file }),
  });
  for (const name of [
    "init", "selectLatestSource", "loadForecast", "addHuanNationalFallback",
    "selectService", "nationalFrameIds", "serviceHasRenderableFrames", "findFrame",
    "normalizeCatalogLabels", "hourRange", "twoDigits", "bjtParts",
  ]) {
    const start = source.search(new RegExp("^(?:async )?function " + name + "[(]", "m"));
    assert.notEqual(start, -1, name);
    vm.runInContext(source.slice(start, source.indexOf("\n}", start) + 2), context);
  }
  return context;
}

function run(when, national = true) {
  const frames = [{ id: "ningxia_region", file: "regional.png" }];
  if (national) frames.push({ id: "worknx_national", file: when + ".png" });
  return { id: when, run_time: when, products: [{ frames }] };
}
function catalog(...runs) {
  return { services: { ningxia: { latest_run: runs[0].id, runs } } };
}
const now = "2026-12-31T18:00:00Z";
const before = "2026-12-31T12:00:00Z";

test("initial selection reuses the current catalog; refresh still goes to the network", async () => {
  const app = createApp();
  const hits = [];
  app.fetchForecastDataForSource = ({ id }) => {
    hits.push(id);
    return catalog(run(id === "huan" ? now : before));
  };
  app.fetchForecastData = () => app.fetchForecastDataForSource({ id: app.state.sourceId });
  await app.init();
  assert.equal(app.state.sourceId, "huan");
  assert.equal(app.state.service.latest_run, now);
  assert.deepEqual(hits, ["huan", "tianhe"]);
  await app.loadForecast({ preserveSelection: true });
  assert.deepEqual(hits, ["huan", "tianhe", "huan"]);
  app.pageConfig.autoSelectLatestSource = false;
  await app.init();
  assert.deepEqual(hits, ["huan", "tianhe", "huan", "huan"]);
});

test("no substitution from a different model run, including missing timestamps", async () => {
  const app = createApp();
  const local = catalog(run(now, false));
  for (const other of [before, "bad time", "2027-01-01T00:00:00Z"]) {
    app.fetchForecastDataForSource = () => catalog(run(other));
    assert.equal(await app.addHuanNationalFallback(local), local);
  }
  const same = "2027-01-01T02:00:00+08:00";
  app.fetchForecastDataForSource = () => catalog(run("2027-01-01T00:00:00Z"), run(same));
  assert.equal((await app.addHuanNationalFallback(local)).fallback, same + ".png");
  const malformed = catalog(run(null, false));
  assert.equal(await app.addHuanNationalFallback(malformed), malformed);
});

test("legacy wind and temperature are instantaneous; rain stays an interval across midnight", () => {
  const app = createApp();
  const valid_time = "2026-12-31T16:00:00Z";
  const frames = ["aviation_wind", "aviation_temperature", "rain"].map(
    (id) => ({ id: id + "_20270101_00", valid_time }),
  );
  app.normalizeCatalogLabels({ frames });
  for (const item of frames.slice(0, 2)) {
    assert.equal(item.valid_label, "01-01 00:00 BJT");
    assert.equal(app.hourRange(item), "2027-01-01 00:00 BJT");
  }
  assert.equal(app.hourRange(frames[2]), "2026-12-31 23:00-00:00 BJT");
});
