"""Run the common-pool experiments, sensitivity, hidden stations and timings."""

import argparse
import csv
import ctypes
from dataclasses import replace
from datetime import datetime, timezone
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
from time import perf_counter

import numpy as np
from scipy.spatial.distance import cdist

from app.domain import Scenario
from app.geo.dataset import read_json
from app.geo.geometry import PROJECT
from app.geo.network import xy_for
from app.services.analysis import AnalysisService

HOLDOUT_IDS = ("metro-11", "metro-12")
SEED = 20261211
BASE = Scenario()


def memory_mib(*, peak=True):
    if os.name != "nt":
        if not peak:
            statm = Path("/proc/self/statm")
            return int(statm.read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20 if statm.exists() else None
        import resource
        factor = 1 if sys.platform == "darwin" else 1024
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * factor / 2**20

    from ctypes import wintypes

    class ProcessMemory(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD)] + [
            (key, ctypes.c_size_t) for key in ("peak", "working", "paged_peak", "paged", "nonpaged_peak",
                                               "nonpaged", "pagefile", "pagefile_peak")
        ]

    stats = ProcessMemory()
    stats.cb = ctypes.sizeof(stats)
    get_process = ctypes.windll.kernel32.GetCurrentProcess
    get_process.restype = wintypes.HANDLE
    get_metrics = ctypes.windll.psapi.GetProcessMemoryInfo
    get_metrics.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessMemory), wintypes.DWORD]
    if not get_metrics(get_process(), ctypes.byref(stats), stats.cb):
        return None
    return (stats.peak if peak else stats.working) / 2**20


def xy_from_locations(locations, lat_first=False):
    points = np.array(locations, dtype=float).reshape(-1, 2)
    lon, lat = (points[:, 1], points[:, 0]) if lat_first else (points[:, 0], points[:, 1])
    if not len(points):
        return np.empty((0, 2))
    return np.column_stack(PROJECT.transform(lon.tolist(), lat.tolist()))


def selected_xy(result):
    return xy_from_locations([(item["lon"], item["lat"]) for item in result["results"]])


def summarize(result):
    return {key: result[key] for key in ("scenario", "status", "selected_count", "candidates_count",
                                          "maximum_found", "maximum_proven", "metrics", "distance_label")} | {
        "stations": [{"id": site["id"], "cell": site["cell"]["id"], "lon": site["lon"], "lat": site["lat"]}
                     for site in result["results"]],
    }


def comparison(service):
    rows = []
    for k in (1, 3, 5, 10, 30):
        for method in ("legacy", "population", "coverage"):
            started = perf_counter()
            result = service.analyze(replace(BASE, k=k, method=method), include_layers=False)
            independent_metrics = service.evaluate_points(replace(BASE, k=k, method=method), selected_xy(result))[0]
            if any(not np.isclose(independent_metrics[key], result["metrics"][key]) for key in
                   ("additional_people", "covered_after_people", "covered_before_people")):
                raise RuntimeError("Independent evaluation disagrees with service output")
            rows.append(summarize(result) | {"seconds_including_evaluation": perf_counter() - started})
    return rows


def sensitivity(service):
    reference = service.analyze(BASE, include_layers=False)
    scenarios = {
        "reference": BASE,
        "radius_500": replace(BASE, radius_m=500), "radius_1000": replace(BASE, radius_m=1000),
        "grid_500": replace(BASE, grid_m=500), "grid_1500": replace(BASE, grid_m=1500),
        "floor_2": replace(BASE, floor_default=2), "floor_5": replace(BASE, floor_default=5),
        "residential_20pct": replace(BASE, unknown_residential_share=0.2),
        "residential_50pct": replace(BASE, unknown_residential_share=0.5),
        "straight": replace(BASE, distance="straight"),
        "custom_80_demand": replace(BASE, method="custom", weights=(("population", 0.8), ("train", 0.2))),
        "custom_80_rail": replace(BASE, method="custom", weights=(("population", 0.2), ("train", 0.8))),
        "transit": replace(BASE, method="transit"),
    }
    reference_cells = {site["cell"]["id"] for site in reference["results"]}
    position = selected_xy(reference)
    output = {}
    for name, scenario in scenarios.items():
        result = service.analyze(scenario, include_layers=False)
        cells = {site["cell"]["id"] for site in result["results"]}
        delta = cdist(position, selected_xy(result))
        primary = summarize(result)
        primary["jaccard_to_reference"] = len(cells & reference_cells) / len(cells | reference_cells) if (
            scenario.grid_m == BASE.grid_m and (cells | reference_cells)) else None
        primary["symmetric_mean_nearest_to_reference_m"] = (
            float((delta.min(axis=0).mean() + delta.min(axis=1).mean()) / 2) if delta.size else None
        )
        output[name] = primary
    return output


