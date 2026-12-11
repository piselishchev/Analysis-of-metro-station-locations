from itertools import combinations

import networkx as nx
import numpy as np
from scipy.sparse import csr_matrix
from scipy.spatial import cKDTree
from shapely.geometry import Polygon, box, shape

from app.analysis.candidates import conflicts, generate_candidates
from app.analysis.evaluation import evaluate_coverage
from app.analysis.optimization import select_sites
from app.analysis.population import classify_building, estimate_demand, parse_floors
from app.analysis.scoring import normalized_features
from app.domain import Candidate, DemandGrid, Scenario
from app.geo.geometry import PROJECT, clipped_grid, geojson_feature
from app.geo.network import RoadNetwork, Snap, nearest


def test_directed_distance_to_target_with_geometry_and_nearest_id(tmp_path):
    graph = nx.MultiDiGraph()
    graph.add_node("100", x=44.0, y=56.3)
    graph.add_node("101", x=44.0002, y=56.3)
    graph.add_node("102", x=44.002, y=56.3)
    graph.add_node("103", x=44.003, y=56.3)
    graph.add_edge("100", "101", length=400., highway="residential")
    graph.add_edge("101", "100", length=300., highway="residential")
    graph.add_edge("100", "102", length=130., highway="residential")
    graph.add_edge("100", "102", length=125., highway="residential")
    x, y = PROJECT.transform(44, 56.3)
    path = tmp_path / "graph.graphml"
    nx.write_graphml(graph, path)
    network = RoadNetwork.load(path, box(x - 10, y - 20, x + 700, y + 20))
    assert len(network.roads) == 2
    assert network.siting[0].neighbours == 2
    assert network.component_count == 2
    sources = Snap(np.array([0, 3]), np.array([12., 0.]))
    targets = Snap(np.array([1, 2]), np.array([7., 3.]))
    values, names = network.nearest_to(sources, targets, ("close-line", "close-network"))
    assert values[0] == 140
    assert names.tolist() == ["close-network", None]
    assert np.isinf(values[1])
    assert network.to_nodes(Snap(np.array([1]), np.array([0.])), Snap(np.array([0]), np.array([0.])))[0, 0] == 300
    assert np.isinf(network.to_nodes(Snap(np.array([2]), np.array([0.])), Snap(np.array([0]), np.array([0.])))[0, 0])
    far = network.snap(np.array([[x, y + 310]]))
    assert np.isinf(far.offset_m[0])
    assert nearest(np.empty((0, 2)), ())[1].tolist() == [None, None]
    assert network.nearest_to(sources, network.snap(np.empty((0, 2))), ())[1].tolist() == [None, None]


def test_clipped_cell_and_geojson_order():
    geometry = Polygon([(0, 0), (170, 0), (0, 170)])
    grid = dict(clipped_grid(geometry, 100))
    assert (1, 1) not in grid
    assert 0 < grid[(1, 0)].area < 10_000
    assert geometry.covers(grid[(1, 0)].representative_point())
    x, y = PROJECT.transform(44, 56)
    lon, lat = shape(geojson_feature(box(x, y, x + 20, y + 20))["geometry"]).representative_point().coords[0]
    assert 43.99 < lon < 44.01
    assert 55.99 < lat < 56.01


def test_micro_respects_actual_polygon_and_deduplicates_coordinates():
    points = np.array([(50, 50), (120, 20), (90, 80), (20, 110)])
    from app.geo.network import SiteOptions
    network = RoadNetwork(tuple("1234"), points, csr_matrix((4, 4)), cKDTree(points),
                          {i: SiteOptions(3, ("residential",)) for i in range(4)}, (), 4, 0, 4)
    polygon = Polygon([(0, 0), (160, 0), (0, 160)])
    candidates = generate_candidates(network, {"500:0:0": polygon}, 500)
    assert len(candidates) == 1
    assert candidates[0].node_index in {0, 1, 3}
    assert generate_candidates(network, {"500:0:0": box(400, 400, 450, 450)}, 500) == ()


