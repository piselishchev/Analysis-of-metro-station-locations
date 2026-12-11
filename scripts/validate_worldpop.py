"""Compare the trained-on-one-side population proxy and selected sites against WorldPop 2025."""

import argparse
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
from math import ceil, floor
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

from app.analysis.evaluation import evaluate_coverage
from app.analysis.population import estimate_demand
from app.domain import Scenario
from app.geo.dataset import load_city, read_json
from app.geo.geometry import PROJECT, cell_id, cell_key, clipped_grid
from app.geo.network import distances, nearest_distances
from app.services.analysis import AnalysisService
from scripts.benchmark import selected_xy
from scripts.prepare_data import write_compressed, write_json
from scripts.range_reader import RangeReader

SOURCE = ("https://data.worldpop.org/GIS/Population/Global_2015_2030/R2025A/2025/RUS/v1/100m/"
          "constrained/rus_pop_2025_CN_100m_R2025A_v1.tif")
CATALOGUE = "https://doi.org/10.5258/SOTON/WP00839"
RANGE_MIRROR = "https://data-geo.baobabtech.app/worldpop/r2025a/100m/2025/rus.tif"
SPLIT_X_M = 435_000
GRID_M = 1000


@contextmanager
def raster_source(local_path):
    import rasterio
    if local_path is not None:
        with rasterio.open(local_path) as dataset:
            yield dataset
        return

    import requests
    with requests.Session() as session:
        def open_remote(path, mode="rb"):
            if not str(path).endswith("worldpop.tif"):
                raise FileNotFoundError(path)
            return RangeReader(session, RANGE_MIRROR)

        with rasterio.open("worldpop.tif", opener=open_remote) as dataset:
            yield dataset


def extract(city, output, local_raster=None):
    from rasterio.features import geometry_mask
    from rasterio.windows import Window, from_bounds
    from shapely.geometry import mapping
    from shapely.ops import transform
    from app.geo.geometry import UNPROJECT

    polygon_wgs = transform(UNPROJECT.transform, city.boundary)
    with raster_source(local_raster) as population:
        if population.crs.to_epsg() != 4326:
            raise ValueError("Неожиданная CRS глобального растра")
        extent = from_bounds(*polygon_wgs.bounds, population.transform)
        col, row = floor(extent.col_off), floor(extent.row_off)
        window = Window(col, row, ceil(extent.col_off + extent.width) - col,
                        ceil(extent.row_off + extent.height) - row)
        raster = population.read(1, window=window, masked=True)
        affine = population.window_transform(window)
        inside = geometry_mask([mapping(polygon_wgs)], raster.shape, affine, invert=True)
        rows, cols = np.where(inside & ~np.ma.getmaskarray(raster) & (raster > 0))
        lon, lat = affine * (cols + 0.5, rows + 0.5)
    if not len(rows):
        raise RuntimeError("Фрагмент WorldPop не содержит положительных значений")
    output.parent.mkdir(parents=True, exist_ok=True)
    cells = [[round(float(x), 8), round(float(y), 8), round(float(v), 6)]
             for x, y, v in zip(lon, lat, raster[rows, cols].data)]
    write_compressed(output, cells)
    write_json(output.with_name("manifest.json"), {
        "source": SOURCE, "catalogue": CATALOGUE, "range_mirror": RANGE_MIRROR,
        "attribution": "WorldPop Global2 R2025A v1, University of Southampton",
        "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "boundary_attribution": "© OpenStreetMap contributors, ODbL 1.0",
        "region": city.manifest["city"], "year": 2025, "source_cell_arcseconds": 3,
        "columns": ["lon", "lat", "estimated_people"],
        "selection": "Центр пикселя внутри границы, население больше нуля, округление 6 знаков",
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(), "count": len(cells),
    })


def macro_values(macro, points, weights):
    bins = dict.fromkeys(macro, 0.0)
    for (x, y), weight in zip(points, weights):
        identifier = cell_id(GRID_M, cell_key(x, y, GRID_M))
        if identifier in bins:
            bins[identifier] += float(weight)
    return np.array(list(bins.values()))


def validate(service, fragment):
    lon, lat, weights = np.array(read_json(fragment)).T
    points = np.column_stack(PROJECT.transform(lon, lat))
    city = service.city
    macro = {cell_id(GRID_M, key): key for key, _ in clipped_grid(city.boundary, GRID_M)}
    left = np.array([(i + 0.5) * GRID_M < SPLIT_X_M for i, _ in macro.values()])
    scenario = Scenario()
    reference = macro_values(macro, points, weights)
    proxy = macro_values(macro, city.demand.points, estimate_demand(city.demand, scenario))
    scale = float(reference[left].sum() / proxy[left].sum())
    metric = {
        "worldpop_estimated_total": float(weights.sum()),
        "proxy_total": float(proxy.sum()), "calibration_factor": scale,
        "calibration_cells_west": int(left.sum()), "heldout_cells_east": int((~left).sum()),
        "heldout_worldpop": float(reference[~left].sum()), "heldout_proxy": float(proxy[~left].sum()),
        "heldout_mae_per_cell_uncalibrated": float(np.mean(abs(proxy[~left] - reference[~left]))),
        "heldout_mae_per_cell_calibrated": float(np.mean(abs(scale * proxy[~left] - reference[~left]))),
        "heldout_rank_spearman": float(spearmanr(proxy[~left], reference[~left]).statistic),
    }
    before, _ = nearest_distances(service.network, points, city.metro, scenario.distance)
    unmatched = ~np.isfinite(service.network.snap(points).offset_m)
    evaluation = []
    for k in (1, 3, 5, 10):
        for method in ("legacy", "population", "coverage"):
            chosen = service.analyze(replace(scenario, k=k, method=method), include_layers=False)
            after = distances(service.network, points, selected_xy(chosen), scenario.distance)
            result, *_ = evaluate_coverage(weights, before, after, scenario.radius_m, unmatched)
            evaluation.append({"k": k, "method": method, "selected_count": chosen["selected_count"], "metrics": result})
    return {"source": CATALOGUE, "split_x_m": SPLIT_X_M, "macro_m": GRID_M, "demographic_comparison": metric,
            "unchanged_site_selection_evaluated_on_worldpop": evaluation}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data/demo"))
    parser.add_argument("--fragment", type=Path, default=Path("data/validation/worldpop.json.gz"))
    parser.add_argument("--output", type=Path, default=Path("docs/experiments/worldpop.json"))
    acquisition = parser.add_mutually_exclusive_group()
    acquisition.add_argument("--fetch", action="store_true", help="Extract the local fragment with HTTP Range")
    acquisition.add_argument("--raster", type=Path, help="Extract from a locally downloaded source GeoTIFF")
    args = parser.parse_args()
    if args.fetch or args.raster:
        extract(load_city(args.data), args.fragment, args.raster)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    results = validate(AnalysisService(args.data), args.fragment)
    write_json(args.output, results)
    print(json.dumps(results["demographic_comparison"], indent=2))


if __name__ == "__main__":
    main()
