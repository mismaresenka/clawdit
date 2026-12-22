"""Caption fonts, font matching and caption rendering.

match_font_lines(): renders each caption line in every bundled font and keeps the font whose letter
shapes best match the reference's glyph masks (stroke weight, width and letterforms).
render(): draws a caption block - one or more lines, optional plate(s), outline and shadow - to a
transparent PNG at output scale, with every line placed and sized as in the reference.
"""
import os, io, unicodedata
import numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(HERE, "fonts")

# Open-licence fonts bundled in fonts/ (licences in fonts/licenses/). To add one: drop the file in
# fonts/ and add an entry here; match_font_lines() then considers it automatically.
FONTS = [
    # condensed / sans
    dict(name="Barlow Condensed Regular", path="BarlowCondensed-Regular.woff"),
    dict(name="Barlow Condensed Medium", path="BarlowCondensed-Medium.woff"),
    dict(name="Inter SemiBold", path="Inter-SemiBold.otf"),
    dict(name="Inter Bold", path="Inter-Bold.otf"),
    dict(name="Montserrat SemiBold", path="Montserrat-VF.ttf", axes={"Weight": 600}),
    dict(name="Montserrat Bold", path="Montserrat-VF.ttf", axes={"Weight": 700}),
    dict(name="DM Sans Bold", path="DMSans-VF.ttf", axes={"Weight": 700, "Optical size": 14}),
    dict(name="Roboto Medium", path="Roboto-VF.ttf", axes={"Weight": 500, "Width": 100}),
    dict(name="Roboto Bold", path="Roboto-VF.ttf", axes={"Weight": 700, "Width": 100}),
    dict(name="Open Sans Bold", path="OpenSans-VF.ttf", axes={"Weight": 700, "Width": 100}),
    # display
    dict(name="Anton", path="Anton-Regular.ttf"),
    dict(name="Archivo Black", path="ArchivoBlack-Regular.ttf"),
    # serif
    dict(name="Fraunces Bold", path="Fraunces-Bold.woff"),
    dict(name="Fraunces Black", path="Fraunces-Black.woff"),
    dict(name="Merriweather Black", path="Merriweather-Black.woff"),
    dict(name="Source Serif 4 Black", path="SourceSerif4-Black.woff"),
    dict(name="Playfair Display Black", path="PlayfairDisplay-Black.woff"),
    dict(name="DM Serif Display", path="DMSerifDisplay-Regular.woff"),
    dict(name="Young Serif", path="YoungSerif-Regular.woff"),
    dict(name="Abril Fatface", path="AbrilFatface-Regular.woff"),
    # typewriter
    dict(name="Courier Prime Bold", path="CourierPrime-Bold.woff"),
]
DEFAULT_FONT = FONTS[0]


def font_path(spec):
    p = spec["path"]
    return p if os.path.isabs(p) else os.path.join(FONT_DIR, p)


# Colour emoji come from the system's emoji font; none of the bundled fonts has emoji.
EMOJI_FONTS = [os.environ.get("CAPTION_EMOJI_FONT", ""), "C:/Windows/Fonts/seguiemj.ttf",
               "/System/Library/Fonts/Apple Color Emoji.ttc", "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"]


def _is_emoji(ch):
    return (unicodedata.category(ch) == "So" and ord(ch) >= 0x2190) or ch in "\u200d\u20e3" or "\U0001F3FB" <= ch <= "\U0001F3FF"   # not ° © ® ™


def _runs(text):
    """(is_emoji, text) runs. Variation selectors are dropped: without a shaping engine Pillow gives
    them a full advance. Multi-part emoji in a run are joined by _emoji_glyph."""
    out = []
    for ch in text:
        if "\ufe00" <= ch <= "\ufe0f": continue
        e = _is_emoji(ch)
        if out and out[-1][0] == e: out[-1][1] += ch
        else: out.append([e, ch])
    return out


def emoji_font(size):
    """The emoji font for `size`; .scale is how much to scale what it draws (1 for scalable fonts)."""
    for p in EMOJI_FONTS:
        if p and os.path.exists(p):
            for s in (size, 160, 109):   # bitmap emoji fonts load only at their strike sizes (Apple tops out at 160, Noto is 109)
                try: ef = ImageFont.truetype(p, s)
                except OSError: continue
                ef.scale = size / s
                return ef
    return None


