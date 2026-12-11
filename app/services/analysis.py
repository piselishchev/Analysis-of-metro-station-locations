from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import RLock

import numpy as np
from scipy.sparse import csr_matrix
from scipy.spatial.distance import cdist
from shapely.geometry import Point

from app.analysis.candidates import conflicts, generate_candidates, prepare_macro
from app.analysis.evaluation import evaluate_coverage
from app.analysis.optimization import select_sites
from app.analysis.population import estimate_demand
from app.analysis.scoring import TRANSIT_WEIGHTS, legacy_score, normalized_features
from app.domain import Candidate, Scenario, Station
from app.geo.dataset import load_city
from app.geo.geometry import UNPROJECT, cell_id, cell_key, collection, geojson_feature
from app.geo.network import RoadNetwork, SNAP_LIMIT_M, Snap, distances, nearest_distances, xy_for

MAX_RADIUS_M = 1500


@dataclass(frozen=True, slots=True)
class PreparedGrid:
    cells: dict
    candidates: tuple[Candidate, ...]
    xy: np.ndarray
    distances_under_limit: csr_matrix


def finite(value) -> float | None:
    return float(value) if np.isfinite(value) else None


class AnalysisService:
    def __init__(self, location: Path):
        self.city = load_city(location)
        selected = "walk" if self.city.manifest["network_type"] == "walk" else "drive"
        self.network = RoadNetwork.load(location / f"{selected}.graphml.gz", self.city.boundary)
        self.demand_snap = self.network.snap(self.city.demand.points)
        self._lock = RLock()
        self._grids: dict[tuple[int, str], PreparedGrid] = {}
        self._base = None
        self._station_distance: dict[tuple[int, str], dict] = {}

    def metadata(self) -> dict:
        manifest = self.city.manifest
        return {
            "dataset": manifest["version"], "city": manifest["city"], "bbox_lonlat": manifest["bbox_lonlat"],
            "boundary_km2": manifest["city_area_km2"], "metric_crs": manifest["metric_crs"],
            "building_snapshot": manifest["building_snapshot"], "network_type": manifest["network_type"],
            "demand_step_m": manifest["demand_step_m"], "snap_limit_m": SNAP_LIMIT_M,
            "network_nodes": self.network.node_count, "network_arcs": self.network.edge_count,
            "network_components": self.network.component_count,
            "attribution": manifest["attribution"], "license_url": manifest["license_url"],
            "population_quality": manifest["population_quality"],
        }

    def base_layers(self) -> dict:
        with self._lock:
            if self._base is None:
                self._base = {
                    "boundary": collection([geojson_feature(self.city.boundary)]),
                    "roads": collection(geojson_feature(line) for line in self.network.roads if line.length > 0),
                    "metro": self.station_layer(self.city.metro),
                    "rail": self.station_layer(self.city.rail),
                    "metadata": self.metadata(),
                }
            return self._base

    @staticmethod
    def station_layer(stations):
        return collection(geojson_feature(Point(s.x, s.y), id=s.id, name=s.name, opened=s.opened) for s in stations)

    def prepare_grid(self, step: int, mode: str) -> PreparedGrid:
        key = (step, mode)
        with self._lock:
            if key in self._grids:
                return self._grids[key]
            other_mode = "straight" if mode == "network" else "network"
            other = self._grids.get((step, other_mode))
            cells = other.cells if other else prepare_macro(self.city.boundary, step)
            candidates = other.candidates if other else generate_candidates(self.network, cells, step)
            xy = np.array([(c.x, c.y) for c in candidates]).reshape(-1, 2)
            snapped = self.network.snap(xy)
            columns, rows, data = [], [], []
            demand_points = self.city.demand.points
            for start in range(0, len(candidates), 32):
                end = min(start + 32, len(candidates))
                block = (cdist(xy[start:end], demand_points) if mode == "straight" else
                         self.network.to_nodes(self.demand_snap, Snap(snapped.nodes[start:end],
                                                                     snapped.offset_m[start:end]), MAX_RADIUS_M))
                row, column = np.nonzero(block <= MAX_RADIUS_M)
                columns.extend(column)
                rows.extend(row + start)
                data.extend(block[row, column])
            matrix = csr_matrix((data, (rows, columns)), shape=(len(candidates), len(demand_points)))
            self._grids[key] = prepared = PreparedGrid(cells, candidates, xy, matrix)
            return prepared

    def evaluate_points(self, scenario: Scenario, points: np.ndarray, active: tuple[Station, ...] | None = None):
        existing = self.city.metro if active is None else active
        demand = self.city.demand.points
        weights = estimate_demand(self.city.demand, scenario)
        before, _ = nearest_distances(self.network, demand, existing, scenario.distance)
        to_new = distances(self.network, demand, points, scenario.distance)
        unmatched = ~np.isfinite(self.demand_snap.offset_m) if scenario.distance == "network" else np.zeros(
            len(weights), dtype=bool)
        return evaluate_coverage(weights, before, to_new, scenario.radius_m, unmatched)

    def analyze(self, scenario: Scenario, *, active: tuple[Station, ...] | None = None,
                include_layers: bool = True) -> dict:
        prepared = self.prepare_grid(scenario.grid_m, scenario.distance)
        existing = self.city.metro if active is None else active
        other_weights = TRANSIT_WEIGHTS if scenario.method == "transit" else scenario.weights
        used_weights = dict(other_weights)
        parameters = asdict(scenario)
        del parameters["weights"]
        if scenario.method == "custom":
            parameters["weights"] = used_weights
        metro_xy = xy_for(existing)
        existing_straight = cdist(prepared.xy, metro_xy)
        eligible = np.flatnonzero(np.all(existing_straight >= scenario.existing_separation_m, axis=1))
        candidates = tuple(prepared.candidates[i] for i in eligible)
        xy = prepared.xy[eligible]
        demand = self.city.demand.points
        weights = estimate_demand(self.city.demand, scenario)
        before, _ = nearest_distances(self.network, demand, existing, scenario.distance)
        to_metro, metro_id = nearest_distances(self.network, xy, existing, scenario.distance)

        macro_demand = defaultdict(float)
        for (x, y), weight in zip(demand, weights):
            macro_demand[cell_id(scenario.grid_m, cell_key(x, y, scenario.grid_m))] += float(weight)

        proximity = self.proximity(prepared, scenario)
        values = {
            "population": np.array([macro_demand[c.cell_id] for c in candidates]),
            "metro": to_metro,
            **{key: result[eligible] for key, result in proximity.items() if key != "train_id"},
        }
        normalized = normalized_features(values)
        ranking = None
        if scenario.method == "legacy":
            ranking = legacy_score(values)
        elif scenario.method == "population":
            ranking = values["population"]
        elif other_weights:
            ranking = sum(normalized[key] * weight for key, weight in other_weights)

        cover = prepared.distances_under_limit[eligible].copy()
        cover.data = (cover.data <= scenario.radius_m).astype(np.int32)
        cover.eliminate_zeros()
        not_covered = np.where(before > scenario.radius_m, weights, 0)
        solution = select_sites(cover, not_covered, conflicts(candidates, scenario.separation_m), scenario.k, ranking)
        indices = list(solution.indices)
        if ranking is not None:
            indices.sort(key=lambda i: (-ranking[i], i))
        distances_new = distances(self.network, demand, xy[indices], scenario.distance)
        unmatched = ~np.isfinite(self.demand_snap.offset_m) if scenario.distance == "network" else np.zeros(
            len(weights), dtype=bool)
        metrics, covered, gains = evaluate_coverage(weights, before, distances_new, scenario.radius_m, unmatched)

        selected = []
        remaining = not_covered.copy()
        for order, i in enumerate(indices, 1):
            candidate = candidates[i]
            covered_by_site = cover[i].indices
            marginal = float(remaining[covered_by_site].sum())
            remaining[covered_by_site] = 0
            lon, lat = UNPROJECT.transform(candidate.x, candidate.y)
            area = prepared.cells[candidate.cell_id].area
            selected.append({
                "id": candidate.id, "rank": order, "name": f"Предлагаемая станция {order}",
                "lon": lon, "lat": lat, "suitability": "requires_site_review",
                "marginal_people": marginal, "new_people_alone": float(not_covered[covered_by_site].sum()),
                "score": float(ranking[i]) if ranking is not None else None,
                "cell": {"id": candidate.cell_id, "area_m2": area, "demand_people": macro_demand[candidate.cell_id],
                         "density_people_km2": macro_demand[candidate.cell_id] / (area / 1e6)},
                "point": {"metro_m": finite(values["metro"][i]), "metro_id": metro_id[i],
                          "center_m": finite(values["center"][i]), "airport_m": finite(values["airport"][i]),
                          "rail_m": finite(values["train"][i]), "rail_id": proximity["train_id"][eligible[i]],
                          "street_connections": candidate.street_connections, "road_classes": candidate.road_classes},
                "criteria": {key: {"value": finite(values[key][i]), "normalized": float(normalized[key][i]),
                                   "weight": used_weights.get(key),
                                   "contribution": float(normalized[key][i] * used_weights[key])
                                   if key in used_weights else None}
                             for key in values},
            })
        warnings = ["Спрос оценён по площади зданий. Пригодность каждой точки требует проверки."]
        if scenario.distance == "straight":
            warnings.append("Расстояние по прямой игнорирует реки, мосты и разрывы связности.")
        elif self.city.manifest["network_type"] == "drive_proxy":
            warnings.append("Охват по дорожному приближению: направленная автомобильная сеть, а не пешеходные маршруты.")
        if solution.status == "insufficient":
            warnings.append("При заданных ограничениях требуемое число точек не найдено.")
        result = {
            "dataset": self.metadata(), "scenario": parameters, "weights": used_weights,
            "distance_label": ("по прямой" if scenario.distance == "straight" else
                               "пешеходная сеть" if self.city.manifest["network_type"] == "walk" else
                               "дорожное приближение"),
            "units": {"distance": "m", "demand": "estimated_people", "coordinates": "WGS84/lon-lat"},
            "status": solution.status, "selected_count": len(selected), "candidates_count": len(candidates),
            "maximum_found": solution.maximum_found, "maximum_proven": solution.maximum_proven,
            "metrics": metrics, "results": selected, "warnings": warnings,
        }
        if include_layers:
            result["layers"] = self.analysis_layers(prepared, macro_demand, weights, covered, gains, selected)
        return result

    def proximity(self, prepared: PreparedGrid, scenario: Scenario):
        key = (scenario.grid_m, scenario.distance)
        with self._lock:
            if key not in self._station_distance:
                stations = {"center": (self.city.center,), "airport": (self.city.airport,), "train": self.city.rail}
                result = {}
                for name, sites in stations.items():
                    values, ids = nearest_distances(self.network, prepared.xy, sites, scenario.distance)
                    result[name] = values
                    if name == "train":
                        result["train_id"] = ids
                self._station_distance[key] = result
            return self._station_distance[key]

    def analysis_layers(self, prepared, macro_demand, weights, covered, gains, selected):
        demand = self.city.demand
        return {
            "grid": collection(geojson_feature(geometry, cell_id=identifier, people=macro_demand[identifier],
                                               density=macro_demand[identifier] / (geometry.area / 1e6))
                               for identifier, geometry in prepared.cells.items()),
            "demand": collection(geojson_feature(Point(*point), cell_id=identifier, people=float(weight))
                                 for point, identifier, weight in zip(demand.points, demand.ids, weights) if weight > 0),
            "coverage": collection(
                geojson_feature(demand.cells[i], cell_id=demand.ids[i], people=float(weights[i]),
                                status="existing" if covered[i] else "additional")
                for i in np.flatnonzero((covered | gains) & (weights > 0))
            ),
            "proposals": collection({
                "type": "Feature", "geometry": {"type": "Point", "coordinates": [site["lon"], site["lat"]]},
                "properties": site,
            } for site in selected),
        }
