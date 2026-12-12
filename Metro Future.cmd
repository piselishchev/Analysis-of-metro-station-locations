@echo off
setlocal
chcp 65001 >nul
title Metro Future
pushd "%~dp0" || exit /b 1
if not exist "app\templates\map.html" goto unpack
if not exist "data\demo\manifest.json" goto unpack

set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "PY=.metro\env\Scripts\python.exe"
if exist "%PY%" (
  fc /b "requirements.txt" ".metro\installed.txt" >nul 2>nul
  if not errorlevel 1 (
    "%PY%" -c "import flask, shapely, numpy, scipy, pyproj, networkx" >nul 2>nul
    if not errorlevel 1 goto start
  )
)

echo Подготовка Metro Future. При первом запуске нужен интернет.
set "UV_CACHE_DIR=%CD%\.metro\cache"
set "UV_PYTHON_INSTALL_DIR=%CD%\.metro\python"
set "UV_NO_CONFIG=1"
set "UV_PYTHON_BIN_DIR=%CD%\.metro\bin"
set "UV=.metro\uv.exe"
if not exist ".metro" mkdir ".metro" || goto failed
if not exist "%UV%" (
  curl.exe -fsSL --retry 2 --connect-timeout 20 -o ".metro\uv.whl" "https://files.pythonhosted.org/packages/11/0b/50e13ebc1eedb36d88524b7740f78351be33213073e3faf81ac8925d0c6e/uv-0.9.18-py3-none-win_amd64.whl" || goto failed
  powershell.exe -NoProfile -NonInteractive -Command "if (([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([IO.File]::ReadAllBytes('.metro\uv.whl'))).Replace('-','')) -ne 'c82b0e2e36b33e2146fba5f0ae6906b9679b3b5fe6a712e5d624e45e441e58e9') {exit 1}" || goto failed
  tar.exe -xf ".metro\uv.whl" -C ".metro" --strip-components 2 uv-0.9.18.data/scripts/uv.exe || goto failed
)
echo Устанавливаем Python в папку проекта…
"%UV%" venv --quiet --python 3.12 --managed-python --allow-existing ".metro\env" || goto failed
echo Устанавливаем библиотеки…
"%UV%" pip install --quiet --python "%PY%" -r requirements.txt || goto failed
copy /y "requirements.txt" ".metro\installed.txt" >nul || goto failed

:start
echo Открываем карту в браузере…
"%PY%" -m launch.local
if errorlevel 1 goto failed
popd
exit /b 0

:unpack
echo Сначала распакуйте всю папку проекта, затем откройте Metro Future.cmd.
pause
exit /b 1

:failed
echo Не удалось открыть Metro Future. Проверьте подключение и повторите запуск.
echo Для запуска онлайн откройте «Metro Future Online» в папке проекта.
pause
exit /b 1
