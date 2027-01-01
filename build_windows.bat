@echo off
rem Builds dist\WeexBot.exe on this computer. Needs Python 3.11 or newer installed once (python.org, tick "Add python.exe to PATH").
cd /d "%~dp0"
for %%N in (WeexBot.exe ToobitBot.exe) do (
  tasklist /FI "IMAGENAME eq %%N" 2>nul | find /I "%%N" >nul
  if not errorlevel 1 (
    echo The bot is still running as %%N. Right-click its icon by the clock, choose Quit, then run this file again.
    pause
    exit /b 1
  )
)
where python >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Install it from python.org and tick "Add python.exe to PATH", then run this file again.
  pause
  exit /b 1
)
echo [1/4] Preparing a private build folder...
python -m venv .build-venv || goto fail
call .build-venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
echo [2/4] Downloading the parts (a few minutes the first time)...
pip install -r requirements.txt -r requirements-desktop.txt || goto fail
echo [3/4] Running the checks on this computer...
for %%T in (test_strategy test_bot test_control test_dashboard test_app test_market test_weex_calls test_weex_bot test_coins test_signal_ladder test_hand_orders test_manual_plan test_bot_off test_reverse test_tp_auto test_refused test_dca_one test_advisor test_update test_grid test_range_tools test_extras test_own_orders test_split test_boot test_dca_candle test_live_prices test_score test_tune test_fast test_cloud) do (
  python tests\%%T.py >build_check.txt 2>&1
  if errorlevel 1 (
    echo.
    echo The check %%T failed, so the program was not built. These are its failing lines:
    echo.
    findstr /V /B "PASS SKIP" build_check.txt
    echo.
    echo The same text is in the file build_check.txt in this folder. It opens in Notepad now so it can be copied.
    start "" notepad build_check.txt
    pause
    exit /b 1
  )
)
if exist build_check.txt del build_check.txt
echo [4/4] Building the program...
pyinstaller --noconfirm --clean WeexBot.spec || goto fail
echo.
echo Done: dist\WeexBot.exe
echo Move it wherever you like and double-click it. Its settings stay in %%LOCALAPPDATA%%\ToobitBot, the same folder as before.
pause
exit /b 0
:fail
echo.
echo Something above went wrong, so nothing was built.
pause
exit /b 1
