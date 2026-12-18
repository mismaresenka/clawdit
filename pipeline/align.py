"""Propose in-points in the raw take(s) for one reference shot.

Scores every window of the shot's length in every raw clip by how well the raw motion follows the
reference's (fine + coarse correlation), never uses the take's setup frames (walking away from the
phone after pressing record, walking up to stop it: frames.usable_range), avoids camera handling, and returns the top distinct candidates with side-by-side contact sheets so a
person or a vision model makes the final pick. Raw motion curves are cached in WORK_DIR/motion/.

usage: python3 -I align.py WORK_DIR SHOT_ID RAW [RAW ...] [--top 2]
writes WORK_DIR/candidates_<SHOT_ID>.json and WORK_DIR/sheets/<SHOT_ID>_cand<N>.png
"""
import sys, os, json, subprocess, argparse, hashlib
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from motion import motion_curves, probe

CAM_HANDLING = 0.5   # camera movement (% of frame width per frame, smoothed) that means the phone is being handled


def smooth(x, k):
    k = max(1, min(int(k), len(x)))
    return np.convolve(x, np.ones(k) / k, mode="same")[:len(x)] if len(x) else x


def raw_motion(work, path):
    """(subject motion, camera motion) of a raw take, cached per file."""
    st = os.stat(path)
    key = hashlib.md5(("v2|%s|%d|%d" % (os.path.abspath(path), st.st_size, int(st.st_mtime))).encode()).hexdigest()[:12]
    cache = os.path.join(work, "motion", "%s_%s.npz" % (os.path.splitext(os.path.basename(path))[0][:40], key))
    if os.path.exists(cache):
        z = np.load(cache); return z["subject"], z["camera"]
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    subj, cam = motion_curves(path); np.savez(cache, subject=subj, camera=cam); return subj, cam


def faces(work, path):
    """Face track of a video (frames.face_track), cached per file."""
    import frames as fr
    st = os.stat(path)
    key = hashlib.md5(("faces1|%s|%d|%d" % (os.path.abspath(path), st.st_size, int(st.st_mtime))).encode()).hexdigest()[:12]
    cache = os.path.join(work, "motion", "%s_faces_%s.npz" % (os.path.splitext(os.path.basename(path))[0][:40], key))
    if os.path.exists(cache):
        z = np.load(cache); return z["h"], z["y"]
    fh, fy = fr.face_track(path)
    os.makedirs(os.path.dirname(cache), exist_ok=True); np.savez(cache, h=fh, y=fy)
    return fh, fy


def take_range(work, path, fps):
    """(start, end, why) of the take without behind-the-scenes frames (frames.usable_range). When the
    reference itself opens without her face (a door, a walk-in), the take may open that way too: that
    much of its faceless start is performance, not setup. Likewise at the end: when the reference itself
    ends with her walking up to the lens (a slap at the camera), that much of the take's walk-up is kept."""
    import frames as fr
    fh, fy = faces(work, path)
    lo, hi, why = fr.usable_range(fh, fy, fps, subj=raw_motion(work, path)[0])
    a = os.path.join(work, "ref_analysis.json")
    if (lo or hi < len(fh)) and os.path.exists(a):
        ref = json.load(open(a, encoding="utf-8"))["reference"]
        rh, ry = faces(work, ref) if os.path.exists(ref) else (np.array([]), np.array([]))
        lead, rend, _ = fr.usable_range(rh, ry, fps) if len(rh) else (0, 0, None)
        tail = len(rh) - rend
        if lo and lead:
            lo = max(0, lo - lead)
            why = "%s; the reference also opens without her face for %d frames, so the take may too (from frame %d)" % (why, lead, lo)
        if hi < len(fh) and tail > 0:
            hi = min(len(fh), hi + tail)
            why = "%s; the reference also ends walking up to the camera for its last %d frames, so the take may too (to frame %d)" % (why, tail, hi)
    return lo, hi, why


