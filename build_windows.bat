@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Rematch League Manager: сборка RematchLeagueManager.exe ===
if not exist ".venv" python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install -q --upgrade pip
python -m pip install -q -r requirements-dev.txt
python -m pytest tests -q -k "not ui"
if errorlevel 1 (
  echo ОШИБКА: тесты не пройдены, сборка остановлена.
  pause
  exit /b 1
)
pyinstaller --noconfirm --clean --windowed --onefile --name RematchLeagueManager --collect-all PySide6 --add-data "rematch_manager/data/zplr_history.txt;rematch_manager/data" main.py
echo.
echo Готово: dist\RematchLeagueManager.exe
echo Данные пользователя хранятся отдельно: %%LOCALAPPDATA%%\RematchLeagueManager\
pause
