"""Prepare a job folder: work out which file is the reference and which are raw takes, then run the
reference analysis and score every shot against every raw take.

Drop the files into jobs/<name>/ exactly as downloaded, then:
    python pipeline/prepare.py jobs/<name>

How files are told apart (first rule that settles it wins):
  1. File name: reference = starts with "ref_" or contains "creator-preview"/"reference";
     raw takes = everything else (e.g. "d_<id>.mov", "IMG_1234.MOV").
  2. Content: the reference has an audio track and no camera make/model tag;
     raw takes carry the phone's make/model tag (iPhone/Android) or have no audio.
  If neither settles it, nothing is guessed: job.json gets status "needs_input" and exit code 2.
Raw takes are ordered by their recording time (camera metadata), then by name.

Writes into jobs/<name>/.work/ (hidden: the job folder shows only the user's media): job.json, ref_analysis.json, candidates_<shot>.json, sheets/*.png,
plan.draft.json (top-scoring candidate per shot - must be checked against the sheets before use).
"""
import sys, os, re, json, subprocess
from concurrent.futures import ThreadPoolExecutor
import numpy as np, cv2
from PIL import Image
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze_ref import analyze, ANALYSIS_VERSION
import align
from caption import render as render_caption, FONTS

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
REF_NAME = [r"^ref[_\-]", r"creator-preview", r"reference"]
SKIP_NAME = [r"^recreated", r"_review\.mp4$"]


def info(path):
    j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                                  capture_output=True, text=True, check=True).stdout)
    tags = {k.lower(): v for k, v in j["format"].get("tags", {}).items()}
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    rot = 0
    for sd in (v or {}).get("side_data_list", []) or []:
        rot = int(sd.get("rotation", rot))
    w, h = (v["width"], v["height"]) if v else (0, 0)
    if abs(rot) % 180 == 90: w, h = h, w
    make = tags.get("com.apple.quicktime.make") or tags.get("make") or tags.get("com.android.manufacturer")
    model = tags.get("com.apple.quicktime.model") or tags.get("model") or tags.get("com.android.model")
    created = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time")
    return dict(path=os.path.abspath(path), name=os.path.basename(path), width=w, height=h,
                duration=round(float(j["format"].get("duration", 0)), 3),
                has_audio=any(s["codec_type"] == "audio" for s in j["streams"]),
                camera=" ".join(x for x in (make, model) if x) or None, created=created)


def classify(files):
    by_name = [f for f in files if any(re.search(p, f["name"], re.I) for p in REF_NAME)]
    if len(by_name) == 1:
        return by_name[0], "file name"
    by_content = [f for f in (by_name or files) if f["has_audio"] and not f["camera"]]
    if len(by_content) == 1:
        return by_content[0], "content (has audio, no camera tag)"
    return None, "ambiguous: %d name matches, %d content matches" % (len(by_name), len(by_content))


