"""One-time offline preparation of Omsk data. Run from the project root."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

import geopandas as gpd
import osmnx as ox

ROOT = Path(__file__).resolve().parent
CITY = ROOT / "data" / "cities" / "Омск"
UTM = "EPSG:32643"


def run_osmium(*args):
    subprocess.run(["osmium", *map(str, args)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pbf", type=Path, default=CITY / "RU-OMS.pbf")
    parser.add_argument("--force", action="store_true", help="Rebuild existing outputs")
    args = parser.parse_args()
    if not args.pbf.is_file():
        parser.error(f"Нет исходного PBF: {args.pbf}")
    if not shutil.which("osmium"):
        parser.error("Установите osmium-tool: sudo apt install osmium-tool")
    try:
        import osmium  # noqa: F401
    except ImportError:
        parser.error('Установите PBF extra: python -m pip install "osmnx[pbf]==2.2.0"')
    boundary = gpd.read_file(CITY / "boundary.geojson").to_crs(4326)
    polygon = boundary.geometry.iloc[0]
    if not polygon.is_valid or polygon.is_empty:
        raise ValueError("Некорректная геометрия границ")
    graph_path = CITY / "graph_drive.graphml"
    buildings_path = CITY / "buildings_cache.json"
    need_graph = args.force or not graph_path.exists()
    need_buildings = args.force or not buildings_path.exists()
    if not (need_graph or need_buildings):
        print("Файлы уже существуют. Для пересоздания используйте --force.", flush=True)
        return
    ox.settings.log_console = True
    with tempfile.TemporaryDirectory(prefix="prepare_omsk_", dir=CITY) as tmp:
        tmp = Path(tmp)
        print("[1/3] Выделение территории Омска с буфером 500 м", flush=True)
        buffer_file = tmp / "buffer.geojson"
        gpd.GeoDataFrame(geometry=boundary.to_crs(UTM).buffer(500), crs=UTM).to_crs(4326).to_file(buffer_file, driver="GeoJSON", index=False)
        extract = tmp / "omsk.osm.pbf"
        run_osmium("extract", "-s", "smart", "-p", buffer_file, args.pbf.resolve(), "-o", extract)
        if need_graph:
            print("[2/3] Построение дорожного графа", flush=True)
            graph = ox.graph.graph_from_pbf(extract, network_type="drive", simplify=True, retain_all=True)
            graph = ox.truncate.truncate_graph_polygon(graph, polygon)
            graph = ox.truncate.largest_component(graph, strongly=False)
            if not graph.number_of_edges():
                raise ValueError("Пустой дорожный граф")
            temp_graph = tmp / "graph_drive.graphml"
            ox.save_graphml(graph, filepath=temp_graph)
            # Проверка читаемости формата, который использует приложение.
            loaded = ox.load_graphml(temp_graph)
            print(f"Узлы: {len(loaded):,}; рёбра: {loaded.number_of_edges():,}", flush=True)
            temp_graph.replace(graph_path)
        else:
            print("[2/3] Граф уже существует", flush=True)
        if need_buildings:
            print("[3/3] Извлечение зданий и этажности", flush=True)
            xml = tmp / "buildings.osm"
            run_osmium("tags-filter", extract, "wr/building", "-o", xml)
            buildings = ox.features.features_from_xml(xml, tags={"building": True})
            buildings = buildings.to_crs(4326)
            buildings = buildings.loc[buildings.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
            buildings = buildings.loc[buildings.geometry.intersects(polygon)].to_crs(UTM)
            buildings = buildings.reset_index(drop=True)
            if buildings.empty:
                raise ValueError("Не найдено зданий в границах Омска")
            # Та же обработка этажности и упрощение геометрии, что в Cell.load_buildings.
            if "building:levels" in buildings:
                levels = (buildings["building:levels"].fillna(3).astype(str)
                          .str.extract(r"(\d+)")[0].fillna(3).astype(float))
            else:
                levels = 3.0
            result = buildings[["geometry"]].copy()
            result["building:levels"] = levels
            result["geometry"] = result.geometry.simplify(1.0)
            # GeoJSON в WGS84; Cell.load_buildings переведёт в UTM.
            temp_buildings = tmp / "buildings_cache.json"
            result.to_crs(4326).to_file(temp_buildings, driver="GeoJSON", index=False)
            loaded = gpd.read_file(temp_buildings)
            if loaded.empty or "building:levels" not in loaded.columns:
                raise ValueError("Некорректный кеш зданий")
            print(f"Здания: {len(loaded):,}", flush=True)
            temp_buildings.replace(buildings_path)
        else:
            print("[3/3] Кеш зданий уже существует", flush=True)
    print("Готово. Запустите python main.py", flush=True)


if __name__ == "__main__":
    main()
