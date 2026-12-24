"""Upload finished videos to the studio site as the cut for their request.

    python pipeline/studio.py login [email]             # sign in (asks for the emailed code); or STUDIO_EMAIL
    python pipeline/studio.py pull                      # download every assigned request into inbox/, as jobs
    python pipeline/studio.py push jobs/<name> [...]    # upload approved videos

pull writes the pairing it knows (reference + every raw clip of a request) to inbox/.groups.json with
the brief; then `sort_inbox.py --apply` makes the jobs as usual.

Only for videos the user has approved (user's rule: they watch the comparisons in output/ first). A job's request is the
raw take's file name (d_<id>.mov is deliverable d_<id>). Uses the signed-in browser profile at
~/.cache/clawdit-playwright-profile; screenshots of each upload go in the job's .work/.
"""
import sys, os, re, glob, json, time, datetime, urllib.request, urllib.parse
from playwright.sync_api import sync_playwright

SITE = "https://studio.elevatedlife.management"
PROFILE = os.path.expanduser("~/.cache/clawdit-playwright-profile")


def job_upload(job):
    """(deliverable to upload to, the job's other deliverables, finished video path). A request with several
    raw clips has one deliverable per clip; the cut goes to the clip the plan uses most."""
    work = os.path.join(job, ".work"); plan = json.load(open(os.path.join(work, "plan.json"), encoding="utf-8"))
    ids = sorted({re.match(r"(d_[0-9a-f]+)", os.path.basename(p)).group(1) for p in glob.glob(os.path.join(job, "d_*"))})
    if not ids: sys.exit("%s: no raw clip named d_<id>.* (not a studio request)" % job)
    use = {i: sum(1 for g in plan["segments"] if i in g.get("source", "")) for i in ids}
    keep = max(ids, key=lambda i: (use[i], -ids.index(i)))
    from render import output_path      # the same name render, verify and clean use (plan path or caption-named)
    a = os.path.join(work, plan.get("analysis", "ref_analysis.json"))   # gone after clean.py: the plan's texts name it then
    video = os.path.normpath(output_path(plan, json.load(open(a, encoding="utf-8")) if os.path.exists(a) else dict(captions=[]), work))
    if not os.path.exists(video): sys.exit("%s: finished video missing: %s" % (job, video))
    return keep, [i for i in ids if i != keep], video


def open_file(pg, did, own_cut=None):
    """Open one file of a request; returns the page text. Checks the panel really shows that file: its source is
    the raw take d_<id>, or, on a request sent back for changes, our own earlier cut (own_cut: its file name)."""
    pg.goto("%s/pipeline?deliverable=%s" % (SITE, did), wait_until="networkidle"); pg.wait_for_timeout(1500)
    if pg.locator("input[type=email]").count(): sys.exit("signed out: run python pipeline/studio.py login, then retry")
    src = pg.get_by_role("link", name="Download original source").first.get_attribute("href") or ""
    name = re.sub(r"\?.*", "", src.rsplit("/", 1)[-1])
    if did not in src and not (own_cut and own_cut(name)): sys.exit("could not open file %s (panel shows %s)" % (did, name))
    return pg.inner_text("body")


def bulk(text):
    """A "Bulk edit request" holds several videos' files: other files may stay active after ours is delivered."""
    return re.search(r"Bulk edit request · \d+ active files", text) is not None


def active_files(text):
    m = re.search(r" · (\d+) active files", text); return int(m.group(1)) if m else None


def archive_extra(pg, keep, extra, own=None):
    """Studio rule: a request with several files leaves the Editing list only when one file is left, and
    uploading to each file duplicates the cut. So archive the others first (undo: Editing > Archived)."""
    if not extra or active_files(open_file(pg, keep, own)) == 1: return     # nothing to archive, or already done (a rerun)
    for did in extra:
        n = active_files(open_file(pg, did))
        # "Archive file" acts on the open (selected) file and asks on the page: "Archive 1 selected file?"
        # with a prefilled reason, then "Confirm archive" / "Cancel"
        pg.get_by_role("button", name="Archive file", exact=True).click()
        if "Archive 1 selected file?" not in pg.inner_text("body"): sys.exit("archiving %s: confirmation for 1 file not shown, stopped" % did)
        pg.get_by_role("button", name="Confirm archive", exact=True).click(); pg.wait_for_timeout(3000)
        left = active_files(open_file(pg, keep, own))
        if n is None or left != n - 1: sys.exit("archiving %s: active files %s -> %s, check Editing > Archived" % (did, n, left))
        print("   archived extra file %s (%d left)" % (did, left))


def editing_titles(pg):
    """Titles of the requests still waiting for a cut (the Editing list)."""
    pg.goto(SITE + "/pipeline", wait_until="networkidle"); pg.wait_for_timeout(1500)
    if pg.locator("input[type=email]").count(): sys.exit("signed out: run python pipeline/studio.py login, then retry")
    return request_titles(pg.locator("button").all_inner_texts())


