"""Analyze a reference reel: format, letterbox, shots (video or still photo), captions (text blocks
with timing, style, outline and font), audio, motion.

usage: python3 -I analyze_ref.py REF.mp4 OUT_DIR
writes OUT_DIR/ref_analysis.json, OUT_DIR/ref_motion.npy, OUT_DIR/captions/*.png (crops + glyph masks)
"""
import sys, os, json, re, subprocess, difflib
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import numpy as np, cv2
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from motion import probe, motion_curve
from textfind import det_hits, find_text, reread
from caption import match_font_lines

ANALYSIS_VERSION = 22     # bump when the analysis output changes, so old job analyses are redone
SAMPLE_EVERY = 3          # OCR every 3rd frame (0.1 s at 30 fps)
DET_EVERY = 15            # PP-OCRv6's text detector every 15th frame (twice a second): lines Tesseract never read
CUT_THRESHOLD = 0.35      # Bhattacharyya histogram distance that counts as a hard cut
CUT_SOFT_HIST = 0.15      # a cut between shots with the same colours: some colour change ...
CUT_SOFT_DIFF = 20        # ... and the whole picture changes at once (mean grey-level difference, 160 px)
GAP_FRAMES = 30           # a caption may go unread for up to 1 s and still be one caption
SNAP_FRAMES = 6           # caption starts/ends this close to a cut are snapped onto it
STILL_DIFF = 0.5          # 95th-percentile frame difference (grey levels, 160 px) below which a shot is a still photo
STILL_DRIFT = 2.0         # ...and its frames stay within this of its first (75th percentile, so a caption popping in
                          # doesn't count): a person barely moving drifts (6.0 seen), a photo only shows noise (~0.1)


def letterbox(path, p):
    out = subprocess.run(["ffmpeg", "-v", "info", "-i", path, "-vf", "cropdetect=24:2:0", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    crops = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", out)
    if not crops: return [0, 0, p["width"], p["height"]]
    w, h, x, y = map(int, max(set(crops), key=crops.count))
    return [x, y, w, h]


def read_frames(path):
    cap = cv2.VideoCapture(path)
    while True:
        ok, f = cap.read()
        if not ok: break
        yield f


def picture_share(f):
    """Share of the frame's rows that are picture rather than black framing (a row of caption text on
    black is mostly dark, so it doesn't count)."""
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
    return float(((g > 24).mean(axis=1) > 0.5).mean())


def get_frame(path, i):
    cap = cv2.VideoCapture(path); cap.set(cv2.CAP_PROP_POS_FRAMES, i); ok, f = cap.read()
    return f if ok else None


def norm(t): return re.sub(r"[^a-z0-9]", "", t.lower())


def iou(a, b):
    ax, ay, aw, ah = a; bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx)); iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    return ix * iy / float(aw * ah + bw * bh - ix * iy + 1e-9)


def contain(a, b):
    """Share of the smaller box that lies inside the other."""
    ax, ay, aw, ah = a; bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx)); iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    return ix * iy / float(min(aw * ah, bw * bh) + 1e-9)


def near(a, b, W):
    (ax, ay, aw, ah), (bx, by, bw, bh) = a, b
    return iou(a, b) > 0.3 or contain(a, b) > 0.7 or (abs((ax + aw / 2) - (bx + bw / 2)) < 0.06 * W and abs((ay + ah / 2) - (by + bh / 2)) < 0.03 * W)


def colour_mask(bgr, colour):
    """Pixels of the caption's text colour: 'white', 'black' or an [R,G,B] list."""
    if colour == "white":
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV); return (hsv[..., 2] > 200) & (hsv[..., 1] < 60)
    if colour == "black":
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)[..., 2] < 50
    return np.linalg.norm(bgr.astype(int) - np.array(colour[::-1]), axis=2) < 60


def dil(m, r):
    return cv2.dilate(m.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))).astype(bool) if r > 0 else m


def plate_probe(img, bbox):
    """Is the text line sitting on a solid plate? Look for one uniform colour all around it.
    Returns the plate box or None."""
    x, y, w, h = bbox; H_, W_ = img.shape[:2]; m = max(3, int(0.35 * h))
    if x - m < 0 or y - m < 0 or x + w + m > W_ or y + h + m > H_: return None
    reg = img[y - m:y + h + m, x - m:x + w + m].astype(int)
    ring = np.ones(reg.shape[:2], bool); ring[m:m + h, m:m + w] = False
    col = np.median(reg[ring], axis=0)
    if (np.linalg.norm(reg[ring] - col, axis=1) < 30).mean() < 0.85: return None
    close = lambda a: np.linalg.norm(a.astype(int) - col, axis=-1) < 30
    x0, y0, x1, y1 = x - m, y - m, x + w + m, y + h + m
    while x0 > 0 and close(img[y0:y1, x0 - 1]).mean() > 0.7: x0 -= 1
    while x1 < W_ and close(img[y0:y1, x1]).mean() > 0.7: x1 += 1
    while y0 > 0 and close(img[y0 - 1, x0:x1]).mean() > 0.6: y0 -= 1
    while y1 < H_ and close(img[y1, x0:x1]).mean() > 0.6: y1 += 1
    if (x1 - x0) > 0.98 * W_ and (y1 - y0) > 0.5 * H_: return None      # that's the background, not a plate
    if (x1 - x0) > 0.98 * W_ and (y0 == 0 or y1 == H_):
        far = img[-4:] if y0 == 0 else img[:4]                          # the opposite frame edge
        if close(far).mean() > 0.9: return None    # same-coloured bars top and bottom: letterbox, not a plate (a header band is kept)
    return [int(x0), int(y0), int(x1 - x0), int(y1 - y0)]


