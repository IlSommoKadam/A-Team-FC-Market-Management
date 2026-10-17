@echo off
rem Installa il server su QUESTO PC (uso in casa, senza Caddy/DuckDNS):
rem copia l'exe in %LOCALAPPDATA%\ATeamFCMarket (fuori da Mega: i dati e il token restano solo qui),
rem crea i collegamenti "A-Team FC Market server" su Desktop e menu Start e avvia il server.
rem Il server si gestisce dall'icona vicino all'orologio. Si aggiorna da solo.
setlocal
cd /d "%~dp0"
set "DEST=%LOCALAPPDATA%\ATeamFCMarket"
set "OLD=%LOCALAPPDATA%\FC27Market"
if not exist ATeamFCMarketServer.exe (echo Manca ATeamFCMarketServer.exe in questa cartella. & pause & exit /b 1)
rem installazione fatta prima del cambio nome (FC27 Market): si sposta con dati e token
if exist "%OLD%" if not exist "%DEST%" (
  taskkill /im FC27MarketServer.exe >nul 2>&1
  timeout /t 3 /nobreak >nul
  move "%OLD%" "%DEST%" >nul
  if errorlevel 1 (echo Non riesco a spostare %OLD%: chiudi il server dall'icona vicino all'orologio e riprova. & pause & exit /b 1)
  del /q "%DEST%\FC27MarketServer.exe" >nul 2>&1
  del /q "%USERPROFILE%\Desktop\FC27 Market server.lnk" "%APPDATA%\Microsoft\Windows\Start Menu\Programs\FC27 Market server.lnk" >nul 2>&1
)
if not exist "%DEST%" mkdir "%DEST%"
copy /y ATeamFCMarketServer.exe "%DEST%\ATeamFCMarketServer.exe" >nul
if errorlevel 1 (echo Copia non riuscita: chiudi il server dall'icona vicino all'orologio e riprova. & pause & exit /b 1)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$w = New-Object -ComObject WScript.Shell; $exe = Join-Path $env:LOCALAPPDATA 'ATeamFCMarket\ATeamFCMarketServer.exe';" ^
  "foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {" ^
  "  Remove-Item (Join-Path $dir 'FC27 Market server.lnk') -ErrorAction SilentlyContinue;" ^
  "  $l = $w.CreateShortcut((Join-Path $dir 'A-Team FC Market server.lnk')); $l.TargetPath = $exe; $l.Arguments = '--background';" ^
  "  $l.WorkingDirectory = Split-Path $exe; $l.IconLocation = $exe + ',0'; $l.Description = 'Avvia il server A-Team FC Market'; $l.Save() }"
start "" "%DEST%\ATeamFCMarketServer.exe" --background
echo.
echo Fatto. Server installato in %DEST%
echo  - Collegamento "A-Team FC Market server" sul Desktop e nel menu Start
echo    (tasto destro sul collegamento ^> Aggiungi alla barra delle applicazioni, se lo vuoi li)
echo  - Icona del server vicino all'orologio: clic = dashboard, tasto destro = menu
echo    (se non la vedi, clicca la freccina ^^ vicino all'orologio)
echo.
pause
