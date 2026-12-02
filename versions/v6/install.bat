@echo off
set "PATH=%SystemRoot%\System32;%SystemRoot%;%PATH%"
chcp 65001 >nul 2>&1
setlocal
cd /d "%~dp0"
set "PY_HOME=%~dp0.runtime\Python311"
set "PY_EXE=%PY_HOME%\python.exe"

echo Проверяю Python 3.11 x64 и tkinter...
py -3.11 -c "import struct,sys,tkinter; raise SystemExit(0 if sys.version_info[:2] == (3,11) and struct.calcsize('P') == 8 else 1)" >nul 2>&1
if not errorlevel 1 goto launch_py
python -c "import struct,sys,tkinter; raise SystemExit(0 if sys.version_info[:2] == (3,11) and struct.calcsize('P') == 8 else 1)" >nul 2>&1
if not errorlevel 1 goto launch_python
if exist "%PY_EXE%" goto launch_local

echo Python 3.11 x64 не найден. Скачиваю и устанавливаю его рядом с программой.
echo Это выполняется один раз; не закрывайте окно.
set "PY_INSTALLER=%TEMP%\python-3.11.9-amd64.exe"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; try { [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $p=Join-Path $env:TEMP 'python-3.11.9-amd64.exe'; (New-Object Net.WebClient).DownloadFile('https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe',$p); $s=Get-AuthenticodeSignature $p; if($s.Status -ne 'Valid'){throw 'Подпись установщика Python недействительна'}; exit 0 } catch { Write-Error $_; exit 1 }"
if errorlevel 1 goto download_failed
"%PY_INSTALLER%" /quiet InstallAllUsers=0 TargetDir="%PY_HOME%" Include_launcher=0 Include_pip=1 Include_tcltk=1 Include_test=0 Shortcuts=0 PrependPath=0
if errorlevel 1 goto python_install_failed
if not exist "%PY_EXE%" goto python_install_failed

echo Python установлен. Запускаю первоначальную настройку программы.
goto launch_local

:launch_py
echo Запускаю лаунчер через Python 3.11.
py -3.11 main.py --auto-setup
goto report

:launch_python
echo Запускаю лаунчер через Python 3.11.
python main.py --auto-setup
goto report

:launch_local
set "PATH=%PY_HOME%;%PY_HOME%\Scripts;%PATH%"
"%PY_EXE%" main.py --auto-setup
goto report

:download_failed
echo Не удалось скачать Python. Проверьте интернет-соединение и повторите запуск.
goto failed

:python_install_failed
echo Не удалось установить Python 3.11. Запустите install.bat повторно.
goto failed

:report
if errorlevel 1 echo Программа завершилась с ошибкой. Сообщение об ошибке находится выше.
pause
exit /b

:failed
pause
exit /b 1
