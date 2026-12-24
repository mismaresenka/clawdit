"""Check a rendered recreation against its reference and plan. Exit code 1 if any check fails.

Checks: frame count/fps/resolution; audio bit-identical to the reference (or, when the plan trims the
timeline, the same sound as the matching stretch of the reference); each segment shows exactly the
planned source frames for its mode - trim, hold, retime (offset search +-3 frames); no take frame
from the setup at either end (frames.usable_range); no unplanned cuts;
captions on screen exactly in their frame ranges. Also writes a side-by-side review video.

usage: python3 -I verify.py PLAN.json
"""
import sys, os, json, subprocess
import numpy as np, cv2
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from motion import probe, frames
from render import output_path, sidecar, fade_factors, fade_curve, face_boxes, covers
from align import take_range


STILL_TIE = 0.05   # a still picture matches every offset alike (measured ties: 1.68/1.68, 1.66/1.66); a real 1-frame shift costs >= 0.5


def at_zero(errs):
    """The output matches the source at offset 0: the best offset, or tied with it (a still picture has no offset to find)."""
    return 0 in errs and errs[0] < 8 and errs[0] - min(errs.values()) < STILL_TIE


def md5_audio(path):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0", "-c", "copy", "-f", "md5", "-"],
                       capture_output=True, text=True)
    return r.stdout.strip()


