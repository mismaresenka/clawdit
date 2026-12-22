"""Sort a mixed inbox of references and raw takes into job folders.

    python pipeline/sort_inbox.py            # propose groups: inbox/.groups.json + inbox/.groups.png (hidden)
    python pipeline/sort_inbox.py --apply    # move files into jobs/<job>/ as listed in inbox/_groups.json

Each file is first labelled reference or raw take (same rules as prepare.py: name, then content).
Raw takes are then grouped with a reference by the first signal that works:
  1. Download page: browsers record the page a file was downloaded from (Windows Zone.Identifier,
     macOS "Where from", Linux xattrs). Files from the same page are one job. This is used only
     when every file has a page and each page holds exactly one reference.
  2. Download time: files that arrived close together (default within 90 s of each other) are one
     job. If several references arrived together, each raw goes to the nearest reference in time
     and the group is flagged "check".
Nothing moves until --apply. Edit inbox/.groups.json first to correct a grouping.

Synced clips (references/ next to inbox/, filled by the user): a raw clip already cut to a reference's
audio is paired with it by matching the sound (same audio = same reel), before the rules above. Each
such clip is a whole video of its own, so it gets its own job; the reference is copied into the job
(references/ keeps it for its other clips; clean.py moves it to references/done/ once delivered, where it is
still found). The job is marked "synced" with the audio offset.
"""
import os, sys, re, json, shutil, argparse, subprocess, datetime
import numpy as np, cv2
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from prepare import info, VIDEO_EXT, REF_NAME


def download_page(path):
    """The web page a file was downloaded from, if the OS recorded it (None otherwise)."""
    try:   # Windows (NTFS alternate data stream written by Chrome/Edge/Firefox)
        with open(path + ":Zone.Identifier", encoding="utf-8", errors="ignore") as f:
            z = dict(l.strip().split("=", 1) for l in f if "=" in l)
        if z.get("ReferrerUrl"): return z["ReferrerUrl"]
    except OSError:
        pass
    try:   # Linux (Chrome/Firefox extended attribute)
        return os.getxattr(path, "user.xdg.referrer.url").decode()
    except (OSError, AttributeError):
        pass
    if sys.platform == "darwin":   # macOS: [file URL, page URL]
        r = subprocess.run(["mdls", "-name", "kMDItemWhereFroms", "-raw", path], capture_output=True, text=True)
        urls = re.findall(r'"([^"]+)"', r.stdout)
        if len(urls) >= 2: return urls[-1]
    return None


AUDIO_RATE, AUDIO_HOP = 8000, 80          # 10 ms loudness steps
AUDIO_MATCH = 0.5                         # same audio scores 0.93-1.00, different reels 0.15 or less (12 real clips)


def audio_onsets(path):
    """Loudness changes of a file's audio every 10 ms, normalised (None without audio)."""
    a = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(AUDIO_RATE), "-f", "f32le", "-"],
                                     capture_output=True).stdout, np.float32)
    n = len(a) // AUDIO_HOP
    if n < 50: return None
    e = np.log1p(100 * np.sqrt((a[:n * AUDIO_HOP].reshape(n, AUDIO_HOP) ** 2).mean(1)))
    d = np.diff(e, prepend=e[0]); return (d - d.mean()) / (d.std() + 1e-9)


def audio_match(ref, raw):
    """(score, offset in seconds) of the best alignment of two onset curves: score ~1 for the same audio,
    offset > 0 when the raw's audio starts that much later than the reference's."""
    m = 1 << int(np.ceil(np.log2(len(ref) + len(raw))))
    c = np.fft.irfft(np.fft.rfft(raw, m) * np.conj(np.fft.rfft(ref, m)), m)
    c = np.concatenate([c[-(len(ref) - 1):], c[:len(raw)]]); k = int(np.argmax(c))
    return float(c[k] / min(len(ref), len(raw))), (k - (len(ref) - 1)) * AUDIO_HOP / AUDIO_RATE


