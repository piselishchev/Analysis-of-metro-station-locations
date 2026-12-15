from threading import RLock
from flask import Blueprint, render_template, request, jsonify, current_app, abort
from app.services.grid_maker import create_grid
from app.utils.cities import CITY_REGISTRY, CITIES
from app.config import Config
from app.utils import osmnx_helper, json_helper

citymap = Blueprint('citymap', __name__)
_cache_lock = RLock()


@citymap.app_context_processor
def city_navigation():
    return {"city_registry": CITY_REGISTRY}


def available_criteria(data):
    coords = data["coords"]
    return ["population"] + [key for key, field in (
        ("metro", "metro_stations"), ("center", "center"),
        ("airport", "airport"), ("train", "train_stations")
    ) if coords.get(field)]


@citymap.route('/submit', methods=['POST'])
def submit_analysis():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Ожидается JSON-объект"), 400
    slug = payload.get("city", "Nizhny-Novgorod")  # совместимость со старым клиентом
    if not isinstance(slug, str) or slug not in CITY_REGISTRY:
        return jsonify(error="Неизвестный город"), 400
    city, _ = CITY_REGISTRY[slug]
    data = json_helper.get_data(city)
    if data is None:
        return jsonify(error="Нет конфигурации города"), 503
    try:
        n_stations = int(payload.get("n_stations", 3))
    except (ValueError, TypeError, OverflowError):
        return jsonify(error="Некорректное количество станций"), 400
    if not 1 <= n_stations <= 30:
        return jsonify(error="Допустимо от 1 до 30 станций"), 400
    allowed = available_criteria(data)
    criteria = payload.get("criteria", [key for key in ("population", "metro", "center") if key in allowed])
    if not isinstance(criteria, list) or not criteria or any(not isinstance(key, str) or key not in allowed for key in criteria):
        return jsonify(error="Выберите доступные критерии для этого города"), 400

    if city == CITIES.OMSK:
        folder = Config.DATA_DIR / "cities" / city
        missing = [name for name in ("boundary.geojson", "graph_drive.graphml", "buildings_cache.json")
                   if not (folder / name).is_file()]
        if missing:
            return jsonify(error="Подготовьте локальные данные Омска: " + ", ".join(missing)), 503

    from .. import macro, micro
    with _cache_lock:
        cache = current_app.extensions.setdefault("city_analysis_cache", {})
        if city not in cache:
            graph = osmnx_helper.load_graph(city)
            if graph is None:
                return jsonify(error="Не удалось загрузить дорожный граф"), 503
            grid = create_grid(city, graph=graph)
            if grid is None:
                return jsonify(error="Не удалось построить сетку"), 503
            cache[city] = (grid, graph)
        grid, graph = cache[city]

    results = {"results": []}
    best_macro_cells = macro.select_cells(grid, n_stations, criteria)
    if len(best_macro_cells) < n_stations:
        results["message"] = "Это наилучшие точки по данным критериям"

    def number(value):
        return float(value) if value is not None else None

    for idx, (cell, score) in enumerate(best_macro_cells, 1):
        lat, lon = micro.find_coords(cell, graph)
        results["results"].append({
            "name": f"Предлагаемая станция №{idx}",
            "lat": number(lat), "lon": number(lon), "score": number(score),
            "population": number(cell.population), "center": number(cell.center_distance),
            "airport": number(cell.airport_distance), "metro": number(cell.metro_distance),
            "train": number(cell.train_distance),
        })
    return jsonify(results)


@citymap.route('/map/<city_slug>')
def map_page(city_slug):
    if city_slug not in CITY_REGISTRY:
        abort(404)
    city, label = CITY_REGISTRY[city_slug]
    data = json_helper.get_data(city)
    if data is None:
        abort(503, description="Нет конфигурации города")
    coords = data["coords"]
    def markers(key):
        return [{"lat": s[0], "lon": s[1]} for s in coords.get(key, [])]
    return render_template("map.html", background_image="citymap.jpg",
        city_slug=city_slug, city_label=label, map_center=coords["center"],
        available_criteria=available_criteria(data),
        existing_metro_stations=markers("metro_stations"),
        existing_train_stations=markers("train_stations"))
