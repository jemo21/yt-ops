"""Thumbnail design for the kids channel: bright character art plus a branded text layer.

The picture comes from the image model (no text in it); the words, the channel badge
and the tag are drawn here, so every thumbnail has the same readable, on-brand layout.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT = Path(__file__).with_name("fonts") / "Baloo2.ttf"
W, H = 1280, 720

# Art direction for the image model. Bright and friendly for kids, calm and trustworthy for parents.
KIDS_THUMB_STYLE = (
    "Thumbnail illustration for a children's bedtime story. Bright, cheerful 2D picture-book art "
    "with clean outlines, vivid saturated colours, strong contrast and a warm glowing light. "
    "The main character is big and close to the camera, filling about half of the frame, with a "
    "large, clear, friendly expression and eyes looking at the viewer. One simple story object at "
    "most. Character placed in the right half of the image; the left 40% is a calm, softly blurred, "
    "empty background with no objects. Night scenes use deep blue with warm golden glow, never dark "
    "or scary. No text, no letters, no numbers, no logos, no border"
)

CAST_PORTRAIT = (
    "Character portrait sticker for a children's picture-book series: {desc}. Head and shoulders, "
    "centred, facing the viewer with a big happy friendly smile, bright cheerful 2D picture-book "
    "art with clean outlines, vivid colours, soft warm light, plain solid {bg} background. "
    "Only this one character. No text, no letters, no border"
)
CAST_ORDER = [("gullu", "Gullu", "light sky blue"), ("jugnu", "Jugnu", "soft lilac"),
              ("daadi", "Granny Tortoise", "pale mint green")]
# Other names a character goes by (the Hindi-Urdu channel calls Granny Tortoise "Daadi Kachhua").
CAST_ALIASES = {"daadi": ["Daadi Kachhua", "Daadi", "Granny"]}


def names_in(prompt):
    """Cast slugs mentioned in a prompt, by name or alias."""
    return [slug for slug, name, _ in CAST_ORDER
            if any(n in prompt for n in [name] + CAST_ALIASES.get(slug, []))]

BRAND = {
    "kids_en": {"badge": "Gullu & Friends", "tag": {"long": "BEDTIME STORY", "short": "STORY SHORT"},
                "badge_fill": (255, 107, 74), "tag_fill": (38, 166, 154),
                "text": (255, 255, 255), "accent": (255, 214, 64), "stroke": (36, 22, 84)},
}
# TIN (board value "gta"): game history, Minecraft first. Voxel art, bold words, dark outline.
BRAND["gta"] = {"badge": "Things I Noticed",
                "tag": {"long": "GAME HISTORY", "short": "DID YOU KNOW", "sleep": "FALL ASLEEP TO"},
                "badge_fill": (46, 125, 50), "tag_fill": (25, 118, 210),
                "text": (255, 255, 255), "accent": (255, 202, 40), "stroke": (18, 18, 28)}
TIN_THUMB_STYLE = (
    "YouTube thumbnail art for a gaming-history documentary channel. Original voxel-art 3D render where "
    "everything is built from small cubes, dramatic cinematic lighting, vivid saturated colours, strong contrast. "
    "ONE clear subject, big and close, in the right half of the image; the left 40% is a calm, darker, softly "
    "blurred background with nothing in it. Any person is a faceless blocky figure with no facial features. "
    "Not a screenshot of any real game, no real game characters or mascots. No text, letters, numbers, logos "
    "or border")
# Thumbnail words stay in Roman letters: Devanagari needs text shaping this renderer does not have.
BRAND["kids_hi"] = dict(BRAND["kids_en"], badge="Gullu Aur Dost",
                        tag={"long": "HINDI KAHANI", "short": "KAHANI SHORT"})


def font(size, weight=b"ExtraBold"):
    f = ImageFont.truetype(str(FONT), size)
    try:
        f.set_variation_by_name(weight)
    except Exception:
        pass
    return f


def cover(img, w=W, h=H):
    """Scale and centre-crop to exactly w x h."""
    scale = max(w / img.width, h / img.height)
    img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    x, y = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((x, y, x + w, y + h))


def fit_lines(draw, words, max_w, max_lines=2, start=190, low=96):
    """Split up to 3 words into 1-2 lines at the largest size that fits max_w."""
    words = words.split()
    options = [[" ".join(words)]]
    if len(words) > 1:
        for i in range(1, len(words)):
            options.append([" ".join(words[:i]), " ".join(words[i:])])
    for size in range(start, low - 1, -6):
        f = font(size)
        best = None
        for lines in options:
            if len(lines) > max_lines:
                continue
            widest = max(draw.textlength(l, font=f) for l in lines)
            if widest <= max_w and (best is None or widest < best[1]):
                best = (lines, widest)
        if best:
            return best[0], f
    return [" ".join(words)], font(low)


def pill(draw, xy, text, f, fill, fg=(255, 255, 255), pad=(26, 10)):
    x, y = xy
    tw = draw.textlength(text, font=f)
    asc, desc = f.getmetrics()
    h = asc + desc + pad[1] * 2
    draw.rounded_rectangle((x, y, x + tw + pad[0] * 2, y + h), radius=h // 2, fill=fill)
    draw.text((x + pad[0], y + pad[1] - 2), text, font=f, fill=fg)
    return h


def avatar(path, size, ring=6, ring_fill=(255, 255, 255)):
    """Round sticker of a cast portrait with a white ring."""
    img = cover(Image.open(path).convert("RGB"), size, size)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    out = Image.new("RGBA", (size + ring * 2, size + ring * 2), (0, 0, 0, 0))
    ImageDraw.Draw(out).ellipse((0, 0, size + ring * 2 - 1, size + ring * 2 - 1), fill=ring_fill)
    out.paste(img, (ring, ring), mask)
    return out


def design(art_path, dest, words, channel="kids_en", fmt="long", cast=()):
    """Compose the final 1280x720 thumbnail from the model's art and up to 3 words.
    cast: portrait files of the series characters, shown as round stickers beside the badge."""
    b = BRAND.get(channel, BRAND["kids_en"])
    base = cover(Image.open(art_path).convert("RGB"))

    # Soft shade behind the words so they stay readable on any background.
    shade = Image.new("L", (W, H), 0)
    sd = ImageDraw.Draw(shade)
    for x in range(int(W * 0.62)):
        sd.line([(x, 0), (x, H)], fill=int(150 * (1 - x / (W * 0.62)) ** 1.6))
    shade = shade.filter(ImageFilter.GaussianBlur(30))
    base = Image.composite(Image.new("RGB", (W, H), b["stroke"]), base, shade)

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    margin = 56

    # Cast stickers + channel badge, top left: the same every time so families recognise the series.
    x = margin
    size, ring, step = 108, 6, 82
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    stickers = [avatar(c, size, ring) for c in cast if c and Path(c).exists()]
    for i, st in enumerate(stickers):
        ImageDraw.Draw(shadow).ellipse((x + i * step + 3, 34 + 6, x + i * step + st.width + 3, 34 + 6 + st.height),
                                       fill=(0, 0, 0, 110))
    layer = Image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(6)), layer)
    for i, st in reversed(list(enumerate(stickers))):  # first character drawn on top
        layer.alpha_composite(st, (x + i * step, 34))
    d = ImageDraw.Draw(layer)
    if stickers:
        x += (len(stickers) - 1) * step + size + ring * 2 + 14
    bf = font(40, b"Bold")
    asc, desc = bf.getmetrics()
    pill(d, (x, 34 + (size + ring * 2 - (asc + desc + 20)) // 2), b["badge"], bf, b["badge_fill"])

    # Title words: big, outlined, last line in the accent colour.
    words = (words or "").strip()
    if words:
        lines, f = fit_lines(d, words, max_w=W * 0.5 - margin)
        top, bottom = f.getbbox("Hgy")[1], f.getbbox("Hgy")[3]
        line_h = int((bottom - top) * 1.02)
        total = line_h * len(lines)
        y = (H - total) // 2 - top + 8
        stroke = max(8, f.size // 14)
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sdw = ImageDraw.Draw(shadow)
        for i, line in enumerate(lines):
            yy = y + i * line_h
            sdw.text((margin + 6, yy + 10), line, font=f, fill=(0, 0, 0, 150),
                     stroke_width=stroke, stroke_fill=(0, 0, 0, 150))
        layer = Image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(8)), layer)
        d = ImageDraw.Draw(layer)
        for i, line in enumerate(lines):
            colour = b["accent"] if (i == len(lines) - 1 and len(lines) > 1) else b["text"]
            d.text((margin, y + i * line_h), line, font=f, fill=colour,
                   stroke_width=stroke, stroke_fill=b["stroke"])

    # Format tag, bottom left.
    tag = b["tag"].get(fmt, "")
    if tag:
        tf = font(34, b"Bold")
        asc, desc = tf.getmetrics()
        pill(d, (margin, H - 44 - (asc + desc + 20)), tag, tf, b["tag_fill"])

    out = Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")
    out.save(dest, "PNG", optimize=True)
    return dest
