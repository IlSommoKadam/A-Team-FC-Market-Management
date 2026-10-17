@echo off
rem Apre nel firewall di Windows la porta HTTPS usata da Caddy (porta interna, letta da porta_interna.txt).
rem Da eseguire SUL SERVER con tasto destro > Esegui come amministratore.
cd /d "%~dp0"
net session >nul 2>&1
if errorlevel 1 (echo Esegui questo file con tasto destro ^> Esegui come amministratore. & pause & exit /b 1)
if exist porta_interna.txt (set /p PORT=<porta_interna.txt) else (set /p PORT=Porta INTERNA del PC a cui il router inoltra ^(es. 443^): )
if "%PORT%"=="" (echo Porta mancante. & pause & exit /b 1)
netsh advfirewall firewall delete rule name="FC27 Market HTTPS" >nul 2>&1
netsh advfirewall firewall delete rule name="A-Team FC Market HTTPS" >nul 2>&1
netsh advfirewall firewall add rule name="A-Team FC Market HTTPS" dir=in action=allow protocol=TCP localport=%PORT%
echo Porta %PORT% aperta. Sul router la porta esterna deve inoltrare a questa porta del PC.
pause
