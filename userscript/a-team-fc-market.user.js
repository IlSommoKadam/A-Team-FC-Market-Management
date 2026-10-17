// ==UserScript==
// @name         A-Team FC Market
// @namespace    fc27-market-a-team
// @version      1.2.9
// @description  Monitoraggio prezzi e compravendita ASSISTITA (approvazione da APK/dashboard) per la Web App di EA SPORTS FC Ultimate Team.
// @match        https://www.ea.com/*ultimate-team/web-app*
// @match        https://www.ea.com/*/ultimate-team/web-app*
// @match        https://signin.ea.com/*
// @match        https://accounts.ea.com/*
// @match        https://www.ea.com/login*
// @match        https://www.ea.com/*/login*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        unsafeWindow
// @connect      127.0.0.1
// @connect      localhost
// @connect      *
// @run-at       document-idle
// ==/UserScript==

/*
 * Lo script NON compra e NON vende mai di sua iniziativa: segnala le occasioni al
 * server locale ed esegue solo le proposte che hai approvato (APK o dashboard).
 * Se EA chiede una verifica (captcha) o limita le ricerche, si mette in pausa.
 */
(function () {
  'use strict';
  const W = unsafeWindow;
  const SERVER = () => GM_getValue('server', 'http://127.0.0.1:8765');
  const TOKEN = () => GM_getValue('token', '');

  // ------------------------------------------------------------------ stato
  let cfg = null;                 // risposta heartbeat: settings + players
  let localEnabled = GM_getValue('localEnabled', false);
  let pausedReason = '';
  let status = 'avvio';
  const searchLog = [];
  let lastSearch = 0;
  const lastCheck = {};           // player_id -> ms ultimo controllo prezzo
  const lastSnipe = {};           // player_id -> ms ultima scansione occasioni
  const itemCache = new Map();    // tradeId -> {item, until}
  const boughtItems = new Map();  // itemId -> item entity
  let holdings = {};
  let sold = [];
  let lastPiles = 0;
  const events = [];
  let serverError = '';            // ultimo errore di collegamento al server (mostrato nel pannello)

  // Timer presi da un iframe vuoto: nella schermata di login della Web App i setTimeout della
  // pagina possono non scattare mai (lo stato restava "avvio" e il login automatico non partiva).
  // Se la Web App toglie l'iframe se ne crea un altro (un timer gia' avviato in un iframe tolto non scatta piu').
  let timerFrame = null;
  const timerWin = () => {
    try {
      if (!timerFrame || !timerFrame.isConnected || !timerFrame.contentWindow) {
        timerFrame = document.createElement('iframe');
        timerFrame.style.display = 'none';
        (document.body || document.documentElement).appendChild(timerFrame);
      }
      const w = timerFrame.contentWindow;
      if (w && typeof w.setTimeout === 'function') return w;
    } catch (e) { /* si usano i timer normali */ }
    return window;
  };
  const setTimeout = (fn, ms) => timerWin().setTimeout(fn, ms);
  const clearTimeout = id => { try { timerWin().clearTimeout(id); } catch (e) { /* ignore */ } };
  const setInterval = (fn, ms) => { const tick = () => { setTimeout(tick, ms); fn(); }; return setTimeout(tick, ms); };
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const now = () => Date.now();

  // ------------------------------------------------------------------ login automatico
  // Credenziali salvate SOLO nell'archivio locale di Tampermonkey (mai inviate al server).
  // Un tentativo ogni N minuti (impostabile, predefinito 30, minimo 10): se la sessione e'
  // occupata (es. Ultimate Team aperto sulla PS5) riprova finche' non entra.
  // L'attesa vale solo tra tentativi falliti: quando la sessione e' attiva i tentativi si azzerano,
  // cosi' se poi cade il login automatico riparte subito.
  // Se EA chiede un codice di verifica lo script si ferma e avvisa: inserisci il codice
  // spuntando "Trust this device" (i tentativi riprendono dopo un login riuscito).
  const LOGIN = {
    enabled: () => GM_getValue('autoLogin', false) && !!GM_getValue('loginEmail', '') && !!GM_getValue('loginPwd', ''),
    everyMs: () => Math.max(10, Number(GM_getValue('loginRetryMin', 30)) || 30) * 60e3,
    lastTry: () => GM_getValue('loginTries', []).slice(-1)[0] || 0,
    nextTry: () => LOGIN.lastTry() + LOGIN.everyMs(),
    canTry: () => !GM_getValue('loginNeedsCode', false) && now() >= LOGIN.nextTry(),
    markTry() {
      const t = now();
      GM_setValue('loginTries', [...GM_getValue('loginTries', []).filter(x => t - x < 86400e3), t]);
    },
  };
  const hhmm = t => new Date(t).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });

  // La Web App EA non sempre reagisce a el.click(): si simula la sequenza completa del mouse.
  function realClick(el) {
    const r = el.getBoundingClientRect();
    // niente "view": nella sandbox di Tampermonkey window non e' una Window vera e il costruttore lancia
    const o = { bubbles: true, cancelable: true, button: 0, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 };
    for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup'])
      el.dispatchEvent(new (t.startsWith('pointer') && window.PointerEvent ? PointerEvent : MouseEvent)(t, o));
    el.click();
  }

  function setInput(el, value) {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    el.focus();
    setter.call(el, value);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.blur();
  }
  // offsetParent e' null anche per gli elementi position:fixed: si guarda se l'elemento occupa spazio
  const visible = el => !!el && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
  const q = sel => [...document.querySelectorAll(sel)].find(visible);
  const clickSubmit = () => {
    const b = q('#logInBtn') || q('#btnLogin') || q('button[type=submit]') || q('a.otkbtn-primary') ||
      [...document.querySelectorAll('button, a, [role=button]')].find(x => visible(x) &&
        /^\s*(next|avanti|continue|continua|sign in|log ?in|accedi)\s*$/i.test(x.textContent));
    if (b) realClick(b);
    return !!b;
  };

  // Riquadro sulla pagina di accesso EA: dice cosa sta facendo lo script e permette di forzare
  // l'inserimento delle credenziali (utile se il login l'hai avviato tu o il tentativo e' scaduto).
  let signinBox = null, signinRunning = false;
  function signinStatus(msg) {
    if (!signinBox) {
      signinBox = document.createElement('div');
      signinBox.style.cssText = 'position:fixed;right:12px;bottom:12px;z-index:2147483647;max-width:280px;color:#eef4fb;background:#0A0F1A;' +
        'border:1px solid rgba(192,203,216,.25);border-top:2px solid #00E5FF;border-radius:10px;padding:8px 10px;font:12px/1.4 "Segoe UI",system-ui,sans-serif;box-shadow:0 8px 24px #000a';
      for (const ev of ['keydown', 'keyup', 'keypress', 'mousedown', 'mouseup', 'pointerdown', 'focusin', 'focusout'])
        signinBox.addEventListener(ev, e => e.stopPropagation());
      signinBox.addEventListener('click', e => {
        if (e.target.dataset.a !== 'fill') return;
        GM_setValue('loginInProgress', now());
        signinPage();
      });
      document.body.appendChild(signinBox);
    }
    const can = LOGIN.enabled();
    signinBox.innerHTML = `<b>A-TEAM <span style="color:#00E5FF">FC MARKET</span></b><div style="margin:4px 0">${msg}</div>` +
      (can ? `<button data-a="fill" style="background:linear-gradient(#00E5FF,#006AFF);color:#fff;border:1px solid #006AFF;border-radius:7px;padding:3px 9px;cursor:pointer;font-weight:600">Inserisci credenziali</button>`
        : '<div style="opacity:.8">Credenziali non salvate: impostale con "Login auto" nel pannello della Web App.</div>');
  }

  async function signinPage() {
    if (signinRunning) return;
    // da solo agisce entro 3 minuti da un login avviato dallo script; altrimenti serve il pulsante del riquadro
    const started = GM_getValue('loginInProgress', 0);
    if (!started || now() - started > 180e3 || !LOGIN.enabled()) {
      signinStatus('Login automatico in attesa.');
      return;
    }
    signinRunning = true;
    try { await signinSteps(started); } finally { signinRunning = false; }
  }

  async function signinSteps(started) {
    signinStatus('🔑 Login automatico in corso…');
    for (let i = 0; i < 60; i++) {
      await sleep(1000);
      // proposta "Set up passkey": la passkey bloccherebbe il login automatico
      if (/passkey/i.test(document.body.innerText.slice(0, 800))) {
        const no = [...document.querySelectorAll('a, button')].find(b => visible(b) && /no,?\s*thanks|no,?\s*grazie|not now|non ora/i.test(b.innerText));
        if (no) { no.click(); await sleep(3000); continue; }
      }
      if (q('#twoFactorCode') || q('#otcForm') || /verify your identity|verifica/i.test(document.body.innerText.slice(0, 500))) {
        const trust = document.querySelector('#trustThisDevice');
        if (trust && !trust.checked) trust.click();
        GM_setValue('loginInProgress', 0);
        GM_setValue('loginNeedsCode', true);
        http('POST', '/api/script/alert', { message: 'Login EA: serve il codice di verifica. Inseriscilo nella Web App spuntando "Trust this device".' }).catch(() => {});
        return;
      }
      if (q('.otkinput-errormsg, .general-error, #online-general-error') && /incorrect|errat|invalid/i.test(document.body.innerText)) {
        GM_setValue('autoLogin', false);
        GM_setValue('loginInProgress', 0);
        http('POST', '/api/script/alert', { message: 'Login EA fallito: credenziali rifiutate. Login automatico disattivato.' }).catch(() => {});
        return;
      }
      const email = q('#email') || q('input[name=email]') || q('input[type=email]') || q('input[autocomplete=username]');
      const pwd = q('#password') || q('input[type=password]');
      if (email && !email.value) { signinStatus('🔑 Inserisco l\'email…'); setInput(email, GM_getValue('loginEmail', '')); }
      if (pwd && GM_getValue('loginSubmitted', 0) < started) {   // la password si invia una sola volta per tentativo
        GM_setValue('loginSubmitted', now());
        signinStatus('🔑 Inserisco la password e accedo…');
        setInput(pwd, GM_getValue('loginPwd', ''));
        const rm = document.querySelector('#rememberMe');
        if (rm && !rm.checked) rm.click();
        await sleep(500);
        if (!clickSubmit()) signinStatus('⚠ Pulsante di accesso non trovato: premilo tu.');
        await sleep(4000);   // eventuale pagina successiva (passkey / codice) gestita dal ciclo
        continue;
      }
      if (email && email.value && !pwd) {   // passo 1: solo email
        signinStatus('🔑 Email inserita, vado avanti…');
        if (!clickSubmit()) signinStatus('⚠ Pulsante "Avanti" non trovato: premilo tu.');
        await sleep(2500);
      }
      if (!email && !pwd && i >= 10) signinStatus('⚠ Campi email/password non trovati su questa pagina.');
    }
    GM_setValue('loginInProgress', 0);
    signinStatus('Tempo scaduto: premi "Inserisci credenziali" per riprovare.');
  }

  // Nella Web App: se non c'e' sessione e compare il pulsante di login, lo preme.
  // Se la sessione non parte (es. Ultimate Team aperto sulla PS5) riprova ogni N minuti,
  // ricaricando la pagina quando il pulsante di login non c'e' piu'.
  let loginInfo = '';
  const findLoginBtn = () => [...document.querySelectorAll('button, a, [role=button]')]
    .find(b => visible(b) && /^\s*(log ?in|accedi|sign in)\s*$/i.test(b.textContent));
  function pressLogin(btn, why) {
    LOGIN.markTry();
    GM_setValue('loginInProgress', now());
    GM_setValue('loginNeedsCode', false);
    addEvent(why);
    realClick(btn);
    loginInfo = 'premuto Login: attendo la pagina di accesso EA';
  }
  // pulsante "Login ora" del pannello: ignora l'attesa tra un tentativo e l'altro
  function loginNow() {
    if (!LOGIN.enabled()) { showLogin = true; addEvent('🔑 Prima salva email e password in "Login auto"'); return; }
    if (EA.ready()) { addEvent('🔑 Sei gia\' collegato'); return; }
    const btn = findLoginBtn();
    if (btn) pressLogin(btn, '🔑 Login forzato…');
    else addEvent('⚠ Pulsante Login della Web App non trovato');
  }
  async function autoLoginWatch() {
    let notReadySince = now();
    for (;;) {
      await sleep(5000);
      try {
        const prev = loginInfo;
        if (EA.ready()) {
          notReadySince = now(); loginInfo = '';
          if (GM_getValue('loginNeedsCode', false)) GM_setValue('loginNeedsCode', false);
          if (GM_getValue('loginTries', []).length) GM_setValue('loginTries', []);   // login riuscito
        } else if (!LOGIN.enabled()) {
          loginInfo = '';
        } else if (GM_getValue('loginNeedsCode', false)) {
          loginInfo = 'serve il codice di verifica EA: inseriscilo nella Web App';
        } else if (now() - notReadySince < 20e3) {
          loginInfo = 'sessione non attiva: login automatico tra pochi secondi';
        } else {
          const btn = findLoginBtn();
          if (!LOGIN.canTry()) {
            loginInfo = `prossimo tentativo di login alle ${hhmm(LOGIN.nextTry())}`;
          } else if (btn) {
            pressLogin(btn, '🔑 Login automatico…');
            notReadySince = now();
          } else if (now() - notReadySince < 60e3 || now() - GM_getValue('loginReloadAt', 0) < LOGIN.everyMs()) {
            loginInfo = 'sessione non attiva: pulsante Login non trovato';
          } else {
            // nessun pulsante e nessuna sessione (es. avviso "connesso su un altro dispositivo"): ricarica
            GM_setValue('loginReloadAt', now());
            addEvent('🔄 Sessione non attiva: ricarico la Web App per ritentare il login');
            await sleep(1500);
            location.reload();
          }
        }
        if (loginInfo !== prev) render();
      } catch (e) { /* la Web App sta ancora caricando: si riprova al giro dopo */ }
    }
  }

  // tutto cio' che non e' la Web App e' una pagina di accesso EA (signin.ea.com, accounts.ea.com, ...)
  if (!/ultimate-team\/web-app/.test(location.pathname)) { signinPage(); return; }

  // ------------------------------------------------------------------ server
  function http(method, path, body, timeout = 35000) {
    return new Promise((resolve, reject) => {
      GM_xmlhttpRequest({
        method, url: SERVER() + path, timeout,
        headers: { 'Content-Type': 'application/json', 'X-Token': TOKEN() },
        data: body ? JSON.stringify(body) : undefined,
        onload: r => {
          if (r.status === 401) { serverError = 'token non valido (pulsante "Server…")'; return reject(new Error(serverError)); }
          if (r.status === 429) { serverError = 'bloccato: troppi token errati'; return reject(new Error(serverError)); }
          if (r.status >= 400) return reject(new Error('errore server ' + r.status));
          serverError = '';
          try { resolve(JSON.parse(r.responseText)); } catch (e) { reject(e); }
        },
        onerror: () => { serverError = 'server non raggiungibile: ' + SERVER(); reject(new Error(serverError)); }, ontimeout: () => reject(new Error('timeout')),
      });
    });
  }
  const serverLog = msg => http('POST', '/api/script/log', { message: msg }).catch(() => {});

  // ------------------------------------------------------------------ prezzi FUT
  const step = p => p < 1000 ? 50 : p < 10000 ? 100 : p < 50000 ? 250 : p < 100000 ? 500 : 1000;
  const roundPrice = p => Math.max(150, Math.floor(p / step(p)) * step(p));
  const stepDown = p => roundPrice(p - 1);
  const stepUp = p => { const r = roundPrice(p); return r + step(r); };

  // ------------------------------------------------------------------ adattatore Web App EA
  // Tutti gli accessi alle API interne della Web App passano da qui: se EA cambia
  // i nomi in un aggiornamento, si corregge solo questa sezione.
  const EA = {
    ready() {
      // durante il caricamento getUser() puo' lanciare: non deve fermare i cicli dello script
      try {
        return !!(W.services && W.services.Item && W.services.User && W.UTSearchCriteriaDTO &&
          W.services.User.getUser && W.services.User.getUser());
      } catch (e) { return false; }
    },
    observe(observable) {
      return new Promise(resolve => {
        const t = setTimeout(() => resolve({ success: false, status: -1, timeout: true }), 20000);
        observable.observe(this, (sender, response) => {
          clearTimeout(t);
          try { sender.unobserve && sender.unobserve(this); } catch (e) { /* ignore */ }
          resolve(response);
        });
      });
    },
    coins() {
      try { return W.services.User.getUser().coins.amount; } catch (e) { return null; }
    },
    auction(item) { return item.getAuctionData ? item.getAuctionData() : item._auction; },
    criteria(defId, maxBuy) {
      const c = new W.UTSearchCriteriaDTO();
      c.type = (W.SearchType && W.SearchType.PLAYER) || 'player';
      c.defId = [defId];          // carta esatta (non tutte le versioni del giocatore)
      c.maxBuy = maxBuy || 0;
      return c;
    },
    async search(defId, maxBuy) {
      if (W.services.Item.clearTransferMarketCache) W.services.Item.clearTransferMarketCache();
      const r = await EA.observe(W.services.Item.searchTransferMarket(EA.criteria(defId, maxBuy), 1));
      if (!r.success) return { ok: false, status: r.status };
      const items = ((r.data && r.data.items) || []).filter(it => {
        const a = EA.auction(it);
        return a && a.buyNowPrice > 0 && (!a.tradeState || a.tradeState === 'active') && !a.tradeOwner &&
          it.definitionId === defId;
      });
      for (const it of items) {
        const a = EA.auction(it);
        itemCache.set(String(a.tradeId), { item: it, until: now() + (a.expires || 60) * 1000 });
      }
      return { ok: true, items, raw: (r.data && r.data.items || []).length };
    },
    async bid(item, price) {
      const r = await EA.observe(W.services.Item.bid(item, price));
      return { ok: !!r.success, status: r.status };
    },
    async list(item, start, bin, duration) {
      let r = await EA.observe(W.services.Item.list(item, start, bin, duration));
      if (!r.success && W.services.Item.move && W.ItemPile) {
        await EA.observe(W.services.Item.move(item, W.ItemPile.TRANSFER));
        r = await EA.observe(W.services.Item.list(item, start, bin, duration));
      }
      return { ok: !!r.success, status: r.status };
    },
    async pile(kind) {
      const fn = kind === 'transfer' ? W.services.Item.requestTransferItems : W.services.Item.requestUnassignedItems;
      if (!fn) return [];
      const r = await EA.observe(fn.call(W.services.Item));
      return r.success ? ((r.data && r.data.items) || []) : [];
    },
  };

  // Codici errore della Web App che richiedono l'intervento dell'utente.
  const BLOCKING = { 458: 'verifica (captcha) richiesta', 459: 'verifica richiesta', 429: 'troppe richieste',
    512: 'limite temporaneo EA', 521: 'limite temporaneo EA', 401: 'sessione scaduta', 403: 'accesso negato' };

  function pause(reason) {
    if (pausedReason) return;
    pausedReason = reason;
    addEvent('⏸ In pausa: ' + reason);
    http('POST', '/api/script/alert', { message: `Web App in pausa: ${reason}. Risolvi nella Web App e premi "Riprendi".` }).catch(() => {});
    render();
  }

  // Un 401 spesso e' momentaneo (la Web App rinnova la sessione da sola): finche' la pausa e' per
  // sessione scaduta si prova ogni minuto una chiamata leggera (non e' una ricerca). Se risponde,
  // si riprende da soli; se fallisce ancora e c'e' il login automatico, si ricarica la pagina
  // (al massimo una volta ogni N minuti) e poi ci pensa autoLoginWatch.
  async function sessionRecoverLoop() {
    let fails = 0;
    for (;;) {
      await sleep(60000);
      if (!/sessione scaduta/.test(pausedReason)) { fails = 0; continue; }
      try {
        if (!EA.ready()) continue;   // senza sessione decide autoLoginWatch
        const r = await withEA(() => EA.observe(W.services.Item.requestUnassignedItems()));
        if (r && r.success) {
          pausedReason = ''; fails = 0;
          addEvent('▶ Sessione di nuovo attiva: ripreso da solo');
          continue;
        }
        fails++;
        if (fails >= 3 && LOGIN.enabled() && now() - GM_getValue('loginReloadAt', 0) >= LOGIN.everyMs()) {
          GM_setValue('loginReloadAt', now());
          addEvent('🔄 Sessione ancora scaduta: ricarico la Web App');
          await sleep(1500);
          location.reload();
        }
      } catch (e) { /* si riprova al giro dopo */ }
    }
  }
  function checkBlocking(res) {
    if (res && !res.ok && BLOCKING[res.status]) { pause(`${BLOCKING[res.status]} (${res.status})`); return true; }
    return false;
  }

  // ------------------------------------------------------------------ mutex chiamate EA
  let chain = Promise.resolve();
  function withEA(fn) {
    const run = chain.then(fn, fn);
    chain = run.catch(() => {});
    return run;
  }

  // ------------------------------------------------------------------ limiti ricerche
  async function throttle() {
    for (;;) {
      if (!canMonitor()) return false;
      const s = cfg.settings, t = now();
      while (searchLog.length && t - searchLog[0] > 3600e3) searchLog.shift();
      if (searchLog.length >= s.max_searches_per_hour) { status = 'limite ricerche orarie raggiunto'; render(); await sleep(30000); continue; }
      const wait = lastSearch + s.search_delay_sec * 1000 - t;
      if (wait > 0) { await sleep(Math.min(wait, 2000)); continue; }
      lastSearch = now(); searchLog.push(lastSearch);
      return true;
    }
  }
  const canMonitor = () => cfg && cfg.settings.monitor_enabled && localEnabled && !pausedReason && EA.ready();

  async function search(defId, maxBuy) {
    if (!(await throttle())) return null;
    const res = await withEA(() => EA.search(defId, maxBuy));
    if (checkBlocking(res)) return null;
    return res.ok ? res : null;
  }

  // ------------------------------------------------------------------ monitoraggio
  // Prezzo minimo BIN: ricerca con maxBuy decrescente finche' i risultati non
  // stanno in una pagina (cosi' il minimo visto e' il minimo reale).
  async function priceCheck(p) {
    const PAGE = 20;
    let max = p.last_price ? stepUp(p.last_price) : 0;
    let best = null, listings = 0;
    for (let i = 0; i < 6; i++) {
      const r = await search(p.id, max);
      if (!r) return null;
      if (!r.items.length) {
        if (best != null) break;                       // nulla sotto best: best e' il minimo
        if (!max) { status = `${p.name}: nessuna inserzione`; return null; }
        max = roundPrice(max * 1.25 + step(max));      // prezzo salito: allarga
        continue;
      }
      const m = Math.min(...r.items.map(it => EA.auction(it).buyNowPrice));
      best = best == null ? m : Math.min(best, m);
      listings = Math.max(listings, r.items.filter(it => EA.auction(it).buyNowPrice <= best).length);
      if (r.raw < PAGE || best <= 150) break;           // pagina non piena: minimo certo
      max = stepDown(best);
    }
    if (best == null) return null;
    await http('POST', '/api/script/price', { player_id: p.id, price: best, listings });
    p.last_price = best;
    addEvent(`📈 ${p.name}: ${best.toLocaleString('it-IT')}`);
    return best;
  }

  async function snipeScan(p) {
    const r = await search(p.id, p.rule.max_buy);
    if (!r || !r.items.length) return;
    const cheapest = r.items.map(it => ({ it, a: EA.auction(it) })).sort((x, y) => x.a.buyNowPrice - y.a.buyNowPrice)[0];
    const res = await http('POST', '/api/script/opportunity', {
      player_id: p.id, trade_id: String(cheapest.a.tradeId), bin: cheapest.a.buyNowPrice,
      expires_in: cheapest.a.expires, listings: r.items.length,
    });
    if (res.created) addEvent(`🔔 ${p.name} a ${cheapest.a.buyNowPrice.toLocaleString('it-IT')}: inviata per approvazione`);
    else if (res.simulated) addEvent(`🧪 ${p.name} a ${cheapest.a.buyNowPrice.toLocaleString('it-IT')}: acquisto simulato`);
  }

  async function monitorLoop() {
    let idx = 0;
    for (;;) {
      await sleep(500);
      if (!canMonitor()) {
        const st = !EA.ready() ? 'Web App non pronta' : pausedReason ? 'in pausa' : !localEnabled ? 'disattivato su questa scheda' : 'monitoraggio spento dal server';
        if (st !== status) { status = st; render(); }
        continue;
      }
      const players = cfg.players;
      if (!players.length) { status = 'watchlist vuota'; continue; }
      const p = players[idx++ % players.length];
      const s = cfg.settings;
      try {
        // il prezzo lo prende il server dai siti (Futbin, fut.gg, EasySBC): qui solo se chiede il ripiego
        const webappCheck = p.webapp_check !== false;
        if (webappCheck && (!lastCheck[p.id] || now() - lastCheck[p.id] >= s.price_check_every_min * 60e3)) {
          status = `controllo prezzo ${p.name}`; render();
          lastCheck[p.id] = now();
          await priceCheck(p);
        }
        // fase acquisto: regola attiva oppure simulazione (il server non compra, avvisa soltanto).
        // Si cerca solo quando i siti sono al max acquisto o sotto (buy_signal dal server)
        if (s.snipe_scan_enabled && p.buy_signal !== false && (p.rule.enabled || p.rule.simulate) && p.rule.max_buy > 0 && now() - (lastSnipe[p.id] || 0) >= 20e3) {
          status = `cerco occasioni ${p.name}`; render();
          lastSnipe[p.id] = now();
          await snipeScan(p);
        }
        status = 'in ascolto';
      } catch (e) {
        addEvent('⚠ ' + e.message);
        await sleep(5000);
      }
      render();
    }
  }

  // ------------------------------------------------------------------ esecuzione comandi approvati
  async function findItemForSell(itemId) {
    if (boughtItems.has(itemId)) return boughtItems.get(itemId);
    for (const kind of ['unassigned', 'transfer']) {
      const items = await withEA(() => EA.pile(kind));
      const it = items.find(x => String(x.id) === itemId);
      if (it) return it;
    }
    return null;
  }

  async function execute(cmd) {
    const done = (ok, message, extra = {}) => {
      addEvent(`${ok ? '✅' : '❌'} #${cmd.id} ${cmd.kind} ${cmd.name || ''}: ${message}`);
      return http('POST', '/api/script/result', { proposal_id: cmd.id, ok, message, ...extra });
    };
    if (pausedReason) return done(false, 'Web App in pausa: ' + pausedReason);
    if (!EA.ready()) return done(false, 'Web App non pronta');

    if (cmd.kind === 'buy') {
      let cached = itemCache.get(String(cmd.trade_id));
      if (!cached) {
        // l'oggetto non e' in memoria (es. pagina ricaricata): una ricerca mirata
        const r = await withEA(() => EA.search(cmd.player_id, cmd.price));
        if (checkBlocking(r)) return done(false, 'bloccato da EA');
        cached = itemCache.get(String(cmd.trade_id));
      }
      if (!cached) return done(false, 'inserzione non piu\' disponibile');
      const a = EA.auction(cached.item);
      if (a.buyNowPrice !== cmd.price) return done(false, `prezzo cambiato (${a.buyNowPrice})`);
      const coins = EA.coins();
      if (coins != null && coins < cmd.price) return done(false, 'crediti insufficienti');
      const r = await withEA(() => EA.bid(cached.item, cmd.price));
      if (checkBlocking(r)) return done(false, 'bloccato da EA');
      if (!r.ok) return done(false, r.status === 461 || r.status === 478 ? 'comprato da qualcun altro' : `errore EA ${r.status}`);
      const itemId = String(cached.item.id);
      boughtItems.set(itemId, cached.item);
      itemCache.delete(String(cmd.trade_id));
      lastPiles = 0;
      return done(true, `comprato a ${cmd.price}`, { item_id: itemId });
    }

    if (cmd.kind === 'sell') {
      const it = await findItemForSell(String(cmd.item_id));
      if (!it) return done(false, 'carta non trovata tra non assegnati / lista trasferimenti');
      let bin = roundPrice(cmd.sell_price);
      // prezzo reale: se nella Web App c'e' gia' chi vende sotto, la nostra inserzione non partirebbe.
      // Stop loss: si esce comunque, un gradino sotto l'inserzione piu' bassa
      const chk = await withEA(() => EA.search(cmd.player_id, cmd.stop_loss ? bin : stepDown(bin)));
      searchLog.push(now());
      if (checkBlocking(chk)) return done(false, 'bloccato da EA');
      if (chk.ok && chk.items.length) {
        const low = Math.min(...chk.items.map(x => EA.auction(x).buyNowPrice));
        if (!cmd.stop_loss) return done(false, `nella Web App c'e' a ${low}, sotto la vendita ${bin}: si riprova al prossimo segnale`);
        bin = Math.min(bin, stepDown(low));
      }
      const start = stepDown(bin);
      const dur = (cmd.rule && cmd.rule.list_duration) || 3600;
      const r = await withEA(() => EA.list(it, start, bin, dur));
      if (checkBlocking(r)) return done(false, 'bloccato da EA');
      if (!r.ok) return done(false, `errore EA ${r.status}`);
      boughtItems.delete(String(cmd.item_id));
      lastPiles = 0;
      return done(true, `in vendita a ${bin}${cmd.stop_loss ? ' (stop loss)' : ''}`, { item_id: String(cmd.item_id), sell_price: bin });
    }
    return done(false, 'comando sconosciuto');
  }

  async function commandLoop() {
    for (;;) {
      try {
        const r = await http('GET', '/api/script/commands?wait=20', null, 30000);
        for (const c of r.commands || []) {
          try { await execute(c); } catch (e) {
            await http('POST', '/api/script/result', { proposal_id: c.id, ok: false, message: e.message }).catch(() => {});
          }
        }
      } catch (e) { await sleep(5000); }
    }
  }

  // ------------------------------------------------------------------ heartbeat + piles
  async function refreshPiles() {
    if (!EA.ready() || pausedReason || now() - lastPiles < 180e3) return;
    lastPiles = now();
    const watched = new Set((cfg && cfg.players || []).map(p => p.id));
    const h = {}; const s = [];
    for (const kind of ['transfer', 'unassigned']) {
      const items = await withEA(() => EA.pile(kind));
      for (const it of items) {
        if (!watched.has(it.definitionId)) continue;
        const a = EA.auction(it);
        if (kind === 'transfer' && a && a.tradeState === 'closed') {
          s.push({ item_id: String(it.id), player_id: it.definitionId, price: a.currentBid || a.buyNowPrice });
          continue;
        }
        h[it.definitionId] = (h[it.definitionId] || 0) + 1;
      }
    }
    holdings = h; sold = s;
  }

  async function heartbeatLoop() {
    let dbSent = false;
    for (;;) {
      try {
        if (cfg && cfg.settings.monitor_enabled && localEnabled) await refreshPiles();
        cfg = await http('POST', '/api/script/heartbeat', {
          coins: EA.ready() ? EA.coins() : null,
          searches_hour: searchLog.filter(t => now() - t < 3600e3).length,
          status, paused_reason: pausedReason, holdings, sold,
          script_version: typeof GM_info !== 'undefined' ? GM_info.script.version : '',
        });
        sold = [];
        if (cfg.need_playerdb && !dbSent && EA.ready()) dbSent = await uploadPlayerDb();
        serverOk = true;
      } catch (e) { serverOk = false; }
      render();
      await sleep(15000);
    }
  }

  // Il database giocatori della Web App (gia' in memoria) serve alla dashboard per cercare per nome.
  // Contiene le carte base: le versioni speciali hanno un definitionId diverso.
  async function uploadPlayerDb() {
    try {
      const repo = W.repositories && W.repositories.Item;
      if (!repo || !repo.getStaticData) return false;
      const list = [...repo.getStaticData()]
        .map(p => ({ id: p.id, name: p.commonName || [p.firstName, p.lastName].filter(Boolean).join(' '), rating: p.rating }));
      if (!list.length) return false;
      await http('POST', '/api/script/playerdb', { players: list });
      addEvent(`📚 Database giocatori inviato (${list.length})`);
      return true;
    } catch (e) { return false; }
  }

  // ------------------------------------------------------------------ pannello
  let serverOk = false, panel, showLogin = false;
  function addEvent(t) {
    events.unshift(`${new Date().toLocaleTimeString('it-IT')} ${t}`);
    events.length = Math.min(events.length, 8);
    render();
  }
  // icona A-Team FC Market del FreshPack (design/export/icona/icon-48.png, incorporata)
  const LOGO = '<img width="26" height="26" style="flex:none;display:block" alt="" src="data:image/png;base64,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">';
  // sfondo esagonale delle schede popup (FreshPack, server/static/bg-popup.png ridotto e incorporato)
  const PANEL_BG = 'data:image/jpeg;base64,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';
  function buildPanel() {
    panel = document.createElement('div');
    // stessi colori della dashboard (design FreshPack: navy, blu, ciano, argento)
    panel.style.cssText = 'position:fixed;right:12px;bottom:12px;z-index:99999;width:300px;color:#eef4fb;' +
      'background:linear-gradient(rgba(10,15,26,.55),rgba(10,15,26,.7)),url(' + PANEL_BG + ') center/cover,#0A0F1A;font:12px/1.45 "Segoe UI",system-ui,sans-serif;' +
      'border:1px solid rgba(192,203,216,.25);border-top:2px solid #00E5FF;border-radius:12px;padding:10px 12px;box-shadow:0 10px 30px #000a';
    document.body.appendChild(panel);
    // i tasti digitati nel pannello non devono arrivare alle scorciatoie della Web App
    // (anche clic e focus: la Web App non deve riprendersi il focus mentre si scrive nel modulo login)
    for (const ev of ['keydown', 'keyup', 'keypress', 'mousedown', 'mouseup', 'pointerdown', 'focusin', 'focusout'])
      panel.addEventListener(ev, e => e.stopPropagation());
    panel.addEventListener('click', e => {
      const a = e.target.dataset.a;
      if (!a) return;   // clic su campi o testo: ridisegnare toglierebbe il focus al campo
      if (a === 'toggle') { localEnabled = !localEnabled; GM_setValue('localEnabled', localEnabled); }
      if (a === 'resume') { pausedReason = ''; addEvent('▶ Ripreso'); }
      if (a === 'min') { GM_setValue('min', !GM_getValue('min', false)); }
      if (a === 'login') { showLogin = !showLogin; }
      if (a === 'loginNow') loginNow();
      if (a === 'saveLogin') {
        const em = panel.querySelector('#mat-email').value.trim();
        const pw = panel.querySelector('#mat-pwd').value;
        if (em) GM_setValue('loginEmail', em);
        if (pw) GM_setValue('loginPwd', pw);
        GM_setValue('autoLogin', panel.querySelector('#mat-auto').checked);
        GM_setValue('loginRetryMin', Math.max(10, parseInt(panel.querySelector('#mat-retry').value, 10) || 30));
        GM_setValue('loginNeedsCode', false);
        showLogin = false;
        addEvent('🔑 Impostazioni login salvate');
      }
      if (a === 'clearLogin') {
        GM_setValue('loginEmail', ''); GM_setValue('loginPwd', ''); GM_setValue('autoLogin', false);
        showLogin = false;
        addEvent('🔑 Credenziali cancellate');
      }
      if (a === 'cfg') {
        const s = prompt('Indirizzo server (es. https://mioserver.it:8765)', SERVER()); if (s) GM_setValue('server', s.replace(/\/$/, ''));
        const t = prompt('Token del server: lascia vuoto se il server e\' su questo PC. Da un altro PC: icona del server vicino all\'orologio > Copia token', TOKEN()); if (t != null) GM_setValue('token', t);
      }
      render(true);
    });
  }
  function render(force) {
    if (!panel || (showLogin && !force)) return;   // non cancellare il modulo login mentre lo compili
    const min = GM_getValue('min', false);
    const sph = searchLog.filter(t => now() - t < 3600e3).length;
    const srvOn = cfg && cfg.settings.monitor_enabled;
    const inp = 'display:block;width:100%;box-sizing:border-box;margin:3px 0;background:rgba(0,0,0,.3);color:#eef4fb;border:1px solid rgba(255,255,255,.12);border-radius:7px;padding:5px 7px';
    const btn = 'background:rgba(255,255,255,.07);color:#eef4fb;border:1px solid rgba(255,255,255,.14);border-radius:7px;padding:3px 9px;cursor:pointer;margin:0 4px 4px 0';
    const pri = btn + ';background:linear-gradient(#00E5FF,#006AFF);color:#fff;border-color:#006AFF;font-weight:600';
    // se il modulo login e' aperto, ridisegnando si tengono testo scritto e posizione del cursore
    const kept = {}, act = document.activeElement;
    if (showLogin) for (const id of ['mat-email', 'mat-pwd', 'mat-auto', 'mat-retry']) {
      const el = panel.querySelector('#' + id); if (el) kept[id] = el.type === 'checkbox' ? el.checked : el.value;
    }
    const focusId = act && panel.contains(act) && act.id, sel = focusId && [act.selectionStart, act.selectionEnd];
    paint(min, sph, srvOn, inp, btn, pri);
    if (showLogin) for (const [id, v] of Object.entries(kept)) {
      const el = panel.querySelector('#' + id); if (el) el[el.type === 'checkbox' ? 'checked' : 'value'] = v;
    }
    const f = focusId && panel.querySelector('#' + focusId);
    if (f) { f.focus(); try { if (sel[0] != null) f.setSelectionRange(sel[0], sel[1]); } catch (e) { } }
  }
  function paint(min, sph, srvOn, inp, btn, pri) {
    panel.innerHTML = `<div style="display:flex;align-items:center;gap:8px">${LOGO}
        <b style="flex:1;white-space:nowrap;font:700 13px/1 Bahnschrift,'Arial Narrow',sans-serif;letter-spacing:.04em">A-TEAM <span style="color:#00E5FF">FC MARKET</span></b>
        <span title="${serverError || SERVER()}" style="color:${serverOk ? '#34d399' : '#f87171'}">● server</span>
        <button data-a="min" style="${btn}">${min ? '▴' : '▾'}</button></div>` +
      (min ? '' : `
      <div style="margin:6px 0">Stato: <b>${status}</b>
        <span style="float:right;opacity:.6">v${typeof GM_info !== 'undefined' ? GM_info.script.version : '?'}</span></div>
      ${serverError ? `<div style="color:#f87171;margin-bottom:6px">⚠ ${serverError.replace(/</g, '&lt;')}</div>` : ''}
      ${pausedReason ? `<div style="color:#fbbf24;margin-bottom:6px">⏸ ${pausedReason}</div>` : ''}
      ${loginInfo ? `<div style="color:#fbbf24;margin-bottom:6px">🔑 ${loginInfo}</div>` : ''}
      ${cfg && cfg.script && cfg.script.outdated ? `<div style="color:#fbbf24;margin-bottom:6px">⬆ Script ${cfg.script.bundled} disponibile:
        <a href="${SERVER()}${cfg.script.url}" target="_blank" style="color:#00E5FF">aggiorna</a></div>` : ''}
      <div>Ricerche ultima ora: ${sph}${cfg ? ' / ' + cfg.settings.max_searches_per_hour : ''} · Watchlist: ${cfg ? cfg.players.length : '–'}</div>
      <div>Monitor server: ${srvOn ? '<span style="color:#34d399">ON</span>' : '<span style="color:#f87171">OFF</span>'} ·
        questa scheda: ${localEnabled ? '<span style="color:#34d399">ON</span>' : '<span style="color:#f87171">OFF</span>'}</div>
      <div style="margin:8px 0">
        <button data-a="toggle" style="${localEnabled ? btn : pri}">${localEnabled ? 'Disattiva' : 'Attiva'} qui</button>
        ${pausedReason ? `<button data-a="resume" style="${btn}">Riprendi</button>` : ''}
        <button data-a="cfg" style="${btn}">Server…</button>
        <button data-a="login" style="${btn}">Login auto${LOGIN.enabled() ? ' ✓' : ''}</button>
        ${!EA.ready() ? `<button data-a="loginNow" style="${pri}">Login ora</button>` : ''}</div>
      ${showLogin ? `<div style="border:1px solid #3a404b;border-radius:8px;padding:8px;margin-bottom:8px">
        <div style="margin-bottom:4px;opacity:.8">Salvate solo in questo browser (Tampermonkey). Se il login non riesce (es. PS5 accesa) riprova da solo.</div>
        <input id="mat-email" type="email" placeholder="Email EA" value="${GM_getValue('loginEmail', '').replace(/"/g, '&quot;')}" style="${inp}">
        <input id="mat-pwd" type="password" placeholder="${GM_getValue('loginPwd', '') ? 'Password salvata (lascia vuoto per non cambiarla)' : 'Password EA'}" style="${inp}">
        <label style="display:block;margin:4px 0"><input id="mat-auto" type="checkbox" ${GM_getValue('autoLogin', false) ? 'checked' : ''}> Login automatico attivo</label>
        <label style="display:block;margin:4px 0">Riprova ogni <input id="mat-retry" type="number" min="10" step="5" value="${LOGIN.everyMs() / 60e3}" style="${inp};display:inline-block;width:64px"> minuti</label>
        <button data-a="saveLogin" style="${btn}">Salva</button><button data-a="clearLogin" style="${btn}">Cancella credenziali</button></div>` : ''}
      <div style="opacity:.8;max-height:130px;overflow:auto">${events.map(e => `<div>${e.replace(/</g, '&lt;')}</div>`).join('')}</div>`);
  }

  // ------------------------------------------------------------------ avvio
  buildPanel();
  render();
  heartbeatLoop();
  commandLoop();
  monitorLoop();
  autoLoginWatch();
  sessionRecoverLoop();
  setInterval(() => { for (const [k, v] of itemCache) if (v.until < now()) itemCache.delete(k); }, 30000);
})();
