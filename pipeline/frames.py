"""Pick the best single frame of a raw take, for reference shots that are a still photo.

Each frame is scored on: sharpness (on the face when one is found), low subject motion (no motion
blur), eyes open (contrast around the eye landmarks, relative to the take - catches blinks), face
fully inside the frame, and face detection confidence. Frames where the camera is being handled and
the first/last few frames are skipped. The top distinct frames go on a sheet next to the reference
still so a person or a vision model makes the final pick.
"""
import os, subprocess
import numpy as np, cv2

try:   # OpenCV 5 prints a harmless backend warning for the face model
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
YUNET = os.path.join(HERE, "models", "face_detection_yunet_2023mar.onnx")
# face identity (OpenCV zoo SFace, Apache-2.0, 38 MB): downloaded on first use, not kept in git
SFACE = os.path.join(HERE, "models", "face_recognition_sface_2021dec.onnx")
SFACE_URL = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx"
SAME_PERSON, OTHER_PERSON = 0.363, 0.2   # cosine: OpenCV's same-identity threshold; real pairs: same 0.43-0.97, other 0.03-0.11


def face_model():
    if not os.path.exists(SFACE):
        import urllib.request
        print("downloading the face identity model (38 MB, once) ...", flush=True)
        urllib.request.urlretrieve(SFACE_URL, SFACE + ".part"); os.replace(SFACE + ".part", SFACE)
    return cv2.FaceRecognizerSF.create(SFACE, "")


def face_ids(path, ranges, per=5):
    """For each frame range [a, b): identity features of the largest face in up to `per` frames spread over it
    (an empty list when no face big enough to recognise is found)."""
    rec = face_model(); cap = cv2.VideoCapture(path); out = []
    for a, b in ranges:
        feats = []
        for i in sorted(set(np.linspace(a, b - 1, per).astype(int))):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(i)); ok, f = cap.read()
            if not ok: continue
            det = _face_detector(f.shape[1], f.shape[0]); fs = det.detect(f)[1] if det is not None else None
            if fs is None or not len(fs): continue
            box = max(fs, key=lambda r: r[2] * r[3])
            if box[3] >= 0.05 * f.shape[0]: feats.append(rec.feature(rec.alignCrop(f, box)))
        out.append(feats)
    return out


CROWD = 5   # faces in every sampled frame: a crowd (measured: crowd memes 18-71 (refs 4, 20); her own shots 1-3 in all 16 references so far)


def face_count(path, a, b, per=3):
    """Fewest faces (at least 3% of the frame high) over `per` frames of [a, b): a crowd keeps many in every frame."""
    cap = cv2.VideoCapture(path); n = []
    for i in np.linspace(a, b - 1, per).astype(int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(i)); ok, f = cap.read()
        if not ok: continue
        det = _face_detector(f.shape[1], f.shape[0]); fs = det.detect(f)[1] if det is not None else None
        n.append(0 if fs is None else int(sum(1 for r in fs if r[3] >= 0.03 * f.shape[0])))
    return min(n) if n else 0


def likeness(feats, ref_feats):
    """How much the faces in `feats` look like the person in `ref_feats` (median over frames of the best cosine
    match); None when either has no face."""
    if not feats or not ref_feats: return None
    rec = face_model()
    return float(np.median([max(rec.match(f, g, cv2.FaceRecognizerSF_FR_COSINE) for g in ref_feats) for f in feats]))


OTHER_SCENE = 0.52   # colour distance from her nearest own shot: own shots without a face 0.29-0.45 (ref_16), the meme 0.58 (ref_12)


def scene_distance(path, ranges, of, mine, per=8):
    """Colour distance (Bhattacharyya, HSV hue x saturation) from shot `of` to the nearest of the shots `mine`
    (indexes into ranges, each [a, b) frames), each shot summed over `per` frames. A meme without a face is
    another scene; her own shots share her room. shortcut: calibrated on one meme, recheck as memes come in."""
    cap = cv2.VideoCapture(path)
    def sig(a, b):
        hs = []
        for i in np.linspace(a, b - 1, per).astype(int):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(i)); ok, f = cap.read()
            if not ok: continue
            h = cv2.calcHist([cv2.cvtColor(cv2.resize(f, (160, 284)), cv2.COLOR_BGR2HSV)], [0, 1], None, [32, 32], [0, 180, 0, 256])
            hs.append(cv2.normalize(h, h))
        return sum(hs) / len(hs)
    s = sig(*ranges[of])
    return min(float(cv2.compareHist(s, sig(*ranges[j]), cv2.HISTCMP_BHATTACHARYYA)) for j in mine)


