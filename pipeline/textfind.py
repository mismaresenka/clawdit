"""Find on-screen text lines in a frame.

Two kinds of proposals, each read with Tesseract:
  - edge-based: text on a solid plate (or any high-contrast line)
  - colour-based: plain white or black text drawn straight over busy footage, read from a clean
    text mask (the edge method fails there because the letters merge with the background)
Tesseract finds where and when text is; reread() then reads each final caption line again with
PP-OCRv6 (a learned line reader, far better on stylised and outlined captions).
"""
import difflib, hashlib, math, os, re, shutil, unicodedata, urllib.request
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


# PP-OCRv6 small text detector and medium line recogniser (PaddlePaddle, Apache-2.0), run by OpenCV DNN. Learned from
# PixText's English AutoDetect workflow (ATH-MaaS/PixText comfyui/ocr.py): same reader files and preprocessing.
PP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")
_HF = "https://huggingface.co/PaddlePaddle/%s/resolve/%s/%s?download=true"
PP_FILES = {"ppocrv6_rec.onnx": (_HF % ("PP-OCRv6_medium_rec_onnx", "50c7eacafc52fa7bcf4194e8cd08e46f8558504b", "inference.onnx"),
                                 "9c09abf0957f7968c7586464b7397b84ad2387a0497a351af40e9acc71b673ba"),
            "ppocrv6_rec.yml": (_HF % ("PP-OCRv6_medium_rec_onnx", "50c7eacafc52fa7bcf4194e8cd08e46f8558504b", "inference.yml"),
                                "991b700facf5b50a7de193468207d5f4255b538dde0d312ae3b7c7a9b6873129"),
            "ppocrv6_small_det.onnx": (_HF % ("PP-OCRv6_small_det_onnx", "28fe5895c24fd108c19eb3e8479f4ab385fbfc62", "inference.onnx"),
                                       "d73e0058b7a8086bbd57f3d10b8bcd4ff95363f67e06e2762b5e814fe9c9410e")}
_models = {}


def _pp_chars(path):
    """The model's character list from its inference.yml (plain '- x' entries; quoted ones use YAML's '' escape)."""
    out, on = [], False
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if line == "  character_dict:": on = True; continue
        if on:
            if not line.startswith("  - "): break
            v = line[4:]
            out.append(v[1:-1].replace("''", "'") if len(v) >= 2 and v[0] == v[-1] == "'" else v)
    return out


def _fetch(name):
    """Path of a model file, downloaded once and checked against its pinned SHA-256."""
    p = os.path.join(PP_DIR, name)
    if not os.path.exists(p):
        url, sha = PP_FILES[name]
        print("downloading %s once" % name)
        urllib.request.urlretrieve(url, p + ".part")
        if hashlib.sha256(open(p + ".part", "rb").read()).hexdigest() != sha:
            os.remove(p + ".part"); raise RuntimeError("%s failed its checksum" % name)
        os.replace(p + ".part", p)
    return p


def _model(what, build):
    """A model built once; if it can't be (offline, bad download, an OpenCV that can't load it) the analysis goes on
    with Tesseract alone, said once."""
    if _models.get(what) is None:
        try: _models[what] = build()
        except Exception as e:
            _models[what] = False
            print("WARNING: %s unavailable (%s); captions use Tesseract alone for it" % (what, e))
    if _models[what] is False: raise RuntimeError(what + " unavailable")
    return _models[what]


def pp_model():
    """(net, vocabulary) of the PP-OCRv6 line reader (77 MB once)."""
    return _model("PP-OCRv6 reader", lambda: (cv2.dnn.readNetFromONNX(_fetch("ppocrv6_rec.onnx")),
                                              ["blank"] + _pp_chars(_fetch("ppocrv6_rec.yml")) + [" "]))


_MEAN, _STD = np.array([0.485, 0.456, 0.406], np.float32), np.array([0.229, 0.224, 0.225], np.float32)


def pp_detect(bgr, long_side=640):
    """Text line boxes [x, y, w, h] from PP-OCRv6's small detector (10 MB once), run with its long side at 640 px:
    0.05 s a frame, and the same lines as the medium model at full size (0.97 s) on the references Tesseract
    missed. DB post-processing with the model's own settings: probability 0.2, box score 0.45, unclip 1.4."""
    net = _model("PP-OCRv6 detector", lambda: cv2.dnn.readNetFromONNX(_fetch("ppocrv6_small_det.onnx")))
    H, W = bgr.shape[:2]; k = long_side / max(H, W)
    h, w = max(32, round(H * k / 32) * 32), max(32, round(W * k / 32) * 32)
    net.setInput(((cv2.resize(bgr, (w, h)).astype(np.float32) / 255 - _MEAN) / _STD).transpose(2, 0, 1)[None])
    prob = net.forward()[0, 0]
    n, lab, st, _ = cv2.connectedComponentsWithStats((prob > 0.2).astype(np.uint8))
    boxes = []
    for i in range(1, n):
        bx, by, bw, bh, area = st[i]
        if area < 4 or prob[lab == i].mean() < 0.45: continue
        d = area * 1.4 / (2 * (bw + bh))           # DB's unclip (area x ratio / perimeter), on the box
        x0, y0 = max(0, (bx - d) * W / w), max(0, (by - d) * H / h)
        x1, y1 = min(W, (bx + bw + d) * W / w), min(H, (by + bh + d) * H / h)
        boxes.append([int(x0), int(y0), int(x1 - x0), int(y1 - y0)])
    return boxes