def _clusters(run):
    """An emoji run split into what shows as one emoji each: a base with its skin tone, keycap and
    ZWJ-joined parts, or two regional indicators (a flag)."""
    flag = lambda c: "\U0001F1E6" <= c <= "\U0001F1FF"
    out = []
    for ch in run:
        if out and (ch in "\u200d\u20e3" or "\U0001F3FB" <= ch <= "\U0001F3FF" or out[-1].endswith("\u200d")
                    or (flag(ch) and len(out[-1]) == 1 and flag(out[-1]))):
            out[-1] += ch
        else: out.append(ch)
    return out


_SBIX, _GLYPHS = {}, {}
CELL = "\U0001F600"   # a joined emoji takes a plain emoji's cell (its first part alone may draw nothing, e.g. half a flag)


def _emoji_glyph(path, cluster):
    """A multi-part emoji (ZWJ sequence like 🤦‍♀️, skin tone, flag) as Apple's emoji font draws it, looked
    up by its glyph name (u1F926.0.W, u1F44D.3, u1F3F3_u1F308) because Pillow can't shape the sequence.
    None when that isn't possible (single emoji, no fontTools, another emoji font, unknown sequence)."""
    if len(cluster) < 2: return None
    if (path, cluster) in _GLYPHS: return _GLYPHS[path, cluster]
    if path not in _SBIX:
        try:
            from fontTools.ttLib import TTFont
            tt = TTFont(path, fontNumber=0, lazy=True)
            _SBIX[path] = (tt, set(tt.getGlyphOrder()), max(tt["sbix"].strikes))
        except Exception: _SBIX[path] = None
    img = None
    if _SBIX[path]:
        tt, names, strike = _SBIX[path]
        tone = next((ord(c) - 0x1F3FA for c in cluster if "\U0001F3FB" <= c <= "\U0001F3FF"), 0)
        cps = [ord(c) for c in cluster if c != "\u200d" and not "\U0001F3FB" <= c <= "\U0001F3FF"]
        j = lambda cs: "_".join("u%04X" % c for c in cs)
        cand = ["%s.%d.%s" % (j(cps[:-1]), tone, "W" if cps[-1] == 0x2640 else "M")] if len(cps) > 1 and cps[-1] in (0x2640, 0x2642) else []
        cand += ["%s.%d" % (j(cps), tone), j(cps)]
        name = next((n for n in cand if n in names), None)
        g = tt["sbix"].strikes[strike].glyphs.get(name) if name else None
        if g is not None and g.graphicType == "png ": img = Image.open(io.BytesIO(g.imageData)).convert("RGBA")
    _GLYPHS[path, cluster] = img
    return img


def _emoji_advance(ef, cluster):
    return ef.getlength(CELL if _emoji_glyph(ef.path, cluster) is not None else cluster) * ef.scale


def _line_width(text, f, ef):
    """Advance width of a line with emoji; emoji are dropped when there is no emoji font (never tofu)."""
    return sum(sum(_emoji_advance(ef, c) for c in _clusters(r)) if e else f.getlength(r) for e, r in _runs(text) if ef or not e)


def _draw_line(img, pos, text, f, ef, fill, kw, emoji=True):
    draw = ImageDraw.Draw(img)
    if not any(_is_emoji(c) for c in text):
        return draw.text(pos, text, fill=fill, **kw)
    x = pos[0]
    for e, r in _runs(text):
        if e and ef is None: continue
        if e:
            for c in _clusters(r):
                if emoji:   # drawn at the font's own size, then scaled to the caption's
                    joined = _emoji_glyph(ef.path, c)
                    l, t, rr, b = ef.getbbox(CELL if joined is not None else c, anchor="ls")
                    if joined is not None: g = joined.resize((rr - l, b - t), Image.LANCZOS)   # the joined glyph in a plain emoji's box
                    else:
                        g = Image.new("RGBA", (rr - l, b - t), (0, 0, 0, 0))
                        ImageDraw.Draw(g).text((-l, -t), c, font=ef, anchor="ls", embedded_color=True)
                    g = g.resize((max(1, round(g.width * ef.scale)), max(1, round(g.height * ef.scale))), Image.LANCZOS)
                    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
                    over.paste(g, (round(x + l * ef.scale), round(pos[1] + t * ef.scale)))   # paste clips at the edges
                    img.alpha_composite(over)
                x += _emoji_advance(ef, c)
        else: draw.text((x, pos[1]), r, fill=fill, **kw); x += f.getlength(r)


