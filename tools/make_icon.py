"""Render the AgentBrowser icon: black glass tile with purple glow, two stepped white dashes."""
import math, sys
from PIL import Image, ImageDraw, ImageFilter, ImageChops

S = 1024  # render size; downscaled for each icon size
out_ico, preview = sys.argv[1], sys.argv[2]

def lerp(a, b, t): return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))

def linear_gradient(size, stops, angle_deg):
    """Gradient image along angle with color stops [(pos, rgb), ...]."""
    w, h = size
    g = Image.new("RGB", (256, 1))
    for x in range(256):
        t = x / 255
        for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
            if p0 <= t <= p1:
                g.putpixel((x, 0), lerp(c0, c1, (t - p0) / (p1 - p0 or 1))); break
    diag = int(math.hypot(w, h)) + 2
    g = g.resize((diag, diag)).rotate(angle_deg, resample=Image.BICUBIC)
    return g.crop(((diag - w) // 2, (diag - h) // 2, (diag - w) // 2 + w, (diag - h) // 2 + h))

def radial(size, center, radius, color, alpha_max):
    w, h = size
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    steps = 60
    for i in range(steps):
        r = radius * (1 - i / steps)
        a = int(alpha_max * (i / steps) ** 1.6)
        d.ellipse([center[0] - r, center[1] - r, center[0] + r, center[1] + r], fill=a)
    layer = Image.new("RGBA", (w, h), color + (0,)); layer.putalpha(m.filter(ImageFilter.GaussianBlur(radius * 0.08)))
    return layer

def squircle_mask(size, inset, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([inset, inset, size - inset, size - inset], radius=radius, fill=255)
    return m

img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
tile = squircle_mask(S, 40, 230)

# 1. Base: deep black with a faint violet cast toward the bottom.
base = linear_gradient((S, S), [(0, (22, 14, 34)), (0.55, (9, 6, 14)), (1, (4, 3, 8))], 90)
img.paste(base, (0, 0), tile)
# 2. Ambient purple glow, top-left and bottom-right.
for layer in (radial((S, S), (300, 260), 520, (124, 58, 237), 140),
              radial((S, S), (800, 820), 420, (192, 38, 211), 90)):
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), tile))
    img = Image.alpha_composite(img, layer)

# 3. Foreground: two slanted white dashes, stepped like  /===/ over /===/ .
L, SL, H, GAP = 270, 76, 132, 44        # dash length, slant, height, vertical gap
width = 2 * L + 2 * SL + round(SL * GAP / H)
x0 = (S - width) // 2
y_bot_b, y_bot_t = S // 2 + GAP // 2 + H, S // 2 + GAP // 2
y_top_b, y_top_t = S // 2 - GAP // 2, S // 2 - GAP // 2 - H
x1 = x0 + L + SL + round(SL * GAP / H)  # top dash continues the bottom dash's slant line
def dash(x, yb, yt):
    return [(x, yb), (x + L, yb), (x + L + SL, yt), (x + SL, yt)]
dm = Image.new("L", (S, S), 0)
d = ImageDraw.Draw(dm)
d.polygon(dash(x0, y_bot_b, y_bot_t), fill=255)
d.polygon(dash(x1, y_top_b, y_top_t), fill=255)
dm = dm.filter(ImageFilter.GaussianBlur(9)).point(lambda v: 255 if v > 128 else 0)  # round corners
dm = dm.filter(ImageFilter.GaussianBlur(1.2))                                         # anti-alias
# purple bloom + soft white halo behind the dashes
for color, blur, k in (((147, 51, 234), 60, 0.95), ((216, 180, 254), 22, 0.55)):
    g = Image.new("RGBA", (S, S), color + (0,))
    g.putalpha(dm.filter(ImageFilter.GaussianBlur(blur)).point(lambda v, k=k: int(v * k)))
    img = Image.alpha_composite(img, g)
fill = linear_gradient((S, S), [(0, (255, 255, 255)), (0.55, (250, 247, 255)), (1, (225, 214, 254))], 90).convert("RGBA")
fill.putalpha(dm)
img = Image.alpha_composite(img, fill)

# 6. Glass rim: thin light edge, brighter at top.
rim = Image.new("L", (S, S), 0)
ImageDraw.Draw(rim).rounded_rectangle([42, 42, S - 42, S - 42], radius=228, outline=255, width=5)
fade = linear_gradient((S, S), [(0, (150,)*3), (0.5, (40,)*3), (1, (20,)*3)], 90).convert("L")
rl = Image.new("RGBA", (S, S), (216, 180, 254, 0)); rl.putalpha(ImageChops.multiply(rim, fade))
img = Image.alpha_composite(img, rl)

# Export: each size downscaled separately for crisp small icons.
sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
frames = [img.resize((n, n), Image.LANCZOS) for n in sizes]
frames[-1].save(out_ico, format="ICO", sizes=[(n, n) for n in sizes], append_images=frames[:-1])
img.resize((512, 512), Image.LANCZOS).save(out_ico.replace(".ico", ".png"))

# Preview sheet: large + small sizes on dark and light backgrounds.
sheet = Image.new("RGB", (1000, 560), (32, 32, 36))
ImageDraw.Draw(sheet).rectangle([0, 420, 1000, 560], fill=(243, 243, 246))
sheet.paste(img.resize((400, 400), Image.LANCZOS), (10, 10), img.resize((400, 400), Image.LANCZOS))
x = 440
for n in (128, 64, 48, 32, 24, 16):
    f = img.resize((n, n), Image.LANCZOS)
    sheet.paste(f, (x, 200 - n // 2), f); sheet.paste(f, (x, 490 - n // 2), f); x += n + 30
sheet.save(preview)
