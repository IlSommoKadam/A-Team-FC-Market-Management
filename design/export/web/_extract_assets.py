"""Estrae sfondi e icone dal concept board / reference per la web app."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageEnhance

ROOT = Path(__file__).resolve().parents[3]
DESIGN = ROOT / "design"
STATIC = ROOT / "server" / "static"
OUT = DESIGN / "export" / "web"
OUT.mkdir(parents=True, exist_ok=True)


def upscale(im: Image.Image, size: tuple[int, int]) -> Image.Image:
    return im.resize(size, Image.Resampling.LANCZOS)


def crop_panels(src: Image.Image, n: int, pad: int = 10, top: int = 36) -> list[Image.Image]:
    """Ritaglia i pannelli verticali (salta etichetta 'SFONDI APP' in alto)."""
    w, h = src.size
    panel_w = w // n
    out = []
    for i in range(n):
        x0 = i * panel_w + pad
        x1 = (i + 1) * panel_w - pad
        out.append(src.crop((x0, top, x1, h - 8)))
    return out


def make_stadium_bg() -> None:
    ref = Image.open(DESIGN / "freshpack" / "07_Backgrounds_Reference.png").convert("RGB")
    stadium = crop_panels(ref, 4)[0]
    # landscape cover: allarga lo stadio in orizzontale
    big = upscale(stadium, (1920, 2560))
    # centra un ritaglio 16:9 dalla parte alta (luci) + campo
    cw, ch = 1920, 1080
    y0 = max(0, (big.size[1] - ch) // 3)
    big = big.crop((0, y0, cw, y0 + ch))
    big = ImageEnhance.Contrast(big).enhance(1.1)
    big = ImageEnhance.Color(big).enhance(1.06)
    veil = Image.new("RGBA", big.size, (10, 15, 26, 125))
    base = Image.alpha_composite(big.convert("RGBA"), veil)
    dest = STATIC / "bg-app.png"
    base.convert("RGB").save(dest, optimize=True, quality=88)
    print("bg-app", dest, base.size)


def make_popup_bg() -> None:
    ref = Image.open(DESIGN / "freshpack" / "07_Backgrounds_Reference.png").convert("RGB")
    hexbg = crop_panels(ref, 4)[3]
    big = upscale(hexbg, (1200, 1600))
    big = ImageEnhance.Contrast(big).enhance(1.15)
    big = ImageEnhance.Brightness(big).enhance(0.88)
    veil = Image.new("RGBA", big.size, (6, 10, 20, 185))
    base = Image.alpha_composite(big.convert("RGBA"), veil)
    dest = STATIC / "bg-popup.png"
    base.convert("RGB").save(dest, optimize=True, quality=88)
    print("bg-popup", dest, base.size)


def make_icon_png() -> None:
    src = DESIGN / "export" / "icona" / "icon-192.png"
    if not src.exists():
        src = DESIGN / "freshpack" / "14_App_Icon_1024.png"
    im = Image.open(src).convert("RGBA")
    if im.size[0] != 192:
        im = upscale(im, (192, 192))
    im.save(STATIC / "icon.png", optimize=True)
    # tray gia' da 64; aggiorna con icona export
    tray = DESIGN / "export" / "icona" / "icon-64.png"
    if tray.exists():
        Image.open(tray).save(STATIC / "tray.png", optimize=True)
    print("icon.png", STATIC / "icon.png")


def icon_tile(glyph: str, size: int = 128) -> Image.Image:
    """Tile stile icone funzionali: squircle navy + bordo ciano + glifo bianco."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    m = 6
    # glow
    for i, a in ((0, 40), (2, 70), (4, 110)):
        d.rounded_rectangle((m - i, m - i, size - m + i, size - m + i),
                            radius=28 + i // 2, outline=(0, 166, 255, a), width=3)
    d.rounded_rectangle((m, m, size - m, size - m), radius=28,
                        fill=(16, 44, 72, 255), outline=(0, 229, 255, 220), width=3)
    # gloss
    gloss = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(gloss)
    gd.rounded_rectangle((m + 4, m + 4, size - m - 4, size // 2), radius=20,
                         fill=(255, 255, 255, 28))
    im = Image.alpha_composite(im, gloss)
    d = ImageDraw.Draw(im)
    cx = cy = size / 2
    col = (238, 244, 251, 255)
    lw = max(3, size // 22)

    def line(*pts):
        d.line(pts, fill=col, width=lw, joint="curve")

    def poly(*pts, fill=None, outline=col):
        d.polygon(pts, fill=fill, outline=outline)

    s = size * 0.28
    if glyph == "stato":  # home
        poly((cx, cy - s), (cx + s, cy - s * 0.15), (cx + s * 0.72, cy - s * 0.15),
             (cx + s * 0.72, cy + s), (cx - s * 0.72, cy + s), (cx - s * 0.72, cy - s * 0.15),
             (cx - s, cy - s * 0.15), fill=(238, 244, 251, 230))
        d.rectangle((cx - s * 0.22, cy + s * 0.15, cx + s * 0.22, cy + s), fill=(16, 44, 72, 255))
    elif glyph == "proposte":  # bell
        d.ellipse((cx - s * 0.55, cy - s * 0.7, cx + s * 0.55, cy + s * 0.35), outline=col, width=lw)
        d.arc((cx - s * 0.85, cy + s * 0.05, cx + s * 0.85, cy + s * 0.85), 200, 340, fill=col, width=lw)
        d.ellipse((cx - s * 0.12, cy + s * 0.55, cx + s * 0.12, cy + s * 0.8), fill=col)
        d.ellipse((cx - s * 0.1, cy - s * 0.95, cx + s * 0.1, cy - s * 0.7), fill=col)
    elif glyph == "occasioni":  # trend up
        line((cx - s, cy + s * 0.5), (cx - s * 0.25, cy - s * 0.1),
             (cx + s * 0.15, cy + s * 0.25), (cx + s * 0.85, cy - s * 0.7))
        poly((cx + s * 0.35, cy - s * 0.75), (cx + s, cy - s * 0.85),
             (cx + s * 0.9, cy - s * 0.25), fill=col)
    elif glyph == "storico":  # lista / clipboard
        d.rounded_rectangle((cx - s * 0.7, cy - s * 0.75, cx + s * 0.7, cy + s * 0.85),
                            radius=8, outline=col, width=lw)
        d.rounded_rectangle((cx - s * 0.35, cy - s * 0.95, cx + s * 0.35, cy - s * 0.55),
                            radius=4, outline=col, width=lw)
        for i, yy in enumerate((-0.15, 0.15, 0.45)):
            line((cx - s * 0.4, cy + s * yy), (cx + s * 0.4, cy + s * yy))
    elif glyph == "impostazioni":  # gear
        d.ellipse((cx - s * 0.35, cy - s * 0.35, cx + s * 0.35, cy + s * 0.35), outline=col, width=lw)
        d.ellipse((cx - s * 0.15, cy - s * 0.15, cx + s * 0.15, cy + s * 0.15), fill=col)
        import math
        for i in range(8):
            a = i * math.pi / 4
            x0 = cx + math.cos(a) * s * 0.45
            y0 = cy + math.sin(a) * s * 0.45
            x1 = cx + math.cos(a) * s * 0.85
            y1 = cy + math.sin(a) * s * 0.85
            d.line((x0, y0, x1, y1), fill=col, width=lw + 1)
    return im


def make_tab_icons() -> None:
    icons_dir = STATIC / "ui"
    icons_dir.mkdir(exist_ok=True)
    for name in ("stato", "proposte", "occasioni", "storico", "impostazioni"):
        tile = icon_tile(name, 128)
        tile.save(icons_dir / f"tab-{name}.png", optimize=True)
        print("tab", name)


def main() -> None:
    make_stadium_bg()
    make_popup_bg()
    make_icon_png()
    make_tab_icons()
    # preview crops
    ref = Image.open(DESIGN / "freshpack" / "07_Backgrounds_Reference.png")
    for i, p in enumerate(crop_panels(ref, 4, 6)):
        p.save(OUT / f"panel-{i}.png")
    print("ok")


if __name__ == "__main__":
    main()
