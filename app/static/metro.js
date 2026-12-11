"use strict";

const id = (name) => document.getElementById(name);
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
const fraction = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
const scoreFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 3 });
const coord = new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 5, maximumFractionDigits: 5, useGrouping: false });
const percent = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 1 });
const fmt = (n, formatter = number) => n === null || n === undefined ? "—" : formatter.format(n);
const meters = (n) => n === null || n === undefined ? "—" : fmt(n) + " м";
const methodNames = {
  coverage: "Дополнительный охват", transit: "Близость к ЖД и центру", custom: "Свои критерии",
  population: "Спрос в макроячейке", legacy: "Исходная формула"
};
const methodNotes = {
  coverage: "Приоритет у точек, которые охватывают ранее неохваченный спрос.",
  transit: "Близость к ЖД получает вес 0,7, близость к центру — 0,3. Данные о пересадках не входят в расчёт.",
  custom: "Ранжирование по сочетанию выбранных критериев.",
  population: "Порядок определяет модельная оценка спроса в макроячейке.",
  legacy: "Исходные формулы применяются к общему набору точек и текущим ограничениям."
};
const criteriaLabels = {
  population: "Спрос в макроячейке", metro: "Удалённость от метро", center: "Близость к центру",
  airport: "Близость к аэропорту", train: "Близость к ЖД"
};
const state = { analysis: null, params: null, saved: null, selected: null, busy: false, extent: null };

async function requestJSON(url, options) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "Сервер не смог выполнить запрос.");
  return data;
}

function postOptions(payload) {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) };
}

const sources = {};
function vector(name, style, visible = true) {
  sources[name] = new ol.source.Vector();
  return new ol.layer.Vector({ source: sources[name], style, visible });
}

function fill(color) { return new ol.style.Fill({ color }); }
function stroke(color, width) { return new ol.style.Stroke({ color, width }); }
function dot(radius, color, edge = "#fff") {
  return new ol.style.Style({ image: new ol.style.Circle({ radius, fill: fill(color), stroke: stroke(edge, 1.5) }) });
}
const coverageStyles = {
  existing: new ol.style.Style({ fill: fill("#e5936260"), stroke: stroke("#ba593645", 0.75) }),
  additional: new ol.style.Style({ fill: fill("#3f70eb5e"), stroke: stroke("#164bd465", 0.8) })
};
const demandStyles = [dot(1.5, "#6448a69e", "#71609a40"), dot(2.4, "#6246a3b0", "#71609a40"), dot(3.4, "#523883cb", "#71609a40")];
const proposalStyles = new Map();
function proposedStyle(feature) {
  const rank = feature.get("rank");
  const selected = feature.get("id") === state.selected;
  const key = String(rank) + ":" + String(selected);
  if (!proposalStyles.has(key)) {
    proposalStyles.set(key, [
      ...(selected ? [dot(15, "#c5d3ff", "#3159bd")] : []),
      new ol.style.Style({
        image: new ol.style.Circle({ radius: 10, fill: fill("#164bd4"), stroke: stroke("#fff", 1.5) }),
        text: new ol.style.Text({ text: String(rank), font: "bold 10px system-ui", fill: fill("#fff") })
      })
    ]);
  }
  return proposalStyles.get(key);
}

const base = vector("boundary", new ol.style.Style({
  fill: fill("#f4f6efbe"), stroke: stroke("#546982", 1.7)
}));
const road = vector("roads", new ol.style.Style({ stroke: stroke("#8496a87a", 0.9) }));
const layers = {
  grid: vector("grid", new ol.style.Style({ stroke: new ol.style.Stroke({ color: "#4e69889a", width: 0.8, lineDash: [4, 3] }) }), false),
  demand: vector("demand", (feature) => demandStyles[feature.get("people") >= 150 ? 2 : feature.get("people") >= 40 ? 1 : 0], false),
  coverage: vector("coverage", (feature) => coverageStyles[feature.get("status")]),
  rail: vector("rail", dot(5, "#216653"), false),
  metro: vector("metro", dot(6.5, "#ab421d")),
  proposals: vector("proposals", proposedStyle)
};

