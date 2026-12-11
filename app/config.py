import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def settings() -> dict:
    return {
        "METRO_DATA": Path(os.environ.get("METRO_DATA", PROJECT_ROOT / "data" / "demo")),
        "SECRET_KEY": os.environ.get("METRO_SECRET_KEY"),
        "MAX_CONTENT_LENGTH": 32 * 1024,
        "TILE_URL": "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
        if os.environ.get("METRO_ONLINE_TILES") == "1" else None,
    }