def ring_of(a, b, r=2):
    """Share of the r-pixel ring around mask a that is mask b. Letters are ringed by their outline;
    the outline's own ring is half letters, half background (so lower), even over a dark background."""
    rg = cv2.dilate(a.astype(np.uint8), np.ones((2 * r + 1, 2 * r + 1), np.uint8)).astype(bool) & ~a
    return float(b[rg].mean()) if rg.sum() > 20 else 0.0


def plain_colour(crop, voted):
    """Text colour of a plain (unboxed) caption: the vote, except that "black" is read as white when the crop
    holds pure-white pixels (3% or more). No black plain caption seen yet (all on 2026-12-22's 9 references and older
    plans were white or cream); white text's thin dark outline or shadow outvoted the letters over light or busy
    footage (4 of 9 references, 5-38% pure white), while black text over video has no pure white. Returns
    (colour, doubt note or None)."""
    if voted == "black" and (crop.min(2) > 235).mean() >= 0.03:
        return "white", "voted black but has pure-white pixels: read as white text with a dark outline, CHECK"
    return voted, None


def line_from_event(path, e, frame, nframes, bounds, W):
    """Text, timing and style of one caption line (one OCR event)."""
    hits = e["hits"]
    pool = [h for h in hits if h.get("reader") == "gray" and h["conf"] >= 80] or hits
    votes = {}
    for h in pool: votes.setdefault(h["text"], []).append(h["conf"])
    text = max(votes, key=lambda t: (len(votes[t]), max(votes[t])))
    # a confident reading can be a fragment of the line ('his jacket' of 'he gave me his jacket'): a fuller reading
    # that contains it, seen at least 3 times, is the line
    seen = {}
    for h in hits: seen.setdefault(h["text"], []).append(h)
    fuller = [t for t, hs in seen.items() if len(hs) >= 3 and len(norm(t)) >= 1.3 * len(norm(text)) and covered(norm(text), norm(t)) >= 0.8]
    if fuller: text = max(fuller, key=lambda t: len(seen[t])); pool = seen[text]
    best = max((h for h in pool if h["text"] == text), key=lambda h: h["conf"])
    x, y, w, h = best["bbox"]
    plate_hits = [h_ for h_ in hits if h_["plate"]]
    ref_frame = frame(best["frame"])
    st = dict(text_bbox=[int(v) for v in best["bbox"]])
    probe_frames = [hits[j] for j in np.linspace(0, len(hits) - 1, min(4, len(hits))).astype(int)]
    probes = [plate_probe(frame(h_["frame"]), h_["bbox"]) for h_ in probe_frames]
    if sum(p_ is not None for p_ in probes) >= max(1, (len(probes) + 1) // 2):
        pb = next(p_ for p_ in probes if p_ is not None)
        best = dict(best, plate=pb); plate_hits = [best] * len(hits)

    rows = cols = np.zeros(0, int)
    if len(plate_hits) >= max(1, len(hits) // 3):
        ph_ = best if best.get("plate") else max(plate_hits, key=lambda h_: h_["conf"]); px, py, pw, phh = ph_["plate"]
        g = cv2.cvtColor(ref_frame, cv2.COLOR_BGR2GRAY)
        dark_plate = g[py:py + phh, px:px + pw].mean() < 128
        sel = (g[y:y + h, x:x + w] < 60) if dark_plate else (g[y:y + h, x:x + w] > 195)
        if sel.any():
            plate_col = np.median(ref_frame[y:y + h, x:x + w][sel], axis=0)
            close = np.linalg.norm(ref_frame[py:py + phh, px:px + pw].astype(int) - plate_col.astype(int), axis=2) < 40
            rows = np.where(close.mean(1) > 0.5)[0]; cols = np.where(close.mean(0) > 0.5)[0]
    if len(rows) and len(cols):
        bx, by, bw_, bh = px + cols[0], py + rows[0], cols[-1] - cols[0] + 1, rows[-1] - rows[0] + 1
        # a caption plate hugs its text; a dark shirt or wall behind the text reaches far beyond it.
        # Full-width bands (meme headers) are plates however tall they are, if they are solid: a header band is 96% its
        # colour, a dark top or blanket filling the width only 82% (ref 20, with hair and folds in it)
        band = bw_ >= 0.95 * W and close[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1].mean() >= 0.92
        if not band and max(x - bx, bx + bw_ - x - w, y - by, by + bh - y - h) > 1.2 * h:
            rows = cols = np.zeros(0, int)
    if len(rows) and len(cols):     # no plate-coloured band around the text: treat it as plain text
        box = close[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
        prof = [(j, int(np.argmax(box[j]))) for j in range(min(bh // 2, 60)) if box[j].any()]
        bestr, radius = 1e9, 0
        for r in range(0, bh // 2 + 1):
            err = sum((o - ((r - np.sqrt(max(0, r * r - (r - j) ** 2))) if j < r else 0)) ** 2 for j, o in prof)
            if err < bestr: bestr, radius = err, r
        tsel = (g[y:y + h, x:x + w] > 180) if dark_plate else (g[y:y + h, x:x + w] < 75)
        tcol = [int(c) for c in np.median(ref_frame[y:y + h, x:x + w][tsel], axis=0)[::-1]] if tsel.any() else [255, 255, 255]
        st.update(plate=True, plate_bbox=[int(bx), int(by), int(bw_), int(bh)],
                  plate_color=[int(c) for c in plate_col[::-1]], corner_radius=int(radius), text_color=tcol)
        colour, region = tcol, [int(bx), int(by), int(bw_), int(bh)]
    else:
        crop = ref_frame[y:y + h, x:x + w]
        colour = best["source"] if best["source"] in ("white", "black") else (
            "white" if colour_mask(crop, "white").mean() >= colour_mask(crop, "black").mean() else "black")
        # outlined text: the text colour is the one ringed by the other (a thick dark outline over a dark
        # background can outvote white letters; measured 0.60-0.70 vs 0.39-0.59 on real references)
        wm, bm = colour_mask(crop, "white"), colour_mask(crop, "black")
        rw, rb = ring_of(wm, bm), ring_of(bm, wm)
        if max(rw, rb) > 0.4:
            if abs(rw - rb) > 0.05: colour = "white" if rw > rb else "black"
            else: colour = "white" if wm.mean() < bm.mean() else "black"   # outline matches the background: letters are the minority
        colour, doubt = plain_colour(crop, colour)
        st.update(plate=False, text_color=[255, 255, 255] if colour == "white" else [0, 0, 0], **({"colour_doubt": doubt} if doubt else {}))
        pad = max(6, h // 2); region = [max(0, x - pad), max(0, y - pad), w + 2 * pad, h + 2 * pad]

    # glyph mask: text-coloured pixels that stay put across the line's frames (the background moves)
    rx, ry, rw, rh = region
    picks = [hits[j]["frame"] for j in np.linspace(0, len(hits) - 1, min(8, len(hits))).astype(int)]
    crops = [frame(fi)[ry:ry + rh, rx:rx + rw] for fi in picks]
    stable = np.logical_and.reduce([colour_mask(c, colour) for c in crops])
    rep = colour_mask(ref_frame[ry:ry + rh, rx:rx + rw], colour)
    if all(h_["reader"] == "pp" for h_ in hits) and not stable.sum() > 0.4 * rep.sum():
        return None     # only the detector saw it and its letters move with the picture: a sign or clothing, not an overlay
    glyph = stable if stable.sum() > 0.4 * rep.sum() else rep
    if st["plate"]:
        inner = np.zeros_like(glyph); m_ = max(2, int(st["corner_radius"] * 0.6))
        inner[m_:-m_ or None, m_:-m_ or None] = True; glyph = glyph & inner
    else:   # keep only pixels inside the OCR line box (drops background specks of the same colour)
        inner = np.zeros_like(glyph); inner[y - ry:y - ry + h, x - rx:x - rx + w] = True; glyph = glyph & inner
    num, lab, cst, _ = cv2.connectedComponentsWithStats(glyph.astype(np.uint8))
    keep = np.zeros_like(glyph)
    for j in range(1, num):
        if cst[j, 4] >= 3: keep |= lab == j
    ys, xs = np.where(keep)
    if not len(ys): return None
    gx0, gy0, gx1, gy1 = xs.min(), ys.min(), xs.max(), ys.max()
    gmask = keep[gy0:gy1 + 1, gx0:gx1 + 1]
    st["glyph_bbox"] = [int(rx + gx0), int(ry + gy0), int(gx1 - gx0 + 1), int(gy1 - gy0 + 1)]
    if all(h_["reader"] == "pp" for h_ in hits) and st["glyph_bbox"][3] < 16: return None   # small print in the picture
    st["cap_height"] = int(round((gy1 - gy0 + 1) * 0.72))

    # outline / shadow around plain text: an opposite-coloured band that stays put across frames
    if not st["plate"]:
        opp = (lambda c: cv2.cvtColor(c, cv2.COLOR_BGR2HSV)[..., 2] < 90) if colour == "white" else \
              (lambda c: cv2.cvtColor(c, cv2.COLOR_BGR2HSV)[..., 2] > 190)
        stable_opp = np.logical_and.reduce([opp(c) for c in crops])
        fr = [stable_opp[dil(keep, k) & ~dil(keep, k - 1)].mean() if (dil(keep, k) & ~dil(keep, k - 1)).any() else 0
              for k in range(1, 13)]
        # still dark 7-12 px out: a dark background (her top, a dark room), not an outline (real outlines end 3-4 px
        # out; refs 19, 20 stayed dark to 18 px with no outline in the reference)
        if np.mean(fr[6:12]) > 0.5: fr = [0.0] * 6
        fr = fr[:6]
        # the band touching the letters is often a soft anti-aliased edge: let the outline start at band 1 or 2
        start = next((k for k in (1, 2) if fr[k - 1] > 0.5), None)
        width = 0
        if start:
            width = start
            while width < len(fr) and fr[width] > 0.5: width += 1
        if width:
            band = dil(keep, width) & ~keep
            oc = np.median(np.concatenate([c[band] for c in crops]), axis=0)
            st["outline"] = dict(width=float(width) - 0.5, color=[int(v) for v in oc[::-1]])
        # shadow: more opposite colour below-right of the glyphs than above-left
        o = width + 2
        sh_dr = np.roll(np.roll(keep, o, 0), o, 1) & ~dil(keep, width)
        sh_ul = np.roll(np.roll(keep, -o, 0), -o, 1) & ~dil(keep, width)
        if sh_dr.any() and sh_ul.any() and stable_opp[sh_dr].mean() - stable_opp[sh_ul].mean() > 0.25:
            st["shadow"] = dict(offset=int(o), opacity=0.45)
        if st.get("colour_doubt") and not st.get("outline") and not st.get("shadow"):   # the dark edge that outvoted the letters is too soft for a band
            st["shadow"] = dict(offset=2, opacity=0.5)

    # frame-exact start/end
    gxa, gya, gwa, gha = st["glyph_bbox"]
    ring = dil(gmask, 2) & ~gmask
    def present(fi):
        if fi < 0 or fi >= nframes: return False
        f = get_frame(path, fi)
        if f is None: return False
        cm = colour_mask(f[gya:gya + gha, gxa:gxa + gwa], colour)
        return cm[gmask].mean() > 0.8 and (st["plate"] or cm[ring].mean() < 0.6)
    s, t = hits[0]["frame"], hits[-1]["frame"]
    # a line first or last seen by the detector may have been on screen up to DET_EVERY frames longer
    for _ in range(2 * (DET_EVERY if hits[0]["reader"] == "pp" else SAMPLE_EVERY)):
        if present(s - 1): s -= 1
        else: break
    for _ in range(2 * (DET_EVERY if hits[-1]["reader"] == "pp" else SAMPLE_EVERY)):
        if present(t + 1): t += 1
        else: break
    t += 1
    s = min(bounds, key=lambda b_: abs(b_ - s)) if min(abs(b_ - s) for b_ in bounds) <= SNAP_FRAMES else s
    t = min(bounds, key=lambda b_: abs(b_ - t)) if min(abs(b_ - t) for b_ in bounds) <= SNAP_FRAMES else t
    # the words: PP-OCRv6 re-reads the line box on up to 3 of its frames (Tesseract's vote stays in readings)
    pp_pad = max(4, h // 6); FH, FW = ref_frame.shape[:2]
    text = reread([frame(hits[j]["frame"])[max(0, y - pp_pad):min(FH, y + h + pp_pad), max(0, x - pp_pad):min(FW, x + w + pp_pad)]
                   for j in np.linspace(0, len(hits) - 1, min(3, len(hits))).astype(int)], text)
    return dict(text=text, conf=round(float(best["conf"]), 1), readings=sorted(set(h_["text"] for h_ in hits))[:5],
                start=int(s), end=int(t), style=st, gmask=gmask, colour=colour, frame=best["frame"])


def drop_fragments(lines):
    """A line inside a wider one at the same time that reads as a piece of it is that line read twice
    ('going' inside 'eating isn't going to make': Tesseract read a fragment, the detector the whole line)."""
    def piece(l, o):
        (lx, ly, lw, lh), (ox, oy, ow, oh) = l["style"]["glyph_bbox"], o["style"]["glyph_bbox"]
        inside = max(0, min(lx + lw, ox + ow) - max(lx, ox)) * max(0, min(ly + lh, oy + oh) - max(ly, oy)) / float(lw * lh or 1)
        together = min(l["end"], o["end"]) - max(l["start"], o["start"]) > 0.5 * (l["end"] - l["start"])
        return ow > 1.2 * lw and inside > 0.7 and together and covered(norm(l["text"]), norm(o["text"])) >= 0.6
    return [l for l in lines if not any(o is not l and piece(l, o) for o in lines)]


def covered(a, b):
    """Share of normalised text a found, in order, inside normalised text b."""
    return sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()) / len(a) if a else 0.0


def brief_of(text, keys):
    """Index of the brief caption this OCR text is part of, or None."""
    k = norm(text); sc = [covered(k, b) for b in keys]
    return int(np.argmax(sc)) if sc and len(k) >= 4 and max(sc) >= 0.6 else None


def group_blocks(lines, W, texts=()):
    """Lines shown together, stacked and aligned, in the same style -> one caption block. With the brief's
    exact caption texts, lines that are parts of one brief caption, on screen at the same time and stacked,
    are one block even when OCR read their style or timing differently (outline over changing footage)."""
    lines = sorted(lines, key=lambda l: l["style"]["glyph_bbox"][1])
    keys = [norm(t) for t in texts]; part = {id(l): brief_of(l["text"], keys) if keys else None for l in lines}
    blocks = []
    for l in lines:
        gx, gy, gw, gh = l["style"]["glyph_bbox"]
        host = None
        for b in blocks:
            last = b[-1]; lx, ly, lw, lh = last["style"]["glyph_bbox"]
            # on screen together: most of the shorter line's time overlaps (OCR can miss a line's first frames)
            together = min(last["end"], l["end"]) - max(last["start"], l["start"]) >= 0.7 * min(last["end"] - last["start"], l["end"] - l["start"])
            if (together and abs(last["start"] - l["start"]) <= 2 * GAP_FRAMES and abs(last["end"] - l["end"]) <= 2 * GAP_FRAMES
                    and last["style"]["plate"] == l["style"]["plate"]
                    and np.abs(np.array(last["style"]["text_color"]) - np.array(l["style"]["text_color"])).max() < 60
                    and -0.15 * max(lh, gh) <= gy - (ly + lh) < 0.9 * max(lh, gh) + 4   # boxes of tall glyph masks can touch
                    and (min(lx + lw, gx + gw) > max(lx, gx) or abs((lx + lw / 2) - (gx + gw / 2)) < 0.15 * W)):
                host = b; break
            if together and per_line_plates(last, l, W): host = b; break
        if not host and part[id(l)] is not None:
            for b in blocks:           # within the block's rows or just below them (re-readings of a row merge in dedupe_rows)
                top = min(x["style"]["glyph_bbox"][1] for x in b); bot = max(x["style"]["glyph_bbox"][1] + x["style"]["glyph_bbox"][3] for x in b)
                if (all(part[id(x)] == part[id(l)] for x in b) and any(min(x["end"], l["end"]) > max(x["start"], l["start"]) for x in b)
                        and top - 0.5 * gh <= gy < bot + 1.5 * gh + 4):
                    host = b; break
        if host: host.append(l)
        else: blocks.append([l])
    return [dedupe_rows(b) for b in blocks]


def own_rows(l):
    """Trim a line's glyph mask and box to its main band of ink rows: a box taken a little tall takes in the
    edge of the line above or below it (touching per-line boxes), which skews its size and font match."""
    m = l["gmask"]; rows = m.any(axis=1)
    runs, a = [], None
    for i, r in enumerate(list(rows) + [False]):
        if r and a is None: a = i
        if not r and a is not None: runs.append((a, i)); a = None
    if len(runs) < 2: return
    r0, r1 = max(runs, key=lambda r: m[r[0]:r[1]].sum())
    cols = np.where(m[r0:r1].any(axis=0))[0]; c0, c1 = cols[0], cols[-1] + 1
    x, y, w, h = l["style"]["glyph_bbox"]
    l["gmask"] = m[r0:r1, c0:c1]
    l["style"] = dict(l["style"], glyph_bbox=[int(x + c0), int(y + r0), int(c1 - c0), int(r1 - r0)])


def per_line_plates(last, l, W):
    """Instagram's per-line boxes: each line has its own plate and the plates touch (their glyph boxes can overlap,
    as a tall crop takes in the next line). A line right under such a box, read as text in the box's own colour,
    is a box the plate finder missed (its top touches the box above): it becomes a boxed line of the block."""
    p0 = last["style"].get("plate_bbox")
    if not p0: return False
    centred = abs((p0[0] + p0[2] / 2) - (l["style"]["glyph_bbox"][0] + l["style"]["glyph_bbox"][2] / 2)) < 0.15 * W
    if l["style"].get("plate") and l["style"].get("plate_bbox"):
        p1 = l["style"]["plate_bbox"]
        if not (centred and -0.6 * min(p0[3], p1[3]) <= p1[1] - (p0[1] + p0[3]) <= 4): return False
        own_rows(last); own_rows(l); return True
    gx, gy, gw, gh = l["style"]["glyph_bbox"]
    if not (centred and -0.5 * gh <= gy - (p0[1] + p0[3]) <= 4
            and np.abs(np.array(l["style"]["text_color"]) - np.array(last["style"]["plate_color"])).max() < 40): return False
    lg = last["style"]["glyph_bbox"]; mx = lg[0] - p0[0]
    l["style"] = dict(l["style"], plate=True, plate_color=last["style"]["plate_color"], text_color=last["style"]["text_color"],
                      corner_radius=last["style"].get("corner_radius", 0), plate_bbox=[gx - mx, p0[1] + p0[3], gw + 2 * mx, gy + gh - p0[1] - p0[3]])
    l["style"].pop("outline", None); l["style"].pop("colour_doubt", None)
    l["gmask"] = ~l["gmask"]                         # its mask was the box around the letters: the letters are the rest
    own_rows(last); own_rows(l); return True


def dedupe_rows(blk):
    """One line per row: OCR can read a row twice (split in time, or only part of it); keep the widest
    reading (the most complete text, which sets the row's size) and stretch its time over both."""
    out = []
    for l in blk:
        y, h = l["style"]["glyph_bbox"][1], l["style"]["glyph_bbox"][3]
        o = next((o for o in out if min(y + h, o["style"]["glyph_bbox"][1] + o["style"]["glyph_bbox"][3]) - max(y, o["style"]["glyph_bbox"][1])
                  > 0.5 * min(h, o["style"]["glyph_bbox"][3])), None)
        if o is None: out.append(l); continue
        s, e = min(o["start"], l["start"]), max(o["end"], l["end"])
        if (l["style"]["glyph_bbox"][2], l["end"] - l["start"]) > (o["style"]["glyph_bbox"][2], o["end"] - o["start"]): out[out.index(o)] = o = l
        o["start"], o["end"] = s, e
    return out


def find_flashes(lum, min_ramp=5, peak=240):
    """[(cut frame, fade-out frames, fade-in frames)] of fades through white: the picture brightens to
    white, then a new shot comes out of the white. The cut is the frame after the whitest one.
    (Fades to or from black at a shot's edge: fade_to_black.)"""
    out, i, L = [], 1, np.asarray(lum, float)
    while i < len(L) - 1:
        if L[i] >= peak and L[i] >= L[i - 1] and L[i] >= L[i + 1]:
            a = i
            while a > 0 and L[a - 1] < L[a] - 0.5: a -= 1
            b = i
            while b < len(L) - 1 and L[b + 1] < L[b] - 0.5: b += 1
            # frames a and b are the clear ends of the ramps: faded are a+1..i (fade-out) and i+1..b-1 (fade-in)
            if i - a >= min_ramp and b - i >= min_ramp: out.append((i + 1, i - a, b - i - 1)); i = b
        i += 1
    return out


def fade_to_black(lum, a, b, min_ramp=5, dark=20):
    """(fade-out frames, fade-in frames) of shot [a, b): the picture darkens steadily to black over its
    last frames, or comes up steadily from black over its first frames (0 when it doesn't)."""
    L = np.asarray(lum, float); fo = fi = 0
    if b - a > 2 * min_ramp and L[b - 1] < dark:
        k = b - 1
        while k > a and L[k - 1] > L[k] + 0.5: k -= 1
        if b - k - 1 >= min_ramp and L[k] > 2 * dark: fo = b - k - 1      # frame k is the last clear one
    if b - a > 2 * min_ramp and L[a] < dark:
        k = a
        while k < b - 1 and L[k + 1] > L[k] + 0.5: k += 1
        if k - a >= min_ramp and L[k] > 2 * dark: fi = k - a
    return fo, fi


def find_cuts(hdist, diffs):
    """[(frame, histogram distance)] of the hard cuts, from per-frame colour distances and mean grey differences."""
    hd, dd = np.array(hdist, float), np.array(diffs, float); cuts = []
    for i in range(1, len(hd)):
        nb = np.concatenate([hd[max(1, i - 5):i], hd[i + 1:i + 6]])
        nd = np.concatenate([dd[max(1, i - 5):i], dd[i + 1:i + 6]])
        nd = nd[nd > 0.5]   # repeated frames (frame-rate conversion) are not stillness: they would make any movement stand out
        hard = hd[i] > CUT_THRESHOLD and (not len(nb) or hd[i] > 2.5 * np.median(nb) + 0.05)
        # same colours on both sides (one room, two takes): the picture jump must dwarf its neighbours' motion
        soft = hd[i] > CUT_SOFT_HIST and dd[i] > CUT_SOFT_DIFF and (not len(nd) or dd[i] > 3 * np.median(nd))
        if (hard or soft) and (not cuts or i - cuts[-1][0] > 3): cuts.append((i, round(float(hd[i]), 3)))
    return cuts


def analyze(path, out_dir, texts=()):
    """texts: the exact caption texts when known (studio brief); they guide how OCR lines are grouped."""
    os.makedirs(os.path.join(out_dir, "captions"), exist_ok=True)
    p = probe(path); fps = p["fps"]
    content = letterbox(path, p)
    cx, cy, cw, ch = content

    # ---- one pass: cuts, frame differences, OCR samples (frames with text kept, JPEG-compressed)
    prev_hist, prev_small, hdist, diffs, samples, kept, lum, det_jpgs = None, None, [0.0], [], [], {}, [], {}
    greys = {}                  # every 3rd frame, small grey: how far a shot drifts from its first frame
    workers = os.cpu_count() or 4; pool = ThreadPoolExecutor(workers); pending = deque()
    def collect():
        fi, fut, jpg = pending.popleft(); hits = fut.result()
        samples.append((fi, hits))
        if hits: kept[fi] = jpg
    n = 0
    for f in read_frames(path):
        roi = f[cy:cy + ch, cx:cx + cw]
        small = cv2.resize(roi, (160, int(160 * ch / cw)))
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [32, 32], [0, 180, 0, 256]); cv2.normalize(hist, hist)
        gs = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32); lum.append(float(gs.mean()))
        if prev_hist is not None:
            hdist.append(float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA)))
            diffs.append(float(np.abs(gs - prev_small).mean()))
        else:
            diffs.append(0.0)
        prev_hist, prev_small = hist, gs
        if n % 3 == 0: greys[n] = gs.astype(np.uint8)
        if n % SAMPLE_EVERY == 0:   # OCR runs on all cores; results are collected in frame order
            jpg = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 95])[1]
            pending.append((n, pool.submit(find_text, f), jpg))
            if n % DET_EVERY == 0: det_jpgs[n] = jpg
            while len(pending) > 3 * workers: collect()
        n += 1
    while pending: collect()
    pool.shutdown()
    nframes = n
    # PP-OCRv6's detector on every DET_EVERY-th frame adds the lines no Tesseract hit covers there
    hits_at = dict(samples)
    for fi, jpg in det_jpgs.items():
        new = det_hits(cv2.imdecode(jpg, cv2.IMREAD_COLOR), hits_at.get(fi, []))
        if new: hits_at[fi] = hits_at.get(fi, []) + new; kept[fi] = jpg
    samples = sorted(hits_at.items())
    # a cut is a jump that stands out from the frames around it (flashing or fast-changing footage
    # changes on every frame and is not a cut)
    cuts = find_cuts(hdist, diffs)
    frame = lambda i: cv2.imdecode(kept[i], cv2.IMREAD_COLOR)
    flashes = find_flashes(lum)
    cuts = [c for c in cuts if not any(abs(c[0] - f[0]) <= 3 for f in flashes)] + [(f[0], 1.0) for f in flashes]
    bounds = sorted(set([0, nframes] + [c for c, _ in cuts]))

    # ---- OCR hits -> line events (tolerating unread frames), merged when they are the same line.
    # Across a cut the text must be nearly identical: a new shot often brings a new caption in the same spot.
    cut_frames = [c for c, _ in cuts]
    crosses = lambda f1, f2: any(f1 < c <= f2 for c in cut_frames)
    need = lambda f1, f2: 0.85 if crosses(f1, f2) else 0.6
    events = []
    for fi, hits in samples:
        lns = []
        for h in sorted(hits, key=lambda h: h["bbox"][2] * h["bbox"][3]):
            host = next((l for l in lns if difflib.SequenceMatcher(None, norm(l["text"]), norm(h["text"])).ratio() > 0.75
                         and (iou(l["bbox"], h["bbox"]) > 0 or near(l["bbox"], h["bbox"], p["width"]))), None)
            if host is None: lns.append(dict(h, plate=None))
            elif h["source"] == "edges" and h["bbox"][2] * h["bbox"][3] > 1.3 * host["bbox"][2] * host["bbox"][3]:
                host["plate"] = h["bbox"]
        for l in lns:
            k = norm(l["text"])
            e = next((e for e in events if fi - e["hits"][-1]["frame"] <= GAP_FRAMES and near(e["hits"][-1]["bbox"], l["bbox"], p["width"])
                      and difflib.SequenceMatcher(None, e["key"], k).ratio() > need(e["hits"][-1]["frame"], fi)), None)
            hit = dict(frame=fi, text=l["text"], conf=l["conf"], bbox=l["bbox"], plate=l["plate"], source=l["source"],
                       reader=l.get("reader", "gray"))
            if e: e["hits"].append(hit)
            else: events.append(dict(key=k, hits=[hit]))
    merged = []
    for e in sorted(events, key=lambda e: e["hits"][0]["frame"]):
        m = next((m for m in merged if e["hits"][0]["frame"] - m["hits"][-1]["frame"] <= GAP_FRAMES
                  and near(m["hits"][-1]["bbox"], e["hits"][0]["bbox"], p["width"])
                  and difflib.SequenceMatcher(None, m["key"], e["key"]).ratio() > (0.85 if crosses(m["hits"][-1]["frame"], e["hits"][0]["frame"]) else 0.5)), None)
        if m: m["hits"] = sorted(m["hits"] + e["hits"], key=lambda h: h["frame"])
        else: merged.append(e)
    # one confident Tesseract read is enough; a detector line must be seen twice (a sign glimpsed once is no caption)
    events = [e for e in merged if len(e["hits"]) >= 2 or (e["hits"][0]["conf"] >= 85 and e["hits"][0]["reader"] != "pp")]
    lines = drop_fragments([l for l in (line_from_event(path, e, frame, nframes, bounds, p["width"]) for e in events) if l])

    # ---- lines -> caption blocks (multi-line captions), font matched over all lines of a block
    captions = []
    for i, blk in enumerate(group_blocks(lines, p["width"], texts)):
        st0 = blk[0]["style"]
        xs = [l["style"]["glyph_bbox"] for l in blk]
        ux0 = min(b[0] for b in xs); uy0 = min(b[1] for b in xs)
        ux1 = max(b[0] + b[2] for b in xs); uy1 = max(b[1] + b[3] for b in xs)
        centres = [b[0] + b[2] / 2 for b in xs]; lefts = [b[0] for b in xs]; rights = [b[0] + b[2] for b in xs]
        align = "center" if max(centres) - min(centres) < 0.03 * p["width"] else \
                "left" if max(lefts) - min(lefts) < 0.02 * p["width"] else \
                "right" if max(rights) - min(rights) < 0.02 * p["width"] else "center"
        font, scores = match_font_lines([(l["text"], l["gmask"]) for l in blk])
        style = dict(st0, glyph_bbox=[int(ux0), int(uy0), int(ux1 - ux0), int(uy1 - uy0)], align=align,
                     font=font, font_candidates=scores[:4],
                     lines=[dict(text=l["text"], glyph_bbox=l["style"]["glyph_bbox"],
                                 **({k: l["style"][k] for k in ("plate_bbox", "corner_radius", "plate_color") if k in l["style"]}))
                            for l in blk])
        if len(blk) > 1 and st0.get("plate"):
            # one plate per line (Instagram highlight style) unless the lines share one box
            pbs = [l["style"]["plate_bbox"] for l in blk]
            same = all(iou(pbs[0], pb) > 0.8 for pb in pbs[1:])
            style["plate_mode"] = "block" if same else "per_line"
            if same: style["plate_bbox"] = pbs[0]
        s, t = min(l["start"] for l in blk), max(l["end"] for l in blk)
        crop_path = os.path.join(out_dir, "captions", "caption_%02d.png" % i)
        bx, by, bw_, bh = style.get("plate_bbox", style["glyph_bbox"]) if len(blk) == 1 or style.get("plate_mode") == "block" else style["glyph_bbox"]
        if len(blk) > 1 and style.get("plate_mode") == "per_line":
            pbs = [l["style"]["plate_bbox"] for l in blk]
            bx, by = min(b[0] for b in pbs), min(b[1] for b in pbs)
            bw_, bh = max(b[0] + b[2] for b in pbs) - bx, max(b[1] + b[3] for b in pbs) - by
        ref_frame = frame(blk[0]["frame"])
        cv2.imwrite(crop_path, ref_frame[max(0, by - 10):by + bh + 10, max(0, bx - 10):bx + bw_ + 10])
        for j, l in enumerate(blk):
            cv2.imwrite(os.path.join(out_dir, "captions", "caption_%02d_line%d_glyphs.png" % (i, j)), l["gmask"].astype(np.uint8) * 255)
        captions.append(dict(id="cap%02d" % i, text="\n".join(l["text"] for l in blk),
                             ocr_conf=round(float(np.mean([l["conf"] for l in blk])), 1),
                             ocr_readings=[l["readings"] for l in blk],
                             start_frame=int(s), end_frame=int(t), start_s=round(s / fps, 3), end_s=round(t / fps, 3),
                             style=style, crop=crop_path))

    # ---- drop a caption that sits inside another one's place and time (a duplicate detection)
    keep_caps = []
    for c in sorted(captions, key=lambda c: -(c["end_frame"] - c["start_frame"])):
        dup = next((k for k in keep_caps if k["start_frame"] <= c["start_frame"] and c["end_frame"] <= k["end_frame"]
                    and contain(k["style"]["glyph_bbox"], c["style"]["glyph_bbox"]) > 0.5
                    and difflib.SequenceMatcher(None, norm(k["text"]), norm(c["text"])).ratio() > 0.5), None)
        if not dup: keep_caps.append(c)
    captions = sorted(keep_caps, key=lambda c: (c["start_frame"], c["style"]["glyph_bbox"][1]))
    capdir = os.path.join(out_dir, "captions"); moves = []
    for i, c in enumerate(captions):          # renumber, and rename the crop files to match the new ids
        old = int(re.search(r"caption_(\d+)\.png$", c["crop"]).group(1))
        c["id"] = "cap%02d" % i
        for fn in os.listdir(capdir):
            if fn.startswith("caption_%02d" % old) and not fn.startswith("tmp_"):
                tmp = os.path.join(capdir, "tmp_" + fn.replace("caption_%02d" % old, "caption_%02d" % i, 1))
                os.replace(os.path.join(capdir, fn), tmp); moves.append(tmp)
        c["crop"] = os.path.join(capdir, "caption_%02d.png" % i)
    for tmp in moves: os.replace(tmp, os.path.join(capdir, os.path.basename(tmp)[4:]))
    for fn in os.listdir(capdir):              # crops of dropped duplicates
        m = re.match(r"caption_(\d+)", fn)
        if m and int(m.group(1)) >= len(captions): os.remove(os.path.join(capdir, fn))

    # ---- shots: video or still photo
    diffs = np.array(diffs)
    shots = []
    for i, (a, b) in enumerate(zip(bounds, bounds[1:])):
        inner = diffs[a + 1:b] if b - a > 2 else diffs[a:b]
        p95 = float(np.percentile(inner, 95)) if len(inner) else 0.0
        g = [greys[k] for k in sorted(greys) if a < k < b - 1]
        drift = max((float(np.percentile(np.abs(x.astype(np.float32) - g[0]), 75)) for x in g[1:]), default=0.0)
        shots.append(dict(id="shot%02d" % i, start_frame=a, end_frame=b, frames=b - a,
                          start_s=round(a / fps, 3), end_s=round(b / fps, 3),
                          kind="still" if p95 < STILL_DIFF and drift < STILL_DRIFT else "video", motion_p95=round(p95, 3), drift_p75=round(drift, 2)))
        if p95 < STILL_DIFF and 0.5 * STILL_DRIFT <= drift < 1.5 * STILL_DRIFT:
            shots[-1]["kind_note"] = "near the still/video threshold (drift %.2f vs %.1f): check by eye, CHECK" % (drift, STILL_DRIFT)
        fo, fi_ = fade_to_black(lum, a, b)
        if fo: shots[-1]["fade_out"] = dict(frames=fo, color=[0, 0, 0])
        if fi_: shots[-1]["fade_in"] = dict(frames=fi_, color=[0, 0, 0])
        for c_, fo, fi_ in flashes:            # a fade through white at this shot's start or end
            if c_ == b: shots[-1]["fade_out"] = dict(frames=fo, color=[255, 255, 255])
            if c_ == a: shots[-1]["fade_in"] = dict(frames=fi_, color=[255, 255, 255])
        fr_ = [get_frame(path, int(a + (b - a) * q)) for q in (0.25, 0.5, 0.75)]
        shots[-1]["picture"] = round(float(np.mean([picture_share(x[cy:cy + ch, cx:cx + cw]) for x in fr_ if x is not None] or [1.0])), 3)

    # ---- motion (inside content, caption areas masked)
    masks = []
    for c in captions:
        bx, by, bw_, bh = c["style"].get("plate_bbox") or c["style"]["glyph_bbox"]
        masks.append(((bx - cx) / cw - 0.02, (by - cy) / ch - 0.02, bw_ / cw + 0.04, bh / ch + 0.04))
    mot = motion_curve(path, crop=content, mask_rects=masks)
    np.save(os.path.join(out_dir, "ref_motion.npy"), mot)

    # ---- audio
    a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                                   "stream=codec_name,sample_rate,channels,duration", "-of", "json", path],
                                  capture_output=True, text=True).stdout)["streams"]
    result = dict(analysis_version=ANALYSIS_VERSION, reference=os.path.abspath(path), width=p["width"], height=p["height"],
                  fps=fps, frames=nframes, duration=round(nframes / fps, 3), content_rect=content,
                  letterboxed=content != [0, 0, p["width"], p["height"]],
                  shots=shots, cuts=[dict(frame=c, score=s) for c, s in cuts], captions=captions,
                  audio=a[0] if a else None)
    with open(os.path.join(out_dir, "ref_analysis.json"), "w") as fh:
        json.dump(result, fh, indent=2)
    return result


if __name__ == "__main__":
    r = analyze(sys.argv[1], sys.argv[2])
    print("%dx%d %.3fs %d frames" % (r["width"], r["height"], r["duration"], r["frames"]))
    for s in r["shots"]: print("  %s %d-%d %s (motion %.2f)" % (s["id"], s["start_frame"], s["end_frame"], s["kind"], s["motion_p95"]))
    for c in r["captions"]:
        st = c["style"]
        print("  %s %r frames %d-%d plate=%s align=%s outline=%s shadow=%s font=%s cands=%s" % (
            c["id"], c["text"], c["start_frame"], c["end_frame"], st["plate"], st["align"], st.get("outline"), st.get("shadow"),
            st["font"]["name"], st["font_candidates"]))