def request_titles(texts):
    """Request titles from the page's button texts: request cards read "<creator> · <title>" over "N files · M saved
    edits"; a file button ("Open file 1 · edit saved") is no request."""
    return [t.split("\n")[0].split(" · ", 1)[-1] for t in texts if " · " in t.split("\n")[0] and re.search(r"\d+ files? · \d+ saved edits?", t)]


def push(pg, job):
    did, extra, video = job_upload(job); work = os.path.join(job, ".work"); plan_p = os.path.join(work, "plan.json")
    plan = json.load(open(plan_p, encoding="utf-8"))
    if plan.get("submitted"): print("%s: SKIP, already submitted %s" % (job, plan["submitted"]["at"])); return
    before = plan.get("submitted_before")      # sent back for changes: the panel's source is our earlier cut
    own = (lambda name: before and before.get("deliverable") == did and name.endswith(".mp4") and not name.startswith("d_")) if before else None
    text = open_file(pg, did, own)
    m = re.search(r"\n([^\n]+)\n[^\n]* · ELM-[A-Z0-9]+ · Due", text)
    if not m: sys.exit("%s: request %s not found on the site" % (job, did))
    title = m.group(1).strip(); is_bulk = bulk(text)
    if before and before.get("title") != title: sys.exit("%s: revision of %r but the file shows %r, not uploading" % (job, before.get("title"), title))
    if before and "What to change" not in text: print("%s: SKIP, %r has no change request" % (job, title)); return
    # the request page keeps showing "Choose edit file" after a cut is sent, so check the Editing list instead
    if not is_bulk and title not in editing_titles(pg): print("%s: SKIP, %r is no longer waiting for a cut" % (job, title)); return
    if is_bulk and "No file yet." not in open_file(pg, did): print("%s: SKIP, file %s of the bulk request already has an edit" % (job, did)); return
    archive_extra(pg, did, extra, own)
    left = active_files(open_file(pg, did, own))
    if left != 1 and not is_bulk: sys.exit("%s: more than one file still active, not uploading" % job)
    with pg.expect_file_chooser() as fc:
        pg.get_by_role("button", name=re.compile(r"^(Choose|Replace) edit file$")).click()
    fc.value.set_files(video)
    pg.screenshot(path=os.path.join(work, "upload_before.png"))
    # the site processes the chosen file first ("Working..."); longer videos take a while
    pg.get_by_role("button", name="Submit for review").click(timeout=900_000)
    pg.get_by_text("Working…").wait_for(state="detached", timeout=900_000)
    pg.wait_for_load_state("networkidle"); pg.screenshot(path=os.path.join(work, "upload_after.png"))
    # record the submit before checking it: a failed check must never make a real upload look undone
    plan["submitted"] = dict(deliverable=did, title=title, video=os.path.basename(video), at=time.strftime("%Y-%m-%d %H:%M"))
    json.dump(plan, open(plan_p, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    # a submitted bulk file leaves its bulk request (it can't be opened again), so trust the site's notice
    if is_bulk:
        if "Submitted for final review" not in pg.inner_text("body"): sys.exit("%s: SUBMITTED (recorded) but no 'Submitted for final review' notice for file %s: check upload_after.png" % (job, did))
    elif title in editing_titles(pg): sys.exit("%s: SUBMITTED (recorded) but %r is still in Editing: check upload_after.png" % (job, title))
    print("%s: submitted %s as %r (now in review)" % (job, os.path.basename(video), title))


def login(pg, email):
    """Sign in with the emailed 6-digit code, typed here. The site wants the code in the tab that asked for
    it, so the browser stays open while you check your email. The session is kept in PROFILE."""
    pg.goto(SITE + "/pipeline", wait_until="networkidle"); pg.wait_for_timeout(1500)
    if not pg.locator("input[type=email]").count(): print("already signed in"); return
    email = email or os.environ.get("STUDIO_EMAIL") or input("invited email: ").strip()
    pg.fill("input[type=email]", email); pg.get_by_role("button", name="Email me a sign-in code").click()
    code = pg.locator('input[placeholder="000000"]'); code.wait_for(timeout=30_000)
    print("a sign-in code was sent to %s (check spam too)" % email)
    for _ in range(3):
        c = re.sub(r"\D", "", input("6-digit code: "))
        code.fill(c); pg.get_by_role("button", name="Sign in with code").click()
        try:
            pg.locator("input[type=email]").wait_for(state="detached", timeout=20_000); print("signed in"); return
        except Exception:
            print("not accepted, try again (or use the newest code)")
    sys.exit("sign-in failed")


def brief_captions(text):
    """The exact caption copy from a request's brief, one string per caption in order. Briefs read
    'Exact English audience copy: "<text>" in the middle ...', or 'Part 1: "<text>" in ...' per caption;
    the text itself may hold quotes, so it ends at the last quote followed by where/when it goes."""
    sec = text[text.find("[Text Overlay]"):]; sec = sec[:sec.find("\n[", 1)] if "\n[" in sec[1:] else sec
    end = r'"(?=\s+(?:in|at|on|and|for|over|under|near)\b)'
    parts = re.findall(r'Part \d+:\s*"(.*)' + end, sec)
    if parts: return [t.strip() for t in parts]
    m = re.search(r'audience copy:\s*"(.*)' + end, sec)
    return [m.group(1).strip()] if m else []


def revision(text):
    """The reviewer's change request on a request sent back ("What to change" above the brief), or None."""
    m = re.search(r"What to change\s*\n(.*?)\n\s*\[VIRAL REEL BRIEF\]", text, re.S)
    return " ".join(m.group(1).split()) if m and m.group(1).strip() else None


def pull(pg, inbox="inbox", jobs="jobs"):
    # only sorted jobs count: raws left in the inbox by an interrupted pull must be grouped again
    have = {os.path.basename(p).split(".")[0] for p in glob.glob(os.path.join(jobs, "*", "d_*"))}
    groups, used, revisions = [], set(), []
    for title in editing_titles(pg):
        pg.goto(SITE + "/pipeline", wait_until="networkidle"); pg.wait_for_timeout(1500)
        pg.get_by_role("button", name=title).first.click(); pg.wait_for_timeout(2500)
        files = pg.get_by_role("button", name=re.compile(r"^Open file \d+")).count()
        base = lambda u: urllib.request.url2pathname(u.split("?")[0].rsplit("/", 1)[-1])
        # each file has its own reference and brief: a "Bulk edit request" bundles several videos (files 1-3 one
        # concept's takes, file 4 another concept), so the files are grouped by reference, one job per reference
        by_ref = {}
        for k in range(1, files + 1):
            # the button's name carries the file code too ("Open file 1ELM-EKHEJ")
            pg.get_by_role("button", name=re.compile(r"^Open file %d(?!\d)" % k)).first.click(); pg.wait_for_timeout(2000)
            link = lambda name: urllib.parse.urljoin(SITE, pg.get_by_role("link", name=name).first.get_attribute("href"))
            ref, raw, text = link("View full reference"), link("Download original source"), pg.inner_text("body")
            g = by_ref.setdefault(base(ref), dict(ref=ref, raws=[], text=text))
            if raw not in g["raws"]: g["raws"].append(raw)
        for g in by_ref.values():
            ref, raws, text = g["ref"], g["raws"], g["text"]
            m = re.search(r"\[Concept\]\s*\n\s*(.+)", text); name = m.group(1).strip() if m and len(by_ref) > 1 else title
            fb, old = revision(text), [os.path.dirname(p_) for p_ in glob.glob(os.path.join(jobs, "*", base(ref)))]
            if fb and old:   # sent back by the reviewer: its source is now our own cut, so redo the old job instead
                print("REVISION %s -> %s: %s" % (name, os.path.basename(sorted(old)[-1]), fb)); revisions.append(dict(job=sorted(old)[-1], title=name, feedback=fb)); continue
            if all(base(u).split(".")[0] in have for u in raws): print("SKIP %s (already pulled)" % name); continue
            for u in [ref] + raws:                      # links carry the session token: never print them
                dst = os.path.join(inbox, base(u))
                if not os.path.exists(dst):
                    r = pg.context.request.get(u, timeout=600_000)    # the site wants the browser's cookies (plain urllib: 403)
                    if not r.ok: sys.exit("download failed (%d) for %s" % (r.status, base(u)))
                    open(dst + ".part", "wb").write(r.body()); os.replace(dst + ".part", dst)
            m = re.search(r"[0-9a-f]{6,}", base(ref)); job = "%s_%s" % (datetime.datetime.now().strftime("%Y-%m-%d_%H%M"), m.group(0)[:6])
            while job in used or os.path.exists(os.path.join(jobs, job)): job += "-2"
            used.add(job)
            groups.append(dict(job=job, reference=base(ref), raws=[base(u) for u in raws], confidence="high",
                               why="studio request %r (%d raw clip(s))" % (name, len(raws)), title=name, captions=brief_captions(text),
                               brief=text[text.find("[VIRAL REEL BRIEF]"):text.find("Look references")].strip()))
            print("%s: %s  ref + %d raw clip(s)  captions: %r" % (job, name, len(raws), groups[-1]["captions"]))
    if revisions: print("\nrevisions: change the job's plan as asked, render, verify, and after approval push it again")
    if not groups: print("pull: no new requests waiting for a cut")
    if groups:
        json.dump(dict(method="studio request", groups=groups), open(os.path.join(inbox, ".groups.json"), "w", encoding="utf-8"),
                  indent=2, ensure_ascii=False)
        print("\nnext: python pipeline/sort_inbox.py --apply")


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")    # caption text (emoji) must not crash a cp1252 console
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd not in ("login", "pull", "push") or (cmd == "push" and len(sys.argv) < 3): sys.exit(__doc__)
    if cmd == "push":
        for j in sys.argv[2:]: job_upload(j)             # check every job before uploading any
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(PROFILE, headless=True, viewport={"width": 1280, "height": 900})
        pg = ctx.pages[0] if ctx.pages else ctx.new_page()
        if cmd == "login": login(pg, sys.argv[2] if len(sys.argv) > 2 else None)
        if cmd == "pull": pull(pg)
        if cmd == "push":
            for j in sys.argv[2:]: push(pg, j)
        ctx.close()
