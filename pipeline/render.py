"""Render an edit plan (JSON) with FFmpeg.

Every segment takes its length from the reference shot it replaces, so the output has the
reference's frame count (minus any frames the plan trims off the start or end of the timeline).
Captions take their timing from the reference unless overridden. The reference audio is copied
bit-for-bit, or cut to match when the timeline is trimmed.

Segment modes (a segment fills one reference shot):
  trim    (default) source_in_frame: use the take from that frame on; optional pad_start/pad_end
          repeat the first/last frame that many times
  hold    source_in_frame: freeze that single frame for the whole shot (reference shot is a photo)
  retime  source_in_frame..source_out_frame (exclusive): stretched or squeezed to fill the shot
          (slow motion when the take is shorter); optional "interpolate": "blend"
  source "reference": reuse the reference's own frames (meme / insert shots)
Any segment: "fade_out": {"frames": N, "color": [r, g, b]} (default white) - its last N frames ramp
toward the colour (1/(N+1) ... N/(N+1)); the next segment carries the full colour, e.g. a white flash
taken from the reference.
Any caption: "paste_reference": [{"frame": F, "bbox": [x, y, w, h]}] - those pixels of reference frame F are
drawn over the caption image at their own place (an emoji the system font can't draw; on a plate only).
Plan-level "usable": {"<take file name>": [start, end)} - the take's usable frames set by eye, for verify's setup
check, when the face rule misreads a take (a slow lean-in read as walking up to the phone). Log it as an OVERRIDE.
Plan-level "lift_reference": [{"frames": [a, b], "bbox": [x, y, w, h]}] - the reference's on-screen text inside
bbox (reference pixels) is cut out of each reference frame a..b-1 (caption.lift_mask) and laid over the same
frames at the same place: typed-out, warped or 3D headers the font renderer can't draw. Keep bbox to the text rows.
Plan-level "timeline": {"trim_start": N, "trim_end": M} drops N frames from the start / M from the
end of the reference (video and audio together).
Plan-level "split": {"shot02": [96]} cuts a reference shot at extra frames into shot02a, shot02b, ...
(each needs its own segment), e.g. to take the fade-out from the take and the flash from the reference.

usage: python3 -I render.py PLAN.json
writes the video into output/ (next to jobs/, shared by every job), and into the plan's folder (the
job's .work/) <video>_render.json (what was rendered, frame by frame - verify.py reads it), render_cmd.txt
and caption_png/
"""
import sys, os, re, json, subprocess, unicodedata
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from caption import render as render_caption, FONTS, anchor_box, lift_mask
from motion import probe

def sidecar(work, out, suffix):
    """A working file that belongs with the deliverable `out`, kept in the job's work folder."""
    return os.path.join(work, os.path.splitext(os.path.basename(out))[0] + suffix)


def output_path(plan, A, work):
    """The plan's output path (relative to its work folder), or, when it sets none,
    final/<caption texts>.mp4: the plan's corrected texts, else the OCR reading, in screen order
    (no captions: "<reference name> recreated.mp4").
    final/studio (requests pulled from the studio) and final/inbox (clips given in the inbox) sit next to jobs/ and hold
    every job's finished video (its comparison goes to output/), so a name another job already
    took gets this job's name added."""
    if plan["output"].get("path"): return os.path.join(work, plan["output"]["path"])
    ocr = {c["id"]: c["text"] for c in A["captions"]}
    texts = [c.get("text") or ocr.get(c["id"], "") for c in plan.get("captions", [])]
    name = unicodedata.normalize("NFC", " - ".join(" ".join(t.split()) for t in texts if t.strip()))
    name = "".join(ch for ch in name if unicodedata.category(ch) not in ("So", "Cf", "Cs", "Co", "Cn")
                   and not "\ufe00" <= ch <= "\ufe0f" and not "\U0001f3fb" <= ch <= "\U0001f3ff")   # emoji, joiners, variation and skin-tone marks
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", " ".join(name.split()))
    if len(name) > 80: name = name[:80].rsplit(" ", 1)[0]      # keep Windows paths short; cut at a word
    name = name.strip(" .-") or "%s recreated" % os.path.splitext(os.path.basename(A["reference"]))[0]   # no captions: after the reference
    job = os.path.dirname(os.path.abspath(work))
    kind = "studio" if any(f.startswith("d_") for f in (os.listdir(job) if os.path.isdir(job) else [])) else "inbox"   # studio pull names raw takes d_<id>
    folder = os.path.join(os.path.dirname(os.path.dirname(job)), "final", kind)
    p = os.path.join(folder, name + ".mp4")
    if (os.path.exists(p) or os.path.exists(review_path(p))) and not os.path.exists(sidecar(work, p, "_render.json")):   # output/ is shared by both
        p = os.path.join(folder, "%s (%s).mp4" % (name, os.path.basename(job)))
    return p


