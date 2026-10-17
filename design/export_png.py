"""Esporta le grafiche di design/ in PNG/ICO/JPG (Chrome headless + Pillow).

Uso:  py design\\export_png.py
Crea design/export/ (icone, sfondo, logo, grafiche del bot) e aggiorna server/static/tray.png.
"""
import pathlib
import subprocess
import tempfile

from PIL import Image

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
DESIGN = pathlib.Path(__file__).resolve().parent
ROOT = DESIGN.parent
OUT = DESIGN / "export"


def shot(html: pathlib.Path, w: int, h: int, dest: pathlib.Path) -> None:
    tmp = pathlib.Path(tempfile.mkdtemp()) / "s.png"
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                    "--default-background-color=00000000", f"--window-size={w},{h}", "--allow-file-access-from-files",
                    f"--screenshot={tmp}", html.as_uri()], check=True, capture_output=True, timeout=60)
    im = Image.open(tmp).convert("RGBA").crop((0, 0, w, h))
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest, optimize=True)
    print(dest.relative_to(ROOT), im.size)


def svg(name: str, w: int, h: int, dest: pathlib.Path) -> None:
    page = DESIGN / "_export.html"
    page.write_text(f"""<!doctype html><html><head><style>html,body{{margin:0;background:transparent}}
img{{display:block;width:{w}px;height:{h}px}}</style></head><body><img src="{name}"></body></html>""", encoding="utf-8")
    try:
        shot(page, w, h, dest)
    finally:
        page.unlink()


def main() -> None:
    for s in (1024, 512, 256, 192, 128, 64, 48, 32):
        svg("icon.svg", s, s, OUT / "icona" / f"icon-{s}.png")
    for s in (1024, 512):
        svg("icon-full.svg", s, s, OUT / "icona" / f"icon-con-scritte-{s}.png")
    svg("logo.svg", 1200, 360, OUT / "logo-1200x360.png")
    svg("background.svg", 1920, 1080, OUT / "sfondo-1920x1080.png")
    svg("bot-avatar.svg", 640, 640, OUT / "bot" / "bot-foto-profilo-640.png")
    shot(DESIGN / "bot-description.html", 640, 360, OUT / "bot" / "bot-immagine-descrizione-640x360.png")

    icons = OUT / "icona"
    Image.open(icons / "icon-256.png").save(icons / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    Image.open(icons / "icon-64.png").save(ROOT / "server" / "static" / "tray.png", optimize=True)
    for name in ("bot-foto-profilo-640", "bot-immagine-descrizione-640x360"):
        Image.open(OUT / "bot" / f"{name}.png").convert("RGB").save(OUT / "bot" / f"{name}.jpg", quality=92)
    print("ok")


if __name__ == "__main__":
    main()
