"""Run one validated scenario through the same service as the Flask application."""

import argparse
import json
from pathlib import Path
import sys

from app.api.validation import parse_scenario
from app.geo.dataset import read_json
from app.services.analysis import AnalysisService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--scenario", help="JSON object with analysis parameters")
    source.add_argument("--scenario-file", type=Path, help="Path to a UTF-8 JSON file")
    parser.add_argument("--data", type=Path, default=Path("data/demo"))
    parser.add_argument("--layers", action="store_true", help="Include GeoJSON layers")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        body = read_json(args.scenario_file) if args.scenario_file else json.loads(args.scenario or "{}")
        scenario = parse_scenario(body)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    result = AnalysisService(args.data).analyze(scenario, include_layers=args.layers)
    output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.out:
        args.out.write_text(output, encoding="utf-8")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(output)


if __name__ == "__main__":
    main()