def group_by_audio(files, refs_dir):
    """Raw clips that carry a reference's own audio (from refs_dir): one job each. Returns (groups, rest)."""
    seen, paths = set(), []                   # references/ first, then references/done/ (delivered, may have more clips)
    for d in (refs_dir, os.path.join(refs_dir, "done")):
        for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if os.path.splitext(n)[1].lower() in VIDEO_EXT and not n.startswith((".", "_")) and n not in seen: seen.add(n); paths.append(os.path.join(d, n))
    refs = [(info(p), audio_onsets(p)) for p in paths]
    refs = [(r, e) for r, e in refs if e is not None]
    if not refs: return [], files
    groups, rest = [], []
    for f in files:
        e = audio_onsets(f["path"]) if f["has_audio"] else None
        scores = sorted(((*audio_match(re_, e), r) for r, re_ in refs), key=lambda x: -x[0]) if e is not None else []
        if not scores or scores[0][0] < AUDIO_MATCH: rest.append(f); continue
        (s, off, r), nxt = scores[0], (scores[1][0] if len(scores) > 1 else 0)
        r = dict(r, mtime=f["mtime"], birth=f["birth"])          # the job is named after when the clip arrived
        groups.append(dict(ref=r, raws=[f], confidence="high" if nxt < AUDIO_MATCH else "check: audio matches two references",
                           why="same audio as %s (match %.2f, next best %.2f), offset %+.2fs" % (r["name"], s, nxt, off),
                           synced=dict(offset_s=round(off, 3), match=round(s, 3)), reference_from=os.path.dirname(r["path"])))
    return groups, rest


def label(f):
    if any(re.search(p, f["name"], re.I) for p in REF_NAME): return True, "name"
    if f["camera"]: return False, "camera tag"
    if f["has_audio"]: return True, "content (audio, no camera tag)"
    return False, "content (no audio)"


def group_by_page(files):
    """Group files that carry a download page. Returns (groups, files_without_page) or None when the
    pages don't split cleanly into one reference each (e.g. every task shares one generic page)."""
    paged = [f for f in files if f["page"]]
    if not paged: return None
    pages = {}
    for f in paged: pages.setdefault(f["page"], []).append(f)
    groups = []
    for page, fs in pages.items():
        refs = [f for f in fs if f["is_ref"]]
        if len(refs) != 1: return None
        groups.append(dict(ref=refs[0], raws=[f for f in fs if not f["is_ref"]], confidence="high", why="same download page"))
    return groups, [f for f in files if not f["page"]]


def group_by_time(files, key, gap):
    fs = sorted(files, key=lambda f: f[key])
    clusters = []
    for f in fs:
        if clusters and f[key] - clusters[-1][-1][key] <= gap: clusters[-1].append(f)
        else: clusters.append([f])
    groups = []
    for c in clusters:
        refs = [f for f in c if f["is_ref"]]; raws = [f for f in c if not f["is_ref"]]
        span = c[-1][key] - c[0][key]
        if len(refs) == 1:
            groups.append(dict(ref=refs[0], raws=raws, confidence="high" if raws else "check: no raw takes",
                               why="downloaded within %.0fs" % span))
        elif not refs:
            groups.append(dict(ref=None, raws=raws, confidence="unmatched", why="no reference downloaded near these"))
        elif span < 2:   # identical times: the files were copied, so download times are gone
            groups += [dict(ref=r, raws=[], confidence="check: no usable download times",
                            why="all files share one timestamp (copied, not moved?) - group by eye") for r in refs]
            groups.append(dict(ref=None, raws=raws, confidence="unmatched", why="download times identical"))
        else:
            gs = [dict(ref=r, raws=[], confidence="check: %d references downloaded together" % len(refs),
                       why="nearest reference by download time") for r in refs]
            for w in raws:
                min(gs, key=lambda g: abs(g["ref"][key] - w[key]))["raws"].append(w)
            groups += gs
    return groups


