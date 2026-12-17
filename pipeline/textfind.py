"""Find on-screen text lines in a frame.

Two kinds of proposals, each read with Tesseract:
  - edge-based: text on a solid plate (or any high-contrast line)
  - colour-based: plain white or black text drawn straight over busy footage, read from a clean
    text mask (the edge method fails there because the letters merge with the background)
"""
import os, re, shutil
import cv2, numpy as np, pytesseract

# One thread per Tesseract call: frames are read in parallel instead (analyze_ref), and Tesseract's own
# threading only adds overhead on caption-sized images.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

# Find Tesseract even when it isn't on PATH (the Windows installer doesn't add it by default).
_TESS = [os.environ.get("TESSERACT_CMD", ""),
         r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
         os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
         "/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract", "/usr/bin/tesseract"]
if not shutil.which("tesseract"):
    for _p in _TESS:
        if _p and os.path.exists(_p):
            pytesseract.pytesseract.tesseract_cmd = _p; break


def clean(t):
    """Fix Tesseract's usual caption misreads: a capital I read as '|'."""
    t = re.sub(r"(?<=[A-Za-z])\|(?=\s|$)", " I", t)   # "All| want" -> "All I want"
    t = re.sub(r"(?<!\S)\|(?!\S)", "I", t)            # " | want"   -> " I want"
    t = re.sub(r"\|(?=[a-z])", "I", t)                 # "|t's"      -> "It's"
    t = re.sub(r"\bP[l1I]{1,2}\b", "I'll", t)          # heavy fonts merge I + apostrophe: "Pl"/"Pll" -> "I'll"
    return t.replace("|", "I")


def text_masks(bgr):
    """Binary masks of white-ish and black-ish pixels (candidate caption text colours)."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    white = ((hsv[..., 2] > 215) & (hsv[..., 1] < 45)).astype(np.uint8) * 255
    black = (hsv[..., 2] < 40).astype(np.uint8) * 255
    return dict(white=white, black=black)


def _components(bw, W, H, kw, min_fill, max_fill):
    closed = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (kw, 3)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(closed)
    out = []
    for i in range(1, n):
        x, y, w, h, a = stats[i]
        if w < W * 0.12 or h < H * 0.012 or h > H * 0.12 or w < 2.5 * h: continue
        fill = (bw[y:y + h, x:x + w] > 0).mean()
        if min_fill <= fill <= max_fill: out.append((int(x), int(y), int(w), int(h)))
    return out


def propose(gray):
    H, W = gray.shape
    grad = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    _, bw = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    return _components(bw, W, H, max(9, W // 40), 0.15, 0.9)


def propose_colour(bgr):
    H, W = bgr.shape[:2]; out = []
    for colour, m in text_masks(bgr).items():
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        out += [(b, colour) for b in _components(m, W, H, max(9, W // 30), 0.08, 0.75)]
    return out


def _read(img):
    img = cv2.resize(img, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    d = pytesseract.image_to_data(img, config="--psm 7", output_type=pytesseract.Output.DICT)
    words = [(t, float(c)) for t, c in zip(d["text"], d["conf"]) if t.strip()]
    if not words: return "", 0.0
    return clean(" ".join(t for t, _ in words)), float(np.mean([c for _, c in words]))


def _crop(a, box, pad=6):
    x, y, w, h = box; H, W = a.shape[:2]
    return a[max(0, y - pad):min(H, y + h + pad), max(0, x - pad):min(W, x + w + pad)]


def ocr_region(gray, box, pad=6):
    crop = _crop(gray, box, pad)
    if crop.mean() < 128: crop = 255 - crop          # dark plate with light text -> invert
    return _read(crop)


def ocr_mask(mask, box, pad=8):
    """Read a binary text mask: black text on white for Tesseract."""
    crop = 255 - _crop(mask, box, pad)
    return _read(cv2.copyMakeBorder(crop, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=255))


def _iou(a, b):
    ax, ay, aw, ah = a; bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx)); iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / float(aw * ah + bw * bh - inter + 1e-9)


def find_text(bgr, min_conf=70, min_conf_colour=55):
    """Text lines in a frame. Colour-mask readings are accepted at a lower confidence: stylised
    fonts read badly, and timing/position matter more than the exact words (the agent confirms the
    words from the caption crop)."""
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY); res = []
    for b in propose(g):
        t, c = ocr_region(g, b)
        if c >= min_conf and sum(ch.isalpha() for ch in t) >= 3:
            res.append(dict(text=t, conf=round(c, 1), bbox=list(b), source="edges", reader="gray"))
    masks = None
    for b, colour in propose_colour(bgr):
        if any(_iou(b, r["bbox"]) > 0.5 for r in res): continue
        masks = masks or text_masks(bgr)
        t, c = ocr_region(g, b); reader = "gray"            # straight from the image: keeps word gaps
        t2, c2 = ocr_mask(masks[colour], b)                # clean mask: survives busy backgrounds
        # a confident gray read can still be a fragment ("St" for "Short take test"): prefer the fuller mask read
        if c2 > c or (c2 >= 80 and len(t2.replace(" ", "")) > len(t.replace(" ", ""))):
            t, c, reader = t2, c2, "mask"
        letters = sum(ch.isalpha() for ch in t)
        if c >= min_conf_colour and letters >= 3 and letters >= 0.6 * len(t.replace(" ", "")):
            res.append(dict(text=t, conf=round(c, 1), bbox=list(b), source=colour, reader=reader))
    return res
