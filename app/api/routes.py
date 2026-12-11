import csv
import io
import json

from flask import Blueprint, Response, current_app, jsonify, redirect, render_template, request, url_for
from werkzeug.exceptions import BadRequest

from app.api.validation import parse_scenario

api = Blueprint("metro", __name__)


def service():
    return current_app.extensions["metro_service"]()


def request_scenario(legacy=False):
    try:
        return parse_scenario(request.get_json(silent=True), legacy_request=legacy)
    except ValueError as error:
        raise BadRequest(str(error)) from error


@api.get("/")
@api.get("/map/Nizhny-Novgorod")
def map_page():
    return render_template("map.html", tile_url=current_app.config["TILE_URL"])


@api.get("/info")
@api.get("/contacts")
def old_info():
    return redirect(url_for("metro.map_page") + "#methodology")


@api.get("/api/metadata")
def metadata():
    return jsonify(service().metadata())


@api.get("/api/layers")
def layers():
    return jsonify(service().base_layers())


@api.post("/api/analysis")
@api.post("/submit")
def analyze():
    scenario = request_scenario(legacy=request.path == "/submit")
    return jsonify(service().analyze(scenario))


@api.post("/api/export/<kind>")
def export_analysis(kind: str):
    if kind not in {"csv", "geojson"}:
        return jsonify(error="Доступен экспорт GeoJSON или CSV"), 404
    scenario = request_scenario()
    result = service().analyze(scenario, include_layers=kind == "geojson")
    if kind == "geojson":
        response = jsonify({
            **result["layers"]["proposals"],
            "metadata": {key: result[key] for key in ("dataset", "scenario", "status", "units", "metrics", "warnings",
                                                     "weights", "maximum_found", "maximum_proven")},
        })
        response.mimetype = "application/geo+json"
    else:
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(["dataset", "network", "distance", "method", "radius_m", "requested_k", "selected_k", "scenario_json",
                         "status", "attribution", "license", "before_est_people", "after_est_people",
                         "additional_est_people", "candidate_id", "cell_id", "lon", "lat", "marginal_est_people",
                         "cell_est_people", "nearest_metro_m", "suitability"])
        fields = [
            result["dataset"]["dataset"], result["dataset"]["network_type"], scenario.distance, scenario.method,
            scenario.radius_m, scenario.k, result["selected_count"],
            json.dumps(result["scenario"], ensure_ascii=False, separators=(",", ":")),
            result["status"],
            result["dataset"]["attribution"], result["dataset"]["license_url"],
            *[result["metrics"][key] for key in ("covered_before_people", "covered_after_people", "additional_people")],
        ]
        for site in result["results"]:
            writer.writerow([
                *fields, site["id"], site["cell"]["id"], site["lon"], site["lat"], site["marginal_people"],
                site["cell"]["demand_people"], site["point"]["metro_m"], site["suitability"],
            ])
        if not result["results"]:
            writer.writerow([*fields, *([""] * 8)])
        response = Response("\ufeff" + stream.getvalue(), mimetype="text/csv")
    response.headers["Content-Disposition"] = f'attachment; filename="metro-analysis.{kind}"'
    return response
