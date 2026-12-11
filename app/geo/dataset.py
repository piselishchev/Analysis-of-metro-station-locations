import gzip
import json
from pathlib import Path

import numpy as np
from shapely import make_valid
from shapely.geometry import shape
from shapely.ops import transform

from app.domain import CityDataset, DemandGrid, Station
from app.geo.geometry import DEMAND_STEP, PROJECT, cell_id, clipped_cell


def read_json(path: Path):
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            return json.load(stream)
    return json.loads(path.read_text(encoding="utf-8"))


def station(identifier: str, point: list[float], name: str | None = None, opened: str | None = None) -> Station:
    lat, lon = point
    x, y = PROJECT.transform(lon, lat)
    return Station(identifier, lon, lat, x, y, name, opened)


def load_city(path: Path) -> CityDataset:
    manifest = read_json(path / "manifest.json")
    if manifest["metric_crs"] != PROJECT.target_crs.to_string():
        raise ValueError("Несовместимая метрическая система координат")
    boundary = make_valid(transform(PROJECT.transform, shape(read_json(path / "boundary.geojson")["geometry"])))
    points, components, polygons, identifiers = [], [], [], []
    for i, j, x, y, *weights in read_json(path / "demand.json.gz"):
        key = (i, j)
        identifiers.append(cell_id(DEMAND_STEP, key))
        points.append((x, y))
        components.append(weights)
        polygons.append(clipped_cell(boundary, DEMAND_STEP, key))
    point_array = np.array(points, dtype=float).reshape(-1, 2)
    component_array = np.array(components, dtype=float).reshape(-1, 4)
    point_array.flags.writeable = component_array.flags.writeable = False
    demand = DemandGrid(point_array, component_array, tuple(polygons), tuple(identifiers))
    sites = read_json(path / "stations.json")
    return CityDataset(
        manifest, boundary,
        tuple(station(row["id"], row["lat_lon"], row.get("name"), row.get("opened")) for row in sites["metro"]),
        tuple(station(f"rail-{i:02d}", point) for i, point in enumerate(sites["rail"], 1)),
        station("center", sites["center"], "Центр города"),
        station("airport", sites["airport"], "Аэропорт"),
        demand,
    )
