@echo off
rem Pubblica server .exe + zip sorgenti + JSON nella cartella Share sincronizzata con Mega.
rem La versione si cambia SOLO in updates.py (LOCAL_VERSION / LOCAL_CODE).
cd /d "%~dp0"
py -3 publish_share.py %*
if errorlevel 1 (echo Pubblicazione fallita & pause & exit /b 1)
echo Fatto.
