from dataclasses import dataclass
from typing import Any

import numpy as np
from shapely.geometry.base import BaseGeometry


@dataclass(frozen=True, slots=True)
class Station:
    id: str
    lon: float
    lat: float
    x: float
    y: float
    name: str | None = None
    opened: str | None = None


@dataclass(frozen=True, slots=True)
class Candidate:
    id: str
    cell_id: str
    node_index: int
    x: float
    y: float
    street_connections: int
    road_classes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DemandGrid:
    points: np.ndarray
    components_m2: np.ndarray
    cells: tuple[BaseGeometry, ...]
    ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CityDataset:
    manifest: dict[str, Any]
    boundary: BaseGeometry
    metro: tuple[Station, ...]
    rail: tuple[Station, ...]
    center: Station
    airport: Station
    demand: DemandGrid


@dataclass(frozen=True, slots=True)
class Scenario:
    k: int = 3
    radius_m: int = 800
    grid_m: int = 1000
    separation_m: int = 800
    existing_separation_m: int = 500
    floor_default: int = 3
    unknown_residential_share: float = 0.35
    method: str = "coverage"
    distance: str = "network"
    weights: tuple[tuple[str, float], ...] = ()
