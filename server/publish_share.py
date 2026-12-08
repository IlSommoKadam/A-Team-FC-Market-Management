"""Pubblica il server nella cartella Share sincronizzata con Mega (come Vespera Control).

Crea ATeamFCMarketServer.exe (PyInstaller) e ATeamFCMarketServer.zip (sorgenti), li copia in
Share\\pub\\Pubblici e scrive fc27market-server-version.json con versione e hash SHA-256.
Aggiorna anche il kit per l'installazione manuale (Pubblici\\A-Team FC Market: Server,
Userscript, APK) e dist\\server-remoto.
La versione si cambia SOLO in updates.py (LOCAL_VERSION / LOCAL_CODE).

Uso:  py publish_share.py [--share CARTELLA] [--skip-exe]
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import notify_release
import updates

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCES = ["fcmarket_server.py", "futbin_scan.py", "futgg_prices.py", "market_cycle.py", "market_drift.py", "player_card.py", "site_prices.py", "telegram_bot.py", "tray.py", "updates.py", "avvia_server.bat"]
USERSCRIPT = ROOT / "userscript" / "a-team-fc-market.user.js"
REMOTE_KIT = ROOT / "dist" / "server-remoto"
KIT_FILES = ["Caddyfile", "avvia_server.bat", "apri_porte.bat", "installa_su_questo_pc.bat", "LEGGIMI.txt"]
KIT_DIR_NAME = "A-Team FC Market"


def sync_userscript() -> None:
    """Lo userscript viaggia dentro il server (static/), che lo offre a Tampermonkey per gli aggiornamenti."""
    shutil.copy2(USERSCRIPT, HERE / "static" / USERSCRIPT.name)


def build_exe() -> Path:
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--console",
                    "--name", "ATeamFCMarketServer", "--add-data", f"{HERE / 'static'};static",
                    "--icon", str(ROOT / "design" / "export" / "icona" / "icon.ico"),
                    "--hidden-import", "pystray._win32",
                    "--distpath", str(ROOT / "dist"), "--workpath", "build", "--specpath", "build",
                    "fcmarket_server.py"], cwd=HERE, check=True)
    exe = ROOT / "dist" / updates.EXE_NAME
    # un .exe rotto (archivio corrotto) non deve arrivare su Mega: i server aggiornati non ripartirebbero
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEIPASS"))}
    r = subprocess.run([str(exe), "--help"], capture_output=True, text=True, timeout=120, env=env)
    if r.returncode != 0:
        sys.exit(f"L'exe appena creato non parte (codice {r.returncode}):\n{r.stderr or r.stdout}")
    return exe


def build_zip(dest: Path) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for name in SOURCES:
            z.write(HERE / name, name)
        for f in sorted((HERE / "static").rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(HERE).as_posix())


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def publish_kit(share: Path, exe: Path | None) -> None:
    """Kit per chi installa a mano: stessi file della cartella Mega A-Team FC Market."""
    kit = share / KIT_DIR_NAME
    for sub in ("Server", "Userscript", "APK"):
        (kit / sub).mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "dist" / "LEGGIMI-kit.txt", kit / "LEGGIMI.txt")
    for name in KIT_FILES:
        shutil.copy2(REMOTE_KIT / name, kit / "Server" / name)
    if exe:
        shutil.copy2(exe, kit / "Server" / updates.EXE_NAME)
        shutil.copy2(exe, REMOTE_KIT / updates.EXE_NAME)
    shutil.copy2(USERSCRIPT, kit / "Userscript" / USERSCRIPT.name)
    apk = share / "ATeamFCMarket.apk"
    if apk.exists():
        shutil.copy2(apk, kit / "APK" / apk.name)
    print(f"Aggiornato il kit in {kit}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--share", default=str(updates.SHARE_DIR))
    ap.add_argument("--skip-exe", action="store_true", help="pubblica solo lo zip dei sorgenti")
    a = ap.parse_args()
    share = Path(a.share)
    share.mkdir(parents=True, exist_ok=True)

    manifest = {"name": "ATeamFCMarketServer", "version": updates.LOCAL_VERSION, "versionCode": updates.LOCAL_CODE,
                "package": updates.PACKAGE_NAME, "zip": updates.PACKAGE_NAME, "sha256": {}, "source": "mega"}
    sync_userscript()
    zip_path = share / updates.PACKAGE_NAME
    build_zip(zip_path)
    manifest["sha256"][updates.PACKAGE_NAME] = sha256(zip_path)
    exe = None
    if not a.skip_exe:
        exe = build_exe()
        shutil.copy2(exe, share / updates.EXE_NAME)
        manifest["exe"] = updates.EXE_NAME
        manifest["sha256"][updates.EXE_NAME] = sha256(share / updates.EXE_NAME)
    # il JSON per ultimo: chi controlla vede la nuova versione solo quando i pacchetti sono pronti
    (share / updates.VERSION_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    publish_kit(share, exe)
    print(f"Pubblicato server {updates.LOCAL_VERSION} (rev {updates.LOCAL_CODE}) in {share}")
    for name, digest in manifest["sha256"].items():
        print(f"  {name}  {digest}")
    notify_release.notify("server", updates.LOCAL_VERSION)


if __name__ == "__main__":
    main()
