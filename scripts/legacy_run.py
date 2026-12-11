"""Measure the historical implementation directly from the extracted authoritative ZIP."""

from contextlib import redirect_stdout
import argparse
import json
from pathlib import Path
import sys
from time import perf_counter
from types import SimpleNamespace


def run(snapshot, measurements, mode):
    sys.path.insert(0, str(snapshot.resolve()))
    import geopandas as gpd
    import osmnx as ox
    from shapely.geometry import shape
    from app.modules import macro, micro
    from app.services.grid_maker import create_grid
    from app.utils import osmnx_helper
    from app.utils.cities import CITIES

    cache = snapshot / "data" / "osmnx_cache" / "4a9ca58356d6568170a84afe6db145d53467151b.json"
    city_boundary = shape(json.loads(cache.read_bytes())[0]["geojson"])
    # Only replace Nominatim transport. The geometry comes from the original reply.
    ox.geocode_to_gdf = lambda *args, **kwargs: gpd.GeoDataFrame(geometry=[city_boundary], crs=4326)
    criteria = ["population", "metro", "center", "airport", "train"]
    started = perf_counter()
    grid = create_grid(CITIES.N_NOVGOROD)
    graph = osmnx_helper.load_graph(CITIES.N_NOVGOROD)
    preparation = perf_counter() - started
    original = {}
    for k in (1, 3, 5, 10, 30):
        started = perf_counter()
        try:
            chosen = macro.select_cells(grid, k, criteria)
        except (TypeError, OverflowError) as error:
            original[k] = {"error": f"{type(error).__name__}: {error}"}
            continue
        original[k] = {
            "points_lat_lon": [micro.find_coords(cell, graph) for cell, _ in chosen],
            "seconds": perf_counter() - started,
        }
    if mode == "original":
        return {"before_analysis_seconds": preparation, "original": original, "bug_fixed": {}}

    # Re-run archived selection with missing criterion distances treated as infinite.
    # Observed distances, functions, cutoffs and neighbour constraints stay as written.
    safe_grid = []
    for row in grid:
        safe_row = []
        for cell in row:
            if cell is None:
                safe_row.append(None)
                continue
            distances = {f"{name}_distance": getattr(cell, f"{name}_distance") for name in criteria[1:]}
            distances = {key: float("inf") if value is None else value for key, value in distances.items()}
            safe_row.append(SimpleNamespace(**distances, middle=cell.middle, population=cell.population,
                                            _size=cell._size, ID=cell.ID, row=cell.row, col=cell.col))
        safe_grid.append(safe_row)

    results = {}
    repeated = (1, 3, 5, 10, 30)
    for k in repeated:
        timings = []
        points = []
        for _ in range(measurements if k in {3, 10, 30} else 1):
            started = perf_counter()
            selected = macro.select_cells(safe_grid, k, criteria)
            points = [micro.find_coords(cell, graph) for cell, _ in selected]
            timings.append(perf_counter() - started)
        results[k] = {"points_lat_lon": points, "seconds": timings}
    return {"before_analysis_seconds": preparation, "original": original, "bug_fixed": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--measurements", type=int, default=3)
    parser.add_argument("--mode", choices=["both", "original"], default="both")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.with_suffix(".log").open("w", encoding="utf-8") as log, redirect_stdout(log):
        result = run(args.snapshot, args.measurements, args.mode)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