def pcm(path, start=None, end=None, rate=16000):
    cmd = ["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(rate)]
    if start is not None: cmd += ["-af", "atrim=start=%f:end=%f" % (start, end)]
    cmd += ["-f", "s16le", "-"]
    return np.frombuffer(subprocess.run(cmd, capture_output=True).stdout, np.int16).astype(np.float32)


def small(path, width=96):
    return np.array(list(frames(path, width=width)), dtype=np.float32)


def main(plan_path):
    sys.stdout.reconfigure(errors="replace")    # caption-named paths must not crash a cp1252 console
    plan = json.load(open(plan_path, encoding="utf-8")); base = os.path.dirname(os.path.abspath(plan_path))
    rel = lambda p: p if os.path.isabs(p) else os.path.join(base, p)
    A = json.load(open(rel(plan["analysis"]), encoding="utf-8"))
    out_path = output_path(plan, A, base)
    R = json.load(open(sidecar(base, out_path, "_render.json"), encoding="utf-8"))
    results = []
    def check(name, ok, detail):
        results.append(dict(check=name, ok=bool(ok), detail=detail))
        print("%s  %-28s %s" % ("PASS" if ok else "FAIL", name, detail))

    po = probe(out_path)
    out_frames = int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                                     "stream=nb_read_frames", "-of", "csv=p=0", out_path],
                                    capture_output=True, text=True).stdout.strip())
    tl = R.get("timeline", {"trim_start": 0, "trim_end": 0}); t0, te = tl["trim_start"], tl["trim_end"]
    expected = A["frames"] - t0 - te
    check("frame count", out_frames == expected, "%d vs reference %d%s" % (out_frames, A["frames"],
          " minus %d trimmed = %d" % (t0 + te, expected) if t0 + te else ""))
    check("fps", abs(po["fps"] - A["fps"]) < 1e-3, "%.3f vs %.3f" % (po["fps"], A["fps"]))
    check("resolution", (po["width"], po["height"]) == (plan["output"]["width"], plan["output"]["height"]),
          "%dx%d" % (po["width"], po["height"]))
    if not t0 and not te:
        ma, mr = md5_audio(out_path), md5_audio(A["reference"])
        check("audio = reference (bit-exact)", ma == mr and ma != "", "%s" % ma)
    else:   # trimmed: same sound as the reference between the trim points
        fps = A["fps"]; a_ = pcm(out_path); b_ = pcm(A["reference"], t0 / fps, (A["frames"] - te) / fps)
        m = min(len(a_), len(b_)); best = (-1, 0)
        for lag in range(-320, 321, 16):          # +-20 ms
            x = a_[max(0, lag):m + min(0, lag)]; y = b_[max(0, -lag):m - max(0, lag)]
            k = min(len(x), len(y))
            if k > 1000:
                c_ = float(np.corrcoef(x[:k], y[:k])[0, 1]); best = max(best, (c_, lag))
        check("audio = reference (trimmed)", best[0] > 0.97,
              "reference audio from %.3fs; correlation %.3f at %+.1f ms" % (t0 / fps, best[0], best[1] / 16))

    # mask caption areas when comparing pictures
    W, H = po["width"], po["height"]
    O = small(out_path); h, w = O.shape[1:]
    need = max(seg["pos"] + seg["n"] for seg in R["segments"])
    if 0 < len(O) < need:   # a short output already fails "frame count": pad it so the segment checks report instead of crashing
        O = np.concatenate([O, np.repeat(O[-1:], need - len(O), axis=0)])
    mask = np.ones((h, w), bool)
    for c in R["captions"] + R.get("lifts", []):
        x, y, bw, bh = c["box"]
        mask[max(0, int(y / H * h) - 1):int((y + bh) / H * h) + 2, max(0, int(x / W * w) - 1):int((x + bw) / W * w) + 2] = False

    def faded(seg, X):   # what the source frames X become after the segment's fade_out / fade_in
        for kind in ("fade_out", "fade_in"):
            f = np.array(fade_curve(seg, kind, len(X)), np.float32)[:, None, None]
            if not f.any(): continue
            r_, g_, b_ = seg[kind].get("color", [255, 255, 255])
            X = X * (1 - f) + (0.299 * r_ + 0.587 * g_ + 0.114 * b_) * f
        return X

    boundaries, cache, ref_match = [], {}, set()   # ref_match: output frames identical to their reference frame
    fading = set()   # output frames inside a planned fade: a jump there is the plan's own change
    for seg in R["segments"]:
        pos, n, mode = seg["pos"], seg["n"], seg["mode"]
        boundaries.append(pos)
        fading.update(pos + i for i, f in enumerate(fade_factors(seg, n)) if f)
        if seg.get("fade_in"): fading.add(pos + int(seg["fade_in"]["frames"]))   # the fade-in's last step lands on its first clear frame
        if mode == "reference":                    # reference frames, placed exactly as render.py did
            px, py, fw, fh = seg.get("place", [0, 0, W, H])
            key = ("reference", px, py, fw, fh)
            if key not in cache:
                tmp = os.path.join(base, "_verify_ref.mp4")
                cx, cy, cw, ch = A["content_rect"]
                vf = "crop=%d:%d:%d:%d,scale=%d:%d,pad=%d:%d:%d:%d:black,scale=%d:%d" % (cw, ch, cx, cy, fw, fh, W, H, px, py, w, h)
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", A["reference"], "-vf", vf,
                                "-c:v", "libx264", "-crf", "12", "-preset", "veryfast", "-an", tmp], check=True)
                cache[key] = small(tmp, width=w); os.remove(tmp)
            S = cache[key]; a = seg["shot_frames"][0]; errs = {}
            for off in range(-3, 4):
                idx = np.arange(n) + a + off
                if idx.min() < 0 or idx.max() >= len(S): continue
                errs[off] = float(np.abs(O[pos:pos + n] - faded(seg, S[idx]))[:, mask].mean())
            if 0 in errs:
                fe = np.abs(O[pos:pos + n] - S[np.arange(n) + a])[:, mask].mean(axis=1)   # grey frames: per-frame error
                ref_match.update(pos + int(i) for i in np.where(fe < 8)[0])
            best = min(errs, key=errs.get); fmt = lambda o: "%.2f" % errs[o] if o in errs else "n/a"
            check("segment %s (reference)" % seg["shot"], at_zero(errs),
                  "best offset %+d (mean abs err %s at 0, %s at -1, %s at +1)" % (best, fmt(0), fmt(-1), fmt(1)))
            continue
        sp = rel(seg["source"])
        r = seg.get("reframe", {}); z = float(r.get("zoom", 1.0)); rx, ry = r.get("x", 0.5), r.get("y", 0.5)
        key = (sp, z, rx, ry)
        if key not in cache:   # source frames through the same fill crop and reframe as render.py, small
            tmp = os.path.join(base, "_verify_src.mp4")
            vf = ("scale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos,crop=%d:%d:(iw-%d)*%s:(ih-%d)*%s,scale=%d:%d"
                  % (round(W * z), round(H * z), W, H, W, rx, H, ry, w, h))
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", sp, "-vf", vf,
                            "-c:v", "libx264", "-crf", "12", "-preset", "veryfast", "-an", tmp], check=True)
            cache[key] = small(tmp, width=w); os.remove(tmp)
        S = cache[key]; a = int(seg["source_in_frame"]); k = np.arange(n)
        if mode == "hold":
            maps = {"held frame": lambda off: np.full(n, a + off)}
        elif mode == "retime":
            span = int(seg["source_out_frame"]) - a
            maps = {"floor": lambda off: a + off + np.floor(k * span / n).astype(int),
                    "nearest": lambda off: a + off + np.minimum(span - 1, np.round(k * span / n).astype(int)),
                    # what render.py's setpts + fps chain does: frame j lands on output slot floor(j * factor) at 1/fps
                    # timebase, and each output frame shows the last source frame whose slot has started
                    "ffmpeg": lambda off: a + off + np.searchsorted(np.floor(np.arange(span) * float("%f" % (n / span))), k, side="right") - 1}
        else:
            ps, m = seg.get("pad_start", 0), seg.get("take_frames", n)
            maps = {"trim": lambda off: a + off + np.clip(k - ps, 0, m - 1)}
        errs = {}
        for off in range(-3, 4):
            for name, fn in maps.items():
                idx = fn(off)
                if idx.min() < 0 or idx.max() >= len(S): continue
                e_ = float(np.abs(O[pos:pos + n] - faded(seg, S[idx]))[:, mask].mean())
                if off not in errs or e_ < errs[off][0]: errs[off] = (e_, name)
        best = min(errs, key=lambda o: errs[o][0])
        fmt = lambda o: "%.2f" % errs[o][0] if o in errs else "n/a"
        check("segment %s (%s)" % (seg["shot"], mode), at_zero({o: e[0] for o, e in errs.items()}),
              "best offset %+d (mean abs err %s at 0, %s at -1, %s at +1)%s" % (best, fmt(0), fmt(-1), fmt(1),
              "" if errs.get(0, (99,))[0] < 8 else " - output does not match the source frames"))
        used = list(maps.values())[0](0)
        if plan.get("synced"):    # made for the reference's audio (not filmed on a phone): there is no setup to cut
            check("segment %s no setup frames" % seg["shot"], True, "uses clip frames %d-%d of a synced clip (no setup frames)" % (used.min(), used.max()))
            continue
        lo, hi, why = take_range(base, sp, A["fps"])
        eye = plan.get("usable", {}).get(os.path.basename(sp))   # set by eye when the face rule misreads a take (logged as an OVERRIDE)
        if eye: lo, hi, why = eye[0], eye[1], "set by eye in the plan; the face rule said %d-%d (%s)" % (lo, hi - 1, why)
        check("segment %s no setup frames" % seg["shot"], lo <= used.min() and used.max() < hi,
              "uses take frames %d-%d, usable %d-%d%s" % (used.min(), used.max(), lo, hi - 1, " (%s)" % why if why else ""))

    # unplanned cuts
    hist = []
    for f in O:
        hh = cv2.calcHist([f.astype(np.uint8)], [0], mask.astype(np.uint8), [32], [0, 256]); cv2.normalize(hh, hh); hist.append(hh)
    hd = np.array([0.0] + [cv2.compareHist(hist[i - 1], hist[i], cv2.HISTCMP_BHATTACHARYYA) for i in range(1, len(hist))])
    jumps = []
    for i in range(1, len(hd)):
        nb = np.concatenate([hd[max(1, i - 5):i], hd[i + 1:i + 6]])
        if hd[i] > 0.35 and (not len(nb) or hd[i] > 2.5 * np.median(nb) + 0.05) and (not jumps or i - jumps[-1] > 3):
            jumps.append(i)
    # a jump between two frames that both match the reference is the reference's own picture change
    own = [j for j in jumps if j not in boundaries and j in ref_match and j - 1 in ref_match]
    unplanned = [j for j in jumps if j not in boundaries and j not in own and j not in fading]
    check("no unplanned cuts", not unplanned, "cuts at %s, planned %s%s" % (jumps, boundaries[1:],
          ", %s inside reference footage that matches frame for frame" % own if own else ""))

    # captions on screen exactly in their ranges. Two tests, either is enough: the caption's own
    # pixels match what was drawn (solid parts of the caption image), or its edges show up in the
    # frame. Pixels catch low-contrast text (white on yellow); edges catch everything else.
    from PIL import Image
    sob = lambda g: cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
    exp = []
    for c in R["captions"]:
        x, y, bw, bh = c["box"]
        im = np.array(Image.open(c["png"]).convert("RGBA")).astype(np.float32)
        a = im[..., 3:4] / 255
        x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + bw), min(H, y + bh)
        im = im[y0 - y:y1 - y, x0 - x:x1 - x]; a = a[y0 - y:y1 - y, x0 - x:x1 - x]
        comp = cv2.cvtColor((im[..., :3] * a + 128 * (1 - a)).astype(np.uint8), cv2.COLOR_RGB2GRAY)
        e_ = sob(comp).ravel()
        solid = cv2.erode((a[..., 0] > 0.99).astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        exp.append(dict(box=(x0, y0, x1, y1), edges=(e_ - e_.mean()) / (e_.std() + 1e-6), solid=solid,
                        colour=im[..., :3][..., ::-1][solid], corr=[], diff=[]))
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", out_path, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    while True:
        buf = proc.stdout.read(W * H * 3)
        if len(buf) < W * H * 3: break
        f = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
        for e in exp:
            x0, y0, x1, y1 = e["box"]; reg = f[y0:y1, x0:x1]
            o = sob(cv2.cvtColor(reg, cv2.COLOR_BGR2GRAY).astype(np.float32)).ravel()
            e["corr"].append(float(np.mean(e["edges"] * (o - o.mean()) / (o.std() + 1e-6))))
            e["diff"].append(float(np.abs(reg[e["solid"]].astype(np.float32) - e["colour"]).mean()) if e["solid"].any() else 255.0)
    proc.wait()
    for c, e in zip(R["captions"], exp):
        s, en = c["frames"]; corr, diff = np.array(e["corr"]), np.array(e["diff"])
        on = (corr > 0.35) | (diff < 28)
        expect = np.zeros(len(on), bool); expect[s:en] = True
        care = np.ones(len(on), bool)
        for a_, b_ in c.get("burned_in", []): care[a_:b_] = False; expect[a_:b_] = False
        # outside its planned frames, text over reference frames is the reference's own burned-in text (checked with its segment)
        for seg in R["segments"]:
            if seg["mode"] == "reference": care[seg["pos"]:seg["pos"] + seg["n"]] &= expect[seg["pos"]:seg["pos"] + seg["n"]]
        bad = np.where((on != expect) & care)[0]
        if not expect.any() and not len(bad):
            check("caption '%s'" % c["text"][:24].replace("\n", " / "), True,
                  "only over reference frames %s, which keep their own burned-in caption (checked with the segment)" % c["burned_in"])
            continue
        detail = ("on screen frames %d-%d (planned %d-%d); pixel diff %.0f on / %.0f off, edge match %.2f on / %.2f off" % (
            np.argmax(on), len(on) - np.argmax(on[::-1]), s, en,
            diff[expect].mean() if expect.any() else 0, diff[~expect].mean() if (~expect).any() else 0,
            corr[expect].mean() if expect.any() else 0, corr[~expect].mean() if (~expect).any() else 0)) if on.any() else \
            "never visible (pixel diff %.0f, edge match %.2f)" % (diff.mean(), corr.mean())
        if len(bad): detail += "; mismatched frames: %s" % ([int(b) for b in bad[:8]] + (["..."] if len(bad) > 8 else []))
        if c.get("burned_in"): detail += "; reference frames %s keep their own burned-in caption" % c["burned_in"]
        check("caption '%s'" % c["text"][:24].replace("\n", " / "), not len(bad), detail)
        faces = face_boxes(R["segments"], c["frames"], W, H, rel)   # user's rule: a caption never hides her face
        share = covers(c["box"], faces) if faces else 0.0
        check("caption '%s' clear of her face" % c["text"][:24].replace("\n", " / "), share < 0.25,
              ("covers her face in %d%% of the sampled frames" % round(100 * share)) + ("; %s" % c["moved"] if c.get("moved") else "")
              if faces else "no face of hers under it")

    # text lifted from the reference: its solid pixels are on screen in its frames (every 5th frame checked)
    cap_ = cv2.VideoCapture(out_path)
    for L in R.get("lifts", []):
        (s, en), (ra, _), (x, y, bw, bh) = L["frames"], L["ref_frames"], L["box"]; diffs = []
        for i in range(s, en, 5):
            im = cv2.imread(os.path.join(L["dir"], "%05d.png" % (ra + i - s)), cv2.IMREAD_UNCHANGED)
            cap_.set(cv2.CAP_PROP_POS_FRAMES, i); ok, f = cap_.read()
            solid = cv2.erode((im[..., 3] > 250).astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
            if not ok or not solid.any(): continue
            diffs.append(float(np.abs(f[y:y + bh, x:x + bw][solid].astype(np.float32) - im[..., :3][solid]).mean()))
        check("lifted reference text frames %d-%d" % (s, en), bool(diffs) and max(diffs) < 28,
              "pixel diff max %.0f over %d sampled frames" % (max(diffs) if diffs else 255, len(diffs)))

    # side-by-side review video
    from render import review_path
    review = review_path(out_path); os.makedirs(os.path.dirname(review), exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", A["reference"], "-i", out_path, "-filter_complex",
                    "[0:v]scale=-2:960[a];[1:v]scale=-2:960[b];[a][b]hstack=inputs=2[v]", "-map", "[v]", "-map", "1:a",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "copy", review], check=True)
    json.dump(results, open(sidecar(base, out_path, "_verify.json"), "w"), indent=2)
    failed = [r for r in results if not r["ok"]]
    print("\n%d/%d checks passed. review video: %s" % (len(results) - len(failed), len(results), review))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main(sys.argv[1])
