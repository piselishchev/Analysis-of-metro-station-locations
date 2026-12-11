from dataclasses import asdict
import math

from app.analysis.scoring import CRITERIA
from app.domain import Scenario

METHODS = ("coverage", "transit", "custom", "legacy", "population")
LIMITS = {
    "k": (1, 30), "radius_m": (100, 1500), "separation_m": (0, 6000),
    "existing_separation_m": (0, 4000), "floor_default": (1, 15),
}
GRID_OPTIONS = (500, 1000, 1500)


def parse_scenario(body: object, *, legacy_request: bool = False) -> Scenario:
    if not isinstance(body, dict):
        raise ValueError("Передайте JSON-объект с параметрами")
    params = asdict(Scenario())
    allowed = set(params) | {"criteria"}
    if legacy_request:
        allowed.add("n_stations")
    if set(body) - allowed:
        raise ValueError("Запрос содержит неизвестные параметры")
    if "k" in body and "n_stations" in body:
        raise ValueError("Укажите одно поле числа станций")
    for field, (low, high) in LIMITS.items():
        value = body.get(field, body.get("n_stations", params[field]) if field == "k" else params[field])
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{field} — целое число от {low} до {high}")
        params[field] = value
    grid = body.get("grid_m", params["grid_m"])
    if type(grid) is not int or grid not in GRID_OPTIONS:
        raise ValueError("Размер макроячейки — 500, 1000 или 1500 м")
    params["grid_m"] = grid
    share = body.get("unknown_residential_share", params["unknown_residential_share"])
    if type(share) not in (int, float) or not 0 <= share <= 1:
        raise ValueError("Доля жилой площади должна быть от 0 до 1")
    params["unknown_residential_share"] = float(share)
    params["distance"] = body.get("distance", params["distance"])
    if params["distance"] not in ("network", "straight"):
        raise ValueError("Неизвестный способ измерения расстояния")

    method_default = "custom" if legacy_request or "criteria" in body or "weights" in body else "coverage"
    method = body.get("method", method_default)
    if method not in METHODS:
        raise ValueError("Неизвестный режим анализа")
    params["method"] = method
    if method != "custom":
        if "criteria" in body or "weights" in body:
            raise ValueError("Критерии и веса можно передать в пользовательском режиме")
        return Scenario(**params)

    raw_weights = body.get("weights", {})
    if not isinstance(raw_weights, dict) or set(raw_weights) - set(CRITERIA):
        raise ValueError("Передайте объект весов по известным критериям")
    criteria = body.get("criteria", list(raw_weights))
    if (not isinstance(criteria, list) or not criteria or
            any(not isinstance(key, str) or key not in CRITERIA for key in criteria) or
            len(set(criteria)) != len(criteria)):
        raise ValueError("Выберите хотя бы один известный критерий без повторов")
    if set(raw_weights) - set(criteria):
        raise ValueError("Веса можно задать только для выбранных критериев")
    weights = {key: raw_weights.get(key, 1) for key in criteria}
    if any(type(value) not in (int, float) or not 0 <= value <= 1_000_000 or
           not math.isfinite(value) for value in weights.values()):
        raise ValueError("Веса должны быть конечными числами от 0 до 1 000 000")
    total = sum(weights.values())
    if total <= 0:
        raise ValueError("Нужен хотя бы один положительный вес")
    params["weights"] = tuple((key, weights[key] / total) for key in CRITERIA if key in weights)
    return Scenario(**params)
