"""Regression tests for the whole pipeline. Run after ANY change to pipeline/ and before using it on a
job:   python pipeline/tests/run_tests.py          (about 3-4 minutes)
       python pipeline/tests/run_tests.py still    (only cases whose name contains "still")
Exit code 0 = all passed. Fixtures are generated once into pipeline/tests/fixtures/.

Each case: copy the fixture into tests/_work/<case>/, run prepare.py, check the analysis and the draft
plan, render it, run verify.py. Extra variants force other fill modes on the same media.
When you teach the pipeline something new, add a fixture + case here that reproduces the situation.
"""
import os, sys, json, shutil, subprocess, time, difflib, re
HERE = os.path.dirname(os.path.abspath(__file__))
PIPE = os.path.dirname(HERE)
PY = sys.executable
FIX = os.path.join(HERE, "fixtures"); WORK = os.path.join(HERE, "_work", "jobs"); OUTPUT = os.path.join(HERE, "_work", "final", "studio"); REVIEWS = os.path.join(HERE, "_work", "output")   # same layout as jobs/ + final/ + output/
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print("%s  %-46s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)


def sh(*args):
    r = subprocess.run([PY, "-I", *args], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def norm(t): return re.sub(r"[^a-z0-9]", "", t.lower())


def similar(a, b): return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def job(case):
    d = os.path.join(WORK, case)
    shutil.rmtree(d, ignore_errors=True); shutil.copytree(os.path.join(FIX, case), d)
    code, out = sh(os.path.join(PIPE, "prepare.py"), d)
    check("%s: prepare runs" % case, code == 0, "" if code == 0 else out[-400:])
    if code: return None, None, None
    w = os.path.join(d, ".work")
    return d, json.load(open(os.path.join(w, "ref_analysis.json"))), json.load(open(os.path.join(w, "plan.draft.json")))


def render_verify(case, plan, label):
    w = os.path.join(WORK, case, ".work"); p = os.path.join(w, "plan_%s.json" % label)
    plan = dict(plan, output=dict(plan["output"], path="out_%s.mp4" % label))
    json.dump(plan, open(p, "w", encoding="utf-8"), indent=2, ensure_ascii=False)   # raw UTF-8, as an editor saves it
    code, out = sh(os.path.join(PIPE, "render.py"), p)
    if code:
        check("%s/%s: render" % (case, label), False, out[-400:]); return
    code, out = sh(os.path.join(PIPE, "verify.py"), p)
    fails = [l for l in out.splitlines() if l.startswith("FAIL")]
    summary = next((l for l in out.splitlines() if "checks passed" in l), "").split(". review")[0]
    check("%s/%s: render + verify" % (case, label), code == 0, summary + ("; " + " | ".join(fails) if fails else ""))


def case_trim():
    d, A, P = job("case_trim")
    if not A: return
    check("trim: one video shot", [s["kind"] for s in A["shots"]] == ["video"], str([(s["id"], s["kind"]) for s in A["shots"]]))
    c = A["captions"]
    check("trim: one boxed caption, full length", len(c) == 1 and c[0]["style"].get("plate") and c[0]["start_frame"] == 0
          and c[0]["end_frame"] == A["frames"], str([(x["text"], x["start_frame"], x["end_frame"], x["style"].get("plate")) for x in c]))
    check("trim: caption text", c and similar(c[0]["text"], "Hello there friends") > 0.85, c and c[0]["text"])
    check("trim: font is condensed", c and "Condensed" in c[0]["style"]["font"]["name"], c and c[0]["style"]["font"]["name"])
    check("trim: draft uses trim", P["segments"][0].get("mode") == "trim", str(P["segments"]))
    render_verify("case_trim", P, "draft")
    r = os.path.join(d, ".work", "out_draft_render.json"); rec = open(r).read(); R = json.loads(rec)
    R["segments"][0]["source_in_frame"] += 2; json.dump(R, open(r, "w"))     # the record claims frames 2 later than rendered
    code, out = sh(os.path.join(PIPE, "verify.py"), os.path.join(d, ".work", "plan_draft.json")); open(r, "w").write(rec)
    check("trim: verify catches a 2-frame shift", code != 0 and "FAIL  segment shot00" in out, out[-300:])
    sys.path.insert(0, PIPE); from verify import at_zero
    check("verify: a still picture's tied offsets pass, a real shift fails",
          at_zero({0: 1.68, -1: 3.25, 1: 1.68}) and at_zero({0: 1.66, -1: 2.73, 1: 1.66, 2: 1.659}) and not at_zero({0: 1.71, 1: 1.61, 3: 1.2})
          and not at_zero({0: 9.0, 1: 9.0}), "")
    sys.path.insert(0, PIPE); from caption import anchor_box; from analyze_ref import get_frame; import numpy as np, cv2
    st = A["captions"][0]["style"]; ax, ay, aw, ah = anchor_box(st); box = [ax + aw // 4, ay + 2, aw // 3, ah - 4]
    render_verify("case_trim", dict(P, captions=[dict(P["captions"][0], paste_reference=[dict(frame=10, bbox=box)])]), "paste")
    png = cv2.imread(os.path.join(d, ".work", "caption_png", "cap00.png")).astype(float); k = 1080 / A["width"]
    want = cv2.resize(get_frame(A["reference"], 10)[box[1]:box[1] + box[3], box[0]:box[0] + box[2]], (round(box[2] * k), round(box[3] * k))).astype(float)
    at = lambda dx: float(np.abs(png[round(2 * k):round(2 * k) + want.shape[0], round(aw // 4 * k) + dx:round(aw // 4 * k) + dx + want.shape[1]] - want).mean())
    check("trim: paste_reference puts the reference's pixels at their place in the caption", at(0) < 4 and at(0) < at(8) - 4, "err %.1f in place, %.1f shifted 8 px" % (at(0), at(8)))
    # the reference's own text lifted onto the take frame by frame (typed-out / warped headers)
    render_verify("case_trim", dict(P, captions=[], lift_reference=[dict(frames=[10, 40], bbox=[ax - 4, ay - 4, aw + 8, ah + 8])]), "lift")
    # split the shot: the take fades to white over its last 6 frames, then the reference takes over
    flash = dict(P, split={"shot00": [60]}, segments=[dict(P["segments"][0], shot="shot00a", fade_out=dict(frames=6, color=[255, 255, 255])),
                                                       dict(shot="shot00b", source="reference")])
    render_verify("case_trim", flash, "flash")
    s0 = P["segments"][0]   # flash between two parts of the take: fade out to white, then fade in from white
    flash_in = dict(P, split={"shot00": [60]}, segments=[dict(s0, shot="shot00a", fade_out=dict(frames=6, color=[255, 255, 255])),
                    dict(s0, shot="shot00b", source_in_frame=s0["source_in_frame"] + 60, fade_in=dict(frames=8, color=[255, 255, 255]))])
    render_verify("case_trim", flash_in, "flash_in")
    sys.path.insert(0, PIPE); import analyze_ref
    lum = [86] * 198 + [87 + 5.6 * k for k in range(31)] + [250 - 5.1 * k for k in range(1, 33)] + [93] * 50   # measured shape, job 8bfcdd
    fl = analyze_ref.find_flashes(lum)
    check("cuts: a fade through white is a cut at the white frame's end", len(fl) == 1 and fl[0][0] == 229 and fl[0][1] >= 28 and fl[0][2] >= 28, str(fl))
    check("cuts: a single bright frame is no flash", analyze_ref.find_flashes([90] * 50 + [250] + [90] * 50) == [])
    lum = [130] * 104 + [130 - 6.1 * k for k in range(1, 21)] + [3] * 67   # measured shape, job 6bbeed: fade to black, then a black insert
    check("cuts: a shot fading to black at its end", analyze_ref.fade_to_black(lum, 0, 124) == (20, 0) and analyze_ref.fade_to_black(lum, 124, 191) == (0, 0),
          str((analyze_ref.fade_to_black(lum, 0, 124), analyze_ref.fade_to_black(lum, 124, 191))))


def case_still():
    sys.path.insert(0, PIPE)
    d, A, P = job("case_still")
    if not A: return
    kinds = [s["kind"] for s in A["shots"]]
    check("still: shots = still photo + video", kinds == ["still", "video"], str([(s["id"], s["kind"], s["frames"]) for s in A["shots"]]))
    # 2026-12-19 job d191ed: a person barely moving (frame differences under STILL_DIFF) was taken for a photo
    import analyze_ref
    out = os.path.join(WORK, "slowdrift"); shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
    B = analyze_ref.analyze(os.path.join(FIX, "extra", "ref_slowdrift.mp4"), out)
    check("still: barely moving but drifting is video", [s["kind"] for s in B["shots"]] == ["video"],
          str([(s["kind"], s["motion_p95"], s.get("drift_p75")) for s in B["shots"]]))
    c = A["captions"]
    multi = [x for x in c if "\n" in x["text"]]
    check("still: two-line caption is one block", len(multi) == 1 and similar(multi[0]["text"], "Soon I will finally wear a white dress") > 0.8,
          str([x["text"] for x in c]))
    check("still: outline detected", bool(multi) and bool(multi[0]["style"].get("outline")), multi and str(multi[0]["style"].get("outline")))
    check("still: serif font matched", bool(multi) and any(k in multi[0]["style"]["font"]["name"] for k in ("Fraunces", "Serif", "Merriweather", "Playfair", "Young")),
          multi and multi[0]["style"]["font"]["name"])
    single = [x for x in c if "\n" not in x["text"]]
    check("still: insert caption", len(single) == 1 and similar(single[0]["text"], "The white dress") > 0.8, str([x["text"] for x in single]))
    segs = P["segments"]
    check("still: draft holds a frame for the photo", segs[0].get("mode") == "hold", str(segs[0]))
    check("still: draft reuses the reference for the insert", segs[1].get("source") == "reference", str(segs[1]))
    check("still: stills sheet made", os.path.exists(os.path.join(d, ".work", "sheets", "shot00_stills.png")))
    check("still: numbered frame grids and caption font sheets made", all(os.path.exists(os.path.join(d, ".work", *p_)) for p_ in
          [("sheets", "ref_frames.png"), ("sheets", "take0_frames.png"), ("captions", "caption_00_fonts.png")]))
    render_verify("case_still", P, "draft")
    check("still: the draft leaves the insert's burned-in caption to the insert's own frames",
          [x["id"] for x in P["captions"]] == [multi[0]["id"]] if multi else False, str(P["captions"]))
    # a caption kept over the insert by hand (and the naming below) still works
    curly = dict(P, captions=[dict(P["captions"][0], text="Soon I\u2019ll finally\nwear a white dress")] + [dict(id=x["id"]) for x in single])
    render_verify("case_still", curly, "curly")
    rep = os.path.join(d, ".work", "out_curly_render.json")
    got = json.load(open(rep, encoding="utf-8"))["captions"][0]["text"] if os.path.exists(rep) else None
    check("still: non-ASCII caption text survives (plan saved as UTF-8)", got == "Soon I\u2019ll finally\nwear a white dress", repr(got))
    # no output path: the file is named from the plan's (corrected) caption texts; render and verify agree on it
    w = os.path.join(d, ".work"); p = os.path.join(w, "plan_named.json")
    named = dict(curly, captions=[curly["captions"][0], dict(curly["captions"][1], text="The white dress \U0001F470")])
    check("still: draft leaves the output name to the captions", "path" not in P["output"], str(P["output"]))
    json.dump(named, open(p, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    code, out = sh(os.path.join(PIPE, "render.py"), p)
    code2, out2 = sh(os.path.join(PIPE, "verify.py"), p) if not code else (code, out)
    name = "Soon I\u2019ll finally wear a white dress - The white dress"
    got = sorted(f for f in os.listdir(OUTPUT) if f.startswith("Soon")) if os.path.isdir(OUTPUT) else []
    revs = sorted(f for f in os.listdir(REVIEWS) if f.startswith("Soon")) if os.path.isdir(REVIEWS) else []
    check("still: output named from captions, the video alone in final/, its comparison alone in output/ (render + verify)",
          code == 0 and code2 == 0 and got == [name + ".mp4"] and revs == [name + "_review.mp4"]
          and all(os.path.exists(os.path.join(w, name + s)) for s in ("_render.json", "_verify.json")),
          ascii(got) + (out + out2)[-300:] * bool(code or code2))
    sys.path.insert(0, PIPE); import render
    other = os.path.join(WORK, "case_other", ".work"); os.makedirs(other, exist_ok=True); open(os.path.join(other, "..", "d_other.mov"), "w").close()
    taken = render.output_path(named, json.load(open(os.path.join(w, "ref_analysis.json"), encoding="utf-8")), other)
    check("still: a name another job took gets the job's name", os.path.basename(taken) == name + " (case_other).mp4", ascii(taken))
    mine = os.path.join(WORK, "case_inboxkind", ".work"); os.makedirs(mine, exist_ok=True); open(os.path.join(mine, "..", "clip.mp4"), "w").close()
    kind = render.output_path(named, json.load(open(os.path.join(w, "ref_analysis.json"), encoding="utf-8")), mine)
    check("still: studio jobs (raw take d_<id>) go to final/studio, inbox jobs to final/inbox; both comparisons to output/",
          os.path.basename(os.path.dirname(taken)) == "studio" and os.path.basename(os.path.dirname(kind)) == "inbox"
          and render.review_path(kind) == os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(kind))), "output", name + " (case_inboxkind)_review.mp4"), ascii(kind))
    emo = render.output_path(dict(named, captions=[dict(named["captions"][0], text="\U0001f9d4\U0001f3fc: \u201cHi there\u201d")]),
                             json.load(open(os.path.join(w, "ref_analysis.json"), encoding="utf-8")), other)
    check("still: an emoji with a skin tone leaves nothing in the name", os.path.basename(emo) == "\u201cHi there\u201d.mp4", ascii(emo))
    # captions corrected after a render: the video under the old name leaves final/ (and its comparison output/)
    json.dump(dict(named, captions=[named["captions"][0], dict(named["captions"][1], text="The red dress")]), open(p, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    sh(os.path.join(PIPE, "render.py"), p); got2 = sorted(f for f in os.listdir(OUTPUT) if f.startswith("Soon"))
    json.dump(named, open(p, "w", encoding="utf-8"), indent=2, ensure_ascii=False); sh(os.path.join(PIPE, "render.py"), p); sh(os.path.join(PIPE, "verify.py"), p)
    check("still: a renamed job's old video leaves final/", got2 == ["Soon I\u2019ll finally wear a white dress - The red dress.mp4"], ascii(got2))
    # clean.py: refuses an unverified job, then keeps only plan.json, and the job can still be redone under its name
    shutil.copy(p, os.path.join(w, "plan.json"))
    vj = os.path.join(w, name + "_verify.json"); good = open(vj, encoding="utf-8").read()
    json.dump([dict(check="x", ok=False, detail="")], open(vj, "w"))
    code, out = sh(os.path.join(PIPE, "clean.py"), d)
    check("clean: refuses a job whose verify failed", code == 1 and os.path.exists(os.path.join(w, "ref_analysis.json")), out[-200:])
    open(vj, "w", encoding="utf-8").write(good)
    code, out = sh(os.path.join(PIPE, "clean.py"), d)
    media = sorted(f for f in os.listdir(d) if not f.startswith("."))
    check("clean: .work keeps only plan.json, media untouched", code == 0 and os.listdir(w) == ["plan.json"]
          and media == sorted(os.listdir(os.path.join(FIX, "case_still"))), str(os.listdir(w)) + out[-200:])
    code, out = sh(os.path.join(PIPE, "prepare.py"), d)
    code2, out2 = sh(os.path.join(PIPE, "render.py"), os.path.join(w, "plan.json")) if not code else (code, out)
    got = sorted(f for f in os.listdir(OUTPUT) if f.startswith("Soon"))
    revs = sorted(f for f in os.listdir(REVIEWS) if f.startswith("Soon"))
    check("clean: redo after cleaning re-renders under the same name", code == 0 and code2 == 0
          and got == [name + ".mp4"] and revs == [name + "_review.mp4"], ascii(got) + (out + out2)[-300:] * bool(code or code2))


def case_short():
    d, A, P = job("case_short")
    if not A: return
    n = A["shots"][0]["frames"]
    check("short: draft trims the timeline start", P.get("timeline", {}).get("trim_start") == 6, str(P.get("timeline")))
    render_verify("case_short", P, "draft")
    raw = P["segments"][0]["source"]
    retime = dict(P); retime.pop("timeline", None)
    retime["segments"] = [dict(shot="shot00", source=raw, mode="retime", source_in_frame=0, source_out_frame=n - 6)]
    render_verify("case_short", retime, "retime")
    pad = dict(P); pad.pop("timeline", None)
    pad["segments"] = [dict(shot="shot00", source=raw, mode="trim", source_in_frame=0, pad_end=6)]
    render_verify("case_short", pad, "pad")


def case_letterbox():
    d, A, P = job("case_letterbox")
    if not A: return
    c = [x for x in A["captions"] if "christmas" in norm(x["text"]) or "whatdoyou" in norm(x["text"])]
    check("letterbox: caption across the cut found", bool(c), str([x["text"] for x in A["captions"]]))
    check("letterbox: letterbox bar is not taken for a caption plate", c and not any(x["style"].get("plate") for x in c),
          str([(x["text"], x["start_frame"], x["end_frame"], bool(x["style"].get("plate"))) for x in c]))
    if not c: return
    cap = max(c, key=lambda x: x["end_frame"] - x["start_frame"])
    style = dict(cap["style"], text_color=[255, 255, 255]); style.pop("lines", None)   # one line, white: isolates the emoji
    plan = dict(P, segments=[P["segments"][0]] + [dict(shot=s["id"], source="reference") for s in A["shots"][1:]],
                captions=[dict(id=cap["id"], text="\U0001F384 " + cap["text"].replace("\n", " "), style=style)])
    render_verify("case_letterbox", plan, "emoji")
    png = os.path.join(d, ".work", "caption_png", "cap00.png")
    import numpy as np
    from PIL import Image
    sys.path.insert(0, PIPE); from caption import emoji_font
    if os.path.exists(png) and emoji_font(40):
        a = np.array(Image.open(png).convert("RGBA")).astype(int)
        sat = ((a[..., :3].max(-1) - a[..., :3].min(-1)) > 80) & (a[..., 3] > 200)
        check("letterbox: emoji drawn in colour", sat.sum() > 30, "%d saturated pixels" % sat.sum())
        check("letterbox: emoji font loads at any caption size", all(emoji_font(n) for n in (37, 137, 333)))
        import caption
        ef = emoji_font(120); seqs = ["\U0001F926\u200d\u2640\ufe0f", "\U0001F44D\U0001F3FD", "\U0001F1EB\U0001F1F7"]
        if caption._emoji_glyph(ef.path, "\U0001F926\u200d\u2640") is not None or "Apple" in ef.path:
            one = caption._line_width("\U0001F600", ef, ef)   # joined sequences: one emoji wide, their own glyph
            check("emoji: ZWJ, skin tone and flag sequences draw as one emoji", all(caption._emoji_glyph(ef.path, "".join(c for c in q if c != "\ufe0f")) is not None
                  and abs(caption._line_width(q, ef, ef) - one) < 1 for q in seqs), str([caption._line_width(q, ef, ef) for q in seqs]) + " vs %.0f" % one)
    else:
        check("letterbox: caption with emoji rendered (no emoji font: emoji dropped)", os.path.exists(png), png)
    from caption import render as render_caption
    for t in (cap["text"], "what do\nyou want\nfor Christmas???"):   # line count differs from the reference's
        out = os.path.join(d, ".work", "restack.png"); render_caption(t, style, 1.0, out)
        a = np.array(Image.open(out))[..., 3] > 0
        edges = a[:2].sum() + a[-2:].sum() + a[:, :2].sum() + a[:, -2:].sum()
        check("letterbox: restacked caption fits its block (%d lines)" % (t.count("\n") + 1), edges == 0, "%d edge pixels" % edges)
    # 2026-12-19 job 698d09: the reference insert keeps its own burned-in caption where the plan has none
    r0, r1 = A["shots"][1]["start_frame"], cap["end_frame"]
    part = [dict(id="extra", text=cap["text"], style=cap["style"], start_frame=r0, end_frame=(r0 + r1) // 2)]
    render_verify("case_letterbox", dict(plan, captions=part), "burned_unplanned")


def case_blur():
    # 2026-12-19 job d4db56: 4-frame shots right after a shot from a take are a cut inside one move (hand over the lens)
    d, A, P = job("case_blur")
    if not A: return
    segs = P["segments"]; info = [(s["shot"], s.get("source"), s.get("source_in_frame")) for s in segs]
    ok = len(segs) >= 2 and all(s.get("source") == segs[0].get("source") != "reference" for s in segs) and \
        all(b["source_in_frame"] == a["source_in_frame"] + sh["frames"] for a, b, sh in zip(segs, segs[1:], A["shots"]))
    check("blur: short shots continue the previous shot's take", ok, str(info))
    if ok: render_verify("case_blur", P, "draft")


def case_colour():
    sys.path.insert(0, PIPE); import analyze_ref, numpy as np, cv2
    pink = np.full((40, 200, 3), (200, 190, 235), np.uint8)              # light pink footage (BGR)
    white = pink.copy(); cv2.putText(white, "which", (5, 30), 0, 1, (40, 40, 50), 4); cv2.putText(white, "which", (5, 30), 0, 1, (255, 255, 255), 2)
    grey = np.full((40, 200, 3), 120, np.uint8); black = grey.copy(); cv2.putText(black, "which", (5, 30), 0, 1, (10, 10, 10), 2)
    got = [analyze_ref.plain_colour(white, "black")[0], analyze_ref.plain_colour(black, "black")[0], analyze_ref.plain_colour(white, "white")[0]]
    import caption
    st = dict(align="center", lines=[dict(glyph_bbox=[142, 0, 449, 30]), dict(glyph_bbox=[157, 40, 451, 30]), dict(glyph_bbox=[214, 80, 305, 30])])
    cs = [l["glyph_bbox"][0] + l["glyph_bbox"][2] / 2 for l in caption.centred(st["lines"], st)]
    check("caption: a centred line OCR put 16 px off shares the block's centre (job bailey_ref_15)", max(cs) - min(cs) < 1e-6, str(cs))
    bg = np.full((120, 400, 3), 150, np.uint8); img = bg.copy()
    letters = np.zeros((120, 400), np.uint8); cv2.putText(letters, "men over", (10, 80), 0, 2, 255, 6)
    img[cv2.dilate(letters, np.ones((7, 7), np.uint8)) > 0] = (40, 30, 30); img[letters > 0] = (226, 244, 241)   # cream, dark outline
    cv2.rectangle(img, (360, 10), (390, 110), (60, 40, 200), -1)   # a red object (gnome hat) away from the text
    m = caption.lift_mask(img) > 128; txt = np.abs(img.astype(int) - bg).sum(2) > 30
    check("lift: cream text and its dark outline are lifted, the grey wall and a red object away from it are not",
          m[txt & (np.arange(400) < 350)].mean() > 0.9 and not m[~txt].mean() > 0.02 and not m[:, 360:].any(),
          "text %.2f, background %.3f" % (m[txt].mean(), m[~txt].mean()))
    check("colour: white text with a thin dark outline over light footage is white; black text stays black", got == ["white", "black", "white"], str(got))


def case_ocr():
    sys.path.insert(0, PIPE); import textfind as tf, caption, numpy as np, cv2
    from PIL import Image, ImageDraw, ImageFont
    rng = np.random.default_rng(3)
    def drawn(text, font, fill, stroke, bg):
        f = ImageFont.truetype(caption.font_path(next(x for x in caption.FONTS if x["name"] == font)), 40)
        im = Image.fromarray(bg); ImageDraw.Draw(im).text((14, 10), text, font=f, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0))
        return np.array(im)[:, :, ::-1].copy()
    busy = rng.integers(0, 255, (64, 720, 3), dtype=np.uint8); busy[:, 300:420] = (200, 40, 40)
    # PP alone reads this one 'formy' (it drops spaces even on clean bold text): the space comes from Tesseract's reading
    got = [tf.reread([drawn("me getting ready for my first", "Inter Bold", (255, 255, 255), 3, busy)], "melgetting ready for my frst"),
           tf.pp_read(drawn("eating isn't going to make", "Fraunces Bold", (240, 225, 190), 0, np.full((64, 720, 3), (170, 30, 35), np.uint8)))[0]]
    check("ocr: outlined white over noise (with Tesseract's spaces) and cream serif over red are read exactly (Tesseract: 'melgetting', gibberish)",
          got == ["me getting ready for my first", "eating isn't going to make"], str(got))
    real = tf.pp_read
    try:
        pick = lambda pp, tess: (setattr(tf, "pp_read", lambda c: pp), tf.reread([None], tess))[1]
        got = [pick(('him:"what book?"', 0.99), "him: “what book?”"), pick(("me:abook", 0.9998), "me: a book x"),
               pick(("Let me show you a real sleeper build.", 0.99), "Let me show you areal sleeper build."),
               pick(("dih in a long time", 0.99), "dih in along time"), pick(("ooIne", 0.6), "ooIne"),
               pick(("that's \"fine\"", 0.99), "thats fine x"), pick(("我的 book", 0.99), "my book")]
        def broken(c): raise RuntimeError("offline")
        tf.pp_read = broken; got.append(tf.reread([None], "my book"))
    finally: tf.pp_read = real
    check("ocr: same letters keep Tesseract's quotes and spaces, PP's missing spaces come from Tesseract, more spaces wins, "
          "an unsure PP read is ignored, PP's straight quotes become curly, a non-Latin read is ignored, no reader falls back to Tesseract",
          got == ["him: “what book?”", "me: a book", "Let me show you a real sleeper build.", "dih in a long time", "ooIne", "that’s “fine”",
                  "my book", "my book"], str(got))
    import analyze_ref
    ln = lambda t, box, s, e: dict(text=t, start=s, end=e, style=dict(glyph_bbox=box))
    whole, piece, below = ln("eating isn’t going to make", [110, 552, 498, 55], 0, 156), ln("going", [332, 563, 106, 34], 33, 70), ln("you happy..", [243, 610, 232, 40], 0, 156)
    got = [l["text"] for l in analyze_ref.drop_fragments([piece, whole, below])]
    check("ocr: a Tesseract fragment inside the detector's whole line is dropped, the next line stays (job 698d09)",
          got == ["eating isn’t going to make", "you happy.."], str(got))
    real_det, real_read = tf.pp_detect, tf.pp_read
    try:
        tf.pp_detect = lambda f: [[0, 40, 300, 40], [100, 200, 400, 40], [100, 300, 300, 40], [100, 400, 300, 10], [100, 500, 300, 40], [100, 600, 400, 90]]
        reads = iter([("That’s our spirit", 0.99), ("中文 text", 0.99), ("men over 40, what’s your", 0.97)])
        tf.pp_read = lambda c: next(reads)
        got = tf.det_hits(np.zeros((720, 720, 3), np.uint8), [dict(bbox=[110, 305, 260, 30]), dict(bbox=[300, 505, 60, 30]), dict(bbox=[150, 660, 300, 50])])
    finally: tf.pp_detect, tf.pp_read = real_det, real_read
    check("ocr: detector boxes at the frame's edge, already read by Tesseract or tiny are skipped; a non-Latin read is dropped; "
          "a tall line touching the next one is still read (ref_14 header)",
          [(h["text"], h["bbox"], h["reader"]) for h in got] == [("That’s our spirit", [100, 200, 400, 40], "pp"), ("men over 40, what’s your", [100, 600, 400, 90], "pp")], str(got))
    gl = lambda y: dict(text="x", start=0, end=100, style=dict(plate=False, text_color=[255, 255, 255], glyph_bbox=[100, y, 300, 50]))
    n_touch, n_over = len(analyze_ref.group_blocks([gl(100), gl(149)], 720)), len(analyze_ref.group_blocks([gl(100), gl(135)], 720))
    check("ocr: lines whose glyph boxes touch (1 px) stack into one block, lines overlapping 30% don't (698d09)",
          (n_touch, n_over) == (1, 2), str((n_touch, n_over)))
    ref = next((p for p in (os.path.join(PIPE, "..", "references", x, "bailey_ref_16.mp4") for x in ("", "done")) if os.path.exists(p)), None)
    if ref:   # a line Tesseract voted 'melgetting formy first' in job bailey_ref_16
        cap = cv2.VideoCapture(ref); crops = []
        for fi in (30, 69, 138):
            cap.set(cv2.CAP_PROP_POS_FRAMES, fi); ok, f = cap.read(); crops.append(f[880:926, 145:575])
        got = tf.reread(crops, "melgetting formy first")
        check("ocr: a real caption line Tesseract misread is re-read right (bailey_ref_16)", got == "me getting ready for my first", got)


def case_band():
    sys.path.insert(0, PIPE); import analyze_ref
    out = os.path.join(WORK, "band"); shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
    A = analyze_ref.analyze(os.path.join(FIX, "extra", "ref_band.mp4"), out)
    c = [x for x in A["captions"] if "band" in norm(x["text"])]
    st = c[0]["style"] if c else {}
    check("band: white header band kept as the caption's plate", st.get("plate") and min(st.get("plate_color", [0])) > 200
          and max(st.get("text_color", [255])) < 80, str([(x["text"], x["style"].get("plate"), x["style"].get("plate_color"), x["style"].get("text_color")) for x in c]))


def case_samepal():
    sys.path.insert(0, PIPE); import analyze_ref
    out = os.path.join(WORK, "samepal"); shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
    A = analyze_ref.analyze(os.path.join(FIX, "extra", "ref_samepal.mp4"), out)
    check("samepal: cut between shots with the same colours found", [s["start_frame"] for s in A["shots"]] == [0, 45],
          str([(s["start_frame"], s["end_frame"]) for s in A["shots"]]))
    # measured on real references: a quick head move in footage with every third frame repeated is not a cut;
    # a jump to another framing of the same room is
    moves = analyze_ref.find_cuts([0, .03, .035, .104, .085, .02, .157, .124, .004, .113, .079, .004],
                                  [0, .4, .4, 10.6, 11.6, 0, 24.6, 21.1, 0, 10.7, 5.0, 0])
    check("cuts: movement among repeated frames is not a cut", moves == [], str(moves))
    jump = analyze_ref.find_cuts([0] + [.07] * 6 + [.321] + [.07] * 6, [0] + [9] * 6 + [36.85] + [8] * 6)
    check("cuts: same-colour framing jump is a cut", [c for c, _ in jump] == [7], str(jump))


def case_stack():
    sys.path.insert(0, PIPE); import analyze_ref
    out = os.path.join(WORK, "stack"); shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
    A = analyze_ref.analyze(os.path.join(FIX, "extra", "ref_stack.mp4"), out)
    c = A["captions"]; st = c[0]["style"] if c else {}
    check("stack: white 4-line caption over a dark shirt is one white block, not boxed, no outline (dark all around)", len(c) == 1 and len(st["lines"]) == 4
          and st["text_color"] == [255, 255, 255] and not st["plate"] and not st.get("outline"),
          str([(x["text"], x["start_frame"], x["end_frame"], x["style"]["plate"], x["style"]["text_color"], x["style"].get("outline")) for x in c]))
    # OCR missed the top line's first second: still one block (measured on a real reference)
    L = lambda y, s, e: dict(start=s, end=e, style=dict(glyph_bbox=[100, y, 500, 41], plate=False, text_color=[255, 255, 255]))
    blocks = analyze_ref.group_blocks([L(660, 36, 366), L(719, 0, 366), L(774, 0, 366)], 720)
    check("stack: a line missed for its first frames stays in the block", len(blocks) == 1, str([len(b) for b in blocks]))
    # outlined caption over changing footage (real job 6bbeed): rows read in other colours and re-read later
    T = lambda t, y, w, s, e, col: dict(text=t, start=s, end=e, style=dict(glyph_bbox=[100, y, w, 40], plate=False, text_color=col))
    rows = [T("when I walk in on him", 600, 478, 0, 191, [255] * 3), T("Chgatine), lout its", 650, 373, 0, 64, [0] * 3),
            T("with a guy", 700, 231, 0, 64, [255] * 3), T("cheating,", 650, 190, 99, 191, [255] * 3), T("with a guy", 700, 231, 99, 191, [255] * 3)]
    blocks = analyze_ref.group_blocks(rows, 720, ["when I walk in on him cheating, but it's with a guy"])
    check("stack: with the brief, one block of 3 rows over the whole time", len(blocks) == 1 and len(blocks[0]) == 3
          and all((l["start"], l["end"]) == (0, 191) for l in blocks[0]) and blocks[0][1]["style"]["glyph_bbox"][2] == 373,
          str([[(l["text"], l["start"], l["end"]) for l in b] for b in blocks]))

    # Instagram per-line boxes (real ref 14): tall crops overlap the next line, the last box was missed (read as white text)
    import numpy as np
    def P_(t, box, plate, h=57, ink=((0, 40),)):
        m = np.zeros((h, box[2]), bool)
        for a, b in ink: m[a:b, 5:-5] = True
        st = dict(glyph_bbox=box, text_color=[5, 5, 5], plate=True, plate_bbox=plate, plate_color=[253, 253, 253], corner_radius=7) if plate else \
             dict(glyph_bbox=box, text_color=[255, 255, 255], plate=False, colour_doubt="voted black", outline=dict(width=2, color=[0, 0, 0]))
        return dict(text=t, start=0, end=124, style=st, gmask=m)
    rows = [P_("other women:", [222, 776, 274, 31], [202, 761, 316, 71], h=31, ink=((0, 31),)),
            P_("“I'm so independent I don't", [95, 881, 531, 57], [74, 867, 574, 75], ink=((0, 40), (54, 57))),
            P_("need to text my man all", [131, 915, 458, 59], [110, 913, 503, 73], ink=((0, 3), (20, 59))),
            P_("day”", [302, 978, 108, 57], None, ink=((0, 8), (50, 57)))]
    blocks = analyze_ref.group_blocks(rows, 720)
    q = blocks[1] if len(blocks) == 2 else []
    check("stack: touching per-line boxes are one block, the missed box joins it, each line trimmed to its own rows",
          len(blocks) == 2 and [l["text"] for l in q] == ["“I'm so independent I don't", "need to text my man all", "day”"]
          and all(l["style"]["plate"] and l["style"]["text_color"] == [5, 5, 5] for l in q) and "outline" not in q[2]["style"]
          and [l["style"]["glyph_bbox"][3] for l in q[:2]] == [40, 37],
          str([[(l["text"], l["style"]["glyph_bbox"], l["style"]["plate"]) for l in b] for b in blocks]))
    # a crowd meme on a real reference when this machine has it (ref 4: her shot, then "His following list")
    crowd = next((p for p in (os.path.join(PIPE, "..", "references", x, "4.mp4") for x in ("", "done")) if os.path.exists(p)), None)
    if crowd:
        import frames as fr
        check("stack: a crowd has many faces in every frame, her shot one or two",
              fr.face_count(crowd, 172, 240) >= fr.CROWD > fr.face_count(crowd, 0, 107), "")

    # a caption never hides her face (user's rule): moved above her face when there is room, else below, else smaller
    import render
    W, H = 1080, 1920; face = [(400, 120, 280, 330)] * 4                  # her face high in the frame: no room above
    box = [240, 200, 600, 120]                                             # the reference's caption place: across her eyes
    up, how_up = render.clear_of_face([240, 760, 600, 120], [(400, 700, 280, 330)] * 4, W, H)
    down, how_down = render.clear_of_face(box, face, W, H)
    check("stack: a caption over her face moves above it when there's room, else below, and then clears it",
          render.covers(box, face) == 1.0 and how_up == "above her face" and up[1] + up[3] <= 700 and how_down == "below her face"
          and down[1] >= 450 and render.covers(down, face) == 0.0 and render.covers([240, 1500, 600, 120], face) == 0.0, str((up, how_up, down, how_down)))
    # moved as little as possible: under her chin when that's nearer than above her head; a stray detection is ignored
    real = [(376, 540, 286, 320), (457, 300, 286, 304), (428, 510, 296, 314), (497, 509, 289, 315)]   # water job
    near, how_near = render.clear_of_face([240, 700, 600, 120], [(400, 400, 280, 330)] * 4, W, H)
    check("stack: a moved caption takes the clear spot nearest its place; a stray face far off is dropped",
          how_near == "below her face" and render.stray_faces_dropped(real + [(0, 1190, 238, 292)]) == real
          and render.stray_faces_dropped(real) == real, str((near, how_near)))
    # plain white text over her dark top (real ref 20): no full-width "box", no outline (it is dark 18 px out)
    dark = next((p for p in (os.path.join(PIPE, "..", "references", x, "20.mp4") for x in ("", "done")) if os.path.exists(p)), None)
    if dark:
        out = os.path.join(WORK, "stack20"); shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
        st = analyze_ref.analyze(dark, out)["captions"][0]["style"]
        check("stack: white text over a dark top is plain text, not boxed, not outlined", not st["plate"] and not st.get("outline"), str(st.get("plate_bbox")) + str(st.get("outline")))

    # an AI clip's own cut a frame before the reference's (real ref n_a_t_k: clip cut at 112, segment 0-113): it ends there
    import prepare, frames as fr_
    real_cuts = fr_.clip_cuts; fr_.clip_cuts = lambda path: [112]
    A_ = dict(shots=[dict(id="shot00", start_frame=0, end_frame=141), dict(id="shot01", start_frame=141, end_frame=314)])
    P_ = dict(segments=[dict(shot="shot00", source="clip", mode="retime", source_in_frame=0, source_out_frame=113),
                        dict(shot="shot01", source="reference")], notes=[])
    prepare.snap_to_clip_cuts(P_, "clip", "x.mp4", A_, 24)
    far = dict(segments=[dict(shot="shot00", source="clip", mode="retime", source_in_frame=0, source_out_frame=140)], notes=[])
    prepare.snap_to_clip_cuts(far, "clip", "x.mp4", A_, 24); fr_.clip_cuts = real_cuts
    check("stack: a clip segment ends at the clip's own cut just before the reference's, not one far before it",
          P_["segments"][0]["source_out_frame"] == 112 and far["segments"][0]["source_out_frame"] == 140, str(P_["segments"][0]) + str(far["segments"][0]))


def case_setup():
    sys.path.insert(0, PIPE); import numpy as np, frames as fr
    N = 180; fh = np.full(N, 0.10); fy = np.full(N, 0.3)
    fh[:12] = np.nan; fh[12:18] = 0.2; fy[12:18] = 0.0            # at the phone after pressing record, face cut by the top edge
    fh[140:170] = np.linspace(0.10, 0.2, 30); fh[170:] = np.nan   # walks up to the phone to stop it
    lo, hi, why = fr.usable_range(fh, fy, 30)
    check("setup: head and tail setup frames are cut", 18 <= lo <= 40 and 120 <= hi <= 140, "%d-%d %s" % (lo, hi, why))
    # 2026-12-19 job d4db56: the reference itself ends with her walking up to the lens, so the take's walk-up is the act
    import align, tempfile
    d = tempfile.mkdtemp(); ref, take = os.path.join(d, "ref.mp4"), os.path.join(d, "take.mov")
    for p in (ref, take): open(p, "w").close()
    json.dump(dict(reference=ref), open(os.path.join(d, "ref_analysis.json"), "w"))
    rh = np.full(150, 0.10); rh[110:] = np.linspace(0.10, 0.3, 40)          # reference: last 40 frames walk up
    tracks = {ref: (rh, np.full(150, 0.3)), take: (fh, fy)}
    old = align.faces, align.raw_motion
    align.faces = lambda w, p: tracks[p]; align.raw_motion = lambda w, p: (None, None)
    try:
        lo2, hi2, why2 = align.take_range(d, take, 30)
        tracks[ref] = (np.full(150, 0.10), np.full(150, 0.3)); lo3, hi3, _ = align.take_range(d, take, 30)
    finally:
        align.faces, align.raw_motion = old; shutil.rmtree(d, ignore_errors=True)
    check("setup: a walk-up the reference ends with too is kept", hi2 > hi + 25 and hi3 == hi, "%d -> %d (%s); plain reference %d" % (hi, hi2, why2, hi3))
    lo, hi, why = fr.usable_range(np.full(N, 0.1), np.full(N, 0.3), 30)
    check("setup: a take with no setup keeps every frame", (lo, hi) == (0, N), "%d-%d" % (lo, hi))
    lo, hi, why = fr.usable_range(np.full(N, np.nan), np.full(N, np.nan), 30)
    check("setup: no faces -> no restriction", (lo, hi) == (0, N), "%d-%d" % (lo, hi))
    # take on a stand that ends with her reaching for the phone (motion measured on a real take)
    quiet = np.full(N, 0.12); quiet[60:70] = 0.5; quiet[160:172] = 1.3; quiet[172:] = 0.3
    lo, hi, why = fr.usable_range(np.full(N, 0.3), np.full(N, 0.1), 30, subj=quiet)
    check("setup: reaching for the phone at the end is cut", 150 <= hi <= 160, "%d-%d %s" % (lo, hi, why))
    hand = 0.6 + 0.3 * np.sin(np.arange(N) / 7.0); hand[170:] = 1.1   # handheld take, livelier ending
    lo, hi, why = fr.usable_range(np.full(N, 0.3), np.full(N, 0.1), 30, subj=hand)
    check("setup: a handheld take's lively ending is kept", hi == N, "%d-%d %s" % (lo, hi, why))


def case_brief():
    sys.path.insert(0, PIPE); import studio, prepare as pr
    t = ('[Text Overlay]\nExact English audience copy: "Part 1: "I asked the universe "what door should I open?"" in the middle.\n'
         'Part 2: "UNIVERSE ANSWER" in big letters."\nShow from the opening.\n\n[How to Shoot]\nVertical')
    check("brief: multi-part captions with inner quotes", studio.brief_captions(t) == ['I asked the universe "what door should I open?"', "UNIVERSE ANSWER"],
          str(studio.brief_captions(t)))
    t = ('[Text Overlay]\nExact English audience copy: "Part 1: "girls waking up:" at the top in small, bold letters for the first 5 seconds.\n'
         'Part 2: "guys waking up:" in the same spot for the rest of the clip."\nShow from the opening.\n\n[How to Shoot]\nVertical')   # bulk request, 2026-12-22
    check("brief: two parts placed 'at the top' / 'in the same spot'", studio.brief_captions(t) == ["girls waking up:", "guys waking up:"], str(studio.brief_captions(t)))
    t = "4. When he tells\nBailey Lawson · ELM-E09TF · Due 2026-12-24 · Assigned to you\nWhat to change\n\nchange font color\n\n[VIRAL REEL BRIEF]\n\n[Reel Plan]"
    got = studio.request_titles(["Bailey Lawson · 1. girls waking up: / guys waking up:\n1 files · 1 saved edits\nDue 2026-12-24 · Edit request",
                                 "Open file 1 · edit saved", "Log out"])
    check("studio: only request cards are requests, not file buttons ('Open file 1 · edit saved')", got == ["1. girls waking up: / guys waking up:"], str(got))
    check("studio: a bulk request is told from a normal one", studio.bulk("Refresh\nBulk edit request · 4 active files\nFile 1") and not studio.bulk("4. When he tells · 1 active files"))
    check("studio: a request sent back carries the reviewer's change", studio.revision(t) == "change font color" and studio.revision("[VIRAL REEL BRIEF]\nx") is None, repr(studio.revision(t)))
    t = '[Text Overlay]\nExact English audience copy: "He asked for pics :(((" and an emoji in the middle. Keep it."\nShow'
    check("brief: single caption ends before where it goes", studio.brief_captions(t) == ["He asked for pics :((("], str(studio.brief_captions(t)))
    # 2026-12-19 job d1c5c0: words popping up under the main caption are listed in quotes in the overlay section
    b = ('[Text Overlay]\nExact English audience copy: "when the ingredients include:" at the top. Under it, one word at a time: '
         '"palm oil", "microplastics", "uranium-238", then "sugar". The last word stays."\nShow.\n\n[How to Shoot]\nSay "hi" here')
    cap = lambda i, t, s: dict(id="cap%02d" % i, text=t, start_frame=s, end_frame=s + 30)
    plan, notes = {}, []
    pr.brief_texts(plan, dict(captions=[cap(1, "palm oil", 0), cap(2, "ten aff I", 20), cap(3, "uranium-2338", 40), cap(4, "WSS", 60), cap(5, "hi", 70)]),
                   dict(captions=["when the ingredients include:"], brief=b), notes)
    got = [c["text"] for c in plan["captions"]]
    check("brief: quoted overlay words kept with the brief's spelling, noise left out", got == ["palm oil", "uranium-238"], str(got))
    # same job: a misread at the bottom repeated the main caption for 9 frames while the real one was on screen
    st = lambda w: dict(lines=[dict(glyph_bbox=[0, 0, w, 40])])
    main_ = lambda i, t, s, e: dict(id="cap%02d" % i, text=t, start_frame=s, end_frame=e, style=st(400))
    plan, notes = {}, []
    pr.brief_texts(plan, dict(captions=[main_(0, "when the ingredients include:", 0, 344), main_(4, "ey Ii", 63, 72)]),
                   dict(captions=["when the ingredients include:"], brief=b), notes)
    check("brief: a misread beside a whole on-screen caption is left out", [c["id"] for c in plan["captions"]] == ["cap00"], str(plan["captions"]))
    plan, notes = {}, []                     # two rows of one caption read as separate entries: both stay
    pr.brief_texts(plan, dict(captions=[main_(0, "when he tells me not to raise", 0, 90), main_(1, "my voice at him instead", 0, 90)]),
                   dict(captions=["when he tells me not to raise my voice at him instead"], brief=""), notes)
    check("brief: rows of one caption are not duplicates", len(plan["captions"]) == 2, str(plan["captions"]))
    # measured line widths and matched fonts of real references (2026-12-17 jobs 6bbeed, 96f68e, 0a45d6)
    for text, widths, font, want in [
            ("when I walk in on him cheating, but it's with a guy", [478, 373, 231], "Inter SemiBold", "when I walk in on him\ncheating, but it's\nwith a guy"),
            ('I asked the universe "what door should I open to become rich?"', [573, 534], "Open Sans Bold", 'I asked the universe "what door\nshould I open to become rich?"'),
            ("When he introduces you to his family and u realize u chose the wrong brother", [366, 400, 337, 264], "Young Serif",
             "When he introduces\nyou to his family and u\nrealize u chose the\nwrong brother")]:
        w = pr.wrap_like(text, widths, next(f for f in pr.FONTS if f["name"] == font))
        check("brief: line breaks follow the reference's measured widths (%s)" % font, w == want, repr(w))


def case_inbox():
    d = os.path.join(WORK, "case_inbox"); shutil.rmtree(d, ignore_errors=True)
    inbox, jobs = os.path.join(d, "inbox"), os.path.join(d, "jobs"); os.makedirs(inbox); os.makedirs(jobs)
    t = time.time() - 86400; truth = {}
    for k, case in enumerate(["case_trim", "case_still", "case_short"]):
        for j, fn in enumerate(sorted(os.listdir(os.path.join(FIX, case)))):
            dst = os.path.join(inbox, fn); shutil.copy(os.path.join(FIX, case, fn), dst)
            os.utime(dst, (t + k * 600 + j * 3, t + k * 600 + j * 3)); truth[fn] = case
    code, out = sh(os.path.join(PIPE, "sort_inbox.py"), "--inbox", inbox, "--jobs", jobs)
    G = json.load(open(os.path.join(inbox, ".groups.json"))) if code == 0 else {"groups": []}
    ok = len(G["groups"]) == 3 and all(len({truth[f] for f in [g["reference"]] + g["raws"]}) == 1 for g in G["groups"])
    check("inbox: files grouped into the right jobs", ok, "" if ok else out[-300:])


def case_synced():
    """Clips already cut to a reference's audio (references/ folder, user-supplied), 24 fps in a 30 fps reel:
    paired by sound, one job per clip with the reference copied, every shot drafted from the clip at the same
    moment; a clip ending a few frames early holds its last frame, one ending much earlier ends the reel."""
    d = os.path.join(WORK, "case_synced"); shutil.rmtree(d, ignore_errors=True)
    inbox, refs, jobs = (os.path.join(d, n) for n in ("inbox", "references", "jobs"))
    for p in (inbox, refs, jobs): os.makedirs(p)
    ff = lambda *a: subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)
    beeps = lambda rate: "aevalsrc='0.5*sin(660*2*PI*t)*gt(sin(2*PI*t*%s),0.4)':s=44100:d=3" % rate
    for name, rate in (("vid_a.mp4", 1.7), ("vid_b.mp4", 2.9), ("vid_c.mp4", 4.3)):        # references, different sound
        ff("-f", "lavfi", "-i", "testsrc2=s=360x640:r=30:d=3", "-f", "lavfi", "-i", beeps(rate), "-shortest",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", os.path.join(refs, name))
    clip = lambda name, ref, dur: ff("-f", "lavfi", "-i", "testsrc=s=288x500:r=24:d=%s" % dur, "-i", os.path.join(refs, ref), "-map", "0:v", "-map", "1:a",
                                     "-t", str(dur), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", os.path.join(inbox, name))
    for name, ref, dur in (("clip_00018.mp4", "vid_a.mp4", 3.5), ("clip_00027.mp4", "vid_b.mp4", 2.5), ("clip_00031.mp4", "vid_c.mp4", 2.9)):
        clip(name, ref, dur)                     # longer / 15 frames short / 2 frames short
    code, out = sh(os.path.join(PIPE, "sort_inbox.py"), "--inbox", inbox, "--jobs", jobs)
    G = json.load(open(os.path.join(inbox, ".groups.json"))) if code == 0 else {"groups": []}
    pairs = sorted((g["raws"][0], g["reference"], g["confidence"], abs(g.get("synced", {}).get("offset_s", 9)) < 0.02) for g in G["groups"])
    check("synced: clips paired with their references by audio", pairs == [("clip_00018.mp4", "vid_a.mp4", "high", True),
          ("clip_00027.mp4", "vid_b.mp4", "high", True), ("clip_00031.mp4", "vid_c.mp4", "high", True)], str(G["groups"]) + out[-300:])
    sh(os.path.join(PIPE, "sort_inbox.py"), "--apply", "--inbox", inbox, "--jobs", jobs)
    J = {sorted(os.listdir(os.path.join(jobs, n)))[1]: os.path.join(jobs, n) for n in os.listdir(jobs)}     # clip name -> job
    check("synced: one job per clip, references copied and kept in references/", sorted(J) == ["clip_00018.mp4", "clip_00027.mp4", "clip_00031.mp4"]
          and all(len(os.listdir(j)) == 3 for j in J.values()) and len(os.listdir(refs)) == 3, str({k: os.listdir(v) for k, v in J.items()}))
    for clip_, want, tl, label in (("clip_00018.mp4", [("shot00", "retime", 0, 72)], None, "time"),
                                   ("clip_00027.mp4", [("shot00", "retime", 0, 60)], {"trim_end": 15}, "short"),
                                   ("clip_00031.mp4", [("shot00a", "retime", 0, 70), ("shot00b", "hold", 69, None)], None, "hold")):
        j = J.get(clip_, d); code, out = sh(os.path.join(PIPE, "prepare.py"), j)
        P = json.load(open(os.path.join(j, ".work", "plan.draft.json"))) if code == 0 else {"segments": []}
        got = [(x["shot"], x.get("mode"), x.get("source_in_frame"), x.get("source_out_frame")) for x in P["segments"]]
        check({"time": "synced: draft maps the 24 fps clip by time", "short": "synced: a clip ending 0.5 s early ends the reel with it",
               "hold": "synced: a clip ending 2 frames early holds its last frame"}[label],
              P.get("synced") and got == want and P.get("timeline") == tl, str(got) + str(P.get("timeline")) + str(P.get("split")) + out[-300:])
        render_verify(j, P, label)             # an absolute job path: os.path.join(WORK, j) is j
    # delivered: the reference moves to references/done/, where a later clip of it is still paired
    w = os.path.join(J.get("clip_00018.mp4", d), ".work"); shutil.copy(os.path.join(w, "plan_time.json"), os.path.join(w, "plan.json"))
    code, out = sh(os.path.join(PIPE, "clean.py"), J.get("clip_00018.mp4", d))
    clip("clip_00099.mp4", os.path.join("done", "vid_a.mp4"), 3.2) if os.path.exists(os.path.join(refs, "done", "vid_a.mp4")) else None
    code2, out2 = sh(os.path.join(PIPE, "sort_inbox.py"), "--inbox", inbox, "--jobs", jobs)
    G = json.load(open(os.path.join(inbox, ".groups.json"))) if code2 == 0 else {"groups": []}
    check("synced: clean moves the reference to references/done/, still paired from there",
          sorted(os.listdir(refs)) == ["done", "vid_b.mp4", "vid_c.mp4"] and [g["reference"] for g in G["groups"]] == ["vid_a.mp4"],
          str(os.listdir(refs)) + str(G["groups"]) + out[-200:])
    # meme detection by face identity, on a real reference when this machine has it (the creator, then a man eating: a meme)
    real = next((p for p in (os.path.join(PIPE, "..", "references", x, "baley_ref_12.mp4") for x in ("", "done")) if os.path.exists(p)), None)
    if real:
        sys.path.insert(0, PIPE); import frames as fr
        F = fr.face_ids(real, [(0, 96), (96, 244)]); l = fr.likeness(F[1], F[0])
        check("synced: a meme's face is another person than the creator", l is not None and l < fr.OTHER_PERSON, str(l))
        d = fr.scene_distance(real, [(0, 96), (96, 244)], 1, [0])
        check("synced: the meme is another scene than her own shot (for memes without a face)", d > fr.OTHER_SCENE, "%.2f" % d)
    own = next((p for p in (os.path.join(PIPE, "..", "references", x, "bailey_ref_16.mp4") for x in ("", "done")) if os.path.exists(p)), None)
    if own:   # her back to the camera (no face), then sweater -> dress: same room, her own shots
        sys.path.insert(0, PIPE); import frames as fr
        R = [(0, 56), (56, 106), (106, 181), (181, 224), (224, 277)]; d = [fr.scene_distance(own, R, i, [2, 3, 4]) for i in (0, 1)]
        check("synced: her own faceless shots are the same scene as her shots with a face", max(d) <= fr.OTHER_SCENE, str([round(x, 2) for x in d]))


def case_run():
    d = os.path.join(WORK, "case_run"); shutil.rmtree(d, ignore_errors=True)
    inbox, jobs = os.path.join(d, "inbox"), os.path.join(d, "jobs"); os.makedirs(inbox); os.makedirs(jobs)
    t = time.time() - 3600
    for j, fn in enumerate(sorted(os.listdir(os.path.join(FIX, "case_trim")))):
        dst = os.path.join(inbox, fn); shutil.copy(os.path.join(FIX, "case_trim", fn), dst); os.utime(dst, (t + j, t + j))
    code, out = sh(os.path.join(PIPE, "run.py"), "--no-pull", "--inbox", inbox, "--jobs", jobs)
    vids = os.listdir(os.path.join(d, "final", "studio")) if os.path.isdir(os.path.join(d, "final", "studio")) else []
    revs = os.listdir(os.path.join(d, "output")) if os.path.isdir(os.path.join(d, "output")) else []
    check("run: inbox -> job -> video in final/ + comparison in output/, verified, in one command", len(vids) == 1
          and revs == [vids[0][:-4] + "_review.mp4"] and "checks passed" in out
          and "FAIL" not in out and len(os.listdir(jobs)) == 1, out[-500:])
    code, out = sh(os.path.join(PIPE, "run.py"), "--no-pull", "--inbox", inbox, "--jobs", jobs)
    check("run: a second run finds no new jobs", "no new jobs" in out, out[-200:])
    # two jobs with the same caption made in one run each get their own video (names are claimed one render at a time)
    d2 = os.path.join(WORK, "case_run_same"); shutil.rmtree(d2, ignore_errors=True)
    inbox2, jobs2 = os.path.join(d2, "inbox"), os.path.join(d2, "jobs"); os.makedirs(inbox2)
    for k in (0, 1): shutil.copytree(os.path.join(FIX, "case_trim"), os.path.join(jobs2, "same_%d" % k))
    code, out = sh(os.path.join(PIPE, "run.py"), "--no-pull", "--inbox", inbox2, "--jobs", jobs2)
    vids = sorted(os.listdir(os.path.join(d2, "final", "studio"))) if os.path.isdir(os.path.join(d2, "final", "studio")) else []
    check("run: two jobs with one caption get two videos", len(vids) == 2 and out.count("checks passed") == 2, str(vids) + out[-300:])
    # 2026-12-19: push found the video only through plan output.path, which caption-named plans don't set
    sys.path.insert(0, PIPE); import studio
    j = os.path.join(jobs, os.listdir(jobs)[0]); s = j + "_studio"; shutil.copytree(j, s)
    os.rename(os.path.join(s, "d_trimtake.mov"), os.path.join(s, "d_abc123.mov"))
    pp = os.path.join(s, ".work", "plan.json"); p = open(pp, encoding="utf-8").read().replace("d_trimtake", "d_abc123")
    open(pp, "w", encoding="utf-8").write(p)
    found = []
    for _ in range(2):            # as run left it, then after clean.py (analysis gone, path pinned in the plan)
        try: found.append(os.path.exists(studio.job_upload(s)[2]))
        except (SystemExit, Exception) as e: found.append(repr(e))
        if not found[1:]: sh(os.path.join(PIPE, "clean.py"), s)
    check("studio: push finds the caption-named video, before and after clean", found == [True, True], str(found))


def main():
    want = sys.argv[1:]
    if not os.path.exists(os.path.join(FIX, "extra", "ref_slowdrift.mp4")):
        subprocess.run([PY, "-I", os.path.join(HERE, "make_fixtures.py"), FIX], check=True)
    shutil.rmtree(os.path.dirname(OUTPUT), ignore_errors=True); shutil.rmtree(REVIEWS, ignore_errors=True)
    t = time.time()
    for name, fn in [("trim", case_trim), ("still", case_still), ("short", case_short), ("letterbox", case_letterbox), ("band", case_band), ("colour", case_colour), ("ocr", case_ocr), ("samepal", case_samepal), ("stack", case_stack), ("blur", case_blur), ("setup", case_setup), ("brief", case_brief), ("inbox", case_inbox), ("synced", case_synced), ("run", case_run)]:
        if not want or any(w in name for w in want): fn()
    bad = [r for r in results if not r[1]]
    print("\n%d/%d passed in %.0fs" % (len(results) - len(bad), len(results), time.time() - t))
    if not bad and not want:   # all passed: drop the test results (kept on failure, to look at)
        shutil.rmtree(os.path.dirname(WORK), ignore_errors=True)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