def hidden_stations(service):
    active = tuple(site for site in service.city.metro if site.id not in HOLDOUT_IDS)
    withheld = tuple(site for site in service.city.metro if site.id in HOLDOUT_IDS)
    rows = []
    for method in ("population", "coverage"):
        for k in (2, 5, 10):
            result = service.analyze(replace(BASE, method=method, k=k), active=active, include_layers=False)
            separation = cdist(xy_for(withheld), selected_xy(result))
            closest = separation.min(axis=1) if result["results"] else np.full(len(withheld), np.inf)
            rows.append({
                "method": method, "k": k, "selected_count": result["selected_count"],
                "median_nearest_m": float(np.median(closest)) if np.isfinite(closest).all() else None,
                "hit_share_800_m": float(np.mean(closest <= 800)), "held_out": [
                    {"id": site.id, "name": site.name, "opened": site.opened,
                     "nearest_proposal_m": float(distance) if np.isfinite(distance) else None}
                    for site, distance in zip(withheld, closest)
                ],
            })
    return {"all_snapshot_2026": True, "holdout_ids": HOLDOUT_IDS, "active_count": len(active),
            "holdout_has_no_role_in_calibration": True, "rows": rows}


def evaluate_archived(service, legacy):
    output = {}
    for label in ("original", "bug_fixed"):
        rows = []
        for k, data in legacy[label].items():
            row = {"k": int(k), **data}
            if "points_lat_lon" in row:
                points = xy_from_locations(row["points_lat_lon"], lat_first=True)
                row["selected_count"] = len(points)
                row["metrics"] = service.evaluate_points(replace(BASE, k=int(k)), points)[0]
                row["same_candidate_pool"] = False
            rows.append(row)
        output[label] = rows
    return {"before_analysis_seconds": legacy["before_analysis_seconds"], **output}


def timings(location, repeats):
    output = {}
    for k in (3, 10, 30):
        samples = {"preparation": [], "cold_analysis": [], "warm_analysis": []}
        working_set = {phase: [] for phase in samples}
        for _ in range(repeats):
            started = perf_counter()
            service = AnalysisService(location)
            samples["preparation"].append(perf_counter() - started)
            working_set["preparation"].append(memory_mib(peak=False))
            scenario = replace(BASE, k=k)
            for phase in ("cold_analysis", "warm_analysis"):
                started = perf_counter()
                service.analyze(scenario, include_layers=True)
                samples[phase].append(perf_counter() - started)
                working_set[phase].append(memory_mib(peak=False))
        output[str(k)] = {
            "samples_seconds": samples,
            "median_seconds": {phase: median(time) for phase, time in samples.items()},
            "samples_working_set_mib": working_set,
            "median_working_set_mib": {phase: median(values) if None not in values else None
                                       for phase, values in working_set.items()},
        }
    return output