def review_path(out):
    """The side-by-side comparison of a finished video: output/<name>_review.mp4 when the video is in final/ or
    final/<kind>/ (user's rule: final/ holds only videos, output/ only comparisons, in one folder), else next to the video."""
    folder, stem = os.path.split(os.path.splitext(out)[0])
    if os.path.basename(os.path.dirname(folder)) == "final": folder = os.path.dirname(folder)
    if os.path.basename(folder) == "final": folder = os.path.join(os.path.dirname(folder), "output")
    return os.path.join(folder, stem + "_review.mp4")


def drop_renamed(work, out):
    """This job's caption-named video under an earlier name (its captions were corrected since): removed from
    final/ with its review and working files, so final/ only holds each job's current video."""
    keep, folder = os.path.basename(sidecar(work, out, "_render.json")), os.path.dirname(out)
    for n in os.listdir(work):
        if n.endswith("_render.json") and n != keep:
            stem = n[:-len("_render.json")]
            for p in (os.path.join(folder, stem + ".mp4"), review_path(os.path.join(folder, stem + ".mp4")), os.path.join(work, n), os.path.join(work, stem + "_verify.json")):
                if os.path.exists(p): os.remove(p)


IG_TOP_SAFE = 0.14   # top share of a 9:16 reel covered by Instagram's header UI


def font_spec(f):
    """Plan font override: a bundled font name ("DM Sans Bold"), a font file path, or a spec dict."""
    if not f: return None
    if isinstance(f, dict): return f
    named = next((x for x in FONTS if x["name"].lower() == str(f).lower()), None)
    return named or dict(path=f)


def plan_shots(plan, A):
    """The reference shots, with any plan-level "split" applied (shot02 -> shot02a, shot02b, ...)."""
    out = []
    for s in A["shots"]:
        at = sorted(f for f in plan.get("split", {}).get(s["id"], []) if s["start_frame"] < f < s["end_frame"])
        if not at: out.append(s); continue
        for j, (a, b) in enumerate(zip([s["start_frame"]] + at, at + [s["end_frame"]])):
            out.append(dict(s, id=s["id"] + "abcdefghij"[j], start_frame=a, end_frame=b, frames=b - a))
    return out


def fade_curve(seg, kind, n):
    """Per output frame of a segment, how far its fade_out or fade_in has turned it into the fade's colour
    (0 = not at all). These are exactly ffmpeg's fade steps as render.py sets them up."""
    f = [0.0] * n; N = int(seg.get(kind, {}).get("frames", 0))
    for k in range(N):
        if kind == "fade_out": f[n - N + k] = (k + 1) / (N + 1)
        else: f[k] = 1 - k / N
    return f


def fade_factors(seg, n):
    """Per output frame, how far it is faded by either fade (0 = not at all)."""
    return [max(a, b) for a, b in zip(fade_curve(seg, "fade_out", n), fade_curve(seg, "fade_in", n))]


def effective_segments(plan, A):
    """Segments as rendered: output position, length, mode and source frames, after timeline trims."""
    shots = {s["id"]: s for s in plan_shots(plan, A)}
    tl = plan.get("timeline", {}); t0 = int(tl.get("trim_start", 0)); t1 = A["frames"] - int(tl.get("trim_end", 0))
    out, pos = [], 0
    for seg in plan["segments"]:
        shot = shots[seg["shot"]]
        a, b = max(shot["start_frame"], t0), min(shot["end_frame"], t1)
        if b <= a: continue
        n = b - a
        if not 0 <= int(seg.get("fade_out", {}).get("frames", 0)) + int(seg.get("fade_in", {}).get("frames", 0)) < n:
            sys.exit("%s: fade_out + fade_in frames must be fewer than the shot's %d frames" % (seg["shot"], n))
        src = seg.get("source", "reference")
        mode = "reference" if src == "reference" else seg.get("mode", "trim")
        e = dict(seg, shot_frames=[a, b], pos=pos, n=n, mode=mode, ref_offset=a - shot["start_frame"])
        if mode == "trim":
            e["pad_start"] = int(seg.get("pad_start", 0)); e["pad_end"] = int(seg.get("pad_end", 0))
            # a trimmed timeline start eats into the take's first frames only if the plan says so (keep_in)
            e["take_frames"] = n - e["pad_start"] - e["pad_end"]
        out.append(e); pos += n
    return out, t0, t1


