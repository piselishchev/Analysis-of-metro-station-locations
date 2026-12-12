import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import socket

import numpy as np
import pytest

from app import create_app
from app.api.validation import parse_scenario

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def client():
    web = create_app({"TESTING": True, "METRO_DATA": ROOT / "data" / "demo"})
    return web.test_client()


@pytest.mark.parametrize("payload", [
    [], None, {"k": -1}, {"k": 0}, {"k": 31}, {"k": 1.5}, {"k": True},
    {"criteria": []}, {"criteria": "population"}, {"criteria": ["unknown"]},
    {"criteria": [[]]}, {"criteria": ["population", "population"]},
    {"weights": {"train": 0}}, {"weights": {"train": "2"}},
    {"method": "coverage", "weights": {"train": 1}}, {"radius_m": "800"},
    {"unknown_residential_share": 1.1}, {"unknown_residential_share": float("nan")},
    {"weights": {"train": float("inf")}}, {"extra": 2},
])
def test_invalid_is_400(client, payload):
    assert client.post("/api/analysis", json=payload).status_code == 400


def test_custom_weights_sum_to_one_and_zero_is_allowed():
    scenario = parse_scenario({"method": "custom", "weights": {"train": 3, "population": 1, "airport": 0}})
    assert dict(scenario.weights) == {"train": 0.75, "population": 0.25, "airport": 0}


def test_offline_status_and_layers(client, monkeypatch):
    def deny_network(*args, **kwargs):
        raise AssertionError("Offline scenario tried to open a network socket")

    monkeypatch.setattr(socket.socket, "connect", deny_network)
    assert client.get("/").status_code == 200
    assert client.get("/map/Nizhny-Novgorod").status_code == 200
    assert client.get("/api/metadata").json["metric_crs"] == "EPSG:32638"
    base = client.get("/api/layers").json
    with gzip.open(ROOT / "launch" / "map.json.gz", "rt", encoding="utf-8") as snapshot:
        assert json.load(snapshot) == base
    assert len(base["roads"]["features"]) > 100
    assert len(base["metro"]["features"]) == 15
    assert base["metro"]["features"][0]["geometry"]["coordinates"] == pytest.approx([43.858167, 56.242039])
    result = client.post("/api/analysis", json={"k": 3})
    assert result.status_code == 200
    assert result.json["selected_count"] == 3
    assert result.json["metrics"]["additional_people"] > 0


def test_determinism_change_scenario_null_fields_and_constraints(client):
    params = {"k": 2, "distance": "straight", "radius_m": 700}
    first = client.post("/api/analysis", json=params).json
    second = client.post("/api/analysis", json={**params, "distance": "network", "radius_m": 500}).json
    assert first["metrics"] != second["metrics"]
    assert first == client.post("/api/analysis", json=params).json
    assert first["status"] == "heuristic"
    assert all(item["score"] is None for item in first["results"])
    assert sum(item["marginal_people"] for item in first["results"]) == pytest.approx(first["metrics"]["additional_people"])
    result = client.post("/api/analysis", json={"k": 30, "separation_m": 6000, "existing_separation_m": 4000}).json
    assert result["status"] == "insufficient"
    assert result["selected_count"] == result["maximum_found"] < 30
    assert isinstance(result["maximum_proven"], bool)


def test_submit_compatibility_and_exports(client):
    assert client.post("/submit", json={"n_stations": 2, "criteria": []}).status_code == 400
    submitted = client.post("/submit", json={"n_stations": 2, "criteria": ["population"]}).json
    assert submitted["scenario"]["method"] == "custom"
    assert submitted["selected_count"] == 2
    geo = client.post("/api/export/geojson", json={"k": 2})
    assert geo.mimetype == "application/geo+json"
    assert len(geo.json["features"]) == 2
    assert geo.json["metadata"]["units"]["distance"] == "m"
    table = client.post("/api/export/csv", json={"k": 2})
    entries = list(csv.DictReader(io.StringIO(table.get_data(as_text=True).lstrip("\ufeff"))))
    assert len(entries) == 2
    assert entries[0]["suitability"] == "requires_site_review"
    assert 43 < float(entries[0]["lon"]) < 45
    exported_parameters = json.loads(entries[0]["scenario_json"])
    assert client.post("/api/analysis", json=exported_parameters).json["selected_count"] == 2


def test_missing_files_service_unavailable(tmp_path):
    test = create_app({"TESTING": True, "METRO_DATA": tmp_path}).test_client()
    for route in ("/api/metadata", "/api/layers"):
        returned = test.get(route)
        assert returned.status_code == 503
        assert "данные" in returned.json["error"]


def test_dataset_hashes_and_offline_geometry(client):
    root = ROOT / "data" / "demo"
    from app.geo.dataset import read_json
    manifest = read_json(root / "manifest.json")
    for current, info in manifest["files"].items():
        assert hashlib.sha256((root / current).read_bytes()).hexdigest() == info["sha256"]
    validation_root = root.parent / "validation"
    validation = read_json(validation_root / "manifest.json")
    assert hashlib.sha256((validation_root / "worldpop.json.gz").read_bytes()).hexdigest() == validation["sha256"]
    service = client.application.extensions["metro_service"]()
    from shapely.geometry import Point
    points = service.city.demand.points
    assert np.isfinite(points).all()
    assert all(service.city.boundary.covers(Point(*xy)) for xy in points)
