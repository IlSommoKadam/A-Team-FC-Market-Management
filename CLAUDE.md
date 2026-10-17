# Regole di lavoro

## Pubblicare sempre le nuove versioni su Mega

Ogni modifica a server, app Android, userscript o kit del server remoto va pubblicata, nello
stesso lavoro, nella cartella sincronizzata con Mega `C:\WORK\ESA\Share\pub\Pubblici`.
Non chiudere un lavoro con le modifiche solo in locale.

- **Server** (`server/`, `server/static/`): alza `LOCAL_VERSION` e `LOCAL_CODE` in `server/updates.py`,
  poi `server\publish_share.bat`. Pubblica exe, zip e `fc27market-server-version.json` e aggiorna il kit.
- **App Android**: alza `versionName` e `versionCode` in `android/app/build.gradle.kts`, poi
  `gradlew assembleRelease`. Pubblica APK e `fc27market-version.json`, anche nel kit.
- **Userscript**: alza `@version` nell'header, poi pubblica il server (lo userscript viaggia dentro
  il server, che lo offre a Tampermonkey per gli aggiornamenti).
- **Kit server remoto** (`dist/server-remoto`: Caddyfile, .bat, LEGGIMI.txt): `server\publish_share.bat`
  lo copia in `Pubblici\A-Team FC Market\Server`.

Mai pubblicare file con segreti: `dominio.txt`, `porta*.txt`, `duckdns_token.txt`, `data\`.

## Aggiornamento automatico

Ogni componente deve poter trovare e installare da solo le nuove versioni (vedi README, "Aggiornamenti").
Un componente nuovo va collegato allo stesso sistema: file versione JSON su Mega + controllo periodico.