def take_frame(seg, k):
    """Source frame shown at frame k of a take segment (None for reference frames)."""
    if seg["mode"] == "reference": return None
    a = int(seg["source_in_frame"])
    if seg["mode"] == "hold": return a
    if seg["mode"] == "retime": return a + int(k * (int(seg["source_out_frame"]) - a) / seg["n"])
    return a + min(max(k - seg.get("pad_start", 0), 0), seg["take_frames"] - 1)


def face_boxes(segs, frames, W, H, rel, per=8):
    """Her face (x, y, w, h in output pixels) on up to `per` output frames of [a, b), from the take frames under
    them (a caption on the output would hide what it covers). Reference frames and frames with no face are skipped."""
    import cv2
    from frames import _face_detector
    from motion import probe
    a, b = frames; out = []
    for t in sorted(set(np.linspace(a, b - 1, per).astype(int))):
        seg = next((s for s in segs if s["pos"] <= t < s["pos"] + s["n"]), None)
        if not seg or seg["mode"] == "reference" or seg.get("fit", "fill") != "fill": continue
        path = rel(seg["source"]); cap = cv2.VideoCapture(path); cap.set(cv2.CAP_PROP_POS_FRAMES, take_frame(seg, t - seg["pos"]))
        ok, f = cap.read()
        if not ok: continue
        sh, sw = f.shape[:2]; det = _face_detector(sw, sh); fs = det.detect(f)[1] if det is not None else None
        if fs is None or not len(fs): continue
        x, y, w, h = max(fs, key=lambda r: r[2] * r[3])[:4]
        r = seg.get("reframe", {}); z = float(r.get("zoom", 1.0)); s = max(W * z / sw, H * z / sh)
        ox, oy = (sw * s - W) * r.get("x", 0.5), (sh * s - H) * r.get("y", 0.5)
        out.append((x * s - ox, y * s - oy, w * s, h * s))
    return stray_faces_dropped(out)


def stray_faces_dropped(faces):
    """A detection far from where her face is in the other frames is a false one (water job: a 292 px "face" in a
    corner sent the caption to 80% height): dropped when its centre is over 2 face heights from the median centre."""
    if len(faces) < 3: return faces
    mx = float(np.median([x + w / 2 for x, y, w, h in faces])); my = float(np.median([y + h / 2 for x, y, w, h in faces]))
    mh = float(np.median([h for x, y, w, h in faces]))
    return [f for f in faces if np.hypot(f[0] + f[2] / 2 - mx, f[1] + f[3] / 2 - my) <= 2 * mh]


def covers(box, faces):
    """Share of the frames where the caption box covers more than 10% of her face."""
    X, Y, PW, PH = box
    hit = [max(0, min(X + PW, x + w) - max(X, x)) * max(0, min(Y + PH, y + h) - max(Y, y)) > 0.1 * w * h for x, y, w, h in faces]
    return sum(hit) / len(hit) if hit else 0.0


def clear_of_face(box, faces, W, H, margin=0.02):
    """A caption box moved off her face, as little as possible (user's rule): just above her head or just under her
    chin, whichever is nearer its place (above may reach into Instagram's header area, never off screen), else 15%
    smaller and tried again. Returns (box, how) or (box, None) when it can't be cleared."""
    X, Y, PW, PH = box
    top, bot = min(y for x, y, w, h in faces), max(y + h for x, y, w, h in faces)
    m = margin * H
    for k in (1.0, 0.85, 0.72):
        pw, ph = PW * k, PH * k; nx = X + (PW - pw) / 2; size = " at %d%% size" % (100 * k) if k < 1 else ""
        fits = [(y, how) for y, how in ((top - m - ph, "above her face"), (bot + m, "below her face")) if 0.02 * H <= y and y + ph <= 0.97 * H]
        if fits:
            y, how = min(fits, key=lambda o: abs(o[0] + ph / 2 - (Y + PH / 2)))
            return [round(nx), round(y), round(pw), round(ph)], how + size
    return box, None