def quality(groups):
    return sum(1 for g in groups if g["ref"] and g["raws"] and g["confidence"] == "high")


def job_name(g, key, used):
    t = datetime.datetime.fromtimestamp((g["ref"].get(key) if key else None) or g["ref"]["mtime"])
    m = re.search(r"[0-9a-f]{6,}", g["ref"]["name"], re.I)
    tag = re.sub(r"\W", "", os.path.splitext(g["ref"]["name"])[0])[:24] if g.get("synced") else \
        (m.group(0)[:6] if m else re.sub(r"\W", "", g["ref"]["name"])[:6])     # synced: one job per clip, named after its reference
    base = "%s_%s" % (t.strftime("%Y-%m-%d_%H%M"), tag.lower())
    name, i = base, 2
    while name in used: name, i = "%s-%d" % (base, i), i + 1
    used.add(name); return name


def thumb(path, h=200):
    cap = cv2.VideoCapture(path); n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
    cap.set(cv2.CAP_PROP_POS_FRAMES, n // 2); ok, f = cap.read()
    if not ok: return np.zeros((h, int(h * 0.56), 3), np.uint8)
    g = f.mean(2); rows = np.where(g.mean(1) > 12)[0]; cols = np.where(g.mean(0) > 12)[0]
    if len(rows) > 10 and len(cols) > 10: f = f[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]   # drop letterbox bars
    return cv2.resize(f, (max(1, int(f.shape[1] * h / f.shape[0])), h))


def preview(groups, out_png):
    rows = []
    for g in groups:
        items = ([("REFERENCE", g["ref"])] if g["ref"] else []) + [("raw", w) for w in g["raws"]]
        tiles = []
        for kind, f in items:
            t = thumb(f["path"]); cap = np.zeros((34, max(t.shape[1], 150), 3), np.uint8)
            cv2.putText(cap, kind, (4, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 255, 255) if kind == "REFERENCE" else (255, 255, 255), 1, cv2.LINE_AA)
            cv2.putText(cap, f["name"][:24], (4, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (200, 200, 200), 1, cv2.LINE_AA)
            t = np.pad(t, ((0, 0), (0, cap.shape[1] - t.shape[1]), (0, 0)))
            tiles.append(np.vstack([cap, t])); tiles.append(np.full((234, 6, 3), 40, np.uint8))
        row = np.hstack(tiles) if tiles else np.zeros((234, 10, 3), np.uint8)
        head = np.zeros((26, max(row.shape[1], 700), 3), np.uint8)
        cv2.putText(head, "%s   [%s]  %s" % (g.get("job") or "UNMATCHED", g["confidence"], g["why"]), (6, 18),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 200, 255) if g["confidence"] != "high" else (120, 255, 120), 1, cv2.LINE_AA)
        rows.append((head, row))
    W = max(max(h.shape[1], r.shape[1]) for h, r in rows) if rows else 10
    pad = lambda a: np.pad(a, ((0, 0), (0, W - a.shape[1]), (0, 0)))
    cv2.imwrite(out_png, np.vstack([pad(x) for h, r in rows for x in (h, r, np.full((8, W, 3), 90, np.uint8))]))


def propose(inbox, gap, refs_dir):
    names = sorted(n for n in os.listdir(inbox) if os.path.splitext(n)[1].lower() in VIDEO_EXT and not n.startswith("_"))
    files = []
    for n in names:
        p = os.path.join(inbox, n); f = info(p); st = os.stat(p)
        f["is_ref"], f["labelled_by"] = label(f)
        f.update(mtime=st.st_mtime, birth=getattr(st, "st_birthtime", None), page=download_page(p))
        files.append(f)
    if not files: print("inbox is empty"); return
    synced, files = group_by_audio(files, refs_dir)
    for g in synced: g["raws"][0].update(is_ref=False, labelled_by="audio of a file in %s" % os.path.basename(refs_dir))
    keys = ["birth", "mtime"] if all(f["birth"] for f in files) else ["mtime"]
    by_page = group_by_page(files) if files else None
    groups, rest = (by_page if by_page else ([], files))
    method = "audio (%d synced clips)" % len(synced) if synced else ""
    if by_page: method += (" + " if method else "") + "download page"
    groups = synced + groups
    key = None
    if rest:
        key = max((quality(group_by_time(rest, k, gap)), -i, k) for i, k in enumerate(keys))[2]
        groups += group_by_time(rest, key, gap)
        method += (" + " if method else "") + "download time (%s)" % ("file creation" if key == "birth" else "file modified")
    used = set()
    for g in groups:
        g["job"] = job_name(g, key, used) if g["ref"] else None
    groups.sort(key=lambda g: (g["ref"] is None, g["job"] or ""))
    preview(groups, os.path.join(inbox, ".groups.png"))
    out = dict(method=method, gap_seconds=gap, groups=[dict(job=g["job"], reference=g["ref"]["name"] if g["ref"] else None,
               raws=[w["name"] for w in g["raws"]], confidence=g["confidence"], why=g["why"],
               **{k: g[k] for k in ("synced", "reference_from") if k in g}) for g in groups],
               files={f["name"]: dict(role="reference" if f["is_ref"] else "raw", labelled_by=f["labelled_by"],
                                      duration=f["duration"], camera=f["camera"], page=f["page"]) for f in files + [w for g in synced for w in g["raws"]]})
    json.dump(out, open(os.path.join(inbox, ".groups.json"), "w"), indent=2)
    print("grouped by %s\n" % method)
    for g in out["groups"]:
        print("%-26s [%s] %s" % (g["job"] or "UNMATCHED", g["confidence"], g["why"]))
        if g["reference"]: print("    reference: %s" % g["reference"])
        for w in g["raws"]: print("    raw:       %s" % w)
    print("\npreview: %s\nedit %s to fix any grouping, then run with --apply" % (
        os.path.join(inbox, ".groups.png"), os.path.join(inbox, ".groups.json")))


def apply(inbox, jobs):
    G = json.load(open(os.path.join(inbox, ".groups.json"), encoding="utf-8"))
    made = []
    for g in G["groups"]:
        if not g["job"] or not g["reference"]: continue
        d = os.path.join(jobs, g["job"]); os.makedirs(os.path.join(d, ".work"), exist_ok=True)
        src = os.path.join(g.get("reference_from", inbox), g["reference"])
        if os.path.exists(src):            # a reference from references/ stays there for its other clips
            (shutil.copy2 if "reference_from" in g else shutil.move)(src, os.path.join(d, g["reference"]))
        for n in g["raws"]:
            src = os.path.join(inbox, n)
            if os.path.exists(src): shutil.move(src, os.path.join(d, n))
        json.dump(dict(g, method=G["method"], sorted_at=datetime.datetime.now().isoformat(timespec="seconds")),
                  open(os.path.join(d, ".work", "sorted_from_inbox.json"), "w"), indent=2)
        made.append(d)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    for ext in ("json", "png"):
        p = os.path.join(inbox, ".groups.%s" % ext)
        if os.path.exists(p): os.replace(p, os.path.join(inbox, ".applied_%s.%s" % (stamp, ext)))
    print("created %d job(s):" % len(made))
    for d in made: print("  ", d)
    left = [n for n in os.listdir(inbox) if os.path.splitext(n)[1].lower() in VIDEO_EXT and not n.startswith(("_", "."))]
    if left: print("left in inbox (unmatched):", ", ".join(left))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--inbox", default="inbox"); ap.add_argument("--jobs", default="jobs")
    ap.add_argument("--gap", type=float, default=90, help="seconds between downloads that still count as one job")
    ap.add_argument("--refs", help="folder of references for synced clips (default: references/ next to the inbox)")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    refs = a.refs or os.path.join(os.path.dirname(os.path.abspath(a.inbox)), "references")
    apply(a.inbox, a.jobs) if a.apply else propose(a.inbox, a.gap, refs)