def _decode(path, width=540, every=1):
    from motion import probe
    p = probe(path); w = width; h = int(round(p["height"] * width / p["width"] / 2) * 2)
    vf = "scale=%d:%d" % (w, h) + (",select='not(mod(n\\,%d))'" % every if every > 1 else "")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", vf, "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         capture_output=True, check=True).stdout
    n = len(raw) // (w * h * 3)
    return [np.frombuffer(raw[i * w * h * 3:(i + 1) * w * h * 3], np.uint8).reshape(h, w, 3) for i in range(n)], every


def _face_detector(w, h):
    try:
        d = cv2.FaceDetectorYN.create(YUNET, "", (w, h), 0.6, 0.3, 5000)
        d.setInputSize((w, h)); return d
    except Exception:
        return None


def score_frames(path, subj_motion=None, handled=None, width=540):
    frames, every = _decode(path, width, every=1 if subj_motion is None or len(subj_motion) < 400 else 2)
    if not frames: return []
    h, w = frames[0].shape[:2]
    det = _face_detector(w, h)
    rows = []
    for k, f in enumerate(frames):
        i = k * every
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        face, conf, eyes, inside = None, 0.0, None, 1.0
        if det is not None:
            _, faces = det.detect(f)
            if faces is not None and len(faces):
                face = max(faces, key=lambda x: x[2] * x[3]); conf = float(face[14])
                x, y, fw, fh = face[:4]
                inside = float(x >= 2 and y >= 2 and x + fw <= w - 2 and y + fh <= h - 2)
                r = max(3, int(fw * 0.07))
                vals = []
                for ex, ey in ((face[4], face[5]), (face[6], face[7])):
                    ex, ey = int(ex), int(ey)
                    patch = g[max(0, ey - r):ey + r, max(0, ex - r):ex + r]
                    if patch.size: vals.append(float(patch.std()))
                eyes = float(np.mean(vals)) if vals else None
        if face is not None:
            x, y, fw, fh = [int(v) for v in face[:4]]
            region = g[max(0, y):max(0, y) + max(1, fh), max(0, x):max(0, x) + max(1, fw)]
        else:
            region = g
        sharp = float(cv2.Laplacian(region, cv2.CV_64F).var()) if region.size else 0.0
        mot = float(max(subj_motion[i], subj_motion[min(i + 1, len(subj_motion) - 1)])) if subj_motion is not None and i < len(subj_motion) else 0.0
        bright = float(g.mean())
        rows.append(dict(frame=i, sharp=sharp, motion=mot, eyes=eyes, face=face is not None, face_conf=conf,
                         face_inside=inside, bright=bright, handled=bool(handled[i]) if handled is not None and i < len(handled) else False))
    sharp95 = np.percentile([r["sharp"] for r in rows], 95) or 1
    mot95 = np.percentile([r["motion"] for r in rows], 95) or 1
    eyev = [r["eyes"] for r in rows if r["eyes"] is not None]
    eye95 = np.percentile(eyev, 95) if eyev else 1
    edge = max(2, int(0.15 * len(rows) * every))      # skip the first/last 15 % unless the take is tiny
    n = len(rows) * every
    for r in rows:
        s = 0.35 * min(1, r["sharp"] / sharp95) + 0.25 * (1 - min(1, r["motion"] / mot95))
        s += 0.2 * (min(1, r["eyes"] / eye95) if r["eyes"] is not None else 0.5)
        s += 0.1 * r["face_inside"] + 0.1 * r["face_conf"]
        if r["bright"] < 25 or r["bright"] > 235: s -= 0.2
        if r["handled"]: s -= 1.0
        if n > 20 and (r["frame"] < edge or r["frame"] >= n - edge): s -= 0.15
        r["score"] = round(float(s), 3)
    return rows


