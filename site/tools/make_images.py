"""Renders the social share card and app icon into src/assets. Run: python tools/make_images.py"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "src" / "assets"
FONTS = Path("C:/Windows/Fonts")


def font(name, size):
    for candidate in name:
        p = FONTS / candidate
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


BOLD = ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf")
REG = ("segoeui.ttf", "arial.ttf")
BLUE, VIOLET, TEAL = (41, 151, 255), (162, 89, 255), (48, 213, 200)


def glow(size, blobs):
    layer = Image.new("RGB", size, (0, 0, 0))
    d = ImageDraw.Draw(layer)
    for (x, y, r, color) in blobs:
        d.ellipse((x - r, y - r, x + r, y + r), fill=color)
    return layer.filter(ImageFilter.GaussianBlur(140))


def gradient_text(img, xy, text, fnt):
    w, h = img.size
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).text(xy, text, font=fnt, fill=255)
    grad = Image.new("RGB", (w, h))
    gd = ImageDraw.Draw(grad)
    x0, _, x1, _ = ImageDraw.Draw(mask).textbbox(xy, text, font=fnt)
    stops = [BLUE, VIOLET, TEAL]
    for x in range(w):
        t = min(1, max(0, (x - x0) / max(1, x1 - x0)))
        seg = 0 if t < 0.5 else 1
        lt = (t - seg * 0.5) * 2
        a, b = stops[seg], stops[seg + 1]
        gd.line([(x, 0), (x, h)], fill=tuple(int(a[i] + (b[i] - a[i]) * lt) for i in range(3)))
    img.paste(grad, (0, 0), mask)


def og():
    W, H = 1200, 630
    img = glow((W, H), [(260, 120, 260, (20, 70, 140)), (980, 140, 240, (80, 40, 140)), (640, 620, 220, (15, 90, 85))])
    d = ImageDraw.Draw(img)
    icon = make_icon(72)
    img.paste(icon, (80, 72), icon)
    d.text((170, 84), "AgentReconcile", font=font(BOLD, 40), fill=(245, 245, 247))
    d.text((80, 230), "The world changes.", font=font(BOLD, 92), fill=(245, 245, 247))
    gradient_text(img, (80, 335), "Your agents should too.", font(BOLD, 92))
    d.text((80, 488), "Commit-time checks for AI agents. No stale writes, no full reruns.", font=font(REG, 30), fill=(161, 161, 166))
    d.text((80, 545), "Open source  ·  Runs on Docker or AWS", font=font(REG, 24), fill=(110, 110, 115))
    img.save(OUT / "og.png", optimize=True)


def make_icon(size):
    S = 512
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, S, S), radius=120, fill=(11, 11, 14, 255))
    ring = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring)
    rd.arc((140, 140, 372, 372), 200, 340, fill=(255, 255, 255, 255), width=40)
    rd.arc((140, 140, 372, 372), 20, 160, fill=(255, 255, 255, 255), width=40)
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for x in range(S):
        t = x / S
        a, b = (BLUE, VIOLET) if t < 0.5 else (VIOLET, TEAL)
        lt = t * 2 if t < 0.5 else (t - 0.5) * 2
        gd.line([(x, 0), (x, S)], fill=tuple(int(a[i] + (b[i] - a[i]) * lt) for i in range(3)) + (255,))
    img.paste(grad, (0, 0), ring)
    d.ellipse((220, 220, 292, 292), fill=(245, 245, 247, 255))
    return img.resize((size, size), Image.LANCZOS)


og()
make_icon(512).save(OUT / "icon-512.png", optimize=True)
print("wrote og.png and icon-512.png")
