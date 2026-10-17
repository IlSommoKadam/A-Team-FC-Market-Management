@echo off
rem Crea dist\ATeamFCMarketServer.exe (server autonomo, non serve Python sulla macchina di destinazione).
rem Requisito sul PC di build:  py -m pip install pyinstaller
cd /d "%~dp0"
rem lo userscript viaggia dentro l'exe (static\): il server lo offre a Tampermonkey per gli aggiornamenti
copy /y "..\userscript\a-team-fc-market.user.js" "static\" >nul
py -m PyInstaller --noconfirm --clean --onefile --console ^
  --name ATeamFCMarketServer ^
  --add-data "%~dp0static;static" ^
  --icon "%~dp0..\design\export\icona\icon.ico" --hidden-import pystray._win32 ^
  --distpath "..\dist" --workpath "build" --specpath "build" ^
  fcmarket_server.py
if errorlevel 1 (echo Build fallita & pause & exit /b 1)
echo.
echo Creato ..\dist\ATeamFCMarketServer.exe
