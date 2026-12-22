"""Clean a delivered job: delete everything in jobs/<job>/.work/ except plan.json, which holds every
decision in a few KB. Run it as the last step of a job, after verify passed and the result was looked at.

The plan's output.path is pinned to the delivered video first, so a later re-render overwrites that
video instead of taking it for another job's. To redo a cleaned job: prepare.py JOB (rebuilds the
analysis and sheets), edit .work/plan.json, then render.py and verify.py as usual.

A synced job's reference moves from references/ to references/done/.

Refuses a job whose latest verify did not pass. Never touches anything outside the job's .work/.

usage: python3 -I clean.py JOB [JOB ...]
"""
import os, sys, json, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from render import output_path, sidecar


def clean(job):
    work = os.path.join(os.path.abspath(job), ".work"); plan_path = os.path.join(work, "plan.json")
    if not os.path.isfile(plan_path):
        print("skip %s: no .work/plan.json (not finished, or already gone)" % job); return False
    plan = json.load(open(plan_path, encoding="utf-8"))
    analysis = os.path.join(work, plan["analysis"])
    if os.path.exists(analysis):   # not yet cleaned: pin the delivered name and require a passed verify
        out = output_path(plan, json.load(open(analysis, encoding="utf-8")), work)
        rep = sidecar(work, out, "_verify.json")
        results = json.load(open(rep, encoding="utf-8")) if os.path.exists(rep) else None
        if not results or not all(r["ok"] for r in results) or not os.path.exists(out):
            print("skip %s: verify has not passed for %s" % (job, os.path.basename(out))); return False
        plan["output"] = dict(plan["output"], path=os.path.relpath(out, work))
        json.dump(plan, open(plan_path, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    for n in os.listdir(work):
        if n == "plan.json": continue
        p = os.path.join(work, n)
        if os.path.isdir(p) and not os.path.islink(p): shutil.rmtree(p)
        else: os.remove(p)
    print("cleaned %s (kept plan.json)" % work)
    if plan.get("synced"):   # its reference is done: references/done/ (sort_inbox still finds it there for more clips)
        refs = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(job))), "references")
        src = os.path.join(refs, plan["synced"].get("reference") or "")
        if os.path.isfile(src):
            os.makedirs(os.path.join(refs, "done"), exist_ok=True); shutil.move(src, os.path.join(refs, "done", os.path.basename(src)))
            print("moved %s to references/done/" % os.path.basename(src))
    return True


if __name__ == "__main__":
    if len(sys.argv) < 2: sys.exit(__doc__)
    sys.exit(0 if all([clean(j) for j in sys.argv[1:]]) else 1)
