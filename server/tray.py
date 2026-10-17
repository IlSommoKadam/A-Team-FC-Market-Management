"""Icona del server nell'area di notifica di Windows (vicino all'orologio).

Clic sull'icona = apre la dashboard. Menu: copia token / indirizzo, finestra log, avvio con Windows, esci.
Con --background la finestra nera del server parte nascosta: si riapre dal menu ("Mostra log").
Richiede pystray + Pillow; se mancano il server funziona lo stesso, senza icona.
"""
import ctypes
import os
import subprocess
import sys
import threading
import webbrowser

try:
    import pystray
    from PIL import Image
except ImportError:  # avvio da sorgenti senza le librerie: niente icona
    pystray = None

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "ATeamFCMarketServer"
LEGACY_RUN_NAME = "FC27MarketServer"  # nome prima del cambio in A-Team FC Market
_icon = None


def _console():
    return ctypes.windll.kernel32.GetConsoleWindow() if os.name == "nt" else 0


def _show_console(show: bool) -> None:
    hwnd = _console()
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, 5 if show else 0)  # SW_SHOW / SW_HIDE
        if show:
            ctypes.windll.user32.SetForegroundWindow(hwnd)


def _console_visible() -> bool:
    hwnd = _console()
    return bool(hwnd and ctypes.windll.user32.IsWindowVisible(hwnd))


def _disable_console_close() -> None:
    """In background la X della finestra log chiuderebbe il server: si esce dal menu dell'icona."""
    hwnd = _console()
    if hwnd:
        menu = ctypes.windll.user32.GetSystemMenu(hwnd, False)
        ctypes.windll.user32.DeleteMenu(menu, 0xF060, 0)  # SC_CLOSE


def _copy(text: str) -> None:
    subprocess.run(["clip"], input=text.encode("utf-16-le"), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _run_command() -> str:
    return subprocess.list2cmdline([sys.executable, "--background"])


def _autostart() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, RUN_NAME)[0])
    except OSError:
        return False


def _set_autostart(on: bool) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, _run_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass


def _migrate_autostart() -> None:
    """Chi aveva "Avvia con Windows" col vecchio nome lo ritrova attivo col nome nuovo."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            winreg.QueryValueEx(k, LEGACY_RUN_NAME)
            winreg.DeleteValue(k, LEGACY_RUN_NAME)
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, _run_command())
    except OSError:
        pass


def stop() -> None:
    """Toglie l'icona (prima di un riavvio per aggiornamento, altrimenti resta un'icona fantasma)."""
    if _icon:
        try:
            _icon.stop()
        except Exception:
            pass


def start(*, title: str, dashboard: str, address: str, token: str, data_dir: str, icon_path: str,
          background: bool, on_quit) -> bool:
    """Avvia l'icona in un thread. Ritorna False se non disponibile (non Windows o librerie mancanti)."""
    global _icon
    if os.name != "nt" or pystray is None:
        return False
    if background:
        _disable_console_close()
        _show_console(False)

    def notify(msg):
        try:
            _icon.notify(msg, title)
        except Exception:
            pass

    def copy_token(icon, item):
        _copy(token)
        notify("Token copiato: incollalo in \"Server…\" dello userscript o nell'app")

    def copy_address(icon, item):
        _copy(address)
        notify(f"Indirizzo copiato: {address}")

    def toggle_log(icon, item):
        _show_console(not _console_visible())

    def toggle_autostart(icon, item):
        _set_autostart(not _autostart())

    def quit_(icon, item):
        icon.stop()
        on_quit()

    frozen = getattr(sys, "frozen", False)
    if frozen:
        _migrate_autostart()
    menu = pystray.Menu(
        pystray.MenuItem("Apri dashboard (impostazioni)", lambda i, it: webbrowser.open(dashboard), default=True),
        pystray.MenuItem("Copia token", copy_token),
        pystray.MenuItem(f"Copia indirizzo per altri PC ({address})", copy_address, visible=bool(address)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Mostra / nascondi log", toggle_log, visible=bool(_console())),
        pystray.MenuItem("Avvia con Windows", toggle_autostart, checked=lambda it: _autostart(), visible=frozen),
        pystray.MenuItem("Apri cartella dati", lambda i, it: os.startfile(data_dir)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Chiudi server", quit_),
    )
    _icon = pystray.Icon(RUN_NAME, Image.open(icon_path), title, menu)
    threading.Thread(target=_icon.run, daemon=True).start()
    return True
