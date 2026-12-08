"""Notifiche Telegram: proposte con pulsanti Compra/Vendi/Ignora, avvisi e link per aprire l'APK.

Il bot lo crea l'utente con @BotFather; il token sta solo in data/config.json (mai pubblicato).
Collegamento: la dashboard mostra un link t.me/<bot>?start=<codice>; chi preme Avvia con quel
codice diventa l'unica chat autorizzata. Messaggi e pulsanti da altre chat vengono ignorati.

Solo libreria standard. Il server chiama: configure(), start(), notify_proposal(), notify_alert(),
flush(), proposal_changed(). Le decisioni passano da DECIDE(prop_id, action) impostata dal server.
"""
import json
import queue
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.telegram.org/bot{token}/{method}"
APP_PACKAGE = "it.ateam.fcmarket"

# impostati dal server
DECIDE = None          # (prop_id, action) -> (ok: bool, messaggio: str)
STATUS_TEXT = None     # () -> str, risposta a /stato
GET_PROPOSAL = None    # (prop_id) -> dict | None
LINK_BASE = ""         # indirizzo del server raggiungibile dal telefono, per il pulsante "Apri app"
SAVE_CONFIG = None     # (dict) -> None, salva token/chat in data/config.json
AVATAR_PATH = ""       # foto profilo del bot (JPG), applicata da sola al primo collegamento

# profilo del bot (come in design/export/bot/LEGGIMI-bot.txt). Alza BRAND_REV per riapplicarlo
BRAND_REV = 2   # 2: foto profilo con l'icona lucida del FreshPack
BOT_DESCRIPTION = ("Ti avviso quando c'è un'occasione su FC27 e aspetto il tuo ok: Compra, Vendi o Ignora "
                   "con un tap. Prezzi, budget e acquisti li gestisce il tuo server A-Team FC Market. "
                   "Per collegarti apri il link nella sezione \"Notifiche Telegram\" della dashboard.")
BOT_SHORT = "Proposte di compravendita FC27 dal tuo server A-Team FC Market: approvi con un tap."
BOT_COMMANDS = [{"command": "start", "description": "Collega questa chat al server"},
                {"command": "stato", "description": "Stato del server, crediti e proposte"}]

_lock = threading.Lock()
_cfg = {"token": "", "chat_id": None, "branded": ""}
_bot = {"username": "", "error": "", "ok": False, "id": 0}
_pair_code = secrets.token_hex(4)
_out = queue.Queue()
_messages = {}         # prop_id -> message_id del messaggio con i pulsanti
_started = False

STATUS_LABEL = {"approved": "✅ Approvata", "executing": "⏳ In esecuzione", "done": "✅ Eseguita",
                "rejected": "✖️ Ignorata", "expired": "⌛ Scaduta", "failed": "❌ Fallita"}


# --------------------------------------------------------------------------- configurazione
def configure(token, chat_id, branded=""):
    with _lock:
        _cfg["token"] = (token or "").strip()
        _cfg["chat_id"] = chat_id
        _cfg["branded"] = branded or ""
        _bot.update(username="", error="", ok=False)


def set_token(token):
    """Nuovo token dalla dashboard: azzera la chat collegata (bot diverso = chat diversa)."""
    token = (token or "").strip()
    with _lock:
        changed = token != _cfg["token"]
        _cfg["token"] = token
        if changed:
            _cfg["chat_id"] = None
            _bot.update(username="", error="", ok=False)
    _save()
    _check_bot()


def unlink():
    global _pair_code
    with _lock:
        _cfg["chat_id"] = None
        _pair_code = secrets.token_hex(4)
    _save()


def snapshot():
    """Stato per la dashboard (senza il token)."""
    with _lock:
        tok = _cfg["token"]
        user = _bot["username"]
        return {
            "configured": bool(tok),
            "token_hint": (tok[:6] + "…" + tok[-4:]) if len(tok) > 12 else "",
            "bot": user,
            "ok": _bot["ok"],
            "error": _bot["error"],
            "linked": _cfg["chat_id"] is not None,
            "link": f"https://t.me/{user}?start={_pair_code}" if user and _cfg["chat_id"] is None else "",
        }


