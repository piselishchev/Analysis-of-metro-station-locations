from collections import defaultdict

import numpy as np
from scipy.spatial import cKDTree
from shapely.geometry import Point

from app.domain import Candidate
from app.geo.geometry import cell_id, cell_key, clipped_grid
from app.geo.network import RoadNetwork

MICRO_CANDIDATES_PER_CELL = 3
MICRO_SEPARATION_M = 200


def prepare_macro(boundary, step: int):
    return {cell_id(step, key): geometry for key, geometry in clipped_grid(boundary, step)}


def generate_candidates(network: RoadNetwork, macro, step: int) -> tuple[Candidate, ...]:
    groups = defaultdict(list)
    for node, attributes in network.siting.items():
        x, y = network.points[node]
        cell = cell_id(step, cell_key(x, y, step))
        if cell in macro and macro[cell].covers(Point(x, y)):
            groups[cell].append(Candidate(f"osm-{network.identifiers[node]}", cell, node, float(x), float(y),
                                          attributes.neighbours, attributes.road_classes))

    output = []
    for identifier, options in sorted(groups.items()):
        center = macro[identifier].representative_point()
        origin = np.array([center.x, center.y])
        points = np.array([(option.x, option.y) for option in options])
        topology = np.array([item.street_connections >= 3 for item in options])
        center_distance = np.linalg.norm(points - origin, axis=1)
        available = np.ones(len(options), dtype=bool)
        distances = np.full(len(options), np.inf)
        for rank in range(MICRO_CANDIDATES_PER_CELL):
            order = np.lexsort((np.arange(len(options)), -distances if rank else center_distance, ~topology, ~available))
            best = order[0]
            if not available[best]:
                break
            output.append(options[best])
            distances = np.minimum(distances, np.linalg.norm(points - points[best], axis=1))
            available &= distances >= MICRO_SEPARATION_M
    return tuple(output)


def conflicts(candidates: tuple[Candidate, ...], separation_m: float) -> tuple[tuple[int, int], ...]:
    if not candidates:
        return ()
    xy = np.array([(candidate.x, candidate.y) for candidate in candidates])
    tree = cKDTree(xy)
    pairs = {tuple(pair) for pair in tree.query_pairs(separation_m)
             if np.linalg.norm(xy[pair[0]] - xy[pair[1]]) < separation_m}
    by_cell = defaultdict(list)
    for i, candidate in enumerate(candidates):
        previous = by_cell[candidate.cell_id]
        pairs.update((j, i) for j in previous)
        previous.append(i)
    return tuple(sorted(pairs))
