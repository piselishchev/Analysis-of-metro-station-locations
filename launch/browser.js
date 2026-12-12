"use strict";

// The static host has no server. Forward only the app's own API calls to
// the same Flask routes running in a dedicated browser worker.
async function openMetro() {
  if (location.protocol === "file:") {
    location.replace("https://raw.githack.com/piselishchev/Analysis-of-metro-station-locations/Fixing/index.html");
    return;
  }
  const nativeFetch = window.fetch.bind(window);
  const worker = new Worker("./launch/worker.js");
  const requests = new Map();
  let serial = 0;
  let failed = false;
  let progress = "Загружаем компоненты для расчёта. Первый запуск может занять несколько минут.";
  function report(message) {
    const status = document.getElementById("map-note") || document.getElementById("startup");
    if (status) status.textContent = message;
  }
  function fail() {
    failed = true;
    worker.terminate();
    const message = "Не удалось загрузить расчёт. Проверьте подключение и обновите страницу.";
    for (const callback of requests.values()) callback.reject(new Error(message));
    requests.clear();
    report(message);
  }
  worker.onerror = fail;
  worker.onmessage = ({data}) => {
    if (data.progress) {
      progress = data.progress;
      report(progress);
      return;
    }
    if (data.fatal) {
      console.error(data.fatal);
      fail();
      return;
    }
    const callback = requests.get(data.id);
    if (!callback) return;
    requests.delete(data.id);
    if (data.error) {
      console.error(data.error);
      callback.reject(new Error("Расчёт прерван. Попробуйте обновить страницу."));
    } else {
      callback.resolve(new Response(data.body, {status: data.status, headers: {"Content-Type": data.type}}));
    }
  };
  window.fetch = (url, options) => {
    if (typeof url !== "string" || !url.startsWith("/api/")) return nativeFetch(url, options);
    if (url === "/api/layers") return initialMap(nativeFetch).catch(() => queryWorker(url, options));
    return queryWorker(url, options);
  };
  function queryWorker(url, options) {
    if (failed) return Promise.reject(new Error("Проверьте подключение и обновите страницу."));
    return new Promise((resolve, reject) => {
      const id = ++serial;
      requests.set(id, {resolve, reject});
      worker.postMessage({id, path: url, body: options?.body});
    });
  }

  const template = await nativeFetch("./app/templates/map.html");
  if (!template.ok || !window.ol) throw new Error("Не удалось загрузить карту");
  const page = new DOMParser().parseFromString(await template.text(), "text/html");
  if (!page.getElementById("map")) throw new Error("Не удалось загрузить интерфейс");
  document.body.replaceChildren(...page.body.childNodes);
  report(progress);
  const client = document.createElement("script");
  client.src = "./app/static/metro.js";
  client.onerror = fail;
  document.head.appendChild(client);
}

async function initialMap(fetchFile) {
  const response = await fetchFile("./launch/map.json.gz", {signal: AbortSignal.timeout(20000)});
  if (!response.ok) throw new Error("Map unavailable");
  const bytes = new Uint8Array(await response.arrayBuffer());
  const stream = new Blob([bytes]).stream();
  // Some CDNs transparently decompress .gz files.
  const body = bytes[0] === 31 ? stream.pipeThrough(new DecompressionStream("gzip")) : stream;
  const map = await new Response(body).json();
  return Response.json(map);
}

openMetro().catch((error) => {
  console.error(error);
  document.getElementById("startup").textContent = "Карта недоступна. Проверьте подключение и обновите страницу.";
});