def pp_read(bgr):
    """One text line (colour crop, BGR) -> (text, confidence 0..1): height 48, CTC decoding as PaddleOCR does."""
    net, vocab = pp_model()
    h, w = bgr.shape[:2]
    vw = min(3200, max(1, math.ceil(48 * w / h))); W = max(320, vw)
    x = np.zeros((1, 3, 48, W), np.float32)
    x[0, :, :, :vw] = ((cv2.resize(bgr, (vw, 48)).astype(np.float32) / 255 - 0.5) / 0.5).transpose(2, 0, 1)
    net.setInput(x); p = net.forward()[0]
    if p.shape[-1] != len(vocab): raise ValueError("PP-OCRv6 output and dictionary differ")
    p = p[:min(len(p), math.ceil(len(p) * vw / W))]       # the steps over the padding carry nothing
    out, conf, prev = [], [], -1
    for i, s in zip(p.argmax(-1), p.max(-1)):
        i = int(i)
        if i and i != prev: out.append(vocab[i]); conf.append(float(s))
        prev = i
    return "".join(out), (float(np.mean(conf)) if conf else 0.0)


_Q = str.maketrans("“”„‘’", "\"\"\"''")


def respace(pp, ts):
    """PP's text with a space added wherever Tesseract has one between the same two characters: PP drops
    spaces in tight caption fonts ('me:abook', 'him:"what'), Tesseract keeps them."""
    m = {}
    for a, b, n in difflib.SequenceMatcher(None, pp.translate(_Q), ts.translate(_Q), autojunk=False).get_matching_blocks():
        for k in range(n): m[a + k] = b + k
    out = []
    for i, ch in enumerate(pp):
        out.append(ch)
        if i + 1 < len(pp) and " " not in pp[i:i + 2] and m.get(i + 1, -9) == m.get(i, -99) + 2 and ts[m[i] + 1] == " ": out.append(" ")
    return "".join(out)


def smart(t):
    """Typed quotes as a phone writes them: PP reads curly quotes as straight ones."""
    t = re.sub(r'(^|[\s(\[])"', "\\1“", t).replace('"', "”")
    t = re.sub(r"(\w)'(\w)", "\\1’\\2", t); t = re.sub(r"(^|[\s(\[])'", "\\1‘", t)
    return t.replace("'", "’")


def _sure(t, c, letters):
    """A PP read worth using: confident, with enough letters, all Latin (the model also knows Chinese and Japanese;
    a read with those letters is a misread of an English caption here)."""
    return (c >= 0.9 and sum(ch.isalpha() for ch in t) >= letters
            and all(unicodedata.name(ch, "").startswith("LATIN") for ch in t if ch.isalpha()))


def det_hits(bgr, hits, min_h=16):
    """Lines PP-OCRv6's detector finds in a frame that no Tesseract hit there covers (60% of the box), read by
    PP-OCRv6: lines Tesseract can't read at all (cream serif over a red hoodie) or skipped (a caption's first line)."""
    try: boxes = pp_detect(bgr)
    except Exception: return []
    ov = lambda a, b, i: max(0, min(a[i] + a[i + 2], b[i] + b[i + 2]) - max(a[i], b[i]))
    # read already: a Tesseract line spanning most of the box's width (the box has padding, and an emoji Tesseract
    # skips) and half its height; a fragment ('going' in its line) is not, nor the line next to a tall curved one
    # (ref_14's header 'men over 40, what's your' overlaps 'favorite holiday?' by a third of its height)
    read = lambda b, r: ov(b, r, 0) >= 0.6 * b[2] and ov(b, r, 1) >= 0.5 * b[3]
    out = []
    H, W = bgr.shape[:2]
    for b in boxes:
        x, y, w, h = b
        if h < min_h or w < h or any(read(b, r["bbox"]) for r in hits): continue   # tiny or vertical text; read already
        if x < 3 or y < 3 or x + w > W - 3 or y + h > H - 3: continue   # cut by the frame's edge: a sign or a T-shirt, not an overlay
        try: t, c = pp_read(bgr[y:y + h, x:x + w])
        except Exception: return out
        if _sure(t, c, 3): out.append(dict(text=smart(t), conf=round(100 * c, 1), bbox=b, source="det", reader="pp"))
    return out


def reread(crops, tess):
    """A caption line's text from PP-OCRv6 reads of its crops (a few frames), or Tesseract's `tess` when PP is
    unsure or reads the same letters with no more spaces (Tesseract keeps curly quotes and spacing then)."""
    letters = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    try: reads = [pp_read(c) for c in crops]
    except Exception: return tess        # _model already said why
    votes = {}
    for t, c in reads:
        if _sure(t, c, 2): votes.setdefault(letters(t), []).append((c, t))
    if not votes: return tess
    t = respace(max(max(votes.values(), key=lambda v: (len(v), max(v))))[1], tess)
    # OCR drops spaces far more often than it invents them: with the same letters, more spaces wins
    return smart(t) if letters(t) != letters(tess) or t.count(" ") > tess.count(" ") else tess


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