def best_frames(rows, top=8, gap=4):
    out = []
    for r in sorted(rows, key=lambda r: -r["score"]):
        if all(abs(r["frame"] - o["frame"]) >= gap for o in out): out.append(r)
        if len(out) == top: break
    return out


def stills_sheet(ref_path, ref_frame_index, content, raw_path, picks, out_png, tile_w=240):
    """Reference still first, then the candidate frames, labelled with frame number and score."""
    cap = cv2.VideoCapture(ref_path); cap.set(cv2.CAP_PROP_POS_FRAMES, ref_frame_index); ok, rf = cap.read()
    cx, cy, cw, ch = content
    rf = rf[cy:cy + ch, cx:cx + cw] if ok else np.zeros((ch, cw, 3), np.uint8)
    th = int(round(tile_w * 16 / 9))
    def fit(img):
        hh, ww = img.shape[:2]; s = min(tile_w / ww, th / hh)
        img = cv2.resize(img, (max(1, int(ww * s)), max(1, int(hh * s))))
        canvas = np.zeros((th, tile_w, 3), np.uint8)
        y0 = (th - img.shape[0]) // 2; x0 = (tile_w - img.shape[1]) // 2
        canvas[y0:y0 + img.shape[0], x0:x0 + img.shape[1]] = img; return canvas
    sel = "+".join("eq(n\\,%d)" % p["frame"] for p in sorted(picks, key=lambda p: p["frame"]))
    from motion import probe
    pr = probe(raw_path); w = 480; h = int(round(pr["height"] * w / pr["width"] / 2) * 2)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", raw_path, "-vf", "select='%s',scale=%d:%d" % (sel, w, h), "-fps_mode", "passthrough",
                          "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, check=True).stdout
    imgs = [np.frombuffer(raw[i * w * h * 3:(i + 1) * w * h * 3], np.uint8).reshape(h, w, 3) for i in range(len(raw) // (w * h * 3))]
    by_frame = dict(zip(sorted(p["frame"] for p in picks), imgs))
    tiles = []
    t = fit(rf); cv2.rectangle(t, (0, 0), (tile_w - 1, 22), (0, 0, 0), -1)
    cv2.putText(t, "REFERENCE", (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1, cv2.LINE_AA); tiles.append(t)
    for rank, p in enumerate(picks):
        t = fit(by_frame.get(p["frame"], np.zeros((h, w, 3), np.uint8)))
        cv2.rectangle(t, (0, 0), (tile_w - 1, 22), (0, 0, 0), -1)
        cv2.putText(t, "#%d frame %d  %.2f" % (rank, p["frame"], p["score"]), (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
                    (255, 255, 255), 1, cv2.LINE_AA)
        tiles.append(t)
    cols = min(5, len(tiles)); rows = int(np.ceil(len(tiles) / cols))
    tiles += [np.zeros_like(tiles[0])] * (rows * cols - len(tiles))
    sep = lambda: np.full((th, 4, 3), 60, np.uint8)
    grid = [np.hstack([x for t_ in tiles[r * cols:(r + 1) * cols] for x in (t_, sep())]) for r in range(rows)]
    cv2.imwrite(out_png, np.vstack(grid))


def face_track(path, width=360):
    """Largest face per frame as (height, top) fractions of the frame height; NaN where none is found."""
    from motion import probe
    p = probe(path); w = width; h = int(round(p["height"] * width / p["width"] / 2) * 2)
    det = _face_detector(w, h)
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-vf", "scale=%d:%d" % (w, h), "-fps_mode", "passthrough",
                             "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    fh, fy = [], []
    while True:
        b = proc.stdout.read(w * h * 3)
        if len(b) < w * h * 3: break
        faces = det.detect(np.frombuffer(b, np.uint8).reshape(h, w, 3))[1] if det is not None else None
        if faces is not None and len(faces):
            f = max(faces, key=lambda x: x[2] * x[3]); fh.append(f[3] / h); fy.append(f[1] / h)
        else:
            fh.append(np.nan); fy.append(np.nan)
    proc.wait()
    return np.array(fh), np.array(fy)


def clip_cuts(path, jump=30.0):
    """Frames where a clip cuts to another shot: the mean grey change from the frame before (90x160) jumps above
    `jump` and above 4x the larger of its neighbours' changes (measured: cuts 65-97, motion 0-10)."""
    cap = cv2.VideoCapture(path); prev, d = None, []
    while True:
        ok, f = cap.read()
        if not ok: break
        g = cv2.cvtColor(cv2.resize(f, (90, 160)), cv2.COLOR_BGR2GRAY).astype(np.float32)
        d.append(float(np.abs(g - prev).mean()) if prev is not None else 0.0); prev = g
    return [i for i in range(1, len(d)) if d[i] > jump and d[i] > 4 * max(d[i - 1], d[i + 1] if i + 1 < len(d) else 0)]


def stop_burst(subj, fps, head=0, margin_s=0.15):
    """End of the performance when the take finishes with her reaching for the phone to stop it: a burst
    of movement in the last 3 s far above the take's own level (5x its median and 2x its 90th percentile;
    measured 8.7-12.4x on a take shot on a stand, at most 1.7x on handheld takes). Returns the frame where
    the movement first rises above the take's 90th percentile, minus a margin, or None."""
    N = len(subj); k = max(1, int(fps // 2))
    sm = np.convolve(subj, np.ones(k) / k, "same"); p90 = np.percentile(subj, 90)
    high = max(5 * np.median(subj), 2 * p90)
    i = next((i for i in range(max(head, N - 3 * int(fps)), N - 4) if (sm[i:i + 5] > high).all()), None)
    if i is None: return None
    while i > head and sm[i - 1] > p90: i -= 1
    return max(head, i - int(round(margin_s * fps)))


def usable_range(fh, fy, fps, level=1.04, margin_s=0.15, subj=None):
    """[start, end) of a take without its behind-the-scenes edges, from the face track.
    Head: until the face has stayed fully inside the frame for 0.5 s (she has left the phone after
    pressing record). Tail: from the last frame where the face is still at its performing size, before
    it grows or leaves the frame for good (walking up to the phone to stop it), minus a small margin.
    With the take's subject motion (subj), the tail also ends before a final burst of movement toward
    the phone (stop_burst), which the face alone misses when her face stays put.
    Returns (0, N, None) when too few faces are found to tell."""
    head, end, why = _face_range(fh, fy, fps, level, margin_s)
    b = stop_burst(subj, fps, head, margin_s) if subj is not None and len(subj) == len(fh) else None
    if b is not None and b < end:
        return head, b, "; ".join(x for x in (why, "reaches for the phone to stop it from frame %d" % b) if x)
    return head, end, why


def _face_range(fh, fy, fps, level, margin_s):
    N = len(fh); ok = ~np.isnan(fh)
    inside = ok & (np.nan_to_num(fy) > 0.01) & (np.nan_to_num(fy + fh) < 0.99)
    if inside.sum() < 0.3 * N: return 0, N, None
    k = max(1, int(fps // 2))
    head = next((i for i in range(N - k + 1) if inside[i:i + k].all()), 0)
    head = head + k if head > 0 else 0
    idx = np.arange(N); s = max(1, int(fps * 0.3)) | 1
    hs = np.convolve(np.pad(np.interp(idx, idx[inside], fh[inside]), s // 2, mode="edge"), np.ones(s) / s, "valid")
    base = np.median(fh[inside])
    t = N
    while t > head and (not inside[t - 1] or hs[t - 1] > 1.15 * base): t -= 1   # clearly closer, or out of frame
    if t == N: return head, N, "face settles at frame %d" % head if head else None
    seg = inside[head:t]
    perf = np.median(fh[head:t][seg]) if seg.any() else base
    while t > head and hs[t - 1] > perf * level: t -= 1     # back to where the approach starts
    end = max(head, t - int(round(margin_s * fps)))
    return head, end, "face settles at frame %d; walks up to the camera from frame %d" % (head, t)