def shot_sheet(A, out_png):
    cap = cv2.VideoCapture(A["reference"]); rows = []
    cx, cy, cw, ch = A["content_rect"]
    for s in A["shots"]:
        idx = np.linspace(s["start_frame"], s["end_frame"] - 1, 4).astype(int); tiles = []
        for i in idx:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(i)); ok, f = cap.read()
            f = f[cy:cy + ch, cx:cx + cw] if ok else np.zeros((ch, cw, 3), np.uint8)
            tiles.append(cv2.resize(f, (240, int(240 * ch / cw))))
        row = np.hstack(tiles)
        label = np.zeros((26, row.shape[1], 3), np.uint8)
        cv2.putText(label, "%s  %.2f-%.2fs  (%d frames)" % (s["id"], s["start_s"], s["end_s"], s["frames"]),
                    (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1, cv2.LINE_AA)
        rows += [label, row]
    cv2.imwrite(out_png, np.vstack(rows))


def wrap_like(text, widths, font=None):
    """The brief's exact text broken into as many lines as the reference shows: the split whose line
    widths, measured in the caption's font, are most in proportion to the reference's measured line
    widths (these hold even when OCR garbled or dropped words)."""
    import itertools
    from caption import load_font, _line_width, emoji_font
    words = text.split(); n = len(widths)
    if n < 2 or len(words) < n: return text
    f = load_font(font, 100) if font else None; ef = emoji_font(100)
    width = lambda t: _line_width(t, f, ef) if f else len(t)
    want = np.array(widths, float) / max(widths); best = None
    for cuts in itertools.combinations(range(1, len(words)), n - 1):
        lines = [" ".join(words[a:b]) for a, b in zip((0,) + cuts, cuts + (len(words),))]
        w = np.array([width(l) for l in lines], float); err = np.abs(w / w.max() - want).sum()
        if best is None or err < best[0]: best = (err, lines)
    return "\n".join(best[1])


def brief_texts(plan, A, sorted_from, notes):
    """Caption texts from the studio brief (exact copy) instead of OCR, when it lists one text per caption."""
    want = sorted_from.get("captions") or []
    if not want: return
    from analyze_ref import brief_of, norm, covered
    keys = [norm(t) for t in want]; keep, got = [], set()
    # other quoted on-screen words the overlay section lists ('one word at a time: "palm oil", "sugar"')
    sec = sorted_from.get("brief", ""); sec = sec[sec.find("[Text Overlay]"):].split("\n[", 1)[0] if "[Text Overlay]" in sec else ""
    extra = [t for t in dict.fromkeys(re.findall(r'"([^"\n]{2,60})"', sec)) if norm(t) not in keys]
    for c in sorted(A["captions"], key=lambda c: c["start_frame"]):
        i = brief_of(c["text"], keys)
        j = None if i is not None else brief_of(c["text"], [norm(t) for t in extra])
        if j is not None:
            keep.append(dict(id=c["id"], text=extra[j]))
            notes.append("captions: %s %r (frames %d-%d) read as %r, a word the brief's overlay lists" % (c["id"], c["text"], c["start_frame"], c["end_frame"], extra[j]))
            continue
        if i is None:
            notes.append("captions: %s %r (frames %d-%d) is not in the brief: left out (text burned into an insert, or OCR noise), CHECK"
                         % (c["id"], c["text"], c["start_frame"], c["end_frame"])); continue
        # the same brief caption read twice at once (elsewhere on screen): one is a misread, keep the whole, longer reading
        whole = covered(keys[i], norm(c["text"])) >= 0.6       # reads the whole caption, not one row of it
        dup = next((k for k in keep if k.get("_i") == i and (k["_w"] or whole) and k["_s"] < c["end_frame"] and c["start_frame"] < k["_e"]), None)
        if dup:   # once one reading holds the whole caption, another at the same time is redundant (rows of it are not whole)
            short, long_ = sorted([dup, dict(id=c["id"], _s=c["start_frame"], _e=c["end_frame"], _w=whole)], key=lambda k: (k["_w"], k["_e"] - k["_s"]))
            notes.append("captions: %s (frames %d-%d) repeats brief caption %r while %s shows it: left out (a misread elsewhere on screen), CHECK"
                         % (short["id"], short["_s"], short["_e"], want[i], long_["id"]))
            if short is dup: keep.remove(dup)
            else: continue
        keep.append(dict(id=c["id"], text=wrap_like(want[i], [l["glyph_bbox"][2] for l in c["style"]["lines"]], c["style"].get("font")),
                         _i=i, _s=c["start_frame"], _e=c["end_frame"], _w=whole)); got.add(i)
    plan["captions"] = [{k: v for k, v in c.items() if not k.startswith("_")} for c in keep]
    for i in sorted(set(range(len(want))) - got):
        notes.append("captions: brief caption %r was not found on screen by OCR: add it by hand, CHECK" % want[i])
    notes.append("captions: AUTO text from the studio brief (exact copy), line breaks matched to the reference's line widths")
    if "emoji" in sorted_from.get("brief", "").lower():
        notes.append("captions: the brief mentions an emoji, which it gives only in words: add it from the crop, CHECK")


HOLD_MAX = 6    # frames: a clip ending this close to the reference's end holds its last frame (unseen); further, the reel ends with it


def synced_draft(plan, A, raw, work, synced):
    """Draft for a clip already cut to the reference's audio: every shot shows the clip at the same moment
    (frames mapped by time, so a 24 fps clip in a 30 fps reel keeps its speed). Shots that show someone else
    than the reel's creator (a meme: face identity), crowds, shots with no face (the user wants the reference's own
    footage wherever her face isn't needed) and clips framed on black come from the reference.
    A clip that ends early keeps its timing: up to HOLD_MAX frames short it holds its last frame, beyond that
    the reel ends where the clip does (a long freeze looks broken; the approved clip ends there too)."""
    import frames as fr
    from motion import probe
    p = probe(raw["path"]); rf, off, last = p["fps"], float(synced.get("offset_s", 0)), p["frames"]
    at = lambda f: int(round((f / A["fps"] + off) * rf))      # reference frame -> clip frame at the same moment
    end = min(A["frames"], int(np.ceil((last / rf - off) * A["fps"])))     # first reference frame past the clip's end
    if A["frames"] - end > HOLD_MAX:
        plan["timeline"] = dict(trim_end=A["frames"] - end)
        plan["notes"].append("timeline: the clip ends %.2fs before the reference (it has frames 0-%d): the reel ends with it (trim_end %d; "
                             "the reference audio is cut there too). Alternative: hold its last frame" % ((A["frames"] - end) / A["fps"], last - 1, A["frames"] - end))
    faces = fr.face_ids(A["reference"], [(s["start_frame"], s["end_frame"]) for s in A["shots"]]) if len(A["shots"]) > 1 else [[]]
    creator = next((f for f in faces if f), [])                # the reel's creator: the first shot that shows a face
    ranges = [(s["start_frame"], s["end_frame"]) for s in A["shots"]]
    mine = [i for i, f in enumerate(faces) if f and fr.likeness(f, creator) >= fr.SAME_PERSON]   # her own shots, by face
    src = os.path.relpath(raw["path"], work)
    for s, f in zip(A["shots"], faces + [[]] * len(A["shots"])):
        if s.get("picture", 1) < 0.6:
            plan["segments"].append(dict(shot=s["id"], source="reference"))
            plan["notes"].append("%s: AUTO reference - only %d%% of the frame is picture (framed on black), so it is an added clip" % (s["id"], 100 * s["picture"]))
            continue
        like = fr.likeness(f, creator) if f is not creator else 1.0
        if s is not A["shots"][0] and (like is None or like < fr.SAME_PERSON) and (n := fr.face_count(A["reference"], s["start_frame"], s["end_frame"])) >= fr.CROWD:
            plan["segments"].append(dict(shot=s["id"], source="reference"))   # the clip can only have an AI remake of a crowd
            plan["notes"].append("%s: AUTO reference - a crowd (%d faces in every frame), not her performance" % (s["id"], n))
            continue
        if len(A["shots"]) > 1 and like is not None and like < fr.OTHER_PERSON:
            plan["segments"].append(dict(shot=s["id"], source="reference"))
            plan["notes"].append("%s: AUTO reference - a meme: it shows someone else than the reel's creator (face likeness %.2f)" % (s["id"], like))
            continue
        if creator and like is None:   # user's rule (2026-12-24): the reference's own footage wherever her face isn't needed,
            plan["segments"].append(dict(shot=s["id"], source="reference"))   # even when the clip remakes the shot
            d = fr.scene_distance(A["reference"], ranges, A["shots"].index(s), mine) if mine else None
            plan["notes"].append("%s: AUTO reference - no face in it, so the reference's own footage (%s)" % (s["id"],
                                 "another scene than her shots, a meme" if d is not None and d > fr.OTHER_SCENE else "her own faceless shot: body, hands, close-up"))
            continue
        if s is not A["shots"][0] and creator and like is not None:
            if like < fr.SAME_PERSON: plan["notes"].append("%s: face likeness to the creator %.2f, between same and other person: kept from the clip, CHECK" % (s["id"], like))
        a, b = at(s["start_frame"]), at(s["end_frame"])
        if a >= last:                             # the clip ended before this shot: hold its last frame (cut away by trim_end when long)
            plan["segments"].append(dict(shot=s["id"], source=src, mode="hold", source_in_frame=last - 1)); continue
        if end < s["end_frame"] and "timeline" not in plan:   # a few frames short: timing kept exactly, the rest holds the last frame
            plan.setdefault("split", {})[s["id"]] = [end]
            plan["segments"] += [dict(shot=s["id"] + "a", source=src, mode="retime", source_in_frame=max(0, a), source_out_frame=last),
                                 dict(shot=s["id"] + "b", source=src, mode="hold", source_in_frame=last - 1)]
            plan["notes"].append("%s: the clip ends %d frames before the reference: its last frame is held for them" % (s["id"], s["end_frame"] - end))
        else:
            seg = dict(shot=s["id"], source=src, mode="trim" if abs(rf - A["fps"]) < 1e-3 and b <= last else "retime", source_in_frame=max(0, a))
            if seg["mode"] == "retime": seg["source_out_frame"] = min(b, last)
            plan["segments"].append(seg)
        if a < 0:   # shortcut: clips always start with the reference audio (user, 2026-12-22); flagged if one doesn't
            plan["notes"].append("%s: the clip starts %.2fs after the reference: its start is squeezed into the shot, CHECK" % (s["id"], -a / rf))
        plan["notes"].append("%s: AUTO synced - clip frames %d-%d at the reference's time (%.0f fps clip)" % (s["id"], max(0, a), min(b, last), rf))
    snap_to_clip_cuts(plan, src, raw["path"], A, rf)
    if plan.get("timeline", {}).get("trim_end"):    # the shots past the clip's end come from the reference: the reel keeps its length
        late = {s["id"] for s in A["shots"] if s["end_frame"] > end}
        if late and all(g["source"] == "reference" for g in plan["segments"] if g["shot"].rstrip("ab") in late):
            del plan["timeline"]
            plan["notes"].append("timeline: the shots after the clip's end come from the reference, so the reel keeps its full length (no trim_end)")


SNAP_CUT = 6   # clip frames (0.25 s at 24 fps): a clip's own cut this close to a shot's edge is the same cut, a little early or late


def snap_to_clip_cuts(plan, src, path, A, rf):
    """An AI clip cuts on its own, often a few frames off the reference's cut: the clip's next shot (its remake of an
    insert) then shows for a frame or two before the reference's shot (ref n_a_t_k: clip cut at 112 = output frame 140,
    reference cut at 141). A clip segment ends (or starts) at the clip's own cut when one lies within SNAP_CUT frames
    inside it, and is retimed to keep its length."""
    import frames as fr
    cuts = None
    for g in plan["segments"]:
        if g["source"] != src or g.get("mode") not in ("trim", "retime"): continue
        n = next((s["end_frame"] - s["start_frame"] for s in A["shots"] if s["id"] == g["shot"]), None)
        if "source_out_frame" not in g and n is None: continue          # a split part (shot00a): its length isn't a shot's
        a = g["source_in_frame"]; b = g.get("source_out_frame", a + (n or 0))
        cuts = fr.clip_cuts(path) if cuts is None else cuts
        end = max((c for c in cuts if b - SNAP_CUT <= c < b), default=None)
        start = min((c for c in cuts if a < c <= a + SNAP_CUT), default=None)
        if end or start:
            g.update(mode="retime", source_in_frame=start or a, source_out_frame=end or b)
            plan["notes"].append("%s: AUTO the clip cuts to another shot at its frame %d, %d frame(s) %s the reference's cut: the segment %s there "
                                 "(retimed %d-%d), so the clip's next shot never shows" % (g["shot"], end or start, (b - end) if end else (start - a),
                                 "before" if end else "after", "ends" if end else "starts", g["source_in_frame"], g["source_out_frame"]))


def drop_inside_reference(plan, A):
    """Text shown only inside shots taken from the reference (a screenshot, a meme's own caption, a sign) comes
    with those frames: it is no caption to draw. A caption that runs into one of her shots is kept."""
    ref = {s["shot"] for s in plan["segments"] if s["source"] == "reference"}
    spans = []
    for s in A["shots"]:                          # runs of consecutive reference shots: text may span several of them
        if s["id"] not in ref: continue
        if spans and spans[-1][1] == s["start_frame"]: spans[-1] = (spans[-1][0], s["end_frame"])
        else: spans.append((s["start_frame"], s["end_frame"]))
    inside = lambda c: any(a <= c["start_frame"] and c["end_frame"] <= b for a, b in spans)
    gone = {c["id"] for c in A["captions"] if inside(c)}
    if not gone: return
    plan["captions"] = [c for c in plan["captions"] if c["id"] not in gone]
    plan["notes"] = [n for n in plan["notes"] if not (n.startswith("captions: ") and n.split()[1] in gone)]
    plan["notes"].append("captions: AUTO dropped %d text(s) shown only inside shots taken from the reference (%s): "
                         "those frames bring them. If you take one of those shots from the clip, put its captions back" % (len(gone), ", ".join(sorted(gone))))


def frame_grid(path, out_png, tiles=28, height=220, cols=10):
    """Numbered frames spread over the whole video (every k-th frame), for matching gestures by eye."""
    n = int(round(info(path)["duration"] * 30)) or 1
    k = max(1, round(n / tiles))
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", "select='not(mod(n\\,%d))',scale=-2:%d" % (k, height),
                        "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True)
    w = int(round(info(path)["width"] * height / info(path)["height"] / 2) * 2)
    fr = np.frombuffer(r.stdout, np.uint8)[:len(r.stdout) // (w * height * 3) * w * height * 3].reshape(-1, height, w, 3).copy()
    for i, f in enumerate(fr):
        cv2.putText(f, str(i * k), (5, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(f, str(i * k), (5, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 255, 255), 2, cv2.LINE_AA)
    if not len(fr): return
    pad = -len(fr) % cols
    fr = np.concatenate([fr, np.zeros((pad, height, w, 3), np.uint8)]) if pad else fr
    cv2.imwrite(out_png, np.vstack([np.hstack(fr[i:i + cols]) for i in range(0, len(fr), cols)]))


def font_sheet(c, out_png, width=900):
    """The caption's reference crop above the same text drawn in its best-matching bundled fonts."""
    st = c["style"]; rows = [(Image.open(c["crop"]).convert("RGB"), "reference")]
    for _, name in st.get("font_candidates", [])[:4]:
        spec = next((f for f in FONTS if f["name"] == name), None)
        if not spec: continue
        png = out_png + ".tmp.png"; render_caption(c["text"], st, 1, png, font=spec)
        with Image.open(png) as f: im = f.convert("RGBA")   # read and close first: Windows can't delete an open file
        os.remove(png)
        bg = Image.new("RGBA", im.size, (128, 128, 128, 255)); bg.alpha_composite(im); rows.append((bg.convert("RGB"), name))
    out = []
    for im, label in rows:
        im = np.array(im.resize((width, max(1, int(im.height * width / im.width)))))[..., ::-1].copy()
        bar = np.zeros((26, width, 3), np.uint8)
        cv2.putText(bar, label, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 1, cv2.LINE_AA)
        out += [bar, im]
    cv2.imwrite(out_png, np.vstack(out))


def main(job):
    job = os.path.abspath(job); work = os.path.join(job, ".work")
    os.makedirs(os.path.join(work, "sheets"), exist_ok=True)
    files = [info(os.path.join(job, n)) for n in sorted(os.listdir(job))
             if os.path.splitext(n)[1].lower() in VIDEO_EXT and not any(re.search(p, n, re.I) for p in SKIP_NAME)]
    # what sort_inbox recorded (or, after clean.py, what the plan kept): the reference's name, a studio brief, a synced clip
    sf, pj = os.path.join(work, "sorted_from_inbox.json"), os.path.join(work, "plan.json")
    sorted_from = json.load(open(sf, encoding="utf-8")) if os.path.exists(sf) else {}
    kept = json.load(open(pj, encoding="utf-8")) if os.path.exists(pj) else {}
    synced = sorted_from.get("synced") and dict(sorted_from["synced"], reference=sorted_from.get("reference")) or kept.get("synced")
    known = (synced or {}).get("reference") or sorted_from.get("reference")
    ref, how = next(((f, "sorted from the inbox") for f in files if f["name"] == known), None) or classify(files)
    J = dict(job=job, files=files)
    if ref is None:
        J.update(status="needs_input", reason=how)
        json.dump(J, open(os.path.join(work, "job.json"), "w"), indent=2)
        print("Could not tell which file is the reference (%s). Rename it to start with ref_." % how)
        for f in files: print("  %-60s audio=%s camera=%s %dx%d %.1fs" % (f["name"], f["has_audio"], f["camera"], f["width"], f["height"], f["duration"]))
        sys.exit(2)
    raws = [f for f in files if f is not ref]
    raws.sort(key=lambda f: (f["created"] or "~", f["name"]))
    warnings = [] if synced else ["%s has no camera tag - check it is a raw take" % f["name"] for f in raws if not f["camera"]]
    if not raws: warnings.append("no raw takes found")
    J.update(status="ok", reference=ref, reference_detected_by=how, raws=raws, warnings=warnings)

    # reference analysis (reused if the reference file has not changed)
    stamp = "v%d|%d|%d" % (ANALYSIS_VERSION, os.path.getsize(ref["path"]), int(os.path.getmtime(ref["path"])))
    prev = os.path.join(work, "job.json")
    old = json.load(open(prev, encoding="utf-8")) if os.path.exists(prev) else {}
    if old.get("reference_stamp") == stamp and os.path.exists(os.path.join(work, "ref_analysis.json")):
        A = json.load(open(os.path.join(work, "ref_analysis.json"), encoding="utf-8"))
    else:
        A = analyze(ref["path"], work, sorted_from.get("captions") or kept.get("studio", {}).get("captions") or [])
    J["reference_stamp"] = stamp
    shot_sheet(A, os.path.join(work, "sheets", "ref_shots.png"))
    # numbered frame grids (reference + each take) are made in the background while takes are matched
    grids = {"ref_frames.png": ref["path"], **{"take%d_frames.png" % i: r["path"] for i, r in enumerate(raws)}}
    bg = ThreadPoolExecutor(len(grids)); pend = [bg.submit(frame_grid, p, os.path.join(work, "sheets", n)) for n, p in grids.items()]
    for c in A["captions"]:
        font_sheet(c, os.path.join(work, "captions", os.path.basename(c["crop"]).replace(".png", "_fonts.png")))

    # fill options for each shot (trim / hold / retime / pad / timeline trim), with reasons
    # (a synced clip already plays to the reference's audio: no windows to search)
    cands = {s["id"]: align.run(work, s["id"], [r["path"] for r in raws]) if raws and not synced else
             dict(candidates=[], notes=[], strategy="synced clip: same time as the reference" if synced else "no raw takes") for s in A["shots"]}

    # draft plan: always renderable. Best option per shot; a shot no take can fill well is most likely
    # an insert, so it reuses the reference. Every automatic choice is written into "notes".
    plan = dict(analysis="ref_analysis.json",
                output=dict(width=1080, height=1920, crf=18, preset="veryfast"),
                segments=[], captions=[dict(id=c["id"]) for c in A["captions"]], notes=[])
    # the studio brief (title, exact captions) also lives in the plan, which is all clean.py keeps
    studio = sorted_from or kept.get("studio", {})
    studio = {k: studio[k] for k in ("title", "captions", "brief") if k in studio}
    if studio: plan["studio"] = studio
    brief_texts(plan, A, studio, plan["notes"])
    plan["notes"] += ["captions: %s %r %s" % (c["id"], c["text"], c["style"]["colour_doubt"]) for c in A["captions"] if c["style"].get("colour_doubt")]
    if synced:
        plan["synced"] = synced
        synced_draft(plan, A, raws[0], work, synced) if raws else sys.exit("synced job without its raw clip")
    used = {}                                  # raw take -> frame ranges already given to earlier shots
    cont = None                                # (raw take, next frame) when the last shot was a plain trim of it
    span = lambda c_: (c_["source_in_frame"], c_.get("source_out_frame", c_["source_in_frame"] + (1 if c_["mode"] == "hold" else
                       s["frames"] - c_.get("pad_end", 0) - c_.get("pad_start", 0) - c_.get("timeline_trim_start", 0))))
    for s in ([] if synced else A["shots"]):
        if s.get("kind_note"): plan["notes"].append("%s (%s): %s" % (s["id"], s["kind"], s["kind_note"]))
        if s.get("picture", 1) < 0.6:          # a clip framed on black (game UI, other videos): never a full-frame take
            plan["segments"].append(dict(shot=s["id"], source="reference")); cont = None
            plan["notes"].append("%s (%s): AUTO reference - only %d%% of the frame is picture (framed on black), so it is an added clip"
                                 % (s["id"], s.get("kind", "video"), 100 * s["picture"])); continue
        if cont and s["frames"] <= A["fps"] // 2:     # still or video: too short to tell apart
            raw, end = cont; hi = align.take_range(work, raw, A["fps"])[1]
            if end + s["frames"] <= hi:   # a few frames after a shot from a take: a cut inside one move (blur, a flash)
                plan["segments"].append(dict(shot=s["id"], source=os.path.relpath(raw, work), mode="trim", source_in_frame=end))
                plan["notes"].append("%s (%s): AUTO trim - continues the previous shot's take from frame %d: a shot this short "
                                     "right after it is most likely a cut inside one move (motion blur, a flash), CHECK" % (s["id"], s.get("kind", "video"), end))
                used.setdefault(raw, []).append((end, end + s["frames"])); cont = (raw, end + s["frames"]); continue
        cont = None
        c = cands[s["id"]]["candidates"]
        free = [c_ for c_ in c if not any(a < span(c_)[1] and span(c_)[0] < b for a, b in used.get(c_["raw"], []))]
        top = free[0] if free else None
        reused = any(c_.get("quality") != "weak" for c_ in c) and not free
        if not free and c: top = c[0]
        if top and top.get("quality") != "weak" and not reused:
            used.setdefault(top["raw"], []).append(span(top))
            if top["mode"] == "trim" and not top.get("pad_end") and not s.get("fade_out"): cont = (top["raw"], span(top)[1])
            seg = dict(shot=s["id"], source=os.path.relpath(top["raw"], work), mode=top["mode"], source_in_frame=top["source_in_frame"])
            for k in ("source_out_frame", "pad_end", "pad_start"):
                if k in top: seg[k] = top[k]
            for k in ("fade_out", "fade_in"):          # the reference fades this shot through white: the take must too
                if k in s: seg[k] = s[k]
            if top.get("timeline_trim_start"): plan["timeline"] = dict(trim_start=top["timeline_trim_start"])
            plan["notes"].append("%s (%s): AUTO %s - %s" % (s["id"], s.get("kind", "video"), top["mode"], top.get("reason", "")))
        else:
            seg = dict(shot=s["id"], source="reference")
            why = ("its take frames are already used by an earlier shot, so it is probably an insert" if reused else
                   "no raw take" if not top else "the take can only fill it weakly (%s), so it is probably an insert" % top.get("reason", ""))
            plan["notes"].append("%s (%s): AUTO reference - %s" % (s["id"], s.get("kind", "video"), why))
        plan["segments"].append(seg)
    drop_inside_reference(plan, A)
    for f_ in pend: f_.result()
    bg.shutdown()
    json.dump(plan, open(os.path.join(work, "plan.draft.json"), "w"), indent=2)
    json.dump(J, open(os.path.join(work, "job.json"), "w"), indent=2)

    # summary
    print("reference: %s  (detected by %s)" % (ref["name"], how))
    for r in raws: print("raw take:  %s  %.2fs  %s  recorded %s" % (r["name"], r["duration"], r["camera"], r["created"]))
    for w in warnings: print("warning:", w)
    print("\nreference: %dx%d, %.3fs, %d frames, letterboxed=%s" % (A["width"], A["height"], A["duration"], A["frames"], A["letterboxed"]))
    for s in A["shots"]:
        print("%s  frames %d-%d (%.2f-%.2fs)  %s" % (s["id"], s["start_frame"], s["end_frame"], s["start_s"], s["end_s"],
              "STILL PHOTO" if s.get("kind") == "still" else "video"))
        print("    strategy: %s" % cands[s["id"]].get("strategy"))
        for c in cands[s["id"]]["candidates"]:
            print("    cand %d: %-6s %s frame %d%s  [%s] %s%s" % (c["rank"], c["mode"], os.path.basename(c["raw"]), c["source_in_frame"],
                  "-%d" % c["source_out_frame"] if "source_out_frame" in c else "", c.get("quality"), c.get("reason", ""),
                  "  CAMERA HANDLED at %s" % c["camera_handled"] if c.get("camera_handled") else ""))
            if c.get("sheet"): print("            sheet: %s" % os.path.relpath(c["sheet"], job))
        for n in cands[s["id"]]["notes"]: print("    note:", n)
    for c in A["captions"]:
        st = c["style"]
        print("%s  %r  frames %d-%d  OCR conf %.0f  %s%s  font: %s" % (c["id"], c["text"], c["start_frame"], c["end_frame"], c["ocr_conf"],
              "boxed" if st.get("plate") else "plain text", ", outline" if st.get("outline") else "", st.get("font", {}).get("name", "default")))
        print("      crop: %s   other readings: %s" % (os.path.relpath(c["crop"], job), c.get("ocr_readings")))
    print("\nframe grids (numbered): %s" % ", ".join(".work/sheets/" + n for n in grids))
    print("caption font sheets: .work/captions/caption_NN_fonts.png")
    print("\ndraft plan (renderable as is): .work/plan.draft.json")
    for n in plan["notes"]: print("  " + n)


if __name__ == "__main__":
    main(sys.argv[1])