def markdown(report):
    lines = [
        "# Эксперименты Metro Future", "",
        f"Замер в UTC — {report['date_utc']}. Набор — {report['dataset']['dataset']}.",
        f"Среда — {report['environment']['platform']}, {report['environment']['cpu']}, "
        f"{report['environment']['logical_cpus']} логических процессоров, Python {report['environment']['python']}.",
        "Версии библиотек, отдельные замеры и координаты есть в results.json. "
        "Сценарии детерминированы. Seed сохранён для воспроизводимости окружения, случайная выборка не использовалась.", "",
        "## Проверка гипотезы на общем наборе кандидатов", "",
        "Радиус 800 м по дорожному приближению, макроячейка 1000 м, "
        "между новыми точками не менее 800 м, до действующих не менее 500 м. "
        "Охват оценивается одним вычислением для всех методов. Расчётная оценка спроса служит общей шкалой.", "",
        "| Запрошено | Метод | Выбрано | Кандидатов | Доп. охват, оц. чел. | Доля города | После, оц. чел. | Без охвата | Пересечения | Среднее до метро, м |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    names = {"legacy": "A: формулы архива", "population": "B: спрос по ячейкам", "coverage": "Доп. охват"}
    for item in report["common_pool"]:
        m, scenario = item["metrics"], item["scenario"]
        lines.append(f"| {scenario['k']} | {names[scenario['method']]} | {item['selected_count']} | {item['candidates_count']} | "
                     f"{m['additional_people']:.0f} | {m['additional_city_share']:.2%} | {m['covered_after_people']:.0f} | "
                     f"{m['uncovered_people']:.0f} | {m['multiple_new_zones_people']:.0f} | {m['distance_after']['mean_m']:.0f} |")
    reference = report["sensitivity"]["reference"]["metrics"]
    by_k = {(row["scenario"]["k"], row["scenario"]["method"]): row["metrics"]["additional_people"]
            for row in report["common_pool"]}
    comparisons = [(k, by_k[k, "coverage"] - by_k[k, "legacy"], by_k[k, "coverage"] - by_k[k, "population"])
                   for k in (1, 3, 5, 10, 30)]
    bigger_a = sum(a > 1e-6 for _, a, _ in comparisons)
    bigger_b = sum(b > 1e-6 for _, _, b in comparisons)
    tied_b = sum(abs(b) <= 1e-6 for _, _, b in comparisons)
    lines += [
        "",
        f"У режима дополнительного охвата прирост выше, чем у A, в {bigger_a} из 5 конфигураций. "
        f"При сравнении с B число улучшений равно {bigger_b}, а число совпадений по приросту — {tied_b}. "
        "Сравнение опирается на ту же модель спроса, по которой выбирались точки. "
        "Выигрыш по охвату сам по себе не устанавливает, как изменится реальный пассажиропоток.", "",
        f"Оценочный спрос города {reference['city_demand_people']:.0f} чел. "
        f"До расчёта охвачено {reference['covered_before_people']:.0f}. "
        f"Доля дополнительного от ранее неохваченного спроса, медианное расстояние, "
        f"несопоставленные с графом ячейки и недостижимый спрос приведены в CSV/JSON.", "",
        "## Реализация из архива", "",
        "Исторические точки оценены по той же функции охвата, но исходные алгоритмы строят свой набор "
        "кандидатов и используют другие ограничения. Сопоставимая проверка приведена выше.", "",
    ]
    archived = report.get("archived")
    if archived:
        lines.append(f"Подготовка исходной сетки и графа заняла {archived['before_analysis_seconds']:.2f} с.")
        for label in ("original", "bug_fixed"):
            lines += ["", f"#### {label}", ""]
            for row in archived[label]:
                if "error" in row:
                    lines.append(f"- k={row['k']} — {row['error']}")
                else:
                    elapsed = median(row["seconds"]) if isinstance(row["seconds"], list) else row["seconds"]
                    lines.append(f"- k={row['k']} — получено {row['selected_count']} точек, прирост "
                                 f"{row['metrics']['additional_people']:.0f} оц. чел., расчёт {elapsed:.2f} с.")
    else:
        lines.append("Результаты архивного запуска не переданы в этот запуск отчёта.")
    lines += [
        "", "## Чувствительность", "",
        "| Сценарий | Доп. охват, оц. чел. | Доля города | Jaccard ячеек | Среднее симметричное смещение, м |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, row in report["sensitivity"].items():
        m = row["metrics"]
        jaccard = "—" if row["jaccard_to_reference"] is None else f"{row['jaccard_to_reference']:.2f}"
        lines.append(f"| {name} | {m['additional_people']:.0f} | {m['additional_city_share']:.2%} | {jaccard} | "
                     f"{row['symmetric_mean_nearest_to_reference_m']:.0f} |")
    lines += [
        "", "Для разной сетки сравниваются координаты, так как идентификаторы ячеек относятся к разным разрешениям. "
        "Сценарий по прямой меняет правило расстояния и может пересекать физические препятствия.", "",
        "## Скрытые станции", "",
        "Заранее исключены две наиболее поздние станции архивного списка — Горьковская и Стрелка. "
        "Остальные 13 остаются действующими. Метрика — расстояние по прямой от скрытой станции до ближайшего "
        "предложения. Проверяем долю станций в пределах 800 м и медиану расстояния.", "",
        "| Метод | k | Доля в 800 м | Медиана, м | Горьковская, м | Стрелка, м |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in report["hidden_stations"]["rows"]:
        a, b = row["held_out"]
        lines.append(f"| {names[row['method']]} | {row['k']} | {row['hit_share_800_m']:.0%} | "
                     f"{row['median_nearest_m']:.0f} | {a['nearest_proposal_m']:.0f} | {b['nearest_proposal_m']:.0f} |")
    lines += [
        "", "Граф и здания относятся к 2026 году, поэтому это пространственная диагностика на современной "
        "географии. Влияние инфраструктуры, появившейся после открытия станций, возможно.", "",
        "## Производительность", "",
        "Три последовательных замера на конфигурацию. Холодный расчёт строит сетку и матрицу, тёплый использует "
        "их повторно. Оба включают подготовку слоёв GeoJSON в памяти до HTTP-сериализации. "
        "Peak RSS измерен по процессу целиком, включая интерпретатор и библиотеки.", "",
        "| k | Подготовка, с | Холодный расчёт, с | Тёплый расчёт, с | Память после подготовки / холодного / тёплого, МиБ |",
        "|---:|---:|---:|---:|---:|",
    ]
    for k, row in report.get("performance", {}).items():
        t = row["median_seconds"]
        memory = " / ".join(f"{amount:.1f}" if amount is not None else "—"
                            for amount in row["median_working_set_mib"].values())
        lines.append(f"| {k} | {t['preparation']:.3f} | {t['cold_analysis']:.3f} | {t['warm_analysis']:.3f} | {memory} |")
    if report.get("peak_rss_mib"):
        lines.append(f"\nПиковый размер рабочей памяти процесса {report['peak_rss_mib']:.1f} МиБ.")
    lines += [
        "", "## Воспроизведение", "",
        "См. README. Для полной серии укажите распакованный снимок при запуске scripts.legacy_run, "
        "затем передайте его JSON параметром --legacy скрипту scripts.benchmark. "
        "Синтетические регрессионные проверки запускаются отдельно командой python -m pytest.", "",
        "Отдельный эксперимент оценивает подбор точек и перенос калибровки на растровом слое WorldPop 2025. "
        "[Демографическая сверка](experiments/WORLDPOP.md).", "",
        "Слои OpenStreetMap используются по ODbL. [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright).",
    ]
    return "\n".join(lines) + "\n"


def flatten(row):
    result = {key: row["scenario"][key] for key in ("k", "method", "radius_m", "distance", "grid_m",
                                                   "floor_default", "unknown_residential_share")}
    result.update({key: row[key] for key in ("selected_count", "candidates_count", "status")})
    for key, value in row["metrics"].items():
        if isinstance(value, dict):
            result.update({f"{key}_{measure}": number for measure, number in value.items()})
        else:
            result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data/demo"))
    parser.add_argument("--out", type=Path, default=Path("docs/experiments"))
    parser.add_argument("--legacy", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--skip-performance", action="store_true")
    args = parser.parse_args()
    if args.repeats < 3 and not args.skip_performance:
        parser.error("At least 3 performance repeats are required")
    service = AnalysisService(args.data)
    report = {
        "date_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "seed": SEED,
        "dataset": service.metadata(),
        "environment": {"python": platform.python_version(), "platform": platform.platform(),
                        "cpu": platform.processor(), "logical_cpus": os.cpu_count(),
                        "packages": {p: version(p) for p in ("numpy", "scipy", "shapely", "networkx", "pyproj", "flask")}},
        "common_pool": comparison(service), "sensitivity": sensitivity(service),
        "hidden_stations": hidden_stations(service),
    }
    if args.legacy:
        report["archived"] = evaluate_archived(service, read_json(args.legacy))
    if not args.skip_performance:
        report["performance"] = timings(args.data, args.repeats)
        report["peak_rss_mib"] = memory_mib()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                          encoding="utf-8")
    rows = [flatten(item) | {"series": "common_pool"} for item in report["common_pool"]]
    rows.extend(flatten(item) | {"series": label} for label, item in report["sensitivity"].items())
    with (args.out / "results.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.out.parent / "EXPERIMENTS.md").write_text(markdown(report), encoding="utf-8")
    print(args.out.resolve())


if __name__ == "__main__":
    main()
