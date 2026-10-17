# A-Team FC Market

## futbin_history.py

Scarica lo storico prezzi da Futbin (pagina giocatore, grafici incorporati nell'HTML) e lo salva in CSV.

### Requisiti
- Python 3 (`py`) con `requests` (`py -m pip install requests`)

### Input
`players.txt`, un giocatore per riga (le righe con `#` sono ignorate):

```
https://www.futbin.com/27/player/21488/pele
21489 maradona
21496/garrincha
```

### Uso

```bash
py futbin_history.py -i players.txt -o futbin_prices.csv
```

Opzioni:

| Opzione | Default | Descrizione |
|---|---|---|
| `--input`, `-i` | `players.txt` | file con la lista giocatori |
| `--output`, `-o` | `futbin_prices.csv` | CSV di uscita |
| `--delay` | `4` | secondi tra una richiesta e l'altra |
| `--retries` | `3` | tentativi per pagina |
| `--cache-dir` | — | salva/riusa l'HTML scaricato (le pagine in cache non vengono riscaricate) |
| `--platform` | `all` | `ps`, `pc` o `all` |
| `--granularity` | `all` | `daily`, `hourly` o `all` |
| `--version` | `27` | versione FC per le righe senza URL |

### Output (formato long)

```
player_id,name,version,platform,granularity,timestamp_utc,price
21488,Pele Icon,27,pc,daily,2026-09-18T00:00:00Z,15000000
```

- `daily`: un punto al giorno dall'uscita della carta.
- `hourly`: punti orari circa delle ultime 2 settimane (tutti i grafici orari della pagina, uniti senza duplicati).
- I prezzi a 0 (nessun dato) sono scartati; gli orari sono in UTC.

### Note
- Futbin aggiorna i grafici orari solo per circa 14 giorni: per avere uno storico orario lungo, lancia lo script periodicamente (es. ogni giorno) e unisci i CSV.
- Tieni un `--delay` di almeno qualche secondo e controlla i termini d'uso di Futbin prima di scaricare molti giocatori.

## price_check.py

Confronta il prezzo attuale **console** di Futbin, fut.gg ed EasySBC, scarta la fonte più lontana
dalla mediana e calcola il prezzo di consenso (media delle due rimaste).

Fonti:
- **Futbin**: primo box prezzi della pagina giocatore (il primo è console, il secondo PC);
- **fut.gg**: blob CDN pubblici (`r2.fut.gg/<game>/manifest.json` + `player-prices-ps5-dyn` /
  `player-prices-index`), lo stesso canale usato dal sito. Circa 20.000 carte; l'API
  `player-prices/<ea_id>` risponde 403 (Cloudflare) e non va usata. Opzione `--futgg-platform pc`
  per i prezzi PC;
- **EasySBC**: `price` di `https://api-fc27.easysbc.io/players/<ea_id>`.

### Input
`check_players.txt`: `<ea_resource_id> <URL Futbin | futbin_id slug>` per riga. L'`ea_resource_id` è il
numero dopo `27-` nell'URL fut.gg (es. `/players/231747-kylian-mbappe/27-50563395/` → `50563395`) ed è lo
stesso ID usato da EasySBC. Futbin usa ID propri e non c'è un modo affidabile per ricavarli dall'ID EA,
per questo servono entrambi.

```
237067 https://www.futbin.com/27/player/21488/pele
243014 760 bryan-mbeumo
```

### Uso

```bash
py price_check.py -i check_players.txt -o price_check.csv
```

Output: `timestamp_utc, ea_id, futbin_id, name, status, futbin, futgg, easysbc, futbin_pc, zero_sources, dropped, consensus, spread_pct`.
- Con 3 prezzi la fonte in `dropped` è quella più lontana dalla mediana. Se le distanze sono pari
  (es. tre prezzi uguali) o i prezzi sono solo 2, nessuna fonte viene scartata.
- `spread_pct` è la differenza percentuale tra i prezzi tenuti.
- `zero_sources`: fonti che rispondono con prezzo 0, cioè nessuna inserzione. Una fonte vuota invece
  non ha dati (es. carta assente dalla lista fut.gg).
- `futbin_pc`: prezzo PC di Futbin, usato solo per riconoscere le carte estinte su console.
- `status`:
  - `ok`: prezzo da tutte e 3 le fonti;
  - `parziale`: prezzo solo da 1–2 fonti (le altre segnano 0 o non hanno dati);
  - `estinta`: nessuna fonte ha prezzo console, almeno una segna 0 e la carta è di mercato
    (per EasySBC `market`, oppure Futbin ha un prezzo PC);
  - `non_scambiabile`: per EasySBC la carta è un premio (obiettivo, SBC...);
  - `dati_mancanti`: nessuna fonte ha dati.

## market_scan.py

Cerca carte da trading su Futbin, su richiesta: liquidità reale (vendite/ora) e margine netto dopo la
tassa EA del 5%.

1. Legge la *Market player list* di Futbin nella fascia di prezzo scelta (60 carte per pagina,
   `/27/market-player-list?ps_price=<min>-<max>`).
2. Per le prime `--top` carte scarica la pagina vendite (`/27/sales/<id>/<slug>?platform=ps`), che
   contiene le ultime ~500 aste concluse, e calcola vendite/ora e distribuzione dei prezzi di vendita.
3. Prezzo d'acquisto = percentile basso delle vendite (`--buy-quantile`), rivendita = percentile alto
   (`--sell-quantile`), arrotondati ai passi di prezzo EA. Profitto = rivendita × 0,95 − acquisto.
4. Ordina per `profit_per_hour_index` (profitto × vendite/ora, con tetto a 60/h) e marca `pass` le carte
   oltre `--min-sales-per-hour` e `--min-roi`.
5. **Trend a 7 giorni**: per le carte che passano scarica la pagina giocatore (una richiesta in più
   ciascuna) e calcola la variazione del prezzo giornaliero. Se la carta è scesa più di
   `--max-drop-7d` (default 10%) viene esclusa, con il motivo nella colonna `note`.
6. **Orari migliori**: con una sola richiesta legge il *Market timing* del Data Hub
   (`/27/market-timing`, curve calcolate da Futbin per fascia di prezzo e tipo di carta). Per ogni
   carta aggiunge l'ora e il giorno più economici (per comprare) e più cari (per vendere), con lo
   scarto % dalla media. Le ore Futbin sono in ora UK e vengono convertite nel fuso del PC.
   Il tipo di carta è `base` (Normal/Rare), `icon-hero` o `special` (TOTW, promo...).

```bash
py market_scan.py --min-price 5000 --max-price 50000 --sort updated --order desc --top 15
```

| Opzione | Default | Note |
|---|---|---|
| `--min-price` / `--max-price` | 1000 / 50000 | fascia di budget |
| `--sort` / `--order` | `trend` / `desc` | `updated desc` trova le carte più scambiate (Futbin aggiorna più spesso quelle liquide); `trend desc` trova soprattutto carte poco scambiate con picchi |
| `--top` | 15 | carte analizzate in dettaglio, una richiesta ciascuna |
| `--buy-quantile` / `--sell-quantile` | 0.2 / 0.5 | più sono distanti, più margine ma acquisti più rari |
| `--min-sales-per-hour` / `--min-roi` | 10 / 2 | filtri per `pass` |
| `--max-drop-7d` | 10 | calo massimo % in 7 giorni |
| `--trend-all` | — | trend 7g anche per le carte scartate |
| `--no-trend` / `--no-timing` | — | saltano trend e orari (meno richieste) |
| `--platform` | `ps` | `ps` = console |

Note:
- Nessuno dei tre siti ha una classifica per volume di scambi: le pagine "popular" e "trending" misurano
  le visite. Il volume si ricava solo dalle vendite per carta su Futbin.
- Sulle carte liquide la forbice tra 20° percentile e mediana è spesso sotto il 5% della tassa: il
  margine sta agli estremi (acquisto a offerta o nei momenti di calo) e ha bisogno di pazienza.
- Gli orari delle vendite sono quelli mostrati da Futbin, senza fuso orario: servono solo per calcolare
  la durata del periodo.

## Budget, riserva e ricerca occasioni (server)

Obiettivo: **pochi scambi con profitto assoluto alto**, senza mai toccare la riserva di crediti.

**Budget** = crediti letti dalla Web App (heartbeat dello userscript) − riserva % − acquisti già in
corso (proposte in attesa, approvate o in esecuzione). Lo mostrano la dashboard (chip *Budget*) e l'APK.
Il server non crea proposte d'acquisto sopra il budget.

Impostazioni (dashboard → *Impostazioni*, oppure APK → *Budget e occasioni* per le prime due):

| Impostazione | Default | Significato |
|---|---|---|
| `reserve_pct` | 20 | % dei crediti da non usare mai |
| `min_trade_profit` | 5000 | profitto netto minimo per scambio (dopo la tassa del 5%) |
| `scan_buy_pct` | 10 | percentile delle vendite Futbin usato come prezzo d'acquisto |
| `scan_sell_pct` | 75 | percentile usato come prezzo di rivendita |
| `scan_max_drop_7d` | 10 | esclude le carte scese più di questa % in 7 giorni |

**Ricerca occasioni** (dashboard → *Occasioni (Futbin)* → *Cerca*, oppure APK → *Cerca occasioni*;
API `POST /api/scan`). Gira in background sul server, circa 25–30 richieste a Futbin (2 minuti):
1. carte tra `min_trade_profit / 10%` e il budget: sotto quel prezzo è irrealistico guadagnare il
   minimo con un solo scambio. Per esempio, con 5.000 di profitto minimo si parte da carte da 50.000;
2. le 20 carte con prezzo aggiornato più di recente (le più scambiate), dalle loro vendite reali:
   prezzo d'acquisto e di rivendita, profitto, vendite/ora e `acq.` (vendite/ora a un prezzo ≤ acquisto,
   cioè quanto spesso si riesce a comprare);
