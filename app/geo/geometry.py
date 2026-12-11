from collections.abc import Iterator
from math import ceil, floor

from pyproj import Transformer
from shapely.geometry import box, mapping
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform

CRS_METRIC = "EPSG:32638"
PROJECT = Transformer.from_crs("EPSG:4326", CRS_METRIC, always_xy=True)
UNPROJECT = Transformer.from_crs(CRS_METRIC, "EPSG:4326", always_xy=True)
DEMAND_STEP = 100


def cell_key(x: float, y: float, step: int) -> tuple[int, int]:
    return floor(x / step), floor(y / step)


def cell_id(step: int, key: tuple[int, int]) -> str:
    return f"{step}:{key[0]}:{key[1]}"


def clipped_cell(boundary: BaseGeometry, step: int, key: tuple[int, int]) -> BaseGeometry:
    i, j = key
    return boundary.intersection(box(i * step, j * step, (i + 1) * step, (j + 1) * step))


def clipped_grid(boundary: BaseGeometry, step: int) -> Iterator[tuple[tuple[int, int], BaseGeometry]]:
    xmin, ymin, xmax, ymax = boundary.bounds
    for i in range(floor(xmin / step), ceil(xmax / step)):
        for j in range(floor(ymin / step), ceil(ymax / step)):
            key = (i, j)
            geometry = clipped_cell(boundary, step, key)
            if geometry.area > 0:
                yield key, geometry


def geojson_feature(geometry: BaseGeometry, **properties) -> dict:
    return {
        "type": "Feature",
        "geometry": mapping(transform(UNPROJECT.transform, geometry)),
        "properties": properties,
    }


def collection(features) -> dict:
    return {"type": "FeatureCollection", "features": list(features)}
