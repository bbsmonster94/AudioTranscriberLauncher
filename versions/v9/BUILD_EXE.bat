@echo off
set "PATH=%SystemRoot%\System32;%SystemRoot%;%PATH%"
chcp 65001 >nul 2>&1
setlocal EnableExtensions
cd /d "%~dp0"
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY if exist ".runtime\Python311\python.exe" set "PY=.runtime\Python311\python.exe"
if not defined PY (
  py -3.11 -c "import sys; raise SystemExit(0 if sys.version_info[:2]==(3,11) else 1)" >nul 2>&1
  if not errorlevel 1 set "PY=py -3.11"
)
if not defined PY (
  echo [ОШИБКА] Нужен Python 3.11 x64. Сначала выполните install.bat.
  pause
  exit /b 1
)

 echo Проверка Python и архитектуры...
%PY% -c "import sys,struct; print(sys.version); print(struct.calcsize('P')*8,'bit'); raise SystemExit(0 if sys.version_info[:2]==(3,11) and struct.calcsize('P')==8 else 1)"
if errorlevel 1 goto fail

echo Устанавливаю закреплённый PyInstaller для сборки под текущую Windows...
%PY% -m pip install --upgrade "pyinstaller==6.11.1"
if errorlevel 1 goto fail

echo Удаляю предыдущую сборку...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

 echo Собираю единый EXE. Сборку выполняйте на целевой версии Windows.
%PY% -m PyInstaller --noconfirm --clean --onefile --windowed --name AudioTranscriber --collect-all faster_whisper --collect-all ctranslate2 --collect-all av --collect-all sherpa_onnx --hidden-import tkinter --hidden-import tkinter.ttk --hidden-import app_core --hidden-import step_install --hidden-import step_run --hidden-import diar_models main.py
if errorlevel 1 goto fail

echo.
echo ГОТОВО: dist\AudioTranscriber.exe
 echo Перенесите EXE на флешку. Для автономной работы модель Whisper и модели диаризации должны быть включены в сборку отдельно либо доступны в папке models рядом с EXE.
echo ВАЖНО: EXE собирается под ту версию Windows, на которой запущен этот BAT. Для Windows 8.1 собирайте именно на Windows 8.1.
pause
exit /b 0
:fail
echo.
echo СБОРКА НЕ УДАЛАСЬ. Скопируйте весь текст ошибки из этого окна.
pause
exit /b 1