3. per le carte che rendono almeno il minimo: trend a 7 giorni e ID EA (dall'immagine della carta su Futbin);
4. ora e giorno migliori per comprare/vendere (Market timing del Data Hub).

I risultati sono ordinati per **profitto assoluto**. **Segui** mette la carta in watchlist con la regola già
compilata (compra ≤ prezzo d'acquisto, vendi al prezzo di rivendita, profitto minimo = `min_trade_profit`,
max 1 carta). Da lì lavora il flusso normale: lo userscript cerca la carta e propone l'acquisto quando
trova un'inserzione che rispetta regola e budget. Se l'ID EA non è ancora nel database giocatori della
Web App, il registro lo segnala: controlla che sia la versione giusta della carta.

**Ricerche specifiche** (dashboard → *Ricerche specifiche* → *＋ Nuova*; API `/api/searches`). Si possono
salvare più ricerche, generali o mirate, e avviarle una per una, tutte insieme (*Avvia tutte*) o in automatico
ogni N minuti (minimo 30). Partono sempre dalle carte aggiornate più di recente su Futbin (le più scambiate)
e girano una alla volta: le altre restano *in coda*. Filtri:

| Filtro | Dove viene applicato |
|---|---|
| nome giocatore (autocomplete da Futbin `/players/search` mentre digiti; fallback database Web App) | API Futbin `/players/search` (tutte le versioni della carta); opzionale overall/ruolo come filtro ulteriore |
| prezzo min/max, ruolo in campo (principale/alternativo), versione carta, campionato, nazione | URL Futbin (`market-player-list`, 60 carte a pagina) |
| overall min/max, PlayStyle, PlayStyle+, ruoli EA (+/++), piede | URL Futbin (`/27/players`, 30 carte a pagina, stesso ordine "aggiornate di recente") |
| skill, piede debole, statistiche minime (PAC, SHO, PAS, DRI, DEF, PHY) | sul server, dalle righe di `/27/players` (si scorrono fino a 3 pagine in più) |
| profitto minimo, vendite/ora minime, carte da analizzare (max 40) | analisi, al posto delle impostazioni globali |

Campionati, nazioni e versioni vengono letti da Futbin (`/api/searches/options`, in memoria per 12 ore), così
le nuove promo compaiono da sole. **Segui** funziona come nella ricerca generale, con il profitto minimo della
ricerca. La ricerca generale (`/api/scan`) resta com'era. L'APK (scheda Occasioni) crea, modifica, avvia
e mostra i risultati delle stesse ricerche (filtri da `/api/searches/options`).

Note:
- Lo scanner del server è in `server/futbin_scan.py` e usa solo la libreria standard, quindi rientra
  nell'exe. `market_scan.py` resta come strumento a riga di comando.
- `max_coins_per_buy` blocca ancora le proposte sopra quella cifra: alzalo se il budget è più alto.
- Per non chiedere alle carte più del possibile, il prezzo d'acquisto è un percentile basso delle vendite
  reali: le occasioni arrivano di rado, e per questo gli scambi sono pochi.

## Auto compra / auto vendi

Di norma ogni acquisto e ogni messa in vendita aspettano un'approvazione (dashboard, APK, Telegram).
Con l'approvazione automatica la proposta nasce già approvata e lo userscript la esegue subito.

| Livello | Dove | Valori |
|---|---|---|
| Globale | dashboard → scheda *Stato* (o *Impostazioni*); APK → scheda Stato | `auto_buy`, `auto_sell`: sì / no (default no) |
| Singolo giocatore | dashboard → regola del giocatore | *Come impostazione globale* (default), *Sì*, *No* |

- La regola del giocatore vince sul globale: per esempio globale spento e un solo giocatore in auto compra,
  oppure globale acceso e un giocatore che chiede sempre conferma.
- Auto vendi vale per la vendita che segue un acquisto, al prezzo di vendita della regola.
- Budget, riserva, `max_coins_per_buy`, limite di spesa giornaliero, `max_holding` e profitto minimo
  restano controllati prima di creare la proposta.
- Le operazioni automatiche arrivano come avviso (registro, APK, Telegram) senza pulsanti; in watchlist
  i giocatori in automatico hanno il segno ⚡.

### Orario dell'auto

Senza orario l'auto compra/vende da solo a qualsiasi ora. Con un orario agisce da solo solo ±1h dall'ora
consigliata; fuori orario l'operazione arriva come proposta da approvare. L'orario non cambia prezzi e limiti.

- **Futbin**: ora più economica/cara del Market timing Futbin per fascia di prezzo e categoria della carta.
- **Carta**: ora più economica/cara stimata dalle vendite di quella carta (servono almeno 20 vendite).
- Con entrambi basta essere vicini a una delle due ore. Se la carta non ha ancora un'ora consigliata, l'orario non limita.

| Livello | Dove | Valori |
|---|---|---|
| Globale | dashboard e APK → scheda *Stato* | `auto_timing_hub`, `auto_timing_personal` (interruttori) |
| Singolo giocatore | regola del giocatore (dashboard; APK ⋮ → Modifica regole) | *Come impostazione globale* (default), *Nessuno*, *Futbin*, *Carta*, *Futbin o carta* |

In watchlist i giocatori in auto con orario mostrano 🕒 e le finestre (es. `compra 04–06`); ✎ = orario impostato nella regola.

## Prezzi della watchlist: siti prima, Web App come ripiego

Con `site_prices` attivo (default, "Prezzi watchlist da: Siti" nelle impostazioni) il server aggiorna da solo il
prezzo di ogni giocatore in watchlist ogni `price_check_every_min` minuti (`server/site_prices.py`, stessa logica di
`price_check.py`): fut.gg (blob CDN, uno per tutte le carte), EasySBC e Futbin. Con 3 prezzi scarta il più lontano
dalla mediana; il prezzo salvato è la media dei rimasti, arrotondata al passo EA.

Per Futbin serve l'ID Futbin della carta: da una ricerca occasioni, da `Futbin #id` nelle note (vince sempre),
altrimenti il server lo cerca da solo al primo controllo (`futbin_lookup`): ricerca per nome su Futbin, prima le
versioni con la stessa valutazione, al massimo `FUTBIN_LOOKUP_PAGES` (4) pagine giocatore, e tiene la carta il cui ID
EA sulla pagina coincide. L'ID trovato va in `players.futbin_id` e si riusa; la pagina usata per il controllo dà già il
prezzo, quindi nessuna richiesta in più. Se non la trova riprova dopo un giorno (`FUTBIN_LOOKUP_RETRY`). La ricerca
rispetta `FUTBIN_LOCK` (se una ricerca occasioni usa Futbin si salta e si riprova al giro dopo) e la pausa del Fetcher
(3 s tra richieste).

Le ricerche della Web App restano per le occasioni (`snipe_scan_enabled`) e per l'acquisto, che verifica sempre il
prezzo reale dell'inserzione. Lo userscript (dalla 1.2.7) controlla il prezzo con la Web App solo per i giocatori che il
server segnala nel heartbeat (`webapp_check`), cioè quando i siti non bastano:
- nessun prezzo (carta estinta, non scambiabile, siti irraggiungibili);
- una sola fonte;
- fonti più distanti di `site_spread_max_pct` (default 15%).

In watchlist, passando sul prezzo si vedono le fonti; `WA` = prezzo dalla Web App, `⚠` = ripiego attivo.
Con "Prezzi watchlist da: Web App" torna il comportamento precedente (tutto dalle ricerche della Web App).

## Calo dei prezzi, target monitorati e simulazione

**Calo atteso** (`server/market_drift.py`). Di norma i prezzi FUT scendono. Il server parte da un calo di base
(`price_drift_pct_day`, default 2%/giorno) e lo corregge con:
- il calendario della Weekend League (`wl_calendar`): da mercoledì 12:00 a venerdì 18:00 nessun calo (la domanda sale),
  da domenica 18:00 a martedì 12:00 calo doppio (fine WL, molti rivendono);
- il trend della carta: un calo misurato peggiore del previsto vale per intero, un rialzo vale a metà.

Il calo atteso nelle `drift_hold_hours` ore tra acquisto e vendita (default 24) abbassa il prezzo di rivendita della
ricerca occasioni (`sell_target_raw` resta quello delle vendite) e il prezzo di vendita automatico (regola a 0).

**Target monitorati.** Per ogni giocatore in fase acquisto (regola attiva o simulazione), a ogni nuovo prezzo (siti o Web App)
il server confronta vendita e max acquisto con il mercato e il calo atteso:
- se il mercato scende, abbassa la vendita (al massimo 2% sopra il prezzo minimo atteso) e il max acquisto quanto
  serve per tenere il profitto minimo (`auto_retarget`, default sì; con *No* resta solo l'avviso "target da rivedere");
- non li alza mai da solo: un rialzo è spesso temporaneo, la dashboard segnala "prezzo salito";
- notifica solo quando la carta diventa *non conveniente* (profitto minimo irraggiungibile), una volta;
- **stop per prezzo salito** (`rise_stop_pct`, default 10%, 0 = mai): se il mercato sale di questa % rispetto a quando
  i target sono stati fissati, il max acquisto scatterebbe solo con un crollo improvviso, quando la rivendita è a
  rischio. Il server spegne la fase acquisto (regola e simulazione), rifiuta le proposte d'acquisto in attesa e manda
  un avviso ⛔ (registro, APK, Telegram). Si riattiva a mano dalla regola: il prezzo di quel momento diventa il nuovo
  riferimento, quindi non si ferma di nuovo finché non sale di un altro 10%. Anche cambiare i target azzera il riferimento.

Lo stato si vede in watchlist (dashboard e APK) e nel dettaglio del giocatore.

**Simulazione** (per giocatore: regola → *Simulazione*; più giocatori: caselle in watchlist → *🧪 Simulazione sì*,
oppure APK → seleziona → interruttore *Simulazione*; API `PUT /api/rules` con `{"ids": [...], "simulate": 1}`).
Lo userscript cerca le occasioni come per una regola attiva e il server fa gli stessi controlli (prezzo, budget,
profitto, max carte), ma invece di creare la proposta registra l'acquisto simulato e notifica
"🧪 comprerei … e lo metterei in vendita a …". La carta simulata risulta venduta quando il prezzo minimo del mercato
arriva al suo prezzo di vendita: notifica "🧪 venderei … profitto netto …". Con la simulazione attiva non parte mai
un acquisto vero per quel giocatore. Storico in dashboard → *Storico* → *Simulazione* (pulsante *Azzera*) e
nella scheda Storico dell'APK; API `GET/DELETE /api/sim`.

**Notifiche.** Aggiungere un giocatore (dashboard o *Segui*) e aprirne la scheda non genera notifiche: finiscono solo
nel registro. Anche le vendite rilevate nella lista trasferimenti notificano solo per le carte comprate o messe in
vendita dal sistema.

## Scheda giocatore

Per ogni giocatore il server scarica da fut.gg (con l'ID EA della Web App) la carta, le caratteristiche
per gruppo (VEL/TIR/PAS/DRI/DIF/FIS, oppure quelle da portiere) e i playstyle, con i PlayStyle+ evidenziati.
Se fut.gg non risponde usa EasySBC (caratteristiche sì, playstyle no).

**Andamento prezzi** (grafico in scheda), in ordine:
1. punti già salvati dalla Web App (watchlist);
2. grafico/vendite Futbin (serve un `futbin_id` da ricerca occasioni o note `Futbin #…`);
3. storico giornaliero fut.gg via API firmata (`price-access/sign` → `player-prices/<eaId>`),
   oppure le aste completate se lo storico è vuoto.

- Dove si vede: dashboard → clic su un giocatore della watchlist, pulsante 🃏 su proposte e occasioni;
  APK → sezione *Watchlist* nella scheda Stato, pulsante *Scheda* su proposte e occasioni.
- Cache: tabella `cards` in `data/market.db` e immagini in `data/cards/`; la scheda si riscarica dopo 12 ore
  o con *aggiorna*. Viene scaricata subito quando un giocatore entra in watchlist.
- API: `GET /api/card/<ea_id>` (`?refresh=1` per riscaricarla) e `GET /api/card/<ea_id>/image` (PNG).

## Aggiornamenti (come Vespera Control)

Server e app controllano la cartella pubblica Mega (`C:\WORK\ESA\Share\pub\Pubblici`, link in `server/updates.py` e `android/app/src/main/res/values/strings.xml`).

| | File versione (nome storico, da non cambiare: lo cercano le versioni già installate) | Pacchetto | Pubblicazione |
|---|---|---|---|
| Server | `fc27market-server-version.json` | `ATeamFCMarketServer.exe` + `ATeamFCMarketServer.zip` (con hash SHA-256) | `server\publish_share.bat` (versione in `server/updates.py`: `LOCAL_VERSION` / `LOCAL_CODE`) |
| App Android | `fc27market-version.json` | `ATeamFCMarket.apk` | `gradlew assembleRelease` (versione in `android/app/build.gradle.kts`; copia anche in `dist/`) |

- Server: controllo all'avvio e ogni 6 h; se c'è una versione nuova la scarica, ne verifica l'hash, la installa (`.exe` se gira come .exe, sorgenti se gira con Python) e si riavvia da solo con gli stessi argomenti. Se c'è un acquisto/vendita in corso aspetta 2 minuti. I dati in `data/` restano. Pulsante "Aggiorna ora" in dashboard; `--no-auto-update` per avere solo l'avviso.
- Firma APK: dalla 1.6.1 chiave di rilascio dedicata `android/keystore/ateam-fcmarket-release.jks` con password in `android/keystore.properties` (solo in locale, mai pubblicarli; tenerne una copia di sicurezza: senza la stessa chiave le app installate non accettano aggiornamenti). Chi aveva la 1.5/1.6 (chiave di debug) deve disinstallare e reinstallare una volta. Build con JDK 17 (`JAVA_HOME`), non con il Java 25 di Android Studio.
- App: controllo silenzioso all'apertura (max 1 volta ogni 24 h) e pulsante "Controlla aggiornamenti"; scarica l'APK da Mega, verifica che firma e package coincidano e apre l'installer di Android. "Dopo" salta quella versione nei controlli automatici.
- Userscript: viaggia dentro il server (`server/static/`, copiato da `userscript/` a ogni build) ed è servito senza token su `<server>/a-team-fc-market.user.js` (anche al vecchio indirizzo `fc27-market-a-team.user.js`, per chi l'ha installato prima del cambio nome) (link "Installa / aggiorna lo userscript" in dashboard). Installato da quel link, Tampermonkey lo ricontrolla da solo e si aggiorna quando cambia `@version`; il server a sua volta si aggiorna da Mega.
- Kit per l'installazione manuale: `server\publish_share.bat` aggiorna anche `Pubblici\A-Team FC Market` (Server con exe, Caddyfile, .bat e LEGGIMI; Userscript; APK) e `dist\server-remoto`; `gradlew assembleRelease` copia l'APK anche lì.

## Server su una macchina remota (`ATeamFCMarketServer.exe`)

`dist\ATeamFCMarketServer.exe` è il server completo, con dashboard inclusa. Sulla macchina di
destinazione (Windows 64 bit) non serve Python. Per ricompilarlo: `server\build_exe.bat`
(richiede `py -m pip install pyinstaller`).

1. Copia l'exe in una cartella del server, per esempio `C:\ATeamFCMarket\`. Database e token
   vengono creati in `data\`, accanto all'exe.
2. Apri la porta nel firewall di Windows, da un prompt amministratore:
   `netsh advfirewall firewall add rule name="A-Team FC Market" dir=in action=allow protocol=TCP localport=8765`.
   Se c'è un router o un firewall del provider, inoltra la stessa porta.
3. Avvia l'exe in HTTPS, che è fortemente consigliato perché altrimenti il token viaggia in chiaro:
   ```
   ATeamFCMarketServer.exe --port 8765 --public-url https://mioserver.it:8765 --cert fullchain.pem --key privkey.pem
   ```
   - Il certificato deve essere valido, per esempio Let's Encrypt per il tuo dominio.
     Telefono e browser rifiutano i certificati autofirmati.
   - In alternativa metti davanti un reverse proxy con HTTPS (Caddy, nginx) e avvia l'exe con
     `--host 127.0.0.1 --strict`.
4. All'avvio la console mostra **indirizzo** e **token**, che trovi anche in `data\config.json`.
   Inseriscili:
   - **dashboard**: apri l'indirizzo nel browser; il token viene chiesto una volta e resta
     salvato in quel browser;
   - **userscript**: pulsante **Server…** nel pannello della Web App. Alla prima connessione
     Tampermonkey chiede di consentire il dominio: scegli *Always allow domain*;
   - **APK**: indirizzo e token nella schermata principale.

Sicurezza in modalità pubblica (`--public-url` oppure `--strict`):
- il token è obbligatorio per tutte le API, anche da 127.0.0.1;
- un IP viene bloccato per 15 minuti dopo 20 token errati in 10 minuti;
- le richieste oltre 8 MB vengono rifiutate.

Per farlo partire con Windows: Utilità di pianificazione → *Crea attività* → trigger
*All'avvio*, azione = l'exe con i parametri sopra, *Esegui indipendentemente dalla
connessione dell'utente*.

## Design

Grafica dal pacchetto **A-Team FC Market FreshPack** (originale in `design/freshpack/`): navy, blu elettrico
e ciano, argento. Icona e logo vengono dagli SVG puliti del pacchetto; le tavole PNG sono solo riferimento.

File master in `design/`:
- `icon-full.svg`: icona con scritte (= `freshpack/12_App_Icon_Vector.svg`), per usi grandi;
- `icon.svg`: variante "icone piccole" senza scritte (A con corona e pallone), per favicon, launcher, tray, .exe;
- `logo.svg`: logo orizzontale (= `freshpack/11_Logo_Vector.svg`);
- `background.svg`: sfondo 1920×1080 con griglia esagonale e lame di luce;
- `bot-avatar.svg`, `bot-description.html`: foto profilo e immagine descrizione del bot Telegram.

| Ruolo | Colore |
|---|---|
| Sfondo navy | `#0A0F1A` / `#102C48` |
| Blu elettrico (azioni principali) | `#006AFF` |
| Ciano | `#00E5FF` |
| Argento / bianco | `#C0CBD8` / `#FFFFFF` |
| Compra / vendi | verde `#16A34A` / rosso `#EF4444` |

Dove è applicato:
- dashboard: `server/static/index.html` (copie `icon.svg` e `bg.svg` servite dal server, tema chiaro/scuro automatico);
- APK: `res/values/colors.xml`, `themes.xml`, icona adattiva `mipmap-anydpi-v26/ic_launcher.xml`, notifiche `ic_notify.xml`, sfondo `bg_app.xml` + `bg_pattern.xml`;
- userscript: pannello nella Web App con gli stessi colori e l'icona;
- server: icona del .exe (`design/export/icona/icon.ico`) e della tray (`server/static/tray.png`).

Dopo aver modificato i file master: ricopia `icon.svg` e `background.svg` in `server/static/` (`icon.svg`, `bg.svg`)
e lancia `py design\export_png.py` (rigenera `design/export/`, `icon.ico` e `tray.png`).

Icona lucida, banner e sfondi raster (stadio = sfondo app, esagoni = schede popup) vengono ritagliati dalla tavola
`design/freshpack/00_Concept_Board.png` con `py design\export_freshpack.py`: aggiorna icone, `icon.ico`, `tray.png`,
`bg-app.png`, `bg-popup.png`, la foto del bot e le immagini dell'APK in `res/drawable-nodpi`. Lancialo dopo `export_png.py`.
