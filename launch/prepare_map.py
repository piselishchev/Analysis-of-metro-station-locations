"""Build the initial browser map from the public API, without any analysis results."""
import gzip
from pathlib import Path

from app import create_app


def build():
    response = create_app({"TESTING": True}).test_client().get("/api/layers")
    if response.status_code != 200:
        raise RuntimeError("Cannot prepare city layers")
    path = Path(__file__).with_name("map.json.gz")
    with path.open("wb") as output:
        with gzip.GzipFile(fileobj=output, filename="", mode="wb", mtime=0) as stream:
            stream.write(response.data)


if __name__ == "__main__":
    build()
