# -*- coding: utf-8 -*-
"""Aggiornamenti del server via cartella Mega pubblica (come Vespera Control).

Nella cartella pubblica cerca ``fc27market-server-version.json``; il pacchetto
indicato lÃ¬ si scarica dalla stessa cartella e si installa da solo:
``ATeamFCMarketServer.exe`` se il server gira come .exe, ``ATeamFCMarketServer.zip``
(sorgenti) se gira con Python. Poi il server si riavvia con gli stessi argomenti.
Prima prova la copia locale di Share\\pub\\Pubblici (sincronizzata con Mega),
poi il link pubblico Mega (serve ``cryptography`` o ``pycryptodome``).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

# Import in cima cosÃ¬ PyInstaller include la libreria AES nel .exe.
try:
    from cryptography.hazmat.primitives.ciphers import Cipher as _Cipher, algorithms as _algorithms, modes as _modes
except ImportError:
    _Cipher = None
try:
    from Crypto.Cipher import AES as _AES
    from Crypto.Util import Counter as _Counter
except ImportError:
    _AES = None

MEGA_FOLDER = "https://mega.nz/folder/<ID_CARTELLA>#<CHIAVE>"
SHARE_DIR = Path(r"C:\WORK\ESA\Share\pub\Pubblici")
VERSION_FILE = "fc27market-server-version.json"  # nome storico: le installazioni esistenti cercano questo
PACKAGE_NAME = "ATeamFCMarketServer.zip"
EXE_NAME = "ATeamFCMarketServer.exe"
LOCAL_VERSION = "1.9.0"
LOCAL_CODE = 81
CHECK_INTERVAL_SEC = 6 * 3600
FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent

_FOLDER_URL = re.compile(
    r"(?:https?://)?(?:www\.)?mega(?:\.co)?\.nz/(?:folder/|#F!)([A-Za-z0-9_-]+)(?:[!#]|%23)([A-Za-z0-9_-]+)", re.I)


def compare_version(left: str, right: str) -> int:
    a = [int(x) if x.isdigit() else 0 for x in (left or "0").split(".")]
    b = [int(x) if x.isdigit() else 0 for x in (right or "0").split(".")]
    size = max(3, len(a), len(b))
    a += [0] * (size - len(a))
    b += [0] * (size - len(b))
    for i in range(size):
        if a[i] != b[i]:
            return 1 if a[i] > b[i] else -1
    return 0


def is_newer(remote: dict) -> bool:
    ver = str(remote.get("version") or "")
    code = int(remote.get("versionCode") or 0)
    by_name = compare_version(ver, LOCAL_VERSION)
    if by_name != 0:
        return by_name > 0
    return code > LOCAL_CODE


# --------------------------------------------------------------------------- Mega pubblico
def _aes(key: bytes, mode: str, iv: bytes | None = None):
    """Decifratore AES (ECB/CBC/CTR) con cryptography o pycryptodome."""
    if _Cipher is not None:
        m = {"ecb": lambda: _modes.ECB(), "cbc": lambda: _modes.CBC(iv), "ctr": lambda: _modes.CTR(iv)}[mode]()
        dec = _Cipher(_algorithms.AES(key), m).decryptor()
        return lambda data: dec.update(data) + dec.finalize()
    if _AES is None:
        raise RuntimeError("Per leggere il link pubblico serve 'cryptography' (py -m pip install cryptography)")
    if mode == "ecb":
        c = _AES.new(key, _AES.MODE_ECB)
    elif mode == "cbc":
        c = _AES.new(key, _AES.MODE_CBC, iv=iv)
    else:
        c = _AES.new(key, _AES.MODE_CTR, counter=_Counter.new(128, initial_value=int.from_bytes(iv, "big")))
    return c.decrypt


def _b64(value: str) -> bytes:
    text = value.replace("-", "+").replace("_", "/")
    return base64.b64decode(text + "=" * (-len(text) % 4))


def _a32(raw: bytes) -> list[int]:
    raw += b"\0" * (-len(raw) % 4)
    return list(struct.unpack(f">{len(raw) // 4}I", raw))


def _bytes(words: list[int]) -> bytes:
    return struct.pack(f">{len(words)}I", *words)


def _api(folder_id: str, body: list) -> object:
    req = urllib.request.Request(
        f"https://g.api.mega.co.nz/cs?n={folder_id}", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "StarStacKadam"})
    with urllib.request.urlopen(req, timeout=20) as r:
        first = json.loads(r.read().decode())[0]
    if isinstance(first, int) and first < 0:
        raise RuntimeError(f"Cartella non disponibile ({first})")
    return first


def _file_name(attr: str, key: bytes) -> str:
    try:
        plain = _aes(key, "cbc", b"\0" * 16)(_b64(attr)).rstrip(b"\0").decode("utf-8")
        return json.loads(plain[4:]).get("n", "") if plain.startswith("MEGA") else ""
    except Exception:
        return ""


def download_folder_file(url: str, file_name: str) -> bytes:
    """Scarica e decifra un file da un link pubblico di cartella Mega."""
    m = _FOLDER_URL.search(url or "")
    if not m:
        raise ValueError("Link degli aggiornamenti non valido")
    folder_id, share_key = m.group(1), _b64(m.group(2))
    nodes = (_api(folder_id, [{"a": "f", "c": 1, "r": 1}]) or {}).get("f", [])
    for node in nodes:
        if node.get("t") != 0:
            continue
        for slot in str(node.get("k", "")).split("/"):
            enc = slot.split(":", 1)[1] if ":" in slot else ""
            if not enc:
                continue
            try:
                k = _a32(_aes(share_key, "ecb")(_b64(enc)))
            except Exception:
                continue
            if len(k) < 8:
                continue
            aes_key = _bytes([k[0] ^ k[4], k[1] ^ k[5], k[2] ^ k[6], k[3] ^ k[7]])
            if _file_name(node.get("a", ""), aes_key).lower() != file_name.lower():
                continue
            info = _api(folder_id, [{"a": "g", "g": 1, "ssl": 2, "n": node["h"]}])
            link = info.get("g") or ""
            if not link.lower().startswith("https://"):
                raise RuntimeError("Download non disponibile")
            req = urllib.request.Request(link, headers={"User-Agent": "StarStacKadam"})
            with urllib.request.urlopen(req, timeout=300) as r:
                data = r.read()
            plain = _aes(aes_key, "ctr", _bytes([k[4], k[5], 0, 0]))(data)
            return plain[: int(info.get("s", len(plain)))]
    raise RuntimeError(f"Nel link pubblico non c'Ã¨ {file_name}")


# --------------------------------------------------------------------------- controllo
def fetch_manifest() -> dict | None:
    """Prima la cartella Share locale (sincronizzata con Mega), poi il link pubblico."""
    local = SHARE_DIR / VERSION_FILE
    if local.is_file():
        try:
            return json.loads(local.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            pass
    raw = download_folder_file(MEGA_FOLDER, VERSION_FILE)
    return json.loads(raw.decode("utf-8-sig").strip())


# --------------------------------------------------------------------------- installazione
def package_for(remote: dict) -> str:
    """Il pacchetto giusto per come gira il server: .exe oppure zip dei sorgenti."""
    if FROZEN:
        name = str(remote.get("exe") or "")
        if not name:
            raise RuntimeError("La versione pubblicata non ha il pacchetto .exe")
        return name
    return str(remote.get("zip") or remote.get("package") or PACKAGE_NAME)


def download_package(remote: dict) -> tuple[str, bytes]:
    """Scarica il pacchetto (prima dalla cartella Share locale, poi da Mega) e ne verifica l'hash."""
    name = package_for(remote)
    expected = str((remote.get("sha256") or {}).get(name) or "").lower()
    if not expected:
        raise RuntimeError(f"Manca l'hash di {name}: aggiornamento rifiutato")
    local = SHARE_DIR / name
    data = local.read_bytes() if local.is_file() else b""
    if hashlib.sha256(data).hexdigest() != expected:  # copia locale assente o non ancora sincronizzata
        data = download_folder_file(MEGA_FOLDER, name)
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError(f"{name} non integro (hash diverso): aggiornamento rifiutato")
    return name, data


