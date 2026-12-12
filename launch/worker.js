"use strict";

const runtime = "https://cdn.jsdelivr.net/pyodide/v0.29.3/full/";
const projectRoot = new URL("../", self.location.href);
const sources = [
  "app/__init__.py", "app/config.py", "app/domain.py",
  "app/analysis/candidates.py", "app/analysis/evaluation.py", "app/analysis/optimization.py",
  "app/analysis/population.py", "app/analysis/scoring.py",
  "app/api/routes.py", "app/api/validation.py", "app/services/analysis.py",
  "app/geo/dataset.py", "app/geo/geometry.py", "app/geo/network.py",
  "data/demo/manifest.json", "data/demo/stations.json", "data/demo/boundary.geojson",
  "data/demo/demand.json.gz", "data/demo/drive.graphml.gz"
];
// Pure-Python dependencies are pinned to the same releases as requirements.txt.
const wheels = [
  ["ec/f9/7f9263c5695f4bd0023734af91bedb2ff8209e8de6ead162f35d8dc762fd/flask-3.1.2-py3-none-any.whl",
   "ca1d8112ec8a6158cc29ea4858963350011b5c846a414cdb7a954aa9e967d03c"],
  ["a1/38/df03f564f43cec2684823f3cccae1a652ee7face1cbaa76fb223096e64d7/werkzeug-3.1.9-py3-none-any.whl",
   "6392e50c78460ba618e5b21f08a71f59c99ce99cdc6cf6e3dd7e6ccca8754fab"],
  ["04/96/92447566d16df59b2a776c0fb82dbc4d9e07cd95062562af01e408583fc4/itsdangerous-2.2.0-py3-none-any.whl",
   "c6242fc49e35958c8b15141343aa660db5fc54d4f13a1db01a3f5891b98700ef"],
  ["10/cb/f2ad4230dc2eb1a74edf38f1a38b9b52277f75bef262d8908e60d957e13c/blinker-1.9.0-py3-none-any.whl",
   "ba0efaa9080b619ff2f3459d1d500c57bddea4a6b424b60a91141db6fd2f08bc"],
  ["9e/c9/b2622292ea83fbb4ec318f5b9ab867d0a28ab43c5717bb85b0a5f6b3b0a4/networkx-3.6.1-py3-none-any.whl",
   "d47fbf302e7d9cbbb9e2555a0d267983d2aa476bac30e90dfbe5669bd57f3762"]
];

async function download(url, digest) {
  const response = await fetch(url, {signal: AbortSignal.timeout(120000)});
  if (!response.ok) throw new Error(url + " HTTP " + response.status);
  const bytes = new Uint8Array(await response.arrayBuffer());
  if (digest) {
    const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    if (Array.from(hash, byte => byte.toString(16).padStart(2, "0")).join("") !== digest) {
      throw new Error("Checksum mismatch: " + url);
    }
  }
  return bytes;
}

async function initialize() {
  importScripts(runtime + "pyodide.js");
  const [py, files, packages] = await Promise.all([
    loadPyodide({indexURL: runtime}),
    Promise.all(sources.map(path => download(new URL(path, projectRoot)))),
    Promise.all(wheels.map(([path, hash]) => download("https://files.pythonhosted.org/packages/" + path, hash)))
  ]);
  await py.loadPackage(["numpy", "scipy", "pyproj", "shapely", "click", "jinja2"]);
  const root = py.FS.cwd();
  for (const bytes of packages) py.unpackArchive(bytes, "zip", {extractDir: root});
  for (const [index, path] of sources.entries()) {
    py.FS.mkdirTree(path.slice(0, path.lastIndexOf("/")));
    const bytes = files[index];
    if (path.endsWith(".gz") && bytes[0] !== 31) {
      const file = new Blob([bytes]).stream().pipeThrough(new CompressionStream("gzip"));
      py.FS.writeFile(path, new Uint8Array(await new Response(file).arrayBuffer()));
    } else {
      py.FS.writeFile(path, bytes);
    }
  }
  postMessage({progress: "Готовим карту и дорожную сеть Нижнего Новгорода…"});
  return py.runPython(`
from app import create_app
client = create_app({"TESTING": True}).test_client()
client.get("/api/metadata")

def request_api(path, body):
    if body is None:
        response = client.get(path)
    else:
        response = client.post(path, data=body, content_type="application/json")
    return (response.status_code, response.content_type, response.get_data(as_text=True))

request_api
`);
}

const ready = initialize().then(request => {
  postMessage({progress: "Локальные дороги и граница города"});
  return request;
}).catch(error => {
  postMessage({fatal: String(error)});
  return null;
});
self.onmessage = async ({data}) => {
  const request = await ready;
  if (!request) return;
  try {
    const result = request(data.path, data.body);
    const [status, type, body] = result.toJs();
    result.destroy();
    postMessage({id: data.id, status, type, body});
  } catch (error) {
    postMessage({id: data.id, error: String(error)});
  }
};
