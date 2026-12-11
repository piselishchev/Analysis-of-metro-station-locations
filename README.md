# Metro Future 2.0

Исследовательская GIS-панель для предварительного выбора зон и точек расширения метро в Нижнем Новгороде. Режим дополнительного охвата считает оценочный городской спрос, который обслужили бы новые станции в пределах заданного расстояния. Спрос в пересекающихся зонах учитывается один раз.

Демонстрация использует локальный автомобильный граф как приближение, оценочный спрос по площади зданий и архивный список станций. Пассажиропоток, инженерная осуществимость и фактическая доступность пешком требуют отдельных данных и проверок.

## Установка и запуск

Требуется Python 3.12. Проверено на Windows с Python 3.12.16. Команды выполняются из корня клона.

**PowerShell**

    py -3.12 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\.venv\Scripts\python.exe main.py

Если Python установлен без Windows Launcher, первую команду можно выполнить через исполняемый файл Python 3.12 с полным путём.

**Linux**

    python3.12 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
    .venv/bin/python main.py

Откройте <http://127.0.0.1:5000/>. После установки пакетов карта, расчёт и экспорт работают автономно. Основные дороги, граница, OpenLayers и исходные точки поставляются в репозитории.

| Переменная | По умолчанию | Назначение |
|---|---|---|
| METRO_HOST | 127.0.0.1 | Адрес запуска сервера |
| METRO_PORT | 5000 | Порт HTTP |
| METRO_DEBUG | 0 | Отладочный режим Flask при значении 1 |
| METRO_SECRET_KEY | пусто | Ключ Flask при использовании расширений с сессиями |
| METRO_DATA | data/demo | Каталог подготовленного города |
| METRO_ONLINE_TILES | 0 | 1 включает подложку OSM. При недоступности тайлов работает локальная карта |

## Как пользоваться

1. Выберите сценарий, число станций, радиус и способ измерения расстояния.
2. Нажмите «Рассчитать». В панели результатов видны охват до и после, список и параметры выбранной точки.
3. Сохраните расчёт для сравнения и запустите следующий с тем же радиусом и способом измерения. GeoJSON и CSV выгружаются с параметрами анализа и атрибуцией.

## Проверки и воспроизведение

Команды ниже используют Python из активированного окружения либо тот же полный путь к исполняемому файлу, что и при установке.

    python -m pip install -r requirements-dev.txt
    python -m pytest
    python -m scripts.analyze
    python -m scripts.benchmark

Чтобы передать свои параметры в CLI, сохраните JSON в scenario.json и укажите этот путь при запуске.

    python -m scripts.analyze --scenario-file scenario.json

Для сравнения с реализацией из исходного ZIP нужны зависимости исторического снимка. Сначала проверьте хеш и распакуйте подлинный ZIP с помощью скрипта подготовки. Затем передайте его каталог архивному измерению.

    python -m pip install -r requirements-baseline.txt
    python -m scripts.prepare_data --archive "PATH_TO_AUTHORIZED_ZIP" --source "../metro-snapshot" --out "scratch/rebuilt-data"
    python -m scripts.legacy_run "../metro-snapshot" "scratch/legacy.json"
    python -m scripts.benchmark --legacy "scratch/legacy.json"

Отдельная демографическая проверка воспроизводится локальной командой **python -m scripts.validate_worldpop**. Подготовленный городской фрагмент WorldPop входит в репозиторий.

Браузерный тест запускается командой **node tests/browser.cjs** при работающем сервере. Требуется Playwright в локальном окружении Node.js. Переменные METRO_TEST_URL, METRO_BROWSER и METRO_SCREENSHOTS задают адрес, браузер и каталог снимков. Сценарий блокирует внешние запросы и записывает снимки для трёх размеров окна.

## Материалы проекта

- [Методика, допущения и ограничения](docs/METHODOLOGY.md)
- [Эксперименты, CSV и JSON](docs/EXPERIMENTS.md)
- [Архитектура, API и параметры](docs/ARCHITECTURE.md)
- [Аудит исходного снимка](docs/AUDIT.md)
- [Согласование с конкурсными материалами](docs/CLAIMS_MATRIX.md)
- [История изменений](docs/CHANGELOG.md)
- [Схема защиты](docs/DEFENSE.md)
- [Источники, лицензии и манифест](data/README.md)

[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Локальный OpenLayers 10.6.1 распространяется с [лицензией BSD-2-Clause](app/static/vendor/LICENSE.md).