def load_font(spec, size):
    f = ImageFont.truetype(font_path(spec), size)
    if spec.get("axes"):
        axes = f.get_variation_axes()
        names = [a["name"].decode() if isinstance(a["name"], bytes) else a["name"] for a in axes]
        f.set_variation_by_axes([spec["axes"].get(n, a["default"]) for n, a in zip(names, axes)])
    return f


def text_mask(text, spec, size=120):
    """Tight binary mask of the rendered text."""
    f = load_font(spec, size)
    l, t, r, b = f.getbbox(text, anchor="ls")
    img = Image.new("L", (r - l + 8, b - t + 8), 0)
    ImageDraw.Draw(img).text((4 - l, 4 - t), text, font=f, fill=255, anchor="ls")
    a = np.array(img) > 127
    ys, xs = np.where(a)
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1] if len(ys) else a


def _score(text, spec, ref):
    rh, rw = ref.shape; k = np.ones((3, 3), np.uint8)
    m = text_mask(text, spec)
    ar = np.log((m.shape[1] / m.shape[0]) / (rw / rh))
    r = cv2.resize(m.astype(np.uint8) * 255, (rw, rh), interpolation=cv2.INTER_AREA) > 127
    dref = cv2.dilate(ref.astype(np.uint8), k) > 0
    dr = cv2.dilate(r.astype(np.uint8), k) > 0
    prec = (r & dref).sum() / max(1, r.sum()); rec = (ref & dr).sum() / max(1, ref.sum())
    ink = np.log(max(1, r.sum()) / max(1, ref.sum()))          # stroke weight
    f = 2 * prec * rec / max(1e-6, prec + rec)
    return float(f - 1.5 * abs(ar) - 0.5 * abs(ink))


def match_font_lines(lines):
    """lines: [(text, glyph mask)] of one caption. Returns (best font spec, [(score, name)])."""
    scores = []
    for spec in FONTS:
        try:
            vals = [(_score(t, spec, m > 0), m.shape[1]) for t, m in lines if t.strip() and m.size]
        except Exception:
            continue
        if vals:
            scores.append((round(sum(v * w for v, w in vals) / sum(w for _, w in vals), 3), spec["name"]))
    scores.sort(reverse=True)
    best = next(s for s in FONTS if s["name"] == scores[0][1]) if scores else DEFAULT_FONT
    return best, scores


def match_font(text, glyph_mask):
    return match_font_lines([(text, glyph_mask)])


def _size_for_width(font, text, target_w, target_h=None):
    """Largest size whose line is at most target_w wide (and its text at most target_h tall)."""
    lo, hi = 4, 800
    while lo < hi:
        mid = (lo + hi + 1) // 2
        f = load_font(font, mid)
        l, t, r, b = f.getbbox("".join(r_ for e, r_ in _runs(text) if not e) or "x", anchor="ls")
        w = _line_width(text, f, emoji_font(mid)) if any(_is_emoji(c) for c in text) else r - l
        if w <= target_w and (target_h is None or b - t <= target_h): lo = mid
        else: hi = mid - 1
    return lo


def centred(lines, ref_style):
    """Centred lines share one centre: OCR's box for one line can be off by a few pixels (a speck, a cut letter)."""
    if ref_style.get("align", "center") != "center" or ref_style.get("plate") or len(lines) < 2: return lines   # boxed lines follow their plates
    cs = [l["glyph_bbox"][0] + l["glyph_bbox"][2] / 2 for l in lines]; m = float(np.median(cs))
    if max(abs(c - m) for c in cs) >= 0.06 * max(l["glyph_bbox"][2] for l in lines): return lines   # a deliberate stagger
    return [dict(l, glyph_bbox=[m - l["glyph_bbox"][2] / 2] + list(l["glyph_bbox"][1:])) for l in lines]


