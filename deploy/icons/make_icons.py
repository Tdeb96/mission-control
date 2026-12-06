"""App icons in Mission Control's style: aurora on deep navy, a glass ring, a yellow core."""
import math, sys
from PIL import Image, ImageDraw, ImageFilter

S = 1024

def aurora():
    img = Image.new("RGB", (S, S), (5, 8, 15))
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(glow)
    for (cx, cy, rx, ry, col) in [
        (180, 140, 520, 400, (14, 116, 144, 230)),    # teal, top left
        (900, 180, 470, 380, (67, 56, 202, 220)),     # indigo, top right
        (520, 1020, 560, 380, (15, 118, 110, 190)),   # green-teal, bottom
        (920, 900, 300, 260, (124, 58, 237, 150)),    # violet, bottom right
    ]:
        d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=col)
    glow = glow.filter(ImageFilter.GaussianBlur(150))
    img.paste(glow, (0, 0), glow)
    # a soft ribbon of light across the top third
    rib = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(rib).ellipse([-200, 250, S + 200, 430], fill=(103, 232, 249, 70))
    rib = rib.rotate(-9, resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(45))
    img.paste(rib, (0, 0), rib)
    return img

def glow_layer(draw_fn, blur):
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(layer))
    return layer.filter(ImageFilter.GaussianBlur(blur))

def mission_control():
    img = aurora().convert("RGBA")
    c, r, w = S / 2, 300, 58
    box = [c - r, c - r, c + r, c + r]
    # glass disc behind the ring
    disc = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(disc).ellipse([c - r - 70, c - r - 70, c + r + 70, c + r + 70], fill=(255, 255, 255, 22), outline=(255, 255, 255, 60), width=4)
    img.alpha_composite(disc)
    # faint full track + bright 3/4 arc (a gauge / status ring), with glow
    track = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(track).ellipse(box, outline=(255, 255, 255, 50), width=w)
    img.alpha_composite(track)
    arc = lambda d: d.arc(box, start=-90, end=180, fill=(56, 189, 248, 255), width=w)
    img.alpha_composite(glow_layer(arc, 28))
    sharp = Image.new("RGBA", (S, S), (0, 0, 0, 0)); arc(ImageDraw.Draw(sharp)); img.alpha_composite(sharp)
    # rounded arc ends
    for ang in (-90, 180):
        rr = r - w / 2   # PIL draws the stroke inside the box: its centre line is r - w/2
        x, y = c + rr * math.cos(math.radians(ang)), c + rr * math.sin(math.radians(ang))
        ImageDraw.Draw(img).ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=(56, 189, 248, 255))
    # the yellow core, glowing
    core = lambda d: d.ellipse([c - 92, c - 92, c + 92, c + 92], fill=(250, 204, 21, 255))
    img.alpha_composite(glow_layer(core, 40))
    sharp = Image.new("RGBA", (S, S), (0, 0, 0, 0)); core(ImageDraw.Draw(sharp)); img.alpha_composite(sharp)
    return img.convert("RGB")

def reader():
    img = aurora().convert("RGBA")
    c = S / 2
    # glass disc
    disc = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(disc).ellipse([c - 370, c - 370, c + 370, c + 370], fill=(255, 255, 255, 22), outline=(255, 255, 255, 60), width=4)
    img.alpha_composite(disc)
    # an open book: two slightly tilted pages meeting at the spine
    def book(d, fill):
        d.polygon([(c - 14, 380), (c - 300, 330), (c - 300, 690), (c - 14, 740)], fill=fill)
        d.polygon([(c + 14, 380), (c + 300, 330), (c + 300, 690), (c + 14, 740)], fill=fill)
    img.alpha_composite(glow_layer(lambda d: book(d, (255, 255, 255, 140)), 30))
    pages = Image.new("RGBA", (S, S), (0, 0, 0, 0)); book(ImageDraw.Draw(pages), (243, 246, 251, 255)); img.alpha_composite(pages)
    # text lines on the pages
    lines = Image.new("RGBA", (S, S), (0, 0, 0, 0)); d = ImageDraw.Draw(lines)
    for i in range(5):
        y = 420 + i * 58
        d.line([(c - 250, y - 22), (c - 60, y + 10)], fill=(30, 41, 70, 120), width=13)
        d.line([(c + 60, y + 10), (c + 250, y - 22)], fill=(30, 41, 70, 120), width=13)
    img.alpha_composite(lines)
    # yellow bookmark ribbon on the right page
    rib = lambda d: d.polygon([(c + 170, 318), (c + 232, 306), (c + 232, 470), (c + 201, 440), (c + 170, 476)], fill=(250, 204, 21, 255))
    img.alpha_composite(glow_layer(rib, 22))
    sharp = Image.new("RGBA", (S, S), (0, 0, 0, 0)); rib(ImageDraw.Draw(sharp)); img.alpha_composite(sharp)
    return img.convert("RGB")

for name, fn in [("mc", mission_control), ("reader", reader)]:
    big = fn()
    big.save(f"{name}-1024.png")
    for size in (512, 192, 180):
        big.resize((size, size), Image.LANCZOS).save(f"{name}-{size}.png", optimize=True)
print("ok")
