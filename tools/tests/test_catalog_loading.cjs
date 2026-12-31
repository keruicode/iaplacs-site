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
    "init", "latestForecast", "selectLatestSource", "loadForecast", "addHuanNationalFallback",
    "selectService", "nationalFrameIds", "serviceHasRenderableFrames", "findFrame",
    "normalizeCatalogLabels", "hourRange", "twoDigits", "bjtParts", "fetchJson",
    "withCacheBuster", "fetchForecastDataForSource",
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

test("same-origin revalidation never mixes sources or caches failed responses", async () => {
  const app = createApp();
  app.catalogCache = new Map();
  app.AbortController = AbortController;
  const timers = new Set();
  app.window = {
    setTimeout(cb) { timers.add(cb); return cb; },
    clearTimeout(cb) { timers.delete(cb); },
  };
  let status = 200;
  const headers = [];
  app.fetch = async (url, opts) => {
    headers.push(opts.headers["If-None-Match"]);
    return {
      type: "basic", ok: status === 200, status,
      headers: { get: () => "v1" },
      json: () => {
        assert.equal(status, 200);
        return catalog(run(now));
      },
    };
  };
  const first = await app.fetchJson("a.json");
  status = 304;
  assert.equal(await app.fetchJson("a.json"), first);
  await assert.rejects(app.fetchJson("b.json"), /304/);
  status = 503;
  app.state.sourceId = "huan";
  app.state.catalog = first;
  await assert.rejects(app.fetchForecastDataForSource({
    id: "huan", manifestUrl: "a.json", fallbackManifestUrl: "legacy.json",
  }), /503/);
  assert.deepEqual(headers, [undefined, "v1", undefined, "v1"]);
  assert.equal(timers.size, 0);
});

test("missing, cross-region or older responses preserve a healthy forecast", async () => {
  const app = createApp();
  const airport = { services: { main: catalog(run(now)).services.ningxia } };
  assert.equal(app.selectService(airport), null);
  app.pageConfig.service = "airport";
  assert.equal(app.selectService(airport), airport.services.main);
  app.pageConfig.service = "ningxia";
  app.state.catalog = catalog(run(now));
  app.state.service = app.selectService(app.state.catalog);
  app.els = {};
  const warnings = [];
  app.setText = (_, message) => warnings.push(message);
  app.console.error = () => {};
  for (const stale of [airport, catalog(run(before)), catalog(run("broken"))]) {
    app.fetchForecastData = () => stale;
    await app.loadForecast({ preserveSelection: true });
    assert.equal(app.state.service.latest_run, now);
    assert.equal(app.state.loading, false);
  }
  assert.equal(warnings.length, 3);
  const description = { title: "能见度", description: "能见度" };
  app.normalizeCatalogLabels(description);
  assert.equal(description.description, "");
});

test("refresh rejects an older edition and a new empty run above valid history", async () => {
  const app = createApp();
  const complete = { ...run(now), publication_time: "2027-01-01T05:55:00+08:00" };
  const provisional = { ...run(now), publication_time: "2026-12-31T21:40:00Z" };
  const replacement = { ...run(now), publication_time: "2026-12-31T22:05:00Z" };
  const empty = { ...run("2027-01-01T00:00:00Z"), products: [] };
  app.state.catalog = catalog(complete);
  app.state.service = app.selectService(app.state.catalog);
  app.state.sourceId = "huan";
  app.els = {};
  app.setText = () => {};
  app.console.error = () => {};
  for (const stale of [catalog(provisional), catalog(empty, complete)]) {
    app.fetchForecastData = () => stale;
    await app.loadForecast({ preserveSelection: true });
    assert.equal(app.latestForecast(app.state.service), complete);
  }
  app.fetchForecastData = () => catalog(replacement);
  await app.loadForecast({ preserveSelection: true });
  assert.equal(app.latestForecast(app.state.service), replacement);
});

test("automatic polling pauses only while hidden", async () => {
  const app = createApp();
  let tick;
  app.pageConfig.refreshMs = 120000;
  app.pageConfig.autoSelectLatestSource = false;
  app.window = { setInterval(cb) { tick = cb; } };
  let hits = 0;
  app.loadForecast = () => { hits++; };
  await app.init();
  app.document.hidden = true;
  tick();
  assert.equal(hits, 1);
  app.document.hidden = false;
  tick();
  assert.equal(hits, 2);
});
