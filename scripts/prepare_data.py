"""Build the offline city dataset from the checked input snapshot."""

import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import io
import json
from pathlib import Path
import shutil
from zipfile import ZipFile

import numpy as np
from shapely import make_valid
from shapely.geometry import Point, mapping, shape
from shapely.ops import transform
from shapely.prepared import prep

from app.analysis.population import classify_building, parse_floors
from app.geo.dataset import read_json
from app.geo.geometry import CRS_METRIC, DEMAND_STEP, PROJECT, cell_key, clipped_cell

ARCHIVE_SHA = "8356d440d7d170510745f302fb3de9dcd08c7d890b38dee5e601d100aaab336a"
BOUNDARY = "4a9ca58356d6568170a84afe6db145d53467151b.json"
OSM_BUILDINGS = "fa8890c6a9ddb7b0fc93d3525517176953945a48.json"
ATTRIBUTION = "© OpenStreetMap contributors"
OSM_LICENSE = "https://www.openstreetmap.org/copyright"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def write_compressed(path, payload):
    with path.open("wb") as destination:
        with gzip.GzipFile(filename="", mode="wb", fileobj=destination, mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, separators=(",", ":"), ensure_ascii=False)


def building_data(cache, raw, boundary):
    tags = {
        (element["type"], element["id"]): element["tags"]
        for element in raw["elements"] if "building" in element.get("tags", {})
    }
    boundary_test = prep(boundary)
    weights = defaultdict(lambda: np.zeros(4))
    inventory = []
    audit = Counter()
    seen = set()

    for feature in cache["features"]:
        properties = feature["properties"]
        identifier = (properties["element"], properties["id"])
        if identifier in seen:
            audit["duplicate_id"] += 1
            continue
        seen.add(identifier)
        attributes = tags.get(identifier)
        building = attributes.get("building") if attributes else None
        floors_tag = attributes.get("building:levels") if attributes else None
        floors = parse_floors(floors_tag)
        use = classify_building(building)
        audit[f"type_{use}"] += 1
        audit["restored_tags" if attributes else "missing_tags"] += 1
        audit["observed_floors" if floors is not None else "needs_floor_imputation"] += 1
        geometry = shape(feature["geometry"])
        area = 0
        x = y = None
        if geometry.geom_type in ("Polygon", "MultiPolygon") and boundary_test.intersects(geometry):
            clipped = boundary.intersection(make_valid(geometry))
            area = clipped.area
            if area > 0:
                point = clipped.representative_point()
                x, y = point.x, point.y
                if use != "nonresidential":
                    index = (0 if use == "residential" else 2) + (floors is None)
                    weights[cell_key(x, y, DEMAND_STEP)][index] += area * (floors if floors is not None else 1)
        audit["no_polygon_area_inside" if area == 0 else "polygon_area_inside"] += 1
        inventory.append([*identifier, building, floors_tag, floors, floors is None, bool(attributes),
                          round(area, 2), round(x, 3) if x is not None else None,
                          round(y, 3) if y is not None else None])

    rows = []
    for key, values in sorted(weights.items()):
        polygon = clipped_cell(boundary, DEMAND_STEP, key)
        square_center = Point(*[(i + 0.5) * DEMAND_STEP for i in key])
        point = square_center if polygon.contains(square_center) else polygon.representative_point()
        rows.append([*key, point.x, point.y, *(round(float(value), 6) for value in values)])
    return rows, inventory, dict(sorted(audit.items()))