const tileURL = document.body.dataset.tileUrl;
const tiles = tileURL ? new ol.layer.Tile({ source: new ol.source.OSM({ url: tileURL }) }) : null;
if (tiles) {
  tiles.getSource().on("tileloaderror", () => {
    tiles.setVisible(false);
    id("map-note").textContent = "Тайлы недоступны, показаны локальные дороги";
  });
}

const view = new ol.View({ center: ol.proj.fromLonLat([43.93, 56.30]), zoom: 11, minZoom: 8, maxZoom: 18 });
const map = new ol.Map({
  target: "map", view, keyboardEventTarget: id("map"),
  layers: [...(tiles ? [tiles] : []), base, road, layers.grid, layers.coverage, layers.demand,
           layers.rail, layers.metro, layers.proposals],
  controls: ol.control.defaults.defaults({ attribution: Boolean(tiles), rotate: false })
    .extend([new ol.control.ScaleLine()])
});
const geojson = new ol.format.GeoJSON();
function setLayer(key, data) {
  const source = sources[key];
  source.clear();
  source.addFeatures(geojson.readFeatures(data, { dataProjection: "EPSG:4326", featureProjection: "EPSG:3857" }));
}

function fitMap() {
  if (state.extent) view.fit(state.extent, { padding: [22, 22, 24, 22], maxZoom: 14 });
}

id("fit-map").addEventListener("click", fitMap);
for (const input of document.querySelectorAll("[data-layer]")) {
  input.addEventListener("change", () => layers[input.dataset.layer].setVisible(input.checked));
}
if (matchMedia("(max-width: 780px)").matches) id("map-layers").open = false;

map.on("singleclick", (event) => {
  const feature = map.forEachFeatureAtPixel(event.pixel, (hit) => hit, {
    hitTolerance: 5, layerFilter: (layer) => [layers.proposals, layers.metro, layers.rail].includes(layer)
  });
  const popup = id("map-popup");
  if (!feature) {
    popup.hidden = true;
    return;
  }
  const site = state.analysis?.results.find((result) => result.id === feature.get("id"));
  if (site) selectSite(site.id, false);
  const [lon, lat] = ol.proj.toLonLat(feature.getGeometry().getCoordinates());
  popup.textContent = [feature.get("name") || "Железнодорожная станция",
    fmt(lat, coord) + "° с. ш.", fmt(lon, coord) + "° в. д.", feature.get("opened")].filter(Boolean).join(" · ");
  popup.hidden = false;
});

async function loadMap() {
  try {
    const data = await requestJSON("/api/layers");
    for (const key of ["boundary", "roads", "metro", "rail"]) setLayer(key, data[key]);
    state.extent = sources.boundary.getExtent();
    fitMap();
    const info = data.metadata;
    id("dataset-label").textContent = "Снимок зданий " + info.building_snapshot.slice(0, 10) + " · локальные данные";
    if (info.network_type === "drive_proxy") {
      id("network-option").textContent = "По дорогам (приближение)";
      id("network-notice").textContent = "Используется направленная автомобильная сеть. Доступность пешком может отличаться.";
    } else {
      id("network-option").textContent = "По пешеходной сети";
      id("network-notice").textContent = "Пешеходная сеть OSM и привязка точек до " + info.snap_limit_m + " м.";
    }
  } catch (error) {
    id("map-error").textContent = "Локальная карта недоступна. " + error.message;
    id("map-error").hidden = false;
  }
}

function formPayload() {
  const form = new FormData(id("scenario-form"));
  const params = { method: form.get("method"), distance: form.get("distance") };
  for (const key of ["k", "radius_m", "grid_m", "separation_m", "existing_separation_m", "floor_default"]) {
    params[key] = Number(form.get(key));
  }
  params.unknown_residential_share = Number(form.get("res_share")) / 100;
  if (params.method === "custom") {
    params.weights = Object.fromEntries([...document.querySelectorAll("[data-weight]")]
      .map((field) => [field.dataset.weight, Number(field.value)]));
  }
  return params;
}