def test_population_components_and_explicit_imputation():
    assert classify_building("house") == "residential"
    assert classify_building("industrial") == "nonresidential"
    assert classify_building("yes") == "unknown"
    assert parse_floors("3") == 3
    assert parse_floors("4;6") is None
    assert parse_floors("3,5") == 3.5
    assert parse_floors(None) is None
    d = DemandGrid(np.zeros((1, 2)), np.array([[100, 30, 80, 10]]), (), ())
    expected_area = 100 + 30 * 2 + (80 + 10 * 2) * 0.25
    assert estimate_demand(d, Scenario(floor_default=2, unknown_residential_share=0.25))[0] == expected_area * 0.02


def test_normalization_constant_values_and_missing_distances():
    result = normalized_features({"train": np.array([20., 100., np.inf]), "population": np.array([0., 0., 0.])})
    assert result["train"].tolist() == [1, 0, 0]
    assert result["population"].tolist() == [0.5] * 3


def test_legacy_counterexample_and_infeasible_maximum():
    cover = csr_matrix(np.eye(3, dtype=int))
    pairs = ((0, 1), (1, 2))
    ranking = np.array([9000, 10000, 9000]) / 5000
    result = select_sites(cover, np.ones(3), pairs, 2, ranking)
    assert result.indices == (0, 2)
    assert ranking[list(result.indices)].sum() == 3.6
    infeasible = select_sites(cover, np.zeros(3), pairs, 3)
    assert infeasible.status == "insufficient"
    assert infeasible.maximum_found == 2 and infeasible.maximum_proven


def test_cardinality_recovery_on_large_candidate_pool():
    # The highest-priority central option conflicts with every other point.
    neighbours = [(0, i) for i in range(1, 16)]
    neighbours.extend((i, j) for i, j in combinations(range(3, 16), 2))
    outcome = select_sites(csr_matrix((16, 1)), np.zeros(1), tuple(neighbours), 3,
                           np.array([100] + list(range(15))))
    assert len(outcome.indices) == 3
    assert 0 not in outcome.indices


def test_unique_sites_in_common_cell_and_metric_distance():
    points = tuple(Candidate(str(i), cell, i, x, 0, 3, ()) for i, (x, cell)
                   in enumerate([(0, "a"), (400, "b"), (850, "a"), (900, "c")]))
    pairs = conflicts(points, 500)
    assert (0, 2) in pairs
    assert (0, 1) in pairs
    assert (1, 3) not in pairs


def test_exact_coverage_against_enumeration_and_overlaps():
    matrix = np.array([[1, 1, 0, 0], [1, 0, 1, 0], [0, 1, 1, 1]])
    weights = np.array([4, 5, 7, 3])
    feasible = [(0, 2), (1, 2)]
    exact = max(weights[np.any(matrix[list(group)], axis=0)].sum() for group in feasible)
    chosen = select_sites(csr_matrix(matrix), weights, ((0, 1),), 2)
    assert chosen.status == "optimal"
    assert weights[np.any(matrix[list(chosen.indices)], axis=0)].sum() == exact

    result, *_ = evaluate_coverage(weights, np.array([0, np.inf, np.inf, np.inf]),
                                   np.array([[1, 10, 30, np.inf], [1, 10, np.inf, np.inf]]), 20,
                                   np.array([False, False, False, True]))
    assert result["additional_people"] == 5
    assert result["covered_after_people"] == 9
    assert result["multiple_new_zones_people"] == 9
    assert result["unmatched_people"] == 3
    assert result["unreachable_valid_people"] == 0
    assert result["city_demand_people"] == 19
    empty, *_ = evaluate_coverage(np.zeros(1), np.array([np.inf]), np.empty((0, 1)), 30, np.array([True]))
    assert empty["additional_people"] == 0
    assert empty["additional_city_share"] is None
    assert empty["distance_after"]["mean_m"] is None
