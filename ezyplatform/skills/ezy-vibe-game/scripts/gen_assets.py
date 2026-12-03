#!/usr/bin/env python3
import argparse
import json
import math
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFilter
except ImportError:
    print("NEED pillow: python3 -m venv tools/.venv && tools/.venv/bin/pip install Pillow, then run with tools/.venv/bin/python")
    sys.exit(3)

SCALE = 2


def rgba(color, alpha=255):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4)) + (alpha,)


def shade(color, factor):
    r, g, b, a = rgba(color) if isinstance(color, str) else color
    f = (lambda c: max(0, min(255, int(c * factor)))) if factor < 1 else (lambda c: int(c + (255 - c) * (factor - 1)))
    return (f(r), f(g), f(b), a)


def canvas(w, h, color=None):
    return Image.new("RGBA", (w * SCALE, h * SCALE), rgba(color) if color else (0, 0, 0, 0))


def finish(img):
    return img.resize((img.width // SCALE, img.height // SCALE), Image.LANCZOS)


def drop_shadow(img, offset=(0, 3), blur=3, alpha=90):
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    mask = img.split()[3].point(lambda a: alpha if a > 0 else 0)
    shadow.paste((0, 0, 0, 255), (offset[0] * SCALE, offset[1] * SCALE), mask)
    shadow = shadow.filter(ImageFilter.GaussianBlur(blur * SCALE))
    return Image.alpha_composite(shadow, img)


def ball(size, color, outline="#1b1b2f", highlight=True):
    img = canvas(size, size)
    d = ImageDraw.Draw(img)
    s, o = size * SCALE, max(2, size // 12) * SCALE
    d.ellipse([o, o, s - o, s - o], fill=rgba(color), outline=rgba(outline), width=o)
    for i in range(6):
        k = 1 - i / 6
        inset = o + int(s * 0.12) + i * SCALE
        d.ellipse([inset, inset, s - inset - int(s * 0.25 * k), s - inset - int(s * 0.25 * k)],
                  fill=shade(color, 1 + 0.06 * (6 - i)) if highlight else None)
    return drop_shadow(img)


def panel(w, h, color, outline="#1b1b2f", radius=10):
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    o = 2 * SCALE
    box = [o, o, w * SCALE - o, h * SCALE - o]
    d.rounded_rectangle(box, radius * SCALE, fill=rgba(color), outline=rgba(outline), width=o)
    d.rounded_rectangle([box[0] + o * 2, box[1] + o * 2, box[2] - o * 2, box[1] + (box[3] - box[1]) // 2],
                        radius * SCALE, fill=shade(color, 1.18))
    return drop_shadow(img)


def polygon_sprite(size, points, color, outline="#1b1b2f"):
    img = canvas(size, size)
    d = ImageDraw.Draw(img)
    pts = [(x * size * SCALE, y * size * SCALE) for x, y in points]
    d.polygon(pts, fill=rgba(color), outline=rgba(outline), width=max(2, size // 16) * SCALE)
    return drop_shadow(img)


def gradient(w, h, top, bottom, noise=0):
    img = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(img)
    a, b = rgba(top), rgba(bottom)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(4)))
    if noise:
        px = img.load()
        for y in range(0, h, 2):
            for x in range(0, w, 2):
                n = int((math.sin(x * 12.9898 + y * 78.233) * 43758.5453) % 1 * noise) - noise // 2
                r, g, bb, al = px[x, y]
                px[x, y] = (max(0, min(255, r + n)), max(0, min(255, g + n)), max(0, min(255, bb + n)), al)
    return img


def tile(size, base, line, pattern="grass"):
    img = Image.new("RGBA", (size, size), rgba(base))
    d = ImageDraw.Draw(img)
    if pattern == "grid":
        d.rectangle([0, 0, size - 1, size - 1], outline=rgba(line))
    else:
        for i in range(size // 4):
            x = int((math.sin(i * 91.7) * 0.5 + 0.5) * size)
            y = int((math.cos(i * 37.3) * 0.5 + 0.5) * size)
            d.line([(x, y), (x + 1, y - 3)], fill=rgba(line))
    return img


def atlas(frames, path, columns=8, padding=2):
    w = max(f.width for f in frames.values()) + padding
    h = max(f.height for f in frames.values()) + padding
    rows = math.ceil(len(frames) / columns)
    sheet = Image.new("RGBA", (w * min(columns, len(frames)), h * rows), (0, 0, 0, 0))
    meta = {}
    for i, (name, frame) in enumerate(frames.items()):
        x, y = (i % columns) * w, (i // columns) * h
        sheet.paste(frame, (x, y))
        meta[name] = {"x": x, "y": y, "w": frame.width, "h": frame.height}
    sheet.save(path)
    Path(path).with_suffix(".json").write_text(json.dumps({"image": Path(path).name, "frames": meta}, indent=2))
    return path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="assets")
    args = p.parse_args()
    out = Path(args.out)
    (out / "sprites").mkdir(parents=True, exist_ok=True)
    (out / "ui").mkdir(parents=True, exist_ok=True)

    palette = {"player": "#4fc3f7", "enemy": "#ef5350", "pickup": "#ffd54f", "ui": "#5c6bc0",
               "sky_top": "#1a237e", "sky_bottom": "#4a148c", "ground": "#2e7d32", "ground_line": "#1b5e20"}

    frames = {
        "player": finish(ball(64, palette["player"])),
        "enemy": finish(polygon_sprite(64, [(0.5, 0.08), (0.92, 0.85), (0.08, 0.85)], palette["enemy"])),
        "pickup": finish(polygon_sprite(48, [(0.5, 0.05), (0.62, 0.38), (0.95, 0.4), (0.7, 0.62), (0.8, 0.95),
                                             (0.5, 0.76), (0.2, 0.95), (0.3, 0.62), (0.05, 0.4), (0.38, 0.38)],
                                        palette["pickup"])),
    }
    atlas(frames, out / "sprites" / "sprites.png")
    gradient(1280, 720, palette["sky_top"], palette["sky_bottom"], noise=10).save(out / "sprites" / "background.png")
    tile(64, palette["ground"], palette["ground_line"]).save(out / "sprites" / "ground.png")
    finish(panel(240, 72, palette["ui"])).save(out / "ui" / "button.png")
    finish(panel(480, 320, "#263238")).save(out / "ui" / "panel.png")
    print(f"RESULT_ASSETS={out.resolve()}")


if __name__ == "__main__":
    main()
