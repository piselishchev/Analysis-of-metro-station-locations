from threading import Lock
from pathlib import Path
from xml.etree.ElementTree import ParseError


def create_app(overrides=None):
    from flask import Flask, jsonify
    from networkx import NetworkXException
    from shapely.errors import GEOSException
    from werkzeug.exceptions import BadRequest, RequestEntityTooLarge, ServiceUnavailable

    from app.api.routes import api
    from app.config import settings
    from app.services.analysis import AnalysisService

    app = Flask(__name__)
    app.config.from_mapping(settings())
    if overrides is not None:
        app.config.update(overrides)
    guard = Lock()
    city_service = None

    def load():
        nonlocal city_service
        with guard:
            if city_service is None:
                try:
                    city_service = AnalysisService(Path(app.config["METRO_DATA"]))
                except (OSError, ValueError, KeyError, TypeError, GEOSException, NetworkXException, ParseError) as error:
                    app.logger.error("Cannot load city dataset: %s", error)
                    raise ServiceUnavailable("Локальные данные города отсутствуют или повреждены") from error
            return city_service

    app.extensions["metro_service"] = load
    app.register_blueprint(api)

    @app.errorhandler(BadRequest)
    @app.errorhandler(RequestEntityTooLarge)
    @app.errorhandler(ServiceUnavailable)
    def api_error(error):
        return jsonify(error=error.description), error.code

    return app
