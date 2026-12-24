"""From the studio's requests to finished videos waiting for approval, in one go.

    python pipeline/run.py              # studio pull, then sort, prepare, render, verify every new job
    python pipeline/run.py --no-pull    # the same from what is already in inbox/ (any source)

New jobs are job folders without .work/plan.json. Their draft plan is rendered as it is (pipeline
first). The summary lists each video, its verify result and everything flagged for a look (CHECK
notes, doubtful shot choices, failed checks). Nothing is uploaded: watch the comparisons in output/, then
`python pipeline/studio.py push jobs/<name> ...`. Exit code 1 when a job failed or has flags.
"""
import os, sys, glob, json, re, shutil, shlex, subprocess, argparse
from concurrent.futures import ThreadPoolExecutor

import threading
RENDER = threading.Lock()
HERE = os.path.dirname(os.path.abspath(__file__))
VIDEO = (".mp4", ".mov", ".m4v", ".webm", ".mkv")
FLAG = ("CHECK", "probably an insert", "weak")       # draft notes that mean "a person should look"


def step(script, *args):
    r = subprocess.run([sys.executable, os.path.join(HERE, script), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"))  # captions hold emoji
    return r.returncode, r.stdout + r.stderr


def last(out): return (out.strip().splitlines() or ["(no output)"])[-1]


def make(d):
    """prepare -> draft as plan -> render -> verify. Returns the job's summary."""
    w = os.path.join(d, ".work"); plan = os.path.join(w, "plan.json"); res = dict(job=d, video=None, verify=None, flags=[])
    code, out = step("prepare.py", d)
    if code: res["flags"].append("prepare failed: " + last(out)); return res
    shutil.copy(os.path.join(w, "plan.draft.json"), plan)
    res["flags"] += [n for n in json.load(open(plan, encoding="utf-8"))["notes"] if any(k in n for k in FLAG)]
    with RENDER:                                         # output names are claimed when rendering: two jobs with one caption
        code, out = step("render.py", plan)              # rendered at once would both take the same file

    if code: res["flags"].append("render failed: " + last(out)); return res
    m = re.search(r"rendered (.+?\.mp4) frames", out); res["video"] = m and os.path.normpath(m.group(1))
    code, out = step("verify.py", plan)
    res["verify"] = (re.search(r"\d+/\d+ checks passed", out) or re.search(r".*", last(out))).group(0)
    res["flags"] += [l for l in out.splitlines() if l.startswith("FAIL")]
    return res


def main():
    sys.stdout.reconfigure(errors="replace")    # caption text must not crash a cp1252 console
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-pull", action="store_true"); ap.add_argument("--inbox", default="inbox"); ap.add_argument("--jobs", default="jobs")
    a = ap.parse_args()
    if not a.no_pull:
        code, out = step("studio.py", "pull"); print(out.strip())
        if code: sys.exit("pull failed")
    if any(n.lower().endswith(VIDEO) and not n.startswith(".") for n in os.listdir(a.inbox)):
        groups = os.path.join(a.inbox, ".groups.json")
        if not os.path.exists(groups):                   # a hand-filled inbox: propose the pairing first
            code, out = step("sort_inbox.py", "--inbox", a.inbox, "--jobs", a.jobs); print(out.strip())
            if code: sys.exit("sorting the inbox failed")
        unsure = [g for g in json.load(open(groups, encoding="utf-8"))["groups"] if g.get("confidence") != "high"]
        if unsure:
            sys.exit("pairing needs a look (%s): check %s, fix %s, then rerun" % (
                "; ".join("%s: %s" % (g.get("job") or "unmatched", g["confidence"]) for g in unsure),
                os.path.join(a.inbox, ".groups.png"), groups))
        code, out = step("sort_inbox.py", "--apply", "--inbox", a.inbox, "--jobs", a.jobs); print(out.strip())
    new = sorted(d for d in glob.glob(os.path.join(a.jobs, "*")) if os.path.isdir(d) and not os.path.exists(os.path.join(d, ".work", "plan.json")))
    if not new: print("no new jobs"); return
    print("\nmaking %d job(s): %s" % (len(new), ", ".join(os.path.basename(d) for d in new)))
    with ThreadPoolExecutor(min(4, len(new))) as ex:      # prepare already uses every core for OCR
        # jobs of one reference (synced clips) get the same caption-named video: made one after another, so the
        # second sees the first's file and takes its job's name instead of both writing one file
        def ref_of(d):
            p = os.path.join(d, ".work", "sorted_from_inbox.json")
            return json.load(open(p, encoding="utf-8")).get("reference") if os.path.exists(p) else d
        groups = {}
        for d in new: groups.setdefault(ref_of(d), []).append(d)
        by_job = {r["job"]: r for g in ex.map(lambda ds: [make(d) for d in ds], groups.values()) for r in g}
        results = [by_job[d] for d in new]
    bad = 0
    for r in results:
        ok = r["video"] and r["verify"] and "checks passed" in r["verify"] and not any(f.startswith("FAIL") for f in r["flags"])
        bad += (not ok) or bool(r["flags"])
        print("\n%s  %s\n   video:  %s\n   verify: %s" % ("OK  " if ok and not r["flags"] else "LOOK", os.path.basename(r["job"]), r["video"], r["verify"]))
        for f in r["flags"]: print("   flag:   " + f)
    print("\nnext: watch the comparisons in output/, then python pipeline/studio.py push %s" % " ".join(shlex.quote(r["job"]) for r in results))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