def main(plan_path):
    sys.stdout.reconfigure(errors="replace")    # caption-named paths must not crash a cp1252 console
    plan = json.load(open(plan_path, encoding="utf-8"))
    base = os.path.dirname(os.path.abspath(plan_path))
    rel = lambda p: p if os.path.isabs(p) else os.path.join(base, p)
    A = json.load(open(rel(plan["analysis"]), encoding="utf-8"))
    out = dict(plan["output"], path=output_path(plan, A, base)); W, H = out["width"], out["height"]; fps = A["fps"]
    cx, cy, cw, ch = A["content_rect"]
    segs, t0, t1 = effective_segments(plan, A)
    total = sum(s["n"] for s in segs)
    if total != t1 - t0:
        sys.exit("plan covers %d frames but the (trimmed) reference has %d - every shot needs a segment" % (total, t1 - t0))

    inputs, idx = [], {}
    def inp(path):
        path = rel(path) if path != "reference" else A["reference"]
        if path not in idx: idx[path] = len(inputs); inputs.append(path)
        return idx[path]
    ref_in = inp("reference")

    # ---- captions: plates and positions (decided first: reference clips are aligned to them)
    scale = W / A["width"]
    caps = {c["id"]: c for c in A["captions"]}
    cap_dir = os.path.join(base, "caption_png")
    os.makedirs(cap_dir, exist_ok=True); placed = []
    for j, c in enumerate(plan.get("captions", [])):
        ref = caps.get(c.get("id"), {})
        style = c.get("style") or ref["style"]
        text = c.get("text") or ref["text"]
        s = max(0, c.get("start_frame", ref.get("start_frame")) - t0)
        e = min(t1, c.get("end_frame", ref.get("end_frame"))) - t0
        if e <= s: continue
        png, pw, ph = render_caption(text, style, scale, os.path.join(cap_dir, "cap%02d.png" % j), font=font_spec(c.get("font")))
        if c.get("paste_reference"):   # the reference's own pixels over the caption (an emoji the system font can't draw), on a plate
            from PIL import Image
            from analyze_ref import get_frame
            im = Image.open(png).convert("RGBA"); ax, ay = anchor_box(style)[:2]
            for p_ in c["paste_reference"]:
                x, y, w, h = p_["bbox"]; patch = get_frame(A["reference"], p_["frame"])[y:y + h, x:x + w, ::-1].copy()
                im.paste(Image.fromarray(patch).resize((round(w * scale), round(h * scale)), Image.LANCZOS), (round((x - ax) * scale), round((y - ay) * scale)))
            im.save(png)
        if "center" in c:
            ccx, ccy = c["center"]
        else:   # keep the caption's place relative to the picture, below Instagram's header
            bx, by, bw, bh = anchor_box(style)
            ccx = (bx + bw / 2) / A["width"]
            ccy = ((by + bh / 2) - cy) / ch if out.get("layout", "fill") == "fill" else (by + bh / 2) / A["height"]
            ccy = max(ccy, IG_TOP_SAFE + ph / 2 / H)
        box = [round(ccx * W - pw / 2), round(ccy * H - ph / 2), pw, ph]; moved = None
        faces = face_boxes(segs, (s, e), W, H, rel) if "center" not in c and not c.get("keep_place") else []
        if faces and covers(box, faces) >= 0.25:     # her face must stay visible (user's rule): move the caption off it
            new, how = clear_of_face(box, faces, W, H)
            if how:
                if new[2] != pw:                     # smaller: redraw at that size
                    png, pw, ph = render_caption(text, style, scale * new[2] / pw, png, font=font_spec(c.get("font")))
                    new = [new[0], new[1], pw, ph]
                moved = "moved %s (it covered her face in %d%% of its frames)" % (how, round(100 * covers(box, faces)))
                print("caption %r: %s" % (text.split("\n")[0][:40], moved)); box = new
            else:
                print("caption %r covers her face and can't be moved clear of it, CHECK" % text.split("\n")[0][:40])
        placed.append(dict(text=text, ref=ref, style=style, frames=[s, e], png=png, box=box, moved=moved))

    chains, labels = [], []
    for i, seg in enumerate(segs):
        n, mode = seg["n"], seg["mode"]
        src = seg.get("source", "reference")
        k = inp(src)
        # frames map one to one (source frame k -> output slot k), as the plan, analysis and verify count them:
        # no fps= resampling up front, which drifts a take of another frame rate and can drop a stream's last frame
        one = "setpts=N/(%s*TB)" % fps
        f = []
        if mode == "reference":
            a = seg["shot_frames"][0]
            f += ["trim=start_frame=%d:end_frame=%d" % (a, a + n), one]
            if A["letterboxed"]: f.append("crop=%d:%d:%d:%d" % (cw, ch, cx, cy))
        elif mode == "hold":
            a = int(seg["source_in_frame"])
            # timestamps set after tpad: its clones are spaced at the source's frame rate (a 24 fps clip's would last 25% too long)
            f += ["trim=start_frame=%d:end_frame=%d" % (a, a + 1), "tpad=stop=%d:stop_mode=clone" % (n - 1), one]
        elif mode == "retime":
            a, b = int(seg["source_in_frame"]), int(seg["source_out_frame"])
            f += ["trim=start_frame=%d:end_frame=%d" % (a, b), "setpts=N*%f/(%s*TB)" % (n / (b - a), fps)]
            if seg.get("interpolate") == "blend": f.append("minterpolate=fps=%s:mi_mode=blend" % fps)
            f += ["fps=%s" % fps, "tpad=stop=%d:stop_mode=clone" % 2, "trim=end_frame=%d" % n, "setpts=PTS-STARTPTS"]
        else:   # trim (+ pads)
            a = int(seg["source_in_frame"]); m = seg["take_frames"]
            f.append("trim=start_frame=%d:end_frame=%d" % (a, a + m))
            if seg["pad_start"] or seg["pad_end"]:
                f.append("tpad=start=%d:stop=%d:start_mode=clone:stop_mode=clone" % (seg["pad_start"], seg["pad_end"]))
            f.append(one)
        fit = seg.get("fit", "fill" if mode != "reference" else "fit")
        if fit == "fill":
            r = seg.get("reframe", {}); z = float(r.get("zoom", 1.0))
            f.append("scale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos" % (round(W * z), round(H * z)))
            f.append("crop=%d:%d:(iw-%d)*%s:(ih-%d)*%s" % (W, H, W, r.get("x", 0.5), H, r.get("y", 0.5)))
        else:
            sw, sh = (cw, ch) if src == "reference" else (probe(rel(src))["width"], probe(rel(src))["height"])
            fs = min(W / sw, H / sh); fw, fh = round(sw * fs / 2) * 2, round(sh * fs / 2) * 2
            px, py = (W - fw) // 2, (H - fh) // 2
            # a reference clip carries its caption burned in: slide it so that caption sits exactly
            # where the same caption is drawn in the rest of the video
            if src == "reference" and seg.get("align_burned_caption", True):
                for c in placed:
                    rc = c["ref"]
                    if not rc: continue
                    a0, a1 = seg["pos"], seg["pos"] + n
                    sf = seg["shot_frames"]
                    if rc["start_frame"] < sf[1] and rc["end_frame"] > sf[0] and c["frames"][0] < a1 and c["frames"][1] > a0:
                        bx, by, bw, bh = anchor_box(rc["style"])
                        X, Y, PW, PH = c["box"]
                        px = int(round(X + PW / 2 - (bx + bw / 2 - cx) * fs))
                        py = int(round(Y + PH / 2 - (by + bh / 2 - cy) * fs))
                        px, py = min(max(px, 0), W - fw), min(max(py, 0), H - fh)
                        break
            f.append("scale=%d:%d:flags=lanczos" % (fw, fh))
            f.append("pad=%d:%d:%d:%d:black" % (W, H, px, py))
            seg["place"] = [px, py, fw, fh]
        if seg.get("fade_out"):
            N = int(seg["fade_out"]["frames"]); r_, g_, b_ = seg["fade_out"].get("color", [255, 255, 255])
            f.append("fade=t=out:start_frame=%d:nb_frames=%d:color=0x%02x%02x%02x" % (n - N - 1, N + 1, r_, g_, b_))
        if seg.get("fade_in"):
            N = int(seg["fade_in"]["frames"]); r_, g_, b_ = seg["fade_in"].get("color", [255, 255, 255])
            f.append("fade=t=in:start_frame=0:nb_frames=%d:color=0x%02x%02x%02x" % (N, r_, g_, b_))
        f += ["setsar=1", "format=yuv420p"]
        chains.append("[%d:v]%s[s%d]" % (k, ",".join(f), i)); labels.append("[s%d]" % i)
    chains.append("%sconcat=n=%d:v=1:a=0[base]" % ("".join(labels), len(labels)))

    # ---- caption overlays. Over reference clips a plain-text caption that is already burned in is
    # not drawn again (it would double up); boxed captions are drawn, their plate covers the original.
    last, report, in_opts, lifts = "base", [], {}, []
    for j, L in enumerate(plan.get("lift_reference", [])):
        import cv2
        (a, b), (x, y, w, h) = L["frames"], L["bbox"]; a, b = max(a, t0), min(b, t1)
        if b <= a: continue
        d = os.path.join(base, "lift%02d" % j); os.makedirs(d, exist_ok=True)
        cap = cv2.VideoCapture(A["reference"]); cap.set(cv2.CAP_PROP_POS_FRAMES, a)
        for i in range(a, b):
            ok, fr = cap.read()
            if not ok: sys.exit("lift_reference: reference frame %d unreadable" % i)
            crop = fr[y:y + h, x:x + w]
            rgba = cv2.resize(cv2.merge([*cv2.split(crop), lift_mask(crop)]), (round(w * scale), round(h * scale)), interpolation=cv2.INTER_LANCZOS4)
            cv2.imwrite(os.path.join(d, "%05d.png" % i), rgba)
        k = len(inputs); inputs.append(os.path.join(d, "%05d.png")); in_opts[k] = ["-framerate", str(fps), "-start_number", str(a)]
        X = round((x - (cx if out.get("layout", "fill") == "fill" else 0)) * scale); Y = round((y - (cy if out.get("layout", "fill") == "fill" else 0)) * scale)
        chains.append("[%d:v]setpts=PTS-STARTPTS+%d/(%s*TB)[l%d]" % (k, a - t0, fps, j))
        chains.append("[%s][l%d]overlay=%d:%d:eof_action=pass[lo%d]" % (last, j, X, Y, j)); last = "lo%d" % j
        lifts.append(dict(frames=[a - t0, b - t0], ref_frames=[a, b], box=[X, Y, round(w * scale), round(h * scale)], dir=d))
    for j, c in enumerate(placed):
        x, y, pw, ph = c["box"]; s, e = c["frames"]
        skip = []
        if c["ref"] and not c["style"].get("plate"):
            for seg in segs:
                if seg["mode"] != "reference": continue
                sf = seg["shot_frames"]
                if c["ref"]["start_frame"] < sf[1] and c["ref"]["end_frame"] > sf[0]:
                    skip.append((seg["pos"], seg["pos"] + seg["n"]))
        on = "between(n,%d,%d)" % (s, e - 1)
        if skip: on = "%s*not(%s)" % (on, "+".join("between(n,%d,%d)" % (a, b - 1) for a, b in skip))
        k = len(inputs); inputs.append(c["png"])
        chains.append("[%s][%d:v]overlay=%d:%d:enable='%s'[c%d]" % (last, k, x, y, on, j))
        last = "c%d" % j
        report.append(dict(text=c["text"], frames=[s, e], box=c["box"], png=c["png"], burned_in=skip, **({"moved": c["moved"]} if c.get("moved") else {})))
    chains.append("[%s]format=yuv420p[vout]" % last)

    trimmed = t0 > 0 or t1 < A["frames"]
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for i_, p in enumerate(inputs): cmd += in_opts.get(i_, []) + ["-i", p]
    cmd += ["-filter_complex", ";".join(chains), "-map", "[vout]", "-map", "%d:a:0?" % ref_in, "-r", str(fps),
            "-c:v", "libx264", "-preset", out.get("preset", "veryfast"), "-crf", str(out.get("crf", 18)),
            "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
    if trimmed:   # cut the reference audio exactly like the video
        cmd += ["-af", "atrim=start=%f:end=%f,asetpts=PTS-STARTPTS" % (t0 / fps, t1 / fps), "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-c:a", "copy"]
    cmd += ["-movflags", "+faststart", rel(out["path"])]
    os.makedirs(os.path.dirname(out["path"]), exist_ok=True)
    if not plan["output"].get("path"): drop_renamed(base, out["path"])
    open(os.path.join(base, "render_cmd.txt"), "w").write(" ".join(cmd))
    subprocess.run(cmd, check=True)
    json.dump(dict(frames=total, timeline=dict(trim_start=t0, trim_end=A["frames"] - t1), segments=segs,
                   captions=report, lifts=lifts, inputs=inputs),
              open(sidecar(base, out["path"], "_render.json"), "w"), indent=2)
    print("rendered", rel(out["path"]), "frames", total)


if __name__ == "__main__":
    main(sys.argv[1])