def install_and_restart(remote: dict, argv: list[str], before_exit=None) -> None:
    """Installa il pacchetto e riavvia il server con gli stessi argomenti. Se va a buon fine non ritorna."""
    name, data = download_package(remote)
    if name.lower().endswith(".zip"):
        _extract_sources(data)
        cmd = [sys.executable, str(APP_DIR / "fcmarket_server.py"), *argv]
        if before_exit:
            before_exit()
        if os.name != "nt":
            os.execv(sys.executable, cmd)  # il socket non Ã¨ ereditato: la porta si libera
        _restart_windows(cmd)
    else:
        target = Path(sys.executable).resolve()
        new = target.with_name(target.stem + ".new.exe")
        new.write_bytes(data)
        if before_exit:
            before_exit()
        _restart_windows([str(target), *argv], replace=(new, target))


def _extract_sources(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            rel = Path(info.filename)
            parts = rel.parts
            if not parts or info.is_dir() or parts[0] == "data" or ".." in parts or rel.is_absolute():
                continue  # i dati locali non si toccano
            dest = APP_DIR.joinpath(*parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".tmp")
            tmp.write_bytes(z.read(info))
            os.replace(tmp, dest)


def _restart_windows(cmd: list[str], replace: tuple[Path, Path] | None = None) -> None:
    """Script che aspetta la chiusura del server, sostituisce l'.exe e lo rilancia in una nuova finestra."""
    lines = ["@echo off", f'cd /d "{APP_DIR}"', "set N=0"]
    if replace:
        new, target = replace
        lines += [
            ":retry",  # l'.exe resta bloccato finchÃ© il processo non esce
            f'move /y "{new}" "{target}" >nul 2>&1 && goto run',
            "set /a N+=1",
            "if %N% geq 60 goto run",
            "timeout /t 1 /nobreak >nul",
            "goto retry",
        ]
    else:
        lines += ["timeout /t 2 /nobreak >nul"]  # la porta si libera quando il vecchio processo esce
    lines += [":run", f'start "A-Team FC Market - server" {subprocess.list2cmdline(cmd)}', '(goto) 2>nul & del "%~f0"']
    script = Path(tempfile.gettempdir()) / f"ateam_update_{os.getpid()}.cmd"
    script.write_text("\r\n".join(lines) + "\r\n", encoding="mbcs")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = os.environ.copy()
    # il nuovo .exe non deve credersi un sottoprocesso di questo (userebbe la cartella temporanea cancellata)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    env.pop("_MEIPASS2", None)
    env["ATEAM_UPDATE_RESTART"] = "1"  # riavvio da aggiornamento: non riaprire Chrome e la Web App
    subprocess.Popen(["cmd", "/c", str(script)], creationflags=flags, close_fds=True, env=env)
    os._exit(0)


class UpdateState:
    """Stato condiviso di controllo e installazione, letto dalla dashboard."""

    def __init__(self):
        self.lock = threading.Lock()
        self.checking = False
        self.installing = False
        self.remote: dict | None = None
        self.available = False
        self.last_check = 0.0
        self.message = "Nessun controllo ancora"

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "local_version": LOCAL_VERSION, "local_code": LOCAL_CODE, "frozen": FROZEN,
                "available": self.available, "remote": self.remote, "checking": self.checking,
                "installing": self.installing, "last_check": self.last_check, "message": self.message,
                "download_url": MEGA_FOLDER,
            }

    def check(self, on_done=None) -> bool:
        """Controlla in background. False se un controllo Ã¨ giÃ  in corso."""
        with self.lock:
            if self.checking:
                return False
            self.checking = True

        def work():
            stamp = time.strftime("%d/%m/%Y %H:%M")
            remote, available = None, False
            try:
                remote = fetch_manifest()
                if not remote or not str(remote.get("version") or "").strip():
                    raise RuntimeError("File versione non valido")
                available = is_newer(remote)
                msg = (f"{stamp} Â· Disponibile {remote.get('version')}" if available
                       else f"{stamp} Â· Sei aggiornato ({LOCAL_VERSION} Â· rev {LOCAL_CODE})")
            except Exception as exc:
                msg = f"{stamp} Â· Controllo non riuscito: {_facing(str(exc))}"
            with self.lock:
                self.checking = False
                self.remote, self.available = remote, available
                self.last_check = time.time()
                self.message = msg
            if on_done:
                on_done(self.snapshot())

        threading.Thread(target=work, daemon=True).start()
        return True

    def install(self, argv: list[str], before_exit=None, on_error=None) -> bool:
        """Scarica e installa la versione disponibile in background, poi riavvia. False se non c'Ã¨ nulla da fare."""
        with self.lock:
            if self.installing or not self.available or not self.remote:
                return False
            self.installing = True
            remote = self.remote
            self.message = f"{time.strftime('%d/%m/%Y %H:%M')} Â· Installazione {remote.get('version')}â€¦"

        def work():
            try:
                install_and_restart(remote, argv, before_exit)
            except Exception as exc:
                with self.lock:
                    self.installing = False
                    self.message = (f"{time.strftime('%d/%m/%Y %H:%M')} Â· Aggiornamento non riuscito: "
                                    f"{_facing(str(exc))}")
                if on_error:
                    on_error(self.snapshot())

        threading.Thread(target=work, daemon=True).start()
        return True

    def loop(self, on_done=None):
        """Controllo all'avvio e poi ogni CHECK_INTERVAL_SEC."""
        while True:
            self.check(on_done)
            time.sleep(CHECK_INTERVAL_SEC)


def _facing(message: str) -> str:
    cleaned = re.sub(r"\s{2,}", " ", re.sub(r"(?i)\bmega\b", "", message or "")).strip()
    return cleaned or "Controllo non riuscito"


def open_download_page() -> None:
    webbrowser.open(MEGA_FOLDER)