def render(text, ref_style, scale, out_png, font=None, supersample=4):
    """ref_style: caption style from ref_analysis.json; scale: output_px / reference_px.
    Every line keeps its reference position and width; one font size is used for the whole block.
    Returns (png_path, width, height); the PNG is centred on the caption's centre (the plate
    centre for a single boxed line or a block box, otherwise the centre of all the glyphs)."""
    font = font or ref_style.get("font") or DEFAULT_FONT
    s = scale * supersample
    texts = text.split("\n")
    ref_lines = ref_style.get("lines") or [dict(text=text, glyph_bbox=ref_style.get("glyph_bbox") or ref_style["text_bbox"],
                                                **({k: ref_style[k] for k in ("plate_bbox",) if k in ref_style}))]
    restacked = len(ref_lines) != len(texts)
    if not restacked: ref_lines = centred(ref_lines, ref_style)
    if restacked:   # text edited into a different number of lines: stack evenly in the block
        ux, uy, uw, uh = ref_style.get("glyph_bbox") or ref_style["text_bbox"]
        lh = uh / len(texts)
        ref_lines = [dict(text=t, glyph_bbox=[ux, uy + i * lh, uw, lh * 0.8]) for i, t in enumerate(texts)]
    # one size for the block: the median of the sizes that make each line as wide as in the reference.
    # Restacked lines have no reference widths, only a share of the block: every line must fit in it.
    sizes = [_size_for_width(font, t, rl["glyph_bbox"][2] * s, rl["glyph_bbox"][3] * s if restacked else None)
             for t, rl in zip(texts, ref_lines) if t.strip()]
    f = load_font(font, int(min(sizes) if restacked else np.median(sizes)) if sizes else 40)
    outline = ref_style.get("outline"); shadow = ref_style.get("shadow")
    sw = int(round(outline["width"] * s)) if outline else 0
    plate = ref_style.get("plate"); mode = ref_style.get("plate_mode", "per_line" if plate else None)

    # canvas: union of the glyph boxes (and plates), in reference pixels
    boxes = [rl["glyph_bbox"] for rl in ref_lines]
    if plate:
        boxes += [rl["plate_bbox"] for rl in ref_lines if "plate_bbox" in rl] + ([ref_style["plate_bbox"]] if "plate_bbox" in ref_style else [])
    x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes); y1 = max(b[1] + b[3] for b in boxes)
    margin = 0 if plate else max(4, (y1 - y0) * 0.25 / len(ref_lines) + (outline["width"] if outline else 0) + (shadow["offset"] + 2 * shadow.get("blur", 1) if shadow else 0))
    ox, oy = x0 - margin, y0 - margin
    W, H = int(round((x1 - x0 + 2 * margin) * s)), int(round((y1 - y0 + 2 * margin) * s))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    to_px = lambda x, y: ((x - ox) * s, (y - oy) * s)

    if plate:
        d = ImageDraw.Draw(img)
        col = tuple(ref_style["plate_color"]) + (255,)
        rad = ref_style.get("corner_radius", 0) * s
        plates = [ref_style["plate_bbox"]] if mode == "block" and "plate_bbox" in ref_style else [rl["plate_bbox"] for rl in ref_lines if "plate_bbox" in rl]
        for pb in plates:
            (a, b), (c, e) = to_px(pb[0], pb[1]), to_px(pb[0] + pb[2], pb[1] + pb[3])
            d.rounded_rectangle([a, b, c - 1, e - 1], radius=int(rad), fill=col)

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0)) if shadow else None
    fill = tuple(ref_style["text_color"]) + (255,)
    ef = emoji_font(f.size)
    for t, rl in zip(texts, ref_lines):
        if not t.strip(): continue
        gx, gy, gw, gh = rl["glyph_bbox"]
        l, tp, r, b = f.getbbox(t, anchor="ls")
        tw, th = r - l, b - tp
        if any(_is_emoji(c) for c in t):     # width from advances (emoji font included), height from the text
            plain = "".join(r_ for e, r_ in _runs(t) if not e) or "x"
            _, tp, _, b = f.getbbox(plain, anchor="ls"); l, tw, th = 0, _line_width(t, f, ef), b - tp
        cxp, cyp = to_px(gx + gw / 2, gy + gh / 2)
        align = ref_style.get("align", "center")
        if align == "left": X = to_px(gx, 0)[0]
        elif align == "right": X = to_px(gx + gw, 0)[0] - tw
        else: X = cxp - tw / 2
        pos = (X - l, cyp - th / 2 - tp)
        kw = dict(font=f, anchor="ls")
        if outline:
            kw.update(stroke_width=sw, stroke_fill=tuple(outline["color"]) + (255,))
        if shadow_layer is not None:
            o = shadow["offset"] * s
            _draw_line(shadow_layer, (pos[0] + o, pos[1] + o), t, f, ef, (0, 0, 0, int(255 * shadow.get("opacity", 0.45))), kw, emoji=False)
        _draw_line(layer, pos, t, f, ef, fill, kw)
    if shadow_layer is not None:
        img = Image.alpha_composite(img, shadow_layer.filter(ImageFilter.GaussianBlur(max(1, s * shadow.get("blur", 1)))))   # blur > 1: a soft glow
    img = Image.alpha_composite(img, layer)
    img = img.resize((max(1, round(W / supersample)), max(1, round(H / supersample))), Image.LANCZOS)
    img.save(out_png)
    return out_png, img.width, img.height