function status(text, error = false) {
  const outlet = id("request-status");
  outlet.textContent = text;
  outlet.classList.toggle("error", error);
}

function element(tag, content, className) {
  const item = document.createElement(tag);
  if (content !== undefined) item.textContent = content;
  if (className) item.className = className;
  return item;
}

function bar(label, amount, total) {
  const value = total > 0 ? amount / total : null;
  const row = element("div", undefined, "barrow");
  const track = element("div", undefined, "track");
  const progress = element("span", undefined, "bar");
  progress.style.width = (value === null ? 0 : value * 100) + "%";
  track.append(progress);
  row.append(element("span", label), track, element("span", fmt(value, percent)));
  return row;
}

function renderList() {
  const sort = id("sort-results").value;
  const rows = [...state.analysis.results].sort((a, b) => sort === "marginal_people" ?
    b.marginal_people - a.marginal_people || a.rank - b.rank : a[sort] - b[sort]);
  const items = rows.map((site) => {
    const li = element("li");
    const button = element("button");
    button.type = "button";
    button.dataset.site = site.id;
    button.setAttribute("aria-pressed", String(site.id === state.selected));
    button.append(element("span", "Станция " + site.rank), element("small", "+" + fmt(site.marginal_people) + " чел."));
    button.addEventListener("click", () => selectSite(site.id, true));
    li.append(button);
    return li;
  });
  id("station-list").replaceChildren(...items);
}

function selectSite(siteID, pan) {
  const site = state.analysis?.results.find((row) => row.id === siteID);
  if (!site) return;
  state.selected = siteID;
  layers.proposals.changed();
  for (const button of id("station-list").querySelectorAll("button[data-site]")) {
    button.setAttribute("aria-pressed", String(button.dataset.site === siteID));
  }
  if (pan) {
    view.animate({ center: ol.proj.fromLonLat([site.lon, site.lat]), zoom: Math.max(13, view.getZoom()), duration: 200 });
    id("map-popup").hidden = true;
  }
  const detail = id("site-detail");
  const list = element("dl");
  const fields = [
    ["Координаты", fmt(site.lat, coord) + "°, " + fmt(site.lon, coord) + "°"],
    ["До действующего метро", meters(site.point.metro_m)],
    ["До ЖД", meters(site.point.rail_m)],
    ["До центра", meters(site.point.center_m)],
    ["До аэропорта", meters(site.point.airport_m)],
    ["Размер макроячейки", fmt(site.cell.area_m2 / 1e6, fraction) + " км²"],
    ["Спрос в макроячейке", fmt(site.cell.demand_people) + " оц. чел."],
    ["Плотность в макроячейке", fmt(site.cell.density_people_km2) + " чел./км²"],
    ["Примыкающие соединения", String(site.point.street_connections)]
  ];
  for (const [name, item] of Object.entries(site.criteria)) {
    if (item.weight > 0) fields.push([criteriaLabels[name] + " · вклад", fmt(item.contribution, scoreFormat)]);
  }
  for (const [label, value] of fields) list.append(element("dt", label), element("dd", value));
  detail.replaceChildren(element("h3", "Станция " + site.rank), list,
    element("p", "Координаты узла сети. Пригодность точки требует проверки.", "field-note"));
  detail.hidden = false;
}

