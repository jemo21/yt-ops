"""Channel artwork: profile picture, banner and video watermark, per channel code.

GAF (Gullu & Friends) goes to data/files/brand/, GAD (Gullu Aur Dost) to data/files/brand/gad/.

Made once by the producer at start-up (see app.py) into data/files/brand/, so the owner can
download them from https://<domain>/files/brand/ and upload them in YouTube Studio.
Delete a file there and restart the producer to make it again.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

import thumbs

BANNER_W, BANNER_H = 2560, 1440
SAFE_W, SAFE_H = 1546, 423  # the part every device shows

TAGLINE = "Gentle bedtime stories for little ones"
SCHEDULE = "New stories every Tuesday & Friday"

# Per-channel words. Roman letters only: Pillow here has no Hindi text shaping.
CHANNELS = {
    "GAF": dict(sub="", brand="kids_en", title="Gullu & Friends", tagline=TAGLINE, schedule=SCHEDULE, ribbon=""),
    "GAD": dict(sub="gad", brand="kids_hi", title="Gullu Aur Dost", tagline="Pyaari Hindi kahaniyan, chhote bachchon ke liye",
                schedule="Nayi kahani har Ravivaar", ribbon="HINDI"),
}

BANNER_ART = (
    "Wide panoramic landscape for a children's bedtime-story channel banner. A calm village pond "
    "with big lotus leaves and pink lotus flowers, a giant friendly banyan tree on the far left and "
    "soft green hills on the far right, golden evening sky with pink and peach clouds, a few glowing "
    "fireflies. The whole middle of the picture is open sky and calm water with no objects, leaving "
    "a wide empty band for a title. Bright, warm 2D picture-book illustration with clean outlines, "
    "rich friendly colours, soft glowing light. No characters, no animals, no text, no letters"
)


def profile(cast, dest, ribbon="", brand="kids_en"):
    """800x800 picture: Gullu, the series lead (YouTube shows it as a circle).
    A ribbon (e.g. HINDI) is drawn low and centred so it stays inside the circle."""
    img = thumbs.cover(Image.open(cast["gullu"]).convert("RGB"), 800, 800)
    if ribbon:
        b = thumbs.BRAND[brand]
        d = ImageDraw.Draw(img)
        f = thumbs.font(84)
        w = d.textlength(ribbon, font=f)
        x0, y0 = (800 - w) / 2 - 44, 610
        d.rounded_rectangle((x0, y0, x0 + w + 88, y0 + 120), radius=60, fill=b["badge_fill"],
                            outline="white", width=8)
        d.text((400, y0 + 60), ribbon, font=f, fill="white", anchor="mm",
               stroke_width=4, stroke_fill=b["stroke"])
    img.save(dest, "PNG", optimize=True)


def watermark(cast, dest):
    """150x150 round Gullu sticker with a transparent corner, for video branding."""
    st = thumbs.avatar(cast["gullu"], 138, ring=6)
    out = Image.new("RGBA", (150, 150), (0, 0, 0, 0))
    out.alpha_composite(st, ((150 - st.width) // 2, (150 - st.height) // 2))
    out.save(dest, "PNG", optimize=True)


def banner(art_path, cast, dest, title="Gullu & Friends", tagline=TAGLINE, schedule=SCHEDULE, brand="kids_en"):
    TAGLINE, SCHEDULE = tagline, schedule  # noqa: N806
    b = thumbs.BRAND[brand]
    base = thumbs.cover(Image.open(art_path).convert("RGB"), BANNER_W, BANNER_H)

    # Soft band behind the safe area so the title reads on any sky.
    band = Image.new("L", (BANNER_W, BANNER_H), 0)
    top = (BANNER_H - SAFE_H) // 2
    ImageDraw.Draw(band).rounded_rectangle(
        ((BANNER_W - SAFE_W) // 2 - 40, top - 30, (BANNER_W + SAFE_W) // 2 + 40, top + SAFE_H + 30),
        radius=120, fill=120)
    band = band.filter(ImageFilter.GaussianBlur(60))
    base = Image.composite(Image.new("RGB", base.size, b["stroke"]), base, band)

    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    left = (BANNER_W - SAFE_W) // 2 + 30

    # Three cast stickers on the left of the safe area.
    size, ring, step = 200, 9, 140
    stickers = [thumbs.avatar(cast[s], size, ring) for s, _, _ in thumbs.CAST_ORDER if s in cast]
    sy = top + (SAFE_H - (size + ring * 2)) // 2
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    for i, st in enumerate(stickers):
        ImageDraw.Draw(shadow).ellipse((left + i * step + 6, sy + 12, left + i * step + st.width + 6,
                                        sy + 12 + st.height), fill=(0, 0, 0, 120))
    layer = Image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(10)), layer)
    for i, st in reversed(list(enumerate(stickers))):
        layer.alpha_composite(st, (left + i * step, sy))

    # Title, tagline and schedule to the right of the stickers.
    d = ImageDraw.Draw(layer)
    tx = left + (len(stickers) - 1) * step + size + ring * 2 + 60
    right = (BANNER_W + SAFE_W) // 2 - 20
    scale = 1.0
    while scale > 0.5:  # shrink the words until all of them fit inside the safe area
        tf, gf = thumbs.font(int(140 * scale)), thumbs.font(int(58 * scale), b"Bold")
        widest = max(d.textlength(title, font=tf), d.textlength(TAGLINE, font=gf) + 6)
        if tx + widest <= right:
            break
        scale -= 0.04
    d.text((tx, top + int(20 * scale)), title, font=tf, fill=b["text"],
           stroke_width=int(12 * scale), stroke_fill=b["stroke"])
    d.text((tx + 6, top + int(210 * scale)), TAGLINE, font=gf,
           fill=b["accent"], stroke_width=int(6 * scale), stroke_fill=b["stroke"])
    thumbs.pill(d, (tx + 6, top + int(305 * scale)), SCHEDULE, thumbs.font(int(44 * scale), b"Bold"),
                b["badge_fill"], pad=(30, 10))

    Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB").save(dest, "PNG", optimize=True)


# TIN (Things I Noticed): game history, Minecraft first (6 Dec 2026). Original voxel art, no game
# characters, logos or text in the pictures; the words are drawn here.
TIN_BANNER_ART = (
    "Wide cinematic panoramic landscape built entirely from small cubes, an original voxel-art world: on the far "
    "left a cosy blocky cave entrance glowing with warm torchlight, on the far right blocky mountains and a "
    "small glowing old computer on a rock, gentle sunset sky in teal, orange and violet. The whole middle third "
    "is open sky and soft distant hills with no objects, leaving a wide calm band for a title. Clean stylised 3D "
    "render, soft global illumination, rich colours. No people, no creatures, no text, no letters, no logos")
TIN_PROFILE_ART = (
    "Icon artwork: a big magnifying glass built from small cubes, its lens showing a tiny glowing blocky "
    "landscape, centred on a plain deep teal background, clean stylised voxel 3D render, bold and simple so it "
    "reads at small sizes. No people, no creatures, no text, no letters, no logos")


def tin_banner(art_path, dest):
    b = thumbs.BRAND["gta"]
    base = thumbs.cover(Image.open(art_path).convert("RGB"), BANNER_W, BANNER_H)
    band = Image.new("L", (BANNER_W, BANNER_H), 0)
    top = (BANNER_H - SAFE_H) // 2
    ImageDraw.Draw(band).rounded_rectangle(
        ((BANNER_W - SAFE_W) // 2 - 40, top - 30, (BANNER_W + SAFE_W) // 2 + 40, top + SAFE_H + 30),
        radius=120, fill=150)
    base = Image.composite(Image.new("RGB", base.size, b["stroke"]), base, band.filter(ImageFilter.GaussianBlur(60)))
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx = BANNER_W // 2
    title, tag, sched = ("Things I Noticed", "The true stories behind your favourite games",
                         "Shorts daily  ·  Documentaries Wed & Sat  ·  Sleep videos Sunday")
    scale = 1.0
    while scale > 0.5:
        tf, gf = thumbs.font(int(150 * scale)), thumbs.font(int(60 * scale), b"Bold")
        if max(d.textlength(title, font=tf), d.textlength(tag, font=gf)) <= SAFE_W - 80:
            break
        scale -= 0.04
    d.text((cx, top + int(95 * scale)), title, font=tf, fill=b["text"], anchor="mm",
           stroke_width=int(12 * scale), stroke_fill=b["stroke"])
    d.text((cx, top + int(225 * scale)), tag, font=gf, fill=b["accent"], anchor="mm",
           stroke_width=int(6 * scale), stroke_fill=b["stroke"])
    sf = thumbs.font(int(42 * scale), b"Bold")
    w = d.textlength(sched, font=sf)
    thumbs.pill(d, (cx - w / 2 - 30, top + int(300 * scale)), sched, sf, b["badge_fill"], pad=(30, 10))
    Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB").save(dest, "PNG", optimize=True)


def make_tin(out_dir, draw_art):
    out = Path(out_dir) / "brand" / "tin"
    out.mkdir(parents=True, exist_ok=True)
    made = []
    if not (out / "banner.png").exists():
        art = out / "banner-art.png"
        if not art.exists():
            draw_art(TIN_BANNER_ART, "16:9", art)
        tin_banner(art, out / "banner.png"); made.append("TIN banner.png")
    if not (out / "profile.png").exists():
        art = out / "profile-art.png"
        if not art.exists():
            draw_art(TIN_PROFILE_ART, "1:1", art)
        thumbs.cover(Image.open(art).convert("RGB"), 800, 800).save(out / "profile.png", "PNG", optimize=True)
        made.append("TIN profile.png")
    return made


def make_all(out_dir, cast, draw_art):
    """draw_art(prompt, aspect, dest) makes the banner background with the image model.
    The background is drawn once and shared by every channel."""
    root = Path(out_dir) / "brand"
    root.mkdir(parents=True, exist_ok=True)
    try:
        tin = make_tin(out_dir, draw_art)
    except Exception as e:  # TIN art never blocks the kids artwork
        print(f"[producer] TIN brand art failed: {e}", flush=True)
        tin = []
    if not all(k in cast for k in ("gullu", "jugnu", "daadi")):
        return tin
    art = root / "banner-art.png"
    made = []
    for code, c in CHANNELS.items():
        out = root / c["sub"] if c["sub"] else root
        out.mkdir(parents=True, exist_ok=True)
        if not (out / "profile.png").exists():
            profile(cast, out / "profile.png", c["ribbon"], c["brand"]); made.append(f"{code} profile.png")
        if not (out / "watermark.png").exists():
            watermark(cast, out / "watermark.png"); made.append(f"{code} watermark.png")
        if not (out / "banner.png").exists():
            if not art.exists():
                draw_art(BANNER_ART, "16:9", art)
            banner(art, cast, out / "banner.png", c["title"], c["tagline"], c["schedule"], c["brand"])
            made.append(f"{code} banner.png")
    return made + tin