def score_windows(ref, raw, cam, fps):
    """Correlation score per window start, and the share of each window where the camera is handled."""
    n = len(ref)
    if len(raw) < n: return np.array([]), np.array([])
    handled = smooth(cam, int(fps // 2)) >= CAM_HANDLING
    fine_k, coarse_k = int(fps // 2), int(fps * 1.5)
    rf, rc, wf, wc = smooth(ref, fine_k), smooth(ref, coarse_k), smooth(raw, fine_k), smooth(raw, coarse_k)
    scores = np.zeros(len(raw) - n + 1); share = np.zeros(len(scores))
    for o in range(len(scores)):
        a = np.corrcoef(rf, wf[o:o + n])[0, 1]; b = np.corrcoef(rc, wc[o:o + n])[0, 1]
        scores[o] = 0.5 * (np.nan_to_num(a) + np.nan_to_num(b)); share[o] = handled[o:o + n].mean()
    return scores, handled


def pick(scores, ok, top, gap):
    order, chosen = np.argsort(-scores), []
    for o in order:
        if not ok[o]: continue
        if all(abs(o - c) >= gap for c in chosen): chosen.append(int(o))
        if len(chosen) == top: break
    return chosen


def intervals(mask, fps, offset):
    out, start = [], None
    for i, v in enumerate(list(mask) + [False]):
        if v and start is None: start = i
        if not v and start is not None: out.append([round((offset + start) / fps, 2), round((offset + i) / fps, 2)]); start = None
    return out


def _frames_at(path, indices, vf, w, h):
    """Specific frames (by index) as BGR arrays, letterboxed to w x h; duplicates allowed."""
    uniq = sorted(set(int(i) for i in indices))
    sel = "+".join("eq(n\\,%d)" % i for i in uniq)
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf",
                        "select='%s',%s,scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:-1:-1" % (sel, vf, w, h, w, h),
                        "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, check=True).stdout
    imgs = [np.frombuffer(p[i:i + w * h * 3], np.uint8).reshape(h, w, 3) for i in range(0, len(p) - w * h * 3 + 1, w * h * 3)]
    got = dict(zip(uniq, imgs))
    return [got.get(int(i), np.zeros((h, w, 3), np.uint8)) for i in indices]


def sheet(ref_path, ref_shot, content, raw_path, raw_index, fps, out_png, ref_from=None):
    """Reference (top) vs raw (bottom) at 2 frames per second. raw_index(k) gives the raw frame
    shown at output frame k of the shot, so trimmed, slowed-down, padded or held fills all show
    exactly what the render will use."""
    import cv2
    cx, cy, cw, ch = content
    a = ref_shot["start_frame"] if ref_from is None else ref_from
    ks = list(range(0, ref_shot["end_frame"] - a, max(1, int(round(fps / 2)))))
    W, RH, WH = 200, int(round(200 * ch / cw / 2) * 2), 356
    ref = _frames_at(ref_path, [a + k for k in ks], "crop=%d:%d:%d:%d" % (cw, ch, cx, cy), W, RH)
    raw = _frames_at(raw_path, [raw_index(k) for k in ks], "null", W, WH)
    tiles = []
    for k, r_, w_ in zip(ks, ref, raw):
        r_ = r_.copy(); cv2.rectangle(r_, (0, 0), (96, 16), (0, 0, 0), -1)
        cv2.putText(r_, "ref %.1fs" % ((a + k) / fps), (3, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1, cv2.LINE_AA)
        w_ = w_.copy(); cv2.rectangle(w_, (0, 0), (120, 16), (0, 0, 0), -1)
        cv2.putText(w_, "raw %.2fs" % (raw_index(k) / fps), (3, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 1, cv2.LINE_AA)
        tiles.append(np.vstack([r_, np.zeros((4, W, 3), np.uint8), w_]))
    cols = min(12, len(tiles)); rows = int(np.ceil(len(tiles) / cols))
    blank = np.zeros_like(tiles[0])
    grid = [np.hstack(tiles[r * cols:(r + 1) * cols] + [blank] * (cols - len(tiles[r * cols:(r + 1) * cols]))) for r in range(rows)]
    cv2.imwrite(out_png, np.vstack(grid))


def longest_clean_run(handled):
    best, start = (0, 0), None
    for i, v in enumerate(list(handled) + [True]):
        if not v and start is None: start = i
        if v and start is not None:
            if i - start > best[1] - best[0]: best = (start, i)
            start = None
    return best


def short_take_options(shot, raw, a, L, fps):
    """Ways to fill a video shot of n frames from a clean stretch of only L frames (raw[a:a+L])."""
    n = shot["frames"]; deficit = n - L; factor = n / max(1, L); first = shot["start_frame"] == 0; opts = []
    if first and deficit <= 15:
        opts.append(dict(mode="trim", raw=raw, source_in_frame=a, timeline_trim_start=deficit,
                         quality="good" if deficit <= 10 else "ok",
                         reason="start the video %d frames (%.2fs) into the reference: audio and timing stay in sync, nothing is slowed or frozen" % (deficit, deficit / fps)))
    opts.append(dict(mode="retime", raw=raw, source_in_frame=a, source_out_frame=a + L,
                     quality="good" if factor <= 1.15 else "ok" if factor <= 1.35 else "weak",
                     reason="slow the take to %.0f%% speed (x%.2f) so it fills the shot" % (100 / factor, factor)))
    if deficit <= 6:
        opts.append(dict(mode="trim", raw=raw, source_in_frame=a, pad_end=deficit, quality="good" if deficit <= 3 else "ok",
                         reason="hold the take's last frame for %d frames (%.2fs)" % (deficit, deficit / fps)))
    rank = {"good": 0, "ok": 1, "weak": 2}
    pref = lambda o: (rank[o["quality"]], 0 if "timeline_trim_start" in o else 1 if o["mode"] == "retime" else 2)
    return sorted(opts, key=pref)


def run(work, shot_id, raws, top=2):
    A = json.load(open(os.path.join(work, "ref_analysis.json"), encoding="utf-8"))
    shot = next(s for s in A["shots"] if s["id"] == shot_id)
    fps = A["fps"]; n = shot["frames"]
    ref = np.load(os.path.join(work, "ref_motion.npy"))[shot["start_frame"]:shot["end_frame"]]
    os.makedirs(os.path.join(work, "sheets"), exist_ok=True)
    cands, notes, strategy = [], [], None
    motion, usable = {}, {}
    for raw in raws:
        if abs(probe(raw)["fps"] - fps) > 0.5:
            notes.append("%s: fps %.2f differs from reference %.2f" % (os.path.basename(raw), probe(raw)["fps"], fps))
        motion[raw] = raw_motion(work, raw)
        lo, hi, why = take_range(work, raw, fps); usable[raw] = (lo, hi)
        if why: notes.append("%s: usable frames %d-%d only (%s): never use the setup frames outside it" % (os.path.basename(raw), lo, hi, why))

    if shot.get("kind") == "still":
        # a photo in the reference: hold the best single frame of the take
        import frames as fr
        strategy = "hold: the reference shot is a still photo, so one well-chosen frame of the take is held for %d frames" % n
        rows = []
        for raw in raws:
            subj, cam = motion[raw]
            handled = smooth(cam, int(fps // 2)) >= CAM_HANDLING
            lo, hi = usable[raw]
            for r in fr.score_frames(raw, subj, handled):
                if lo <= r["frame"] < hi: rows.append(dict(r, raw=os.path.abspath(raw)))
        picks = []
        for raw in raws:
            picks += fr.best_frames([r for r in rows if r["raw"] == os.path.abspath(raw)], top=8)
        picks = sorted(picks, key=lambda r: -r["score"])[:8]
        if picks:
            sh = os.path.join(work, "sheets", "%s_stills.png" % shot_id)
            by_raw = {}
            for p_ in picks: by_raw.setdefault(p_["raw"], []).append(p_)
            for raw_, ps in by_raw.items():   # one sheet per raw take (usually just one)
                out_png = sh if len(by_raw) == 1 else sh.replace(".png", "_%s.png" % os.path.splitext(os.path.basename(raw_))[0][:20])
                fr.stills_sheet(A["reference"], shot["start_frame"] + n // 2, A["content_rect"], raw_, ps, out_png)
                for p_ in ps: p_["sheet"] = out_png
        for p_ in picks:
            cands.append(dict(mode="hold", raw=p_["raw"], source_in_frame=int(p_["frame"]), score=p_["score"],
                              quality="good", sheet=p_.get("sheet"),
                              reason="frame %d: sharp %.0f, motion %.2f, eyes %s, face %s" % (
                                  p_["frame"], p_["sharp"], p_["motion"], "n/a" if p_["eyes"] is None else "%.0f" % p_["eyes"],
                                  "in frame" if p_["face_inside"] else ("cut by frame edge" if p_["face"] else "not found"))))
    else:
        for raw in raws:
            subj, cam = motion[raw]
            scores, handled = score_windows(ref, subj, cam, fps)
            if not len(scores):
                notes.append("%s: %.2fs, shorter than %s (%.2fs)" % (os.path.basename(raw), len(subj) / fps, shot_id, n / fps)); continue
            lo, hi = usable[raw]
            inside = np.array([lo <= o and o + n <= hi for o in range(len(scores))])
            if not inside.any():
                notes.append("%s: only %d usable frames, shorter than %s (%d)" % (os.path.basename(raw), hi - lo, shot_id, n)); continue
            clean = inside & np.array([not handled[o:o + n].any() for o in range(len(scores))])
            gap = max(int(fps // 2), min(n // 4, len(scores) // 2))
            chosen = pick(scores, clean, top, gap)
            if not chosen:
                least = np.array([handled[o:o + n].mean() if inside[o] else np.inf for o in range(len(scores))])
                chosen = pick(scores - 2 * least, least <= least.min() + 0.05, top, gap)
                notes.append("%s: no window without camera handling; candidates are flagged" % os.path.basename(raw))
            for o in chosen:
                cands.append(dict(mode="trim", raw=os.path.abspath(raw), source_in_frame=o, score=round(float(scores[o]), 3),
                                  quality="good", camera_handled=intervals(handled[o:o + n], fps, o),
                                  reason="window %.2f-%.2fs of the take" % (o / fps, (o + n) / fps)))
        cands.sort(key=lambda c: -c["score"])
        strategy = "trim: pick the stretch of the take that follows the reference"
        if not cands and raws:
            # every take is too short: fill the shot anyway, with the least noticeable trick
            longest = max(raws, key=lambda r: usable[r][1] - usable[r][0])
            subj, cam = motion[longest]; lo, hi = usable[longest]
            handled = smooth(cam, int(fps // 2)) >= CAM_HANDLING
            handled[:lo] = True; handled[hi:] = True     # setup frames are never used
            a, b = longest_clean_run(handled)
            if b - a < (hi - lo) // 2:                   # camera "handling" flagged nearly everywhere: trust the face range
                a, b = lo, hi; notes.append("%s: camera movement flagged across the usable frames; using all of %d-%d" % (os.path.basename(longest), lo, hi))
            opts = short_take_options(shot, os.path.abspath(longest), a, b - a, fps)
            for o in opts: o["score"] = None
            cands = opts
            strategy = "short take: %s has %d usable frames for a %d-frame shot (%d short); recommended: %s" % (
                os.path.basename(longest), b - a, n, n - (b - a), opts[0]["reason"])
    for i, c in enumerate(cands):
        c["rank"] = i
        if c["mode"] == "hold": continue        # held frames are shown on the stills sheet
        c["sheet"] = os.path.join(work, "sheets", "%s_cand%d.png" % (shot_id, i))
        trim0 = c.get("timeline_trim_start", 0)
        nn = n - trim0
        if c["mode"] == "retime":
            span = c["source_out_frame"] - c["source_in_frame"]
            idx = lambda k, c=c, span=span, nn=nn: c["source_in_frame"] + min(span - 1, int(k * span / nn))
        else:
            last = c["source_in_frame"] + nn - c.get("pad_end", 0) - 1
            idx = lambda k, c=c, last=last: min(c["source_in_frame"] + k, last)
        sheet(A["reference"], shot, A["content_rect"], c["raw"], idx, fps, c["sheet"], ref_from=shot["start_frame"] + trim0)
    out = dict(shot=shot, strategy=strategy, candidates=cands, notes=notes)
    json.dump(out, open(os.path.join(work, "candidates_%s.json" % shot_id), "w"), indent=2)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("work"); ap.add_argument("shot_id"); ap.add_argument("raws", nargs="+")
    ap.add_argument("--top", type=int, default=2)
    a = ap.parse_args()
    r = run(a.work, a.shot_id, a.raws, a.top)
    print("strategy:", r["strategy"])
    for c in r["candidates"]:
        print("cand %d: %s %s frame %d  %s  %s" % (c["rank"], c["mode"], os.path.basename(c["raw"]), c["source_in_frame"],
                                                 c.get("quality"), c.get("reason")))
    for n in r["notes"]: print("note:", n)