def anchor_box(ref_style):
    """The reference box whose centre the rendered PNG is centred on (matches render()'s canvas)."""
    lines = ref_style.get("lines") or [dict(glyph_bbox=ref_style.get("glyph_bbox") or ref_style["text_bbox"],
                                            **({"plate_bbox": ref_style["plate_bbox"]} if "plate_bbox" in ref_style else {}))]
    boxes = [l["glyph_bbox"] for l in centred(lines, ref_style)]
    if ref_style.get("plate"):
        boxes += [l["plate_bbox"] for l in lines if "plate_bbox" in l] + ([ref_style["plate_bbox"]] if "plate_bbox" in ref_style else [])
    x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes); y1 = max(b[1] + b[3] for b in boxes)
    return [x0, y0, x1 - x0, y1 - y0]


def lift_mask(bgr):
    """Alpha (0-255) of on-screen text in a reference crop, to lift it onto other footage as it is (typed-out,
    warped, 3D-shadowed headers the font renderer can't draw): light letter cores (cream/white, low saturation)
    plus the dark outline and coloured shadow pixels touching them. Assumes the text is lighter than what's
    behind it. shortcut: counters inside letters stay transparent; a light background (a white wall) would lift."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV); s, v = hsv[..., 1], hsv[..., 2]
    r = max(2, round(7 * bgr.shape[1] / 720))   # 7 px for a 720-wide crop
    core = ((v > 225) & (s < 70)).astype(np.uint8)
    num, lab, st, _ = cv2.connectedComponentsWithStats(core)
    core = np.isin(lab, [j for j in range(1, num) if st[j, 4] >= 4 * r]).astype(np.uint8)   # specks of light are no letters
    edge = (v < 85) | ((s > 110) & (v > 60))
    near = cv2.dilate(core, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))).astype(bool)
    m = ((core > 0) | (edge & near)).astype(np.uint8) * 255
    # small compact coloured stickers (ornaments): the blob's box minus background-like greys
    sat = ((s > 110) & (v > 60)).astype(np.uint8); num, lab, st, _ = cv2.connectedComponentsWithStats(sat)
    plain = (s < 40) & (v > 120) & (v <= 225)
    for j in range(1, num):
        x, y, w, h, a = st[j]
        if 2 * r <= a <= 30 * r * r and max(w, h) <= 2.5 * min(w, h):
            y0, x0 = max(0, y - r // 2), max(0, x - r // 2)
            box = m[y0:y + h + r // 2, x0:x + w + r // 2]; box[~plain[y0:y + h + r // 2, x0:x + w + r // 2]] = 255
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    return cv2.GaussianBlur(m, (3, 3), 0)
