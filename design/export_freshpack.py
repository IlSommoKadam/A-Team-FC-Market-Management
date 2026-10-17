"""Ritaglia icona, banner e sfondi dalla tavola del FreshPack e li esporta per tutto il progetto.

Sorgente: design/freshpack/00_Concept_Board.png (1536x1024, unica fonte raster del pacchetto).
I pannelli sono piccoli (icona ~270 px, sfondi ~155x205 px): qui vengono ritagliati senza cornice,
ingranditi (Lanczos + leggera nitidezza) e, per gli sfondi, velati di navy perche' il testo resti leggibile.

Uso:  py design\\export_freshpack.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

DESIGN = Path(__file__).resolve().parent
ROOT = DESIGN.parent
BOARD = DESIGN / "freshpack" / "00_Concept_Board.png"
EXPORT = DESIGN / "export"
STATIC = ROOT / "server" / "static"
RES = ROOT / "android" / "app" / "src" / "main" / "res"
NAVY = (10, 15, 26)

# riquadri sulla tavola (misurati sui bordi dei pannelli, cornice esclusa)
ICON = (14, 49, 284, 308)       # "ICONA APP"
BANNER = (977, 56, 1517, 310)   # "BANNER / COPERTINA"
STADIUM = (18, 722, 171, 927)   # "SFONDI APP" n.1: stadio  -> sfondo dell'app
HEXBG = (529, 722, 680, 927)    # "SFONDI APP" n.4: esagoni -> sfondo delle schede popup


def up(im: Image.Image, size: tuple[int, int], sharpen: bool = True) -> Image.Image:
    im = im.resize(size, Image.Resampling.LANCZOS)
    return im.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2)) if sharpen else im


def veil(im: Image.Image, alpha: int) -> Image.Image:
    return Image.alpha_composite(im.convert("RGBA"), Image.new("RGBA", im.size, NAVY + (alpha,))).convert("RGB")


def save(im: Image.Image, path: Path, **kw) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, optimize=True, **kw)
    print(path.relative_to(ROOT), im.size)


def icon_master(board: Image.Image) -> Image.Image:
    """Icona lucida 1024x1024 con angoli trasparenti (la piastrella della tavola e' quasi quadrata)."""
    tile = board.crop(ICON).convert("RGBA")
    big = up(tile, (1024, 1024))
    mask = Image.new("L", (1024 * 4, 1024 * 4), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 1024 * 4 - 1, 1024 * 4 - 1), radius=150 * 4, fill=255)
    big.putalpha(mask.resize((1024, 1024), Image.Resampling.LANCZOS))
    return big


def phone_bg(panel: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Ritaglio centrale con le proporzioni del telefono, poi ingrandito."""
    w, h = panel.size
    tw = min(w, round(h * size[0] / size[1]))
    x0 = (w - tw) // 2
    return up(panel.crop((x0, 0, x0 + tw, h)), size)


def cover(panel: Image.Image, size: tuple[int, int], focus_y: float = 1 / 3) -> Image.Image:
    """Come background-size:cover: riempie size mantenendo le proporzioni."""
    w, h = panel.size
    s = max(size[0] / w, size[1] / h)
    big = up(panel, (round(w * s), round(h * s)))
    x0 = (big.width - size[0]) // 2
    y0 = round((big.height - size[1]) * focus_y)
    return big.crop((x0, y0, x0 + size[0], y0 + size[1]))


def main() -> None:
    board = Image.open(BOARD).convert("RGB")
    stadium, hexbg, banner = board.crop(STADIUM), board.crop(HEXBG), board.crop(BANNER)
    crops = DESIGN / "freshpack" / "ritagli"
    for name, im in (("icona", board.crop(ICON)), ("banner", banner), ("sfondo-stadio", stadium), ("sfondo-esagoni", hexbg)):
        save(im, crops / f"{name}.png")

    # --- icona
    icon = icon_master(board)
    icons = EXPORT / "icona"
    for s in (1024, 512, 256, 192, 128, 64, 48, 32):
        save(icon.resize((s, s), Image.Resampling.LANCZOS), icons / f"icon-{s}.png")
    icon.resize((256, 256), Image.Resampling.LANCZOS).save(
        icons / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    save(icon.resize((192, 192), Image.Resampling.LANCZOS), STATIC / "icon.png")
    save(icon.resize((64, 64), Image.Resampling.LANCZOS), STATIC / "tray.png")

    # --- dashboard: stadio (sfondo pagina) e esagoni (schede popup)
    save(veil(cover(stadium, (1920, 1080)).filter(ImageFilter.GaussianBlur(1.2)), 110), STATIC / "bg-app.png")
    save(veil(cover(hexbg, (1200, 1600), 0.5), 150), STATIC / "bg-popup.png")
    save(cover(stadium, (1920, 1080)), EXPORT / "sfondo-stadio-1920x1080.png")
    save(up(hexbg, (hexbg.width * 5, hexbg.height * 5)), EXPORT / "sfondo-esagoni.png")
    save(up(banner, (banner.width * 2, banner.height * 2)), EXPORT / "banner.png")

    # --- app Android (drawable-nodpi: nessun ridimensionamento per densita')
    nodpi = RES / "drawable-nodpi"
    save(veil(phone_bg(stadium, (720, 1560)), 120), nodpi / "bg_stadium.jpg", quality=88)
    save(veil(cover(hexbg, (720, 1080), 0.5), 140), nodpi / "bg_hex.jpg", quality=88)
    save(icon.resize((176, 176), Image.Resampling.LANCZOS), nodpi / "logo.png")
    fg = Image.new("RGBA", (432, 432), (0, 0, 0, 0))   # 108dp a 4x; piastrella 76dp nella zona sicura
    fg.alpha_composite(icon.resize((304, 304), Image.Resampling.LANCZOS), (64, 64))
    save(fg, nodpi / "ic_launcher_fg.png")

    # --- bot Telegram
    av = Image.new("RGBA", (640, 640), NAVY + (255,))
    glow = Image.new("RGBA", (640, 640), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((60, 60, 580, 580), fill=(0, 106, 255, 90))
    av.alpha_composite(glow.filter(ImageFilter.GaussianBlur(60)))
    av.alpha_composite(icon.resize((520, 520), Image.Resampling.LANCZOS), (60, 60))
    av = av.convert("RGB")
    save(av, EXPORT / "bot" / "bot-foto-profilo-640.png")
    save(av, EXPORT / "bot" / "bot-foto-profilo-640.jpg", quality=92)
    save(av, STATIC / "bot-avatar.jpg", quality=92)
    desc = cover(banner, (640, 360), 0.5).filter(ImageFilter.GaussianBlur(14))   # fondo sfocato
    fit = up(banner, (640, round(640 * banner.height / banner.width)))
    desc.paste(fit, (0, (360 - fit.height) // 2))
    save(desc, EXPORT / "bot" / "bot-immagine-descrizione-640x360.png")
    save(desc, EXPORT / "bot" / "bot-immagine-descrizione-640x360.jpg", quality=92)
    print("ok")


if __name__ == "__main__":
    main()