def _save():
    if SAVE_CONFIG:
        with _lock:
            SAVE_CONFIG({"telegram_token": _cfg["token"], "telegram_chat_id": _cfg["chat_id"],
                         "telegram_branded": _cfg["branded"]})


# --------------------------------------------------------------------------- API Telegram
def _call(method, params=None, timeout=15):
    tok = _cfg["token"]
    if not tok:
        raise RuntimeError("token bot non impostato")
    data = json.dumps(params or {}).encode()
    req = urllib.request.Request(API.format(token=tok, method=method), data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            res = json.loads(e.read().decode())
        except ValueError:
            raise RuntimeError(f"HTTP {e.code}") from None
    if not res.get("ok"):
        raise RuntimeError(res.get("description") or "errore Telegram")
    return res.get("result")


def _check_bot():
    if not _cfg["token"]:
        return
    try:
        me = _call("getMe")
        with _lock:
            _bot.update(username=me.get("username", ""), id=me.get("id", 0), ok=True, error="")
    except Exception as e:  # token errato o niente internet
        with _lock:
            _bot.update(ok=False, error=str(e))
        return
    _apply_branding()


def _upload_photo(path):
    """setMyProfilePhoto vuole il JPG caricato come file nuovo (multipart), non un file_id."""
    boundary = "----fcmarket" + secrets.token_hex(8)
    with open(path, "rb") as f:
        img = f.read()
    photo = json.dumps({"type": "static", "photo": "attach://avatar"})
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="photo"\r\n\r\n{photo}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="avatar"; filename="avatar.jpg"\r\n'
            'Content-Type: image/jpeg\r\n\r\n')
    body = head.encode() + img + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(API.format(token=_cfg["token"], method="setMyProfilePhoto"), data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        res = json.loads(e.read().decode() or "{}")
    if not res.get("ok"):
        raise RuntimeError(res.get("description") or "errore Telegram")


def _apply_branding():
    """Foto, descrizioni e comandi del bot: una volta per bot (e per BRAND_REV), poi non li tocca piu'.
    Ogni setMyProfilePhoto aggiunge una foto allo storico del bot, quindi non va ripetuto a ogni avvio."""
    mark = f"{_bot['id']}:{BRAND_REV}"
    if not _bot["id"] or _cfg["branded"] == mark:
        return
    try:
        _call("setMyDescription", {"description": BOT_DESCRIPTION})
        _call("setMyShortDescription", {"short_description": BOT_SHORT})
        _call("setMyCommands", {"commands": BOT_COMMANDS})
        if AVATAR_PATH:
            _upload_photo(AVATAR_PATH)
    except Exception as e:  # riprova al prossimo collegamento
        print(time.strftime("%H:%M:%S"), "WARN", f"Telegram, profilo del bot: {e}", flush=True)
        return
    with _lock:
        _cfg["branded"] = mark
    _save()
    print(time.strftime("%H:%M:%S"), "INFO", "Telegram: foto e descrizione del bot impostate", flush=True)


# --------------------------------------------------------------------------- invio
def _send_worker():
    while True:
        job = _out.get()
        try:
            job()
        except Exception as e:
            print(time.strftime("%H:%M:%S"), "WARN", f"Telegram: {e}", flush=True)


def _enqueue(fn):
    if _cfg["token"] and _cfg["chat_id"] is not None:
        _out.put(fn)


def _open_app_button(tab="proposte"):
    if not LINK_BASE:
        return None
    return {"text": "📱 Apri app", "url": f"{LINK_BASE}/apri-app?tab={tab}"}


def _send(text, buttons=None, tab="proposte"):
    """Invia un messaggio; se Telegram rifiuta il link "Apri app" (es. indirizzo di rete locale) riprova senza."""
    rows = [buttons] if buttons else []
    app = _open_app_button(tab)
    params = {"chat_id": _cfg["chat_id"], "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    for with_app in ((True, False) if app else (False,)):
        kb = rows + ([[app]] if with_app else [])
        if kb:
            params["reply_markup"] = {"inline_keyboard": kb}
        else:
            params.pop("reply_markup", None)
        try:
            return _call("sendMessage", params)
        except RuntimeError as e:
            if not with_app or "url" not in str(e).lower() and "button" not in str(e).lower():
                raise
    return None


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _coins(v):
    return "–" if v is None else f"{int(v):,}".replace(",", ".")


def _proposal_text(p):
    name = _esc(p.get("name") or f"Giocatore {p['player_id']}")
    rating = f" {p['rating']}" if p.get("rating") else ""
    if p["kind"] == "buy":
        left = max(0, int(p["expires"] - time.time()))
        return (f"🛒 <b>Compra {name}{rating}</b> a {_coins(p['price'])}\n"
                f"Rivendita {_coins(p['sell_price'])} · profitto ~{_coins(p.get('expected_profit'))} (tassa inclusa)\n"
                f"Valida {left}s")
    return (f"💰 <b>Vendi {name}{rating}</b> a {_coins(p['sell_price'])}\n"
            f"Pagato {_coins(p['price'])} · profitto ~{_coins(p.get('expected_profit'))}\n"
            f"Per cambiare il prezzo apri l'app")


def notify_proposal(p):
    """Nuova proposta: messaggio con Compra/Vendi e Ignora."""
    def job():
        verb = "Compra" if p["kind"] == "buy" else "Vendi"
        m = _send(_proposal_text(p), [{"text": f"✅ {verb}", "callback_data": f"a:{p['id']}"},
                                      {"text": "✖️ Ignora", "callback_data": f"r:{p['id']}"}])
        if m:
            _messages[p["id"]] = m["message_id"]
    _enqueue(job)


def _is_update_notice(msg):
    """Avvisi su aggiornamenti app/server: non vanno su Telegram."""
    m = (msg or "").lower()
    if "aggiornament" not in m:
        return False
    return any(k in m for k in (
        "server", "app", "installat", "disponibile", "non riuscit",
        "rimandat", "download", "rev ", "versione",
    ))


def notify_alert(msg):
    if _is_update_notice(msg):
        return
    _enqueue(lambda: _send("🔔 " + _esc(msg), tab="stato"))


def notify_release(text, url):
    """Nuova versione da scaricare (es. APK): passa anche se gli altri avvisi di aggiornamento no."""
    _enqueue(lambda: _send("⬇️ " + _esc(text), [{"text": "⬇️ Scarica", "url": url}], tab="stato"))


def flush(timeout=20):
    """Attende l'invio dei messaggi ancora in coda (es. prima del riavvio per aggiornamento)."""
    with _lock:
        ready = bool(_cfg["token"] and _cfg["chat_id"] is not None)
    if not ready or not _started:
        return
    done = threading.Event()
    _out.put(done.set)
    if not done.wait(timeout):
        print(time.strftime("%H:%M:%S"), "WARN",
              "Telegram: coda non svuotata prima del timeout", flush=True)


def proposal_changed(prop_id, status):
    """Proposta chiusa (approvata, scaduta, gestita dall'app...): toglie i pulsanti dal messaggio."""
    if status == "pending" or prop_id not in _messages:
        return

    def job():
        mid = _messages.pop(prop_id, None)
        p = GET_PROPOSAL(prop_id) if GET_PROPOSAL else None
        if mid is None or not p:
            return
        text = _proposal_text(p).rsplit("\n", 1)[0] + "\n<b>" + STATUS_LABEL.get(status, status) + "</b>"
        if p.get("message") and status == "failed":
            text += f": {_esc(p['message'])}"
        params = {"chat_id": _cfg["chat_id"], "message_id": mid, "text": text, "parse_mode": "HTML"}
        app = _open_app_button()
        if app:
            params["reply_markup"] = {"inline_keyboard": [[app]]}
        try:
            _call("editMessageText", params)
        except RuntimeError:
            params.pop("reply_markup", None)
            _call("editMessageText", params)
    _enqueue(job)


# --------------------------------------------------------------------------- ricezione
def _handle_message(msg):
    global _pair_code
    chat = msg.get("chat", {}).get("id")
    text = (msg.get("text") or "").strip()
    if text.startswith("/start"):
        code = text[6:].strip()
        with _lock:
            linked = _cfg["chat_id"]
            ok = linked is None and code and secrets.compare_digest(code, _pair_code)
            if ok:
                _cfg["chat_id"] = chat
                _pair_code = secrets.token_hex(4)
        if ok:
            _save()
            _send("✅ Collegato a A-Team FC Market. Qui arriveranno le proposte da approvare e gli avvisi.\n"
                  "Comandi: /stato", tab="stato")
        elif linked != chat:
            _call("sendMessage", {"chat_id": chat, "text": "Bot privato: collegalo dalla dashboard del server."})
        return
    if chat != _cfg["chat_id"]:
        return
    if text.startswith("/stato") and STATUS_TEXT:
        _send(STATUS_TEXT(), tab="stato")


def _handle_callback(cb):
    chat = cb.get("message", {}).get("chat", {}).get("id")
    if chat is None or chat != _cfg["chat_id"]:
        _call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Non autorizzato"})
        return
    try:
        act, pid = cb.get("data", "").split(":", 1)
        pid = int(pid)
    except ValueError:
        return
    mid = cb.get("message", {}).get("message_id")
    if mid is not None:
        _messages.setdefault(pid, mid)  # dopo un riavvio il server non ricorda il messaggio
    ok, text = DECIDE(pid, "approve" if act == "a" else "reject") if DECIDE else (False, "server non pronto")
    _call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": text, "show_alert": not ok})
    if not ok:
        # proposta non più valida: aggiorna comunque il messaggio
        p = GET_PROPOSAL(pid) if GET_PROPOSAL else None
        if p:
            proposal_changed(pid, p["status"])


def _poll_loop():
    offset = None
    wait = 5
    while True:
        if not _cfg["token"]:
            time.sleep(5)
            continue
        if not _bot["ok"]:
            _check_bot()
            if not _bot["ok"]:
                time.sleep(min(wait, 300))
                wait *= 2
                continue
        try:
            params = {"timeout": 25, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                params["offset"] = offset
            for u in _call("getUpdates", params, timeout=40) or []:
                offset = u["update_id"] + 1
                try:
                    if "callback_query" in u:
                        _handle_callback(u["callback_query"])
                    elif "message" in u:
                        _handle_message(u["message"])
                except Exception as e:
                    print(time.strftime("%H:%M:%S"), "WARN", f"Telegram: {e}", flush=True)
            wait = 5
        except Exception as e:
            with _lock:
                _bot["error"] = str(e)
            if "Unauthorized" in str(e) or "Not Found" in str(e):
                _bot["ok"] = False
            time.sleep(min(wait, 300))
            wait *= 2


def start():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_send_worker, daemon=True, name="tg-send").start()
    threading.Thread(target=_poll_loop, daemon=True, name="tg-poll").start()


# --------------------------------------------------------------------------- pagina "Apri app"
def open_app_page(tab):
    """Pagina del pulsante "Apri app": passa all'APK con un intent (Telegram accetta solo link https/http)."""
    tab = "".join(c for c in (tab or "proposte") if c.isalnum())[:20] or "proposte"
    intent = f"intent://apri/{tab}#Intent;scheme=fcmarket;package={APP_PACKAGE};end"
    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>A-Team FC Market</title>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#07120f;color:#e9f2ed;
font:16px system-ui,sans-serif;text-align:center;padding:16px;box-sizing:border-box}}
a{{display:inline-block;margin-top:16px;padding:14px 22px;border-radius:12px;background:#f5b82e;color:#1d1400;
font-weight:700;text-decoration:none}}</style></head><body><div><div>Apertura di A-Team FC Market…</div>
<a href="{intent}">Apri l'app</a></div><script>location.href={json.dumps(intent)};</script></body></html>"""
