import math
import re

import numpy as np

from app.domain import DemandGrid, Scenario

RESIDENTIAL = frozenset({
    "apartments", "barracks", "bungalow", "cabin", "detached", "dormitory",
    "farm", "ger", "house", "houseboat", "residential", "semidetached_house",
    "static_caravan", "terrace", "trullo",
})
NONRESIDENTIAL = frozenset({
    "airport", "barn", "boathouse", "bunker", "carport", "cathedral", "chapel",
    "checkpoint", "church", "civic", "college", "commercial", "construction",
    "cowshed", "farm_auxiliary", "fire_station", "garage", "garages", "government",
    "grandstand", "greenhouse", "hangar", "hospital", "hotel", "industrial",
    "kindergarten", "kiosk", "mosque", "museum", "office", "parking", "pavilion",
    "public", "religious", "retail", "riding_hall", "roof", "ruins", "school",
    "service", "shed", "shrine", "sports_hall", "stable", "stadium", "storage_tank",
    "supermarket", "synagogue", "tank", "temple", "toilets", "train_station",
    "transformer_tower", "transportation", "university", "warehouse", "water_tower",
})
PEOPLE_PER_RESIDENTIAL_M2 = 0.02


def classify_building(building: str | None) -> str:
    if building in RESIDENTIAL:
        return "residential"
    if building in NONRESIDENTIAL:
        return "nonresidential"
    return "unknown"


def parse_floors(raw: str | None) -> float | None:
    if not isinstance(raw, str) or not re.fullmatch(r"\s*\d+(?:[.,]\d+)?\s*", raw):
        return None
    floors = float(raw.replace(",", "."))
    return floors if math.isfinite(floors) and 0 < floors <= 100 else None


def estimate_demand(grid: DemandGrid, scenario: Scenario) -> np.ndarray:
    known_residential, missing_residential, known_unknown, missing_unknown = grid.components_m2.T
    residential_area = known_residential + scenario.floor_default * missing_residential
    uncertain_area = known_unknown + scenario.floor_default * missing_unknown
    return (residential_area + scenario.unknown_residential_share * uncertain_area) * PEOPLE_PER_RESIDENTIAL_M2
