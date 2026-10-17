@echo off
setlocal
title A-Team FC Market - server remoto
cd /d "%~dp0"

rem --- nome DuckDNS (chiesto solo la prima volta, poi letto da dominio.txt)
if exist dominio.txt goto :dominio_ok
set /p DOMAIN=Nome DuckDNS del server (es. ateam-tuonome.duckdns.org):
if "%DOMAIN%"=="" (echo Nome mancante. & pause & exit /b 1)
>dominio.txt echo %DOMAIN%
:dominio_ok
set /p DOMAIN=<dominio.txt

rem --- porta ESTERNA del router (quella che si usa da internet, es. 8443) -> porta.txt
if exist porta.txt goto :porta_ok
set /p PORT=Porta ESTERNA aperta sul router (es. 8443; NO porte basse come 101, i browser le bloccano):
if "%PORT%"=="" (echo Porta mancante. & pause & exit /b 1)
>porta.txt echo %PORT%
:porta_ok
set /p PORT=<porta.txt

rem --- porta INTERNA del PC verso cui il router inoltra (dove ascolta Caddy) -> porta_interna.txt
if exist porta_interna.txt goto :porta_int_ok
set /p LPORT=Porta INTERNA del PC a cui il router inoltra la %PORT% (es. 443 o %PORT%):
if "%LPORT%"=="" (echo Porta mancante. & pause & exit /b 1)
>porta_interna.txt echo %LPORT%
:porta_int_ok
set /p LPORT=<porta_interna.txt

rem --- token DuckDNS (chiesto solo la prima volta, poi letto da duckdns_token.txt)
if exist duckdns_token.txt goto :token_ok
set /p DDTOKEN=Token DuckDNS (in alto nella pagina di duckdns.org):
if "%DDTOKEN%"=="" (echo Token mancante. & pause & exit /b 1)
>duckdns_token.txt echo %DDTOKEN%
:token_ok
set /p DDTOKEN=<duckdns_token.txt

if not exist caddy.exe (
  echo Manca caddy.exe in questa cartella.
  echo Scaricalo da https://caddyserver.com/download ^(Windows amd64^) aggiungendo il modulo
  echo github.com/caddy-dns/duckdns, rinominalo caddy.exe e rilancia.
  pause
  exit /b 1
)

rem --- installazioni fatte prima del cambio nome: l'exe aveva il nome vecchio
if not exist ATeamFCMarketServer.exe if exist FC27MarketServer.exe ren FC27MarketServer.exe ATeamFCMarketServer.exe

rem --- server: ascolta solo in locale, da internet si passa da Caddy (HTTPS)
start "A-Team FC Market server" ATeamFCMarketServer.exe --host 127.0.0.1 --port 8765 --public-url https://%DOMAIN%:%PORT%

rem --- Caddy: ottiene e rinnova da solo il certificato per il dominio (verifica DNS DuckDNS)
set ATEAM_DOMAIN=%DOMAIN%
set ATEAM_PORT=%LPORT%
set DUCKDNS_TOKEN=%DDTOKEN%
echo Indirizzo pubblico: https://%DOMAIN%:%PORT%  (Caddy ascolta sulla porta %LPORT% del PC)
echo Chiudi questa finestra per fermare Caddy. Log anche in caddy.log
caddy.exe run --config Caddyfile --adapter caddyfile
pause
