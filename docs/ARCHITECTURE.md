# Архитектура

Metro Future остаётся модульным монолитом на Flask и OpenLayers. Расчёт и подготовка данных могут работать из CLI без запуска HTTP-сервера.

## Дерево до и после

```text
До                                 После
main.py                            main.py
app/                               app/
  modules/flask/                     api/          HTTP, валидация, экспорт
  modules/macro.py                   domain.py     типы данных и сценарий
  modules/micro.py                   geo/          CRS, граф, загрузка
  services/grid_maker/               analysis/     спрос, кандидаты, выбор, метрики
  utils/                             services/    подготовка и координация
  templates/ и static/               templates/ и static/
data/cities/ и data/osmnx_cache/    data/demo/      подготовленные данные и манифест
                                   scripts/       подготовка, CLI, эксперименты
                                   tests/ и docs/
```

## Поток данных

```mermaid
flowchart LR
    Input["Архив: здания, граф, граница"] --> Prepare["CLI: проверка SHA, CRS, восстановление тегов"]
    Prepare --> Dataset["Локальный набор с манифестом"]
    Dataset --> Service["AnalysisService: загрузка и кэш сетей"]
    Scenario["Карта или CLI: валидированный Scenario"] --> Service
    Service --> Demand["100 м: оценка спроса"]
    Service --> Candidates["500/1000/1500 м: зоны и узлы сети"]
    Demand --> Select["Множества охвата и выбор точек"]
    Candidates --> Select
    Select --> Output["Метрики, GeoJSON, CSV"]
```

| Прежний модуль | Нынешний модуль | Причина перехода |
|---|---|---|
| main.py и app/config.py | main.py, app/config.py, app/__init__.py | Настройки через окружение, данные загружаются по запросу. |
| app/modules/flask/citymap.py | app/api/routes.py, app/api/validation.py | Проверка параметров, единый контракт API, экспорт. |
| app/services/grid_maker/ и app/utils/json_helper.py | app/domain.py, app/geo/dataset.py, app/geo/geometry.py, app/analysis/population.py | Убрать глобальные атрибуты ячеек, явно применять маску, единицы и допущения. |
| app/utils/osmnx_helper.py | app/geo/network.py | Обратная сеть, узлы, сетевой минимум и привязка. |
| app/modules/macro.py и app/modules/micro.py | app/analysis/candidates.py, scoring.py, optimization.py, evaluation.py | Пространственное сито, критерии и совместный выбор проверяются независимо. |
| app/templates/map.html и страницы описания | app/templates/map.html, app/static/metro.js, app/static/metro.css | Компактная GIS-панель с локальным OpenLayers и методикой. |

## Запрос, состояние и расчёт

- create_app создаёт отдельную ленивую службу. Подготовленный городской набор принадлежит экземпляру AnalysisService. Версия набора, CRS и состав сети фиксированы внутри экземпляра.
- AnalysisService.prepare_grid(step, mode) кэширует обрезанные макроячейки и ограниченную радиусом 1500 м разреженную матрицу расстояний. В ключе размер сетки и метрика, остальные свойства сети фиксированы экземпляром. При смене набора запускается новый экземпляр. Максимум шесть сочетаний ключей.
- AnalysisService.analyze(scenario) применяет текущее R, ограничения, население и критерии к неизменяемой подготовке. Расстояния до ЖД, центра и аэропорта кэшируются для полного списка кандидатов. Запросы с разными параметрами не меняют данные друг друга.
- RoadNetwork.nearest_to вычисляет расстояния от спроса до ближайшей цели. Граф и исходная цель представлены виртуальными источниками на обратных дугах. Длина офсетных дуг равна расстоянию привязки.
- select_sites принимает двоичную матрицу охвата и конфликтующие пары. evaluate_coverage считает показатели уже выбранных точек на общей шкале.

## HTTP и CLI

| Метод и путь | Данные |
|---|---|
| GET /, GET /map/Nizhny-Novgorod | Одна GIS-панель. Старый путь карты сохранён. |
| GET /api/metadata | Версия, источники, CRS, характеристики графа и предел привязки. |
| GET /api/layers | GeoJSON FeatureCollection для границы, дорог, метро и ЖД с метаданными. |
| POST /api/analysis | Объект Scenario. Поля status, scenario, metrics, results, layers, warnings. |
| POST /submit | Путь совместимости с прежним запросом, принимает n_stations и criteria. Ответ переведён на новый контракт. |
| POST /api/export/geojson | Выбранные точки с метаданными сценария и метриками. |
| POST /api/export/csv | Строки выбранных точек и параметры. При пустом выборе остаётся строка метаданных. |
| python -m scripts.analyze | Тот же валидатор и AnalysisService. При необходимости включает GeoJSON-слои. |

Значения по умолчанию — k=3, radius_m=800, grid_m=1000, separation_m=800, existing_separation_m=500, floor_default=3, unknown_residential_share=0.35, distance=network, method=coverage. Размер сетки выбирается из 500, 1000, 1500. k целое от 1 до 30, R от 100 до 1500 м. Способы distance — network или straight. Режимы method — coverage, transit, custom, legacy, population.

Пользовательский режим принимает criteria как список из population, metro, center, airport, train либо weights как объект с этими ключами. При передаче обоих вес должен соответствовать списку. Суммарный вес положителен. Ошибочные запросы получают 400, недоступные данные — 503. Допустимый запрос при недостатке точек получает 200 со status=insufficient, maximum_found и отметкой доказанности.

results содержит rank, id, координаты lon/lat, cell (идентификатор, площадь, спрос, плотность), point (сетевые расстояния и ID ближайших станций, топология), suitability, критерии и предельный вклад. GeoJSON использует WGS84 и порядок долгота, широта. При недостижимости расстояние или ID равно null. Статус heuristic означает эвристику, optimal относится к точному перебору на малом наборе. Для недостатка точек maximum_proven=true означает, что решатель доказал максимальную мощность при ограничениях.