def prepare(source, out, archive, walk=None):
    if archive is not None:
        if digest(archive) != ARCHIVE_SHA:
            raise ValueError("SHA-256 входного ZIP не совпадает с ТЗ")
        if source is None:
            raise ValueError("Укажите отдельный каталог для распаковки")
        source.mkdir(parents=True, exist_ok=False)
        with ZipFile(archive, metadata_encoding="cp866") as snapshot:
            snapshot.extractall(source)
    if source is None:
        raise ValueError("Укажите --source или --archive вместе с --source")
    out.mkdir(parents=True, exist_ok=True)

    cache = source / "data" / "osmnx_cache"
    city = source / "data" / "cities" / "Нижний_Новгород"
    boundary_response = read_json(cache / BOUNDARY)[0]
    boundary_wgs = make_valid(shape(boundary_response["geojson"]))
    boundary = make_valid(transform(PROJECT.transform, boundary_wgs))
    west, south, east, north = boundary_wgs.bounds
    if not (42 < west < east < 46 and 55 < south < north < 58):
        raise ValueError("Неожиданное положение границы относительно EPSG:32638")
    write_json(out / "boundary.geojson", {
        "type": "Feature", "geometry": mapping(boundary_wgs),
        "properties": {"osm_type": "relation", "osm_id": boundary_response["osm_id"], "attribution": ATTRIBUTION},
    })

    coordinates = read_json(city / "city_data.json")["coords"]
    station_labels = read_json(Path(__file__).with_name("station_labels.json"))
    if len(station_labels["metro"]) != len(coordinates["metro_stations"]):
        raise ValueError("Число станций отличается от архивного снимка")
    write_json(out / "stations.json", {
        "metro": [
            {"id": f"metro-{i:02d}", "lat_lon": location, **label}
            for i, (location, label) in enumerate(zip(coordinates["metro_stations"], station_labels["metro"]), 1)
        ],
        "rail": coordinates["train_stations"],
        "center": coordinates["center"], "airport": coordinates["airport"],
        "sources": station_labels["sources"],
    })

    raw = read_json(cache / OSM_BUILDINGS)
    demand, buildings, counts = building_data(read_json(cache / "buildings_cache.json"), raw, boundary)
    write_compressed(out / "demand.json.gz", demand)
    write_compressed(out / "buildings.json.gz", buildings)

    drive = city / "graph_drive.graphml"
    for kind, graph in (("drive", drive), ("walk", walk)):
        if graph is not None:
            with graph.open("rb") as original, (out / f"{kind}.graphml.gz").open("wb") as destination:
                with gzip.GzipFile(filename="", mode="wb", fileobj=destination, mtime=0) as compressed:
                    shutil.copyfileobj(original, compressed)
    network_type = "walk" if walk is not None else "drive_proxy"
    snapshot = raw["osm3s"]["timestamp_osm_base"]
    files = {file.name: {"sha256": digest(file), "bytes": file.stat().st_size}
             for file in sorted(out.iterdir()) if file.name != "manifest.json"}
    write_json(out / "manifest.json", {
        "version": "nn-2026.02-walk" if walk else "nn-2026.02-drive-v1", "city": "Нижний Новгород",
        "metric_crs": CRS_METRIC, "geojson_crs": "EPSG:4326 (долгота, широта, RFC 7946)",
        "bbox_lonlat": [west, south, east, north], "city_area_km2": round(boundary.area / 1e6, 3),
        "network_type": network_type, "archive_sha256": ARCHIVE_SHA,
        "license": "ODbL-1.0 для слоёв из OSM", "license_url": OSM_LICENSE, "attribution": ATTRIBUTION,
        "building_snapshot": snapshot, "drive_snapshot": "2026-02-20", "boundary_snapshot": None,
        "walk_source": "OSM Overpass; дата создания сохранена в GraphML" if walk else None,
        "population_quality": "Модельная оценка, без демографической калибровки",
        "building_counts": counts, "demand_cell_count": len(demand), "demand_step_m": DEMAND_STEP,
        "source_hashes": {p.name: digest(p) for p in
                          (cache / BOUNDARY, cache / OSM_BUILDINGS, cache / "buildings_cache.json",
                           drive, city / "city_data.json", *((walk,) if walk else ()))},
        "columns": {
            "buildings": ["element", "osm_id", "building", "levels_tag", "observed_floors", "imputed_floors",
                          "osm_tag_match", "inside_footprint_m2", "x_m", "y_m"],
            "demand": ["i", "j", "x_m", "y_m", "known_residential_floor_area_m2", "missing_residential_footprint_m2",
                       "known_unknown_floor_area_m2", "missing_unknown_footprint_m2"],
        },
        "files": files,
        "reproduction": "python -m scripts.prepare_data --source PATH_TO_EXTRACTED_ARCHIVE",
    })
    print(f"Готовый набор: {len(demand)} ячеек, {len(buildings)} зданий, сеть {network_type}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--out", type=Path, default=Path("data/demo"))
    parser.add_argument("--walk", type=Path, help="Проверенный локальный GraphML сети walk")
    args = parser.parse_args()
    prepare(args.source, args.out, args.archive, args.walk)


if __name__ == "__main__":
    main()