function renderAnalysis(result) {
  state.analysis = result;
  state.selected = result.results[0]?.id || null;
  for (const [key, data] of Object.entries(result.layers)) setLayer(key, data);
  const m = result.metrics;
  id("result-empty").hidden = true;
  id("result-content").hidden = false;
  id("result-count").hidden = false;
  id("result-count").textContent = result.selected_count + " из " + result.scenario.k;
  id("additional").textContent = "+" + fmt(m.additional_people) + " оц. чел.";
  id("additional-share").textContent = fmt(m.additional_city_share, percent) + " городского спроса · " +
    fmt(m.additional_unserved_share, percent) + " ранее неохваченного";
  id("coverage-chart").replaceChildren(bar("До", m.covered_before_people, m.city_demand_people),
    bar("После", m.covered_after_people, m.city_demand_people));
  const statuses = {
    optimal: "Точное решение для набора кандидатов.",
    heuristic: "Эвристический выбор.",
    insufficient: (result.maximum_proven ? "Доказанный максимум: " : "Найдено допустимых точек: ") + result.maximum_found + "."
  };
  id("result-state").textContent = statuses[result.status] + " " + result.scenario.radius_m + " м · " + result.distance_label + ".";
  id("result-warnings").textContent = result.warnings.join(" ");
  id("map-note").textContent = "Охват по ячейкам · " + result.scenario.radius_m + " м · " + result.distance_label;
  id("site-detail").hidden = true;
  id("map-popup").hidden = true;
  renderList();
  if (state.selected) selectSite(state.selected, false);
  renderComparison();
}

id("method").addEventListener("change", () => {
  const method = id("method").value;
  id("weights").hidden = id("weights").disabled = method !== "custom";
  id("method-summary").textContent = methodNotes[method];
});
id("sort-results").addEventListener("change", renderList);

id("scenario-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (state.busy) return;
  const params = formPayload();
  state.busy = true;
  id("calculate").disabled = true;
  status("Выполняется расчёт…");
  try {
    const result = await requestJSON("/api/analysis", postOptions(params));
    state.params = params;
    renderAnalysis(result);
    status(result.selected_count ? "Расчёт завершён." : "По заданным ограничениям подходящие точки отсутствуют.");
  } catch (error) {
    status(error.message, true);
  } finally {
    state.busy = false;
    id("calculate").disabled = false;
  }
});

function renderComparison() {
  if (!state.saved || !state.analysis) return;
  const comparison = id("comparison");
  id("comparison-empty").hidden = true;
  comparison.hidden = false;
  const a = state.saved, b = state.analysis;
  if (a.scenario.radius_m !== b.scenario.radius_m || a.scenario.distance !== b.scenario.distance) {
    comparison.textContent = "Для сравнения задайте одинаковые радиус и способ измерения расстояния.";
    return;
  }
  const table = element("table");
  const headings = element("tr");
  for (const heading of ["Показатель", "Сохранённый", "Текущий"]) headings.append(element("th", heading));
  const head = element("thead");
  head.append(headings);
  table.append(head);
  const body = element("tbody");
  for (const [label, saved, current] of [
    ["Сценарий", methodNames[a.scenario.method], methodNames[b.scenario.method]],
    ["Число станций", a.selected_count, b.selected_count],
    ["Охват после, оц. чел.", fmt(a.metrics.covered_after_people), fmt(b.metrics.covered_after_people)],
    ["Дополнительно, оц. чел.", fmt(a.metrics.additional_people), fmt(b.metrics.additional_people)],
    ["Доля городского спроса", fmt(a.metrics.additional_city_share, percent), fmt(b.metrics.additional_city_share, percent)]
  ]) {
    const row = element("tr");
    row.append(element("th", label), element("td", saved), element("td", current));
    body.append(row);
  }
  table.append(body);
  comparison.replaceChildren(table);
}

id("pin-result").addEventListener("click", () => {
  state.saved = state.analysis;
  renderComparison();
  status("Сценарий сохранён для сравнения.");
});

async function download(kind) {
  if (!state.params) return;
  const button = id("export-" + kind);
  button.disabled = true;
  try {
    const response = await fetch("/api/export/" + kind, postOptions(state.params));
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.error || "Выгрузка недоступна.");
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "metro-analysis." + kind;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    status(error.message, true);
  } finally {
    button.disabled = false;
  }
}

id("export-csv").addEventListener("click", () => download("csv"));
id("export-geojson").addEventListener("click", () => download("geojson"));
loadMap();
