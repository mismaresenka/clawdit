"""Upload finished videos to the studio site as the cut for their request.

    python pipeline/studio.py push jobs/<name> [...]

Only for videos the user has approved (user's rule: they watch output/ first). A job's request is the
raw take's file name (d_<id>.mov is deliverable d_<id>). Uses the signed-in browser profile at
~/.cache/clawdit-playwright-profile; screenshots of each upload go in the job's .work/.
shortcut: no login command (sign-in needs the emailed code); sign in once by hand when it expires.
"""
import sys, os, re, glob, json, time
from playwright.sync_api import sync_playwright

SITE = "https://studio.elevatedlife.management"
PROFILE = os.path.expanduser("~/.cache/clawdit-playwright-profile")


def job_upload(job):
    """(deliverable id, finished video path) of a job."""
    raw = [os.path.basename(p) for p in glob.glob(os.path.join(job, "d_*"))]
    ids = {re.match(r"(d_[0-9a-f]+)", r).group(1) for r in raw}
    if len(ids) != 1: sys.exit("%s: expected raw takes of one request (d_<id>.*), found %s" % (job, raw))
    work = os.path.join(job, ".work")
    video = os.path.normpath(os.path.join(work, json.load(open(os.path.join(work, "plan.json")))["output"]["path"]))
    if not os.path.exists(video): sys.exit("%s: finished video missing: %s" % (job, video))
    return ids.pop(), video


def editing_titles(pg):
    """Titles of the requests still waiting for a cut (the Editing list)."""
    pg.goto(SITE + "/pipeline", wait_until="networkidle"); pg.wait_for_timeout(1500)
    if pg.locator("input[type=email]").count(): sys.exit("signed out: sign in once in the browser profile, then retry")
    return [t.split("\n")[0].split(" · ", 1)[-1] for t in pg.locator("button").all_inner_texts() if " · " in t.split("\n")[0]]


def push(pg, job):
    did, video = job_upload(job); work = os.path.join(job, ".work"); plan_p = os.path.join(work, "plan.json")
    plan = json.load(open(plan_p, encoding="utf-8"))
    if plan.get("submitted"): print("%s: SKIP, already submitted %s" % (job, plan["submitted"]["at"])); return
    pg.goto("%s/pipeline?deliverable=%s" % (SITE, did), wait_until="networkidle"); pg.wait_for_timeout(1500)
    # the request page keeps showing "Choose edit file" after a cut is sent, so check the Editing list instead
    m = re.search(r"\n([^\n]+)\n[^\n]* · ELM-[A-Z0-9]+ · Due", pg.inner_text("body"))
    if not m: sys.exit("%s: request %s not found on the site" % (job, did))
    title = m.group(1).strip()
    if title not in editing_titles(pg): print("%s: SKIP, %r is no longer waiting for a cut" % (job, title)); return
    pg.goto("%s/pipeline?deliverable=%s" % (SITE, did), wait_until="networkidle"); pg.wait_for_timeout(1500)
    with pg.expect_file_chooser() as fc:
        pg.get_by_role("button", name="Choose edit file").click()
    fc.value.set_files(video)
    pg.screenshot(path=os.path.join(work, "upload_before.png"))
    pg.get_by_role("button", name="Submit for review").click()
    pg.get_by_text("Working…").wait_for(state="detached", timeout=900_000)
    pg.wait_for_load_state("networkidle"); pg.screenshot(path=os.path.join(work, "upload_after.png"))
    if title in editing_titles(pg): sys.exit("%s: submitted, but %r is still waiting for a cut: check upload_after.png" % (job, title))
    plan["submitted"] = dict(deliverable=did, title=title, video=os.path.basename(video), at=time.strftime("%Y-%m-%d %H:%M"))
    json.dump(plan, open(plan_p, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    print("%s: submitted %s as %r (now in review)" % (job, os.path.basename(video), title))


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] != "push": sys.exit(__doc__)
    for j in sys.argv[2:]: job_upload(j)                 # check every job before uploading any
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(PROFILE, headless=True, viewport={"width": 1280, "height": 900})
        pg = ctx.pages[0] if ctx.pages else ctx.new_page()
        for j in sys.argv[2:]: push(pg, j)
        ctx.close()
