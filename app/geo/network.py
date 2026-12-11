from dataclasses import dataclass
from pathlib import Path

import networkx as nx
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree
from scipy.spatial.distance import cdist
from shapely import from_wkt, normalize
from shapely.geometry import LineString, Point
from shapely.ops import transform
from shapely.prepared import prep

from app.domain import Station
from app.geo.geometry import PROJECT

SNAP_LIMIT_M = 300
PROHIBITED_ROADS = {"motorway", "motorway_link", "trunk", "trunk_link", "construction", "proposed", "raceway"}
DENIED_ACCESS = {"private", "no"}


@dataclass(frozen=True, slots=True)
class Snap:
    nodes: np.ndarray
    offset_m: np.ndarray


@dataclass(frozen=True, slots=True)
class SiteOptions:
    neighbours: int
    road_classes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RoadNetwork:
    identifiers: tuple[str, ...]
    points: np.ndarray
    reverse: csr_matrix
    locator: cKDTree
    siting: dict[int, SiteOptions]
    roads: tuple[LineString, ...]
    node_count: int
    edge_count: int
    component_count: int

    def snap(self, points: np.ndarray) -> Snap:
        offset, nodes = self.locator.query(points)
        return Snap(nodes, np.where(offset <= SNAP_LIMIT_M, offset, np.inf))

    def to_nodes(self, query: Snap, targets: Snap, limit: float = np.inf) -> np.ndarray:
        if not targets.nodes.size:
            return np.empty((0, query.nodes.size), dtype=float)
        # The transpose gives each query -> target distance on the original graph.
        paths = dijkstra(self.reverse, indices=targets.nodes, limit=limit)
        return paths[:, query.nodes] + targets.offset_m[:, None] + query.offset_m

    def nearest_to(self, query: Snap, targets: Snap, identifiers: tuple[str, ...]):
        valid = np.flatnonzero(np.isfinite(targets.offset_m))
        if not valid.size:
            return np.full(query.nodes.shape, np.inf), np.full(query.nodes.shape, None)
        arcs = self.reverse.tocoo()
        first_virtual = self.node_count
        virtual = np.arange(first_virtual, first_virtual + len(valid))
        augmented = csr_matrix(
            (np.concatenate((arcs.data, targets.offset_m[valid])),
             (np.concatenate((arcs.row, virtual)), np.concatenate((arcs.col, targets.nodes[valid])))),
            shape=(first_virtual + len(valid), first_virtual + len(valid)),
        )
        paths, _, source = dijkstra(augmented, indices=virtual, min_only=True, return_predecessors=True)
        values = paths[query.nodes] + query.offset_m
        sources = np.full(query.nodes.shape, None, dtype=object)
        reachable = np.isfinite(values)
        sources[reachable] = np.array(identifiers, dtype=object)[valid[source[query.nodes[reachable]] - first_virtual]]
        return values, sources

    @classmethod
    def load(cls, path: Path, boundary):
        graph = nx.read_graphml(path, force_multigraph=True)
        if not graph.is_directed() or graph.number_of_nodes() == 0:
            raise ValueError("Ожидается непустой направленный граф")
        identifiers = tuple(sorted(graph.nodes, key=int))
        index = {name: i for i, name in enumerate(identifiers)}
        lon, lat = zip(*((float(graph.nodes[name]["x"]), float(graph.nodes[name]["y"])) for name in identifiers))
        points = np.column_stack(PROJECT.transform(lon, lat))
        if not np.isfinite(points).all():
            raise ValueError("Некорректные координаты дорожной сети")
        points.flags.writeable = False
        lengths, streets, classes, roads = {}, {}, {}, {}
        prepared = prep(boundary)

        for origin, destination, info in graph.edges(data=True):
            u, v = index[origin], index[destination]
            if u == v:
                continue
            length = float(info["length"])
            if not np.isfinite(length) or length < 0:
                raise ValueError("Некорректная длина ребра дорожной сети")
            arc = (v, u)
            lengths[arc] = min(length, lengths.get(arc, np.inf))

            line = (transform(PROJECT.transform, from_wkt(info["geometry"])) if "geometry" in info
                    else LineString([points[u], points[v]]))
            # Geometry normalization handles opposite orientations of the same segment.
            key = (min(u, v), max(u, v), normalize(line).wkb)
            if key not in roads and prepared.intersects(line):
                roads[key] = boundary.intersection(line).simplify(5)
            road_class = info.get("highway", "unknown")
            if not surface_access(info):
                continue
            for node, neighbour in [(u, v), (v, u)]:
                streets.setdefault(node, set()).add(neighbour)
                classes.setdefault(node, set()).add(road_class)

        origins, destinations = zip(*lengths) if lengths else ([], [])
        reverse = csr_matrix((list(lengths.values()), (origins, destinations)), shape=(len(index), len(index)))
        options = {
            node: SiteOptions(len(neighbours), tuple(sorted(classes[node])))
            for node, neighbours in streets.items()
            if prepared.contains(Point(*points[node])) and str(graph.nodes[identifiers[node]].get("highway", ""))
            not in {"motorway_junction", "ford"}
        }
        return cls(identifiers, points, reverse, cKDTree(points), options, tuple(roads.values()),
                   graph.number_of_nodes(), graph.number_of_edges(), nx.number_weakly_connected_components(graph))


def surface_access(info: dict) -> bool:
    def contains_any(field, forbidden):
        values = str(info.get(field, "")).replace("[", "").replace("]", "").replace("'", "").split(",")
        return any(value.strip() in forbidden for value in values)
    return (
        not contains_any("highway", PROHIBITED_ROADS)
        and not contains_any("access", DENIED_ACCESS)
        and str(info.get("bridge", "no")) in {"no", ""}
        and str(info.get("tunnel", "no")) in {"no", ""}
    )


def xy_for(stations: tuple[Station, ...]) -> np.ndarray:
    return np.array([(site.x, site.y) for site in stations], dtype=float).reshape(-1, 2)


def distances(network: RoadNetwork, query: np.ndarray, targets: np.ndarray, mode: str,
              limit: float = np.inf) -> np.ndarray:
    if mode == "straight":
        return cdist(targets, query)
    return network.to_nodes(network.snap(query), network.snap(targets), limit)


def nearest(target_distances: np.ndarray, identifiers: tuple[str, ...]) -> tuple[np.ndarray, np.ndarray]:
    if not identifiers:
        return np.full(target_distances.shape[1], np.inf), np.full(target_distances.shape[1], None)
    winner = np.argmin(target_distances, axis=0)
    result = target_distances[winner, np.arange(target_distances.shape[1])]
    return result, np.where(np.isfinite(result), np.array(identifiers, dtype=object)[winner], None)


def nearest_distances(network: RoadNetwork, query: np.ndarray, targets: tuple[Station, ...], mode: str):
    identifiers = tuple(site.id for site in targets)
    xy = xy_for(targets)
    if mode == "straight":
        return nearest(cdist(xy, query), identifiers)
    return network.nearest_to(network.snap(query), network.snap(xy), identifiers)
